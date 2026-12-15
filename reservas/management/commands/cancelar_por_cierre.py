"""
Cancela las reservas que caen en un turno cerrado por vacaciones
(CIERRES_ESPECIALES en configuracion_turnos.py) y avisa a cada cliente por email.

Uso:
    python manage.py cancelar_por_cierre --dry-run   # solo muestra qué reservas cancelaría
    python manage.py cancelar_por_cierre             # cancela y envía los emails

Se puede ejecutar varias veces: las reservas ya canceladas no se vuelven a tocar
ni reciben un segundo email.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from reservas.configuracion_turnos import CIERRES_ESPECIALES
from reservas.emails import enviar_email_cierre
from reservas.models import Reserva
from reservas.services.disponibilidad import periodo_de_hora

ESTADOS_A_CANCELAR = ["confirmada", "pendiente_pago"]


def reservas_afectadas():
    hoy = timezone.localdate()
    afectadas = []

    for fecha, servicios in sorted(CIERRES_ESPECIALES.items()):
        if fecha < hoy:
            continue

        reservas = Reserva.objects.filter(
            fecha=fecha,
            estado__in=ESTADOS_A_CANCELAR,
        ).order_by("hora")

        for reserva in reservas:
            servicio = periodo_de_hora(reserva.hora) or reserva.servicio
            if servicio in servicios:
                afectadas.append(reserva)

    return afectadas


class Command(BaseCommand):
    help = "Cancela las reservas de los turnos cerrados por vacaciones y avisa por email."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="No cancela ni envía nada; solo lista las reservas afectadas.",
        )

    def handle(self, *args, **options):
        afectadas = reservas_afectadas()

        if not afectadas:
            self.stdout.write("No hay reservas en los turnos cerrados.")
            return

        for reserva in afectadas:
            self.stdout.write(
                f"#{reserva.id} · {reserva.fecha:%d/%m/%Y} {reserva.hora:%H:%M} · "
                f"{reserva.personas} pax · {reserva.nombre} · {reserva.email}"
            )

        if options["dry_run"]:
            self.stdout.write(f"Se cancelarían {len(afectadas)} reservas (dry-run, no se ha cambiado nada).")
            return

        canceladas = 0
        emails_fallidos = []

        for reserva in afectadas:
            reserva.estado = "cancelada"
            reserva.recordatorio_enviado = False
            reserva.save(update_fields=["estado", "recordatorio_enviado", "actualizado"])
            canceladas += 1

            try:
                enviar_email_cierre(reserva)
            except Exception as exc:
                emails_fallidos.append(reserva)
                self.stderr.write(f"No se pudo enviar el email de la reserva #{reserva.id}: {exc}")

        self.stdout.write(self.style.SUCCESS(f"Reservas canceladas: {canceladas}"))

        if emails_fallidos:
            self.stdout.write(
                self.style.WARNING(
                    "Avisa a mano a estas reservas (el email falló): "
                    + ", ".join(f"#{r.id} {r.nombre} {r.telefono}" for r in emails_fallidos)
                )
            )
