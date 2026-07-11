"""Turn model instances into template-ready dicts.

Keeps calculations and status/tone decisions out of templates (atoms only
receive label+tone; see templates/STRUCTURE.md).
"""
from .models import Configuracion, Factura
from .templatetags.billing_extras import cop

STATUS_TONE = {
    Factura.Estado.PAGADA: 'success',
    Factura.Estado.PENDIENTE: 'warning',
    Factura.Estado.VENCIDA: 'danger',
    Factura.Estado.TRASLADADA: 'neutral',
}
STATUS_LABEL = dict(Factura.Estado.choices)


def factura_detalle(factura, cfg=None):
    """Full breakdown dict expected by organisms/invoice_detail.html."""
    cfg = cfg or Configuracion.actual()
    calc = factura.calculo(cfg)
    estado = factura.estado_actual(cfg=cfg)
    pagado = factura.pagado()
    cliente = factura.cliente
    return {
        'number': factura.numero,
        'period_name': factura.periodo.nombre,
        'client_name': cliente.nombre,
        'doc_type': cliente.get_tipo_doc_display(),
        'document': cliente.documento,
        'zone': cliente.get_zona_display(),
        'stratum': cliente.estrato,
        'status_label': STATUS_LABEL[estado],
        'status_tone': STATUS_TONE[estado],
        'reading_prev': factura.lectura_anterior,
        'reading_curr': factura.lectura_actual,
        'consumo': calc['consumo'],
        'fixed_charge': cop(calc['cargo_fijo']),
        'm_basic': calc['m_basico'], 'price_basic': cop(cfg.precio_basico), 'cost_basic': cop(calc['costo_basico']),
        'm_comp': calc['m_comp'], 'price_comp': cop(cfg.precio_complementario), 'cost_comp': cop(calc['costo_comp']),
        'm_sunt': calc['m_sunt'], 'price_sunt': cop(cfg.precio_suntuario), 'cost_sunt': cop(calc['costo_sunt']),
        'subtotal': cop(calc['subtotal']),
        'subsidy': cliente.subsidio,
        'discount': cop(calc['descuento']),
        'subtotal_discounted': cop(calc['subtotal_con_descuento']),
        'previous_debt': cop(calc['deuda_anterior']),
        'total': cop(calc['total']),
        'due_date': factura.fecha_vencimiento.strftime('%d/%m/%Y'),
        'paid': cop(pagado) if pagado else None,
        'balance': cop(factura.saldo(cfg)),
        'is_paid': estado == Factura.Estado.PAGADA,
    }


def factura_row(factura, cfg=None):
    """Compact row dict for tables/history lists (invoices table, ficha cliente)."""
    cfg = cfg or Configuracion.actual()
    calc = factura.calculo(cfg)
    estado = factura.estado_actual(cfg=cfg)
    return {
        'obj': factura,
        'numero': factura.numero,
        'periodo': factura.periodo.nombre,
        'consumo': calc['consumo'],
        'total': cop(calc['total']),
        'total_raw': calc['total'],
        'saldo_raw': factura.saldo(cfg),
        'saldo': cop(factura.saldo(cfg)),
        'vence': factura.fecha_vencimiento.strftime('%d/%m/%Y'),
        'estado': estado,
        'estado_label': STATUS_LABEL[estado],
        'estado_tone': STATUS_TONE[estado],
        'subsidio': factura.cliente.subsidio,
    }
