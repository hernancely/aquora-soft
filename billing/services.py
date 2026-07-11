"""Core billing business rules -- kept out of views/templates on purpose.

Tiered tariff calculation, derived invoice status, period lifecycle
(single-open-period rule + invoice generation on close) and payment
bookkeeping (partial payments carry the balance forward as debt).
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Auditoria, Configuracion, Factura, Medidor, Pago, Periodo


def calcular_factura(cliente, lectura_ant, lectura_act, deuda_anterior, cfg, formula_subsidio_completa=False):
    """formula_subsidio_completa=True reproduces the old (incorrect) formula that
    subsidized the whole subtotal, including complementario/suntuario. Only
    Factura.calculo() ever passes True, and only for invoices in an already-CERRADO
    periodo -- those were actually billed and collected under that formula, so
    recomputing them with the fix would turn already fully-paid invoices into
    phantom debt. New/open-period invoices always get the correct formula below."""
    consumo = max(0, lectura_act - lectura_ant)

    m_basico = min(consumo, cfg.lim_basico)
    m_comp = min(max(consumo - cfg.lim_basico, 0),
                 max(cfg.lim_complementario - cfg.lim_basico, 0))
    m_sunt = max(consumo - cfg.lim_complementario, 0)

    costo_basico = m_basico * cfg.precio_basico
    costo_comp = m_comp * cfg.precio_complementario
    costo_sunt = m_sunt * cfg.precio_suntuario

    subtotal = cfg.cargo_fijo + costo_basico + costo_comp + costo_sunt

    # El subsidio de ley solo cubre cargo fijo + consumo basico -- complementario y
    # suntuario son los tramos de consumo alto que la norma excluye del subsidio a
    # propósito, así que nunca deben entrar en la base del descuento.
    base_subsidio = subtotal if formula_subsidio_completa else cfg.cargo_fijo + costo_basico
    descuento = round(base_subsidio * cfg.subsidio_pct / 100) if cliente.subsidio else 0
    subtotal_con_descuento = subtotal - descuento

    total = subtotal_con_descuento + deuda_anterior
    return {
        'consumo': consumo,
        'm_basico': m_basico, 'm_comp': m_comp, 'm_sunt': m_sunt,
        'costo_basico': costo_basico, 'costo_comp': costo_comp, 'costo_sunt': costo_sunt,
        'cargo_fijo': cfg.cargo_fijo,
        'subtotal': subtotal,
        'descuento': descuento,
        'subtotal_con_descuento': subtotal_con_descuento,
        'deuda_anterior': deuda_anterior,
        'total': total,
    }


def estado_factura(factura, hoy=None, cfg=None):
    hoy = hoy or timezone.localdate()
    if factura.trasladada_a_id:
        return Factura.Estado.TRASLADADA
    total = factura.total(cfg)
    pagado = factura.pagado()
    if pagado >= total:
        return Factura.Estado.PAGADA
    if hoy > factura.fecha_vencimiento:
        return Factura.Estado.VENCIDA
    return Factura.Estado.PENDIENTE


def hay_periodo_abierto():
    return Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).exists()


def abrir_periodo(nombre, fecha_inicio, fecha_final, usuario=None):
    if hay_periodo_abierto():
        raise ValidationError('Ya existe un periodo abierto. Debe cerrarlo antes de abrir uno nuevo.')
    periodo = Periodo.objects.create(
        nombre=nombre, fecha_inicio=fecha_inicio, fecha_final=fecha_final,
        estado=Periodo.Estado.ABIERTO,
    )
    Auditoria.registrar(usuario, 'Periodos', f'Abrió el periodo {periodo.nombre}')
    return periodo


def _siguiente_numero_factura(periodo):
    # COUNT() breaks as soon as any invoice in the middle of the period is deleted
    # (e.g. via invoice_delete, to fix a reading and regenerate it): the count drops
    # but the highest sequence number actually in use doesn't, so the next COUNT()+1
    # can collide with a number a still-existing invoice already has. Scan for the
    # real max instead.
    prefijo = f'FAC-{periodo.fecha_inicio.year}-{periodo.fecha_inicio.month:02d}-'
    ultimo = 0
    for numero in Factura.objects.filter(periodo=periodo, numero__startswith=prefijo).values_list('numero', flat=True):
        try:
            ultimo = max(ultimo, int(numero[len(prefijo):]))
        except ValueError:
            continue
    return f'{prefijo}{ultimo + 1:03d}'


@transaction.atomic
def generar_facturas_periodo(periodo, usuario=None, fecha_vencimiento=None):
    """Create invoices for every active meter without one yet in this period.

    fecha_vencimiento: due date stamped on every invoice created in this run.
    Defaults to periodo.fecha_final + 22 days when not given.

    Each meter is billed independently (a client with several properties
    gets one invoice per meter): carries the outstanding balance of that
    meter's own overdue invoices forward as deuda_anterior, and advances
    the meter's lectura_anterior to the reading just billed.

    A meter marked as replaced by this one (Medidor.reemplazado_por, set on the
    old meter -- see "cambio de medidor") never gets billed again once it's
    BAJA, so any overdue balance still sitting on it would otherwise be
    stranded forever. That debt carries forward onto this meter's invoice.
    This is opt-in per meter (the explicit link), not inferred just from
    "same client, one of their meters is BAJA" -- a meter can be decommissioned
    for reasons that have nothing to do with a replacement.
    """
    cfg = Configuracion.actual()
    fecha_vencimiento = fecha_vencimiento or periodo.fecha_final + timezone.timedelta(days=22)

    medidores_ya_facturados = set(
        Factura.objects.filter(periodo=periodo).values_list('medidor_id', flat=True)
    )
    creadas = []
    medidores = Medidor.objects.filter(cliente__activo=True).exclude(
        pk__in=medidores_ya_facturados
    ).exclude(estado=Medidor.Estado.BAJA).select_related('cliente')
    for medidor in medidores:
        cliente = medidor.cliente

        fuentes = list(Factura.objects.filter(medidor=medidor).exclude(periodo=periodo))
        for reemplazado in medidor.reemplaza_a.filter(estado=Medidor.Estado.BAJA):
            fuentes += list(Factura.objects.filter(medidor=reemplazado).exclude(periodo=periodo))

        deuda = 0
        trasladar = []
        for f in fuentes:
            if f.estado_actual(cfg=cfg) == Factura.Estado.VENCIDA:
                deuda += f.saldo(cfg=cfg)
                trasladar.append(f)

        factura = Factura.objects.create(
            numero=_siguiente_numero_factura(periodo),
            cliente=cliente,
            medidor=medidor,
            periodo=periodo,
            lectura_anterior=medidor.lectura_anterior,
            lectura_actual=medidor.lectura_actual,
            deuda_anterior=deuda,
            fecha_vencimiento=fecha_vencimiento,
        )
        # Whatever balance was just folded in as deuda_anterior must never be summed
        # again -- mark its sources as resolved-by-transfer, not still outstanding.
        for f in trasladar:
            f.trasladada_a = factura
            f.save(update_fields=['trasladada_a'])
        medidor.lectura_anterior = medidor.lectura_actual
        medidor.save(update_fields=['lectura_anterior'])
        creadas.append(factura)

    Auditoria.registrar(
        usuario, 'Facturación',
        f'Generó {len(creadas)} facturas del periodo {periodo.nombre}',
    )
    return creadas


@transaction.atomic
def cerrar_periodo(periodo, usuario=None):
    if periodo.estado != Periodo.Estado.ABIERTO:
        raise ValidationError('El periodo ya está cerrado.')

    creadas = generar_facturas_periodo(periodo, usuario=usuario)

    periodo.estado = Periodo.Estado.CERRADO
    periodo.save(update_fields=['estado'])
    Auditoria.registrar(usuario, 'Periodos', f'Cerró el periodo {periodo.nombre}')

    cfg = Configuracion.actual()
    total_facturado = sum(f.total(cfg) for f in Factura.objects.filter(periodo=periodo))
    pendientes = sum(
        1 for f in Factura.objects.filter(periodo=periodo)
        if f.estado_actual(cfg=cfg) != Factura.Estado.PAGADA
    )
    return {
        'clientes': Factura.objects.filter(periodo=periodo).count(),
        'total': total_facturado,
        'pendientes': pendientes,
        'nuevas': len(creadas),
    }


def _siguiente_recibo():
    ultimo = Pago.objects.count()
    return f'REC-{ultimo + 1:04d}'


@transaction.atomic
def registrar_pago(factura, valor, tipo, metodo, fecha, usuario=None):
    pago = Pago.objects.create(
        recibo=_siguiente_recibo(), factura=factura, fecha=fecha, valor=valor,
        tipo=tipo, metodo=metodo, estado=Pago.Estado.APLICADO,
    )
    Auditoria.registrar(
        usuario, 'Pagos',
        f'Registró el pago {pago.recibo} de {valor} para la factura {factura.numero}',
    )
    return pago


@transaction.atomic
def anular_pago(pago, justificacion, usuario=None):
    if not justificacion.strip():
        raise ValidationError('La anulación requiere una justificación.')
    pago.estado = Pago.Estado.ANULADO
    pago.justificacion = justificacion
    pago.save(update_fields=['estado', 'justificacion'])
    Auditoria.registrar(usuario, 'Pagos', f'Anuló el pago {pago.recibo}: {justificacion}')
    return pago
