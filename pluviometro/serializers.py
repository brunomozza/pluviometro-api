from rest_framework import serializers

from .models import Leitura


class LeituraSerializer(serializers.ModelSerializer):
    data_hora = serializers.DateTimeField(required=False)
    idempotency_key = serializers.CharField(
        max_length=64,
        required=False,
        allow_null=True,
        allow_blank=True,
    )

    class Meta:
        model = Leitura
        fields = [
            "id",
            "dispositivo",
            "pulsos",
            "chuva_mm",
            "data_hora",
            "idempotency_key",
            "confirmada",
        ]
        read_only_fields = ["id", "confirmada"]

    def validate_idempotency_key(self, value):
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None
