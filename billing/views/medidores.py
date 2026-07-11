from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import F, ProtectedError, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from accounts.permissions import admin_required
from ..models import Auditoria, Cliente, Medidor
from ._util import OOB_CLOSE_MODAL, is_htmx, modal_response, oob_toast

ESTADO_OPTIONS = Medidor.Estado.choices
TIPOS_SUGERIDOS = ['Convencional', 'Volumétrico', 'Ultrasónico', 'Inteligente']
ORDEN_FIELDS = {
    'numero', 'tipo', 'cliente__nombre', 'ubicacion',
    'lectura_anterior', 'lectura_actual', 'consumo', 'estado',
}


def _list_params(source):
    """(q, orden, page) from a GET (link/search) or POST (form submit) source,
    so the current filter/sort/page survives a mutation or a modal round-trip."""
    return source.get('q', '').strip(), source.get('orden', 'numero'), source.get('page') or 1


def _meters_context(q, orden, page):
    qs = Medidor.objects.select_related('cliente').annotate(consumo=F('lectura_actual') - F('lectura_anterior'))
    if q:
        qs = qs.filter(Q(numero__icontains=q) | Q(cliente__nombre__icontains=q) | Q(ubicacion__icontains=q))
    if orden.lstrip('-') in ORDEN_FIELDS:
        qs = qs.order_by(orden, 'numero')

    paginator = Paginator(qs, 8)
    page_obj = paginator.get_page(page)
    return {
        'meters': page_obj.object_list, 'page_obj': page_obj, 'paginator': paginator,
        'list_url': reverse('meter_list'), 'orden': orden,
        'querystring': urlencode({k: v for k, v in {'q': q, 'orden': orden}.items() if v}),
    }


@admin_required
def meter_list(request):
    q, orden, page = _list_params(request.GET)
    context = _meters_context(q, orden, page)
    if is_htmx(request):
        return render(request, 'organisms/meters_table.html', context)
    context.update({'active': 'meters', 'q': q})
    return render(request, 'pages/meters.html', context)


def _modal_ctx(meter=None, error=None, q='', orden='numero', page=1):
    reemplaza_actual = Medidor.objects.filter(reemplazado_por=meter).first() if meter and meter.pk else None
    medidores_baja = Medidor.objects.filter(estado=Medidor.Estado.BAJA).filter(
        Q(reemplazado_por__isnull=True) | Q(pk=reemplaza_actual.pk if reemplaza_actual else None)
    ).exclude(pk=meter.pk if meter else None).select_related('cliente')
    return {
        'meter': meter, 'error': error,
        'estado_options': ESTADO_OPTIONS, 'tipos_sugeridos': TIPOS_SUGERIDOS,
        'clientes_options': Cliente.objects.filter(activo=True).order_by('nombre'),
        'medidores_baja_disponibles': medidores_baja, 'reemplaza_actual': reemplaza_actual,
        'q': q, 'orden': orden, 'page': page,
    }


@admin_required
def meter_new(request):
    q, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/meter_modal.html', _modal_ctx(q=q, orden=orden, page=page))


@admin_required
def meter_edit(request, pk):
    meter = get_object_or_404(Medidor, pk=pk)
    q, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/meter_modal.html', _modal_ctx(meter, q=q, orden=orden, page=page))


def _save_meter(request, meter):
    is_new = meter.pk is None
    meter.numero = request.POST.get('numero', '').strip()
    meter.tipo = request.POST.get('tipo', '').strip() or 'Convencional'
    meter.estado = request.POST.get('estado', Medidor.Estado.ACTIVO)
    meter.ubicacion = request.POST.get('ubicacion', '').strip()
    cliente_id = request.POST.get('cliente_id')
    if not meter.numero or not cliente_id:
        raise ValueError('N° de contador y cliente asociado son obligatorios.')
    meter.cliente = get_object_or_404(Cliente, pk=cliente_id)
    if is_new:
        # Only settable at creation (e.g. when replacing a decommissioned meter with a
        # new physical device): editing an existing meter's readings belongs to the
        # dedicated "Registrar lectura" flow, which correctly rolls lectura_anterior forward.
        try:
            lectura_inicial = int(request.POST.get('lectura_inicial') or 0)
            if lectura_inicial < 0:
                raise ValueError
        except ValueError:
            raise ValueError('La lectura inicial debe ser un número válido.')
        meter.lectura_anterior = lectura_inicial
        meter.lectura_actual = lectura_inicial
    meter.full_clean(validate_unique=False)
    meter.save()

    reemplaza_id = request.POST.get('reemplaza_a_id', '').strip()
    # Clear any stale link from a meter that used to point here (dropdown changed away),
    # then set the new one if chosen. Both scoped to BAJA meters only, matching the form.
    Medidor.objects.filter(reemplazado_por=meter, estado=Medidor.Estado.BAJA).exclude(
        pk=reemplaza_id or None
    ).update(reemplazado_por=None)
    if reemplaza_id:
        Medidor.objects.filter(pk=reemplaza_id, estado=Medidor.Estado.BAJA).update(reemplazado_por=meter)


def _table_response(request, toast=None, tone='success'):
    q, orden, page = _list_params(request.POST)
    html = render(request, 'organisms/meters_table.html', _meters_context(q, orden, page)).content.decode()
    html += OOB_CLOSE_MODAL
    if toast:
        html += oob_toast(toast, tone)
    return HttpResponse(html)


@admin_required
def meter_create(request):
    meter = Medidor()
    q, orden, page = _list_params(request.POST)
    try:
        _save_meter(request, meter)
    except (ValueError, IntegrityError) as exc:
        error = 'Ya existe un medidor con ese número de contador.' if isinstance(exc, IntegrityError) else str(exc)
        return modal_response(request, 'organisms/meter_modal.html', _modal_ctx(None, error, q, orden, page))
    Auditoria.registrar(request.user, 'Medidores', f'Creó el medidor {meter.numero}')
    return _table_response(request, toast='Medidor creado.')


@admin_required
def meter_update(request, pk):
    meter = get_object_or_404(Medidor, pk=pk)
    q, orden, page = _list_params(request.POST)
    try:
        _save_meter(request, meter)
    except (ValueError, IntegrityError) as exc:
        error = 'Ya existe un medidor con ese número de contador.' if isinstance(exc, IntegrityError) else str(exc)
        return modal_response(request, 'organisms/meter_modal.html', _modal_ctx(meter, error, q, orden, page))
    Auditoria.registrar(request.user, 'Medidores', f'Editó el medidor {meter.numero}')
    return _table_response(request, toast='Medidor actualizado.')


@admin_required
def meter_baja(request, pk):
    meter = get_object_or_404(Medidor, pk=pk)
    meter.estado = Medidor.Estado.BAJA
    meter.save(update_fields=['estado'])
    Auditoria.registrar(request.user, 'Medidores', f'Dio de baja el medidor {meter.numero}')
    return _table_response(request, toast='Medidor dado de baja. Ya no se facturará en próximos periodos.')


@admin_required
def meter_delete(request, pk):
    meter = get_object_or_404(Medidor, pk=pk)
    try:
        numero = meter.numero
        meter.delete()
        Auditoria.registrar(request.user, 'Medidores', f'Eliminó el medidor {numero}')
        return _table_response(request, toast='Medidor eliminado.')
    except ProtectedError:
        return _table_response(
            request, toast='No se puede eliminar: el medidor tiene facturas asociadas.', tone='danger',
        )


@admin_required
def meter_reading(request, pk):
    meter = get_object_or_404(Medidor, pk=pk)
    if request.method == 'POST':
        q, orden, page = _list_params(request.POST)
        try:
            nueva = int(request.POST.get('lectura_actual'))
        except (TypeError, ValueError):
            return modal_response(request, 'organisms/reading_modal.html', {
                'meter': meter, 'error': 'Ingrese una lectura válida.', 'q': q, 'orden': orden, 'page': page,
            })
        if nueva < meter.lectura_actual:
            return modal_response(request, 'organisms/reading_modal.html', {
                'meter': meter, 'error': 'La lectura actual no puede ser menor que la anterior.',
                'q': q, 'orden': orden, 'page': page,
            })
        meter.lectura_anterior = meter.lectura_actual
        meter.lectura_actual = nueva
        meter.save(update_fields=['lectura_anterior', 'lectura_actual'])
        Auditoria.registrar(
            request.user, 'Medidores',
            f'Registró lectura {nueva} para el medidor {meter.numero} (consumo {meter.consumo_actual} m³)',
        )
        return _table_response(request, toast='Lectura registrada.')
    q, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/reading_modal.html', {'meter': meter, 'q': q, 'orden': orden, 'page': page})


@admin_required
def meter_correct_reading(request, pk):
    """Freely overwrite both readings on an existing meter -- unlike "Registrar
    lectura" (which only ever moves forward), this can fix a typo in either
    value. Admin-only (like the rest of Medidores) and requires a justification,
    same accountability bar as anular_pago, since it silently rewrites billing
    history without going through the normal period/reading lifecycle."""
    meter = get_object_or_404(Medidor, pk=pk)
    if request.method == 'POST':
        q, orden, page = _list_params(request.POST)
        motivo = request.POST.get('motivo', '').strip()
        ctx = {'meter': meter, 'q': q, 'orden': orden, 'page': page, 'motivo': motivo}
        try:
            nueva_anterior = int(request.POST.get('lectura_anterior'))
            nueva_actual = int(request.POST.get('lectura_actual'))
            if nueva_anterior < 0 or nueva_actual < 0:
                raise ValueError
        except (TypeError, ValueError):
            ctx['error'] = 'Ingrese lecturas válidas.'
            return modal_response(request, 'organisms/correct_reading_modal.html', ctx)
        if nueva_actual < nueva_anterior:
            ctx['error'] = 'La lectura actual no puede ser menor que la anterior.'
            return modal_response(request, 'organisms/correct_reading_modal.html', ctx)
        if not motivo:
            ctx['error'] = 'Indique el motivo de la corrección.'
            return modal_response(request, 'organisms/correct_reading_modal.html', ctx)
        anterior_previo, actual_previo = meter.lectura_anterior, meter.lectura_actual
        meter.lectura_anterior = nueva_anterior
        meter.lectura_actual = nueva_actual
        meter.save(update_fields=['lectura_anterior', 'lectura_actual'])
        Auditoria.registrar(
            request.user, 'Medidores',
            f'Corrigió la lectura del medidor {meter.numero}: '
            f'anterior {anterior_previo}→{nueva_anterior}, actual {actual_previo}→{nueva_actual}. '
            f'Motivo: {motivo}',
        )
        return _table_response(request, toast='Lectura corregida.')
    q, orden, page = _list_params(request.GET)
    return modal_response(request, 'organisms/correct_reading_modal.html', {
        'meter': meter, 'q': q, 'orden': orden, 'page': page,
    })
