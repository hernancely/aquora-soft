from django.urls import path

from . import views

urlpatterns = [
    path('login', views.LoginView.as_view(), name='login'),
    path('logout', views.LogoutView.as_view(), name='logout'),
    path('recuperar', views.PasswordResetView.as_view(), name='password_reset'),
    path('recuperar/enviado', views.PasswordResetDoneView.as_view(), name='password_reset_done'),
    path('recuperar/<uidb64>/<token>', views.PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('recuperar/listo', views.PasswordResetCompleteView.as_view(), name='password_reset_complete'),
]
