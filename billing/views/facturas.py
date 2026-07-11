from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from accounts.permissions import admin_required
from .. import services
from ..models import Auditoria, Configuracion, Factura, Periodo
from ..pdf_factura import build_factura_pdf, build_facturas_pdf
from ..presenters import factura_detalle, factura_row
from ._util import OOB_CLOSE_MODAL, is_htmx, modal_response, oob_toast

ESTADO_FILTROS = [
    ('todas', 'Todas'), ('PAG', 'Pagadas'), ('PEN', 'Pendientes'), ('VEN', 'Vencidas'),
]

ORDEN_KEYS = {
    'numero': lambda r: r['numero'],
    'cliente': lambda r: r['obj'].cliente.nombre.lower(),
    'periodo': lambda r: r['obj'].periodo.fecha_inicio,
    'consumo': lambda r: r['consumo'],
    'total': lambda r: r['total_raw'],
    'vence': lambda r: r['obj'].fecha_vencimiento,
    'estado': lambda r: r['estado'],
}
ORDEN_DEFAULT = '-vence'


def _sort_rows(filas, orden):
    field = orden.lstrip('-')
    key_fn = ORDEN_KEYS.get(field, ORDEN_KEYS['vence'])
    filas.sort(key=lambda r: (key_fn(r), r['obj'].id), reverse=orden.startswith('-'))


def _source(request):
    """GET for links/search, POST for form submits/mutations -- so the current
    filter/sort/page survives a mutation."""
    return request.POST if request.method == 'POST' else request.GET


def _rows(request):
    src = _source(request)
    q = src.get('q', '').strip()
    estado = src.get('estado', 'todas')
    orden = src.get('orden', ORDEN_DEFAULT)

    qs = Factura.objects.select_related('cliente', 'periodo', 'medidor').prefetch_related('pagos')
    if q:
        qs = qs.filter(
            Q(cliente__nombre__icontains=q) | Q(cliente__documento__icontains=q) |
            Q(numero__icontains=q) | Q(cliente__medidores__numero__icontains=q)
        ).distinct()

    cfg = Configuracion.actual()
    filas = [factura_row(f, cfg) for f in qs]
    if estado != 'todas':
        filas = [r for r in filas if r['estado'] == estado]
    _sort_rows(filas, orden)
    return filas, q, estado, orden


@login_required
def invoice_list(request):
    filas, q, estado, orden = _rows(request)
    total_filtrado = sum(r['total_raw'] for r in filas)

    paginator = Paginator(filas, 8)
    page_obj = paginator.get_page(request.GET.get('page'))
    periodo_actual = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()

    context = {
        'rows': page_obj.object_list, 'page_obj': page_obj, 'paginator': paginator,
        'total_filtrado': total_filtrado, 'orden': orden, 'list_url': reverse('invoice_list'),
    }
    if is_htmx(request):
        return render(request, 'organisms/invoices_table.html', context)
    context.update({
        'active': 'invoices', 'q': q, 'estado': estado, 'estado_filtros': ESTADO_FILTROS,
        'periodo_actual': periodo_actual,
    })
    return render(request, 'pages/invoices.html', context)


@login_required
def invoice_generate_modal(request):
    periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
    if periodo is None:
        return HttpResponse(oob_toast('No hay un periodo abierto.', 'danger'))
    fecha_sugerida = periodo.fecha_final + timezone.timedelta(days=22)
    return modal_response(request, 'organisms/generate_invoices_modal.html', {
        'periodo': periodo, 'fecha_sugerida': fecha_sugerida,
    })


@login_required
def invoice_generate(request):
    periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
    if periodo is None:
        return HttpResponse(oob_toast('No hay un periodo abierto.', 'danger') + _table_fragment(request))
    fecha_vencimiento = parse_date(request.POST.get('fecha_vencimiento', ''))
    if fecha_vencimiento is None:
        return HttpResponse(oob_toast('Indique una fecha de pago válida.', 'danger') + _table_fragment(request))
    creadas = services.generar_facturas_periodo(periodo, usuario=request.user, fecha_vencimiento=fecha_vencimiento)
    toast = f'Se generaron {len(creadas)} facturas del periodo {periodo.nombre}, con fecha de pago {fecha_vencimiento.strftime("%d/%m/%Y")}.' if creadas \
        else 'No había clientes pendientes de facturar en este periodo.'
    html = oob_toast(toast) + _table_fragment(request)
    html += OOB_CLOSE_MODAL
    return HttpResponse(html)


def _table_fragment(request):
    filas, _, _, orden = _rows(request)
    total_filtrado = sum(r['total_raw'] for r in filas)
    paginator = Paginator(filas, 8)
    page_obj = paginator.get_page(1)
    html = render(request, 'organisms/invoices_table.html', {
        'rows': page_obj.object_list, 'page_obj': page_obj, 'paginator': paginator,
        'total_filtrado': total_filtrado, 'orden': orden, 'list_url': reverse('invoice_list'), 'oob': True,
    }).content.decode()
    return html


@admin_required
def invoice_delete(request, numero):
    """Delete one invoice so its meter becomes eligible again for "Generar
    facturas del periodo" -- the only way to pick up a reading corrected (or a
    meter/client added) after that invoice was already generated, since
    generation skips any meter that already has one for the period.
    Blocked if the invoice already has a payment (anular it first).
    Admin-only: an irreversible, per-meter billing action."""
    factura = get_object_or_404(Factura.objects.select_related('medidor'), numero=numero)
    try:
        with transaction.atomic():
            medidor = factura.medidor
            medidor.lectura_anterior = factura.lectura_anterior
            medidor.save(update_fields=['lectura_anterior'])
            factura.delete()
        Auditoria.registrar(request.user, 'Facturación', f'Eliminó la factura {numero} para regenerarla')
        toast = f'Factura {numero} eliminada. Use "Generar facturas del periodo" para volver a crearla.'
        return HttpResponse(oob_toast(toast) + _table_fragment(request))
    except ProtectedError:
        toast = 'No se puede eliminar: la factura tiene un pago registrado. Anule el pago primero.'
        return HttpResponse(oob_toast(toast, 'danger') + _table_fragment(request))


@admin_required
def invoice_delete_periodo(request):
    """Bulk-undo "Generar facturas del periodo": delete every invoice of the
    currently open period so it can be regenerated (e.g. with a different
    fecha de pago, or after fixing readings). Same per-invoice rules as
    invoice_delete (rollback lectura_anterior, skip if it has a payment) --
    just applied to the whole period at once. Admin-only, same as deleting a
    single invoice."""
    periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
    if periodo is None:
        return HttpResponse(oob_toast('No hay un periodo abierto.', 'danger') + _table_fragment(request))

    facturas = list(Factura.objects.filter(periodo=periodo).select_related('medidor').prefetch_related('pagos'))
    eliminadas = 0
    conservadas = 0
    with transaction.atomic():
        for factura in facturas:
            if factura.pagos.exists():
                conservadas += 1
                continue
            medidor = factura.medidor
            medidor.lectura_anterior = factura.lectura_anterior
            medidor.save(update_fields=['lectura_anterior'])
            factura.delete()
            eliminadas += 1

    Auditoria.registrar(
        request.user, 'Facturación',
        f'Eliminó {eliminadas} facturas del periodo {periodo.nombre} para regenerarlas',
    )
    if eliminadas and conservadas:
        toast = f'Se eliminaron {eliminadas} facturas de {periodo.nombre}. {conservadas} se conservaron por tener pagos registrados.'
    elif eliminadas:
        toast = f'Se eliminaron las {eliminadas} facturas de {periodo.nombre}.'
    else:
        toast = 'No se eliminó ninguna factura: todas tienen pagos registrados.'
    tone = 'success' if eliminadas else 'danger'
    html = oob_toast(toast, tone) + _table_fragment(request)
    html += OOB_CLOSE_MODAL
    return HttpResponse(html)


@admin_required
def invoice_delete_periodo_modal(request):
    periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
    if periodo is None:
        return HttpResponse(oob_toast('No hay un periodo abierto.', 'danger'))
    total = Factura.objects.filter(periodo=periodo).count()
    con_pago = Factura.objects.filter(periodo=periodo, pagos__isnull=False).distinct().count()
    return modal_response(request, 'organisms/delete_period_invoices_modal.html', {
        'periodo': periodo, 'total': total, 'con_pago': con_pago,
    })


@login_required
def invoice_detail(request, numero):
    try:
        factura = Factura.objects.select_related('cliente', 'periodo').prefetch_related('pagos').get(numero=numero)
    except Factura.DoesNotExist:
        raise Http404
    inv = factura_detalle(factura)
    return render(request, 'organisms/invoice_detail.html', {'inv': inv})


@login_required
def invoice_pdf_lote(request):
    """Combined PDF (one page per invoice) of whatever the current filters
    (q/estado) match -- defaults to the open period's invoices when no
    filter is given, since that's the common "print this batch" case."""
    q = request.GET.get('q', '').strip()
    estado = request.GET.get('estado', 'todas')
    if not q and estado == 'todas':
        periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
        if periodo is None:
            messages.error(request, 'No hay un periodo abierto para imprimir.')
            return redirect('invoice_list')
        facturas = list(
            Factura.objects.filter(periodo=periodo).select_related('cliente', 'periodo', 'medidor')
            .prefetch_related('pagos')
        )
        nombre_archivo = f'Facturas {periodo.nombre}.pdf'
    else:
        filas, _, _, _ = _rows(request)
        facturas = [r['obj'] for r in filas]
        nombre_archivo = 'Facturas.pdf'

    if not facturas:
        messages.error(request, 'No hay facturas para imprimir con estos filtros.')
        return redirect('invoice_list')

    facturas.sort(key=lambda f: (f.cliente.nombre.lower(), f.numero))
    pdf_bytes = build_facturas_pdf(facturas)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{nombre_archivo}"'
    return response


@login_required
def invoice_pdf(request, numero):
    try:
        factura = Factura.objects.select_related('cliente', 'periodo', 'medidor').prefetch_related(
            'pagos',
        ).get(numero=numero)
    except Factura.DoesNotExist:
        raise Http404
    pdf_bytes = build_factura_pdf(factura)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{factura.numero}.pdf"'
    return response
