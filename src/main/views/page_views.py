"""Views de paginação e página inicial do site."""
from django.shortcuts import render

from main.services.pacote_service import listar_pacotes
from main.services.postagem_service import listar_postagens


def home(request):
    """View da página inicial/landing."""
    postagens = listar_postagens()
    # Foto de fundo do topo: a postagem mais recente que tenha foto.
    destaque = postagens.exclude(foto="").exclude(foto__isnull=True).first()
    return render(
        request,
        "main/index.html",
        {
            "pacotes": listar_pacotes()[:3],
            "postagens": postagens[:4],
            "destaque": destaque,
        },
    )
