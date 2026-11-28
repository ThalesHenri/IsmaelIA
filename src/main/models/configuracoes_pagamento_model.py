from django.db import models


class ConfiguracoesPagamento(models.Model):
    """Credenciais usadas para criar pagamentos pela API do Mercado Pago."""

    access_token = models.CharField(max_length=200)
    user_id = models.CharField(max_length=200)
    ambiente_teste = models.BooleanField(
        default=False,
        verbose_name="Usar ambiente de teste",
    )

    def __str__(self):
        return "Configurações do Mercado Pago"

    def get_token(self):
        return self.access_token

    def set_token(self, token):
        self.access_token = token
        self.save()