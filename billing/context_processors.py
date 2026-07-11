from .models import Configuracion


def empresa(request):
    """Makes the utility's identity (name/NIT/address) available to every
    template, including the login/password-reset pages which render before
    any view-specific context exists."""
    return {'empresa': Configuracion.actual()}
