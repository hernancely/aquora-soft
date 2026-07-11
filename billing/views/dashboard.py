from collections import Counter

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone

from ..models import Cliente, Configuracion, Factura, Pago, Periodo
from ..templatetags.billing_extras import cop


@login_required
def dashboard(request):
    cfg = Configuracion.actual()
    hoy = timezone.localdate()

    clientes_total = Cliente.objects.count()
    clientes_activos = Cliente.objects.filter(activo=True).count()
    clientes_subsidio = Cliente.objects.filter(activo=True, subsidio=True).count()
    subsidio_pct = f'{clientes_subsidio / clientes_activos * 100:.0f}%' if clientes_activos else '0%'

    periodo_actual = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first() \
        or Periodo.objects.order_by('-fecha_inicio').first()

    # Single pass over every invoice: compute total/estado/saldo once each,
    # reused for every KPI below instead of recalculating per metric.
    facturas = Factura.objects.select_related('cliente', 'periodo').prefetch_related('pagos')
    filas = []
    for f in facturas:
        calc = f.calculo(cfg)
        pagado = f.pagado()
        total = calc['total']
        if f.trasladada_a_id:
            estado = Factura.Estado.TRASLADADA
            saldo = 0
        elif pagado >= total:
            estado = Factura.Estado.PAGADA
            saldo = 0
        elif hoy > f.fecha_vencimiento:
            estado = Factura.Estado.VENCIDA
            saldo = max(0, total - pagado)
        else:
            estado = Factura.Estado.PENDIENTE
            saldo = max(0, total - pagado)
        filas.append({
            'factura': f, 'total': total, 'estado': estado,
            'saldo': saldo,
        })

    total_facturado_periodo = sum(r['total'] for r in filas if periodo_actual and r['factura'].periodo_id == periodo_actual.id)
    total_facturado_historico = sum(r['total'] for r in filas)
    total_pagado = Pago.objects.filter(estado=Pago.Estado.APLICADO).aggregate(t=Sum('valor'))['t'] or 0
    tasa_recaudo = f'{total_pagado / total_facturado_historico * 100:.0f}%' if total_facturado_historico else '0%'

    vencidas = [r for r in filas if r['estado'] == Factura.Estado.VENCIDA]
    cartera_vencida = sum(r['saldo'] for r in vencidas)

    clientes_mora = Counter()
    saldo_mora = Counter()
    for r in vencidas:
        cliente = r['factura'].cliente
        clientes_mora[cliente] += 1
        saldo_mora[cliente] += r['saldo']

    alertas = sorted(clientes_mora.items(), key=lambda kv: -kv[1])[:5]
    alertas_ctx = [
        {
            'nombre': cliente.nombre, 'initials': cliente.initials,
            'vencidas': n, 'saldo': cop(saldo_mora[cliente]),
        }
        for cliente, n in alertas
    ]

    ultimos_periodos = list(Periodo.objects.order_by('-fecha_inicio')[:6])[::-1]
    totales_por_periodo = {p.id: 0 for p in ultimos_periodos}
    for r in filas:
        pid = r['factura'].periodo_id
        if pid in totales_por_periodo:
            totales_por_periodo[pid] += r['total']
    max_total = max(totales_por_periodo.values(), default=0)

    def etiqueta_corta(nombre):
        return (
            nombre.strip()
            .replace('Enero-Junio', 'Ene-Jun')
            .replace('Julio-Diciembre', 'Jul-Dic')
        )

    bars = [
        {
            'label': etiqueta_corta(p.nombre),
            'val': cop(totales_por_periodo[p.id]),
            'h': f'{(totales_por_periodo[p.id] / max_total * 100):.0f}%' if max_total else '4%',
        }
        for p in ultimos_periodos
    ]

    pagos_recientes = Pago.objects.select_related('factura__cliente').order_by('-fecha', '-id')[:5]

    context = {
        'active': 'dashboard',
        'kpi': {
            'clientes': clientes_activos,
            'clientes_sub': f'de {clientes_total} registrados',
            'subsidio': clientes_subsidio,
            'subsidio_sub': f'{subsidio_pct} del total · −70%',
            'fact_periodo': cop(total_facturado_periodo),
            'pagos': cop(total_pagado),
            'pagos_sub': f'{tasa_recaudo} recaudo',
            'cartera': cop(cartera_vencida),
            'facturas_vencidas': len(vencidas),
            'facturas_vencidas_sub': f'{len(clientes_mora)} clientes en mora',
        },
        'periodo_actual': periodo_actual,
        'bars': bars,
        'alertas': alertas_ctx,
        'pagos_recientes': pagos_recientes,
    }
    return render(request, 'pages/dashboard.html', context)
