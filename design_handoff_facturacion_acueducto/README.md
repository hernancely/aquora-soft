# Handoff: Sistema de facturación de acueducto

## Overview
Aplicación web administrativa (dashboard) para la facturación de un acueducto/empresa de agua
potable. Cubre autenticación con roles, clientes, medidores y lecturas, periodos de facturación,
facturación con **tarifa escalonada por tramos**, pagos totales/parciales, y una zona de
administración (usuarios, tarifas, auditoría).

## ⚠️ Sobre los archivos de diseño
El archivo `Acueducto.dc.html` de este paquete es una **referencia de diseño creada en HTML**:
un prototipo funcional que muestra el aspecto y el comportamiento deseados, **no código de
producción para copiar tal cual**. La tarea es **recrear este diseño dentro de tu proyecto
Django**, usando sus patrones establecidos. Toda la lógica de negocio del prototipo (cálculos,
estados, subsidio) está descrita abajo en términos de Django para que se implemente en el backend
real; el JavaScript del prototipo solo existe para hacer el mock interactivo.

## Fidelidad
**Alta fidelidad (hi-fi).** Colores, tipografía, espaciados, tablas, badges y modales son
definitivos. Recréalos fielmente. El prototipo usa **Tailwind** (CDN) — en el proyecto Django usa
Tailwind compilado (django-tailwind o build propio), no el CDN.

## Stack objetivo recomendado
Según lo solicitado por el equipo:
- **Django** (backend, ORM, auth, permisos por rol).
- **HTMX** para interacciones parciales (abrir modales, guardar formularios, filtrar/paginar
  tablas sin recargar la página). Cada acción del prototipo (crear/editar/eliminar, registrar
  lectura, generar facturas, registrar/anular pago) corresponde a una vista Django que devuelve
  un fragmento HTML que HTMX inyecta.
- **Tailwind CSS** para estilos (mismas clases del prototipo).
- **Diseño atómico** para organizar templates/parciales:
  - *átomos*: `badge_estado.html`, `boton.html`, `input.html`
  - *moléculas*: `fila_cliente.html`, `campo_form.html`, `paginador.html`
  - *organismos*: `tabla_clientes.html`, `modal_cliente.html`, `factura_detalle.html`
  - *plantillas*: `base.html` (sidebar + topbar), `_layout_modulo.html`
  - *páginas*: `dashboard.html`, `clientes.html`, etc.

---

## Modelo de datos (Django models)

```python
from django.db import models
from django.contrib.auth.models import AbstractUser

# ---- Usuarios y roles ----
class Usuario(AbstractUser):
    class Rol(models.TextChoices):
        ADMIN = 'ADMIN', 'Administrador'
        FACTURADOR = 'FACT', 'Facturador'
    rol = models.CharField(max_length=5, choices=Rol.choices, default=Rol.FACTURADOR)
    # Administrador: acceso total. Facturador: solo Dashboard, Facturación y Pagos.

# ---- Configuración de tarifa (una sola fila / singleton) ----
class Configuracion(models.Model):
    cargo_fijo = models.PositiveIntegerField(default=12500)      # cargo fijo mensual
    subsidio_pct = models.PositiveIntegerField(default=70)       # % de descuento por subsidio
    lim_basico = models.PositiveIntegerField(default=15)         # m³ hasta donde llega el tramo básico
    lim_complementario = models.PositiveIntegerField(default=30) # m³ hasta donde llega el complementario
    precio_basico = models.PositiveIntegerField(default=1800)    # $/m³ tramo básico
    precio_complementario = models.PositiveIntegerField(default=3200)
    precio_suntuario = models.PositiveIntegerField(default=5400) # $/m³ excedente al complementario

# ---- Clientes ----
class Cliente(models.Model):
    class Zona(models.TextChoices):
        URBANO = 'URB', 'Urbano'
        RURAL = 'RUR', 'Rural'
    class TipoDoc(models.TextChoices):
        CC = 'CC', 'CC'; NIT = 'NIT', 'NIT'; CE = 'CE', 'CE'
    nombre = models.CharField(max_length=160)          # nombre o razón social
    tipo_doc = models.CharField(max_length=3, choices=TipoDoc.choices, default=TipoDoc.CC)
    documento = models.CharField(max_length=30, unique=True)  # cédula / NIT
    direccion = models.CharField(max_length=160, blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    zona = models.CharField(max_length=3, choices=Zona.choices, default=Zona.URBANO)
    estrato = models.PositiveSmallIntegerField(default=3)      # 1..6
    subsidio = models.BooleanField(default=False)             # valor EFECTIVO (puede anularse a mano)
    activo = models.BooleanField(default=True)

    @property
    def subsidio_automatico(self):
        # Sugerido automáticamente: Rural o estrato 1-2
        return self.zona == self.Zona.RURAL or self.estrato <= 2
    # Al crear/editar, si el usuario no toca el check, `subsidio` = subsidio_automatico.
    # El check permite forzar/anular manualmente.

# ---- Medidores ----
class Medidor(models.Model):
    class Estado(models.TextChoices):
        ACTIVO = 'ACT', 'Activo'
        DANADO = 'DAN', 'Dañado'
        REVISION = 'REV', 'En revisión'
    numero = models.CharField(max_length=20, unique=True)   # formato "18-026531"
    tipo = models.CharField(max_length=40, default='Convencional')  # campo ABIERTO (Convencional, Volumétrico, Ultrasónico, ...)
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='medidores')
    ubicacion = models.CharField(max_length=160, blank=True)
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.ACTIVO)
    lectura_anterior = models.PositiveIntegerField(default=0)
    lectura_actual = models.PositiveIntegerField(default=0)  # última lectura registrada

# ---- Periodos ----
class Periodo(models.Model):
    class Estado(models.TextChoices):
        ABIERTO = 'ABI', 'Abierto'
        CERRADO = 'CER', 'Cerrado'
    nombre = models.CharField(max_length=60)   # ej. "Enero-Junio 2026", "Julio-Diciembre 2026"
    fecha_inicio = models.DateField()
    fecha_final = models.DateField()
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.ABIERTO)
    # REGLA: no se puede abrir un periodo nuevo si existe otro ABIERTO (validar en clean()/servicio).

# ---- Facturas ----
class Factura(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = 'PEN', 'Pendiente'
        PAGADA = 'PAG', 'Pagada'
        VENCIDA = 'VEN', 'Vencida'
    numero = models.CharField(max_length=30, unique=True)   # "FAC-2026-07-001"
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='facturas')
    periodo = models.ForeignKey(Periodo, on_delete=models.PROTECT, related_name='facturas')
    lectura_anterior = models.PositiveIntegerField()
    lectura_actual = models.PositiveIntegerField()
    deuda_anterior = models.PositiveIntegerField(default=0)  # saldo arrastrado de facturas previas
    fecha_vencimiento = models.DateField()
    # El total y el estado se CALCULAN (ver reglas). Puedes cachear total_calculado si lo prefieres,
    # pero el estado depende de pagos y de la fecha actual.

# ---- Pagos ----
class Pago(models.Model):
    class Tipo(models.TextChoices):
        TOTAL = 'TOT', 'Total'
        PARCIAL = 'PAR', 'Parcial'
    class Estado(models.TextChoices):
        APLICADO = 'APL', 'Aplicado'
        ANULADO = 'ANU', 'Anulado'
    recibo = models.CharField(max_length=20, unique=True)   # "REC-0031"
    factura = models.ForeignKey(Factura, on_delete=models.PROTECT, related_name='pagos')
    fecha = models.DateField()
    valor = models.PositiveIntegerField()
    tipo = models.CharField(max_length=3, choices=Tipo.choices, default=Tipo.TOTAL)
    metodo = models.CharField(max_length=20)   # Efectivo, Transferencia, PSE, Tarjeta
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.APLICADO)
    justificacion = models.TextField(blank=True)  # OBLIGATORIA al anular

# ---- Auditoría ----
class Auditoria(models.Model):
    fecha = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(Usuario, on_delete=models.SET_NULL, null=True)
    modulo = models.CharField(max_length=40)
    accion = models.CharField(max_length=200)
    # Registrar en: guardar config, registrar/anular pago, cerrar periodo, editar cliente, etc.
```

---

## Reglas de negocio

### 1. Cálculo de la factura — tarifa escalonada (3 tramos)
Función central; impleméntala en un servicio (`billing/services.py`), no en la vista.

```python
def calcular_factura(cliente, lectura_ant, lectura_act, deuda_anterior, cfg):
    consumo = max(0, lectura_act - lectura_ant)                       # m³

    m_basico = min(consumo, cfg.lim_basico)
    m_comp   = min(max(consumo - cfg.lim_basico, 0),
                   max(cfg.lim_complementario - cfg.lim_basico, 0))
    m_sunt   = max(consumo - cfg.lim_complementario, 0)

    costo_basico = m_basico * cfg.precio_basico
    costo_comp   = m_comp   * cfg.precio_complementario
    costo_sunt   = m_sunt   * cfg.precio_suntuario

    subtotal = cfg.cargo_fijo + costo_basico + costo_comp + costo_sunt   # cargo fijo + consumo

    descuento = round(subtotal * cfg.subsidio_pct / 100) if cliente.subsidio else 0
    subtotal_con_descuento = subtotal - descuento

    total = subtotal_con_descuento + deuda_anterior
    return {
        'consumo': consumo,
        'm_basico': m_basico, 'm_comp': m_comp, 'm_sunt': m_sunt,
        'costo_basico': costo_basico, 'costo_comp': costo_comp, 'costo_sunt': costo_sunt,
        'cargo_fijo': cfg.cargo_fijo,
        'subtotal': subtotal,
        'descuento': descuento,
        'subtotal_con_descuento': subtotal_con_descuento,
        'deuda_anterior': deuda_anterior,
        'total': total,
    }
```

Orden mostrado en el detalle de factura (la pantalla debe mostrar TODO el desglose, no solo el total):
`Cargo fijo` + `Básico (m³ × precio)` + `Complementario (m³ × precio)` + `Suntuario (m³ × precio)`
= **Subtotal** → `− Descuento subsidio (70%)` = **Subtotal con descuento** → `+ Deuda anterior`
= **Total a pagar**.

### 2. Subsidio
- Se **sugiere automáticamente** si `zona == Rural` o `estrato ∈ {1,2}` (`subsidio_automatico`).
- Aplica **−70%** (configurable) sobre el subtotal.
- Debe poder **anularse manualmente** con el checkbox del formulario de cliente (campo `subsidio`).

### 3. Estado de la factura (derivado)
```python
def estado_factura(factura, hoy):
    total = calcular_factura(...)['total']
    pagado = sum(p.valor for p in factura.pagos.filter(estado='APL'))
    if pagado >= total:            return 'PAGADA'
    if hoy > factura.fecha_vencimiento:  return 'VENCIDA'
    return 'PENDIENTE'
```
- Llevar el **conteo de facturas vencidas por cliente** para alertas de cartera
  (`cliente.facturas` con estado VENCIDA).

### 4. Pagos parciales y deuda anterior
- Un pago se asocia a una factura; puede ser **Total** o **Parcial**.
- Saldo de una factura = `total − pagos aplicados`.
- Si un pago es parcial, el **saldo restante se arrastra como `deuda_anterior`** en la
  siguiente factura del cliente (al generar facturas del periodo se suma el saldo de las
  facturas vencidas del cliente).
- **Anular** un pago exige `justificacion` y lo pasa a estado ANULADO (deja de contar como pagado).

### 5. Periodos
- Solo **un periodo ABIERTO** a la vez (validar antes de abrir).
- **Al cerrar** un periodo se **generan las facturas de todos los clientes activos** que aún no
  tengan factura en ese periodo (tomando lecturas del medidor y arrastrando deuda anterior), y se
  muestra un **resumen**: total facturado, clientes facturados, facturas pendientes.
- Adicional (implementado en el prototipo): botón **"Generar facturas del periodo"** en el módulo
  Facturación, que genera las facturas del periodo abierto **sin cerrarlo** (para revisar antes).

### 6. Roles / permisos
- **Administrador**: acceso total (Dashboard, Clientes, Medidores, Periodos, Facturas, Pagos,
  Administración).
- **Facturador**: solo **Dashboard, Facturas y Pagos**. Sin Clientes/Medidores/Periodos ni
  Administración (el menú lateral se arma según el rol). Reforzar con permisos en las vistas, no
  solo ocultando el menú.

---

## Pantallas / vistas

| Vista | Propósito | Elementos clave |
|---|---|---|
| **Login** | Autenticación | usuario/contraseña, "recordarme", "recuperar contraseña" (vista alterna) |
| **Dashboard** | Indicadores | 6 KPIs: clientes activos, **clientes con subsidio**, facturación del periodo, pagos recibidos, cartera vencida ($), **cartera vencida (N° de facturas)**; gráfico de barras 6 meses; panel de **alertas de cartera** (clientes con N° de vencidas); tabla de pagos recientes |
| **Clientes** | CRUD + ficha | búsqueda (nombre/doc/dirección) + filtro estado; tabla con badge de subsidio, zona·estrato, alerta de vencidas; modal crear/editar; **ficha lateral** con historial de consumos y de pagos; paginación 8/pág |
| **Medidores** | CRUD + lecturas | búsqueda; N° contador, tipo, cliente, estado; modal crear/editar (reasignar cliente); **modal registrar lectura** (consumo = actual − anterior); paginación |
| **Periodos** | Abrir/cerrar | botón abrir (bloqueado si hay uno abierto); tabla con fechas y estado; **"Cerrar y facturar"** → modal resumen |
| **Facturación** | Listado + detalle | filtros de estado (Todas/Pagadas/Pendientes/Vencidas) + **buscador por cliente/cédula/N° factura/contador**; "Generar facturas del periodo"; **modal de factura con desglose completo por tramos**; paginación |
| **Pagos** | Registrar/anular | registrar (factura, valor, tipo, método); editar; **anular con justificación**; paginación |
| **Administración** | Config + usuarios + auditoría | form de **tarifa escalonada** (cargo fijo, %subsidio, límites y precios de los 3 tramos); CRUD de usuarios con rol y activar/desactivar; log de auditoría; paginación |

---

## Endpoints HTMX sugeridos (urls.py)
Cada uno devuelve un fragmento (parcial) que HTMX inserta en la tabla/modal correspondiente.

```
GET  /                         dashboard
POST /login  /logout  /recuperar

GET  /clientes                 tabla + filtros (?q=&estado=&page=)
GET  /clientes/nuevo           modal form (vacío)
POST /clientes                 crear
GET  /clientes/<id>            ficha (drawer)
GET  /clientes/<id>/editar     modal form
POST /clientes/<id>            actualizar
POST /clientes/<id>/eliminar

GET  /medidores                (?q=&page=)
POST /medidores  /medidores/<id>  /medidores/<id>/eliminar
GET/POST /medidores/<id>/lectura   registrar lectura

GET  /periodos
POST /periodos                 abrir (valida único abierto)
POST /periodos/<id>/cerrar     cierra + genera facturas + resumen

GET  /facturas                 (?estado=&q=&page=)
POST /facturas/generar         genera facturas del periodo abierto
GET  /facturas/<numero>        detalle con desglose

GET  /pagos                    (?page=)
GET/POST /pagos                 registrar
GET/POST /pagos/<id>/editar
POST /pagos/<id>/anular         requiere justificación

GET/POST /admin/config          tarifa
GET/POST /admin/usuarios ...    CRUD usuarios
```

---

## Design tokens

**Colores**
- Sidebar (navy): `#0f2a47` (variantes tema: Slate `#1e293b`, Blue `#12395c`)
- Primario / acción: `#1d4e89` (hover `#12395c`)
- Texto: slate-800 `#1e293b`, secundario slate-500 `#64748b`, sutil slate-400 `#94a3b8`
- Fondo app: `#eef2f6`; tarjetas: blanco, borde `#e2e8f0` (slate-200)
- Badges de estado:
  - Activo / Pagada / Aplicado → emerald (`bg-emerald-50 text-emerald-700`)
  - Pendiente / En revisión → amber (`bg-amber-50 text-amber-700`)
  - Vencida / Dañado / Inactivo / Anulado → rose (`bg-rose-50 text-rose-700`)
  - Abierto → blue; Cerrado → slate; Subsidio → teal; Zona rural → lime, urbano → sky
- Total factura (bloque destacado): fondo `#0f2a47`, texto blanco

**Tipografía**: `Public Sans` (Google Fonts), pesos 400/500/600/700/800. Números con
`font-variant-numeric: tabular-nums`.

**Radios**: tarjetas `rounded-xl` (12px), inputs/botones `rounded-lg` (8px), badges `rounded-full`.
**Sombra tarjetas**: `shadow-sm`. **Altura inputs/botones**: 40px (h-10). **Paginación**: 8 filas/pág.

---

## Assets
No hay imágenes: los íconos son SVG inline (Heroicons-style, stroke 1.8). No se usa ninguna marca
registrada; "Aguas del Valle" es un nombre ficticio de ejemplo — reemplázalo por el real.

## Files
- `Acueducto.dc.html` — prototipo completo (todas las vistas, modales y datos de ejemplo). Ábrelo
  en el navegador para ver el comportamiento exacto que se debe recrear.

---

## Cómo pedirle a Claude Code que lo integre
Sugerencia de prompt inicial dentro de tu repo Django:

> "Toma `design_handoff_facturacion_acueducto/` como especificación. Implementa el sistema en
> este proyecto Django usando HTMX + Tailwind y organización de templates por diseño atómico.
> Crea las apps/modelos descritos en el README, el servicio `calcular_factura`, los estados
> derivados de factura, la regla de periodo único abierto y la generación de facturas al cerrar
> el periodo. Recrea cada pantalla del prototipo `Acueducto.dc.html` con fidelidad visual (mismos
> colores, tipografía Public Sans y badges). Respeta los permisos por rol (Administrador vs
> Facturador). Empieza por los modelos y migraciones, luego el dashboard, y sigue módulo por módulo."
