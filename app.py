"""GymAdminApp: aplicación web Flask para administrar un gimnasio.

Rutas del laboratorio cloud:
    /          panel de inicio con el mensaje de bienvenida
    /health    {"status": "healthy"} con HTTP 200
    /hostname  hostname del proceso que atiende la solicitud

En el contenedor la sirve gunicorn en 0.0.0.0:5000 (ver Dockerfile).
Para desarrollo: `python app.py` también escucha en 0.0.0.0:5000.
"""

import logging
import os
import secrets
import socket
import uuid
from decimal import Decimal

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect
from sqlalchemy.engine import URL

from dominio import Especialidad, MetodoPago, ReglaNegocioError, TipoEmpleado
from servicios import GymAdmin, PersistenciaError

log = logging.getLogger("gymadmin")


# ---------------------------------------------------------------- configuración

def url_base_de_datos():
    """Arma la URL de MySQL desde variables de entorno; DATABASE_URL tiene prioridad."""
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    url = URL.create(
        "mysql+pymysql",
        username=os.environ.get("DB_USER", "gymadmin"),
        password=os.environ.get("DB_PASSWORD"),
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        database=os.environ.get("DB_NAME", "gymadmin"),
        query={"charset": "utf8mb4"},
    )
    return url


def opciones_motor():
    """Azure Database for MySQL exige TLS: DB_SSL=true valida el certificado del servidor."""
    if os.environ.get("DB_SSL", "false").lower() in ("1", "true", "si", "sí", "yes"):
        ca = os.environ.get("DB_SSL_CA", "/etc/ssl/certs/ca-certificates.crt")
        return {"connect_args": {"ssl": {"ca": ca}}}
    return {}


def enum_o_none(clase, valor):
    try:
        return clase(valor)
    except ValueError:
        return None


def entero(valor, defecto=None):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def moneda(valor):
    """18000 -> '$ 18.000,00' (formato argentino)."""
    texto = f"{Decimal(valor):,.2f}"
    return "$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------- aplicación

def create_app(servicio=None, espera_base_segundos=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    app.config["WTF_CSRF_TIME_LIMIT"] = None
    app.config["JSON_AS_ASCII"] = False
    CSRFProtect(app)

    if servicio is None:
        servicio = GymAdmin(url_base_de_datos(), **opciones_motor())
    if espera_base_segundos is None:
        espera_base_segundos = int(os.environ.get("DB_ESPERA_SEGUNDOS", "60"))
    servicio.inicializar(espera_base_segundos)
    app.extensions["gymadmin"] = servicio
    gym = servicio

    app.jinja_env.filters["fecha"] = lambda d: d.strftime("%d/%m/%Y") if d else "—"
    app.jinja_env.filters["fecha_hora"] = lambda d: d.strftime("%d/%m/%Y %H:%M") if d else "—"
    app.jinja_env.filters["fecha_hora_seg"] = lambda d: d.strftime("%d/%m/%Y %H:%M:%S") if d else "—"
    app.jinja_env.filters["moneda"] = moneda

    @app.context_processor
    def comunes():
        return {"hoy": gym.hoy()}

    # ------------------------------------------------------------ errores

    @app.errorhandler(ReglaNegocioError)
    def negocio(ex):
        return render_template("error.html", mensaje=str(ex)), 400

    @app.errorhandler(PersistenciaError)
    def persistencia(ex):
        return render_template("error.html", mensaje=str(ex)), 503

    @app.errorhandler(CSRFError)
    def csrf(ex):
        mensaje = "El formulario venció o no es válido. Volvé a abrirlo e intentá de nuevo."
        return render_template("error.html", mensaje=mensaje), 400

    @app.errorhandler(404)
    def no_encontrado(ex):
        return render_template("error.html", mensaje="La página solicitada no existe."), 404

    # ------------------------------------------------------------ rutas del laboratorio

    @app.get("/health")
    def health():
        # Sonda de vida: no consulta la base para no reiniciar el contenedor si MySQL tarda.
        return jsonify(status="healthy"), 200

    @app.get("/hostname")
    def hostname():
        return jsonify(hostname=socket.gethostname())

    # ------------------------------------------------------------ panel, planes, recepción

    @app.get("/")
    def inicio():
        return render_template("inicio.html", panel=gym.panel())

    @app.get("/planes")
    def planes():
        return render_template("planes.html", planes=gym.planes())

    @app.get("/recepcion")
    def recepcion():
        q = request.args.get("q", "")
        return render_template("recepcion.html", q=q, resultados=gym.recepcion(q))

    def _movimiento(operacion, socio_id, exito):
        try:
            operacion(socio_id)
            flash(exito, "exito")
        except (ReglaNegocioError, PersistenciaError) as ex:
            flash(str(ex), "error")
        return redirect(url_for("recepcion", q=request.form.get("q", "")))

    @app.post("/recepcion/<int:socio_id>/ingreso")
    def ingreso(socio_id):
        return _movimiento(gym.ingresar, socio_id, "Ingreso registrado.")

    @app.post("/recepcion/<int:socio_id>/salida")
    def salida(socio_id):
        return _movimiento(gym.salir, socio_id, "Salida registrada.")

    @app.get("/vencimientos")
    def vencimientos():
        estado = request.args.get("estado", "POR_VENCER")
        dias = entero(request.args.get("dias"), 7)
        return render_template(
            "vencimientos.html", estado=estado, dias=dias, resultados=gym.vencimientos(estado, dias)
        )

    # ------------------------------------------------------------ socios

    def _datos_persona():
        return {k: request.form.get(k, "") for k in ("nombre", "apellido", "dni", "telefono")}

    @app.get("/socios")
    def socios():
        q = request.args.get("q", "")
        estado = request.args.get("estado", "TODOS")
        return render_template("socios/lista.html", socios=gym.buscar_socios(q, estado), q=q, estado=estado)

    @app.get("/socios/nuevo")
    def socio_nuevo():
        return render_template("socios/formulario.html", form={}, id=None)

    @app.post("/socios")
    def socio_crear():
        form = _datos_persona()
        try:
            socio_id = gym.crear_socio(**form)
        except (ReglaNegocioError, PersistenciaError) as ex:
            return render_template("socios/formulario.html", form=form, id=None, error=str(ex)), 400
        flash("Socio registrado.", "exito")
        return redirect(url_for("socio_ficha", socio_id=socio_id))

    @app.get("/socios/<int:socio_id>")
    def socio_ficha(socio_id):
        return render_template("socios/ficha.html", ficha=gym.ficha(socio_id))

    @app.get("/socios/<int:socio_id>/editar")
    def socio_editar(socio_id):
        s = gym.obtener_socio(socio_id)
        form = {"nombre": s.nombre, "apellido": s.apellido, "dni": s.dni, "telefono": s.telefono}
        return render_template("socios/formulario.html", form=form, id=socio_id)

    @app.post("/socios/<int:socio_id>")
    def socio_guardar(socio_id):
        form = _datos_persona()
        try:
            gym.editar_socio(socio_id, **form)
        except (ReglaNegocioError, PersistenciaError) as ex:
            return render_template("socios/formulario.html", form=form, id=socio_id, error=str(ex)), 400
        flash("Datos actualizados.", "exito")
        return redirect(url_for("socio_ficha", socio_id=socio_id))

    @app.post("/socios/<int:socio_id>/estado")
    def socio_estado(socio_id):
        activo = request.form.get("activo") == "true"
        try:
            gym.cambiar_estado_socio(socio_id, activo)
            flash("Socio reactivado." if activo else "Baja registrada; se conserva el historial.", "exito")
        except (ReglaNegocioError, PersistenciaError) as ex:
            flash(str(ex), "error")
        return redirect(url_for("socio_ficha", socio_id=socio_id))

    # ------------------------------------------------------------ contratación y comprobante

    def _pantalla_contrato(socio_id, form, error=None, status=200):
        socio = gym.obtener_socio(socio_id)
        bloqueo = None
        try:
            opciones = gym.opciones(socio_id)
        except ReglaNegocioError as ex:
            bloqueo, opciones = str(ex), []
        return (
            render_template(
                "contrato.html", socio=socio, opciones=opciones, bloqueo=bloqueo,
                metodos=list(MetodoPago), form=form, error=error,
            ),
            status,
        )

    @app.get("/socios/<int:socio_id>/contratar")
    def contrato(socio_id):
        return _pantalla_contrato(socio_id, {"clave_operacion": str(uuid.uuid4())})

    @app.post("/socios/<int:socio_id>/contratar")
    def contratar(socio_id):
        form = {
            "plan_id": entero(request.form.get("plan_id")),
            "metodo": request.form.get("metodo", ""),
            "clave_operacion": request.form.get("clave_operacion", ""),
        }
        try:
            if form["plan_id"] is None:
                raise ReglaNegocioError("Seleccione un plan.")
            metodo = enum_o_none(MetodoPago, form["metodo"])
            if metodo is None:
                raise ReglaNegocioError("Seleccione el método de pago.")
            # Solo se reciben plan, método y clave: el importe lo define el servidor (R08).
            pago_id = gym.contratar(socio_id, form["plan_id"], metodo, form["clave_operacion"])
        except (ReglaNegocioError, PersistenciaError) as ex:
            return _pantalla_contrato(socio_id, form, error=str(ex), status=400)
        flash("Operación registrada. Un reenvío conserva el mismo comprobante.", "exito")
        return redirect(url_for("comprobante", pago_id=pago_id))

    @app.get("/pagos/<int:pago_id>")
    def comprobante(pago_id):
        return render_template("comprobante.html", pago=gym.comprobante(pago_id))

    # ------------------------------------------------------------ personal

    def _datos_personal():
        form = _datos_persona()
        form.update({k: request.form.get(k, "") for k in ("tipo", "especialidad", "horario")})
        return form

    def _args_personal(form):
        return (
            form["nombre"], form["apellido"], form["dni"], form["telefono"],
            enum_o_none(TipoEmpleado, form["tipo"]),
            enum_o_none(Especialidad, form["especialidad"]),
            form["horario"],
        )

    def _pantalla_personal(form, empleado_id=None, error=None, status=200):
        return (
            render_template(
                "personal/formulario.html", form=form, id=empleado_id, error=error,
                tipos=list(TipoEmpleado), especialidades=list(Especialidad),
            ),
            status,
        )

    @app.get("/personal")
    def personal():
        tipo = enum_o_none(TipoEmpleado, request.args.get("tipo", ""))
        return render_template(
            "personal/lista.html", personal=gym.listar_personal(tipo), tipo=tipo, tipos=list(TipoEmpleado)
        )

    @app.get("/personal/nuevo")
    def personal_nuevo():
        return _pantalla_personal({})

    @app.post("/personal")
    def personal_crear():
        form = _datos_personal()
        try:
            gym.crear_personal(*_args_personal(form))
        except (ReglaNegocioError, PersistenciaError) as ex:
            return _pantalla_personal(form, error=str(ex), status=400)
        flash("Personal registrado.", "exito")
        return redirect(url_for("personal"))

    @app.get("/personal/<int:empleado_id>/editar")
    def personal_editar(empleado_id):
        e = gym.obtener_personal(empleado_id)
        form = {
            "nombre": e.nombre, "apellido": e.apellido, "dni": e.dni, "telefono": e.telefono,
            "tipo": e.tipo.value,
            "especialidad": e.especialidad.value if e.es_entrenador else "",
            "horario": e.horario if e.es_entrenador else "",
        }
        return _pantalla_personal(form, empleado_id)

    @app.post("/personal/<int:empleado_id>")
    def personal_guardar(empleado_id):
        form = _datos_personal()
        try:
            gym.editar_personal(empleado_id, *_args_personal(form))
        except (ReglaNegocioError, PersistenciaError) as ex:
            return _pantalla_personal(form, empleado_id, error=str(ex), status=400)
        flash("Personal actualizado.", "exito")
        return redirect(url_for("personal"))

    @app.post("/personal/<int:empleado_id>/estado")
    def personal_estado(empleado_id):
        try:
            gym.cambiar_estado_personal(empleado_id, request.form.get("activo") == "true")
            flash("Estado actualizado.", "exito")
        except (ReglaNegocioError, PersistenciaError) as ex:
            flash(str(ex), "error")
        return redirect(url_for("personal"))

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    # 0.0.0.0: acepta conexiones que llegan desde fuera del contenedor.
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
