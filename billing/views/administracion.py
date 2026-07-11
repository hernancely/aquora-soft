from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.utils.html import escape

from accounts.permissions import admin_required
from ..models import Auditoria, Configuracion
from ._util import OOB_CLOSE_MODAL, modal_response, oob_toast

Usuario = get_user_model()

ROL_OPTIONS = Usuario.Rol.choices


def _config_example(cfg):
    from .. import services
    dummy = type('C', (), {'subsidio': False})()
    calc = services.calcular_factura(dummy, 0, 32, 0, cfg)
    from ..templatetags.billing_extras import cop
    return cop(calc['total'])


@admin_required
def admin_index(request):
    cfg = Configuracion.actual()
    users_paginator = Paginator(Usuario.objects.all().order_by('username'), 8)
    users_page = users_paginator.get_page(1)
    audit_paginator = Paginator(Auditoria.objects.select_related('usuario').all(), 8)
    audit_page = audit_paginator.get_page(1)
    context = {
        'active': 'admin',
        'cfg': cfg, 'cfg_example': _config_example(cfg),
        'users': users_page.object_list, 'users_page_obj': users_page, 'users_paginator': users_paginator,
        'users_table_url': reverse('admin_users_table'),
        'audits': audit_page.object_list, 'audit_page_obj': audit_page, 'audit_paginator': audit_paginator,
        'audit_table_url': reverse('admin_audit_table'),
        'rol_options': ROL_OPTIONS,
    }
    return render(request, 'pages/admin.html', context)


@admin_required
def admin_config_save(request):
    cfg = Configuracion.actual()
    try:
        cfg.cargo_fijo = int(request.POST.get('cargo_fijo'))
        cfg.subsidio_pct = int(request.POST.get('subsidio_pct'))
        cfg.lim_basico = int(request.POST.get('lim_basico'))
        cfg.lim_complementario = int(request.POST.get('lim_complementario'))
        cfg.precio_basico = int(request.POST.get('precio_basico'))
        cfg.precio_complementario = int(request.POST.get('precio_complementario'))
        cfg.precio_suntuario = int(request.POST.get('precio_suntuario'))
        cfg.full_clean()
    except (TypeError, ValueError):
        html = render(request, 'organisms/tariff_config_form.html', {
            'cfg': Configuracion.actual(), 'cfg_example': _config_example(Configuracion.actual()),
            'error': 'Verifique que todos los valores sean números válidos.',
        }).content.decode()
        return HttpResponse(html)
    cfg.save()
    Auditoria.registrar(request.user, 'Administración', 'Guardó la configuración de tarifa')
    html = render(request, 'organisms/tariff_config_form.html', {
        'cfg': cfg, 'cfg_example': _config_example(cfg),
    }).content.decode()
    html += oob_toast('Configuración guardada.')
    return HttpResponse(html)


@admin_required
def admin_empresa_save(request):
    cfg = Configuracion.actual()
    nombre_empresa = request.POST.get('nombre_empresa', '').strip()
    if not nombre_empresa:
        html = render(request, 'organisms/empresa_config_form.html', {
            'cfg': cfg, 'error': 'El nombre de la empresa es obligatorio.',
        }).content.decode()
        return HttpResponse(html)
    cfg.nombre_empresa = nombre_empresa
    cfg.nit = request.POST.get('nit', '').strip()
    cfg.direccion = request.POST.get('direccion', '').strip()
    cfg.telefono = request.POST.get('telefono', '').strip()
    cfg.save()
    Auditoria.registrar(request.user, 'Administración', 'Guardó los datos de la empresa')
    html = render(request, 'organisms/empresa_config_form.html', {'cfg': cfg}).content.decode()
    html += (
        '<div id="sidebar-brand-name" hx-swap-oob="true" class="font-bold text-white text-[15px]">'
        f'{escape(cfg.nombre_empresa)}</div>'
    )
    html += oob_toast('Datos de la empresa guardados.')
    return HttpResponse(html)


@admin_required
def admin_users_table(request):
    paginator = Paginator(Usuario.objects.all().order_by('username'), 8)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'organisms/users_table.html', {
        'users': page_obj.object_list, 'users_page_obj': page_obj, 'users_paginator': paginator,
        'users_table_url': reverse('admin_users_table'),
    })


def _users_table_response(request, toast=None, tone='success'):
    paginator = Paginator(Usuario.objects.all().order_by('username'), 8)
    page_obj = paginator.get_page(1)
    html = render(request, 'organisms/users_table.html', {
        'users': page_obj.object_list, 'users_page_obj': page_obj, 'users_paginator': paginator,
    }).content.decode()
    html += OOB_CLOSE_MODAL
    if toast:
        html += oob_toast(toast, tone)
    return HttpResponse(html)


def _user_modal_ctx(user=None, error=None):
    return {'usuario': user, 'error': error, 'rol_options': ROL_OPTIONS}


@admin_required
def admin_user_new(request):
    return modal_response(request, 'organisms/user_modal.html', _user_modal_ctx())


@admin_required
def admin_user_edit(request, pk):
    user = get_object_or_404(Usuario, pk=pk)
    return modal_response(request, 'organisms/user_modal.html', _user_modal_ctx(user))


@admin_required
def admin_user_create(request):
    nombre = request.POST.get('nombre', '').strip()
    email = request.POST.get('email', '').strip()
    rol = request.POST.get('rol', Usuario.Rol.FACTURADOR)
    if not nombre or not email:
        return modal_response(request, 'organisms/user_modal.html', _user_modal_ctx(error='Nombre y correo son obligatorios.'))
    username = email.split('@')[0]
    try:
        user = Usuario.objects.create_user(
            username=username, email=email, first_name=nombre, rol=rol,
            password=get_random_string(32),
        )
    except IntegrityError:
        return modal_response(request, 'organisms/user_modal.html', _user_modal_ctx(error='Ya existe un usuario con ese correo.'))
    Auditoria.registrar(request.user, 'Administración', f'Creó el usuario {user.email}')
    reset_form = PasswordResetForm({'email': user.email})
    if reset_form.is_valid():
        reset_form.save(
            request=request,
            email_template_name='pages/password_reset_email.txt',
            subject_template_name='pages/password_reset_subject.txt',
            extra_email_context={'empresa': Configuracion.actual()},
        )
    return _users_table_response(request, toast='Usuario creado. Se envió un enlace para definir su contraseña.')


@admin_required
def admin_user_update(request, pk):
    user = get_object_or_404(Usuario, pk=pk)
    user.first_name = request.POST.get('nombre', user.first_name).strip()
    user.email = request.POST.get('email', user.email).strip()
    user.username = user.email.split('@')[0] if user.email else user.username
    user.rol = request.POST.get('rol', user.rol)
    user.is_active = request.POST.get('estado') != 'Inactivo'
    try:
        user.save()
    except IntegrityError:
        return modal_response(request, 'organisms/user_modal.html', _user_modal_ctx(user, error='Ya existe un usuario con ese correo.'))
    Auditoria.registrar(request.user, 'Administración', f'Editó el usuario {user.email}')
    return _users_table_response(request, toast='Usuario actualizado.')


@admin_required
def admin_user_toggle(request, pk):
    user = get_object_or_404(Usuario, pk=pk)
    user.is_active = not user.is_active
    user.save(update_fields=['is_active'])
    accion = 'activó' if user.is_active else 'desactivó'
    Auditoria.registrar(request.user, 'Administración', f'{accion.capitalize()} el usuario {user.email}')
    return _users_table_response(request, toast=f'Usuario {"activado" if user.is_active else "desactivado"}.')


@admin_required
def admin_audit_table(request):
    paginator = Paginator(Auditoria.objects.select_related('usuario').all(), 8)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'organisms/audit_table.html', {
        'audits': page_obj.object_list, 'audit_page_obj': page_obj, 'audit_paginator': paginator,
        'audit_table_url': reverse('admin_audit_table'),
    })
