"""Bulk-register full payments for the currently open period's invoices,
except clients on the utility's own "morosos" (delinquent) reference list --
see USUARIOS MOROSOS ....xlsx. That spreadsheet is otherwise unrelated to
the main billing workbook: its most recent sheet is the source of truth for
"who did NOT pay this period"; everyone else in the open period is assumed
to have paid in full.

Matches by this invoice's own medidor numero (normalized) only. Matching by
client name was tried previously and dropped: a client with more than one
meter/invoice would have every one of their invoices excluded by a single
name match, even when only one of their meters was actually delinquent.

No real payment date exists in either source, so today's date is used as
the registration date -- this is a catch-up data entry, not a historical
record of when each client actually paid.
"""
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from billing import services
from billing.models import Auditoria, Factura, Periodo

DEFAULT_PATH = Path.home() / 'Downloads' / 'USUARIOS MOROSOS 15-01-2018.xlsx'


def _norm(s):
    return ' '.join(str(s or '').strip().lower().split())


class Command(BaseCommand):
    help = ('Registra el pago total de las facturas del periodo abierto, excepto los '
            'clientes que aparezcan en la hoja mas reciente del archivo de morosos.')

    def add_arguments(self, parser):
        parser.add_argument('--path', default=str(DEFAULT_PATH))
        parser.add_argument('--sheet', default=None, help='Nombre de hoja a usar (por defecto, la última).')
        parser.add_argument('--metodo', default='Efectivo')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        path = Path(options['path'])
        if not path.exists():
            raise CommandError(f'No se encontró el archivo: {path}')

        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        sheet_name = options['sheet'] or wb.sheetnames[-1]
        ws = wb[sheet_name]

        excluidos_medidor = set()
        detalle_excluidos = []
        for row in ws.iter_rows(min_row=1, values_only=True):
            if row[0] is None:
                continue
            nombre, medidor = row[0], row[1]
            if medidor:
                excluidos_medidor.add(_norm(medidor))
            detalle_excluidos.append((str(nombre).strip(), str(medidor).strip() if medidor else '—'))

        self.stdout.write(f'Hoja de morosos usada: "{sheet_name}" ({len(detalle_excluidos)} clientes excluidos)')

        periodo = Periodo.objects.filter(estado=Periodo.Estado.ABIERTO).first()
        if periodo is None:
            raise CommandError('No hay un periodo abierto.')
        self.stdout.write(f'Periodo abierto: {periodo.nombre}')

        pagados, excluidos, ya_pagados = [], [], []
        for factura in Factura.objects.filter(periodo=periodo).select_related('cliente', 'medidor').prefetch_related(
            'pagos',
        ):
            if factura.pagos.filter(estado='APL').exists():
                ya_pagados.append(factura)
                continue
            # Matched by this invoice's own meter only -- matching by client name as a
            # fallback previously over-excluded clients with more than one meter/invoice
            # (a name match would exclude ALL of their invoices, not just the delinquent one).
            medidor_key = _norm(factura.medidor.numero)
            if medidor_key in excluidos_medidor:
                excluidos.append(factura)
                continue
            pagados.append(factura)

        total = sum(f.total() for f in pagados)
        self.stdout.write(self.style.SUCCESS(
            f'\nA pagar: {len(pagados)} facturas · ${total:,.0f}'.replace(',', '.')
        ))
        self.stdout.write(f'Excluidos (en la lista de morosos): {len(excluidos)}')
        for f in excluidos:
            self.stdout.write(f'  - {f.cliente.nombre} ({f.numero}) saldo {f.saldo():,.0f}'.replace(',', '.'))
        if ya_pagados:
            self.stdout.write(f'Ya tenían un pago aplicado (se omiten): {len(ya_pagados)}')

        encontrados_medidor = {
            _norm(f.medidor.numero) for f in Factura.objects.filter(periodo=periodo).select_related('medidor')
        }
        no_encontrados = excluidos_medidor - encontrados_medidor
        if no_encontrados:
            self.stdout.write(self.style.WARNING(
                f'\nAviso: {len(no_encontrados)} medidores de la lista de morosos no se encontraron '
                f'entre las facturas del periodo abierto (revisar manualmente): {sorted(no_encontrados)}'
            ))

        if options['dry_run']:
            self.stdout.write(self.style.WARNING('\n--dry-run: no se registró ningún pago.'))
            return

        with transaction.atomic():
            hoy = timezone.localdate()
            for factura in pagados:
                services.registrar_pago(
                    factura, factura.total(), 'TOT', options['metodo'], hoy, usuario=None,
                )
            Auditoria.registrar(
                None, 'Pagos',
                f'Registro masivo: {len(pagados)} facturas pagadas del periodo {periodo.nombre} '
                f'({len(excluidos)} excluidas por estar en la lista de morosos).',
            )

        self.stdout.write(self.style.SUCCESS(f'\nListo: {len(pagados)} pagos registrados.'))
