"""Views para escaneamento facial e galeria de fotos do evento."""
import json
import logging
import mimetypes
from tempfile import SpooledTemporaryFile
from decimal import Decimal
from decimal import InvalidOperation
from urllib.parse import urljoin, urlsplit
from zipfile import ZIP_STORED, ZipFile

from django.contrib import messages
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from main.models.digitalizacao_model import (
    EventoDigitalizacao,
    FotoEvento,
    SessaoDigitalizacao,
)
from main.services import reconhecimento_facial_service as facial
from main.services.pagamento_service import PagamentoError, PagamentoService

logger = logging.getLogger(__name__)


def _evento_ativo():
    return EventoDigitalizacao.objects.filter(ativo=True).first()


def calcular_valor(total_fotos: int, evento: EventoDigitalizacao) -> Decimal:
    """Calcula o total usando o preço definido para o evento."""
    return evento.preco_unitario * total_fotos


def scan(request):
    """Tela de escaneamento: câmera ou envio de foto."""
    eventos = EventoDigitalizacao.objects.filter(ativo=True).order_by("-data", "nome")
    return render(request, "main/scan.html", {"eventos": eventos})


@require_POST
def buscar_rosto(request):
    """Recebe a selfie do cliente, procura o rosto na pasta de fotos e cria a sessão."""
    arquivo = request.FILES.get("foto")
    if not arquivo:
        return JsonResponse({"erro": "Nenhuma foto enviada."}, status=400)

    evento_id = request.POST.get("evento")
    if not evento_id:
        return JsonResponse(
            {"erro": "Selecione o evento em que deseja buscar suas fotos."},
            status=400,
        )
    evento = EventoDigitalizacao.objects.filter(pk=evento_id, ativo=True).first()
    if not evento:
        return JsonResponse(
            {"erro": "O evento selecionado não está disponível para busca."},
            status=400,
        )

    try:
        img = facial.ler_imagem_bytes(arquivo.read())
        fotos = facial.buscar_fotos_por_rosto(img, evento_slug=evento.slug)
    except facial.RostoNaoEncontradoError as exc:
        return JsonResponse({"erro": str(exc)}, status=422)
    except ValueError as exc:
        return JsonResponse({"erro": str(exc)}, status=400)
    except facial.ModelosAusentesError as exc:
        return JsonResponse({"erro": str(exc)}, status=503)

    if not fotos:
        return JsonResponse({"total": 0})

    sessao = SessaoDigitalizacao.objects.create(
        evento=evento,
        nome_cliente="Cliente",
        fotos_encontradas=fotos,
        total_fotos_encontradas=len(fotos),
        valor_total=calcular_valor(len(fotos), evento),
    )
    return JsonResponse(
        {
            "total": len(fotos),
            "codigo": sessao.codigo,
            "url": reverse("resultado", args=[sessao.codigo]),
        }
    )


def foto_previa(request, codigo, indice):
    """Entrega a prévia com marca d'água de uma foto da sessão.

    O cliente só acessa as fotos que foram encontradas para o rosto dele,
    pelo índice na lista — nunca pelo nome do arquivo.
    """
    sessao = get_object_or_404(SessaoDigitalizacao, codigo=codigo)
    if indice >= len(sessao.fotos_encontradas):
        raise Http404
    try:
        jpeg = facial.gerar_previa(sessao.fotos_encontradas[indice])
    except FileNotFoundError:
        raise Http404
    resposta = HttpResponse(jpeg, content_type="image/jpeg")
    resposta["Cache-Control"] = "private, max-age=3600"
    return resposta


def _arquivo_original_sessao(sessao, indice):
    if indice < 0 or indice >= len(sessao.fotos_encontradas):
        raise Http404
    try:
        return facial.caminho_foto_seguro(sessao.fotos_encontradas[indice])
    except FileNotFoundError as exc:
        raise Http404 from exc


@require_GET
def baixar_foto(request, codigo, indice):
    """Entrega o original correspondente a uma foto encontrada e já paga."""
    sessao = get_object_or_404(SessaoDigitalizacao, codigo=codigo)
    if not sessao.pago:
        return HttpResponseForbidden(
            "As fotos serão liberadas após a confirmação do pagamento."
        )

    caminho = _arquivo_original_sessao(sessao, indice)
    nome = f"foto-{indice + 1}{caminho.suffix.lower()}"
    try:
        arquivo = caminho.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    resposta = FileResponse(
        arquivo,
        as_attachment=True,
        filename=nome,
        content_type=mimetypes.guess_type(caminho.name)[0] or "application/octet-stream",
    )
    resposta["Cache-Control"] = "private, no-store"
    return resposta


@require_GET
def baixar_fotos_zip(request, codigo):
    """Entrega em ZIP os originais encontrados para uma sessão já paga."""
    sessao = get_object_or_404(SessaoDigitalizacao, codigo=codigo)
    if not sessao.pago:
        return HttpResponseForbidden(
            "As fotos serão liberadas após a confirmação do pagamento."
        )
    if not sessao.fotos_encontradas:
        raise Http404

    caminhos = [
        _arquivo_original_sessao(sessao, indice)
        for indice in range(len(sessao.fotos_encontradas))
    ]
    arquivo_zip = SpooledTemporaryFile(max_size=10 * 1024 * 1024, mode="w+b")
    try:
        with ZipFile(arquivo_zip, mode="w", compression=ZIP_STORED) as pacote:
            for indice, caminho in enumerate(caminhos, start=1):
                pacote.write(
                    caminho,
                    arcname=f"foto-{indice}{caminho.suffix.lower()}",
                )
        arquivo_zip.seek(0)
    except OSError:
        arquivo_zip.close()
        raise

    resposta = FileResponse(
        arquivo_zip,
        as_attachment=True,
        filename=f"fotos-{sessao.codigo}.zip",
        content_type="application/zip",
    )
    resposta["Cache-Control"] = "private, no-store"
    return resposta


def _order_aprovada(order, valor_esperado):
    if order.get("status") != "processed":
        return False
    try:
        valor_order = Decimal(str(order.get("total_amount", "0")))
        valor_pago = Decimal(str(order.get("total_paid_amount", "0")))
    except InvalidOperation:
        return False
    return (
        valor_order.is_finite()
        and valor_pago.is_finite()
        and valor_order == valor_esperado
        and valor_pago >= valor_esperado
    )


def _pagamento_aprovado(pagamento, valor_esperado):
    if pagamento.get("status") != "approved" or pagamento.get("currency_id") != "BRL":
        return False
    try:
        valor_pagamento = Decimal(str(pagamento.get("transaction_amount", "0")))
    except InvalidOperation:
        return False
    return valor_pagamento.is_finite() and valor_pagamento == valor_esperado


def _validar_checkout_url(checkout_url):
    try:
        partes_url = urlsplit(checkout_url)
    except ValueError as exc:
        raise PagamentoError("O Mercado Pago retornou uma URL de checkout inválida.") from exc
    hostname = (partes_url.hostname or "").lower()
    dominio_mercadopago = (
        hostname == "mercadopago.com"
        or hostname.endswith(".mercadopago.com")
        or hostname == "mercadopago.com.br"
        or hostname.endswith(".mercadopago.com.br")
    )
    if partes_url.scheme != "https" or not dominio_mercadopago:
        raise PagamentoError("O Mercado Pago retornou uma URL de checkout inválida.")


def _url_retorno_checkout(request, codigo):
    caminho_resultado = reverse("resultado", args=[codigo])
    base_url = getattr(settings, "CHECKOUT_PUBLIC_BASE_URL", "").strip()
    if not base_url:
        url_retorno = request.build_absolute_uri(caminho_resultado)
        try:
            PagamentoService._validar_url_retorno(url_retorno)
        except PagamentoError:
            return None
        return url_retorno

    try:
        partes_base = urlsplit(base_url)
    except ValueError as exc:
        raise PagamentoError(
            "CHECKOUT_PUBLIC_BASE_URL precisa ser uma URL pública HTTPS válida."
        ) from exc
    if (
        partes_base.scheme != "https"
        or not partes_base.netloc
        or partes_base.username is not None
        or partes_base.password is not None
        or partes_base.query
        or partes_base.fragment
    ):
        raise PagamentoError(
            "CHECKOUT_PUBLIC_BASE_URL precisa ser uma URL pública HTTPS válida."
        )

    return urljoin(f"{base_url.rstrip('/')}/", caminho_resultado.lstrip("/"))


def resultado(request, codigo):
    """Tela de resultado: prévias com marca d'água e Checkout Pro."""
    sessao = SessaoDigitalizacao.objects.filter(codigo=codigo).first()
    if not sessao:
        raise Http404

    if (
        request.GET.get("checkout") in {"success", "pending", "failure"}
        and sessao.mercado_pago_preference_id
    ):
        payment_id = request.GET.get("payment_id") or request.GET.get("collection_id")
        if payment_id:
            try:
                pagamento = PagamentoService().consultar_pagamento(payment_id)
            except PagamentoError as exc:
                messages.error(request, str(exc))
            else:
                preference_id = str(pagamento.get("preference_id") or "")
                if (
                    pagamento.get("external_reference") == sessao.codigo
                    and (
                        not preference_id
                        or preference_id == sessao.mercado_pago_preference_id
                    )
                ):
                    sessao.pagamento_id = str(pagamento.get("id") or payment_id)
                    sessao.pagamento_status = pagamento.get("status") or ""
                    sessao.pago = sessao.pago or _pagamento_aprovado(
                        pagamento, sessao.valor_total
                    )
                    sessao.save(
                        update_fields=["pagamento_id", "pagamento_status", "pago"]
                    )

    elif (
        request.GET.get("checkout") in {"success", "pending", "failure"}
        and sessao.mercado_pago_order_id
    ):
        try:
            order = PagamentoService().consultar_order(sessao.mercado_pago_order_id)
        except PagamentoError as exc:
            messages.error(request, str(exc))
        else:
            if order.get("external_reference") == sessao.codigo:
                sessao.pagamento_status = order.get("status") or ""
                sessao.pago = sessao.pago or _order_aprovada(
                    order, sessao.valor_total
                )
                sessao.save(update_fields=["pagamento_status", "pago"])

    if sessao.fotos_encontradas:
        previas = [
            reverse("foto_previa", args=[sessao.codigo, i])
            for i in range(len(sessao.fotos_encontradas))
        ]
    else:
        # Sessões de demonstração (sem busca real) usam a imagem padrão.
        qtd = FotoEvento.objects.filter(evento=sessao.evento)[: sessao.total_fotos_encontradas].count()
        previas = [static("img/foto-padrao.jpg")] * qtd

    return render(
        request,
        "main/resultado.html",
        {"sessao": sessao, "previas": previas},
    )


@require_POST
def criar_checkout_pro(request, codigo):
    sessao = get_object_or_404(SessaoDigitalizacao, codigo=codigo)
    if sessao.pago:
        messages.info(request, "Esta sessão já foi paga.")
        return redirect("resultado", codigo=sessao.codigo)

    try:
        service = PagamentoService()
        if sessao.pagamento_id:
            pagamento_anterior = service.consultar_pagamento(sessao.pagamento_id)
            status_anterior = pagamento_anterior.get("status", "")
            sessao.pagamento_status = status_anterior
            if _pagamento_aprovado(pagamento_anterior, sessao.valor_total):
                sessao.pago = True
                sessao.save(update_fields=["pagamento_status", "pago"])
                messages.info(request, "Esta sessão já foi paga.")
                return redirect("resultado", codigo=sessao.codigo)
            if status_anterior in {"pending", "in_process", "authorized"}:
                sessao.save(update_fields=["pagamento_status"])
                raise PagamentoError(
                    "Há um pagamento anterior ainda em processamento. "
                    "Aguarde a confirmação antes de tentar novamente."
                )
            sessao.save(update_fields=["pagamento_status"])

        if sessao.mercado_pago_preference_id and sessao.checkout_url:
            _validar_checkout_url(sessao.checkout_url)
            return redirect(sessao.checkout_url)

        order = None
        if sessao.mercado_pago_order_id and not sessao.mercado_pago_preference_id:
            order = service.consultar_order(sessao.mercado_pago_order_id)
            if order.get("external_reference") != sessao.codigo:
                raise PagamentoError("A Order consultada não corresponde a esta sessão.")
            sessao.pagamento_status = order.get("status") or ""
            sessao.pago = sessao.pago or _order_aprovada(order, sessao.valor_total)
            if sessao.pago:
                sessao.save(update_fields=["pagamento_status", "pago"])
                messages.info(request, "Esta sessão já foi paga.")
                return redirect("resultado", codigo=sessao.codigo)
            if order.get("status") in {"canceled", "cancelled", "expired", "failed"}:
                order = None

        if order is None:
            resultado_url = _url_retorno_checkout(request, sessao.codigo)
            preference = service.criar_preferencia_checkout(
                valor=sessao.valor_total,
                descricao=f"{sessao.total_fotos_encontradas} fotos - {sessao.evento.nome}",
                email_cliente="",
                codigo_sessao=sessao.codigo,
                success_url=(
                    f"{resultado_url}?checkout=success" if resultado_url else None
                ),
                failure_url=(
                    f"{resultado_url}?checkout=failure" if resultado_url else None
                ),
                pending_url=(
                    f"{resultado_url}?checkout=pending" if resultado_url else None
                ),
            )
            sessao.mercado_pago_preference_id = preference["preference_id"]
            sessao.checkout_url = preference["checkout_url"]
            sessao.pagamento_status = preference["status"] or "created"
            _validar_checkout_url(sessao.checkout_url)
            sessao.save(
                update_fields=[
                    "mercado_pago_preference_id",
                    "checkout_url",
                    "pagamento_status",
                ]
            )
        else:
            sessao.pagamento_status = order.get("status") or ""
            checkout_url = order.get("checkout_url") or sessao.checkout_url
            if not checkout_url:
                raise PagamentoError(
                    "A Order atual não possui uma URL de checkout disponível."
                )
            sessao.save(update_fields=["pagamento_status"])
            sessao.checkout_url = checkout_url
            _validar_checkout_url(sessao.checkout_url)
    except PagamentoError as exc:
        messages.error(request, str(exc))
        return redirect("resultado", codigo=sessao.codigo)

    return redirect(sessao.checkout_url)


@csrf_exempt
@require_POST
def webhook_mercado_pago(request):
    try:
        dados = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"erro": "JSON inválido."}, status=400)
    if not isinstance(dados, dict):
        return JsonResponse({"erro": "JSON inválido."}, status=400)

    dados_notificacao = dados.get("data")
    notification_id = (
        dados_notificacao.get("id")
        if isinstance(dados_notificacao, dict)
        else None
    )
    notification_type = dados.get("type") or dados.get("topic")
    if not isinstance(notification_type, str):
        return JsonResponse({"recebido": True})
    if not notification_id:
        notification_id = dados.get("id")
    if not notification_id:
        return JsonResponse({"recebido": True})

    if notification_type in {"order", "orders"}:
        try:
            order = PagamentoService().consultar_order(str(notification_id))
        except PagamentoError as exc:
            logger.exception("Falha ao consultar Order notificada pelo Mercado Pago")
            return JsonResponse({"erro": str(exc)}, status=503)

        codigo = order.get("external_reference")
        if not codigo:
            return JsonResponse({"recebido": True})
        sessao = SessaoDigitalizacao.objects.filter(codigo=codigo).first()
        if not sessao:
            return JsonResponse({"recebido": True})
        if (
            sessao.mercado_pago_order_id
            and sessao.mercado_pago_order_id != str(notification_id)
        ):
            return JsonResponse({"recebido": True})

        sessao.mercado_pago_order_id = str(order.get("id") or notification_id)
        sessao.pagamento_status = order.get("status") or ""
        sessao.pago = _order_aprovada(order, sessao.valor_total)
        sessao.save(
            update_fields=[
                "mercado_pago_order_id",
                "pagamento_status",
                "pago",
            ]
        )
        return JsonResponse({"recebido": True})

    if notification_type != "payment":
        return JsonResponse({"recebido": True})

    try:
        pagamento = PagamentoService().consultar_pagamento(str(notification_id))
    except PagamentoError as exc:
        logger.exception("Falha ao consultar pagamento notificado pelo Mercado Pago")
        return JsonResponse({"erro": str(exc)}, status=503)

    codigo = pagamento.get("external_reference")
    if not codigo:
        return JsonResponse({"recebido": True})

    sessao = SessaoDigitalizacao.objects.filter(codigo=codigo).first()
    if not sessao:
        return JsonResponse({"recebido": True})

    preference_id = str(pagamento.get("preference_id") or "")
    if (
        sessao.mercado_pago_preference_id
        and preference_id
        and preference_id != sessao.mercado_pago_preference_id
    ):
        return JsonResponse({"recebido": True})

    status = pagamento.get("status", "")
    sessao.pagamento_id = str(pagamento.get("id") or notification_id)
    sessao.pagamento_status = status
    sessao.pago = sessao.pago or _pagamento_aprovado(pagamento, sessao.valor_total)
    sessao.save(update_fields=["pagamento_id", "pagamento_status", "pago"])
    return JsonResponse({"recebido": True})


def sessao_demo(request):
    """Cria/retorna uma sessão de demonstração para mostrar ao cliente."""
    evento = _evento_ativo()
    if not evento:
        return HttpResponse("Não há eventos ativos para exibir a demonstração.", status=503)

    sessao, _ = SessaoDigitalizacao.objects.get_or_create(
        codigo="DEMO",
        defaults={
            "evento": evento,
            "nome_cliente": "Cliente Demo",
            "total_fotos_encontradas": 4,
            "valor_total": calcular_valor(4, evento),
        },
    )
    return redirect("resultado", codigo=sessao.codigo)
