import json
from io import BytesIO
from decimal import Decimal
from pathlib import Path
import tempfile
from unittest.mock import patch
import zipfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
import numpy as np
from PIL import Image

from main.models.digitalizacao_model import (
    CompraFotos,
    EventoDigitalizacao,
    FotoEvento,
    SessaoDigitalizacao,
)
from main.models.configuracoes_pagamento_model import ConfiguracoesPagamento
from main.models.colaborador_model import Colaborador
from main.models.postagem_model import Postagem
from main.services import reconhecimento_facial_service as facial
from main.views.digitalizacao_view import calcular_valor
from main.services.pagamento_service import PagamentoError, PagamentoService


class PhotographerEventTests(TestCase):
    def setUp(self):
        self.photographer = get_user_model().objects.create_user(
            username="fotografo",
            password="senha-segura-123",
            is_staff=True,
        )

    def test_event_management_requires_staff_login(self):
        response = self.client.get(reverse("evento_lista"))

        self.assertRedirects(
            response,
            f'{reverse("fotografo_login")}?next={reverse("evento_lista")}',
        )

    def test_photographer_can_create_event_with_unit_price(self):
        self.client.force_login(self.photographer)

        response = self.client.post(
            reverse("evento_criar"),
            {
                "nome": "Casamento Ana e João",
                "data": "2026-12-20",
                "local": "São Paulo",
                "preco_unitario": "12.50",
                "ativo": "on",
            },
        )

        evento = EventoDigitalizacao.objects.get()
        self.assertRedirects(response, reverse("evento_lista"))
        self.assertEqual(evento.slug, "casamento-ana-e-joao")
        self.assertEqual(evento.preco_unitario, Decimal("12.50"))
        self.assertTrue(evento.ativo)

    def test_photographer_login_uses_custom_screen(self):
        response = self.client.post(
            reverse("fotografo_login"),
            {"username": "fotografo", "password": "senha-segura-123"},
        )

        self.assertRedirects(response, reverse("evento_lista"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.photographer.pk)

    def test_duplicate_event_names_get_unique_slugs(self):
        self.client.force_login(self.photographer)
        dados = {
            "nome": "Festa de aniversário",
            "data": "2026-12-20",
            "local": "",
            "preco_unitario": "5.00",
            "ativo": "on",
        }

        for _ in range(2):
            self.client.post(reverse("evento_criar"), dados)

        self.assertSetEqual(
            set(EventoDigitalizacao.objects.values_list("slug", flat=True)),
            {"festa-de-aniversario", "festa-de-aniversario-2"},
        )

    def test_multiple_active_events_remain_available_for_customer_selection(self):
        anterior = EventoDigitalizacao.objects.create(
            nome="Evento anterior",
            data="2026-12-01",
            ativo=True,
        )
        self.client.force_login(self.photographer)

        self.client.post(
            reverse("evento_criar"),
            {
                "nome": "Novo evento",
                "data": "2026-12-20",
                "local": "",
                "preco_unitario": "10.00",
                "ativo": "on",
            },
        )

        anterior.refresh_from_db()
        atual = EventoDigitalizacao.objects.get(nome="Novo evento")
        self.assertTrue(anterior.ativo)
        self.assertTrue(atual.ativo)

    def test_photographer_can_activate_an_existing_event(self):
        anterior = EventoDigitalizacao.objects.create(
            nome="Evento anterior",
            data="2026-12-01",
            ativo=True,
        )
        proximo = EventoDigitalizacao.objects.create(
            nome="Próximo evento",
            data="2026-12-20",
            ativo=False,
        )
        self.client.force_login(self.photographer)

        response = self.client.post(reverse("evento_ativar", args=[proximo.pk]))

        anterior.refresh_from_db()
        proximo.refresh_from_db()
        self.assertRedirects(response, reverse("evento_lista"))
        self.assertTrue(anterior.ativo)
        self.assertTrue(proximo.ativo)

    def test_photographer_can_deactivate_an_event_without_affecting_others(self):
        selecionado = EventoDigitalizacao.objects.create(
            nome="Evento para desativar",
            data="2026-12-01",
            ativo=True,
        )
        mantido = EventoDigitalizacao.objects.create(
            nome="Evento que continua disponível",
            data="2026-12-02",
            ativo=True,
        )
        self.client.force_login(self.photographer)

        painel = self.client.get(reverse("evento_lista"))
        self.assertContains(
            painel,
            reverse("evento_desativar", args=[selecionado.pk]),
        )
        response = self.client.post(reverse("evento_desativar", args=[selecionado.pk]))

        selecionado.refresh_from_db()
        mantido.refresh_from_db()
        self.assertRedirects(response, reverse("evento_lista"))
        self.assertFalse(selecionado.ativo)
        self.assertTrue(mantido.ativo)

    def test_dashboard_and_result_pages_render_event_price(self):
        evento = EventoDigitalizacao.objects.create(
            nome="Evento",
            data="2026-12-20",
            preco_unitario=Decimal("8.75"),
        )
        sessao = SessaoDigitalizacao.objects.create(
            evento=evento,
            codigo="TESTE123",
            total_fotos_encontradas=4,
            valor_total=Decimal("35.00"),
        )
        self.client.force_login(self.photographer)

        dashboard = self.client.get(reverse("evento_lista"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "R$ 8.75")

        resultado = self.client.get(reverse("resultado", args=[sessao.codigo]))
        self.assertEqual(resultado.status_code, 200)
        self.assertContains(resultado, "R$ 35.00")
        self.assertContains(resultado, "8.75 por foto")

    def test_staff_can_configure_mercado_pago_token_without_exposing_it(self):
        self.client.force_login(self.photographer)
        url = reverse("configuracoes_pagamento")

        pagina = self.client.get(url)
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, "Access Token do Mercado Pago")
        self.assertContains(pagina, reverse("configuracoes_pagamento"))

        response = self.client.post(
            url,
            {
                "access_token": "APP_USR-token-secreto",
                "ambiente_teste": "on",
            },
        )

        self.assertRedirects(response, url)
        configuracoes = ConfiguracoesPagamento.objects.get()
        self.assertEqual(configuracoes.get_token(), "APP_USR-token-secreto")
        self.assertTrue(configuracoes.ambiente_teste)

        pagina = self.client.get(url)
        self.assertContains(pagina, "Já existe um Access Token configurado")
        self.assertNotContains(pagina, "APP_USR-token-secreto")

        self.client.post(url, {"access_token": "", "ambiente_teste": "on"})
        configuracoes.refresh_from_db()
        self.assertEqual(configuracoes.get_token(), "APP_USR-token-secreto")
        self.assertTrue(configuracoes.ambiente_teste)

    def test_payment_configuration_requires_staff_login(self):
        response = self.client.get(reverse("configuracoes_pagamento"))

        self.assertRedirects(
            response,
            f'{reverse("fotografo_login")}?next={reverse("configuracoes_pagamento")}',
        )

    def test_photo_total_uses_event_unit_price(self):
        evento = EventoDigitalizacao.objects.create(
            nome="Evento",
            data="2026-12-20",
            preco_unitario=Decimal("8.75"),
        )

        self.assertEqual(calcular_valor(4, evento), Decimal("35.00"))


class DigitalizacaoTests(TestCase):
    def test_scan_offers_all_active_events_and_excludes_inactive_events(self):
        EventoDigitalizacao.objects.create(
            nome="Evento público",
            data="2026-12-20",
            ativo=True,
        )
        EventoDigitalizacao.objects.create(
            nome="Evento privado",
            data="2026-12-21",
            ativo=False,
        )

        response = self.client.get(reverse("scan"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Selecione o evento")
        self.assertContains(response, "Evento público")
        self.assertNotContains(response, "Evento privado")
        self.assertContains(response, "window.location.assign(json.url)")
        self.assertNotContains(response, 'id="linkResultado"')

    @patch(
        "main.views.digitalizacao_view.facial.buscar_fotos_por_rosto",
        return_value=["foto.jpg", "foto2.jpg"],
    )
    @patch("main.views.digitalizacao_view.facial.ler_imagem_bytes", return_value=object())
    def test_face_search_uses_active_event_price(self, _ler_imagem, _buscar_fotos):
        evento = EventoDigitalizacao.objects.create(
            nome="Evento ativo",
            data="2026-12-20",
            preco_unitario=Decimal("8.75"),
            ativo=True,
        )
        EventoDigitalizacao.objects.create(
            nome="Outro evento ativo",
            data="2026-12-21",
            ativo=True,
        )

        response = self.client.post(
            reverse("buscar_rosto"),
            {
                "foto": SimpleUploadedFile("selfie.jpg", b"image bytes", content_type="image/jpeg"),
                "evento": str(evento.pk),
            },
        )

        sessao = SessaoDigitalizacao.objects.get()
        self.assertEqual(response.status_code, 200)
        _buscar_fotos.assert_called_once_with(
            _ler_imagem.return_value,
            evento_slug=evento.slug,
        )
        self.assertEqual(sessao.evento, evento)
        self.assertEqual(sessao.valor_total, Decimal("17.50"))

    def test_face_search_requires_an_active_event_selection(self):
        evento = EventoDigitalizacao.objects.create(
            nome="Evento inativo",
            data="2026-12-20",
            ativo=False,
        )
        response = self.client.post(
            reverse("buscar_rosto"),
            {
                "foto": SimpleUploadedFile("selfie.jpg", b"image bytes", content_type="image/jpeg"),
                "evento": str(evento.pk),
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(SessaoDigitalizacao.objects.exists())

    def test_face_search_requires_event_id(self):
        EventoDigitalizacao.objects.create(
            nome="Evento",
            data="2026-12-20",
            ativo=True,
        )

        response = self.client.post(
            reverse("buscar_rosto"),
            {"foto": SimpleUploadedFile("selfie.jpg", b"image bytes", content_type="image/jpeg")},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Selecione o evento", response.json()["erro"])

    @patch(
        "main.services.reconhecimento_facial_service.indexar_pasta",
        return_value={
            "casamento/cerimonia.jpg": np.array([[1.0]], dtype=np.float32),
            "festival/palco.jpg": np.array([[1.0]], dtype=np.float32),
            "foto-na-raiz.jpg": np.array([[1.0]], dtype=np.float32),
        },
    )
    @patch(
        "main.services.reconhecimento_facial_service._extrair_rostos",
        return_value=[(1.0, np.array([1.0], dtype=np.float32))],
    )
    @patch(
        "main.services.reconhecimento_facial_service.limite_similaridade",
        return_value=0.5,
    )
    def test_face_search_only_returns_photos_from_selected_event(
        self, _limite, _rostos, _indice
    ):
        fotos = facial.buscar_fotos_por_rosto(object(), evento_slug="casamento")

        self.assertSetEqual(set(fotos), {"casamento/cerimonia.jpg"})


class WatermarkedPreviewTests(TestCase):
    def test_preview_uses_the_site_logo_as_a_visible_watermark(self):
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            caminho_foto = Path(pasta_temporaria) / "foto.jpg"
            Image.new("RGB", (1200, 800), color=(18, 18, 18)).save(caminho_foto)
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                previa = facial.gerar_previa("foto.jpg")

        imagem_resultado = np.asarray(Image.open(BytesIO(previa)).convert("RGB"))
        self.assertEqual(imagem_resultado.shape, (480, 720, 3))
        self.assertGreater(float(imagem_resultado.mean()), 18)


class PhotoDownloadTests(TestCase):
    def setUp(self):
        self.evento = EventoDigitalizacao.objects.create(
            nome="Evento para download",
            data="2026-12-20",
            preco_unitario=Decimal("10.00"),
        )
        self.sessao = SessaoDigitalizacao.objects.create(
            evento=self.evento,
            codigo="DOWNLOAD1",
            fotos_encontradas=[
                f"{self.evento.slug}/primeira.jpg",
                f"{self.evento.slug}/segunda.png",
            ],
            total_fotos_encontradas=2,
            valor_total=Decimal("20.00"),
        )

    def _gravar_originais(self, pasta):
        pasta_evento = Path(pasta) / self.evento.slug
        pasta_evento.mkdir(parents=True)
        originais = {
            "primeira.jpg": b"original-jpeg-bytes",
            "segunda.png": b"original-png-bytes",
        }
        for nome, conteudo in originais.items():
            (pasta_evento / nome).write_bytes(conteudo)
        (pasta_evento / "fora-da-sessao.jpg").write_bytes(b"not-in-this-session")
        return originais

    def test_original_download_is_denied_until_payment_is_confirmed(self):
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            self._gravar_originais(pasta_temporaria)
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                individual = self.client.get(
                    reverse("baixar_foto", args=[self.sessao.codigo, 0])
                )
                zip_response = self.client.get(
                    reverse("baixar_fotos_zip", args=[self.sessao.codigo])
                )

        self.assertEqual(individual.status_code, 403)
        self.assertEqual(zip_response.status_code, 403)

    def test_paid_individual_download_returns_the_original_bytes(self):
        self.sessao.pago = True
        self.sessao.save(update_fields=["pago"])
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            originais = self._gravar_originais(pasta_temporaria)
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                response = self.client.get(
                    reverse("baixar_foto", args=[self.sessao.codigo, 0])
                )
                conteudo = b"".join(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(conteudo, originais["primeira.jpg"])
        self.assertIn('filename="foto-1.jpg"', response["Content-Disposition"])
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_paid_zip_contains_only_session_originals_without_recompression(self):
        self.sessao.pago = True
        self.sessao.save(update_fields=["pago"])
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            originais = self._gravar_originais(pasta_temporaria)
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                response = self.client.get(
                    reverse("baixar_fotos_zip", args=[self.sessao.codigo])
                )
                conteudo_zip = b"".join(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        with zipfile.ZipFile(BytesIO(conteudo_zip)) as pacote:
            self.assertSetEqual(set(pacote.namelist()), {"foto-1.jpg", "foto-2.png"})
            self.assertEqual(pacote.read("foto-1.jpg"), originais["primeira.jpg"])
            self.assertEqual(pacote.read("foto-2.png"), originais["segunda.png"])

    def test_download_cannot_address_a_photo_outside_the_session(self):
        self.sessao.pago = True
        self.sessao.save(update_fields=["pago"])

        response = self.client.get(
            reverse("baixar_foto", args=[self.sessao.codigo, 2])
        )

        self.assertEqual(response.status_code, 404)

    def test_download_rejects_paths_outside_the_private_photo_root(self):
        self.sessao.pago = True
        self.sessao.fotos_encontradas = ["../fora-da-sessao.jpg"]
        self.sessao.save(update_fields=["pago", "fotos_encontradas"])

        with tempfile.TemporaryDirectory() as pasta_temporaria:
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                response = self.client.get(
                    reverse("baixar_foto", args=[self.sessao.codigo, 0])
                )

        self.assertEqual(response.status_code, 404)

    def test_paid_result_page_offers_individual_and_zip_downloads(self):
        self.sessao.pago = True
        self.sessao.save(update_fields=["pago"])

        response = self.client.get(reverse("resultado", args=[self.sessao.codigo]))

        self.assertContains(response, reverse("baixar_fotos_zip", args=[self.sessao.codigo]))
        self.assertContains(
            response,
            reverse("baixar_foto", args=[self.sessao.codigo, 0]),
        )
        self.assertContains(response, "Baixar fotos em ZIP")
        self.assertContains(response, "Prefere sem ZIP?")
        self.assertContains(response, "Baixar esta foto")
        self.assertContains(response, 'id="photo-lightbox"')
        self.assertContains(response, "Ajustar à tela")

    def test_result_page_shows_individual_photo_selection_and_initial_total(self):
        response = self.client.get(reverse("resultado", args=[self.sessao.codigo]))

        self.assertContains(response, 'name="fotos"')
        self.assertContains(response, 'id="selected-photo-count">2</span>')
        self.assertContains(response, 'id="selected-photo-total">20.00</span>')

    def test_purchase_download_only_returns_selected_photo(self):
        compra = CompraFotos.objects.create(
            sessao=self.sessao,
            codigo="BUY12345",
            indices_fotos=[1],
            valor_total=Decimal("10.00"),
            pago=True,
        )
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            originais = self._gravar_originais(pasta_temporaria)
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria):
                individual = self.client.get(
                    reverse(
                        "baixar_foto_compra",
                        args=[self.sessao.codigo, compra.codigo, 1],
                    )
                )
                response_zip = self.client.get(
                    reverse(
                        "baixar_compra_zip",
                        args=[self.sessao.codigo, compra.codigo],
                    )
                )
                conteudo_zip = b"".join(response_zip.streaming_content)

        self.assertEqual(b"".join(individual.streaming_content), originais["segunda.png"])
        with zipfile.ZipFile(BytesIO(conteudo_zip)) as pacote:
            self.assertEqual(pacote.namelist(), ["foto-2.png"])
            self.assertEqual(pacote.read("foto-2.png"), originais["segunda.png"])

    def test_purchase_download_cannot_address_an_unselected_photo(self):
        compra = CompraFotos.objects.create(
            sessao=self.sessao,
            codigo="BUY54321",
            indices_fotos=[1],
            valor_total=Decimal("10.00"),
            pago=True,
        )

        response = self.client.get(
            reverse(
                "baixar_foto_compra",
                args=[self.sessao.codigo, compra.codigo, 0],
            )
        )

        self.assertEqual(response.status_code, 404)


class PageLayoutTests(TestCase):
    def test_public_pages_use_their_own_layout_class_and_current_stylesheet(self):
        pages = (
            (reverse("home"), "home-page"),
            (reverse("scan"), "scan-page"),
            (reverse("pacote_lista"), "package-list-page"),
            (reverse("postagem_lista"), "portfolio-page"),
            (reverse("orcamento"), "quote-page"),
            (reverse("fotografo_login"), "photographer-page"),
        )

        for url, body_class in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(f'<body class="{body_class}">', response.content.decode())
                self.assertContains(response, "css/style.css?v=22")
                self.assertContains(response, "js/app.js?v=21")

    def test_home_and_collaborator_photos_are_not_forced_to_grayscale(self):
        stylesheet = Path(__file__).resolve().parents[1] / "static" / "css" / "style.css"
        css = stylesheet.read_text(encoding="utf-8")

        for selector in (".hero-fundo", ".evento-card img", ".parceiro img"):
            with self.subTest(selector=selector):
                regra = css.split(selector + " {", 1)[1].split("}", 1)[0]
                self.assertNotIn("grayscale", regra)


class PhotoUploadTests(TestCase):
    def setUp(self):
        self.photographer = get_user_model().objects.create_user(
            username="fotografo",
            password="senha-segura-123",
            is_staff=True,
        )
        self.evento = EventoDigitalizacao.objects.create(
            nome="Evento para fotos",
            data="2026-12-20",
            ativo=True,
        )
        self.client.force_login(self.photographer)

    def _imagem_jpeg(self, nome):
        arquivo = BytesIO()
        Image.new("RGB", (20, 20), color="gold").save(arquivo, format="JPEG")
        return SimpleUploadedFile(nome, arquivo.getvalue(), content_type="image/jpeg")

    def test_photographer_uploads_multiple_photos_to_event_search_directory(self):
        storage = FotoEvento._meta.get_field("imagem").storage
        storage.__dict__.pop("location", None)
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            with patch.object(storage, "base_location", pasta_temporaria):
                pagina = self.client.get(reverse("evento_fotos", args=[self.evento.pk]))
                self.assertEqual(pagina.status_code, 200)
                self.assertContains(pagina, 'name="fotos"')
                self.assertContains(pagina, "multiple")
                self.assertContains(pagina, 'id="upload-previews"')
                self.assertContains(pagina, 'id="upload-progress-bar"')
                response = self.client.post(
                    reverse("evento_fotos", args=[self.evento.pk]),
                    {
                        "fotos": [
                            self._imagem_jpeg("cerimonia.jpg"),
                            self._imagem_jpeg("festa.jpg"),
                        ]
                    },
                )

                self.assertRedirects(
                    response,
                    reverse("evento_fotos", args=[self.evento.pk]),
                )
                fotos = list(FotoEvento.objects.filter(evento=self.evento))
                self.assertEqual(len(fotos), 2)
                for foto in fotos:
                    caminho = Path(foto.imagem.path)
                    self.assertTrue(caminho.is_file())
                    self.assertEqual(caminho.parent.name, self.evento.slug)
                preview = self.client.get(
                    reverse("fotografo_foto_preview", args=[fotos[0].pk])
                )
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview["Content-Type"], "image/jpeg")
            storage.__dict__.pop("location", None)

    def test_ajax_upload_returns_confirmation_after_saving_photos(self):
        storage = FotoEvento._meta.get_field("imagem").storage
        storage.__dict__.pop("location", None)
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            with patch.object(storage, "base_location", pasta_temporaria):
                response = self.client.post(
                    reverse("evento_fotos", args=[self.evento.pk]),
                    {"fotos": [self._imagem_jpeg("cerimonia.jpg")]},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json(),
                    {"redirect": reverse("evento_fotos", args=[self.evento.pk])},
                )
                self.assertEqual(FotoEvento.objects.filter(evento=self.evento).count(), 1)
            storage.__dict__.pop("location", None)

    def test_ajax_upload_returns_validation_errors_as_json(self):
        response = self.client.post(
            reverse("evento_fotos", args=[self.evento.pk]),
            {
                "fotos": [
                    SimpleUploadedFile(
                        "invalida.jpg",
                        b"not an image",
                        content_type="image/jpeg",
                    )
                ]
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("fotos", response.json()["errors"])

    def test_photo_upload_requires_photographer_authentication(self):
        self.client.logout()

        response = self.client.post(
            reverse("evento_fotos", args=[self.evento.pk]),
            {"fotos": self._imagem_jpeg("cerimonia.jpg")},
        )

        self.assertRedirects(
            response,
            f'{reverse("fotografo_login")}?next={reverse("evento_fotos", args=[self.evento.pk])}',
        )
        preview = self.client.get(reverse("fotografo_foto_preview", args=[999]))
        self.assertRedirects(
            preview,
            f'{reverse("fotografo_login")}?next={reverse("fotografo_foto_preview", args=[999])}',
        )


class ColaboradorAreaTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(self.media_dir.cleanup)
        self.photographer = get_user_model().objects.create_user(
            username="colaborador-admin",
            password="senha-segura-123",
            is_staff=True,
        )

    def _logo(self, name="logo.jpg"):
        arquivo = BytesIO()
        Image.new("RGB", (30, 20), color="gold").save(arquivo, format="JPEG")
        return SimpleUploadedFile(name, arquivo.getvalue(), content_type="image/jpeg")

    def _create_colaborador(self):
        return Colaborador.objects.create(
            nome="Estúdio Parceiro",
            instagram_url="https://www.instagram.com/estudio/",
            whatsapp="+55 (11) 99999-9999",
            logo=self._logo(),
        )

    def test_colaborador_area_requires_staff_login(self):
        url = reverse("colaborador_lista")
        response = self.client.get(url)
        self.assertRedirects(response, f'{reverse("fotografo_login")}?next={url}')

        usuario = get_user_model().objects.create_user(
            username="cliente",
            password="senha-segura-123",
        )
        self.client.force_login(usuario)
        response = self.client.get(url)
        self.assertRedirects(response, f'{reverse("fotografo_login")}?next={url}')

    def test_staff_can_create_edit_and_remove_colaboradores(self):
        self.client.force_login(self.photographer)
        response = self.client.post(
            reverse("colaborador_criar"),
            {
                "nome": "Estúdio Parceiro",
                "instagram_url": "https://www.instagram.com/estudio/",
                "whatsapp": "+55 (11) 99999-9999",
                "logo": self._logo(),
            },
        )

        colaborador = Colaborador.objects.get()
        self.assertRedirects(response, reverse("colaborador_lista"))
        self.assertEqual(colaborador.whatsapp_url, "https://wa.me/5511999999999")
        logo_anterior = colaborador.logo.name
        self.assertTrue(colaborador.logo.storage.exists(logo_anterior))

        response = self.client.post(
            reverse("colaborador_editar", args=[colaborador.pk]),
            {
                "nome": "Estúdio Atualizado",
                "instagram_url": "https://www.instagram.com/estudio-atualizado/",
                "whatsapp": "5511988887777",
                "logo": self._logo("logo-nova.jpg"),
            },
        )
        colaborador.refresh_from_db()
        self.assertRedirects(response, reverse("colaborador_lista"))
        self.assertEqual(colaborador.nome, "Estúdio Atualizado")
        self.assertFalse(colaborador.logo.storage.exists(logo_anterior))

        response = self.client.get(reverse("colaborador_excluir", args=[colaborador.pk]))
        self.assertEqual(response.status_code, 200)
        logo_atual = colaborador.logo.name
        response = self.client.post(reverse("colaborador_excluir", args=[colaborador.pk]))
        self.assertRedirects(response, reverse("colaborador_lista"))
        self.assertFalse(Colaborador.objects.exists())
        self.assertFalse(colaborador.logo.storage.exists(logo_atual))

    def test_invalid_whatsapp_is_rejected(self):
        self.client.force_login(self.photographer)
        response = self.client.post(
            reverse("colaborador_criar"),
            {
                "nome": "Estúdio Parceiro",
                "instagram_url": "https://www.instagram.com/estudio/",
                "whatsapp": "123",
                "logo": self._logo(),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Colaborador.objects.exists())
        self.assertContains(response, "Informe o WhatsApp com DDI e DDD")

    def test_banner_is_global_and_hidden_when_there_are_no_colaboradores(self):
        self._create_colaborador()
        for url in (reverse("home"), reverse("scan")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "collaborators-banner")
                self.assertContains(response, "Estúdio Parceiro")
                self.assertContains(response, "https://wa.me/5511999999999")
                self.assertContains(response, "noopener noreferrer")

    def test_banner_is_not_rendered_without_colaboradores(self):
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, "collaborators-banner")


class PagamentoServicePreferenceTests(TestCase):
    def setUp(self):
        ConfiguracoesPagamento.objects.create(
            access_token="APP_USR-teste",
            user_id="123",
        )

    def test_checkout_pro_preference_payload_and_checkout_url(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 201,
            "response": {
                "id": "PREF-123",
                "status": "active",
                "init_point": "https://www.mercadopago.com.br/checkout",
            },
        }

        resultado = service.criar_preferencia_checkout(
            valor=Decimal("35.00"),
            descricao="4 fotos - Evento",
            email_cliente="",
            codigo_sessao="SESSAO123",
            success_url="https://site.example.com/resultado/SESSAO123?checkout=success",
            failure_url="https://site.example.com/resultado/SESSAO123?checkout=failure",
            pending_url="https://site.example.com/resultado/SESSAO123?checkout=pending",
        )

        self.assertEqual(resultado["preference_id"], "PREF-123")
        self.assertEqual(
            resultado["checkout_url"],
            "https://www.mercadopago.com.br/checkout",
        )
        payload = sdk.return_value.preference.return_value.create.call_args.args[0]
        self.assertEqual(payload["external_reference"], "SESSAO123")
        self.assertEqual(payload["items"][0]["unit_price"], 35.0)
        self.assertEqual(payload["items"][0]["currency_id"], "BRL")
        self.assertNotIn("payment_methods", payload)
        self.assertEqual(
            payload["back_urls"]["success"],
            "https://site.example.com/resultado/SESSAO123?checkout=success",
        )
        self.assertEqual(payload["auto_return"], "approved")
        self.assertNotIn("payer", payload)
        self.assertNotIn("notification_url", payload)

    def test_test_access_token_uses_sandbox_init_point_without_return_urls(self):
        ConfiguracoesPagamento.objects.update(
            access_token="APP_USR-token-de-teste",
            ambiente_teste=True,
        )
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 201,
            "response": {
                "id": "PREF-TEST-123",
                "status": "active",
                "init_point": "https://www.mercadopago.com.br/checkout",
                "sandbox_init_point": "https://sandbox.mercadopago.com/checkout",
            },
        }

        resultado = service.criar_preferencia_checkout(
            valor=Decimal("17.50"),
            descricao="2 fotos - Evento de teste",
            email_cliente="",
            codigo_sessao="SESSAO-TESTE",
        )

        self.assertEqual(
            resultado["checkout_url"],
            "https://sandbox.mercadopago.com/checkout",
        )
        payload = sdk.return_value.preference.return_value.create.call_args.args[0]
        self.assertNotIn("back_urls", payload)
        self.assertNotIn("auto_return", payload)

    def test_production_mode_uses_init_point_with_test_credential_prefix(self):
        ConfiguracoesPagamento.objects.update(
            access_token="APP_USR-token-de-teste",
            ambiente_teste=False,
        )
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 201,
            "response": {
                "id": "PREF-PROD-123",
                "status": "active",
                "init_point": "https://www.mercadopago.com.br/checkout",
                "sandbox_init_point": "https://sandbox.mercadopago.com/checkout",
            },
        }

        resultado = service.criar_preferencia_checkout(
            valor=Decimal("17.50"),
            descricao="2 fotos - Evento",
            email_cliente="",
            codigo_sessao="SESSAO123",
        )

        self.assertEqual(
            resultado["checkout_url"],
            "https://www.mercadopago.com.br/checkout",
        )

    def test_preference_creation_rejects_incomplete_api_response(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 201,
            "response": {"id": "PREF-123"},
        }

        with self.assertRaisesMessage(PagamentoError, "não retornou a URL do Checkout Pro"):
            service.criar_preferencia_checkout(
                valor=Decimal("10.00"),
                descricao="Fotos",
                email_cliente="",
                codigo_sessao="SESSAO123",
                success_url="https://site.example.com/success",
                failure_url="https://site.example.com/failure",
                pending_url="https://site.example.com/pending",
            )

    def test_api_error_response_includes_mercado_pago_cause(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 400,
            "response": {
                "message": "body.invalid",
                "cause": [
                    {
                        "code": "invalid_parameter",
                        "description": "items[0].unit_price is invalid",
                    }
                ],
            },
        }

        with self.assertRaises(PagamentoError) as erro:
            service.criar_preferencia_checkout(
                valor=Decimal("10.00"),
                descricao="Fotos",
                email_cliente="",
                codigo_sessao="SESSAO123",
                success_url="https://site.example.com/success",
                failure_url="https://site.example.com/failure",
                pending_url="https://site.example.com/pending",
            )

        self.assertIn("HTTP 400", str(erro.exception))
        self.assertIn("invalid_parameter", str(erro.exception))
        self.assertIn("items[0].unit_price is invalid", str(erro.exception))

    def test_empty_bad_request_response_has_actionable_error(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 400,
            "response": None,
        }

        with self.assertRaises(PagamentoError) as erro:
            service.criar_preferencia_checkout(
                valor=Decimal("10.00"),
                descricao="Fotos",
                email_cliente="",
                codigo_sessao="SESSAO123",
                success_url="https://site.example.com/success",
                failure_url="https://site.example.com/failure",
                pending_url="https://site.example.com/pending",
            )

        self.assertIn("HTTP 400", str(erro.exception))
        self.assertIn("Preference", str(erro.exception))
        self.assertIn("sem informar detalhes", str(erro.exception))
        self.assertIn("token é da aplicação e do ambiente corretos", str(erro.exception))

    def test_non_public_or_http_return_urls_fail_before_api_call(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)

        with self.assertRaisesMessage(PagamentoError, "URLs de retorno públicas em HTTPS"):
            service.criar_preferencia_checkout(
                valor=Decimal("10.00"),
                descricao="Fotos",
                email_cliente="",
                codigo_sessao="SESSAO123",
                success_url="http://localhost/success",
                failure_url="https://site.example.com/failure",
                pending_url="https://site.example.com/pending",
            )

        sdk.assert_not_called()

    def test_any_successful_http_status_with_checkout_data_is_accepted(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.return_value = {
            "status": 202,
            "response": {
                "id": "PREF-202",
                "init_point": "https://www.mercadopago.com.br/checkout",
            },
        }

        resultado = service.criar_preferencia_checkout(
            valor=Decimal("10.00"),
            descricao="Fotos",
            email_cliente="",
            codigo_sessao="SESSAO123",
            success_url="https://site.example.com/success",
            failure_url="https://site.example.com/failure",
            pending_url="https://site.example.com/pending",
        )

        self.assertEqual(resultado["preference_id"], "PREF-202")

    def test_order_lookup_returns_canonical_api_response(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        expected = {"id": "ORDER-123", "status": "processed"}
        sdk.return_value.order.return_value.get.return_value = {
            "status": 200,
            "response": expected,
        }

        self.assertEqual(service.consultar_order("ORDER-123"), expected)

    def test_order_creation_wraps_sdk_errors(self):
        service = PagamentoService()
        patcher = patch.object(service, "_sdk")
        sdk = patcher.start()
        self.addCleanup(patcher.stop)
        sdk.return_value.preference.return_value.create.side_effect = RuntimeError("API error")

        with self.assertRaisesMessage(PagamentoError, "Não foi possível iniciar"):
            service.criar_preferencia_checkout(
                valor=Decimal("10.00"),
                descricao="Fotos",
                email_cliente="",
                codigo_sessao="SESSAO123",
                success_url="https://site.example.com/success",
                failure_url="https://site.example.com/failure",
                pending_url="https://site.example.com/pending",
            )


class CheckoutProFlowTests(TestCase):
    def setUp(self):
        self.evento = EventoDigitalizacao.objects.create(
            nome="Evento Checkout",
            data="2026-12-20",
            preco_unitario=Decimal("8.75"),
        )
        self.sessao = SessaoDigitalizacao.objects.create(
            evento=self.evento,
            codigo="CHECK123",
            total_fotos_encontradas=4,
            valor_total=Decimal("35.00"),
        )

    @patch(
        "main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout",
        return_value={
            "preference_id": "PREF-123",
            "status": "active",
            "checkout_url": "https://www.mercadopago.com.br/checkout",
        },
    )
    def test_checkout_endpoint_saves_preference_and_redirects_to_checkout(
        self, criar_preference
    ):
        response = self.client.post(
            reverse("criar_checkout_pro", args=[self.sessao.codigo]),
            HTTP_HOST="site.example.com",
            HTTP_X_FORWARDED_PROTO="https",
        )

        self.sessao.refresh_from_db()
        self.assertRedirects(
            response,
            "https://www.mercadopago.com.br/checkout",
            fetch_redirect_response=False,
        )
        self.assertEqual(self.sessao.mercado_pago_preference_id, "PREF-123")
        self.assertEqual(
            self.sessao.checkout_url,
            "https://www.mercadopago.com.br/checkout",
        )
        self.assertFalse(self.sessao.pago)
        kwargs = criar_preference.call_args.kwargs
        self.assertEqual(kwargs["valor"], Decimal("35.00"))
        self.assertEqual(kwargs["codigo_sessao"], "CHECK123")
        self.assertIn("?checkout=success", kwargs["success_url"])
        self.assertTrue(kwargs["success_url"].startswith("https://"))
        self.assertTrue(kwargs["failure_url"].startswith("https://"))
        self.assertTrue(kwargs["pending_url"].startswith("https://"))

    @patch(
        "main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout",
        return_value={
            "preference_id": "PREF-PHOTO-123",
            "status": "active",
            "checkout_url": "https://www.mercadopago.com.br/checkout",
        },
    )
    def test_photo_checkout_uses_only_selected_indices_and_server_price(
        self, criar_preference
    ):
        self.sessao.fotos_encontradas = ["evento/1.jpg", "evento/2.jpg", "evento/3.jpg"]
        self.sessao.save(update_fields=["fotos_encontradas"])

        response = self.client.post(
            reverse("criar_checkout_fotos", args=[self.sessao.codigo]),
            {"fotos": ["0", "2"]},
            HTTP_HOST="site.example.com",
            HTTP_X_FORWARDED_PROTO="https",
        )

        compra = CompraFotos.objects.get(sessao=self.sessao)
        self.assertRedirects(
            response,
            "https://www.mercadopago.com.br/checkout",
            fetch_redirect_response=False,
        )
        self.assertEqual(compra.indices_fotos, [0, 2])
        self.assertEqual(compra.valor_total, Decimal("17.50"))
        kwargs = criar_preference.call_args.kwargs
        self.assertEqual(kwargs["valor"], Decimal("17.50"))
        self.assertEqual(kwargs["codigo_sessao"], compra.codigo)
        self.assertIn(f"compra={compra.codigo}", kwargs["success_url"])

    def test_photo_checkout_rejects_an_out_of_range_index(self):
        self.sessao.fotos_encontradas = ["evento/1.jpg"]
        self.sessao.save(update_fields=["fotos_encontradas"])

        response = self.client.post(
            reverse("criar_checkout_fotos", args=[self.sessao.codigo]),
            {"fotos": ["1"]},
        )

        self.assertRedirects(response, reverse("resultado", args=[self.sessao.codigo]))
        self.assertFalse(CompraFotos.objects.filter(sessao=self.sessao).exists())

    @patch("main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout")
    def test_existing_preference_is_reused_on_checkout_retry(self, criar_preference):
        self.sessao.mercado_pago_preference_id = "PREF-EXISTING"
        self.sessao.checkout_url = "https://www.mercadopago.com.br/checkout"
        self.sessao.save(
            update_fields=["mercado_pago_preference_id", "checkout_url"]
        )

        response = self.client.post(
            reverse("criar_checkout_pro", args=[self.sessao.codigo])
        )

        self.assertRedirects(
            response,
            self.sessao.checkout_url,
            fetch_redirect_response=False,
        )
        criar_preference.assert_not_called()

    @patch(
        "main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout",
        return_value={
            "preference_id": "PREF-HTTPS",
            "status": "active",
            "checkout_url": "https://www.mercadopago.com.br/checkout",
        },
    )
    def test_configured_public_base_url_is_used_for_checkout_returns(
        self, criar_preference
    ):
        with override_settings(
            CHECKOUT_PUBLIC_BASE_URL="https://fotos.example.com/galeria/"
        ):
            response = self.client.post(
                reverse("criar_checkout_pro", args=[self.sessao.codigo]),
                HTTP_HOST="localhost:8000",
            )

        self.assertEqual(response.status_code, 302)
        kwargs = criar_preference.call_args.kwargs
        self.assertEqual(
            kwargs["success_url"],
            "https://fotos.example.com/galeria/resultado/CHECK123/?checkout=success",
        )
        self.assertEqual(
            kwargs["failure_url"],
            "https://fotos.example.com/galeria/resultado/CHECK123/?checkout=failure",
        )
        self.assertEqual(
            kwargs["pending_url"],
            "https://fotos.example.com/galeria/resultado/CHECK123/?checkout=pending",
        )

    @patch(
        "main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout",
        return_value={
            "preference_id": "PREF-LOCAL-TEST",
            "status": "active",
            "checkout_url": "https://sandbox.mercadopago.com/checkout",
        },
    )
    def test_localhost_without_public_callback_still_redirects_to_sandbox(
        self, criar_preference
    ):
        response = self.client.post(
            reverse("criar_checkout_pro", args=[self.sessao.codigo]),
            HTTP_HOST="localhost:8000",
        )

        self.assertRedirects(
            response,
            "https://sandbox.mercadopago.com/checkout",
            fetch_redirect_response=False,
        )
        kwargs = criar_preference.call_args.kwargs
        self.assertIsNone(kwargs["success_url"])
        self.assertIsNone(kwargs["failure_url"])
        self.assertIsNone(kwargs["pending_url"])

    @patch(
        "main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout",
        side_effect=PagamentoError(
            "Mercado Pago (HTTP 400): invalid_parameter: URL de retorno inválida"
        ),
    )
    def test_checkout_api_error_is_shown_to_the_customer(self, _criar_preference):
        response = self.client.post(
            reverse("criar_checkout_pro", args=[self.sessao.codigo])
        )
        self.assertRedirects(
            response,
            reverse("resultado", args=[self.sessao.codigo]),
            fetch_redirect_response=False,
        )
        pagina = self.client.get(reverse("resultado", args=[self.sessao.codigo]))
        self.assertContains(pagina, "HTTP 400")
        self.assertContains(pagina, "URL de retorno inválida")

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_order",
        return_value={
            "id": "ORDER-123",
            "status": "processed",
            "total_amount": "35.00",
            "total_paid_amount": "35.00",
            "external_reference": "CHECK123",
        },
    )
    def test_webhook_marks_paid_only_after_order_is_confirmed(self, _consultar_order):
        self.sessao.mercado_pago_order_id = "ORDER-123"
        self.sessao.save(update_fields=["mercado_pago_order_id"])

        response = self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "orders", "data": {"id": "ORDER-123"}}),
            content_type="application/json",
        )

        self.sessao.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.sessao.pago)
        self.assertEqual(self.sessao.pagamento_status, "processed")

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-123",
            "preference_id": "PREF-123",
            "external_reference": "CHECK123",
            "status": "approved",
            "currency_id": "BRL",
            "transaction_amount": "35.00",
        },
    )
    def test_preference_payment_webhook_marks_session_paid(
        self, _consultar_pagamento
    ):
        self.sessao.mercado_pago_preference_id = "PREF-123"
        self.sessao.save(update_fields=["mercado_pago_preference_id"])

        response = self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "payment", "data": {"id": "PAY-123"}}),
            content_type="application/json",
        )

        self.sessao.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.sessao.pago)
        self.assertEqual(self.sessao.pagamento_id, "PAY-123")
        self.assertEqual(self.sessao.pagamento_status, "approved")

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-123",
            "preference_id": "PREF-123",
            "external_reference": "CHECK123",
            "status": "approved",
            "currency_id": "BRL",
            "transaction_amount": "20.00",
        },
    )
    def test_preference_payment_webhook_rejects_wrong_amount(
        self, _consultar_pagamento
    ):
        self.sessao.mercado_pago_preference_id = "PREF-123"
        self.sessao.save(update_fields=["mercado_pago_preference_id"])

        self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "payment", "data": {"id": "PAY-123"}}),
            content_type="application/json",
        )

        self.sessao.refresh_from_db()
        self.assertFalse(self.sessao.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-PHOTO-123",
            "preference_id": "PREF-PHOTO-123",
            "external_reference": "BUY-CHECK1",
            "status": "approved",
            "currency_id": "BRL",
            "transaction_amount": "8.75",
        },
    )
    def test_photo_purchase_webhook_confirms_only_the_purchase(self, _consultar_pagamento):
        compra = CompraFotos.objects.create(
            sessao=self.sessao,
            codigo="BUY-CHECK1",
            indices_fotos=[0],
            valor_total=Decimal("8.75"),
            mercado_pago_preference_id="PREF-PHOTO-123",
        )

        response = self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "payment", "data": {"id": "PAY-PHOTO-123"}}),
            content_type="application/json",
        )

        compra.refresh_from_db()
        self.sessao.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(compra.pago)
        self.assertFalse(self.sessao.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-PHOTO-123",
            "preference_id": "PREF-PHOTO-123",
            "external_reference": "BUY-CHECK2",
            "status": "approved",
            "currency_id": "BRL",
            "transaction_amount": "20.00",
        },
    )
    def test_photo_purchase_webhook_rejects_an_amount_mismatch(self, _consultar_pagamento):
        compra = CompraFotos.objects.create(
            sessao=self.sessao,
            codigo="BUY-CHECK2",
            indices_fotos=[0],
            valor_total=Decimal("8.75"),
            mercado_pago_preference_id="PREF-PHOTO-123",
        )

        self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "payment", "data": {"id": "PAY-PHOTO-123"}}),
            content_type="application/json",
        )

        compra.refresh_from_db()
        self.assertFalse(compra.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_order",
        return_value={
            "id": "ORDER-123",
            "status": "processed",
            "total_amount": "35.00",
            "total_paid_amount": "20.00",
            "external_reference": "CHECK123",
        },
    )
    def test_order_with_incomplete_amount_does_not_mark_session_paid(self, _consultar_order):
        self.sessao.mercado_pago_order_id = "ORDER-123"
        self.sessao.save(update_fields=["mercado_pago_order_id"])
        self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "order", "data": {"id": "ORDER-123"}}),
            content_type="application/json",
        )
        self.sessao.refresh_from_db()
        self.assertFalse(self.sessao.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_order",
        return_value={
            "id": "ORDER-123",
            "status": "processed",
            "total_amount": "35.00",
            "total_paid_amount": "35.00",
            "external_reference": "OUTRA-SESSAO",
        },
    )
    def test_webhook_does_not_associate_an_order_with_an_unrelated_session(
        self, _consultar_order
    ):
        self.sessao.mercado_pago_order_id = "ORDER-123"
        self.sessao.save(update_fields=["mercado_pago_order_id"])
        self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "orders", "data": {"id": "ORDER-123"}}),
            content_type="application/json",
        )
        self.sessao.refresh_from_db()
        self.assertFalse(self.sessao.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_order",
        side_effect=PagamentoError("API indisponível"),
    )
    def test_webhook_returns_retryable_error_when_order_cannot_be_consulted(
        self, _consultar_order
    ):
        response = self.client.post(
            reverse("webhook_mercado_pago"),
            data=json.dumps({"type": "orders", "data": {"id": "ORDER-123"}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 503)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_order",
        return_value={
            "id": "ORDER-123",
            "status": "processed",
            "total_amount": "35.00",
            "total_paid_amount": "35.00",
            "external_reference": "CHECK123",
        },
    )
    def test_return_url_refreshes_status_from_api_not_from_query_parameter(
        self, _consultar_order
    ):
        self.sessao.mercado_pago_order_id = "ORDER-123"
        self.sessao.save(update_fields=["mercado_pago_order_id"])

        response = self.client.get(
            reverse("resultado", args=[self.sessao.codigo]) + "?checkout=success"
        )

        self.sessao.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.sessao.pago)

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-123",
            "preference_id": "PREF-123",
            "external_reference": "CHECK123",
            "status": "approved",
            "currency_id": "BRL",
            "transaction_amount": "35.00",
        },
    )
    def test_preference_return_refreshes_payment_from_api(
        self, _consultar_pagamento
    ):
        self.sessao.mercado_pago_preference_id = "PREF-123"
        self.sessao.save(update_fields=["mercado_pago_preference_id"])

        response = self.client.get(
            reverse("resultado", args=[self.sessao.codigo])
            + "?checkout=success&payment_id=PAY-123"
        )

        self.sessao.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.sessao.pago)
        self.assertEqual(self.sessao.pagamento_id, "PAY-123")

    @patch(
        "main.views.digitalizacao_view.PagamentoService.consultar_pagamento",
        return_value={
            "id": "PAY-OLD",
            "status": "pending",
            "currency_id": "BRL",
            "transaction_amount": "35.00",
        },
    )
    @patch("main.views.digitalizacao_view.PagamentoService.criar_preferencia_checkout")
    def test_pending_legacy_payment_prevents_creating_a_second_payment(
        self, criar_preference, _consultar_pagamento
    ):
        self.sessao.pagamento_id = "PAY-OLD"
        self.sessao.save(update_fields=["pagamento_id"])

        response = self.client.post(
            reverse("criar_checkout_pro", args=[self.sessao.codigo])
        )

        self.assertRedirects(
            response,
            reverse("resultado", args=[self.sessao.codigo]),
            fetch_redirect_response=False,
        )
        criar_preference.assert_not_called()
        self.assertContains(
            self.client.get(reverse("resultado", args=[self.sessao.codigo])),
            "pagamento anterior ainda em processamento",
            status_code=200,
        )


class EventoExclusaoTests(TestCase):
    def setUp(self):
        self.photographer = get_user_model().objects.create_user(
            username="fotografo-exclusao",
            password="senha-segura-123",
            is_staff=True,
        )
        self.evento = EventoDigitalizacao.objects.create(
            nome="Evento para excluir",
            data="2026-12-20",
            ativo=True,
        )
        self.outro = EventoDigitalizacao.objects.create(
            nome="Evento que fica",
            data="2026-12-21",
            ativo=True,
        )
        self.client.force_login(self.photographer)

    def _imagem_jpeg(self, nome):
        arquivo = BytesIO()
        Image.new("RGB", (20, 20), color="gold").save(arquivo, format="JPEG")
        return SimpleUploadedFile(nome, arquivo.getvalue(), content_type="image/jpeg")

    def test_confirmacao_mostra_resumo_e_alerta_de_sessoes_pagas(self):
        SessaoDigitalizacao.objects.create(evento=self.evento, pago=True)
        response = self.client.get(reverse("evento_excluir", args=[self.evento.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Evento para excluir")
        self.assertContains(response, "já pagaram")
        self.assertTrue(EventoDigitalizacao.objects.filter(pk=self.evento.pk).exists())

    def test_excluir_remove_evento_fotos_arquivos_e_sessoes(self):
        storage = FotoEvento._meta.get_field("imagem").storage
        storage.__dict__.pop("location", None)
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            with override_settings(FOTOS_EVENTO_DIR=pasta_temporaria), patch.object(
                storage, "base_location", pasta_temporaria
            ):
                foto = FotoEvento.objects.create(
                    evento=self.evento, imagem=self._imagem_jpeg("a.jpg")
                )
                foto_outro = FotoEvento.objects.create(
                    evento=self.outro, imagem=self._imagem_jpeg("b.jpg")
                )
                caminho = Path(foto.imagem.path)
                caminho_outro = Path(foto_outro.imagem.path)
                SessaoDigitalizacao.objects.create(evento=self.evento)

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(
                        reverse("evento_excluir", args=[self.evento.pk])
                    )

                self.assertRedirects(response, reverse("evento_lista"))
                self.assertFalse(EventoDigitalizacao.objects.filter(pk=self.evento.pk).exists())
                self.assertFalse(FotoEvento.objects.filter(pk=foto.pk).exists())
                self.assertFalse(SessaoDigitalizacao.objects.filter(evento_id=self.evento.pk).exists())
                self.assertFalse(caminho.exists())
                self.assertFalse(caminho.parent.exists())
                self.assertTrue(caminho_outro.exists())
            storage.__dict__.pop("location", None)

    def test_excluir_exige_fotografo(self):
        self.client.logout()
        response = self.client.post(reverse("evento_excluir", args=[self.evento.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(EventoDigitalizacao.objects.filter(pk=self.evento.pk).exists())


class PublicarEventoTests(TestCase):
    def setUp(self):
        self.photographer = get_user_model().objects.create_user(
            username="fotografo-publicar",
            password="senha-segura-123",
            is_staff=True,
        )
        self.evento = EventoDigitalizacao.objects.create(
            nome="Festa de Formatura",
            data="2026-12-05",
            local="João Pessoa",
            ativo=True,
        )
        self.client.force_login(self.photographer)
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.fotos_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.fotos_dir.cleanup)
        override = override_settings(MEDIA_ROOT=self.media.name, FOTOS_EVENTO_DIR=self.fotos_dir.name)
        override.enable()
        self.addCleanup(override.disable)
        storage = FotoEvento._meta.get_field("imagem").storage
        storage.__dict__.pop("location", None)
        patcher = patch.object(storage, "base_location", self.fotos_dir.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: storage.__dict__.pop("location", None))

    def _imagem_jpeg(self, nome, tamanho=(40, 30)):
        arquivo = BytesIO()
        Image.new("RGB", tamanho, color="gold").save(arquivo, format="JPEG")
        return SimpleUploadedFile(nome, arquivo.getvalue(), content_type="image/jpeg")

    def test_painel_mostra_botao_publicar(self):
        response = self.client.get(reverse("evento_lista"))
        self.assertContains(response, "Publicar na tela inicial")
        self.assertContains(response, reverse("evento_publicar", args=[self.evento.pk]))

    def test_publica_com_foto_do_evento_e_aparece_na_home(self):
        foto = FotoEvento.objects.create(evento=self.evento, imagem=self._imagem_jpeg("a.jpg"))
        pagina = self.client.get(reverse("evento_publicar", args=[self.evento.pk]))
        self.assertContains(pagina, "Festa de Formatura")
        self.assertContains(pagina, reverse("fotografo_foto_preview", args=[foto.pk]))

        response = self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {
                "titulo": "Formatura 2026",
                "descricao": "Uma noite inesquecível.",
                "categoria": "Formatura",
                "capa_foto": str(foto.pk),
            },
        )
        self.assertRedirects(response, reverse("evento_lista"))
        postagem = Postagem.objects.get(slug=self.evento.slug)
        self.assertEqual(postagem.titulo, "Formatura 2026")
        self.assertEqual(str(postagem.data_evento), "2026-12-05")
        self.assertTrue(postagem.foto.name.startswith("postagens/"))
        self.assertTrue(Path(postagem.foto.path).is_file())
        # o original protegido continua intacto e fora do MEDIA_ROOT
        self.assertTrue(Path(foto.imagem.path).is_file())

        home = self.client.get(reverse("home"))
        self.assertContains(home, "Formatura 2026")
        painel = self.client.get(reverse("evento_lista"))
        self.assertContains(painel, "Na tela inicial")

    def test_editar_mantem_capa_e_nao_duplica(self):
        self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {"titulo": "A", "descricao": "x", "capa_upload": self._imagem_jpeg("capa.jpg")},
        )
        capa = Postagem.objects.get(slug=self.evento.slug).foto.name
        self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {"titulo": "B", "descricao": "y", "capa_foto": ""},
        )
        self.assertEqual(Postagem.objects.filter(slug=self.evento.slug).count(), 1)
        postagem = Postagem.objects.get(slug=self.evento.slug)
        self.assertEqual(postagem.titulo, "B")
        self.assertEqual(postagem.foto.name, capa)

    def test_foto_de_outro_evento_e_recusada(self):
        outro = EventoDigitalizacao.objects.create(nome="Outro", data="2026-12-06")
        foto = FotoEvento.objects.create(evento=outro, imagem=self._imagem_jpeg("b.jpg"))
        response = self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {"titulo": "A", "descricao": "x", "capa_foto": str(foto.pk)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Postagem.objects.filter(slug=self.evento.slug).exists())

    def test_retirar_da_tela_inicial(self):
        self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {"titulo": "A", "descricao": "x", "capa_upload": self._imagem_jpeg("capa.jpg")},
        )
        caminho = Path(Postagem.objects.get(slug=self.evento.slug).foto.path)
        response = self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]), {"acao": "remover"}
        )
        self.assertRedirects(response, reverse("evento_lista"))
        self.assertFalse(Postagem.objects.filter(slug=self.evento.slug).exists())
        self.assertFalse(caminho.exists())

    def test_publicar_exige_fotografo(self):
        self.client.logout()
        response = self.client.post(
            reverse("evento_publicar", args=[self.evento.pk]),
            {"titulo": "A", "descricao": "x"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Postagem.objects.exists())


class RootPhotoManagementTests(TestCase):
    def setUp(self):
        self.photographer = get_user_model().objects.create_user(
            username="fotografo-raiz",
            password="senha-segura-123",
            is_staff=True,
        )
        self.evento = EventoDigitalizacao.objects.create(
            nome="Evento para fotos",
            data="2026-12-20",
            ativo=True,
        )
        self.client.force_login(self.photographer)

    def _imagem_jpeg(self, nome):
        arquivo = BytesIO()
        Image.new("RGB", (20, 20), color="gold").save(arquivo, format="JPEG")
        return SimpleUploadedFile(nome, arquivo.getvalue(), content_type="image/jpeg")

    def test_root_photos_are_counted_separately_and_previewed(self):
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            pasta = Path(pasta_temporaria)
            (pasta / "na-raiz.jpg").write_bytes(self._imagem_jpeg("na-raiz.jpg").read())
            subpasta = pasta / self.evento.slug
            subpasta.mkdir()
            (subpasta / "vinculada.jpg").write_bytes(
                self._imagem_jpeg("vinculada.jpg").read()
            )

            with override_settings(FOTOS_EVENTO_DIR=pasta):
                painel = self.client.get(reverse("evento_lista"))
                self.assertEqual(painel.status_code, 200)
                self.assertContains(painel, "1 foto(s) na raiz")
                self.assertContains(painel, "Fotos vinculadas")
                self.assertContains(painel, "0</strong>")

                galeria = self.client.get(reverse("evento_fotos", args=[self.evento.pk]))
                self.assertEqual(galeria.status_code, 200)
                self.assertContains(galeria, "na-raiz.jpg")
                self.assertContains(galeria, "Vincular foto")
                self.assertNotContains(galeria, "vinculada.jpg")

                preview = self.client.get(
                    reverse("fotografo_foto_raiz_preview", args=["na-raiz.jpg"])
                )
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview["Content-Type"], "image/jpeg")

    def test_photographer_can_link_root_photo_to_selected_event(self):
        outro_evento = EventoDigitalizacao.objects.create(
            nome="Outro evento",
            data="2026-12-21",
            ativo=False,
        )
        storage = FotoEvento._meta.get_field("imagem").storage
        storage.__dict__.pop("location", None)
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            pasta = Path(pasta_temporaria)
            (pasta / "na-raiz.jpg").write_bytes(self._imagem_jpeg("na-raiz.jpg").read())

            with override_settings(FOTOS_EVENTO_DIR=pasta):
                with patch.object(storage, "base_location", pasta_temporaria):
                    with self.captureOnCommitCallbacks(execute=True):
                        response = self.client.post(
                            reverse("vincular_foto_raiz"),
                            {"nome": "na-raiz.jpg", "evento": str(outro_evento.pk)},
                        )

                self.assertRedirects(
                    response,
                    reverse("evento_fotos", args=[outro_evento.pk]),
                )
                foto = FotoEvento.objects.get()
                self.assertEqual(foto.evento, outro_evento)
                self.assertEqual(Path(foto.imagem.name).parent.as_posix(), outro_evento.slug)
                self.assertTrue(Path(foto.imagem.path).is_file())
                self.assertFalse((pasta / "na-raiz.jpg").exists())

                painel = self.client.get(reverse("evento_lista"))
                self.assertContains(painel, "0 foto(s) na raiz")
                self.assertContains(painel, "1</strong>")
            storage.__dict__.pop("location", None)

    def test_linking_root_photo_requires_photographer_authentication(self):
        self.client.logout()

        response = self.client.post(
            reverse("vincular_foto_raiz"),
            {"nome": "na-raiz.jpg", "evento": str(self.evento.pk)},
        )

        self.assertRedirects(
            response,
            f'{reverse("fotografo_login")}?next={reverse("vincular_foto_raiz")}',
        )
