# Imagen de GymAdminApp (Python + Flask). La base de datos MySQL corre aparte.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Argentina/Buenos_Aires

WORKDIR /app

# Primero las dependencias: esta capa se reutiliza mientras requirements.txt no cambie.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py dominio.py modelos.py servicios.py ./
COPY templates ./templates
COPY static ./static

# No correr como root dentro del contenedor.
RUN useradd --system --create-home --uid 10001 gym
USER gym

EXPOSE 5000

# gunicorn escucha en 0.0.0.0:5000 para aceptar conexiones desde fuera del contenedor.
# Un proceso con 4 hilos alcanza para el laboratorio. --timeout 120 deja tiempo para
# esperar a MySQL al arrancar (DB_ESPERA_SEGUNDOS, 60 s por defecto).
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", \
     "--timeout", "120", "--access-logfile", "-", "app:create_app()"]
