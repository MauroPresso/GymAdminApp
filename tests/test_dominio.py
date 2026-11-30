"""Reglas puras (sin base de datos). Equivalen a las pruebas unitarias del proyecto Java."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

import dominio
from dominio import Especialidad, ReglaNegocioError, TipoEmpleado
from modelos import Asistencia, Empleado, Entrenador, Membresia, PlanMembresia, Socio

JUEVES = date(2026, 11, 5)


def plan(duracion=30, limite=2):
    return PlanMembresia.crear("Plan de prueba", Decimal("18000.00"), duracion, limite)


def socio(identidad=1):
    s = Socio(id=identidad, fecha_inscripcion=JUEVES, activo=True)
    s.actualizar_datos("Ana", "Prueba", f"4012345{identidad}", "")
    return s


@pytest.mark.parametrize("valor", ["40123456", "40.123.456", "40 123 456", "40-123-456"])
def test_normaliza_dni_antes_de_comparar(valor):
    assert dominio.dni(valor) == "40123456"


@pytest.mark.parametrize("valor", ["", None, "ABC12345", "123456", "1234567890"])
def test_rechaza_dni_invalido(valor):
    with pytest.raises(ReglaNegocioError):
        dominio.dni(valor)


def test_obliga_datos_personales():
    s = Socio()
    with pytest.raises(ReglaNegocioError):
        s.actualizar_datos(" ", "Prueba", "40123456", "")
    with pytest.raises(ReglaNegocioError):
        s.actualizar_datos("Ana", "", "40123456", "")
    with pytest.raises(ReglaNegocioError):
        s.actualizar_datos("Ana", "Prueba", "40123456", "x" * 33)


@pytest.mark.parametrize("valor", ["0", "-1", "1.001", "100000000", "abc"])
def test_importe_exige_positivo_y_centavos(valor):
    with pytest.raises(ReglaNegocioError):
        dominio.importe(valor)


def test_importe_normaliza_a_dos_decimales():
    assert dominio.importe("12.3") == Decimal("12.30")


def test_periodo_de_un_dia_incluye_ambos_extremos():  # T13
    m = Membresia.contratar(socio(), plan(duracion=1), JUEVES)
    assert m.vencimiento == JUEVES
    assert m.aplica_en(JUEVES)
    assert not m.aplica_en(JUEVES - timedelta(days=1))
    assert not m.aplica_en(JUEVES + timedelta(days=1))


def test_treinta_dias_no_agrega_un_dia_extra():  # R06
    assert Membresia.contratar(socio(), plan(), JUEVES).vencimiento == JUEVES + timedelta(days=29)


def test_cambios_del_plan_no_reescriben_el_contrato():  # T14
    p = plan()
    m = Membresia.contratar(socio(), p, JUEVES)
    p.actualizar_condiciones(Decimal("22000.00"), 10, 3)
    assert (m.precio_acordado, m.duracion_dias, m.limite_semanal) == (Decimal("18000.00"), 30, 2)


def test_renueva_al_dia_siguiente_del_vencimiento_vigente():  # T11
    m = Membresia.contratar(socio(), plan(), JUEVES)
    assert dominio.inicio_contrato(JUEVES, m) == m.vencimiento + timedelta(days=1)


def test_primera_contratacion_y_renovacion_vencida_empiezan_hoy():  # T12
    assert dominio.inicio_contrato(JUEVES, None) == JUEVES
    vencida = Membresia.contratar(socio(), plan(), JUEVES - timedelta(days=40))
    assert dominio.inicio_contrato(JUEVES, vencida) == JUEVES


def test_rechaza_segunda_renovacion_futura():  # T27
    futura = Membresia.contratar(socio(), plan(), JUEVES + timedelta(days=3))
    with pytest.raises(ReglaNegocioError):
        dominio.inicio_contrato(JUEVES, futura)


def test_semana_siempre_empieza_en_lunes():  # R13
    assert dominio.lunes(JUEVES) == date(2026, 11, 2)
    assert dominio.lunes(date(2026, 11, 8)) == date(2026, 11, 2)
    assert dominio.lunes(date(2026, 11, 9)) == date(2026, 11, 9)


def test_bronce_permite_reingresar_el_mismo_dia_pero_no_un_tercero():  # T15, T16
    m = SimpleNamespace(inicio=date(2026, 11, 1), vencimiento=date(2026, 11, 30), limite_semanal=2)
    dias = {date(2026, 11, 3), JUEVES}
    assert dominio.motivo_rechazo(True, m, False, dias, JUEVES) == ""
    assert dominio.motivo_rechazo(True, m, False, dias, JUEVES + timedelta(days=1)) != ""


def test_plata_y_libre_respetan_sus_limites():  # T18
    tres = {date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)}
    plata = SimpleNamespace(inicio=date(2026, 11, 1), vencimiento=date(2026, 11, 30), limite_semanal=3)
    oro = SimpleNamespace(inicio=date(2026, 11, 1), vencimiento=date(2026, 11, 30), limite_semanal=0)
    assert dominio.motivo_rechazo(True, plata, False, tres, JUEVES) != ""
    assert dominio.motivo_rechazo(True, oro, False, tres, JUEVES) == ""


def test_inactivo_sin_plan_y_visita_abierta_impiden_ingresar():  # R16
    m = SimpleNamespace(inicio=date(2026, 11, 1), vencimiento=date(2026, 11, 30), limite_semanal=0)
    assert dominio.motivo_rechazo(False, m, False, set(), JUEVES) != ""
    assert dominio.motivo_rechazo(True, None, False, set(), JUEVES) != ""
    assert dominio.motivo_rechazo(True, m, True, set(), JUEVES) != ""


def test_salida_posterior_puede_cerrar_visita_con_contrato_vencido():  # T20, T28
    s = socio()
    m = Membresia.contratar(s, plan(duracion=1), JUEVES)
    m.socio_id = s.id
    visita = Asistencia.abrir(s, m, datetime(2026, 11, 5, 23, 0))
    with pytest.raises(ReglaNegocioError):
        visita.registrar_salida(datetime(2026, 11, 5, 22, 0))
    visita.registrar_salida(datetime(2026, 11, 6, 0, 30))
    assert not visita.abierta and visita.socio_abierto_id is None
    with pytest.raises(ReglaNegocioError):
        visita.registrar_salida(datetime(2026, 11, 6, 1, 0))


def test_asistencia_exige_mismo_titular_y_fecha_valida():
    s, otro = socio(1), socio(2)
    m = Membresia.contratar(s, plan(duracion=1), JUEVES)
    m.socio_id = s.id
    with pytest.raises(ReglaNegocioError):
        Asistencia.abrir(otro, m, datetime(2026, 11, 5, 10, 0))
    with pytest.raises(ReglaNegocioError):
        Asistencia.abrir(s, m, datetime(2026, 11, 6, 10, 0))


def test_entrenador_no_cambia_de_clase():  # T05
    entrenador = Entrenador()
    entrenador.actualizar_entrenamiento(Especialidad.FUERZA, "8 a 16")
    entrenador.cambiar_tipo(TipoEmpleado.ENTRENADOR)
    with pytest.raises(ReglaNegocioError):
        entrenador.cambiar_tipo(TipoEmpleado.LIMPIEZA)
    with pytest.raises(ReglaNegocioError):
        Empleado().cambiar_tipo(TipoEmpleado.ENTRENADOR)
    with pytest.raises(ReglaNegocioError):
        entrenador.actualizar_entrenamiento(None, "8 a 16")


def test_numero_de_socio():
    assert dominio.numero_socio(12) == "S000012"
    assert dominio.interpretar_numero_socio("S000012") == 12
    assert dominio.interpretar_numero_socio("Ana") is None
