"""Render a Factura as a printable PDF -- a literal coordinate-for-coordinate
translation of the acueducto's original JasperReports layout (see
../../FACURA REV2.jrxml), not a reinterpretation. A4, 595x842pt, matching
the .jrxml's pageWidth/pageHeight exactly.

Jasper measures y from the top of the page; ReportLab measures from the
bottom, so every element's y is converted via _base_y(). Static geometry
(boxes/lines/labels) is identical on every invoice and lives in the *_RECTS/
_LINES/_STATIC_TEXTS tables below, copied straight from the .jrxml's
<reportElement> coordinates. Only the dynamic $F{...} fields vary per
invoice -- built in _fields_for().

Two deliberate deviations from the original report, both about *data*, not
layout:
  - "SubTotal" (jrxml field "suma de fijo +basico") is bound here to this
    app's real full subtotal (cargo fijo + all three tramos), not just
    cargo+basico. The original report's own +/+/+/- operator glyphs next to
    that column visually promise "all four tiers summed", but the field
    backing it silently only added two of them -- the same legacy-formula
    bug already documented in billing/management/commands/import_historico.py.
    The glyphs are kept exactly where the original put them; the number
    behind "SubTotal" is now the one the glyphs actually describe.
  - medidor_estado prints as "Activo"/"Dañado"/"En revisión" instead of the
    raw DB integer (1/2/3) the original query returned unformatted.
"""
import math
from io import BytesIO

from reportlab.lib.colors import HexColor, black
from reportlab.pdfgen import canvas

from .models import Configuracion, Factura
from .templatetags.billing_extras import cop

PAGE_W, PAGE_H = 595, 842


def money(v):
    """Jasper's currency mask prints zero as a bare dash."""
    return '$-' if not v else cop(v)


# ---------------------------------------------------------------------
# Static geometry -- identical on every page. (x, y, w, h) in Jasper coords.
# ---------------------------------------------------------------------
RECTS = [
    (115, 4, 322, 117),    # encabezado
    (115, 121, 322, 82),   # usuario
    (115, 203, 322, 112),  # medidor
    (115, 315, 322, 143),  # consumo (outer)
    (115, 315, 322, 16),   # consumo header bar
    (115, 458, 322, 16),   # descripcion header bar
    (115, 474, 322, 139),  # descripcion body
    (115, 613, 322, 117),  # forma de pago
]

LINES = [
    (116, 138, 435, 138, False),  # under Nombre row (usuario)
    (116, 218, 437, 218, False),  # under Serial/Tipo row (medidor)
    (116, 251, 437, 251, False),  # under Periodo row (medidor)
    (315, 493, 316, 596, False),  # vertical divider in descripcion
    (115, 580, 437, 580, False),  # above Total row
    (115, 596, 436, 596, False),  # below Total row
    (115, 629, 437, 629, False),  # above Punto de pago (forma de pago)
    (114, 646, 436, 646, True),   # dashed cut line -> recibo de caja
]

# (x, y, w, h, text, size, bold, underline, align, valign)
STATIC_TEXTS = [
    (119, 4, 135, 20, 'FACTURA DE COBRO', 12, True, False, 'left', 'top'),
    (119, 21, 171, 17, 'ACUEDUCTO EL CHUSCAL', 12, False, False, 'left', 'bottom'),
    (119, 38, 100, 17, 'NIT 900372845-7', 12, False, False, 'left', 'top'),
    (119, 55, 62, 17, 'Factura N°:', 12, False, False, 'left', 'top'),
    (119, 72, 84, 17, 'Total a Pagar:', 12, True, False, 'left', 'top'),
    (119, 89, 74, 16, 'Fecha Limite de Pago:', 12, False, False, 'left', 'top'),
    (119, 105, 132, 16, 'Fecha de Facturacion:', 12, False, False, 'left', 'top'),

    (119, 121, 62, 17, 'USUARIO', 12, True, False, 'left', 'middle'),
    (119, 139, 52, 16, 'Nombre:', 12, True, False, 'left', 'top'),
    (119, 155, 77, 16, 'Identificacion:', 12, False, False, 'left', 'top'),
    (119, 171, 38, 16, 'Zona:', 12, False, False, 'left', 'top'),
    (316, 171, 42, 16, 'Estrato:', 12, False, False, 'left', 'top'),
    (119, 187, 84, 16, 'Direccion:', 12, False, False, 'left', 'top'),

    (119, 203, 60, 16, 'MEDIDOR', 12, True, False, 'left', 'middle'),
    (119, 219, 46, 16, 'Serial:', 12, False, False, 'left', 'top'),
    (291, 219, 44, 16, 'Tipo:', 12, False, False, 'left', 'top'),
    (119, 235, 46, 16, 'Estado:', 12, False, False, 'left', 'top'),
    (119, 251, 135, 16, 'Periodo de Facturacion:', 12, False, False, 'left', 'top'),
    (119, 267, 48, 16, 'Desde:', 12, False, False, 'left', 'top'),
    (263, 267, 78, 16, 'Lect anterior:', 12, False, False, 'left', 'top'),
    (119, 283, 40, 16, 'Hasta:', 12, False, False, 'left', 'top'),
    (263, 283, 78, 16, 'Lect actual:', 12, False, False, 'left', 'top'),
    (119, 299, 84, 16, 'Consumo M³:', 12, False, False, 'left', 'top'),

    (118, 315, 72, 16, 'CONSUMO', 12, True, False, 'left', 'middle'),
    (143, 354, 14, 11, ' M³', 8, False, False, 'left', 'top'),

    (119, 458, 90, 16, 'DESCRIPCION', 12, True, False, 'left', 'middle'),
    (119, 474, 158, 16, 'Cargo Fijo ($2.888 x mes)', 12, False, False, 'left', 'top'),
    (119, 487, 62, 16, 'Consumo', 12, True, False, 'left', 'top'),
    (215, 487, 46, 16, 'M³', 12, False, False, 'center', 'top'),
    (277, 487, 33, 16, '$', 12, False, False, 'center', 'top'),
    (119, 503, 59, 16, 'Basico', 12, False, False, 'left', 'top'),
    (277, 503, 33, 16, '103', 12, False, False, 'center', 'top'),
    (261, 503, 10, 16, 'X', 12, True, False, 'center', 'top'),
    (119, 518, 96, 16, 'Complementario', 12, False, False, 'left', 'top'),
    (277, 518, 32, 16, '103', 12, False, False, 'center', 'top'),
    (261, 518, 10, 16, 'X', 12, True, False, 'center', 'top'),
    (119, 533, 73, 16, 'Suntuario', 12, False, False, 'left', 'top'),
    (277, 533, 33, 16, '103', 12, False, False, 'center', 'top'),
    (261, 533, 10, 16, 'X', 12, True, False, 'center', 'top'),
    (369, 487, 38, 47, '+', 14, True, False, 'center', 'middle'),
    (369, 503, 38, 47, '+', 14, True, False, 'center', 'middle'),
    (369, 519, 38, 47, '+', 14, True, False, 'center', 'middle'),
    (369, 549, 38, 47, '−', 14, True, False, 'center', 'middle'),
    (119, 549, 57, 16, 'SubTotal', 12, True, False, 'left', 'top'),
    (119, 564, 89, 16, 'Menos Subsidio', 12, False, True, 'left', 'top'),
    (118, 581, 47, 16, 'Total', 12, True, False, 'left', 'top'),
    (119, 597, 99, 16, 'Deuda Anterior', 12, False, False, 'left', 'top'),

    (117, 613, 91, 17, 'Forma de pago', 12, True, False, 'left', 'top'),
    (118, 630, 91, 16, 'Punto de pago:', 12, True, False, 'left', 'top'),
    (208, 630, 145, 16, 'Carrera 5 #7-18', 12, False, False, 'center', 'top'),

    (119, 647, 90, 16, 'Recibo de Caja', 12, True, False, 'left', 'top'),
    (245, 647, 65, 17, 'Factura N°', 12, False, False, 'left', 'top'),
    (118, 663, 56, 16, 'Nombre:', 12, True, False, 'left', 'top'),
    (118, 679, 89, 16, 'Paguese hasta:', 12, False, False, 'left', 'top'),
    (118, 695, 206, 16, 'Facturas pendientes por cancelar:', 12, False, False, 'left', 'middle'),
    (117, 711, 184, 16, 'VALOR TOTAL A CANCELAR', 12, True, False, 'left', 'bottom'),
]


def _base_y(y, h, size, valign):
    top = PAGE_H - y
    if valign == 'middle':
        return top - h / 2 - size * 0.32
    if valign == 'bottom':
        return top - h + size * 0.18
    return top - size * 0.8  # top


def _draw_text(c, x, y, w, h, text, size=12, bold=False, underline=False, align='left', valign='top', color=black):
    font = 'Helvetica-Bold' if bold else 'Helvetica'
    c.setFont(font, size)
    c.setFillColor(color)
    by = _base_y(y, h, size, valign)
    if align == 'center':
        c.drawCentredString(x + w / 2, by, text)
    elif align == 'right':
        c.drawRightString(x + w, by, text)
    else:
        c.drawString(x, by, text)
    if underline:
        tw = c.stringWidth(text, font, size)
        if align == 'center':
            ux0 = x + w / 2 - tw / 2
        elif align == 'right':
            ux0 = x + w - tw
        else:
            ux0 = x
        c.setLineWidth(0.6)
        c.line(ux0, by - 1.5, ux0 + tw, by - 1.5)


def _draw_static_geometry(c):
    c.setStrokeColor(HexColor('#334155'))
    for (x, y, w, h) in RECTS:
        c.setLineWidth(0.6)
        c.rect(x, PAGE_H - y - h, w, h, stroke=1, fill=0)
    for (x1, y1, x2, y2, dashed) in LINES:
        if dashed:
            c.setDash(3, 2)
        else:
            c.setDash()
        c.setLineWidth(0.6)
        c.line(x1, PAGE_H - y1, x2, PAGE_H - y2)
    c.setDash()
    for (x, y, w, h, text, size, bold, underline, align, valign) in STATIC_TEXTS:
        _draw_text(c, x, y, w, h, text, size, bold, underline, align, valign)


def _fields_for(factura, cfg):
    """(x, y, w, h, text, size, bold, align, valign) for every $F{...} field,
    at the exact coordinates the original report bound that field to."""
    calc = factura.calculo(cfg)
    cliente = factura.cliente
    medidor = factura.medidor
    periodo = factura.periodo

    # Other invoices still independently owed (a different meter/property, say) PLUS
    # every invoice anywhere in the trasladada_a chain that fed into THIS one's
    # deuda_anterior (Ene-Jun2025 -> Jul-Dic2025 -> this one, say) -- those show as
    # "Trasladada" (not VENCIDA) so they wouldn't otherwise be counted at all, even
    # though they're exactly why deuda_anterior is nonzero.
    vencidas = sum(
        1 for f in cliente.facturas.exclude(pk=factura.pk).prefetch_related('pagos')
        if f.estado_actual(cfg=cfg) == Factura.Estado.VENCIDA
    ) + len(factura.cadena_trasladadas())
    subtotal_real = calc['cargo_fijo'] + calc['costo_basico'] + calc['costo_comp'] + calc['costo_sunt']
    total_pagar = subtotal_real - calc['descuento']  # before deuda anterior

    fields = [
        (182, 55, 89, 16, factura.numero, 12, False, 'left', 'top'),
        (207, 72, 103, 17, cop(calc['total']), 12, True, 'left', 'top'),
        (251, 89, 95, 16, factura.fecha_vencimiento.strftime('%d/%m/%Y'), 12, False, 'left', 'top'),
        (251, 105, 83, 16, periodo.fecha_final.strftime('%d/%m/%Y'), 12, False, 'left', 'top'),

        (178, 139, 175, 16, cliente.nombre, 12, False, 'left', 'top'),
        (334, 139, 100, 20, cliente.get_zona_display(), 12, False, 'left', 'top'),  # stray, unlabeled (matches original)
        (201, 155, 123, 16, cliente.documento, 12, False, 'left', 'top'),
        (159, 171, 95, 16, cliente.get_zona_display(), 12, False, 'left', 'top'),
        (372, 171, 62, 16, str(cliente.estrato), 12, False, 'left', 'top'),
        (216, 187, 106, 16, cliente.direccion or '—', 12, False, 'left', 'top'),

        (165, 219, 86, 16, medidor.numero if medidor else '—', 12, False, 'left', 'top'),
        (353, 219, 81, 16, medidor.tipo if medidor else '—', 12, False, 'left', 'top'),
        (171, 235, 64, 16, medidor.get_estado_display() if medidor else '—', 12, False, 'left', 'top'),
        (254, 251, 153, 16, periodo.nombre, 12, False, 'left', 'top'),
        (171, 267, 90, 16, periodo.fecha_inicio.strftime('%d/%m/%Y'), 12, False, 'left', 'top'),
        (353, 267, 81, 16, str(factura.lectura_anterior), 12, False, 'left', 'top'),
        (171, 283, 90, 16, periodo.fecha_final.strftime('%d/%m/%Y'), 12, False, 'left', 'top'),
        (353, 283, 81, 16, str(factura.lectura_actual), 12, False, 'left', 'top'),
        (208, 299, 93, 16, str(calc['consumo']), 12, False, 'left', 'top'),

        (167, 354, 14, 20, str(calc['consumo']), 8, False, 'left', 'top'),

        (330, 474, 106, 16, cop(calc['cargo_fijo']), 12, False, 'right', 'middle'),
        (215, 503, 46, 16, str(calc['m_basico']), 12, False, 'center', 'top'),
        (328, 502, 106, 16, money(calc['costo_basico']), 12, False, 'right', 'top'),
        (215, 518, 46, 16, str(calc['m_comp']), 12, False, 'center', 'top'),
        (328, 517, 106, 16, money(calc['costo_comp']), 12, False, 'right', 'top'),
        (215, 533, 46, 16, str(calc['m_sunt']), 12, False, 'center', 'top'),
        (328, 533, 106, 16, money(calc['costo_sunt']), 12, False, 'right', 'top'),
        (334, 549, 100, 16, cop(subtotal_real), 12, False, 'right', 'top'),
        (328, 564, 106, 16, money(calc['descuento']), 12, False, 'right', 'top'),
        (328, 580, 106, 16, cop(total_pagar), 12, False, 'right', 'top'),
        (328, 597, 106, 16, money(calc['deuda_anterior']), 12, False, 'right', 'middle'),

        (174, 663, 150, 16, cliente.nombre, 12, False, 'left', 'top'),
        (344, 663, 90, 16, medidor.numero if medidor else '—', 12, False, 'right', 'top'),  # unlabeled (matches original)
        (313, 647, 124, 16, factura.numero, 12, False, 'right', 'middle'),
        (208, 679, 101, 16, factura.fecha_vencimiento.strftime('%d/%m/%Y'), 12, False, 'left', 'top'),
        (308, 695, 33, 16, str(vencidas), 12, False, 'left', 'middle'),
        (341, 695, 93, 16, money(calc['deuda_anterior']), 12, False, 'right', 'middle'),
        (301, 711, 133, 16, cop(calc['total']), 12, True, 'right', 'bottom'),
    ]
    return fields


def _round_up_axis_max(v):
    """Smallest 'nice' (1/2/5 x 10^n) number >= v, for chart gridlines."""
    if v <= 0:
        return 100
    exp = 10 ** math.floor(math.log10(v))
    for step in (1, 2, 5, 10):
        candidate = step * exp
        if candidate >= v:
            return candidate
    return 10 * exp


def _draw_chart(c, factura):
    """Placeholder for the original's stackedBarChart (188,354,200,100):
    it was bound to an empty dataset in the source report, so this draws
    a simple axis + single bar for the current reading instead."""
    x, y, w, h = 188, 354, 200, 100
    top = PAGE_H - y
    bottom = top - h
    axis_max = _round_up_axis_max(factura.lectura_actual or 1)

    c.setStrokeColor(HexColor('#94a3b8'))
    c.setLineWidth(0.5)
    c.rect(x, bottom, w, h, stroke=1, fill=0)
    for frac in (0, 0.5, 1):
        gy = bottom + h * frac
        c.line(x, gy, x + w, gy)
        c.setFont('Helvetica', 6)
        c.setFillColor(HexColor('#64748b'))
        label = f'{axis_max * frac:,.0f}'.replace(',', '.')
        # drawn just inside the chart's own box, not to its left, so it
        # never collides with the "M³ [consumo]" annotation outside the box
        c.drawString(x + 3, gy + 2, label)

    bar_frac = min(1, (factura.lectura_actual or 0) / axis_max)
    c.setFillColor(HexColor('#1d4e89'))
    c.rect(x + w * 0.4, bottom, w * 0.2, h * bar_frac, stroke=0, fill=1)


def _draw_factura_page(c, factura, cfg):
    _draw_static_geometry(c)
    _draw_chart(c, factura)
    for (x, y, w, h, text, size, bold, align, valign) in _fields_for(factura, cfg):
        _draw_text(c, x, y, w, h, text, size, bold, False, align, valign)
    c.showPage()


def build_factura_pdf(factura, cfg=None):
    """Single-invoice PDF (one page)."""
    cfg = cfg or Configuracion.actual()
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H))
    c.setTitle(factura.numero)
    _draw_factura_page(c, factura, cfg)
    c.save()
    buf.seek(0)
    return buf.read()


def build_facturas_pdf(facturas, cfg=None):
    """Multiple invoices merged into one PDF, one page each -- for batch printing."""
    cfg = cfg or Configuracion.actual()
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H))
    c.setTitle('Facturas')
    for factura in facturas:
        _draw_factura_page(c, factura, cfg)
    c.save()
    buf.seek(0)
    return buf.read()
