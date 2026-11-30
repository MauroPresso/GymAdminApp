"""Reglas de negocio puras de GymAdminApp: no dependen de Flask ni de la base de datos.

Las referencias R01..R18 corresponden a docs/ESPECIFICACION.md.
"""

import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from enum import Enum


class ReglaNegocioError(Exception):
    """Rechazo esperado de una operación, con un mensaje que se puede mostrar al usuario."""


class TipoEmpleado(str, Enum):
    RECEPCIONISTA = "RECEPCIONISTA"
    LIMPIEZA = "LIMPIEZA"
    ENTRENADOR = "ENTRENADOR"


class Especialidad(str, Enum):
    FUERZA = "FUERZA"
    FUNCIONAL = "FUNCIONAL"
    CARDIO = "CARDIO"
    MOVILIDAD = "MOVILIDAD"


class MetodoPago(str, Enum):
    EFECTIVO = "EFECTIVO"
    TRANSFERENCIA = "TRANSFERENCIA"
    TARJETA = "TARJETA"


IMPORTE_MAXIMO = Decimal("99999999.99")


# ---------------------------------------------------------------- validaciones (R01, R09)

def texto(valor, campo, maximo):
    """Texto obligatorio, sin espacios en los extremos y con longitud máxima."""
    limpio = (valor or "").strip()
    if not limpio or len(limpio) > maximo:
        raise ReglaNegocioError(f"{campo} es obligatorio y admite hasta {maximo} caracteres.")
    return limpio


def telefono(valor):
    """Teléfono opcional de hasta 32 caracteres."""
    limpio = (valor or "").strip()
    if len(limpio) > 32:
        raise ReglaNegocioError("El teléfono admite hasta 32 caracteres.")
    return limpio


def dni(valor):
    """Quita puntos, espacios y guiones; exige de 7 a 9 dígitos (R01)."""
    normalizado = re.sub(r"[.\s-]", "", valor or "")
    if not re.fullmatch(r"[0-9]{7,9}", normalizado):
        raise ReglaNegocioError("El DNI debe contener entre 7 y 9 dígitos.")
    return normalizado


def importe(valor):
    """Importe positivo, menor a 100 millones y con hasta dos decimales (R09)."""
    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        raise ReglaNegocioError("El importe debe ser positivo y menor a 100 millones.") from None
    if not numero.is_finite() or numero <= 0 or numero > IMPORTE_MAXIMO:
        raise ReglaNegocioError("El importe debe ser positivo y menor a 100 millones.")
    if numero != numero.quantize(Decimal("0.01")):
        raise ReglaNegocioError("El importe admite hasta dos decimales.")
    return numero.quantize(Decimal("0.01"))


def condiciones_plan(duracion_dias, limite_semanal):
    """Duración de 1 a 3660 días y límite semanal de 0 (ilimitado) a 7."""
    if not 1 <= duracion_dias <= 3660 or not 0 <= limite_semanal <= 7:
        raise ReglaNegocioError("Revise la duración y los días semanales del plan.")


def clave_operacion(valor):
    """Normaliza el UUID que identifica una solicitud de contratación (R11)."""
    try:
        return str(uuid.UUID(str(valor)))
    except (ValueError, TypeError, AttributeError):
        raise ReglaNegocioError(
            "La clave de operación no es válida. Abra nuevamente el formulario."
        ) from None


def tipo_coherente(es_entrenador, tipo):
    """El tipo ENTRENADOR corresponde solo a la clase Entrenador, y viceversa."""
    if tipo is None or es_entrenador != (tipo == TipoEmpleado.ENTRENADOR):
        raise ReglaNegocioError(
            "El tipo debe corresponder a la clase del personal; no se convierte un registro"
            " en entrenador."
        )


def datos_entrenador(especialidad, horario):
    """Especialidad y horario son obligatorios para un entrenador."""
    if especialidad is None:
        raise ReglaNegocioError("Seleccione la especialidad del entrenador.")
    return especialidad, texto(horario, "Horario", 120)


# ---------------------------------------------------------------- fechas y acceso (R05-R07, R13-R17)

def vencimiento(inicio, duracion_dias):
    """Fecha final inclusiva: inicio + D - 1 días (R06)."""
    return inicio + timedelta(days=duracion_dias - 1)


def aplica_en(inicio, venc, fecha):
    """La fecha está dentro del período, incluidos ambos extremos."""
    return inicio <= fecha <= venc


def lunes(fecha):
    """Primer día de la semana; la semana va de lunes a domingo (R13)."""
    return fecha - timedelta(days=fecha.weekday())


def inicio_contrato(hoy, ultimo):
    """Primer día de un nuevo período sin superposición (R05, R07).

    `ultimo` es la membresía con el vencimiento más lejano del socio, o None.
    """
    if ultimo is None or ultimo.vencimiento < hoy:
        return hoy
    if ultimo.inicio > hoy:
        raise ReglaNegocioError("Ya existe una renovación futura; espere al inicio de ese período.")
    return ultimo.vencimiento + timedelta(days=1)


def motivo_rechazo(activo, actual, visita_abierta, dias_semana, hoy):
    """Primera causa que impide ingresar, o cadena vacía si puede entrar (R14-R16).

    El límite semanal solo se verifica si el ingreso usaría un día nuevo (R15).
    """
    if not activo:
        return "Socio inactivo. Reactive su registro para operar."
    if visita_abierta:
        return "Tiene una visita abierta. Registre primero la salida."
    if actual is None or not aplica_en(actual.inicio, actual.vencimiento, hoy):
        return "No tiene una membresía vigente para hoy."
    if (
        actual.limite_semanal > 0
        and hoy not in dias_semana
        and len(dias_semana) >= actual.limite_semanal
    ):
        return "Alcanzó el límite de días distintos de esta semana."
    return ""


def numero_socio(identidad):
    """Número estable derivado de la identidad; no reutiliza bajas (R02)."""
    return f"S{identidad:06d}"


def interpretar_numero_socio(texto_busqueda):
    """Convierte 's000012' en 12, o devuelve None si el texto no es un número de socio."""
    q = (texto_busqueda or "").strip().lower()
    if re.fullmatch(r"s[0-9]{1,18}", q):
        return int(q[1:])
    return None

