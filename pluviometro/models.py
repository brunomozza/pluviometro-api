from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Leitura(models.Model):
    dispositivo = models.CharField(max_length=50, db_index=True)
    pulsos = models.IntegerField(validators=[MinValueValidator(0)])
    chuva_mm = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        validators=[MinValueValidator(0)],
    )
    data_hora = models.DateTimeField(default=timezone.now, db_index=True)
    idempotency_key = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
    )
    confirmada = models.BooleanField(default=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["dispositivo", "-data_hora"]),
            models.Index(fields=["dispositivo", "confirmada", "-data_hora"]),
        ]

    def __str__(self):
        return f"{self.dispositivo} - {self.chuva_mm} mm - {self.data_hora}"
