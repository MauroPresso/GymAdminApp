"""Casos de uso de GymAdminApp: cada operación es una transacción completa.

Las escrituras bloquean primero la fila del socio (SELECT ... FOR UPDATE) con aislamiento
READ COMMITTED. Así dos solicitudes simultáneas para el mismo socio se atienden de a una (R18)
y la segunda ve lo que confirmó la primera (por ejemplo, la clave de operación de R11).
"""

import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import dominio
from dominio import ReglaNegocioError, TipoEmpleado
from modelos import (
    Asistencia,
    Base,
    Empleado,
    Entrenador,
    Membresia,
    Pago,
    Persona,
    PlanMembresia,
    Socio,
)

ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
log = logging.getLogger("gymadmin")

PLANES_INICIALES = [
    # nombre, precio de demostración, duración en días, días por semana (0 = sin límite)
    ("Bronce", Decimal("18000.00"), 30, 2),
    ("Plata", Decimal("22000.00"), 30, 3),
    ("Oro", Decimal("28000.00"), 30, 0),
]


class PersistenciaError(Exception):
    """Falla de la base de datos, con un mensaje sin detalles internos."""

    def __init__(self):
        super().__init__(
            "No se pudo completar la operación en la base de datos. Reintente; si persiste,"
            " revise la conexión o un posible dato duplicado."
        )


@dataclass
class ResumenSocio:
    socio: Socio
    actual: Optional[Membresia]
    ultimo: Optional[Membresia]
    visita_abierta: bool
    dias_consumidos: int
    motivo_rechazo: str


@dataclass
class FichaSocio:
    resumen: ResumenSocio
    membresias: list
    pagos: list
    asistencias: list


@dataclass
class OpcionPlan:
    plan: PlanMembresia
    inicio: date
    vencimiento: date


def ahora_local():
    """Fecha y hora del gimnasio, sin zona (como se guarda en la base)."""
    return datetime.now(ZONA).replace(tzinfo=None, microsecond=0)


class GymAdmin:
    """Fachada de servicios. `reloj` se puede reemplazar en las pruebas (R13)."""

    def __init__(self, url, reloj=ahora_local, **opciones_motor):
        es_mysql = str(url).startswith("mysql")
        if es_mysql:
            opciones_motor.setdefault("isolation_level", "READ COMMITTED")
            opciones_motor.setdefault("pool_pre_ping", True)
            opciones_motor.setdefault("pool_recycle", 1800)
        self.motor = create_engine(url, **opciones_motor)
        self._sesiones = sessionmaker(self.motor, expire_on_commit=False)
        self.reloj = reloj

    def hoy(self):
        return self.reloj().date()

    # ------------------------------------------------------------ infraestructura

    def inicializar(self, espera_segundos=60):
        """Espera a la base, crea las tablas que falten y carga los planes iniciales."""
        limite = time.monotonic() + espera_segundos
        while True:
            try:
                Base.metadata.create_all(self.motor)
                break
            except SQLAlchemyError as ex:
                if time.monotonic() >= limite:
                    raise
                # El mensaje del driver indica la causa (host, TLS, usuario); no incluye la contraseña.
                log.warning("La base todavía no responde: %s. Reintento en 3 s.", getattr(ex, "orig", ex))
                time.sleep(3)
        with self._sesiones() as s, s.begin():
            existentes = set(s.scalars(select(PlanMembresia.nombre)))
            for nombre, precio, duracion, limite_semanal in PLANES_INICIALES:
                if nombre not in existentes:
                    s.add(PlanMembresia.crear(nombre, precio, duracion, limite_semanal))

    def base_disponible(self):
        try:
            with self.motor.connect() as conexion:
                conexion.exec_driver_sql("SELECT 1")
            return True
        except SQLAlchemyError:
            return False

    @contextmanager
    def _unidad(self):
        """Una transacción: confirma al terminar o revierte todo ante cualquier error (R10)."""
        try:
            with self._sesiones() as s, s.begin():
                yield s
        except ReglaNegocioError:
            raise
        except SQLAlchemyError as ex:
            log.warning("Error de base de datos: %s", ex.__class__.__name__)
            raise PersistenciaError() from ex

    @staticmethod
    def _validar_id(identidad):
        if identidad is None or identidad <= 0:
            raise ReglaNegocioError("La identidad solicitada no es válida.")

    def _socio(self, s, socio_id, bloquear=False):
        self._validar_id(socio_id)
        consulta = select(Socio).where(Socio.id == socio_id)
        if bloquear:
            consulta = consulta.with_for_update()
        socio = s.scalars(consulta).first()
        if socio is None:
            raise ReglaNegocioError("No se encontró el registro solicitado.")
        return socio

    def _obtener(self, s, clase, identidad):
        self._validar_id(identidad)
        objeto = s.get(clase, identidad)
        if objeto is None:
            raise ReglaNegocioError("No se encontró el registro solicitado.")
        return objeto

    @staticmethod
    def _exigir_dni_disponible(s, dni, id_actual=0):
        ocupado = s.scalar(select(Persona.id).where(Persona.dni == dni, Persona.id != id_actual))
        if ocupado is not None:
            raise ReglaNegocioError("El DNI ya pertenece a otra persona, incluso si está inactiva.")

    # ------------------------------------------------------------ consultas auxiliares

    @staticmethod
    def _ultima_membresia(s, socio):
        return s.scalars(
            select(Membresia)
            .where(Membresia.socio_id == socio.id)
            .order_by(Membresia.vencimiento.desc())
            .limit(1)
        ).first()

    @staticmethod
    def _membresia_actual(s, socio, hoy):
        return s.scalars(
            select(Membresia)
            .where(Membresia.socio_id == socio.id, Membresia.inicio <= hoy, Membresia.vencimiento >= hoy)
            .order_by(Membresia.inicio.desc())
            .limit(1)
        ).first()

    @staticmethod
    def _visita_abierta(s, socio):
        return s.scalars(
            select(Asistencia)
            .where(Asistencia.socio_id == socio.id, Asistencia.salida.is_(None))
            .order_by(Asistencia.ingreso.desc())
            .limit(1)
        ).first()

    @staticmethod
    def _dias_semana(s, socio, hoy):
        desde = datetime.combine(dominio.lunes(hoy), datetime.min.time())
        hasta = desde + timedelta(days=7)
        ingresos = s.scalars(
            select(Asistencia.ingreso).where(
                Asistencia.socio_id == socio.id,
                Asistencia.ingreso >= desde,
                Asistencia.ingreso < hasta,
            )
        )
        return {ingreso.date() for ingreso in ingresos}

    def _resumen(self, s, socio):
        hoy = self.hoy()
        actual = self._membresia_actual(s, socio, hoy)
        ultimo = self._ultima_membresia(s, socio)
        abierta = self._visita_abierta(s, socio) is not None
        dias = self._dias_semana(s, socio, hoy)
        motivo = dominio.motivo_rechazo(socio.activo, actual, abierta, dias, hoy)
        return ResumenSocio(socio, actual, ultimo, abierta, len(dias), motivo)

    @staticmethod
    def _buscar(s, texto, estado):
        q = (texto or "").strip().lower()
        numero = dominio.interpretar_numero_socio(q)
        dni_buscado = q.replace(".", "").replace(" ", "").replace("-", "")
        condicion = or_(
            func.lower(Socio.nombre).contains(q, autoescape=True),
            func.lower(Socio.apellido).contains(q, autoescape=True),
            Socio.dni.contains(dni_buscado, autoescape=True),
            Socio.id == (numero if numero is not None else -1),
        )
        consulta = select(Socio).where(condicion)
        if estado == "ACTIVOS":
            consulta = consulta.where(Socio.activo.is_(True))
        elif estado == "INACTIVOS":
            consulta = consulta.where(Socio.activo.is_(False))
        return list(s.scalars(consulta.order_by(Socio.apellido, Socio.nombre)))

    # ------------------------------------------------------------ socios (R01-R04)

    def crear_socio(self, nombre, apellido, dni, telefono):
        with self._unidad() as s:
            socio = Socio(fecha_inscripcion=self.hoy(), activo=True)
            socio.actualizar_datos(nombre, apellido, dni, telefono)
            self._exigir_dni_disponible(s, socio.dni)
            s.add(socio)
            s.flush()
            return socio.id

    def editar_socio(self, socio_id, nombre, apellido, dni, telefono):
        with self._unidad() as s:
            socio = self._socio(s, socio_id, bloquear=True)
            self._exigir_dni_disponible(s, dominio.dni(dni), socio_id)
            socio.actualizar_datos(nombre, apellido, dni, telefono)

    def cambiar_estado_socio(self, socio_id, activo):
        with self._unidad() as s:
            socio = self._socio(s, socio_id, bloquear=True)
            if not activo and self._visita_abierta(s, socio) is not None:
                raise ReglaNegocioError("Registre la salida antes de dar de baja al socio.")
            socio.activo = activo

    def obtener_socio(self, socio_id):
        with self._unidad() as s:
            return self._socio(s, socio_id)

    def buscar_socios(self, texto="", estado="TODOS"):
        with self._unidad() as s:
            return self._buscar(s, texto, estado)

    # ------------------------------------------------------------ personal

    def crear_personal(self, nombre, apellido, dni, telefono, tipo, especialidad, horario):
        with self._unidad() as s:
            if tipo is None:
                raise ReglaNegocioError("Seleccione la función.")
            if tipo == TipoEmpleado.ENTRENADOR:
                empleado = Entrenador(activo=True)
                empleado.actualizar_entrenamiento(especialidad, horario)
            else:
                empleado = Empleado(activo=True)
            empleado.actualizar_datos(nombre, apellido, dni, telefono)
            empleado.cambiar_tipo(tipo)
            self._exigir_dni_disponible(s, empleado.dni)
            s.add(empleado)
            s.flush()
            return empleado.id

    def editar_personal(self, empleado_id, nombre, apellido, dni, telefono, tipo, especialidad, horario):
        with self._unidad() as s:
            empleado = self._obtener(s, Empleado, empleado_id)
            self._exigir_dni_disponible(s, dominio.dni(dni), empleado_id)
            empleado.actualizar_datos(nombre, apellido, dni, telefono)
            empleado.cambiar_tipo(tipo)
            if isinstance(empleado, Entrenador):
                empleado.actualizar_entrenamiento(especialidad, horario)

    def cambiar_estado_personal(self, empleado_id, activo):
        with self._unidad() as s:
            self._obtener(s, Empleado, empleado_id).activo = activo

    def obtener_personal(self, empleado_id):
        with self._unidad() as s:
            return self._obtener(s, Empleado, empleado_id)

    def listar_personal(self, tipo=None):
        with self._unidad() as s:
            consulta = select(Empleado).order_by(Empleado.apellido, Empleado.nombre)
            if tipo is not None:
                consulta = consulta.where(Empleado.tipo == tipo)
            return list(s.scalars(consulta))

    # ------------------------------------------------------------ membresías y pagos (R05-R12)

    def contratar(self, socio_id, plan_id, metodo, clave):
        token = dominio.clave_operacion(clave)
        with self._unidad() as s:
            socio = self._socio(s, socio_id, bloquear=True)
            # Se consulta la clave después del bloqueo: un reenvío simultáneo ve el pago confirmado.
            anterior = s.scalars(select(Pago).where(Pago.clave_operacion == token)).first()
            if anterior is not None:
                m = anterior.membresia
                if m.socio_id != socio_id or m.plan_id != plan_id or anterior.metodo != metodo:
                    raise ReglaNegocioError(
                        "La clave ya fue utilizada con otros datos; no se registró otro cobro."
                    )
                return anterior.id
            if not socio.activo:
                raise ReglaNegocioError("Un socio inactivo no puede contratar.")
            if metodo is None:
                raise ReglaNegocioError("Seleccione el método de pago.")
            plan = self._obtener(s, PlanMembresia, plan_id)
            if not plan.activo:
                raise ReglaNegocioError("El plan ya no está disponible.")
            inicio = dominio.inicio_contrato(self.hoy(), self._ultima_membresia(s, socio))
            membresia = Membresia.contratar(socio, plan, inicio)
            s.add(membresia)
            s.flush()
            pago = Pago(
                membresia=membresia,
                metodo=metodo,
                fecha_hora=self.reloj(),
                importe=dominio.importe(membresia.precio_acordado),  # precio del servidor (R08)
                clave_operacion=token,
                numero_comprobante=f"GYM-{uuid.uuid4()}",
            )
            s.add(pago)
            s.flush()
            return pago.id

    def opciones(self, socio_id):
        with self._unidad() as s:
            socio = self._socio(s, socio_id)
            if not socio.activo:
                raise ReglaNegocioError("Reactive al socio antes de contratar.")
            inicio = dominio.inicio_contrato(self.hoy(), self._ultima_membresia(s, socio))
            planes = s.scalars(
                select(PlanMembresia).where(PlanMembresia.activo.is_(True)).order_by(PlanMembresia.precio)
            )
            return [OpcionPlan(p, inicio, dominio.vencimiento(inicio, p.duracion_dias)) for p in planes]

    def comprobante(self, pago_id):
        with self._unidad() as s:
            return self._obtener(s, Pago, pago_id)

    # ------------------------------------------------------------ accesos (R13-R18)

    def ingresar(self, socio_id):
        with self._unidad() as s:
            socio = self._socio(s, socio_id, bloquear=True)
            hoy = self.hoy()
            actual = self._membresia_actual(s, socio, hoy)
            motivo = dominio.motivo_rechazo(
                socio.activo,
                actual,
                self._visita_abierta(s, socio) is not None,
                self._dias_semana(s, socio, hoy),
                hoy,
            )
            if motivo:
                raise ReglaNegocioError(motivo)
            visita = Asistencia.abrir(socio, actual, self.reloj())
            s.add(visita)
            s.flush()
            return visita.id

    def salir(self, socio_id):
        with self._unidad() as s:
            socio = self._socio(s, socio_id, bloquear=True)
            abierta = self._visita_abierta(s, socio)
            if abierta is None:
                raise ReglaNegocioError("El socio no tiene una visita abierta.")
            abierta.registrar_salida(self.reloj())

    # ------------------------------------------------------------ pantallas de consulta

    def ficha(self, socio_id):
        with self._unidad() as s:
            socio = self._socio(s, socio_id)
            membresias = list(
                s.scalars(
                    select(Membresia)
                    .where(Membresia.socio_id == socio.id)
                    .order_by(Membresia.vencimiento.desc())
                )
            )
            pagos = list(
                s.scalars(
                    select(Pago)
                    .join(Pago.membresia)
                    .where(Membresia.socio_id == socio.id)
                    .order_by(Pago.fecha_hora.desc())
                )
            )
            asistencias = list(
                s.scalars(
                    select(Asistencia)
                    .where(Asistencia.socio_id == socio.id)
                    .order_by(Asistencia.ingreso.desc())
                )
            )
            return FichaSocio(self._resumen(s, socio), membresias, pagos, asistencias)

    def recepcion(self, texto=""):
        with self._unidad() as s:
            return [self._resumen(s, socio) for socio in self._buscar(s, texto, "TODOS")]

    def vencimientos(self, estado="POR_VENCER", dias=7):
        if not 1 <= dias <= 90:
            raise ReglaNegocioError("El horizonte debe ser de 1 a 90 días.")
        hoy = self.hoy()
        filtros = {
            "VENCIDAS": lambda r: r.actual is None and r.ultimo is not None and r.ultimo.vencimiento < hoy,
            "VIGENTES": lambda r: r.actual is not None,
            "POR_VENCER": lambda r: r.actual is not None and r.actual.vencimiento <= hoy + timedelta(days=dias),
            "SIN_PLAN": lambda r: r.ultimo is None,
        }
        filtro = filtros.get(estado, lambda r: False)
        with self._unidad() as s:
            resumenes = [self._resumen(s, socio) for socio in self._buscar(s, "", "ACTIVOS")]
        return [r for r in resumenes if filtro(r)]

    def planes(self):
        with self._unidad() as s:
            return list(s.scalars(select(PlanMembresia).order_by(PlanMembresia.precio)))

    def panel(self):
        hoy = self.hoy()
        with self._unidad() as s:
            activos = self._buscar(s, "", "ACTIVOS")
            proximos = 0
            for socio in activos:
                actual = self._membresia_actual(s, socio, hoy)
                if actual is not None and actual.vencimiento <= hoy + timedelta(days=7):
                    proximos += 1
            abiertas = s.scalar(select(func.count(Asistencia.id)).where(Asistencia.salida.is_(None)))
            return {"activos": len(activos), "abiertas": abiertas, "proximos": proximos}

