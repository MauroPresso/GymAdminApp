"""Casos de aceptación contra MySQL real (docs/PRUEBAS_ACEPTACION.md)."""

import threading
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from dominio import Especialidad, MetodoPago, ReglaNegocioError, TipoEmpleado
from modelos import Asistencia, Entrenador, Membresia, Pago, PlanMembresia
from servicios import GymAdmin, PersistenciaError


def contar(gym, clase):
    with gym._sesiones() as s:
        return s.scalar(select(func.count()).select_from(clase))


def nuevo_socio(gym, dni="40123456", nombre="Ana"):
    return gym.crear_socio(nombre, "Prueba", dni, "")


def clave():
    return str(uuid.uuid4())


def test_alta_y_busqueda_por_dni_y_numero(gym):  # T01, T26
    socio_id = nuevo_socio(gym, "40.123.456")
    numero = f"S{socio_id:06d}"
    assert [s.id for s in gym.buscar_socios("40123456")] == [socio_id]
    assert [s.id for s in gym.buscar_socios(numero.lower())] == [socio_id]
    assert [s.id for s in gym.buscar_socios("ana")] == [socio_id]
    assert gym.buscar_socios("inexistente") == []
    assert gym.buscar_socios("", "INACTIVOS") == []


def test_dni_unico_en_toda_la_jerarquia_incluso_tras_la_baja(gym):  # T03
    socio_id = nuevo_socio(gym)
    gym.cambiar_estado_socio(socio_id, False)
    with pytest.raises(ReglaNegocioError):
        nuevo_socio(gym, "40-123-456", "Otro")
    with pytest.raises(ReglaNegocioError):
        gym.crear_personal("Leo", "Prueba", "40123456", "", TipoEmpleado.LIMPIEZA, None, "")
    assert len(gym.buscar_socios()) == 1


def test_edicion_conserva_identidad(gym):  # T04
    socio_id = nuevo_socio(gym)
    gym.editar_socio(socio_id, "Ana", "Gómez", "40123456", "11 5555-5555")
    s = gym.obtener_socio(socio_id)
    assert (s.id, s.apellido, s.telefono) == (socio_id, "Gómez", "11 5555-5555")


def test_personal_y_herencia(gym):  # T05
    gym.crear_personal("Rita", "Recepción", "30111222", "", TipoEmpleado.RECEPCIONISTA, None, "")
    gym.crear_personal("Luis", "Limpieza", "30111223", "", TipoEmpleado.LIMPIEZA, None, "")
    entrenador_id = gym.crear_personal(
        "Tomás", "Entrenador", "30111224", "", TipoEmpleado.ENTRENADOR, Especialidad.FUERZA, "8 a 16"
    )
    with pytest.raises(ReglaNegocioError):
        gym.crear_personal("Sin", "Horario", "30111225", "", TipoEmpleado.ENTRENADOR, Especialidad.CARDIO, "")
    gym.editar_personal(
        entrenador_id, "Tomás", "Entrenador", "30111224", "", TipoEmpleado.ENTRENADOR, Especialidad.CARDIO, "14 a 22"
    )
    entrenadores = gym.listar_personal(TipoEmpleado.ENTRENADOR)
    assert len(entrenadores) == 1 and isinstance(entrenadores[0], Entrenador)
    assert (entrenadores[0].especialidad, entrenadores[0].horario) == (Especialidad.CARDIO, "14 a 22")
    assert len(gym.listar_personal()) == 3
    with pytest.raises(ReglaNegocioError):
        gym.editar_personal(entrenador_id, "T", "E", "30111224", "", TipoEmpleado.LIMPIEZA, None, "")


def test_contratacion_completa_con_precio_del_servidor(gym, planes):  # T06, T07, T08
    socio_id = nuevo_socio(gym)
    pago_id = gym.contratar(socio_id, planes["Plata"], MetodoPago.EFECTIVO, clave())
    pago = gym.comprobante(pago_id)
    assert pago.importe == Decimal("22000.00")
    assert pago.membresia.inicio == date(2026, 11, 2)
    assert pago.membresia.vencimiento == date(2026, 12, 1)
    assert pago.numero_comprobante.startswith("GYM-")
    assert (contar(gym, Membresia), contar(gym, Pago)) == (1, 1)


def test_reversion_completa_si_falla_el_pago(gym, planes, monkeypatch):  # T09, R10
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    # Fuerza un comprobante repetido: el INSERT del pago falla después del de la membresía.
    repetido = gym.comprobante(1).numero_comprobante
    monkeypatch.setattr("servicios.uuid.uuid4", lambda: repetido.removeprefix("GYM-"))
    otro_id = nuevo_socio(gym, "40123457", "Leo")
    with pytest.raises(PersistenciaError):
        gym.contratar(otro_id, planes["Bronce"], MetodoPago.EFECTIVO, "8c4f2f46-6a5f-4a1e-9f55-111111111111")
    assert (contar(gym, Membresia), contar(gym, Pago)) == (1, 1)


def test_reenvio_con_la_misma_clave_no_duplica(gym, planes):  # T10, R11
    socio_id = nuevo_socio(gym)
    token = clave()
    primero = gym.contratar(socio_id, planes["Oro"], MetodoPago.TARJETA, token)
    assert gym.contratar(socio_id, planes["Oro"], MetodoPago.TARJETA, token) == primero
    with pytest.raises(ReglaNegocioError):
        gym.contratar(socio_id, planes["Plata"], MetodoPago.TARJETA, token)
    assert (contar(gym, Membresia), contar(gym, Pago)) == (1, 1)


def test_renovaciones_anticipada_vencida_y_segunda_futura(gym, planes, reloj):  # T11, T12, T27
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    renovacion = gym.comprobante(gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave()))
    assert renovacion.membresia.inicio == date(2026, 12, 2)
    with pytest.raises(ReglaNegocioError):
        gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    reloj.fijar("2027-02-15T09:00")
    nueva = gym.comprobante(gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave()))
    assert nueva.membresia.inicio == date(2027, 2, 15)


def test_contrato_conserva_condiciones_si_cambia_el_plan(gym, planes):  # T14
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    with gym._sesiones() as s, s.begin():
        s.get(PlanMembresia, planes["Bronce"]).actualizar_condiciones(Decimal("99999.00"), 10, 5)
    m = gym.ficha(socio_id).membresias[0]
    assert (m.precio_acordado, m.duracion_dias, m.limite_semanal) == (Decimal("18000.00"), 30, 2)


def test_limite_bronce_reingreso_y_reinicio_semanal(gym, planes, reloj):  # T15, T16, T17
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    for dia in ("2026-11-03T09:00", "2026-11-05T09:00"):
        reloj.fijar(dia)
        gym.ingresar(socio_id)
        reloj.avanzar(hours=1)
        gym.salir(socio_id)
    reloj.fijar("2026-11-05T18:00")
    gym.ingresar(socio_id)  # reingreso el mismo jueves
    reloj.avanzar(hours=1)
    gym.salir(socio_id)
    reloj.fijar("2026-11-06T09:00")
    with pytest.raises(ReglaNegocioError, match="límite"):
        gym.ingresar(socio_id)
    assert contar(gym, Asistencia) == 3
    reloj.fijar("2026-11-09T09:00")
    gym.ingresar(socio_id)


def test_oro_sin_limite_y_visita_abierta(gym, planes, reloj):  # T18, T19
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave())
    for dia in range(2, 7):
        reloj.fijar(f"2026-11-0{dia}T09:00")
        gym.ingresar(socio_id)
        reloj.avanzar(minutes=30)
        gym.salir(socio_id)
    reloj.fijar("2026-11-07T09:00")
    gym.ingresar(socio_id)
    with pytest.raises(ReglaNegocioError, match="visita abierta"):
        gym.ingresar(socio_id)
    assert gym.panel()["abiertas"] == 1


def test_salida_tras_vencimiento_y_dia_limite(gym, planes, reloj):  # T20, T25
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave())
    reloj.fijar("2026-12-01T22:00")  # último día incluido
    gym.ingresar(socio_id)
    reloj.fijar("2026-12-02T00:30")
    gym.salir(socio_id)
    with pytest.raises(ReglaNegocioError, match="vigente"):
        gym.ingresar(socio_id)


def test_salida_sin_ingreso(gym):  # T28
    with pytest.raises(ReglaNegocioError):
        gym.salir(nuevo_socio(gym))


def test_baja_logica_conserva_historial_y_bloquea(gym, planes, reloj):  # T21, R03, R04
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave())
    gym.ingresar(socio_id)
    with pytest.raises(ReglaNegocioError, match="salida"):
        gym.cambiar_estado_socio(socio_id, False)
    reloj.avanzar(hours=1)
    gym.salir(socio_id)
    gym.cambiar_estado_socio(socio_id, False)
    with pytest.raises(ReglaNegocioError):
        gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave())
    with pytest.raises(ReglaNegocioError, match="inactivo"):
        gym.ingresar(socio_id)
    ficha = gym.ficha(socio_id)
    assert (len(ficha.membresias), len(ficha.pagos), len(ficha.asistencias)) == (1, 1, 1)


def test_reinicio_real_recupera_los_datos(gym, planes):  # T23, T24
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Plata"], MetodoPago.TRANSFERENCIA, clave())
    gym.ingresar(socio_id)
    gym.motor.dispose()
    otro = GymAdmin(gym.motor.url, reloj=gym.reloj)
    otro.inicializar(0)
    ficha = otro.ficha(socio_id)
    assert ficha.resumen.visita_abierta and ficha.asistencias[0].membresia.plan.nombre == "Plata"
    assert ficha.pagos[0].importe == Decimal("22000.00")
    otro.motor.dispose()


def test_vencimientos_y_panel(gym, planes, reloj):  # T26
    con_plan = nuevo_socio(gym)
    sin_plan = nuevo_socio(gym, "40123457", "Leo")
    gym.contratar(con_plan, planes["Bronce"], MetodoPago.EFECTIVO, clave())
    assert [r.socio.id for r in gym.vencimientos("SIN_PLAN", 7)] == [sin_plan]
    assert gym.vencimientos("POR_VENCER", 7) == []
    reloj.fijar("2026-11-28T10:00")
    assert [r.socio.id for r in gym.vencimientos("POR_VENCER", 7)] == [con_plan]
    assert gym.panel() == {"activos": 2, "abiertas": 0, "proximos": 1}
    reloj.fijar("2026-12-05T10:00")
    assert [r.socio.id for r in gym.vencimientos("VENCIDAS", 7)] == [con_plan]
    with pytest.raises(ReglaNegocioError):
        gym.vencimientos("POR_VENCER", 0)


def _en_paralelo(funciones):
    barrera = threading.Barrier(len(funciones))
    resultados = [None] * len(funciones)

    def correr(i, f):
        barrera.wait()
        try:
            resultados[i] = f()
        except Exception as ex:  # noqa: BLE001 - se analiza el tipo en la prueba
            resultados[i] = ex

    hilos = [threading.Thread(target=correr, args=(i, f)) for i, f in enumerate(funciones)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return resultados


def test_ingresos_simultaneos_dejan_una_sola_visita(gym, planes):  # T22, R18
    socio_id = nuevo_socio(gym)
    gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave())
    resultados = _en_paralelo([lambda: gym.ingresar(socio_id)] * 4)
    assert sum(isinstance(r, int) for r in resultados) == 1
    assert all(isinstance(r, (int, ReglaNegocioError)) for r in resultados)
    assert contar(gym, Asistencia) == 1


def test_contrataciones_simultaneas_no_superponen_ni_duplican(gym, planes):  # T22, R11
    socio_id = nuevo_socio(gym)
    token = clave()
    mismo = _en_paralelo([lambda: gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, token)] * 4)
    assert len(set(mismo)) == 1 and isinstance(mismo[0], int)
    distintas = _en_paralelo(
        [lambda: gym.contratar(socio_id, planes["Oro"], MetodoPago.EFECTIVO, clave()) for _ in range(3)]
    )
    # Ya hay un período vigente: solo una renovación futura puede registrarse.
    assert sum(isinstance(r, int) for r in distintas) == 1
    with gym._sesiones() as s:
        fechas = s.execute(text("SELECT inicio, vencimiento FROM membresias ORDER BY inicio")).all()
    assert len(fechas) == 2 and fechas[1].inicio > fechas[0].vencimiento


def test_base_detenida_informa_error_sin_datos_sensibles(reloj):  # T32
    caida = GymAdmin("mysql+pymysql://gymadmin:clave_secreta@127.0.0.1:1/gymadmin_test", reloj=reloj)
    with pytest.raises(PersistenciaError) as ex:
        caida.buscar_socios()
    assert "clave_secreta" not in str(ex.value)
