from django.urls import path

from .views import (
    GraficoLeiturasView,
    LeiturasView,
    PluviometrosView,
    ResumoLeiturasView,
    VolumePeriodoView,
)

urlpatterns = [
    path(
        "pluviometros/",
        PluviometrosView.as_view(),
        name="pluviometros",
    ),
    path(
        "leituras/",
        LeiturasView.as_view(),
        name="leituras",
    ),
    path(
        "leituras/resumo/",
        ResumoLeiturasView.as_view(),
        name="leituras-resumo",
    ),
    path(
        "leituras/periodo/",
        VolumePeriodoView.as_view(),
        name="leituras-periodo",
    ),
    path(
        "leituras/grafico/",
        GraficoLeiturasView.as_view(),
        name="leituras-grafico",
    ),
]
