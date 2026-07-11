from django.contrib.auth.models import AbstractUser
from django.db import models


class Usuario(AbstractUser):
    class Rol(models.TextChoices):
        ADMIN = 'ADMIN', 'Administrador'
        FACTURADOR = 'FACT', 'Facturador'

    rol = models.CharField(max_length=5, choices=Rol.choices, default=Rol.FACTURADOR)

    @property
    def es_admin(self):
        return self.rol == self.Rol.ADMIN

    @property
    def initials(self):
        parts = self.get_full_name().split() or [self.username]
        letters = ''.join(p[0] for p in parts[:2])
        return letters.upper() or self.username[:2].upper()
