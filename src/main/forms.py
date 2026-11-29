"""Formulários do fluxo próprio de gerenciamento do fotógrafo."""
from pathlib import Path
from urllib.parse import urlsplit

from django import forms

from main.models.configuracoes_pagamento_model import ConfiguracoesPagamento
from main.models.colaborador_model import Colaborador
from main.models.digitalizacao_model import EventoDigitalizacao, FotoEvento


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    widget = MultipleImageInput

    def clean(self, data, initial=None):
        if not data:
            return super(MultipleImageField, self).clean(data, initial)
        imagens = data if isinstance(data, (list, tuple)) else [data]
        return [super(MultipleImageField, self).clean(imagem, initial) for imagem in imagens]


class EventoDigitalizacaoForm(forms.ModelForm):
    """Cadastro de eventos sem expor o Django Admin."""

    class Meta:
        model = EventoDigitalizacao
        fields = ("nome", "data", "local", "preco_unitario", "ativo")
        widgets = {
            "data": forms.DateInput(attrs={"type": "date"}),
            "preco_unitario": forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
        }
        labels = {
            "nome": "Nome do evento",
            "data": "Data do evento",
            "local": "Local",
            "preco_unitario": "Preço por foto (R$)",
            "ativo": "Evento disponível para busca de fotos",
        }


class ConfiguracoesPagamentoForm(forms.ModelForm):
    """Altera o token sem devolver ao navegador o valor já armazenado."""

    access_token = forms.CharField(
        label="Access Token do Mercado Pago",
        required=False,
        strip=True,
        widget=forms.PasswordInput(
            attrs={"autocomplete": "new-password"},
            render_value=False,
        ),
    )

    class Meta:
        model = ConfiguracoesPagamento
        fields = ("access_token", "ambiente_teste")
        labels = {
            "ambiente_teste": "Usar credenciais de teste (sandbox)",
        }
        help_texts = {
            "ambiente_teste": (
                "Ative ao usar o Access Token de teste da aplicação. "
                "O checkout abrirá no ambiente sandbox do Mercado Pago."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self._token_anterior = self.instance.access_token
            self.fields["access_token"].help_text = (
                "Já existe um token configurado. Deixe em branco para mantê-lo."
            )
        else:
            self._token_anterior = ""
            self.fields["access_token"].required = True

    def save(self, commit=True):
        configuracoes = super().save(commit=False)
        token = self.cleaned_data.get("access_token")
        configuracoes.access_token = token or self._token_anterior
        if commit:
            configuracoes.save()
        return configuracoes


class ColaboradorForm(forms.ModelForm):
    """Valida os dados e a logo de um colaborador."""

    class Meta:
        model = Colaborador
        fields = ("nome", "instagram_url", "whatsapp", "logo")
        labels = {
            "nome": "Nome do colaborador",
            "instagram_url": "Link do Instagram",
            "whatsapp": "WhatsApp",
            "logo": "Logo",
        }
        help_texts = {
            "instagram_url": "Informe o link completo do perfil, começando com https://.",
            "whatsapp": "Informe o número com DDI e DDD, por exemplo 5511999999999.",
            "logo": "Imagem JPG, PNG ou WEBP com até 5 MB.",
        }
        widgets = {
            "instagram_url": forms.URLInput(attrs={"placeholder": "https://instagram.com/perfil"}),
            "whatsapp": forms.TextInput(attrs={"inputmode": "tel"}),
        }

    def clean_instagram_url(self):
        instagram_url = self.cleaned_data["instagram_url"]
        partes_url = urlsplit(instagram_url)
        hostname = (partes_url.hostname or "").lower()
        if (
            partes_url.scheme != "https"
            or not (hostname == "instagram.com" or hostname.endswith(".instagram.com"))
        ):
            raise forms.ValidationError("Informe um link HTTPS válido de um perfil do Instagram.")
        return instagram_url

    def clean_whatsapp(self):
        whatsapp = self.cleaned_data["whatsapp"]
        if any(
            not (caractere.isdigit() or caractere in "+()-. ")
            for caractere in whatsapp
        ):
            raise forms.ValidationError(
                "Informe o WhatsApp usando apenas números e símbolos de telefone."
            )
        digitos = "".join(caractere for caractere in whatsapp if caractere.isdigit())
        if not 10 <= len(digitos) <= 15:
            raise forms.ValidationError(
                "Informe o WhatsApp com DDI e DDD, contendo de 10 a 15 dígitos."
            )
        return whatsapp

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if not logo and not self.instance.logo:
            raise forms.ValidationError("Envie a logo do colaborador.")
        if logo and not isinstance(logo, str) and logo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("A logo deve ter no máximo 5 MB.")
        return logo


class VincularFotoRaizForm(forms.Form):
    """Valida a imagem da raiz e o evento de destino."""

    nome = forms.CharField(widget=forms.HiddenInput)
    evento = forms.ModelChoiceField(
        queryset=EventoDigitalizacao.objects.all(),
        label="Vincular ao evento",
    )


class FotoEventoUploadForm(forms.Form):
    """Valida o envio em lote de fotos originais de um evento."""

    fotos = MultipleImageField(
        label="Fotos do evento",
        help_text="Selecione imagens JPG, PNG ou WEBP. Cada arquivo pode ter até 20 MB.",
    )

    def clean_fotos(self):
        fotos = self.cleaned_data["fotos"]
        if len(fotos) > 100:
            raise forms.ValidationError("Envie no máximo 100 fotos por vez.")
        for foto in fotos:
            if Path(foto.name).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                raise forms.ValidationError(
                    f'"{foto.name}" não usa um formato de imagem compatível.'
                )
            if foto.size > 20 * 1024 * 1024:
                raise forms.ValidationError(
                    f'"{foto.name}" excede o limite de 20 MB por foto.'
                )
        return fotos


class PublicarEventoForm(forms.Form):
    """Cria/atualiza a postagem pública (tela inicial) a partir de um evento."""

    titulo = forms.CharField(label="Título", max_length=200)
    descricao = forms.CharField(label="Descrição", widget=forms.Textarea(attrs={"rows": 4}))
    categoria = forms.CharField(label="Categoria", max_length=100, required=False)
    capa_foto = forms.IntegerField(required=False, widget=forms.HiddenInput)
    capa_upload = forms.ImageField(label="Ou envie outra foto de capa", required=False)

    def __init__(self, *args, evento=None, **kwargs):
        self.evento = evento
        super().__init__(*args, **kwargs)

    def clean_capa_foto(self):
        pk = self.cleaned_data.get("capa_foto")
        if not pk:
            return None
        foto = self.evento.fotos_evento.filter(pk=pk).first() if self.evento else None
        if foto is None:
            raise forms.ValidationError("Escolha uma foto deste evento.")
        return foto
