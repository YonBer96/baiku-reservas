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
