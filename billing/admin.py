from django.contrib import admin

from .models import Auditoria, Cliente, Configuracion, Factura, Medidor, Pago, Periodo


@admin.register(Configuracion)
class ConfiguracionAdmin(admin.ModelAdmin):
    list_display = ('cargo_fijo', 'subsidio_pct', 'lim_basico', 'lim_complementario',
                     'precio_basico', 'precio_complementario', 'precio_suntuario')

    def has_add_permission(self, request):
        return not Configuracion.objects.exists()


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'documento', 'zona', 'estrato', 'subsidio', 'activo')
    list_filter = ('zona', 'subsidio', 'activo')
    search_fields = ('nombre', 'documento', 'direccion')


@admin.register(Medidor)
class MedidorAdmin(admin.ModelAdmin):
    list_display = ('numero', 'cliente', 'tipo', 'estado', 'lectura_anterior', 'lectura_actual')
    list_filter = ('estado', 'tipo')
    search_fields = ('numero', 'cliente__nombre')


@admin.register(Periodo)
class PeriodoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'fecha_inicio', 'fecha_final', 'estado')
    list_filter = ('estado',)


@admin.register(Factura)
class FacturaAdmin(admin.ModelAdmin):
    list_display = ('numero', 'cliente', 'periodo', 'fecha_vencimiento')
    search_fields = ('numero', 'cliente__nombre', 'cliente__documento')
    list_filter = ('periodo',)


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = ('recibo', 'factura', 'fecha', 'valor', 'tipo', 'estado')
    list_filter = ('estado', 'tipo', 'metodo')
    search_fields = ('recibo', 'factura__numero')


@admin.register(Auditoria)
class AuditoriaAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'usuario', 'modulo', 'accion')
    list_filter = ('modulo',)
    readonly_fields = ('fecha', 'usuario', 'modulo', 'accion')
