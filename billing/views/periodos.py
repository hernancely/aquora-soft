from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from accounts.permissions import admin_required
from .. import services
from ..models import Configuracion, Factura, Periodo
from ._util import OOB_CLOSE_MODAL, is_htmx, modal_response, oob_toast

ORDEN_KEYS = {
    'nombre': lambda r: r['obj'].nombre.lower(),
    'inicio': lambda r: r['obj'].fecha_inicio,
    'final': lambda r: r['obj'].fecha_final,
    'clientes': lambda r: r['clientes'],
    'total': lambda r: r['total'],
    'estado': lambda r: r['obj'].estado,
}
ORDEN_DEFAULT = '-inicio'


def _source(request):
    return request.POST if request.method == 'POST' else request.GET


def _periodos_rows(orden=ORDEN_DEFAULT):
    cfg = Configuracion.actual()
    rows = []
    for p in Periodo.objects.all():
        facturas = Factura.objects.filter(periodo=p).select_related('cliente').prefetch_related('pagos')
        total = sum(f.total(cfg) for f in facturas)
        rows.append({'obj': p, 'clientes': facturas.count(), 'total': total})
    field = orden.lstrip('-')
    key_fn = ORDEN_KEYS.get(field, ORDEN_KEYS['inicio'])
    rows.sort(key=lambda r: (key_fn(r), r['obj'].id), reverse=orden.startswith('-'))
    return rows


@admin_required
def period_list(request):
    orden = request.GET.get('orden', ORDEN_DEFAULT)
    context = {
        'rows': _periodos_rows(orden),
        'hay_abierto': services.hay_periodo_abierto(),
        'orden': orden, 'list_url': reverse('period_list'),
    }
    if is_htmx(request):
        return render(request, 'organisms/periods_table.html', context)
    context['active'] = 'periods'
    return render(request, 'pages/periods.html', context)


@admin_required
def period_new(request):
    orden = request.GET.get('orden', ORDEN_DEFAULT)
    if services.hay_periodo_abierto():
        return modal_response(request, 'organisms/period_modal.html', {
            'error': 'Ya existe un periodo abierto. Debe cerrarlo antes de abrir uno nuevo.', 'orden': orden,
        })
    return modal_response(request, 'organisms/period_modal.html', {'orden': orden})


def _table_response(request, toast=None, tone='success'):
    orden = _source(request).get('orden', ORDEN_DEFAULT)
    html = render(request, 'organisms/periods_table.html', {
        'rows': _periodos_rows(orden), 'hay_abierto': services.hay_periodo_abierto(),
        'orden': orden, 'list_url': reverse('period_list'),
    }).content.decode()
    html += OOB_CLOSE_MODAL
    if toast:
        html += oob_toast(toast, tone)
    return HttpResponse(html)


@admin_required
def period_create(request):
    nombre = request.POST.get('nombre', '').strip()
    inicio = request.POST.get('inicio')
    fin = request.POST.get('fin')
    orden = request.POST.get('orden', ORDEN_DEFAULT)
    if not nombre or not inicio or not fin:
        return modal_response(request, 'organisms/period_modal.html', {
            'error': 'Todos los campos son obligatorios.', 'orden': orden,
        })
    try:
        services.abrir_periodo(nombre, inicio, fin, usuario=request.user)
    except ValidationError as exc:
        return modal_response(request, 'organisms/period_modal.html', {'error': exc.message, 'orden': orden})
    return _table_response(request, toast='Periodo abierto.')


@admin_required
def period_close(request, pk):
    periodo = get_object_or_404(Periodo, pk=pk)
    try:
        resumen = services.cerrar_periodo(periodo, usuario=request.user)
    except ValidationError as exc:
        return _table_response(request, toast=str(getattr(exc, 'message', exc)), tone='danger')
    resumen['label'] = periodo.nombre
    orden = _source(request).get('orden', ORDEN_DEFAULT)
    html = render(request, 'organisms/close_period_summary.html', {'resumen': resumen}).content.decode()
    html += render(request, 'organisms/periods_table.html', {
        'rows': _periodos_rows(orden), 'hay_abierto': services.hay_periodo_abierto(),
        'orden': orden, 'list_url': reverse('period_list'), 'oob': True,
    }).content.decode()
    return HttpResponse(html)
