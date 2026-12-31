from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Max, Sum
from django.db.models.functions import TruncDay, TruncHour
from django.shortcuts import render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import DeleteView, ListView
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Leitura
from .permissions import HasValidAPIKey
from .serializers import LeituraSerializer

FUSO_BRASIL = ZoneInfo("America/Sao_Paulo")
JANELA_CONFIRMACAO = timedelta(minutes=30)


def _registrar_leitura(serializer):
    """
    Classifica a leitura ao salvar:
    - 0 pulsos -> confirmada=False
    - 2+ pulsos -> confirmada=True (e promove leituras isoladas na janela de ±30 min)
    - 1 pulso -> confirmada=True apenas se existir outra leitura na janela de ±30 min
    """
    with transaction.atomic():
        leitura = serializer.save()

        if leitura.pulsos <= 0:
            if leitura.confirmada:
                leitura.confirmada = False
                leitura.save(update_fields=["confirmada"])
            return leitura

        inicio_janela = leitura.data_hora - JANELA_CONFIRMACAO
        fim_janela = leitura.data_hora + JANELA_CONFIRMACAO

        vizinhas = Leitura.objects.filter(
            dispositivo=leitura.dispositivo,
            pulsos__gt=0,
            data_hora__gte=inicio_janela,
            data_hora__lte=fim_janela,
        ).exclude(pk=leitura.pk)

        eh_confirmada = leitura.pulsos >= 2 or vizinhas.exists()
        if eh_confirmada:
            vizinhas.filter(confirmada=False).update(confirmada=True)

        if leitura.confirmada != eh_confirmada:
            leitura.confirmada = eh_confirmada
            leitura.save(update_fields=["confirmada"])

        return leitura


# ==========================================================
# VIEWS HTML (DASHBOARD)
# ==========================================================


class ListaLeiturasView(LoginRequiredMixin, ListView):
    model = Leitura
    template_name = "pluviometro/leituras/lista.html"
    context_object_name = "leituras"
    paginate_by = 50

    def get_queryset(self):
        dispositivo = self.request.GET.get("dispositivo")
        status_filtro = self.request.GET.get("status")
        queryset = Leitura.objects.all().order_by("-data_hora")
        if dispositivo:
            queryset = queryset.filter(dispositivo=dispositivo)
        if status_filtro == "confirmadas":
            queryset = queryset.filter(confirmada=True)
        elif status_filtro == "isolados":
            queryset = queryset.filter(confirmada=False)
        return queryset


class DeleteLeituraView(LoginRequiredMixin, DeleteView):
    model = Leitura
    template_name = "pluviometro/leituras/confirmar_exclusao.html"
    success_url = reverse_lazy("lista_leituras")

    def get_success_url(self):
        dispositivo = self.request.GET.get("dispositivo")
        if dispositivo:
            return f"{reverse_lazy('lista_leituras')}?dispositivo={dispositivo}"
        return reverse_lazy("lista_leituras")


def dashboard(request):
    return render(request, "pluviometro/dashboard.html")


# ==========================================================
# ENDPOINTS DA API
# ==========================================================


class PluviometrosView(APIView):
    """GET /api/pluviometros/ - Lista dispositivos distintos."""

    def get(self, request):
        dispositivos = (
            Leitura.objects.values("dispositivo")
            .distinct()
            .order_by("dispositivo")
        )
        return Response(dispositivos)


class LeiturasView(APIView):
    """
    GET /api/leituras/ - Lista leituras com paginação e filtro opcional por dispositivo.
    POST /api/leituras/ - Registra uma leitura ou lote de leituras (requer X-API-Key).
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [HasValidAPIKey()]
        return [IsAuthenticated()]

    def get(self, request):
        dispositivo = request.GET.get("dispositivo")
        confirmada = request.GET.get("confirmada")
        queryset = Leitura.objects.all().order_by("-data_hora")
        if dispositivo:
            queryset = queryset.filter(dispositivo=dispositivo)
        if confirmada in ("true", "1"):
            queryset = queryset.filter(confirmada=True)
        elif confirmada in ("false", "0"):
            queryset = queryset.filter(confirmada=False)

        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = LeituraSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        if isinstance(request.data, list):
            return self._criar_lote(request.data)
        return self._criar_unica(request.data)

    def _buscar_existente(self, payload):
        if not isinstance(payload, dict):
            return None
        key = payload.get("idempotency_key")
        if isinstance(key, str):
            key = key.strip()
        if key:
            return Leitura.objects.filter(idempotency_key=key).first()
        return None

    def _criar_unica(self, payload):
        existente = self._buscar_existente(payload)
        if existente is not None:
            return Response(
                LeituraSerializer(existente).data,
                status=status.HTTP_200_OK,
            )

        serializer = LeituraSerializer(data=payload)
        if serializer.is_valid():
            leitura = _registrar_leitura(serializer)
            return Response(
                LeituraSerializer(leitura).data,
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def _criar_lote(self, payloads):
        if not payloads:
            return Response(
                {"erro": "O lote de leituras não pode estar vazio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        resultados = []
        criados = 0
        novos_serializers = []
        chaves_vistas = set()

        for idx, item in enumerate(payloads):
            if not isinstance(item, dict):
                return Response(
                    {"erro": f"Item {idx} inválido: esperado objeto JSON."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            existente = self._buscar_existente(item)
            if existente is not None:
                resultados.append(LeituraSerializer(existente).data)
                continue

            key = item.get("idempotency_key")
            key = key.strip() if isinstance(key, str) else None
            if key:
                if key in chaves_vistas:
                    continue
                chaves_vistas.add(key)

            serializer = LeituraSerializer(data=item)
            if not serializer.is_valid():
                return Response(
                    {"indice": idx, "erros": serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            novos_serializers.append(serializer)

        with transaction.atomic():
            for serializer in novos_serializers:
                leitura = _registrar_leitura(serializer)
                resultados.append(LeituraSerializer(leitura).data)
                criados += 1

        http_status = (
            status.HTTP_201_CREATED if criados > 0 else status.HTTP_200_OK
        )
        return Response(resultados, status=http_status)


class ResumoLeiturasView(APIView):
    """GET /api/leituras/resumo/?dispositivo=PLUVIO-001"""

    def get(self, request):
        dispositivo = request.GET.get("dispositivo")
        if not dispositivo:
            return Response(
                {"erro": "Informe o dispositivo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        agora = timezone.now()
        agora_local = timezone.localtime(agora, FUSO_BRASIL)

        inicio_dia_local = agora_local.replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        inicio_dia = inicio_dia_local.astimezone(timezone.get_current_timezone())
        inicio_hora = agora - timedelta(hours=1)
        inicio_24h = agora - timedelta(hours=24)
        inicio_7d = agora - timedelta(days=7)
        inicio_30d = agora - timedelta(days=30)
        inicio_mes_local = agora_local.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        inicio_mes = inicio_mes_local.astimezone(timezone.get_current_timezone())

        base = Leitura.objects.filter(dispositivo=dispositivo, confirmada=True)
        hoje = base.filter(data_hora__gte=inicio_dia).aggregate(total=Sum("chuva_mm"))
        ultima_hora = base.filter(data_hora__gte=inicio_hora).aggregate(
            total=Sum("chuva_mm")
        )
        ultimas_24h = base.filter(data_hora__gte=inicio_24h).aggregate(
            total=Sum("chuva_mm")
        )
        ultimos_7d = base.filter(data_hora__gte=inicio_7d).aggregate(
            total=Sum("chuva_mm")
        )
        ultimos_30d = base.filter(data_hora__gte=inicio_30d).aggregate(
            total=Sum("chuva_mm")
        )
        mes = base.filter(data_hora__gte=inicio_mes).aggregate(total=Sum("chuva_mm"))
        total = base.aggregate(
            pulsos=Sum("pulsos"),
            chuva=Sum("chuva_mm"),
            ultima_leitura=Max("data_hora"),
        )

        ultima_leitura = total["ultima_leitura"]
        ultima_leitura_formatada = None
        if ultima_leitura:
            ultima_leitura_local = timezone.localtime(ultima_leitura, FUSO_BRASIL)
            ultima_leitura_formatada = ultima_leitura_local.strftime(
                "%d/%m/%Y %H:%M:%S"
            )

        return Response(
            {
                "dispositivo": dispositivo,
                "chuva_hoje": float(hoje["total"] or 0),
                "chuva_ultima_hora": float(ultima_hora["total"] or 0),
                "chuva_24h": float(ultimas_24h["total"] or 0),
                "chuva_7d": float(ultimos_7d["total"] or 0),
                "chuva_30d": float(ultimos_30d["total"] or 0),
                "chuva_mes": float(mes["total"] or 0),
                "pulsos": total["pulsos"] or 0,
                "chuva_total": float(total["chuva"] or 0),
                "ultima_leitura": ultima_leitura_formatada,
            }
        )


class VolumePeriodoView(APIView):
    """GET /api/leituras/periodo/?dispositivo=...&inicio=...&fim=..."""

    def get(self, request):
        dispositivo = request.query_params.get("dispositivo")
        inicio = request.query_params.get("inicio")
        fim = request.query_params.get("fim")

        if not dispositivo:
            return Response(
                {"erro": "Informe o dispositivo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not inicio or not fim:
            return Response(
                {"erro": "Informe início e fim do período."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            inicio = datetime.fromisoformat(inicio)
            fim = datetime.fromisoformat(fim)

            if timezone.is_naive(inicio):
                inicio = inicio.replace(tzinfo=FUSO_BRASIL)
            if timezone.is_naive(fim):
                fim = fim.replace(tzinfo=FUSO_BRASIL)
        except ValueError:
            return Response(
                {"erro": "Formato de data inválido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if inicio >= fim:
            return Response(
                {"erro": "A data inicial deve ser anterior à data final."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        leituras = Leitura.objects.filter(
            dispositivo=dispositivo,
            confirmada=True,
            data_hora__gte=inicio,
            data_hora__lt=fim,
        )
        resultado = leituras.aggregate(total=Sum("chuva_mm"))
        total = resultado["total"] or 0

        return Response(
            {
                "dispositivo": dispositivo,
                "inicio": inicio.astimezone(FUSO_BRASIL).strftime("%d/%m/%Y %H:%M:%S"),
                "fim": fim.astimezone(FUSO_BRASIL).strftime("%d/%m/%Y %H:%M:%S"),
                "chuva_mm": float(total),
                "quantidade_leituras": leituras.count(),
            }
        )


class GraficoLeiturasView(APIView):
    """GET /api/leituras/grafico/?dispositivo=PLUVIO-001&periodo=24h|7d|30d"""

    def get(self, request):
        dispositivo = request.query_params.get("dispositivo", "PLUVIO-001")
        periodo = request.query_params.get("periodo", "24h")
        agora = timezone.now()

        if periodo == "24h":
            inicio = agora - timedelta(hours=24)
            truncacao = TruncHour("data_hora", tzinfo=FUSO_BRASIL)
        elif periodo == "7d":
            inicio = agora - timedelta(days=7)
            truncacao = TruncDay("data_hora", tzinfo=FUSO_BRASIL)
        elif periodo == "30d":
            inicio = agora - timedelta(days=30)
            truncacao = TruncDay("data_hora", tzinfo=FUSO_BRASIL)
        else:
            return Response(
                {"erro": "Período inválido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        dados = (
            Leitura.objects.filter(
                dispositivo=dispositivo,
                confirmada=True,
                data_hora__gte=inicio,
                data_hora__lte=agora,
            )
            .annotate(periodo=truncacao)
            .values("periodo")
            .annotate(chuva_mm=Sum("chuva_mm"))
            .order_by("periodo")
        )

        resultado = []
        for item in dados:
            data = timezone.localtime(item["periodo"], FUSO_BRASIL)
            label = data.strftime("%d/%m %H:%M") if periodo == "24h" else data.strftime("%d/%m")
            resultado.append(
                {
                    "periodo": label,
                    "chuva_mm": float(item["chuva_mm"] or 0),
                }
            )

        return Response(
            {
                "dispositivo": dispositivo,
                "periodo": periodo,
                "dados": resultado,
            }
        )
