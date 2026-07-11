from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import ProtectedError, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import admin_required
from ..models import Auditoria, Cliente, Configuracion, Factura
from ..presenters import factura_row
from ._util import OOB_CLOSE_MODAL, is_htmx, modal_response, oob_toast

DOC_TYPE_OPTIONS = Cliente.TipoDoc.choices
ZONE_OPTIONS = Cliente.Zona.choices
STRATUM_OPTIONS = [(i, str(i)) for i in range(1, 7)]
ESTADO_OPTIONS = [('todos', 'Todos los estados'), ('Activo', 'Activos'), ('Inactivo', 'Inactivos')]
ORDEN_FIELDS = {'nombre', 'documento', 'direccion', 'zona', 'estrato', 'subsidio', 'activo'}


def _annotate_overdue(clientes, cfg, hoy):
    for c in clientes:
        c.overdue_count = sum(
            1 for f in c.facturas.select_related('periodo').prefetch_related('pagos')
            if f.estado_actual(hoy=hoy, cfg=cfg) == Factura.Estado.VENCIDA
        )
    return clientes


@admin_required
def client_list(request):
    q = request.GET.get('q', '').strip()
    estado = request.GET.get('estado', 'todos')
    orden = request.GET.get('orden', 'nombre')
    qs = Cliente.objects.all()
    if q:
        qs = qs.filter(Q(nombre__icontains=q) | Q(documento__icontains=q) | Q(direccion__icontains=q))
    if estado == 'Activo':
        qs = qs.filter(activo=True)
    elif estado == 'Inactivo':
        qs = qs.filter(activo=False)
    if orden.lstrip('-') in ORDEN_FIELDS:
        qs = qs.order_by(orden)

    paginator = Paginator(qs, 8)
    page_obj = paginator.get_page(request.GET.get('page'))
    clientes = _annotate_overdue(list(page_obj.object_list), Configuracion.actual(), timezone.localdate())

    context = {
        'clients': clientes, 'page_obj': page_obj, 'paginator': paginator,
        'list_url': reverse('client_list'), 'orden': orden,
        'querystring': urlencode({k: v for k, v in request.GET.items() if k != 'page'}),
    }
    if is_htmx(request):
        return render(request, 'organisms/clients_table.html', context)
    context.update({'active': 'clients', 'q': q, 'estado': estado, 'estado_options': ESTADO_OPTIONS})
    return render(request, 'pages/clients.html', context)


def _list_params(source):
    """(q, estado, orden, page) from a GET (link/search) or POST (form submit) source,
    so the current filter/sort/page survives a mutation or a modal round-trip."""
    return (
        source.get('q', '').strip(), source.get('estado', 'todos'),
        source.get('orden', 'nombre'), source.get('page') or 1,
    )


def _modal_ctx(client=None, error=None, q='', estado='todos', orden='nombre', page=1):
    return {
        'client': client, 'error': error,
        'doc_type_options': DOC_TYPE_OPTIONS, 'zone_options': ZONE_OPTIONS,
        'stratum_options': STRATUM_OPTIONS,
        'q': q, 'estado': estado, 'orden': orden, 'page': page,
    }


@admin_required
def client_new(request):
    q, estado, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/client_modal.html', _modal_ctx(q=q, estado=estado, orden=orden, page=page))


@admin_required
def client_edit(request, pk):
    client = get_object_or_404(Cliente, pk=pk)
    q, estado, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/client_modal.html', _modal_ctx(client, q=q, estado=estado, orden=orden, page=page))


def _save_client(request, client):
    client.nombre = request.POST.get('nombre', '').strip()
    client.tipo_doc = request.POST.get('tipo_doc', Cliente.TipoDoc.CC)
    client.documento = request.POST.get('documento', '').strip()
    client.direccion = request.POST.get('direccion', '').strip()
    client.telefono = request.POST.get('telefono', '').strip()
    client.zona = request.POST.get('zona', Cliente.Zona.URBANO)
    client.estrato = int(request.POST.get('estrato') or 3)
    client.subsidio = 'subsidio' in request.POST
    if not client.nombre or not client.documento:
        raise ValueError('Nombre y cédula/NIT son obligatorios.')
    client.full_clean(validate_unique=False)
    client.save()


@admin_required
def client_create(request):
    client = Cliente()
    q, estado, orden, page = _list_params(request.POST)
    try:
        _save_client(request, client)
    except (ValueError, IntegrityError) as exc:
        error = 'Ya existe un cliente con ese documento.' if isinstance(exc, IntegrityError) else str(exc)
        return modal_response(request, 'organisms/client_modal.html', _modal_ctx(None, error, q, estado, orden, page))
    Auditoria.registrar(request.user, 'Clientes', f'Creó el cliente {client.nombre}')
    return client_list_response(request, toast='Cliente creado.')


@admin_required
def client_update(request, pk):
    client = get_object_or_404(Cliente, pk=pk)
    q, estado, orden, page = _list_params(request.POST)
    try:
        _save_client(request, client)
    except (ValueError, IntegrityError) as exc:
        error = 'Ya existe un cliente con ese documento.' if isinstance(exc, IntegrityError) else str(exc)
        return modal_response(request, 'organisms/client_modal.html', _modal_ctx(client, error, q, estado, orden, page))
    Auditoria.registrar(request.user, 'Clientes', f'Editó el cliente {client.nombre}')
    return client_list_response(request, toast='Cliente actualizado.')


@admin_required
def client_delete(request, pk):
    client = get_object_or_404(Cliente, pk=pk)
    try:
        nombre = client.nombre
        client.delete()
        Auditoria.registrar(request.user, 'Clientes', f'Eliminó el cliente {nombre}')
        return client_list_response(request, toast='Cliente eliminado.')
    except ProtectedError:
        return client_list_response(
            request,
            toast='No se puede eliminar: tiene medidores o facturas asociadas. Desactívelo en su lugar.',
            tone='danger',
        )


def client_list_response(request, toast=None, tone='success'):
    """Re-render the clients table for HTMX targets, preserving the current
    search/filter/sort/page, with an optional OOB toast + modal-close."""
    q, estado, orden, page = _list_params(request.POST)
    qs = Cliente.objects.all()
    if q:
        qs = qs.filter(Q(nombre__icontains=q) | Q(documento__icontains=q) | Q(direccion__icontains=q))
    if estado == 'Activo':
        qs = qs.filter(activo=True)
    elif estado == 'Inactivo':
        qs = qs.filter(activo=False)
    if orden.lstrip('-') in ORDEN_FIELDS:
        qs = qs.order_by(orden)

    paginator = Paginator(qs, 8)
    page_obj = paginator.get_page(page)
    clientes = _annotate_overdue(list(page_obj.object_list), Configuracion.actual(), timezone.localdate())
    html = render(request, 'organisms/clients_table.html', {
        'clients': clientes, 'page_obj': page_obj, 'paginator': paginator, 'orden': orden,
        'list_url': reverse('client_list'),
        'querystring': urlencode({k: v for k, v in {'q': q, 'estado': estado, 'orden': orden}.items() if v}),
    }).content.decode()
    html += OOB_CLOSE_MODAL
    if toast:
        html += oob_toast(toast, tone)
    return HttpResponse(html)


@admin_required
def client_detail(request, pk):
    client = get_object_or_404(Cliente, pk=pk)
    cfg = Configuracion.actual()
    hoy = timezone.localdate()
    facturas = client.facturas.select_related('periodo').prefetch_related('pagos').order_by('-id')
    filas = [factura_row(f, cfg) for f in facturas]
    vencidas = sum(1 for r in filas if r['estado'] == Factura.Estado.VENCIDA)
    deuda = sum(r['saldo_raw'] for r in filas if r['estado'] != Factura.Estado.PAGADA)
    pagos = []
    for f in facturas:
        pagos.extend(f.pagos.all())
    pagos.sort(key=lambda p: (p.fecha, p.id), reverse=True)

    medidor = client.medidores.first()
    context = {
        'detalle': {
            'obj': client,
            'initials': client.initials,
            'nombre': client.nombre,
            'doc_tipo': client.get_tipo_doc_display(),
            'doc': client.documento,
            'direccion': client.direccion or '—',
            'tel': client.telefono or '—',
            'zona': client.get_zona_display(),
            'estrato': client.estrato,
            'zona_tone': client.zona_tone,
            'activo': client.activo,
            'subsidio': client.subsidio,
            'medidor': medidor.numero if medidor else '—',
            'vencidas': vencidas,
            'deuda': deuda,
            'consumos': filas[:8],
            'pagos': pagos[:8],
        },
    }
    return render(request, 'organisms/client_detail.html', context)
