from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import get_script_prefix, reverse, set_script_prefix
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from .models import Leitura


@override_settings(
    FORCE_SCRIPT_NAME=None,
    PLUVIOMETRO_API_KEY="chave-secreta-pico2w",
)
class LeiturasAPITests(TestCase):
    def setUp(self):
        self._old_prefix = get_script_prefix()
        set_script_prefix("/")
        self.client = APIClient()
        self.url_leituras = reverse("leituras")
        self.headers_validos = {"HTTP_X_API_KEY": "chave-secreta-pico2w"}

    def tearDown(self):
        set_script_prefix(self._old_prefix)

    def test_post_sem_api_key_retorna_403(self):
        payload = {"dispositivo": "PLUVIO-001", "pulsos": 3, "chuva_mm": "0.750"}
        resp = self.client.post(self.url_leituras, payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Leitura.objects.count(), 0)

    def test_post_api_key_invalida_retorna_403(self):
        payload = {"dispositivo": "PLUVIO-001", "pulsos": 3, "chuva_mm": "0.750"}
        resp = self.client.post(
            self.url_leituras,
            payload,
            format="json",
            HTTP_X_API_KEY="chave-errada",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_post_valido_cria_leitura_com_data_automatica(self):
        payload = {"dispositivo": "PLUVIO-001", "pulsos": 4, "chuva_mm": "1.000"}
        resp = self.client.post(
            self.url_leituras, payload, format="json", **self.headers_validos
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Leitura.objects.count(), 1)
        leitura = Leitura.objects.first()
        self.assertEqual(leitura.pulsos, 4)
        self.assertEqual(leitura.chuva_mm, Decimal("1.000"))
        self.assertIsNotNone(leitura.data_hora)

    def test_post_com_data_hora_customizada_para_buffer_offline(self):
        ontem = (timezone.now() - timedelta(days=1)).replace(microsecond=0)
        payload = {
            "dispositivo": "PLUVIO-001",
            "pulsos": 2,
            "chuva_mm": "0.500",
            "data_hora": ontem.isoformat(),
        }
        resp = self.client.post(
            self.url_leituras, payload, format="json", **self.headers_validos
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        leitura = Leitura.objects.first()
        self.assertEqual(leitura.data_hora, ontem)

    def test_post_idempotencia_evita_duplicidade_em_retry(self):
        payload = {
            "dispositivo": "PLUVIO-001",
            "pulsos": 5,
            "chuva_mm": "1.250",
            "idempotency_key": "PLUVIO-001-seq-42",
        }
        resp1 = self.client.post(
            self.url_leituras, payload, format="json", **self.headers_validos
        )
        resp2 = self.client.post(
            self.url_leituras, payload, format="json", **self.headers_validos
        )
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(resp1.data["id"], resp2.data["id"])
        self.assertEqual(Leitura.objects.count(), 1)

    def test_post_em_lote_com_deduplicacao(self):
        lote = [
            {
                "dispositivo": "PLUVIO-001",
                "pulsos": 1,
                "chuva_mm": "0.250",
                "idempotency_key": "batch-1",
            },
            {
                "dispositivo": "PLUVIO-001",
                "pulsos": 2,
                "chuva_mm": "0.500",
                "idempotency_key": "batch-2",
            },
            {
                "dispositivo": "PLUVIO-001",
                "pulsos": 2,
                "chuva_mm": "0.500",
                "idempotency_key": "batch-2",
            },
        ]
        resp = self.client.post(
            self.url_leituras, lote, format="json", **self.headers_validos
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Leitura.objects.count(), 2)

    def test_post_rejeita_valores_negativos(self):
        payload = {"dispositivo": "PLUVIO-001", "pulsos": -1, "chuva_mm": "-0.250"}
        resp = self.client.post(
            self.url_leituras, payload, format="json", **self.headers_validos
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("pulsos", resp.data)
        self.assertIn("chuva_mm", resp.data)

    def test_get_leituras_exige_login_e_retorna_paginado(self):
        Leitura.objects.create(dispositivo="PLUVIO-001", pulsos=1, chuva_mm=Decimal("0.250"))
        Leitura.objects.create(dispositivo="PLUVIO-002", pulsos=2, chuva_mm=Decimal("0.500"))

        resp_anon = self.client.get(f"{self.url_leituras}?dispositivo=PLUVIO-001")
        self.assertEqual(resp_anon.status_code, status.HTTP_403_FORBIDDEN)

        user = get_user_model().objects.create_user(username="admin", password="123")
        self.client.force_authenticate(user=user)
        resp = self.client.get(f"{self.url_leituras}?dispositivo=PLUVIO-001")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["dispositivo"], "PLUVIO-001")

    def test_endpoints_resumo_periodo_e_grafico(self):
        agora = timezone.now()
        Leitura.objects.create(
            dispositivo="PLUVIO-001",
            pulsos=4,
            chuva_mm=Decimal("1.000"),
            data_hora=agora - timedelta(minutes=10),
        )

        resp_resumo = self.client.get(
            f"{reverse('leituras-resumo')}?dispositivo=PLUVIO-001"
        )
        self.assertEqual(resp_resumo.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_resumo.data["pulsos"], 4)
        self.assertEqual(resp_resumo.data["chuva_total"], 1.0)
        self.assertEqual(resp_resumo.data["chuva_24h"], 1.0)
        self.assertEqual(resp_resumo.data["chuva_7d"], 1.0)
        self.assertEqual(resp_resumo.data["chuva_30d"], 1.0)

        inicio = (agora - timedelta(hours=1)).isoformat()
        fim = (agora + timedelta(hours=1)).isoformat()
        resp_periodo = self.client.get(
            reverse("leituras-periodo"),
            {"dispositivo": "PLUVIO-001", "inicio": inicio, "fim": fim},
        )
        self.assertEqual(resp_periodo.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_periodo.data["chuva_mm"], 1.0)
        self.assertEqual(resp_periodo.data["quantidade_leituras"], 1)

        resp_grafico = self.client.get(
            f"{reverse('leituras-grafico')}?dispositivo=PLUVIO-001&periodo=24h"
        )
        self.assertEqual(resp_grafico.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp_grafico.data["dados"]), 1)

    def test_delete_html_exige_login(self):
        leitura = Leitura.objects.create(
            dispositivo="PLUVIO-001", pulsos=1, chuva_mm=Decimal("0.250")
        )
        resp = self.client.post(reverse("delete_leitura", args=[leitura.pk]))
        self.assertEqual(resp.status_code, status.HTTP_302_FOUND)
        self.assertEqual(Leitura.objects.count(), 1)

    def test_dashboard_e_lista_renderizam_200(self):
        Leitura.objects.create(
            dispositivo="PLUVIO-001", pulsos=2, chuva_mm=Decimal("0.500")
        )
        resp_dash = self.client.get(reverse("dashboard"))
        self.assertEqual(resp_dash.status_code, status.HTTP_200_OK)
        self.assertContains(resp_dash, "chuva-hoje")

        resp_lista_anon = self.client.get(reverse("lista_leituras"))
        self.assertEqual(resp_lista_anon.status_code, status.HTTP_302_FOUND)

        user = get_user_model().objects.create_user(username="viewer", password="123")
        self.client.force_login(user)
        resp_lista = self.client.get(reverse("lista_leituras"))
        self.assertEqual(resp_lista.status_code, status.HTTP_200_OK)
        self.assertContains(resp_lista, "PLUVIO-001")

    def test_pulso_isolado_nao_entra_no_resumo_ate_ser_confirmado(self):
        agora = timezone.now().replace(microsecond=0)
        p1 = {
            "dispositivo": "PLUVIO-001",
            "pulsos": 1,
            "chuva_mm": "0.279",
            "data_hora": (agora - timedelta(minutes=10)).isoformat(),
        }
        resp1 = self.client.post(
            self.url_leituras, p1, format="json", **self.headers_validos
        )
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED)
        self.assertFalse(resp1.data["confirmada"])

        resp_resumo = self.client.get(
            f"{reverse('leituras-resumo')}?dispositivo=PLUVIO-001"
        )
        self.assertEqual(resp_resumo.data["chuva_total"], 0.0)
        self.assertEqual(resp_resumo.data["pulsos"], 0)

        # Segundo pulso dentro de 30 minutos confirma ambos
        p2 = {
            "dispositivo": "PLUVIO-001",
            "pulsos": 1,
            "chuva_mm": "0.279",
            "data_hora": agora.isoformat(),
        }
        resp2 = self.client.post(
            self.url_leituras, p2, format="json", **self.headers_validos
        )
        self.assertEqual(resp2.status_code, status.HTTP_201_CREATED)
        self.assertTrue(resp2.data["confirmada"])
        self.assertTrue(Leitura.objects.get(pk=resp1.data["id"]).confirmada)

        resp_resumo2 = self.client.get(
            f"{reverse('leituras-resumo')}?dispositivo=PLUVIO-001"
        )
        self.assertEqual(resp_resumo2.data["pulsos"], 2)
        self.assertAlmostEqual(resp_resumo2.data["chuva_total"], 0.558, places=3)

    def test_pulsos_isolados_distantes_permanecem_descartados(self):
        agora = timezone.now().replace(microsecond=0)
        for delta_min in (120, 10):
            resp = self.client.post(
                self.url_leituras,
                {
                    "dispositivo": "PLUVIO-001",
                    "pulsos": 1,
                    "chuva_mm": "0.279",
                    "data_hora": (agora - timedelta(minutes=delta_min)).isoformat(),
                },
                format="json",
                **self.headers_validos,
            )
            self.assertFalse(resp.data["confirmada"])

        user = get_user_model().objects.create_user(username="auditor", password="123")
        self.client.force_login(user)
        resp_isolados = self.client.get(f"{reverse('lista_leituras')}?status=isolados")
        self.assertEqual(resp_isolados.status_code, status.HTTP_200_OK)
        self.assertContains(resp_isolados, "Pulso isolado")
