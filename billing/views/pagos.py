from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone

from .. import services
from ..models import Auditoria, Configuracion, Factura, Pago
from ..presenters import factura_row
from ._util import OOB_CLOSE_MODAL, is_htmx, modal_response, oob_toast

METODOS = ['Efectivo', 'Transferencia', 'PSE', 'Tarjeta']
PENDIENTES_ESTADO_OPTIONS = [('todas', 'Todas'), ('PEN', 'Pendientes'), ('VEN', 'Vencidas')]
PAGOS_ESTADO_OPTIONS = [('todos', 'Todos'), ('APL', 'Aplicados'), ('ANU', 'Anulados')]

PENDING_ORDEN_KEYS = {
    'numero': lambda r: r['numero'],
    'cliente': lambda r: r['obj'].cliente.nombre.lower(),
    'periodo': lambda r: r['obj'].periodo.fecha_inicio,
    'total': lambda r: r['total_raw'],
    'saldo': lambda r: r['saldo_raw'],
    'vence': lambda r: r['obj'].fecha_vencimiento,
    'estado': lambda r: r['estado'],
}
PENDING_ORDEN_DEFAULT = '-vence'

PAGOS_ORDEN_FIELDS = {
    'recibo', 'factura__numero', 'factura__cliente__nombre', 'fecha', 'metodo', 'tipo', 'valor', 'estado',
}
PAGOS_ORDEN_DEFAULT = '-fecha'


def _source(request):
    """GET for links/search, POST for form submits/mutations -- so the current
    filter/sort/page survives a mutation or a modal round-trip."""
    return request.POST if request.method == 'POST' else request.GET


def _sort_pending(filas, orden):
    field = orden.lstrip('-')
    key_fn = PENDING_ORDEN_KEYS.get(field, PENDING_ORDEN_KEYS['vence'])
    filas.sort(key=lambda r: (key_fn(r), r['obj'].id), reverse=orden.startswith('-'))


def _pending_rows(q='', estado='todas', orden=PENDING_ORDEN_DEFAULT):
    """Unpaid/partially-paid invoices."""
    cfg = Configuracion.actual()
    qs = Factura.objects.select_related('cliente', 'periodo').prefetch_related('pagos')
    if q:
        qs = qs.filter(
            Q(cliente__nombre__icontains=q) | Q(cliente__documento__icontains=q) | Q(numero__icontains=q)
        ).distinct()
    filas = []
    for f in qs:
        r = factura_row(f, cfg)
        if r['saldo_raw'] <= 0:
            continue
        if estado != 'todas' and r['estado'] != estado:
            continue
        filas.append(r)
    _sort_pending(filas, orden)
    return filas


def _pending_context(request, page=None):
    src = _source(request)
    q = src.get('pq', '').strip()
    estado = src.get('pestado', 'todas')
    orden = src.get('porden', PENDING_ORDEN_DEFAULT)
    filas = _pending_rows(q, estado, orden)
    paginator = Paginator(filas, 8)
    page_obj = paginator.get_page(page or src.get('ppage'))
    return {
        'pending_rows': page_obj.object_list, 'pending_page_obj': page_obj, 'pending_paginator': paginator,
        'pq': q, 'pestado': estado, 'porden': orden, 'pending_estado_options': PENDIENTES_ESTADO_OPTIONS,
        'pending_list_url': reverse('payment_pending_list'),
    }


@login_required
def pending_list(request):
    return render(request, 'organisms/pending_invoices_table.html', _pending_context(request))


def _pagos_queryset(q='', estado='todos', orden=PAGOS_ORDEN_DEFAULT):
    qs = Pago.objects.select_related('factura__cliente')
    if q:
        qs = qs.filter(
            Q(factura__cliente__nombre__icontains=q) | Q(recibo__icontains=q) | Q(factura__numero__icontains=q)
        )
    if estado != 'todos':
        qs = qs.filter(estado=estado)
    if orden.lstrip('-') in PAGOS_ORDEN_FIELDS:
        qs = qs.order_by(orden, '-id')
    return qs


def _pagos_context(request, page=None):
    src = _source(request)
    q = src.get('q', '').strip()
    estado = src.get('estado', 'todos')
    orden = src.get('orden', PAGOS_ORDEN_DEFAULT)
    qs = _pagos_queryset(q, estado, orden)
    paginator = Paginator(qs, 8)
    page_obj = paginator.get_page(page or src.get('page'))
    aplicados = qs.filter(estado=Pago.Estado.APLICADO).aggregate(t=Sum('valor'))['t'] or 0
    return {
        'pagos': page_obj.object_list, 'page_obj': page_obj, 'paginator': paginator, 'aplicados': aplicados,
        'q': q, 'estado': estado, 'orden': orden, 'pagos_estado_options': PAGOS_ESTADO_OPTIONS,
        'list_url': reverse('payment_list'),
    }


@login_required
def payment_list(request):
    context = _pagos_context(request)
    if is_htmx(request):
        return render(request, 'organisms/payments_table.html', context)
    context.update(_pending_context(request))
    context['active'] = 'payments'
    return render(request, 'pages/payments.html', context)


def _facturas_pendientes():
    """Invoices with an outstanding balance, for the payment form's dropdown."""
    opciones = []
    for r in _pending_rows()[:300]:
        opciones.append({
            'id': r['obj'].id,
            'label': f"{r['numero']} · {r['obj'].cliente.nombre} · Saldo {r['saldo']}",
            'saldo_raw': r['saldo_raw'],
        })
    return opciones


def _carry_params(request):
    """Current list state (both tables' filters/sort/page) to round-trip through a
    modal form, so submitting it doesn't reset either table."""
    src = _source(request)
    return {
        'q': src.get('q', ''), 'estado': src.get('estado', 'todos'), 'orden': src.get('orden', PAGOS_ORDEN_DEFAULT),
        'pq': src.get('pq', ''), 'pestado': src.get('pestado', 'todas'), 'porden': src.get('porden', PENDING_ORDEN_DEFAULT),
    }


def _modal_ctx(pago=None, error=None, factura_id=None, carry=None):
    opciones = _facturas_pendientes()
    valor_inicial = pago.valor if pago else None
    if valor_inicial is None and factura_id:
        match = next((o for o in opciones if str(o['id']) == str(factura_id)), None)
        valor_inicial = match['saldo_raw'] if match else None
    ctx = {
        'pago': pago, 'error': error, 'metodos': METODOS,
        'facturas_options': opciones,
        'factura_id': factura_id, 'valor_inicial': valor_inicial,
    }
    ctx.update(carry or {})
    return ctx


@login_required
def payment_new(request):
    factura_id = request.GET.get('factura')
    return modal_response(request, 'organisms/payment_modal.html', _modal_ctx(factura_id=factura_id, carry=_carry_params(request)))


@login_required
def payment_edit(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    return modal_response(request, 'organisms/payment_modal.html', _modal_ctx(
        pago, factura_id=pago.factura_id, carry=_carry_params(request),
    ))


def _table_response(request, toast=None, tone='success'):
    """Refresh both the payments table (primary target) and the pending
    invoices table (out-of-band, since a payment changes its contents too)."""
    html = render(request, 'organisms/payments_table.html', _pagos_context(request, page=1)).content.decode()
    pending_ctx = _pending_context(request, page=1)
    pending_ctx['oob'] = True
    html += render(request, 'organisms/pending_invoices_table.html', pending_ctx).content.decode()
    html += OOB_CLOSE_MODAL
    if toast:
        html += oob_toast(toast, tone)
    return HttpResponse(html)


@login_required
def payment_create(request):
    factura_id = request.POST.get('factura_id')
    valor = request.POST.get('valor')
    tipo = request.POST.get('tipo', Pago.Tipo.TOTAL)
    metodo = request.POST.get('metodo', METODOS[0])
    try:
        factura = get_object_or_404(Factura, pk=factura_id)
        valor = int(valor)
        if valor <= 0:
            raise ValueError('El valor debe ser mayor a cero.')
    except (TypeError, ValueError):
        return modal_response(request, 'organisms/payment_modal.html', _modal_ctx(
            error='Ingrese un valor válido.', carry=_carry_params(request),
        ))
    services.registrar_pago(factura, valor, tipo, metodo, timezone.localdate(), usuario=request.user)
    return _table_response(request, toast='Pago registrado.')


@login_required
def payment_update(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    valor = request.POST.get('valor')
    try:
        pago.valor = int(valor)
        if pago.valor <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return modal_response(request, 'organisms/payment_modal.html', _modal_ctx(
            pago, error='Ingrese un valor válido.', carry=_carry_params(request),
        ))
    pago.tipo = request.POST.get('tipo', pago.tipo)
    pago.metodo = request.POST.get('metodo', pago.metodo)
    pago.save(update_fields=['valor', 'tipo', 'metodo'])
    Auditoria.registrar(request.user, 'Pagos', f'Editó el pago {pago.recibo}')
    return _table_response(request, toast='Pago actualizado.')


@login_required
def payment_cancel(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    ctx = {'pago': pago}
    ctx.update(_carry_params(request))
    return modal_response(request, 'organisms/cancel_payment_modal.html', ctx)


@login_required
def payment_cancel_confirm(request, pk):
    pago = get_object_or_404(Pago, pk=pk)
    justificacion = request.POST.get('justificacion', '').strip()
    try:
        services.anular_pago(pago, justificacion, usuario=request.user)
    except ValidationError:
        ctx = {'pago': pago, 'error': 'La justificación es obligatoria.'}
        ctx.update(_carry_params(request))
        return modal_response(request, 'organisms/cancel_payment_modal.html', ctx)
    return _table_response(request, toast='Pago anulado.')
