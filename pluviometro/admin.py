from django.contrib import admin

from .models import Leitura


@admin.register(Leitura)
class LeituraAdmin(admin.ModelAdmin):
    list_display = (
        "dispositivo",
        "pulsos",
        "chuva_mm",
        "confirmada",
        "data_hora",
        "idempotency_key",
    )
    list_filter = ("dispositivo", "confirmada", "data_hora")
    search_fields = ("dispositivo", "idempotency_key")
    ordering = ("-data_hora",)
