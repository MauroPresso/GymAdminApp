"""Rutas HTTP con el cliente de pruebas de Flask, sobre la base de pruebas."""

import re

import pytest

from app import create_app


@pytest.fixture
def cliente(gym):
    app = create_app(servicio=gym, espera_base_segundos=0)
    app.config["WTF_CSRF_ENABLED"] = False
    return app.test_client()


def test_rutas_del_laboratorio(cliente):
    inicio = cliente.get("/")
    assert inicio.status_code == 200
    assert "primera aplicación contenerizada" in inicio.get_data(as_text=True)
    health = cliente.get("/health")
    assert health.status_code == 200 and health.get_json() == {"status": "healthy"}
    assert cliente.get("/hostname").get_json()["hostname"]


@pytest.mark.parametrize("ruta", ["/planes", "/socios", "/socios/nuevo", "/personal", "/personal/nuevo",
                                  "/recepcion", "/vencimientos", "/vencimientos?estado=SIN_PLAN&dias=30"])
def test_pantallas_responden(cliente, ruta):
    assert cliente.get(ruta).status_code == 200


def test_recorrido_completo(cliente, planes):  # T29
    alta = cliente.post("/socios", data={"nombre": "Ana", "apellido": "Pérez", "dni": "40.123.456", "telefono": ""})
    assert alta.status_code == 302
    ficha_url = alta.headers["Location"]
    assert "Pérez, Ana" in cliente.get(ficha_url).get_data(as_text=True)
    socio_id = int(ficha_url.rstrip("/").split("/")[-1])

    form = cliente.get(f"/socios/{socio_id}/contratar").get_data(as_text=True)
    token = re.search(r'name="clave_operacion" value="([^"]+)"', form).group(1)
    datos = {"plan_id": planes["Plata"], "metodo": "EFECTIVO", "clave_operacion": token, "importe": "1"}
    pago = cliente.post(f"/socios/{socio_id}/contratar", data=datos)
    assert pago.status_code == 302 and "/pagos/" in pago.headers["Location"]
    comprobante = cliente.get(pago.headers["Location"]).get_data(as_text=True)
    assert "$ 22.000,00" in comprobante  # el importe enviado por el cliente se ignora (T08)
    assert cliente.post(f"/socios/{socio_id}/contratar", data=datos).headers["Location"] == pago.headers["Location"]

    assert cliente.post(f"/recepcion/{socio_id}/ingreso", data={"q": ""}).status_code == 302
    assert "Registrar salida" in cliente.get("/recepcion").get_data(as_text=True)
    assert cliente.post(f"/recepcion/{socio_id}/salida", data={"q": ""}).status_code == 302


def test_errores_de_formulario_se_muestran(cliente):  # T02
    r = cliente.post("/socios", data={"nombre": "", "apellido": "Pérez", "dni": "40123456"})
    assert r.status_code == 400 and "Nombre es obligatorio" in r.get_data(as_text=True)
    assert cliente.get("/socios/999").status_code == 400
    assert cliente.get("/no-existe").status_code == 404


def test_csrf_activo(gym):
    app = create_app(servicio=gym, espera_base_segundos=0)
    r = app.test_client().post("/socios", data={"nombre": "Ana", "apellido": "P", "dni": "40123456"})
    assert r.status_code == 400 and "formulario venció" in r.get_data(as_text=True)
