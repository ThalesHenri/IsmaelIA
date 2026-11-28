import re

from django.db import models


class Colaborador(models.Model):
    """Marca parceira exibida no site."""

    nome = models.CharField(max_length=200, verbose_name="Nome")
    instagram_url = models.URLField(verbose_name="Instagram")
    whatsapp = models.CharField(
        max_length=20,
        verbose_name="WhatsApp",
        help_text="Inclua DDI e DDD, somente números ou com símbolos.",
    )
    logo = models.ImageField(upload_to="colaboradores/", verbose_name="Logo")

    class Meta:
        ordering = ["nome"]
        verbose_name = "Colaborador"
        verbose_name_plural = "Colaboradores"

    @property
    def whatsapp_url(self):
        numero = re.sub(r"\D", "", self.whatsapp)
        return f"https://wa.me/{numero}"

    def __str__(self):
        return self.nome
