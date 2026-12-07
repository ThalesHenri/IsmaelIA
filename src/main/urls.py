"""URLs do app main."""
from django.urls import path

from django.urls import re_path
from django.views.static import serve
from main.views.page_views import home
from main.views.orcamento_view import orcamento
from main.views.pacote_view import pacote_detalhe, pacote_lista
from main.views.postagem_view import postagem_detalhe, postagem_lista
from main.views.evento_view import (
    evento_criar,
    evento_ativar,
    evento_desativar,
    evento_excluir,
    evento_publicar,
    evento_fotos,
    evento_lista,
    configuracoes_pagamento,
    colaborador_criar,
    colaborador_editar,
    colaborador_excluir,
    colaborador_lista,
    fotografo_foto_preview,
    fotografo_foto_raiz_preview,
    fotografo_login,
    fotografo_logout,
    vincular_foto_raiz,
)
from main.views.digitalizacao_view import (
    buscar_rosto,
    baixar_compra_zip,
    baixar_foto_compra,
    criar_checkout_pro,
    criar_checkout_fotos,
    baixar_foto,
    baixar_fotos_zip,
    foto_previa,
    resultado,
    scan,
    sessao_demo,
    webhook_mercado_pago,
)
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path("", home, name="home"),
    path("fotografo/login/", fotografo_login, name="fotografo_login"),
    path("fotografo/logout/", fotografo_logout, name="fotografo_logout"),
    path("fotografo/eventos/", evento_lista, name="evento_lista"),
    path(
        "fotografo/configuracoes/pagamento/",
        configuracoes_pagamento,
        name="configuracoes_pagamento",
    ),
    path("fotografo/colaboradores/", colaborador_lista, name="colaborador_lista"),
    path("fotografo/colaboradores/novo/", colaborador_criar, name="colaborador_criar"),
    path(
        "fotografo/colaboradores/<int:pk>/editar/",
        colaborador_editar,
        name="colaborador_editar",
    ),
    path(
        "fotografo/colaboradores/<int:pk>/remover/",
        colaborador_excluir,
        name="colaborador_excluir",
    ),
    path("fotografo/eventos/novo/", evento_criar, name="evento_criar"),
    path("fotografo/eventos/<int:pk>/ativar/", evento_ativar, name="evento_ativar"),
    path("fotografo/eventos/<int:pk>/desativar/", evento_desativar, name="evento_desativar"),
    path("fotografo/eventos/<int:pk>/excluir/", evento_excluir, name="evento_excluir"),
    path("fotografo/eventos/<int:pk>/publicar/", evento_publicar, name="evento_publicar"),
    path("fotografo/eventos/<int:pk>/fotos/", evento_fotos, name="evento_fotos"),
    path(
        "fotografo/fotos/<int:pk>/preview/",
        fotografo_foto_preview,
        name="fotografo_foto_preview",
    ),
    path(
        "fotografo/fotos-na-raiz/<str:nome>/preview/",
        fotografo_foto_raiz_preview,
        name="fotografo_foto_raiz_preview",
    ),
    path(
        "fotografo/fotos-na-raiz/vincular/",
        vincular_foto_raiz,
        name="vincular_foto_raiz",
    ),
    path("scan/", scan, name="scan"),
    path("scan/buscar/", buscar_rosto, name="buscar_rosto"),
    path("resultado/<str:codigo>/", resultado, name="resultado"),
    path(
        "resultado/<str:codigo>/checkout/",
        criar_checkout_pro,
        name="criar_checkout_pro",
    ),
    path(
        "resultado/<str:codigo>/checkout-fotos/",
        criar_checkout_fotos,
        name="criar_checkout_fotos",
    ),
    path(
        "resultado/<str:codigo>/compra/<str:codigo_compra>/baixar/<int:indice>/",
        baixar_foto_compra,
        name="baixar_foto_compra",
    ),
    path(
        "resultado/<str:codigo>/compra/<str:codigo_compra>/baixar/",
        baixar_compra_zip,
        name="baixar_compra_zip",
    ),
    path(
        "resultado/<str:codigo>/baixar/<int:indice>/",
        baixar_foto,
        name="baixar_foto",
    ),
    path(
        "resultado/<str:codigo>/baixar/",
        baixar_fotos_zip,
        name="baixar_fotos_zip",
    ),
    path("webhooks/mercado-pago/", webhook_mercado_pago, name="webhook_mercado_pago"),
    path("resultado/<str:codigo>/foto/<int:indice>/", foto_previa, name="foto_previa"),
    path("demo/", sessao_demo, name="sessao_demo"),
    path("pacotes/", pacote_lista, name="pacote_lista"),
    path("pacotes/<slug:slug>/", pacote_detalhe, name="pacote_detalhe"),
    path("postagens/", postagem_lista, name="postagem_lista"),
    path("postagens/<slug:slug>/", postagem_detalhe, name="postagem_detalhe"),
    path("orcamento/", orcamento, name="orcamento"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    
urlpatterns += [
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]
