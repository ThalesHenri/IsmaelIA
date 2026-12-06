"""Área autenticada para o fotógrafo gerenciar eventos."""
from io import BytesIO
from pathlib import Path

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import user_passes_test
from django.core.paginator import Paginator
from django.db import transaction
from django.core.files import File
from django.core.files.base import ContentFile
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from PIL import Image, ImageOps

from main.forms import (
    ConfiguracoesPagamentoForm,
    ColaboradorForm,
    EventoDigitalizacaoForm,
    FotoEventoUploadForm,
    PublicarEventoForm,
    VincularFotoRaizForm,
)
from main.models.configuracoes_pagamento_model import ConfiguracoesPagamento
from main.models.colaborador_model import Colaborador
from main.models.digitalizacao_model import EventoDigitalizacao, FotoEvento
from main.models.postagem_model import Postagem
from main.services import reconhecimento_facial_service as facial


def fotografo_login(request):
    """Autentica funcionários do Django pela tela própria do fotógrafo."""
    if request.user.is_authenticated and request.user.is_staff:
        return redirect("evento_lista")

    erro = None
    if request.method == "POST":
        usuario = authenticate(
            request,
            username=request.POST.get("username", ""),
            password=request.POST.get("password", ""),
        )
        if usuario is not None and usuario.is_staff:
            login(request, usuario)
            return redirect("evento_lista")
        erro = "Usuário ou senha inválidos."
    elif request.method != "GET":
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(request, "main/fotografo_login.html", {"erro": erro})


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def evento_lista(request):
    """Exibe os eventos e seus preços no painel do fotógrafo."""
    eventos = list(
        EventoDigitalizacao.objects.all().prefetch_related("fotos_evento", "sessoes")
    )
    publicados = set(
        Postagem.objects.filter(slug__in=[e.slug for e in eventos]).values_list("slug", flat=True)
    )
    for evento in eventos:
        evento.publicado_na_home = evento.slug in publicados
    return render(
        request,
        "main/evento_lista.html",
        {"eventos": eventos, "fotos_na_raiz": facial.listar_fotos_na_raiz()},
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def evento_criar(request):
    """Cria um evento e define o preço de cada foto."""
    if request.method == "POST":
        form = EventoDigitalizacaoForm(request.POST)
        if form.is_valid():
            evento = form.save(commit=False)
            evento.save()
            messages.success(request, f'Evento "{evento.nome}" cadastrado com sucesso.')
            return redirect("evento_lista")
    elif request.method == "GET":
        form = EventoDigitalizacaoForm()
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(request, "main/evento_form.html", {"form": form})


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
@require_POST
def evento_ativar(request, pk):
    """Disponibiliza um evento para escolha na busca pública de fotos."""
    evento = get_object_or_404(EventoDigitalizacao, pk=pk)
    evento.ativo = True
    evento.save(update_fields=["ativo"])
    messages.success(request, f'Evento "{evento.nome}" disponibilizado para novas buscas.')
    return redirect("evento_lista")


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
@require_POST
def evento_desativar(request, pk):
    """Remove um evento das opções disponíveis na busca pública."""
    evento = get_object_or_404(EventoDigitalizacao, pk=pk)
    evento.ativo = False
    evento.save(update_fields=["ativo"])
    messages.success(request, f'Evento "{evento.nome}" removido das buscas disponíveis.')
    return redirect("evento_lista")


LADO_MAXIMO_CAPA = 1920


def _gerar_capa(arquivo, nome_base):
    """Reduz a imagem para um JPEG de capa (sem alterar o original)."""
    with Image.open(arquivo) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((LADO_MAXIMO_CAPA, LADO_MAXIMO_CAPA))
        saida = BytesIO()
        img.save(saida, format="JPEG", quality=85, optimize=True)
    return ContentFile(saida.getvalue(), name=f"{nome_base}-capa.jpg")


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def evento_publicar(request, pk):
    """Cria ou atualiza a postagem do evento exibida na tela inicial."""
    evento = get_object_or_404(EventoDigitalizacao, pk=pk)
    # A postagem do evento é identificada pelo mesmo slug do evento.
    postagem = Postagem.objects.filter(slug=evento.slug).first()
    fotos = evento.fotos_evento.order_by("-criado_em")[:60]

    if request.method == "POST" and request.POST.get("acao") == "remover":
        if postagem:
            foto = postagem.foto
            postagem.delete()
            if foto:
                foto.delete(save=False)
            messages.success(request, f'"{evento.nome}" foi retirado da tela inicial.')
        return redirect("evento_lista")

    if request.method == "POST":
        form = PublicarEventoForm(request.POST, request.FILES, evento=evento)
        if form.is_valid():
            dados = form.cleaned_data
            nova = postagem is None
            if nova:
                postagem = Postagem(slug=evento.slug)
            postagem.titulo = dados["titulo"]
            postagem.descricao = dados["descricao"]
            postagem.categoria = dados["categoria"] or None
            postagem.data_evento = evento.data

            capa = None
            if dados.get("capa_upload"):
                capa = _gerar_capa(dados["capa_upload"], evento.slug)
            elif dados.get("capa_foto"):
                with dados["capa_foto"].imagem.open("rb") as original:
                    capa = _gerar_capa(original, evento.slug)
            if capa is not None:
                antiga = postagem.foto if postagem.foto else None
                postagem.foto.save(capa.name, capa, save=False)
                if antiga and antiga.name != postagem.foto.name:
                    antiga.storage.delete(antiga.name)
            postagem.save()
            messages.success(
                request,
                f'"{evento.nome}" {"publicado" if nova else "atualizado"} na tela inicial.',
            )
            return redirect("evento_lista")
    elif request.method == "GET":
        if postagem:
            inicial = {
                "titulo": postagem.titulo,
                "descricao": postagem.descricao,
                "categoria": postagem.categoria or "",
            }
        else:
            local = f" em {evento.local}" if evento.local else ""
            inicial = {
                "titulo": evento.nome,
                "descricao": (
                    f"Fotos do evento {evento.nome}{local}. "
                    "Encontre as suas com o reconhecimento facial."
                ),
            }
        form = PublicarEventoForm(initial=inicial, evento=evento)
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(
        request,
        "main/evento_publicar.html",
        {"evento": evento, "postagem": postagem, "fotos": fotos, "form": form},
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def evento_excluir(request, pk):
    """Exclui o evento, suas fotos (arquivos e registros) e as sessões de busca."""
    evento = get_object_or_404(EventoDigitalizacao, pk=pk)
    if request.method == "POST":
        nome = evento.nome
        pasta_evento = facial.pasta_fotos() / evento.slug
        arquivos = [
            (foto.imagem.storage, foto.imagem.name)
            for foto in evento.fotos_evento.all()
            if foto.imagem
        ]

        def remover_arquivos():
            for storage, nome_arquivo in arquivos:
                try:
                    storage.delete(nome_arquivo)
                except OSError:
                    pass
            try:
                pasta_evento.rmdir()  # só remove se ficou vazia
            except OSError:
                pass

        with transaction.atomic():
            evento.delete()
            transaction.on_commit(remover_arquivos)
        messages.success(
            request,
            f'Evento "{nome}" excluído, com {len(arquivos)} foto(s) e suas sessões de busca.',
        )
        return redirect("evento_lista")
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET", "POST"])
    return render(
        request,
        "main/evento_excluir.html",
        {
            "evento": evento,
            "total_fotos": evento.fotos_evento.count(),
            "total_sessoes": evento.sessoes.count(),
            "sessoes_pagas": evento.sessoes.filter(pago=True).count(),
        },
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def evento_fotos(request, pk):
    """Lista e recebe fotos em lote, vinculando-as ao evento selecionado."""
    evento = get_object_or_404(EventoDigitalizacao, pk=pk)
    requisicao_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
    if request.method == "POST":
        form = FotoEventoUploadForm(request.POST, request.FILES)
        if form.is_valid():
            fotos = []
            for arquivo in form.cleaned_data["fotos"]:
                foto = FotoEvento(
                    evento=evento,
                    imagem=arquivo,
                    legenda=arquivo.name[:200],
                )
                foto.save()
                fotos.append(foto)
            messages.success(
                request,
                f"{len(fotos)} foto(s) adicionada(s) a {evento.nome}. "
                "Elas serão indexadas na próxima busca.",
            )
            if requisicao_ajax:
                return JsonResponse({"redirect": reverse("evento_fotos", args=[evento.pk])})
            return redirect("evento_fotos", pk=evento.pk)
        if requisicao_ajax:
            return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
    elif request.method == "GET":
        form = FotoEventoUploadForm()
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    pagina = Paginator(evento.fotos_evento.order_by("-criado_em"), 48).get_page(
        request.GET.get("pagina")
    )
    return render(
        request,
        "main/evento_fotos.html",
        {
            "evento": evento,
            "form": form,
            "fotos": pagina.object_list,
            "pagina": pagina,
            "total_fotos": pagina.paginator.count,
            "fotos_na_raiz": facial.listar_fotos_na_raiz(),
            "eventos_disponiveis": EventoDigitalizacao.objects.order_by("nome"),
        },
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
@require_POST
def vincular_foto_raiz(request):
    form = VincularFotoRaizForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Selecione uma foto e um evento válidos.")
        return redirect("evento_lista")

    nome = form.cleaned_data["nome"]
    evento = form.cleaned_data["evento"]
    try:
        caminho = facial.caminho_foto_seguro(nome)
    except FileNotFoundError as exc:
        raise Http404 from exc
    if (
        caminho.parent != facial.pasta_fotos().resolve()
        or caminho.suffix.lower() not in facial.EXTENSOES_IMAGEM
    ):
        raise Http404

    foto = FotoEvento(evento=evento, legenda=caminho.name[:200])
    with transaction.atomic():
        with caminho.open("rb") as arquivo:
            foto.imagem.save(caminho.name, File(arquivo), save=True)
        transaction.on_commit(lambda: caminho.unlink() if caminho.exists() else None)

    messages.success(request, f'Foto vinculada ao evento "{evento.nome}".')
    return redirect("evento_fotos", pk=evento.pk)


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def configuracoes_pagamento(request):
    """Permite ao fotógrafo configurar o token sem usar o Django Admin."""
    configuracoes = ConfiguracoesPagamento.objects.first()
    if request.method == "POST":
        form = ConfiguracoesPagamentoForm(request.POST, instance=configuracoes)
        if form.is_valid():
            form.save()
            messages.success(request, "Configuração do Mercado Pago salva com sucesso.")
            return redirect("configuracoes_pagamento")
    elif request.method == "GET":
        form = ConfiguracoesPagamentoForm(instance=configuracoes)
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(
        request,
        "main/configuracoes_pagamento.html",
        {
            "form": form,
            "token_configurado": bool(configuracoes and configuracoes.access_token),
        },
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def colaborador_lista(request):
    colaboradores = Colaborador.objects.all()
    return render(
        request,
        "main/colaborador_lista.html",
        {"colaboradores": colaboradores},
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def colaborador_criar(request):
    if request.method == "POST":
        form = ColaboradorForm(request.POST, request.FILES)
        if form.is_valid():
            colaborador = form.save()
            messages.success(request, f'"{colaborador.nome}" foi cadastrado.')
            return redirect("colaborador_lista")
    elif request.method == "GET":
        form = ColaboradorForm()
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(
        request,
        "main/colaborador_form.html",
        {"form": form, "titulo": "Cadastrar colaborador"},
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def colaborador_editar(request, pk):
    colaborador = get_object_or_404(Colaborador, pk=pk)
    if request.method == "POST":
        logo_anterior = colaborador.logo.name
        form = ColaboradorForm(request.POST, request.FILES, instance=colaborador)
        if form.is_valid():
            colaborador = form.save()
            if logo_anterior != colaborador.logo.name:
                colaborador.logo.storage.delete(logo_anterior)
            messages.success(request, f'"{colaborador.nome}" foi atualizado.')
            return redirect("colaborador_lista")
    elif request.method == "GET":
        form = ColaboradorForm(instance=colaborador)
    else:
        return HttpResponseNotAllowed(["GET", "POST"])

    return render(
        request,
        "main/colaborador_form.html",
        {
            "form": form,
            "titulo": "Editar colaborador",
            "colaborador": colaborador,
        },
    )


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def colaborador_excluir(request, pk):
    colaborador = get_object_or_404(Colaborador, pk=pk)
    if request.method == "POST":
        nome = colaborador.nome
        logo = colaborador.logo
        colaborador.delete()
        if logo:
            logo.delete(save=False)
        messages.success(request, f'"{nome}" foi removido.')
        return redirect("colaborador_lista")
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET", "POST"])
    return render(
        request,
        "main/colaborador_excluir.html",
        {"colaborador": colaborador},
    )


def _responder_preview(arquivo):
    with Image.open(arquivo) as imagem:
        imagem.thumbnail((640, 640))
        if imagem.mode not in ("RGB", "L"):
            imagem = imagem.convert("RGB")
        buffer = BytesIO()
        imagem.save(buffer, format="JPEG", quality=82, optimize=True)
    resposta = HttpResponse(buffer.getvalue(), content_type="image/jpeg")
    resposta["Cache-Control"] = "private, max-age=3600"
    return resposta


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def fotografo_foto_preview(request, pk):
    """Entrega uma miniatura somente a fotógrafos autenticados."""
    foto = get_object_or_404(FotoEvento, pk=pk)
    if not foto.imagem.storage.exists(foto.imagem.name):
        raise Http404

    with foto.imagem.open("rb") as arquivo:
        return _responder_preview(arquivo)


@user_passes_test(lambda user: user.is_staff, login_url="fotografo_login")
def fotografo_foto_raiz_preview(request, nome):
    """Entrega prévias somente de arquivos de imagem diretamente na raiz."""
    if Path(nome).name != nome:
        raise Http404
    try:
        caminho = facial.caminho_foto_seguro(nome)
    except FileNotFoundError as exc:
        raise Http404 from exc
    if caminho.parent != facial.pasta_fotos().resolve():
        raise Http404

    with caminho.open("rb") as arquivo:
        return _responder_preview(arquivo)


@require_POST
def fotografo_logout(request):
    """Encerra a sessão do fotógrafo."""
    logout(request)
    return redirect("fotografo_login")
