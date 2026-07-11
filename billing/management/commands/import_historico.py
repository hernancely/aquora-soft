"""Import the real historical billing spreadsheet (2019-2025) into the app.

The workbook has one sheet per semester ('Enero-Junio'/'Julio-Diciembre').
Two sheets ('Fact Dic-19' and 'fact No 2') are exact duplicates of the same
period -- only 'fact No 2' is imported. Column names vary slightly in
capitalization/spacing across sheets (the file was hand-maintained for years),
so headers are matched case/whitespace-insensitively.

The sheet's own 'periodo' columns are unreliable (several sheets carry stale
copy-pasted dates), so canonical period labels/date ranges are hardcoded here
from the sheet names instead.

Every row in the spreadsheet is marked 'P' (paid), including in the most
recent sheet -- but for that last, current period this app should NOT assume
payment: the point of importing it is to load real pending invoices into
Facturas/Pagos so staff can register the actual collections through the app.
So every period except PERIODO_ACTUAL is closed and paid off (for whatever
this app's own calcular_factura computes under the imported tariff -- the
sheet's noted total used a different, narrower subsidy rule, see below);
PERIODO_ACTUAL is left open with its invoices loaded and unpaid.

Discount-rule note: the legacy sheet applied its 70% discount only to
cargo fijo + tramo basico, not the full subtotal, unlike
billing.services.calcular_factura (discount on the full subtotal, per the
project spec). Historical invoices are paid off under the app's own rule
rather than the sheet's noted total, so the ledger is internally consistent
with the live system from day one.
"""
from datetime import date, timedelta
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from billing.models import Auditoria, Cliente, Configuracion, Factura, Medidor, Pago, Periodo

DEFAULT_PATH = Path.home() / 'Downloads' / 'BASE FACT JUNIO DE 2019 (Autoguardado) (1).xlsx'

# (sheet_name, periodo nombre, fecha_inicio, fecha_final) -- closed, paid off.
PERIODOS_HISTORICOS = [
    ('Tabla fact jun2019', 'Enero-Junio 2019', date(2019, 1, 1), date(2019, 6, 30)),
    ('fact No 2', 'Julio-Diciembre 2019', date(2019, 7, 1), date(2019, 12, 31)),
    ('FACT JUN-2020', 'Enero-Junio 2020', date(2020, 1, 1), date(2020, 6, 30)),
    ('FACT DIC-2020', 'Julio-Diciembre 2020', date(2020, 7, 1), date(2020, 12, 31)),
    ('FACT JUNIO 2021', 'Enero-Junio 2021', date(2021, 1, 1), date(2021, 6, 30)),
    ('FACT JUNIO  2022', 'Enero-Junio 2022', date(2022, 1, 1), date(2022, 6, 30)),
    ('FACT DIC 2022', 'Julio-Diciembre 2022', date(2022, 7, 1), date(2022, 12, 31)),
    ('FACT JUN 2023', 'Enero-Junio 2023', date(2023, 1, 1), date(2023, 6, 30)),
    ('FACT DIC 2023', 'Julio-Diciembre 2023', date(2023, 7, 1), date(2023, 12, 31)),
    ('FACT JUNIO 2024', 'Enero-Junio 2024', date(2024, 1, 1), date(2024, 6, 30)),
    ('FACT DIC 2024', 'Julio-Diciembre 2024', date(2024, 7, 1), date(2024, 12, 31)),
    ('FACT JUNIO 2025', 'Enero-Junio 2025', date(2025, 1, 1), date(2025, 6, 30)),
]

# The latest billing run: loaded as the single OPEN period, invoices created
# but left unpaid so real collections can be registered through Pagos.
PERIODO_ACTUAL = ('FACT DIC 2025', 'Julio-Diciembre 2025', date(2025, 7, 1), date(2025, 12, 31))

# Tariff derived from the spreadsheet itself (see command docstring):
# cargo fijo and a flat $/m3 rate constant across every period in the file.
TARIFA_HISTORICA = dict(
    cargo_fijo=17328, subsidio_pct=70, lim_basico=66, lim_complementario=132,
    precio_basico=103, precio_complementario=103, precio_suntuario=103,
)


def _header_index(header, *names):
    norm = {(h or '').strip().lower(): i for i, h in enumerate(header)}
    for name in names:
        key = name.strip().lower()
        if key in norm:
            return norm[key]
    return None


class Command(BaseCommand):
    help = 'Importa clientes, medidores, periodos y facturas históricas desde la planilla de Excel del acueducto.'

    def add_arguments(self, parser):
        parser.add_argument('--path', default=str(DEFAULT_PATH))

    def handle(self, *args, **options):
        path = Path(options['path'])
        if not path.exists():
            raise CommandError(f'No se encontró el archivo: {path}')

        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)

        cfg = Configuracion.actual()
        for field, value in TARIFA_HISTORICA.items():
            setattr(cfg, field, value)
        cfg.save()

        self.recibo_seq = Pago.objects.count()
        total_facturas = 0
        clientes_periodo_actual = set()

        with transaction.atomic():
            for sheet_name, nombre, inicio, fin in PERIODOS_HISTORICOS:
                n, _ = self._procesar_periodo(
                    wb, cfg, sheet_name, nombre, inicio, fin,
                    estado=Periodo.Estado.CERRADO, crear_pagos=True,
                )
                total_facturas += n

            sheet_name, nombre, inicio, fin = PERIODO_ACTUAL
            n, clientes_periodo_actual = self._procesar_periodo(
                wb, cfg, sheet_name, nombre, inicio, fin,
                estado=Periodo.Estado.ABIERTO, crear_pagos=False,
            )
            total_facturas += n

            Cliente.objects.exclude(id__in=clientes_periodo_actual).update(activo=False)
            Cliente.objects.filter(id__in=clientes_periodo_actual).update(activo=True)

            Auditoria.registrar(
                None, 'Administración',
                f'Importación de datos históricos: {total_facturas} facturas procesadas',
            )

        self.stdout.write(self.style.SUCCESS(
            f'Importación completa: {Cliente.objects.count()} clientes, {Medidor.objects.count()} medidores, '
            f'{Periodo.objects.count()} periodos, {total_facturas} facturas, {Pago.objects.count()} pagos.'
        ))

    def _procesar_periodo(self, wb, cfg, sheet_name, nombre, inicio, fin, estado, crear_pagos):
        """Import one sheet's clients/meters/invoices. Returns (n_facturas, set(cliente_id))."""
        if sheet_name not in wb.sheetnames:
            self.stderr.write(f'Hoja no encontrada, se omite: {sheet_name}')
            return 0, set()

        periodo, _ = Periodo.objects.get_or_create(
            nombre=nombre, fecha_inicio=inicio, fecha_final=fin,
            defaults={'estado': estado},
        )
        if periodo.estado != estado:
            periodo.estado = estado
            periodo.save(update_fields=['estado'])

        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))
        header = rows[0]
        idx = {
            'nombre': _header_index(header, 'NOMBRE'),
            'cedula': _header_index(header, 'CEDULA'),
            'contador': _header_index(header, 'NUMERO CONTADOR'),
            'direccion': _header_index(header, 'direccion'),
            'zona': _header_index(header, 'clientes_zona'),
            'estrato': _header_index(header, 'clientes_estrato'),
            'telefono': _header_index(header, 'clientes_telefono'),
            'fecha_limite': _header_index(header, 'factura_fecha_limite'),
            'subsidio': _header_index(header, 'factura_subsidio'),
            'medidor_tipo': _header_index(header, 'medidor_tipo'),
            'lect_ant': _header_index(header, 'LECTURA ANTERIOR', 'Lectura Anterior'),
            'lect_act': _header_index(header, 'LECTURA ACTUAL', 'Lectura Actual'),
            'deuda': _header_index(header, 'DEUDA ANTERIOR'),
        }

        clientes_periodo = set()
        seq_periodo = 0
        for row in rows[1:]:
            if row[0] is None or row[idx['cedula']] is None:
                continue
            seq_periodo += 1

            documento = str(row[idx['cedula']]).strip()
            nombre_cli = (row[idx['nombre']] or '').strip()
            zona_raw = (row[idx['zona']] or 'Urbano').strip().lower()
            zona = Cliente.Zona.RURAL if zona_raw == 'rural' else Cliente.Zona.URBANO
            estrato = int(row[idx['estrato']] or 3)
            subsidio = str(row[idx['subsidio']] or '').strip().lower() == 'si'
            telefono = row[idx['telefono']]

            cliente, _ = Cliente.objects.update_or_create(
                documento=documento,
                defaults={
                    'nombre': nombre_cli or documento,
                    'tipo_doc': Cliente.TipoDoc.CC,
                    'direccion': (row[idx['direccion']] or '').strip() if idx['direccion'] is not None else '',
                    'telefono': str(telefono).strip() if telefono else '',
                    'zona': zona,
                    'estrato': estrato,
                    'subsidio': subsidio,
                },
            )
            clientes_periodo.add(cliente.id)

            numero_medidor = row[idx['contador']]
            if not numero_medidor:
                continue
            numero_medidor = str(numero_medidor).strip()
            tipo = (row[idx['medidor_tipo']] or 'Convencional').strip().title()
            medidor, _ = Medidor.objects.update_or_create(
                numero=numero_medidor,
                defaults={'cliente': cliente, 'tipo': tipo, 'estado': Medidor.Estado.ACTIVO},
            )
            lect_ant = int(row[idx['lect_ant']] or 0)
            lect_act = int(row[idx['lect_act']] or 0)
            medidor.lectura_anterior = lect_ant
            medidor.lectura_actual = lect_act
            medidor.save(update_fields=['lectura_anterior', 'lectura_actual'])

            deuda = row[idx['deuda']] if idx['deuda'] is not None else None
            deuda = max(0, int(deuda)) if deuda else 0
            fecha_limite = row[idx['fecha_limite']]
            fecha_venc = fecha_limite.date() if hasattr(fecha_limite, 'date') else fin + timedelta(days=22)

            numero_factura = f'FAC-{inicio.year}-{inicio.month:02d}-{seq_periodo:03d}'
            factura, _ = Factura.objects.update_or_create(
                numero=numero_factura,
                defaults={
                    'cliente': cliente, 'medidor': medidor, 'periodo': periodo,
                    'lectura_anterior': lect_ant, 'lectura_actual': lect_act,
                    'deuda_anterior': deuda, 'fecha_vencimiento': fecha_venc,
                },
            )

            if crear_pagos and not factura.pagos.filter(estado=Pago.Estado.APLICADO).exists():
                self.recibo_seq += 1
                Pago.objects.create(
                    recibo=f'REC-{self.recibo_seq:04d}', factura=factura, fecha=fecha_venc,
                    valor=factura.total(cfg), tipo=Pago.Tipo.TOTAL, metodo='Efectivo',
                    estado=Pago.Estado.APLICADO,
                )

        return seq_periodo, clientes_periodo
