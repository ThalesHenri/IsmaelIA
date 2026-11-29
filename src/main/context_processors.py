from django.conf import settings

from main.models.colaborador_model import Colaborador


def colaboradores(request):
    return {"colaboradores": Colaborador.objects.all()}


def redes_sociais(request):
    """Links das redes sociais do rodapé/cabeçalho (configurados no settings)."""
    return {
        "redes_sociais": {
            "instagram": getattr(settings, "SITE_INSTAGRAM_URL", ""),
            "facebook": getattr(settings, "SITE_FACEBOOK_URL", ""),
            "youtube": getattr(settings, "SITE_YOUTUBE_URL", ""),
        }
    }
