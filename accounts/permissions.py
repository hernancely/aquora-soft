"""Role-based access control.

Administrador: full access to every module.
Facturador: Dashboard, Facturas and Pagos only. Everything else (Clientes,
Medidores, Periodos, Administracion) is admin-only.

Enforced here at the view layer -- the sidebar only hides links, it must
never be the only line of defense.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def admin_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.es_admin:
            raise PermissionDenied('Esta sección requiere rol Administrador.')
        return view_func(request, *args, **kwargs)
    return wrapper
