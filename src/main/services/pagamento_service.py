import ipaddress
import logging
from decimal import Decimal
from typing import Optional
from urllib.parse import urlsplit

try:
    import mercadopago
except ImportError:
    mercadopago = None

from main.models.configuracoes_pagamento_model import ConfiguracoesPagamento

logger = logging.getLogger(__name__)


class PagamentoError(Exception):
    pass


class PagamentoService:
    """Integração de pagamentos com o Mercado Pago."""

    @staticmethod
    def _mensagem_erro_api(resultado: dict, recurso: str = "Preference") -> str:
        status = resultado.get("status", "desconhecido")
        resposta = resultado.get("response")
        request_id = getattr(resultado, "request_id", None)

        mensagem = ""
        causas = []
        if isinstance(resposta, dict):
            mensagem = str(resposta.get("message") or resposta.get("error") or "")
            causa_api = resposta.get("cause", [])
            if isinstance(causa_api, dict):
                causa_api = [causa_api]
            if isinstance(causa_api, list):
                for causa in causa_api:
                    if not isinstance(causa, dict):
                        continue
                    descricao = causa.get("description") or causa.get("message")
                    codigo = causa.get("code")
                    if descricao:
                        causas.append(
                            f"{codigo}: {descricao}" if codigo else str(descricao)
                        )
        elif isinstance(resposta, (str, list)):
            mensagem = str(resposta)

        detalhes = "; ".join(causas)
        if detalhes and mensagem and detalhes not in mensagem:
            mensagem = f"{mensagem}: {detalhes}"
        elif detalhes:
            mensagem = detalhes
        logger.error(
            "Mercado Pago recusou a criação da %s: status=%s request_id=%s detail=%s",
            recurso,
            status,
            request_id,
            mensagem[:500] if mensagem else "sem detalhes no corpo da resposta",
        )
        if mensagem:
            return f"Mercado Pago (HTTP {status}): {mensagem[:500]}"
        if status == 400:
            return (
                f"Mercado Pago recusou a {recurso} (HTTP 400) sem informar detalhes. "
                "Verifique se o token é da aplicação e do ambiente corretos e se "
                f"os dados da {recurso} são válidos."
            )
        return f"Mercado Pago retornou uma resposta inválida (HTTP {status})."

    def _sdk(self):
        configuracoes = ConfiguracoesPagamento.objects.first()
        if not configuracoes or not configuracoes.access_token:
            raise PagamentoError("Configure o access token do Mercado Pago no painel administrativo.")
        if mercadopago is None:
            raise PagamentoError("A biblioteca mercadopago não está instalada.")
        return mercadopago.SDK(configuracoes.access_token)

    @staticmethod
    def _validar_url_retorno(url: str) -> None:
        try:
            partes = urlsplit(url)
        except ValueError as exc:
            raise PagamentoError(
                "As URLs de retorno do Checkout Pro precisam ser HTTPS públicas."
            ) from exc
        hostname = (partes.hostname or "").lower()
        try:
            endereco_ip = ipaddress.ip_address(hostname)
        except ValueError:
            endereco_ip = None
        if (
            partes.scheme != "https"
            or not hostname
            or partes.username is not None
            or partes.password is not None
            or hostname == "testserver"
            or hostname.endswith((".localhost", ".local", ".test", ".invalid"))
            or (endereco_ip is not None and not endereco_ip.is_global)
        ):
            raise PagamentoError(
                "O Checkout Pro exige URLs de retorno públicas em HTTPS. "
                "Configure o site com HTTPS ou use um túnel HTTPS para testes locais."
            )

    def criar_preferencia_checkout(
        self,
        valor: Decimal,
        descricao: str,
        email_cliente: str,
        codigo_sessao: str,
        success_url: Optional[str] = None,
        failure_url: Optional[str] = None,
        pending_url: Optional[str] = None,
    ) -> dict:
        if valor <= 0:
            raise PagamentoError("O valor do pagamento deve ser maior que zero.")

        urls_retorno = (success_url, failure_url, pending_url)
        if any(urls_retorno) and not all(urls_retorno):
            raise PagamentoError(
                "Informe todas as URLs de retorno do Checkout Pro ou deixe-as vazias."
            )
        for url in urls_retorno:
            if url:
                self._validar_url_retorno(url)

        valor_formatado = f"{valor:.2f}"
        payload = {
            "external_reference": codigo_sessao,
            "items": [
                {
                    "title": descricao[:256],
                    "quantity": 1,
                    "unit_price": float(valor_formatado),
                    "currency_id": "BRL",
                }
            ],
        }
        if all(urls_retorno):
            payload["back_urls"] = {
                "success": success_url,
                "failure": failure_url,
                "pending": pending_url,
            }
            payload["auto_return"] = "approved"
        if email_cliente:
            payload["payer"] = {"email": email_cliente}

        try:
            configuracoes = ConfiguracoesPagamento.objects.first()
            usar_sandbox = bool(configuracoes and configuracoes.ambiente_teste)
            sdk = self._sdk()
            resultado = sdk.preference().create(payload)
        except PagamentoError:
            raise
        except Exception as exc:
            logger.exception("Erro ao criar Preference do Checkout Pro no Mercado Pago")
            raise PagamentoError("Não foi possível iniciar o Checkout Pro.") from exc

        resposta = resultado.get("response") if isinstance(resultado, dict) else None
        if (
            not isinstance(resultado, dict)
            or not isinstance(resultado.get("status"), int)
            or not 200 <= resultado["status"] < 300
            or not isinstance(resposta, dict)
            or not resposta
        ):
            raise PagamentoError(
                self._mensagem_erro_api(resultado, "Preference")
                if isinstance(resultado, dict)
                else "Mercado Pago retornou uma resposta inválida."
            )

        preference_id = resposta.get("id")
        checkout_url = (
            resposta.get("sandbox_init_point")
            if usar_sandbox
            else resposta.get("init_point")
        )
        if not preference_id:
            raise PagamentoError(
                "O Mercado Pago aceitou a Preference, mas não retornou seu identificador."
            )
        if not checkout_url:
            raise PagamentoError(
                "O Mercado Pago aceitou a Preference, mas não retornou a URL "
                f"do Checkout Pro{' sandbox' if usar_sandbox else ''}."
            )

        return {
            "preference_id": str(preference_id),
            "status": resposta.get("status", ""),
            "checkout_url": checkout_url,
        }

    def consultar_order(self, order_id: str) -> dict:
        try:
            resultado = self._sdk().order().get(order_id)
        except PagamentoError:
            raise
        except Exception as exc:
            logger.exception("Erro ao consultar Order do Mercado Pago")
            raise PagamentoError("Não foi possível consultar a Order.") from exc

        resposta = resultado.get("response") if isinstance(resultado, dict) else None
        if (
            not isinstance(resultado, dict)
            or resultado.get("status") != 200
            or not isinstance(resposta, dict)
        ):
            raise PagamentoError("Não foi possível consultar a Order.")
        return resposta

    def consultar_pagamento(self, payment_id: str) -> dict:
        try:
            resultado = self._sdk().payment().get(payment_id)
        except PagamentoError:
            raise
        except Exception as exc:
            logger.exception("Erro ao consultar pagamento do Mercado Pago")
            raise PagamentoError("Não foi possível consultar o pagamento.") from exc
        resposta = resultado.get("response") if isinstance(resultado, dict) else None
        if (
            not isinstance(resultado, dict)
            or resultado.get("status") != 200
            or not isinstance(resposta, dict)
        ):
            raise PagamentoError("Não foi possível consultar o pagamento.")
        return resposta