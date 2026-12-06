"""Modelos para digitalização facial de clientes em eventos."""
from pathlib import Path
from uuid import uuid4

from django.db import models
from django.core.validators import MinValueValidator
from django.utils.text import slugify
from django.utils.crypto import get_random_string

from main.storage import FotosEventoStorage


def caminho_foto_evento(instance, filename):
    """Separa os originais por evento mantendo nomes únicos e previsíveis."""
    extensao = Path(filename).suffix.lower()
    return f"{instance.evento.slug}/{uuid4().hex}{extensao}"


class EventoDigitalizacao(models.Model):
    """Evento em que clientes podem escanear o rosto para encontrar fotos."""
    nome = models.CharField(max_length=200, verbose_name="Nome do evento")
    slug = models.SlugField(max_length=250, unique=True, verbose_name="URL amigável")
    data = models.DateField(verbose_name="Data do evento")
    local = models.CharField(max_length=200, blank=True, verbose_name="Local")
    preco_unitario = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name="Preço por foto",
    )
    ativo = models.BooleanField(default=True, verbose_name="Ativo")
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Evento de Digitalização"
        verbose_name_plural = "Eventos de Digitalização"
        ordering = ["-data"]

    def save(self, *args, **kwargs):
        if not self.slug:
            slug_base = slugify(self.nome) or "evento"
            self.slug = slug_base
            sufixo = 2
            while type(self).objects.filter(slug=self.slug).exclude(pk=self.pk).exists():
                self.slug = f"{slug_base}-{sufixo}"
                sufixo += 1
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nome


class FotoEvento(models.Model):
    """Foto de um evento (arquivo original protegido)."""
    evento = models.ForeignKey(
        EventoDigitalizacao,
        on_delete=models.CASCADE,
        related_name="fotos_evento",
        verbose_name="Evento",
    )
    imagem = models.ImageField(
        upload_to=caminho_foto_evento,
        storage=FotosEventoStorage(),
        verbose_name="Imagem",
    )
    legenda = models.CharField(max_length=200, blank=True, verbose_name="Legenda")
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Foto do Evento"
        verbose_name_plural = "Fotos do Evento"

    def __str__(self):
        return self.legenda or f"Foto {self.id}"


class SessaoDigitalizacao(models.Model):
    """Sessão de escaneamento facial de um cliente em um evento."""
    evento = models.ForeignKey(
        EventoDigitalizacao,
        on_delete=models.CASCADE,
        related_name="sessoes",
        verbose_name="Evento",
    )
    codigo = models.CharField(
        max_length=20,
        unique=True,
        verbose_name="Código da sessão",
        help_text="Código curto para compartilhar com o cliente",
    )
    nome_cliente = models.CharField(max_length=100, blank=True, verbose_name="Nome do cliente")
    total_fotos_encontradas = models.PositiveIntegerField(
        default=0, verbose_name="Total de fotos encontradas"
    )
    valor_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0.00,
        verbose_name="Valor total",
    )
    fotos_encontradas = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Fotos encontradas",
        help_text="Arquivos da pasta de fotos do evento em que o rosto do cliente aparece",
    )
    pago = models.BooleanField(default=False, verbose_name="Pago")
    pagamento_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="ID do pagamento",
    )
    pagamento_status = models.CharField(
        max_length=30,
        blank=True,
        verbose_name="Status do pagamento",
    )
    mercado_pago_order_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="ID da Order do Mercado Pago",
    )
    mercado_pago_preference_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="ID da Preference do Mercado Pago",
    )
    checkout_url = models.URLField(
        max_length=2048,
        blank=True,
        verbose_name="URL do Checkout Pro",
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Sessão de Digitalização"
        verbose_name_plural = "Sessões de Digitalização"
        ordering = ["-criado_em"]

    def save(self, *args, **kwargs):
        if not self.codigo:
            self.codigo = get_random_string(8).upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.codigo} - {self.evento.nome}"


class CompraFotos(models.Model):
    """Compra imutável de uma seleção de fotos encontrada em uma sessão."""
    sessao = models.ForeignKey(
        SessaoDigitalizacao,
        on_delete=models.CASCADE,
        related_name="compras",
        verbose_name="Sessão de digitalização",
    )
    codigo = models.CharField(max_length=20, unique=True, verbose_name="Código da compra")
    indices_fotos = models.JSONField(default=list, verbose_name="Índices das fotos")
    valor_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0.00,
        verbose_name="Valor total",
    )
    pago = models.BooleanField(default=False, verbose_name="Pago")
    pagamento_id = models.CharField(max_length=100, blank=True, verbose_name="ID do pagamento")
    pagamento_status = models.CharField(max_length=30, blank=True, verbose_name="Status do pagamento")
    mercado_pago_order_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="ID da Order do Mercado Pago",
    )
    mercado_pago_preference_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="ID da Preference do Mercado Pago",
    )
    checkout_url = models.URLField(max_length=2048, blank=True, verbose_name="URL do Checkout Pro")
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Compra de Fotos"
        verbose_name_plural = "Compras de Fotos"
        ordering = ["-criado_em"]

    def save(self, *args, **kwargs):
        if not self.codigo:
            self.codigo = get_random_string(8).upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.codigo} - {self.sessao.codigo}"
