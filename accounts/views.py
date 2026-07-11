from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy


class LoginView(auth_views.LoginView):
    template_name = 'pages/login.html'
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        from billing.models import Cliente
        context = super().get_context_data(**kwargs)
        total = Cliente.objects.count()
        activos = Cliente.objects.filter(activo=True).count()
        cobertura = f'{activos / total * 100:.1f}%' if total else '0%'
        context['stats'] = {'clientes': total, 'cobertura': cobertura}
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.request.POST.get('remember'):
            self.request.session.set_expiry(0)
        return response


class LogoutView(auth_views.LogoutView):
    pass


class PasswordResetView(auth_views.PasswordResetView):
    template_name = 'pages/password_reset.html'
    email_template_name = 'pages/password_reset_email.txt'
    subject_template_name = 'pages/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')

    def form_valid(self, form):
        from billing.models import Configuracion
        self.extra_email_context = {'empresa': Configuracion.actual()}
        return super().form_valid(form)


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = 'pages/password_reset_done.html'


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = 'pages/password_reset_confirm.html'
    success_url = reverse_lazy('password_reset_complete')


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = 'pages/password_reset_complete.html'
