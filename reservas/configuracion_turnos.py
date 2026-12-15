from datetime import date, time, timedelta

# Fecha de activación del nuevo sistema
NUEVO_SISTEMA_DESDE = date(2026, 10, 15)

# Capacidad del nuevo servicio de cena
CAPACIDAD_BARRA_CENA = 10

# Horarios de entrada y duración
TURNOS_CENA = (
    time(20, 10),
    time(21, 50),
)

DURACION_CENA = timedelta(minutes=90)


def nuevo_sistema_activo(fecha, servicio):
    return (
        fecha >= NUEVO_SISTEMA_DESDE
        and servicio == "cena"
    )


# Días que normalmente están cerrados (lunes y martes) pero que se abren
# de forma puntual. Para abrir otro día, añade una línea:
#     date(AAAA, M, D): ("cena",),        # solo cena
#     date(AAAA, M, D): ("comida", "cena"),  # comida y cena
APERTURAS_ESPECIALES = {
    date(2026, 12, 22): ("cena",),
    date(2026, 12, 29): ("cena",),
}


def servicios_apertura_especial(fecha):
    """Servicios abiertos de forma excepcional ese día ("comida" / "cena")."""
    return APERTURAS_ESPECIALES.get(fecha, ())


# Turnos cerrados de forma puntual (vacaciones, festivos...). Nadie podrá
# reservar en ellos. Para cancelar las reservas que ya existan y avisar a los
# clientes por email:
#     python manage.py cancelar_por_cierre --dry-run   # ver cuáles serían
#     python manage.py cancelar_por_cierre             # cancelar y enviar emails
CIERRES_ESPECIALES = {
    date(2026, 12, 24): ("cena",),             # Nochebuena por la noche
    date(2026, 12, 31): ("cena",),             # Nochevieja por la noche
    date(2027, 1, 6): ("comida", "cena"),      # Reyes, todo el día
}


def servicios_cierre_especial(fecha):
    """Servicios cerrados de forma excepcional ese día ("comida" / "cena")."""
    return CIERRES_ESPECIALES.get(fecha, ())
