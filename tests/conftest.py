"""Fixtures comunes. Las pruebas de integración usan MySQL real.

TEST_DATABASE_URL debe apuntar a una base exclusiva cuyo nombre termine en _test:
cada prueba borra y vuelve a crear todas las tablas.
"""

import os
from datetime import datetime, timedelta

import pytest
from sqlalchemy.engine import make_url

from modelos import Base
from servicios import GymAdmin

URL_PRUEBAS = os.environ.get(
    "TEST_DATABASE_URL", "mysql+pymysql://gymadmin:gym_local@127.0.0.1:3306/gymadmin_test?charset=utf8mb4"
)


class Reloj:
    """Reloj controlable (R13): arranca el lunes 2 de noviembre de 2026 a las 10:00."""

    def __init__(self):
        self.actual = datetime(2026, 11, 2, 10, 0)

    def __call__(self):
        return self.actual

    def fijar(self, texto):
        self.actual = datetime.fromisoformat(texto)

    def avanzar(self, **delta):
        self.actual += timedelta(**delta)


@pytest.fixture
def reloj():
    return Reloj()


@pytest.fixture
def gym(reloj):
    if not (make_url(URL_PRUEBAS).database or "").endswith("_test"):
        pytest.fail("Las pruebas requieren una base exclusiva terminada en _test.")
    servicio = GymAdmin(URL_PRUEBAS, reloj=reloj)
    Base.metadata.drop_all(servicio.motor)
    servicio.inicializar(espera_segundos=0)
    yield servicio
    servicio.motor.dispose()


@pytest.fixture
def planes(gym):
    return {p.nombre: p.id for p in gym.planes()}
