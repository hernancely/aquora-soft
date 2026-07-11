"""Rebuild the 2025-2026 billing history from a clean database, going through
the real period lifecycle (billing.services.abrir_periodo / cerrar_periodo /
registrar_pago) instead of writing rows directly, so the same code path
production staff use is what generates this data.

Replaces the previous approach (management command import_historico +
registrar_pagos_periodo_abierto run against whatever period happened to be
open) after it produced incorrect payment records for Julio-Diciembre 2025:
that flow bulk-paid the open period's invoices excluding a "morosos" list
matched by name/meter, and something in that matching silently left some
invoices in the wrong paid/unpaid state.

This command intentionally does NOT touch 2019-2024: the project decided to
start the ledger clean from 2025 rather than carry the old data forward.

Steps:
  1. Enero-Junio 2025 ('FACT JUNIO 2025' sheet): open, load clients/meters/
     readings, close (generates invoices), pay every invoice in full --
     the sheet itself says everyone paid and nothing in this run disputes it.
  2. Julio-Diciembre 2025 ('FACT DIC 2025' sheet): open, load readings,
     close, then pay every invoice EXCEPT clients on the most recent sheet
     of the separate morosos workbook (who did not pay the December 2025
     invoice) -- this is the step the user asked to redo correctly.
  3. Enero-Junio 2026: open (no invoices generated -- this mirrors the
     pre-rebuild state, where that period was still being read), and the
     meter readings already entered for it (which exist ONLY in the database,
     not in any spreadsheet) are restored from a CSV snapshot taken before
     the database was wiped.

fecha_vencimiento: cerrar_periodo() stamps a generic +22-day due date, but
the real due dates recorded in the spreadsheet vary per invoice, so after
each close this command patches factura.fecha_vencimiento from the sheet's
own 'factura_fecha_limite' column (same as the old import_historico.py did).
"""
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Usuario
from billing import services
from billing.models import Cliente, Configuracion, Factura, Medidor, Periodo

BASE_PATH = Path.home() / 'Downloads' / 'BASE FACT JUNIO DE 2019 (Autoguardado) (1).xlsx'
MOROSOS_PATH = Path.home() / 'Downloads' / 'USUARIOS MOROSOS 15-01-2018.xlsx'
MOROSOS_SHEET = 'DEUDORES A JUNIO 30 2026'

PERIODOS = [
    # (sheet, nombre, fecha_inicio, fecha_final, set_lectura_anterior, pagar_todo)
    ('FACT JUNIO 2025', 'Enero-Junio 2025', '2025-01-01', '2025-06-30', True, True),
    ('FACT DIC 2025', 'Julio-Diciembre 2025', '2025-07-01', '2025-12-31', False, False),
]


def _header_index(header, *names):
    norm = {(h or '').strip().lower(): i for i, h in enumerate(header)}
    for name in names:
        key = name.strip().lower()
        if key in norm:
            return norm[key]
    return None


def _norm(s):
    return ' '.join(str(s or '').strip().lower().split())


class Command(BaseCommand):
    help = 'Reconstruye desde cero el historial 2025-2026 usando el ciclo de vida real de periodos.'

    def add_arguments(self, parser):
        parser.add_argument('--base-path', default=str(BASE_PATH))
        parser.add_argument('--morosos-path', default=str(MOROSOS_PATH))
        parser.add_argument('--morosos-sheet', default=MOROSOS_SHEET)
        parser.add_argument('--lecturas-2026-csv', default=None,
                             help='CSV de respaldo (medidor_numero,cliente_documento,lectura_anterior,lectura_actual)')

    def handle(self, *args, **options):
        base_path = Path(options['base_path'])
        morosos_path = Path(options['morosos_path'])
        if not base_path.exists():
            raise CommandError(f'No se encontró: {base_path}')
        if not morosos_path.exists():
            raise CommandError(f'No se encontró: {morosos_path}')

        self.admin = Usuario.objects.filter(rol=Usuario.Rol.ADMIN).first()
        wb = openpyxl.load_workbook(base_path, data_only=True, read_only=True)
        cfg = Configuracion.actual()

        with transaction.atomic():
            self._procesar_periodo(wb, cfg, *PERIODOS[0])
            self._procesar_periodo_con_morosos(wb, cfg, morosos_path, options['morosos_sheet'], *PERIODOS[1])
            self._abrir_periodo_2026(options['lecturas_2026_csv'])

        self.stdout.write(self.style.SUCCESS(
            f'\nListo: {Cliente.objects.count()} clientes, {Medidor.objects.count()} medidores, '
            f'{Periodo.objects.count()} periodos, {Factura.objects.count()} facturas.'
        ))

    # -- sheet parsing -----------------------------------------------------

    def _leer_hoja(self, wb, sheet_name):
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
            'subsidio': _header_index(header, 'factura_subsidio'),
            'medidor_tipo': _header_index(header, 'medidor_tipo'),
            'lect_ant': _header_index(header, 'Lectura Anterior'),
            'lect_act': _header_index(header, 'Lectura Actual'),
            'fecha_limite': _header_index(header, 'factura_fecha_limite'),
        }
        registros = []
        for row in rows[1:]:
            if row[0] is None or row[idx['cedula']] is None:
                continue
            registros.append({
                'documento': str(row[idx['cedula']]).strip(),
                'nombre': (row[idx['nombre']] or '').strip(),
                'direccion': (row[idx['direccion']] or '').strip() if idx['direccion'] is not None else '',
                'zona': (row[idx['zona']] or 'Urbano').strip().lower(),
                'estrato': int(row[idx['estrato']] or 3),
                'telefono': row[idx['telefono']],
                'subsidio': str(row[idx['subsidio']] or '').strip().lower() == 'si',
                'contador': str(row[idx['contador']]).strip() if row[idx['contador']] else None,
                'medidor_tipo': (row[idx['medidor_tipo']] or 'Convencional').strip().title(),
                'lect_ant': int(row[idx['lect_ant']] or 0),
                'lect_act': int(row[idx['lect_act']] or 0),
                'fecha_limite': row[idx['fecha_limite']],
            })
        return registros

    def _upsert_clientes_medidores(self, registros, set_lectura_anterior):
        # Keyed by medidor numero, not cliente documento: a client with several
        # properties has one row (and one due date) per meter in the sheet, so
        # keying by documento would silently keep only the last row's date.
        fecha_limite_por_medidor = {}
        for r in registros:
            cliente, _ = Cliente.objects.update_or_create(
                documento=r['documento'],
                defaults={
                    'nombre': r['nombre'] or r['documento'],
                    'tipo_doc': Cliente.TipoDoc.CC,
                    'direccion': r['direccion'],
                    'telefono': str(r['telefono']).strip() if r['telefono'] else '',
                    'zona': Cliente.Zona.RURAL if r['zona'] == 'rural' else Cliente.Zona.URBANO,
                    'estrato': r['estrato'],
                    'subsidio': r['subsidio'],
                    'activo': True,
                },
            )
            if not r['contador']:
                continue
            medidor, _ = Medidor.objects.update_or_create(
                numero=r['contador'],
                defaults={'cliente': cliente, 'tipo': r['medidor_tipo'], 'estado': Medidor.Estado.ACTIVO},
            )
            if r['fecha_limite'] is not None:
                fecha_limite_por_medidor[r['contador']] = (
                    r['fecha_limite'].date() if hasattr(r['fecha_limite'], 'date') else r['fecha_limite']
                )
            update_fields = ['lectura_actual']
            medidor.lectura_actual = r['lect_act']
            if set_lectura_anterior:
                medidor.lectura_anterior = r['lect_ant']
                update_fields.append('lectura_anterior')
            medidor.save(update_fields=update_fields)
        return fecha_limite_por_medidor

    def _patch_fechas_vencimiento(self, periodo, fecha_limite_por_medidor):
        for factura in Factura.objects.filter(periodo=periodo).select_related('medidor'):
            fv = fecha_limite_por_medidor.get(factura.medidor.numero)
            if fv:
                factura.fecha_vencimiento = fv
                factura.save(update_fields=['fecha_vencimiento'])

    # -- periods -------------------------------------------------------

    def _procesar_periodo(self, wb, cfg, sheet_name, nombre, inicio, fin, set_lectura_anterior, pagar_todo):
        from datetime import date
        inicio = date.fromisoformat(inicio)
        fin = date.fromisoformat(fin)

        registros = self._leer_hoja(wb, sheet_name)
        periodo = services.abrir_periodo(nombre, inicio, fin, usuario=self.admin)
        fecha_limite_por_medidor = self._upsert_clientes_medidores(registros, set_lectura_anterior)
        resumen = services.cerrar_periodo(periodo, usuario=self.admin)
        self._patch_fechas_vencimiento(periodo, fecha_limite_por_medidor)

        self.stdout.write(f'{nombre}: {resumen["nuevas"]} facturas generadas.')

        if pagar_todo:
            n = 0
            for factura in Factura.objects.filter(periodo=periodo):
                services.registrar_pago(
                    factura, factura.total(cfg), 'TOT', 'Efectivo',
                    factura.fecha_vencimiento, usuario=self.admin,
                )
                n += 1
            self.stdout.write(self.style.SUCCESS(f'{nombre}: {n} facturas pagadas en su totalidad.'))
        return periodo

    def _procesar_periodo_con_morosos(self, wb, cfg, morosos_path, morosos_sheet, sheet_name, nombre, inicio, fin,
                                       set_lectura_anterior, _pagar_todo):
        periodo = self._procesar_periodo(wb, cfg, sheet_name, nombre, inicio, fin, set_lectura_anterior, False)

        wb_m = openpyxl.load_workbook(morosos_path, data_only=True, read_only=True)
        if morosos_sheet not in wb_m.sheetnames:
            raise CommandError(f'No se encontró la hoja de morosos: {morosos_sheet}')
        ws = wb_m[morosos_sheet]

        excluidos_medidor, detalle = set(), []
        for row in ws.iter_rows(values_only=True):
            if row[0] is None or row[1] is None:
                continue
            nombre_m, medidor_m = row[0], row[1]
            excluidos_medidor.add(_norm(medidor_m))
            detalle.append((str(nombre_m).strip(), str(medidor_m).strip()))

        self.stdout.write(f'Hoja de morosos "{morosos_sheet}": {len(detalle)} clientes excluidos.')

        # Matched by this invoice's own medidor only -- NOT by client name. A name match
        # would exclude every invoice of a client with more than one meter/property, even
        # when only one of their meters is actually on the morosos list (e.g. Victor Julio
        # Carreño has 3 meters; only one of them should be excluded here).
        pagados, excluidos = [], []
        for factura in Factura.objects.filter(periodo=periodo).select_related('medidor', 'cliente'):
            if _norm(factura.medidor.numero) in excluidos_medidor:
                excluidos.append(factura)
            else:
                pagados.append(factura)

        for factura in pagados:
            services.registrar_pago(
                factura, factura.total(cfg), 'TOT', 'Efectivo',
                factura.fecha_vencimiento, usuario=self.admin,
            )

        encontrados_medidor = {
            _norm(f.medidor.numero) for f in Factura.objects.filter(periodo=periodo).select_related('medidor')
        }
        no_encontrados = [d for d in detalle if _norm(d[1]) not in encontrados_medidor]

        self.stdout.write(self.style.SUCCESS(
            f'{nombre}: {len(pagados)} facturas pagadas, {len(excluidos)} dejadas pendientes (morosos).'
        ))
        if no_encontrados:
            self.stdout.write(self.style.WARNING(
                f'Aviso: {len(no_encontrados)} entradas de la lista de morosos no calzaron con ningún medidor '
                f'del periodo (revisar manualmente): {no_encontrados}'
            ))
        return periodo

    def _abrir_periodo_2026(self, lecturas_csv):
        from datetime import date
        periodo = services.abrir_periodo('Enero-Junio 2026', date(2026, 1, 1), date(2026, 6, 30), usuario=self.admin)
        self.stdout.write(f'Enero-Junio 2026: periodo abierto (sin facturas generadas aún).')

        if not lecturas_csv:
            return periodo
        path = Path(lecturas_csv)
        if not path.exists():
            self.stdout.write(self.style.WARNING(f'No se encontró el CSV de lecturas 2026: {path}'))
            return periodo

        import csv
        restauradas, no_encontradas = 0, []
        with open(path, newline='', encoding='utf-8') as f:
            for row in csv.DictReader(f):
                try:
                    medidor = Medidor.objects.get(numero=row['medidor_numero'])
                except Medidor.DoesNotExist:
                    no_encontradas.append(row['medidor_numero'])
                    continue
                medidor.lectura_anterior = int(row['lectura_anterior'])
                medidor.lectura_actual = int(row['lectura_actual'])
                medidor.save(update_fields=['lectura_anterior', 'lectura_actual'])
                restauradas += 1

        self.stdout.write(self.style.SUCCESS(f'Lecturas 2026 restauradas: {restauradas} medidores.'))
        if no_encontradas:
            self.stdout.write(self.style.WARNING(
                f'{len(no_encontradas)} medidores del respaldo no existen en la reconstrucción '
                f'(probablemente clientes solo presentes en periodos 2019-2024, que no se reimportaron): '
                f'{no_encontradas}'
            ))
        return periodo
