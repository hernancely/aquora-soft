from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Configuracion(models.Model):
    """Singleton row holding the tiered tariff and the utility's own identity
    (used in the sidebar/login branding and on printed invoices). Use
    Configuracion.actual()."""

    cargo_fijo = models.PositiveIntegerField(default=17328)
    subsidio_pct = models.PositiveIntegerField(default=70)
    lim_basico = models.PositiveIntegerField(default=66)
    lim_complementario = models.PositiveIntegerField(default=132)
    precio_basico = models.PositiveIntegerField(default=103)
    precio_complementario = models.PositiveIntegerField(default=103)
    precio_suntuario = models.PositiveIntegerField(default=103)

    nombre_empresa = models.CharField(max_length=120, default='ACUEDUCTO EL CHUSCAL')
    nit = models.CharField(max_length=30, blank=True, default='900372845-7')
    direccion = models.CharField(max_length=160, blank=True, default='Carrera 5 #7-18')
    telefono = models.CharField(max_length=30, blank=True)

    class Meta:
        verbose_name = 'Configuración de tarifa'
        verbose_name_plural = 'Configuración de tarifa'

    def __str__(self):
        return 'Configuración de tarifa'

    @classmethod
    def actual(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class Cliente(models.Model):
    class Zona(models.TextChoices):
        URBANO = 'URB', 'Urbano'
        RURAL = 'RUR', 'Rural'

    class TipoDoc(models.TextChoices):
        CC = 'CC', 'CC'
        NIT = 'NIT', 'NIT'
        CE = 'CE', 'CE'

    nombre = models.CharField(max_length=160)
    tipo_doc = models.CharField(max_length=3, choices=TipoDoc.choices, default=TipoDoc.CC)
    documento = models.CharField(max_length=30, unique=True)
    direccion = models.CharField(max_length=160, blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    zona = models.CharField(max_length=3, choices=Zona.choices, default=Zona.URBANO)
    estrato = models.PositiveSmallIntegerField(default=3)
    subsidio = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre

    @property
    def subsidio_automatico(self):
        return self.zona == self.Zona.RURAL or self.estrato <= 2

    @property
    def initials(self):
        parts = self.nombre.split()
        letters = ''.join(p[0] for p in parts[:2])
        return letters.upper()

    @property
    def zona_tone(self):
        return 'lime' if self.zona == self.Zona.RURAL else 'sky'


class Medidor(models.Model):
    class Estado(models.TextChoices):
        ACTIVO = 'ACT', 'Activo'
        DANADO = 'DAN', 'Dañado'
        REVISION = 'REV', 'En revisión'
        BAJA = 'BAJ', 'Dado de baja'

    numero = models.CharField(max_length=20, unique=True)
    tipo = models.CharField(max_length=40, default='Convencional')
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='medidores')
    ubicacion = models.CharField(max_length=160, blank=True)
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.ACTIVO)
    lectura_anterior = models.PositiveIntegerField(default=0)
    lectura_actual = models.PositiveIntegerField(default=0)
    # Set only when a "dado de baja" meter is explicitly a "cambio de medidor" (the
    # physical device was swapped for this new one, same service/property) -- NOT every
    # decommissioned meter is a replacement, so this must never be inferred just from
    # "same client, one of them is BAJA". Any balance still owed on this meter carries
    # forward onto reemplazado_por's next invoice (see services.generar_facturas_periodo),
    # since a BAJA meter is never billed again and would otherwise strand that debt.
    reemplazado_por = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='reemplaza_a',
    )

    class Meta:
        ordering = ['numero']

    def __str__(self):
        return self.numero

    @property
    def consumo_actual(self):
        return max(0, self.lectura_actual - self.lectura_anterior)

    @property
    def estado_tone(self):
        return {
            self.Estado.ACTIVO: 'success',
            self.Estado.DANADO: 'danger',
            self.Estado.REVISION: 'warning',
            self.Estado.BAJA: 'neutral',
        }[self.estado]


class Periodo(models.Model):
    class Estado(models.TextChoices):
        ABIERTO = 'ABI', 'Abierto'
        CERRADO = 'CER', 'Cerrado'

    nombre = models.CharField(max_length=60)
    fecha_inicio = models.DateField()
    fecha_final = models.DateField()
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.ABIERTO)

    class Meta:
        ordering = ['-fecha_inicio']

    def __str__(self):
        return self.nombre

    @property
    def estado_tone(self):
        return 'info' if self.estado == self.Estado.ABIERTO else 'neutral'

    def clean(self):
        if self.estado == self.Estado.ABIERTO:
            abiertos = Periodo.objects.filter(estado=self.Estado.ABIERTO).exclude(pk=self.pk)
            if abiertos.exists():
                raise ValidationError('Ya existe un periodo abierto. Debe cerrarlo antes de abrir uno nuevo.')


class Factura(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = 'PEN', 'Pendiente'
        PAGADA = 'PAG', 'Pagada'
        VENCIDA = 'VEN', 'Vencida'
        TRASLADADA = 'TRA', 'Trasladada'

    numero = models.CharField(max_length=30, unique=True)
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='facturas')
    medidor = models.ForeignKey(Medidor, on_delete=models.PROTECT, related_name='facturas')
    periodo = models.ForeignKey(Periodo, on_delete=models.PROTECT, related_name='facturas')
    lectura_anterior = models.PositiveIntegerField()
    lectura_actual = models.PositiveIntegerField()
    deuda_anterior = models.PositiveIntegerField(default=0)
    fecha_vencimiento = models.DateField()
    # Set when this invoice's balance was folded into a later invoice's own
    # deuda_anterior (see services.generar_facturas_periodo) -- NOT a real cash
    # payment. Without this, that balance would double-count: once here, again
    # inside trasladada_a's total, every time saldo/deuda-carry-forward sums
    # "every unpaid invoice" for the meter.
    trasladada_a = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='recibe_traslado_de',
    )

    class Meta:
        ordering = ['-id']
        constraints = [
            models.UniqueConstraint(fields=['medidor', 'periodo'], name='una_factura_por_medidor_y_periodo'),
        ]

    def __str__(self):
        return self.numero

    @property
    def consumo(self):
        return max(0, self.lectura_actual - self.lectura_anterior)

    def calculo(self, cfg=None):
        from . import services
        cfg = cfg or Configuracion.actual()
        # Periodos ya cerrados se facturaron y cobraron con la formula de subsidio que
        # estaba vigente en ese momento -- no se recalculan con la formula corregida o
        # facturas ya pagadas por completo aparecerian con un saldo que nunca existio.
        formula_vieja = self.periodo.estado == Periodo.Estado.CERRADO
        return services.calcular_factura(
            self.cliente, self.lectura_anterior, self.lectura_actual, self.deuda_anterior, cfg,
            formula_subsidio_completa=formula_vieja,
        )

    def pagado(self):
        # Iterates self.pagos.all() instead of a fresh aggregate query so that a
        # prefetch_related('pagos') on the caller's queryset is actually used.
        return sum(p.valor for p in self.pagos.all() if p.estado == Pago.Estado.APLICADO)

    def total(self, cfg=None):
        return self.calculo(cfg)['total']

    def saldo(self, cfg=None):
        if self.trasladada_a_id:
            return 0
        return max(0, self.total(cfg) - self.pagado())

    def estado_actual(self, hoy=None, cfg=None):
        from . import services
        return services.estado_factura(self, hoy=hoy, cfg=cfg)

    def cadena_trasladadas(self):
        """Every invoice at any depth whose balance eventually got folded into this
        one's deuda_anterior (Ene-Jun2025 -> Jul-Dic2025 -> this one, say) -- not just
        the immediate predecessor, since deuda_anterior chains forward period to period."""
        resultado = []
        pendientes = list(self.recibe_traslado_de.all())
        while pendientes:
            f = pendientes.pop()
            resultado.append(f)
            pendientes.extend(f.recibe_traslado_de.all())
        return resultado


class Pago(models.Model):
    class Tipo(models.TextChoices):
        TOTAL = 'TOT', 'Total'
        PARCIAL = 'PAR', 'Parcial'

    class Estado(models.TextChoices):
        APLICADO = 'APL', 'Aplicado'
        ANULADO = 'ANU', 'Anulado'

    recibo = models.CharField(max_length=20, unique=True)
    factura = models.ForeignKey(Factura, on_delete=models.PROTECT, related_name='pagos')
    fecha = models.DateField()
    valor = models.PositiveIntegerField()
    tipo = models.CharField(max_length=3, choices=Tipo.choices, default=Tipo.TOTAL)
    metodo = models.CharField(max_length=20)
    estado = models.CharField(max_length=3, choices=Estado.choices, default=Estado.APLICADO)
    justificacion = models.TextField(blank=True)

    class Meta:
        ordering = ['-fecha', '-id']

    def __str__(self):
        return self.recibo

    @property
    def estado_tone(self):
        return 'success' if self.estado == self.Estado.APLICADO else 'danger'


class Auditoria(models.Model):
    fecha = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    modulo = models.CharField(max_length=40)
    accion = models.CharField(max_length=200)

    class Meta:
        ordering = ['-fecha']
        verbose_name_plural = 'Auditoría'

    def __str__(self):
        return f'{self.fecha} · {self.modulo} · {self.accion}'

    @property
    def usuario_nombre(self):
        if not self.usuario:
            return 'Sistema'
        return self.usuario.get_full_name() or self.usuario.username

    @classmethod
    def registrar(cls, usuario, modulo, accion):
        return cls.objects.create(usuario=usuario, modulo=modulo, accion=accion)
