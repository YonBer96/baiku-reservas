from datetime import time, timedelta, datetime, date

from django.db import connection
from django.db.models import Sum, Q
from django.utils import timezone

from reservas.models import BloqueoDia, Reserva
from reservas.configuracion_turnos import (
    CAPACIDAD_BARRA_CENA,
    DURACION_CENA,
    TURNOS_CENA as TURNOS_CENA_NUEVOS,
    nuevo_sistema_activo,
    servicios_apertura_especial,
    servicios_cierre_especial,
)


CAPACIDAD_BARRA = 8
# 2 mesas de 2 personas. Una reserva de 3 o 4 en mesa bloquea las 2 mesas.
CAPACIDAD_MESA = 4
CAPACIDAD_TOTAL = CAPACIDAD_BARRA + CAPACIDAD_MESA
MAX_PERSONAS_RESERVA = 12

TURNOS_COMIDA = [time(13, 0)]
# Turno único de noche: entrada a las 20:00 y servicio hasta las 22:30.
TURNOS_CENA = [time(20, 0)]

ESTADOS_QUE_OCUPAN = ["pendiente_pago", "confirmada", "llegado"]

# Última hora de llegada de cada servicio (sistema antiguo). Sirve para saber
# si un servicio de hoy todavía admite reservas aunque ya haya empezado.
ULTIMA_LLEGADA_SERVICIO = {
    time(13, 0): time(15, 0),    # comida: llegadas 13:30 - 15:00
    time(20, 0): time(22, 15),   # cena: llegadas hasta 22:15 (o 21:50 en el sistema nuevo)
}


def bloquear_fecha_para_reservar(fecha):
    """
    Evita que dos reservas simultáneas del mismo día se den por buenas a la vez.

    Debe llamarse dentro de transaction.atomic(), antes de comprobar la
    disponibilidad. En PostgreSQL usa un advisory lock que se libera al
    terminar la transacción. En SQLite (desarrollo) las escrituras ya están
    serializadas, así que no hace nada.
    """
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [fecha.toordinal()])


def etiqueta_turno(hora):
    if hora == time(20, 0):
        return "20:00 - 22:30"
    return hora.strftime("%H:%M")


def _turnos_habituales(fecha):
    dia = fecha.weekday()  # lunes=0, domingo=6

    # Cerrado por descanso: lunes y martes.
    if dia in [0, 1]:
        return []

    turnos = []

    if dia in [3, 4, 5, 6]:  # jueves a domingo
        turnos += TURNOS_COMIDA

    if dia in [2, 3, 4, 5]:  # miércoles a sábado
        turnos += TURNOS_CENA

    return turnos


def obtener_turnos_para_fecha(fecha):
    """Turnos habituales del día, más aperturas y menos cierres especiales."""
    turnos = _turnos_habituales(fecha)
    especiales = servicios_apertura_especial(fecha)

    if "comida" in especiales:
        turnos = [t for t in TURNOS_COMIDA if t not in turnos] + turnos

    if "cena" in especiales:
        turnos = turnos + [t for t in TURNOS_CENA if t not in turnos]

    cerrados = servicios_cierre_especial(fecha)

    if "comida" in cerrados:
        turnos = [t for t in turnos if t not in TURNOS_COMIDA]

    if "cena" in cerrados:
        turnos = [t for t in turnos if t not in TURNOS_CENA]

    return turnos


def dia_cerrado_por_vacaciones(fecha):
    """Día con cierre especial en el que no queda ningún servicio abierto."""
    return bool(servicios_cierre_especial(fecha)) and not obtener_turnos_para_fecha(fecha)


def dia_de_descanso(fecha):
    """Lunes o martes sin apertura especial."""
    return fecha.weekday() in [0, 1] and not servicios_apertura_especial(fecha)


def obtener_turnos_reservables_para_fecha(fecha):
    """
    Devuelve los servicios que todavía se pueden reservar.
    Si es hoy, oculta solo los servicios cuya última llegada ya ha pasado
    (por ejemplo, a las 20:30 todavía se puede reservar el turno de 21:50).
    Las horas concretas se filtran después en horas_llegada_para_turno().
    """
    turnos = obtener_turnos_para_fecha(fecha)

    if fecha != timezone.localdate():
        return turnos

    ahora = timezone.localtime().time()
    return [
        turno for turno in turnos
        if ULTIMA_LLEGADA_SERVICIO.get(turno, turno) > ahora
    ]




def hora_ocupada(fecha, hora, excluir_reserva_id=None):
    """Bloquea una llegada exacta de 15 minutos si ya hay una reserva activa."""
    return reservas_que_ocupan(excluir_reserva_id).filter(
        fecha=fecha,
        hora=hora,
    ).exists()

def dia_bloqueado(fecha):
    return BloqueoDia.objects.filter(fecha=fecha).exists()


def reservas_que_ocupan(excluir_reserva_id=None):
    """Reservas que bloquean disponibilidad.

    Las pendientes de pago solo bloquean mientras no hayan expirado.
    """
    ahora = timezone.now()
    qs = Reserva.objects.filter(
        Q(estado__in=["confirmada", "llegado"])
        | Q(estado="pendiente_pago", expira_en__gt=ahora)
        | Q(estado="pendiente_pago", expira_en__isnull=True)
    )

    if excluir_reserva_id:
        qs = qs.exclude(id=excluir_reserva_id)

    return qs


def zona_base(zona):
    if not zona:
        return zona

    if str(zona).startswith("combinada"):
        return "combinada"

    return zona


def datos_combinada(zona):
    """
    Convierte IDs de opción como 'combinada:8:3' en:
    {'personas_barra': 8, 'personas_mesa': 3}
    """
    if not zona or not str(zona).startswith("combinada:"):
        return None

    partes = str(zona).split(":")

    if len(partes) != 3:
        return None

    try:
        personas_barra = int(partes[1])
        personas_mesa = int(partes[2])
    except (TypeError, ValueError):
        return None

    return {
        "personas_barra": personas_barra,
        "personas_mesa": personas_mesa,
    }


def plazas_mesa_que_bloquea(personas_mesa):
    """
    Reglas reales de mesa:
    - 0 personas: no bloquea mesa.
    - 1 o 2 personas: bloquea 1 mesa = 2 plazas.
    - 3 o 4 personas: bloquea las 2 mesas = 4 plazas.
      El hueco sobrante de una mesa de 3 queda muerto y no se vende.
    """
    if personas_mesa <= 0:
        return 0

    if personas_mesa <= 2:
        return 2

    if personas_mesa <= 4:
        return 4

    return 999


def zona_permitida(personas, zona):
    zona = zona_base(zona)

    if personas < 1 or personas > MAX_PERSONAS_RESERVA:
        return False

    if zona == "mesa":
        return personas <= CAPACIDAD_MESA

    if zona == "barra":
        return personas <= CAPACIDAD_BARRA

    if zona == "combinada":
        return CAPACIDAD_BARRA < personas <= CAPACIDAD_TOTAL

    if zona == "completo":
        return personas <= CAPACIDAD_TOTAL

    return False


def capacidad_zona(zona):
    zona = zona_base(zona)

    if zona == "barra":
        return CAPACIDAD_BARRA

    if zona == "mesa":
        return CAPACIDAD_MESA

    if zona in ["combinada", "completo"]:
        return CAPACIDAD_TOTAL

    return 0


def _total_queryset(qs):
    return qs.aggregate(total=Sum("personas")).get("total") or 0


def periodo_de_hora(hora):
    if time(13, 0) <= hora <= time(16, 0):
        return "comida"

    if time(20, 0) <= hora <= time(22, 30):
        return "cena"

    return None


def _rango_periodo(hora):
    periodo = periodo_de_hora(hora)

    if periodo == "comida":
        return time(13, 0), time(16, 0)

    if periodo == "cena":
        return time(20, 0), time(22, 30)

    return hora, hora


def reservas_del_mismo_periodo(fecha, hora, excluir_reserva_id=None):
    inicio, fin = _rango_periodo(hora)

    return reservas_que_ocupan(excluir_reserva_id).filter(
        fecha=fecha,
        hora__gte=inicio,
        hora__lte=fin,
    )

def total_personas_reservadas(fecha, hora, excluir_reserva_id=None):
    return _total_queryset(
        reservas_del_mismo_periodo(fecha, hora, excluir_reserva_id)
    )


def _ocupacion_reserva(reserva):
    """
    Devuelve ocupación real de una reserva:
    - barra: personas reales en barra.
    - mesa_real: plazas de mesa bloqueadas.
    - mesa_personas: personas reales sentadas en mesa.

    Compatible con reservas antiguas que no tenían personas_barra/personas_mesa.
    """
    zona = zona_base(reserva.zona)

    if zona == "barra":
        return {
            "barra": reserva.personas,
            "mesa_real": 0,
            "mesa_personas": 0,
        }

    if zona == "mesa":
        return {
            "barra": 0,
            "mesa_real": plazas_mesa_que_bloquea(reserva.personas),
            "mesa_personas": reserva.personas,
        }

    if zona == "combinada":
        personas_barra = getattr(reserva, "personas_barra", 0) or 0
        personas_mesa = getattr(reserva, "personas_mesa", 0) or 0

        # Fallback para combinadas antiguas guardadas sin distribución.
        if personas_barra + personas_mesa != reserva.personas:
            personas_barra = min(reserva.personas, CAPACIDAD_BARRA)
            personas_mesa = max(reserva.personas - personas_barra, 0)

        return {
            "barra": personas_barra,
            "mesa_real": plazas_mesa_que_bloquea(personas_mesa),
            "mesa_personas": personas_mesa,
        }

    if zona == "completo":
        return {
            "barra": CAPACIDAD_BARRA,
            "mesa_real": CAPACIDAD_MESA,
            "mesa_personas": CAPACIDAD_MESA,
        }

    return {
        "barra": 0,
        "mesa_real": 0,
        "mesa_personas": 0,
    }


def personas_reservadas(fecha, hora, zona, excluir_reserva_id=None):
    zona = zona_base(zona)
    qs = reservas_del_mismo_periodo(fecha, hora, excluir_reserva_id)

    if qs.filter(zona="completo").exists():
        return capacidad_zona(zona)

    if zona == "barra":
        return sum(_ocupacion_reserva(reserva)["barra"] for reserva in qs)

    if zona == "mesa":
        return sum(_ocupacion_reserva(reserva)["mesa_real"] for reserva in qs)

    if zona == "completo":
        return _total_queryset(qs)

    return _total_queryset(qs.filter(zona=zona))


def plazas_disponibles(fecha, hora, zona, excluir_reserva_id=None):
    zona = zona_base(zona)

    if zona == "completo":
        # El restaurante completo solo se puede reservar si el servicio está vacío.
        if reservas_del_mismo_periodo(fecha, hora, excluir_reserva_id).exists():
            return 0
        return CAPACIDAD_TOTAL

    return max(
        capacidad_zona(zona) - personas_reservadas(fecha, hora, zona, excluir_reserva_id),
        0
    )


def plazas_disponibles_para_reserva(fecha, hora, personas, zona, excluir_reserva_id=None):
    zona = zona_base(zona)

    if zona == "combinada":
        return (
            plazas_disponibles(fecha, hora, "barra", excluir_reserva_id)
            + plazas_disponibles(fecha, hora, "mesa", excluir_reserva_id)
        )

    return plazas_disponibles(fecha, hora, zona, excluir_reserva_id)

def existe_cena_antigua_activa(fecha, excluir_reserva_id=None):
    """Bloquea toda la cena si queda cualquier reserva antigua activa, incluso en mesa."""
    return reservas_que_ocupan(excluir_reserva_id).filter(
        fecha=fecha, servicio="cena", cena_sistema_antiguo=True
    ).exists()


def cena_con_sistema_nuevo(fecha, excluir_reserva_id=None):
    return (nuevo_sistema_activo(fecha, "cena")
            and not existe_cena_antigua_activa(fecha, excluir_reserva_id))


def hay_disponibilidad(fecha, hora, personas, zona, excluir_reserva_id=None):
    if dia_bloqueado(fecha):
        return False

    if fecha < timezone.localdate():
        return False

    if fecha == timezone.localdate():
        ahora = timezone.localtime().time()
        if hora <= ahora:
            return False

    # ==============================================
    # NUEVO SISTEMA DE CENAS
    # Desde el 15 de octubre de 2026
    # ==============================================
    if cena_con_sistema_nuevo(fecha, excluir_reserva_id) and hora in TURNOS_CENA_NUEVOS:
        if existe_cena_antigua_activa(fecha, excluir_reserva_id):
            return False

        # Comprobar que el restaurante abre para cenar.
        if time(20, 0) not in obtener_turnos_para_fecha(fecha):
            return False

        # Solo se permiten reservas online en barra.
        if zona_base(zona) != "barra":
            return False

        # Máximo 10 personas por reserva.
        if not 1 <= personas <= CAPACIDAD_BARRA_CENA:
            return False

        # Comprobar disponibilidad durante los 90 minutos.
        return (
            plazas_libres_nueva_cena(
                fecha,
                hora,
                excluir_reserva_id,
            ) >= personas
        )

    # Impedir entradas antiguas de cena desde la activación.
    if (
        cena_con_sistema_nuevo(fecha, excluir_reserva_id)
        and periodo_de_hora(hora) == "cena"
    ):
        return False

    # ==============================================
    # SISTEMA ANTERIOR
    # Comidas y cenas anteriores a la activación
    # ==============================================
    if hora_ocupada(fecha, hora, excluir_reserva_id):
        return False

    periodo = periodo_de_hora(hora)
    turnos_fecha = obtener_turnos_para_fecha(fecha)

    if periodo == "comida" and time(13, 0) not in turnos_fecha:
        return False

    if periodo == "cena" and time(20, 0) not in turnos_fecha:
        return False

    if not periodo:
        return False

    ocupacion_turno = total_personas_reservadas(
        fecha,
        hora,
        excluir_reserva_id,
    )

    if ocupacion_turno + personas > CAPACIDAD_TOTAL:
        return False

    if not zona_permitida(personas, zona):
        return False

    zona_normalizada = zona_base(zona)

    if zona_normalizada == "mesa":
        return (
            plazas_disponibles(fecha, hora, "mesa", excluir_reserva_id)
            >= plazas_mesa_que_bloquea(personas)
        )

    if zona_normalizada == "barra":
        return (
            plazas_disponibles(fecha, hora, "barra", excluir_reserva_id)
            >= personas
        )

    if zona_normalizada == "combinada":
        datos = datos_combinada(zona)

        if not datos:
            return False

        personas_barra = datos["personas_barra"]
        personas_mesa = datos["personas_mesa"]

        if personas_barra + personas_mesa != personas:
            return False

        if personas_barra < 0 or personas_mesa < 0:
            return False

        if personas_barra > CAPACIDAD_BARRA or personas_mesa > CAPACIDAD_MESA:
            return False

        mesa_necesaria = plazas_mesa_que_bloquea(personas_mesa)

        return (
            plazas_disponibles(fecha, hora, "barra", excluir_reserva_id)
            >= personas_barra
            and plazas_disponibles(fecha, hora, "mesa", excluir_reserva_id)
            >= mesa_necesaria
        )

    if zona_normalizada == "completo":
        return (
            plazas_disponibles(fecha, hora, "completo", excluir_reserva_id)
            >= personas
        )

    return False


def combinaciones_posibles(fecha, hora, personas, excluir_reserva_id=None):
    """
    Para grupos de 9 a 12, devuelve combinaciones reales:
    - 8 barra + 1 mesa
    - 7 barra + 2 mesa
    - 6 barra + 3 mesa
    - 5 barra + 4 mesa
    etc., según disponibilidad real.

    Las mesas se bloquean según regla:
    1/2 en mesa bloquea 2 plazas.
    3/4 en mesa bloquea 4 plazas.
    """
    barra_libre = plazas_disponibles(fecha, hora, "barra", excluir_reserva_id)
    mesa_libre = plazas_disponibles(fecha, hora, "mesa", excluir_reserva_id)

    combinaciones = []

    max_barra = min(personas, barra_libre, CAPACIDAD_BARRA)

    for personas_barra in range(0, max_barra + 1):
        personas_mesa = personas - personas_barra

        if personas_mesa <= 0:
            continue

        if personas_mesa > CAPACIDAD_MESA:
            continue

        mesa_bloqueada = plazas_mesa_que_bloquea(personas_mesa)

        if mesa_bloqueada <= mesa_libre:
            combinaciones.append({
                "personas_barra": personas_barra,
                "personas_mesa": personas_mesa,
                "mesa_bloqueada": mesa_bloqueada,
            })

    # Primero las opciones más naturales: máxima barra, mínima mesa.
    combinaciones.sort(key=lambda c: (-c["personas_barra"], c["personas_mesa"]))

    return combinaciones


def zonas_disponibles(fecha, hora, personas, excluir_reserva_id=None):
        # NUEVO SISTEMA DE CENAS
    if (
        cena_con_sistema_nuevo(fecha, excluir_reserva_id)
        and periodo_de_hora(hora) == "cena"
    ):
        if not hay_disponibilidad(
            fecha, hora, personas, "barra", excluir_reserva_id
        ):
            return []

        return [{
            "id": "barra",
            "nombre": "Barra",
            "descripcion": "",
            "plazas_libres": plazas_libres_nueva_cena(
                fecha, hora, excluir_reserva_id
            ),
        }]
    opciones = []

    if personas <= 2:
        zonas = [
            ("barra", "Barra", ""),
            ("mesa", "Mesa", ""),
        ]

    elif personas <= 4:
        zonas = [
            ("barra", "Barra", ""),
            ("mesa", "Mesas juntas", ""),
        ]

    elif personas <= 8:
        zonas = [
            ("barra", "Barra", ""),
        ]

    else:
        combinaciones = combinaciones_posibles(fecha, hora, personas, excluir_reserva_id)

        for combinacion in combinaciones:
            personas_barra = combinacion["personas_barra"]
            personas_mesa = combinacion["personas_mesa"]
            mesa_bloqueada = combinacion["mesa_bloqueada"]

            descripcion = f"{personas_barra} en barra + {personas_mesa} en mesa"

            if personas_mesa == 1:
                descripcion += " · se reserva 1 mesa"
            elif personas_mesa == 2:
                descripcion += " · se reserva 1 mesa"
            elif personas_mesa == 3:
                descripcion += " · se ocupan 2 mesas"
            elif personas_mesa == 4:
                descripcion += " · se ocupan 2 mesas"

            zona_id = f"combinada:{personas_barra}:{personas_mesa}"

            if hay_disponibilidad(fecha, hora, personas, zona_id, excluir_reserva_id):
                opciones.append({
                    "id": zona_id,
                    "nombre": "Barra + mesas",
                    "descripcion": descripcion,
                    "plazas_libres": plazas_disponibles_para_reserva(fecha, hora, personas, zona_id, excluir_reserva_id),
                    "personas_barra": personas_barra,
                    "personas_mesa": personas_mesa,
                    "mesa_bloqueada": mesa_bloqueada,
                })

        return opciones

    for zona, nombre, descripcion in zonas:
        if hay_disponibilidad(fecha, hora, personas, zona, excluir_reserva_id):
            opciones.append({
                "id": zona,
                "nombre": nombre,
                "descripcion": descripcion,
                "plazas_libres": plazas_disponibles(fecha, hora, zona, excluir_reserva_id),
            })

    return opciones


def turnos_disponibles(fecha, personas):
    """Devuelve servicios disponibles si tienen al menos una hora de llegada libre."""
    if dia_bloqueado(fecha):
        return []

    servicios_base = obtener_turnos_reservables_para_fecha(fecha)
    turnos = []

    for turno_base in servicios_base:
        servicio = "cena" if turno_base == time(20, 0) else "comida"
        horas = [
            h for h in horas_llegada_para_turno(fecha, servicio)
            if zonas_disponibles(fecha, h, personas)
        ]

        if horas:
            turnos.append({
                "hora": turno_base,
                "servicio": servicio,
                "etiqueta": "Comida" if servicio == "comida" else "Cena",
                "horas_disponibles": horas,
            })

    return turnos


def mapa_ocupacion(fecha):
    """Resumen para staff: muestra qué hay libre por turno sin crear una reserva."""
    if dia_bloqueado(fecha):
        return []

    turnos = []

    for hora in obtener_turnos_para_fecha(fecha):
        barra_ocupada = personas_reservadas(fecha, hora, "barra")
        mesa_ocupada = personas_reservadas(fecha, hora, "mesa")
        total_ocupado = barra_ocupada + mesa_ocupada

        turnos.append({
            "hora": hora,
            "etiqueta": etiqueta_turno(hora),
            "barra_ocupada": barra_ocupada,
            "barra_total": CAPACIDAD_BARRA,
            "barra_libre": max(CAPACIDAD_BARRA - barra_ocupada, 0),
            "mesa_ocupada": mesa_ocupada,
            "mesa_total": CAPACIDAD_MESA,
            "mesa_libre": max(CAPACIDAD_MESA - mesa_ocupada, 0),
            "total_ocupado": total_ocupado,
            "total_capacidad": CAPACIDAD_TOTAL,
            "total_libre": max(CAPACIDAD_TOTAL - total_ocupado, 0),
        })

    return turnos


def horas_llegada_para_turno(fecha, turno, excluir_reserva_id=None):
    """
    Devuelve los horarios de llegada disponibles.

    - Comidas: sistema anterior.
    - Cenas anteriores al 15/10/2026: sistema anterior.
    - Cenas nuevas: 20:10 y 21:50.
    """

    # NUEVO SISTEMA DE CENAS
    if turno == "cena" and cena_con_sistema_nuevo(fecha, excluir_reserva_id):
        return horas_llegada_nueva_cena(fecha, excluir_reserva_id)

    # SISTEMA ANTERIOR
    # Si ese día no hay servicio de comida/cena, no hay horas de llegada.
    turno_base = {"comida": time(13, 0), "cena": time(20, 0)}.get(turno)
    if turno_base not in obtener_turnos_para_fecha(fecha):
        return []

    if turno == "comida":
        inicio = time(13, 30)
        fin = time(15, 0)

    elif turno == "cena":
        inicio = time(20, 15)
        fin = time(22, 15)

    else:
        return []

    horas = []
    actual = datetime.combine(date.today(), inicio)
    limite = datetime.combine(date.today(), fin)

    while actual <= limite:
        hora_actual = actual.time()

        if not hora_ocupada(fecha, hora_actual, excluir_reserva_id):
            if (
                fecha != timezone.localdate()
                or hora_actual > timezone.localtime().time()
            ):
                horas.append(hora_actual)

        actual += timedelta(minutes=15)

    return horas


def resumen_calendario_dia(fecha, excluir_reserva_id=None):
    """
    Devuelve el estado visual del día y las plazas disponibles
    de barra y mesa para cada servicio.
    """

    if fecha < timezone.localdate():
        return {
            "estado": "pasado",
            "vacantes": 0,
            "total": CAPACIDAD_TOTAL,
            "bloqueado": True,
            "detalles": [],
            "mensaje": "Esta fecha ya ha pasado.",
        }

    if dia_cerrado_por_vacaciones(fecha):
        return {
            "estado": "cerrado",
            "vacantes": 0,
            "total": CAPACIDAD_TOTAL,
            "bloqueado": True,
            "detalles": [],
            "mensaje": "Cerrado por vacaciones.",
        }

    if dia_bloqueado(fecha) or dia_de_descanso(fecha):
        return {
            "estado": "cerrado",
            "vacantes": 0,
            "total": CAPACIDAD_TOTAL,
            "bloqueado": True,
            "detalles": [],
            "mensaje": "El restaurante está cerrado este día.",
        }

    detalles = []
    max_libres = 0

    for turno_base in obtener_turnos_reservables_para_fecha(fecha):
        servicio = "Cena" if turno_base == time(20, 0) else "Comida"

        if servicio == "Cena" and cena_con_sistema_nuevo(fecha, excluir_reserva_id):
            # Cada turno tiene su propia capacidad. Las reservas antiguas
            # que se solapan se descuentan mediante el cálculo por intervalos.
            turnos = []
            for hora in TURNOS_CENA_NUEVOS:
                libres = plazas_libres_nueva_cena(
                    fecha, hora, excluir_reserva_id=excluir_reserva_id
                )
                fin = (datetime.combine(fecha, hora) + DURACION_CENA).time()
                turnos.append({
                    "hora": hora.strftime("%H:%M"),
                    "fin": fin.strftime("%H:%M"),
                    "plazas_libres": libres,
                })
                max_libres = max(max_libres, libres)

            detalles.append({
                "servicio": "Cena",
                "tipo": "turnos_barra",
                "turnos": turnos,
                "total_libre": max((t["plazas_libres"] for t in turnos), default=0),
            })
            continue

        barra_ocupada = personas_reservadas(
            fecha, turno_base, "barra", excluir_reserva_id
        )
        mesa_ocupada = personas_reservadas(
            fecha, turno_base, "mesa", excluir_reserva_id
        )
        barra_libre = max(CAPACIDAD_BARRA - barra_ocupada, 0)
        mesa_libre = max(CAPACIDAD_MESA - mesa_ocupada, 0)
        total_libre = barra_libre + mesa_libre
        max_libres = max(max_libres, total_libre)

        detalles.append({
            "servicio": servicio,
            "barra_libre": barra_libre,
            "mesa_libre": mesa_libre,
            "total_libre": total_libre,
        })

    if max_libres <= 0:
        estado = "completo"
        mensaje = "No hay plazas disponibles."

    elif max_libres <= 4:
        estado = "pocas"
        mensaje = "Quedan pocas plazas disponibles."

    else:
        estado = "disponible"
        mensaje = "Hay plazas disponibles."

    return {
        "estado": estado,
        "vacantes": max_libres,
        "total": CAPACIDAD_TOTAL,
        "bloqueado": False,
        "detalles": detalles,
        "mensaje": mensaje,
    }

def intervalos_solapados(inicio_a, fin_a, inicio_b, fin_b):
    """
    Comprueba si dos intervalos horarios se solapan.

    Ejemplo:
    20:30–22:00 y 21:45–23:15 -> True
    20:15–21:45 y 21:45–23:15 -> False
    """
    return inicio_a < fin_b and inicio_b < fin_a


def ocupacion_barra_intervalo(
    fecha,
    hora_inicio,
    duracion=DURACION_CENA,
    excluir_reserva_id=None,
):
    """
    Calcula el máximo número de plazas de barra ocupadas
    simultáneamente durante un intervalo.

    Solo se usa cuando no hay cenas antiguas activas.
    Las cenas nuevas duran 90 minutos.
    """
    inicio = datetime.combine(fecha, hora_inicio)
    fin = inicio + duracion

    reservas = reservas_que_ocupan(excluir_reserva_id).filter(
        fecha=fecha,
        servicio="cena",
    )

    eventos = []

    for reserva in reservas:
        inicio_reserva = datetime.combine(fecha, reserva.hora)
        fin_reserva = inicio_reserva + DURACION_CENA

        if not intervalos_solapados(
            inicio,
            fin,
            inicio_reserva,
            fin_reserva,
        ):
            continue

        personas_barra = _ocupacion_reserva(reserva)["barra"]

        eventos.append((max(inicio, inicio_reserva), personas_barra))
        eventos.append((min(fin, fin_reserva), -personas_barra))

    # En el mismo instante, procesar salidas antes que entradas.
    eventos.sort(key=lambda evento: (evento[0], evento[1]))

    ocupacion_actual = 0
    ocupacion_maxima = 0

    for _, variacion in eventos:
        ocupacion_actual += variacion
        ocupacion_maxima = max(ocupacion_maxima, ocupacion_actual)

    return ocupacion_maxima

def plazas_libres_nueva_cena(
    fecha,
    hora,
    excluir_reserva_id=None,
):
    """
    Calcula las plazas libres de barra durante
    uno de los nuevos turnos de cena.

    Tiene en cuenta las reservas antiguas y nuevas.
    """

    if not cena_con_sistema_nuevo(fecha, excluir_reserva_id):
        return 0

    if hora not in TURNOS_CENA_NUEVOS:
        return 0

    if existe_cena_antigua_activa(fecha, excluir_reserva_id):
        return 0

    if dia_bloqueado(fecha):
        return 0

    if hora not in horas_llegada_nueva_cena(fecha, excluir_reserva_id):
        return 0

    ocupadas = ocupacion_barra_intervalo(
        fecha=fecha,
        hora_inicio=hora,
        duracion=DURACION_CENA,
        excluir_reserva_id=excluir_reserva_id,
    )

    return max(CAPACIDAD_BARRA_CENA - ocupadas, 0)


def horas_llegada_nueva_cena(fecha, excluir_reserva_id=None):
    """
    Devuelve los horarios permitidos de cena.
    No comprueba las plazas disponibles.
    """

    if not nuevo_sistema_activo(fecha, "cena"):
        return []

    if dia_bloqueado(fecha) or not cena_con_sistema_nuevo(fecha, excluir_reserva_id):
        return []

    if time(20, 0) not in obtener_turnos_para_fecha(fecha):
        return []

    ahora = timezone.localtime()

    horas = []

    for hora in TURNOS_CENA_NUEVOS:
        if fecha == ahora.date() and hora <= ahora.time():
            continue

        horas.append(hora)

    return horas