"""Tablas de GymAdminApp con SQLAlchemy (MySQL).

La jerarquía Persona -> Socio / Empleado -> Entrenador usa herencia "joined table":
una tabla por clase y la identidad y el DNI único en la tabla base PERSONAS (R01).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

import dominio
from dominio import Especialidad, MetodoPago, TipoEmpleado


def _enum(clase):
    # Se guarda el nombre como VARCHAR; no depende de ENUM nativos de MySQL.
    return Enum(clase, native_enum=False, length=24, validate_strings=True)


class Base(DeclarativeBase):
    # MySQL: texto en utf8mb4 para nombres con acentos y eñes.
    __table_args__ = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}


class Persona(Base):
    __tablename__ = "personas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clase: Mapped[str] = mapped_column(String(16), nullable=False)
    nombre: Mapped[str] = mapped_column(String(80), nullable=False)
    apellido: Mapped[str] = mapped_column(String(80), nullable=False)
    dni: Mapped[str] = mapped_column(String(9), nullable=False, unique=True)
    telefono: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    __mapper_args__ = {"polymorphic_on": "clase", "polymorphic_identity": "PERSONA"}

    def actualizar_datos(self, nombre, apellido, dni, telefono):
        """Valida y normaliza los datos personales sin tocar identidad ni historial."""
        self.nombre = dominio.texto(nombre, "Nombre", 80)
        self.apellido = dominio.texto(apellido, "Apellido", 80)
        self.dni = dominio.dni(dni)
        self.telefono = dominio.telefono(telefono)

    @property
    def nombre_completo(self):
        return f"{self.apellido}, {self.nombre}"


class Socio(Persona):
    __tablename__ = "socios"

    id: Mapped[int] = mapped_column(ForeignKey("personas.id"), primary_key=True)
    fecha_inscripcion: Mapped[date] = mapped_column(Date, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __mapper_args__ = {"polymorphic_identity": "SOCIO"}

    @property
    def numero_socio(self):
        return dominio.numero_socio(self.id)


class Empleado(Persona):
    __tablename__ = "empleados"

    id: Mapped[int] = mapped_column(ForeignKey("personas.id"), primary_key=True)
    tipo: Mapped[TipoEmpleado] = mapped_column(_enum(TipoEmpleado), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __mapper_args__ = {"polymorphic_identity": "EMPLEADO"}

    @property
    def es_entrenador(self):
        return isinstance(self, Entrenador)

    def cambiar_tipo(self, tipo):
        dominio.tipo_coherente(self.es_entrenador, tipo)
        self.tipo = tipo


class Entrenador(Empleado):
    __tablename__ = "entrenadores"

    id: Mapped[int] = mapped_column(ForeignKey("empleados.id"), primary_key=True)
    especialidad: Mapped[Especialidad] = mapped_column(_enum(Especialidad), nullable=False)
    horario: Mapped[str] = mapped_column(String(120), nullable=False)

    # "inline" carga especialidad y horario en la misma consulta que el resto del personal.
    __mapper_args__ = {"polymorphic_identity": "ENTRENADOR", "polymorphic_load": "inline"}

    def actualizar_entrenamiento(self, especialidad, horario):
        self.especialidad, self.horario = dominio.datos_entrenador(especialidad, horario)


class PlanMembresia(Base):
    __tablename__ = "planes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    precio: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    duracion_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    limite_semanal: Mapped[int] = mapped_column(Integer, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    @classmethod
    def crear(cls, nombre, precio, duracion_dias, limite_semanal):
        plan = cls(nombre=dominio.texto(nombre, "Nombre del plan", 40), activo=True)
        plan.actualizar_condiciones(precio, duracion_dias, limite_semanal)
        return plan

    def actualizar_condiciones(self, precio, duracion_dias, limite_semanal):
        """Cambia solo las condiciones de futuras contrataciones (R08)."""
        dominio.condiciones_plan(duracion_dias, limite_semanal)
        self.precio = dominio.importe(precio)
        self.duracion_dias = duracion_dias
        self.limite_semanal = limite_semanal


class Membresia(Base):
    """Período contratado: copia precio, duración y límite del plan al contratar (R06, R08)."""

    __tablename__ = "membresias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    socio_id: Mapped[int] = mapped_column(ForeignKey("socios.id"), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("planes.id"), nullable=False)
    inicio: Mapped[date] = mapped_column(Date, nullable=False)
    vencimiento: Mapped[date] = mapped_column(Date, nullable=False)
    precio_acordado: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    duracion_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    limite_semanal: Mapped[int] = mapped_column(Integer, nullable=False)

    socio: Mapped[Socio] = relationship(lazy="joined")
    plan: Mapped[PlanMembresia] = relationship(lazy="joined")

    @classmethod
    def contratar(cls, socio, plan, inicio):
        return cls(
            socio=socio,
            plan=plan,
            inicio=inicio,
            precio_acordado=plan.precio,
            duracion_dias=plan.duracion_dias,
            limite_semanal=plan.limite_semanal,
            vencimiento=dominio.vencimiento(inicio, plan.duracion_dias),
        )

    def aplica_en(self, fecha):
        return dominio.aplica_en(self.inicio, self.vencimiento, fecha)


class Pago(Base):
    """Pago completo de un período, protegido contra reenvíos (R09-R12)."""

    __tablename__ = "pagos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    membresia_id: Mapped[int] = mapped_column(
        ForeignKey("membresias.id"), nullable=False, unique=True
    )
    fecha_hora: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    importe: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    metodo: Mapped[MetodoPago] = mapped_column(_enum(MetodoPago), nullable=False)
    numero_comprobante: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    clave_operacion: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)

    membresia: Mapped[Membresia] = relationship(lazy="joined")


class Asistencia(Base):
    """Visita al gimnasio. `socio_abierto_id` es único y nulo al salir (R18).

    Mientras la visita está abierta ocupa la identidad del socio; MySQL admite varios NULL
    en un índice UNIQUE, así que las visitas cerradas no chocan entre sí.
    """

    __tablename__ = "asistencias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    socio_id: Mapped[int] = mapped_column(ForeignKey("socios.id"), nullable=False, index=True)
    membresia_id: Mapped[int] = mapped_column(ForeignKey("membresias.id"), nullable=False)
    ingreso: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    salida: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    socio_abierto_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("socios.id"), nullable=True, unique=True
    )

    socio: Mapped[Socio] = relationship(foreign_keys=[socio_id], lazy="joined")
    membresia: Mapped[Membresia] = relationship(lazy="joined")

    @classmethod
    def abrir(cls, socio, membresia, ingreso):
        if membresia.socio_id != socio.id or not membresia.aplica_en(ingreso.date()):
            raise dominio.ReglaNegocioError(
                "La membresía no corresponde al socio y la fecha de ingreso."
            )
        return cls(socio=socio, membresia=membresia, ingreso=ingreso, socio_abierto_id=socio.id)

    def registrar_salida(self, fecha_hora):
        """Cierra la visita sin volver a comprobar la vigencia (R17)."""
        if self.salida is not None or fecha_hora is None or fecha_hora <= self.ingreso:
            raise dominio.ReglaNegocioError(
                "La salida debe cerrar una visita abierta y ser posterior al ingreso."
            )
        self.salida = fecha_hora
        self.socio_abierto_id = None

    @property
    def abierta(self):
        return self.salida is None
