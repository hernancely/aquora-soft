from django.urls import path

from .views import administracion, clientes, dashboard, facturas, medidores, pagos, periodos

urlpatterns = [
    path('', dashboard.dashboard, name='dashboard'),

    # Clientes
    path('clientes', clientes.client_list, name='client_list'),
    path('clientes/nuevo', clientes.client_new, name='client_new'),
    path('clientes/<int:pk>', clientes.client_detail, name='client_detail'),
    path('clientes/<int:pk>/editar', clientes.client_edit, name='client_edit'),
    path('clientes/<int:pk>/actualizar', clientes.client_update, name='client_update'),
    path('clientes/<int:pk>/eliminar', clientes.client_delete, name='client_delete'),
    path('clientes/crear', clientes.client_create, name='client_create'),

    # Medidores
    path('medidores', medidores.meter_list, name='meter_list'),
    path('medidores/nuevo', medidores.meter_new, name='meter_new'),
    path('medidores/crear', medidores.meter_create, name='meter_create'),
    path('medidores/<int:pk>/editar', medidores.meter_edit, name='meter_edit'),
    path('medidores/<int:pk>/actualizar', medidores.meter_update, name='meter_update'),
    path('medidores/<int:pk>/eliminar', medidores.meter_delete, name='meter_delete'),
    path('medidores/<int:pk>/lectura', medidores.meter_reading, name='meter_reading'),
    path('medidores/<int:pk>/corregir-lectura', medidores.meter_correct_reading, name='meter_correct_reading'),
    path('medidores/<int:pk>/baja', medidores.meter_baja, name='meter_baja'),

    # Periodos
    path('periodos', periodos.period_list, name='period_list'),
    path('periodos/nuevo', periodos.period_new, name='period_new'),
    path('periodos/crear', periodos.period_create, name='period_create'),
    path('periodos/<int:pk>/cerrar', periodos.period_close, name='period_close'),

    # Facturas
    path('facturas', facturas.invoice_list, name='invoice_list'),
    path('facturas/generar/modal', facturas.invoice_generate_modal, name='invoice_generate_modal'),
    path('facturas/generar', facturas.invoice_generate, name='invoice_generate'),
    path('facturas/eliminar-periodo/modal', facturas.invoice_delete_periodo_modal, name='invoice_delete_periodo_modal'),
    path('facturas/eliminar-periodo', facturas.invoice_delete_periodo, name='invoice_delete_periodo'),
    path('facturas/imprimir', facturas.invoice_pdf_lote, name='invoice_pdf_lote'),
    path('facturas/<str:numero>', facturas.invoice_detail, name='invoice_detail'),
    path('facturas/<str:numero>/pdf', facturas.invoice_pdf, name='invoice_pdf'),
    path('facturas/<str:numero>/eliminar', facturas.invoice_delete, name='invoice_delete'),

    # Pagos
    path('pagos', pagos.payment_list, name='payment_list'),
    path('pagos/pendientes', pagos.pending_list, name='payment_pending_list'),
    path('pagos/nuevo', pagos.payment_new, name='payment_new'),
    path('pagos/crear', pagos.payment_create, name='payment_create'),
    path('pagos/<int:pk>/editar', pagos.payment_edit, name='payment_edit'),
    path('pagos/<int:pk>/actualizar', pagos.payment_update, name='payment_update'),
    path('pagos/<int:pk>/anular', pagos.payment_cancel, name='payment_cancel'),
    path('pagos/<int:pk>/confirmar-anular', pagos.payment_cancel_confirm, name='payment_cancel_confirm'),

    # Administracion
    path('administracion', administracion.admin_index, name='admin_index'),
    path('administracion/config', administracion.admin_config_save, name='admin_config_save'),
    path('administracion/empresa', administracion.admin_empresa_save, name='admin_empresa_save'),
    path('administracion/usuarios/tabla', administracion.admin_users_table, name='admin_users_table'),
    path('administracion/usuarios/nuevo', administracion.admin_user_new, name='admin_user_new'),
    path('administracion/usuarios/crear', administracion.admin_user_create, name='admin_user_create'),
    path('administracion/usuarios/<int:pk>/editar', administracion.admin_user_edit, name='admin_user_edit'),
    path('administracion/usuarios/<int:pk>/actualizar', administracion.admin_user_update, name='admin_user_update'),
    path('administracion/usuarios/<int:pk>/toggle', administracion.admin_user_toggle, name='admin_user_toggle'),
    path('administracion/auditoria/tabla', administracion.admin_audit_table, name='admin_audit_table'),
]
