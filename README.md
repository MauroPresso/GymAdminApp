# Mi primera aplicación Cloud: GymAdminApp

Laboratorio **Training Cloud Engineer / CloudOps**: Docker local + Azure.
Autor: Mauro Presso.

## 1. Introducción y objetivo

Objetivo del laboratorio: empaquetar una aplicación web en una imagen Docker, validarla en un entorno local y desplegar **la misma imagen** en Azure Container Apps a través de Azure Container Registry.

La aplicación es **GymAdminApp**, un sistema de gestión de gimnasios (socios, personal, planes, membresías con pago, control de accesos, vencimientos y comprobantes), reescrito de Java/Spring Boot a **Python 3.13 + Flask 3.1** para alinearlo con el stack del enunciado. La persistencia es **MySQL 8** mediante **SQLAlchemy 2.1**.

| Requisito del enunciado | Implementación |
|---|---|
| `/` muestra una bienvenida e indica que es una app contenerizada | Vista `inicio` (`templates/inicio.html`) con el mensaje de bienvenida y el panel de indicadores |
| `/health` devuelve `{"status":"healthy"}` con HTTP 200 | Handler `health()` en `app.py`. Sonda de *liveness*: no consulta la base, para que una indisponibilidad transitoria de MySQL no provoque reinicios del contenedor |
| `/hostname` devuelve el hostname del proceso | Handler `hostname()` en `app.py`: `socket.gethostname()` → `{"hostname": "..."}`. En Docker es el ID corto del contenedor; en Container Apps, el nombre de la réplica |
| Puerto 5000, accesible desde fuera del contenedor | gunicorn con `--bind 0.0.0.0:5000` (`CMD` del `Dockerfile`) |

## 2. Arquitectura

```text
ENTORNO LOCAL                         (red bridge "gymnet")
  código ──docker build──► imagen mi-primera-app:v1 ──docker run──► contenedor mi-app ──► contenedor mi-mysql
                                                                         ▲   (puerto 5000)       (MySQL 8.4, 3306 interno)
                                                 navegador ── http://localhost:5000

ENTORNO AZURE                         (Resource Group rg-mi-primera-app)
  imagen local ──docker push──► Azure Container Registry (ACR)
                                        │  pull con Managed Identity (rol AcrPull)
                                        ▼
                  Container Apps Environment ──► Container App mi-primera-app (0..1 réplicas)
                                                     │  ingress externo HTTPS → targetPort 5000
                                                     │  TLS (verificación de certificado)
                                                     ▼
                                    Azure Database for MySQL (Flexible Server)
                  Log Analytics ◄── logs de consola y de sistema
  navegador ── https://<fqdn>.azurecontainerapps.io
```

| Componente | Local | Azure |
|---|---|---|
| Cómputo | Contenedor `mi-app` (gunicorn, 1 worker `gthread`, 4 hilos) | Container App, 0,5 vCPU / 1 GiB, 0..1 réplicas |
| Exposición | `-p 5000:5000` (host → contenedor) | Ingress externo, TLS terminado por la plataforma |
| Base de datos | Contenedor `mi-mysql` (MySQL 8.4), sin puertos publicados | Azure Database for MySQL Flexible Server (B1ms), TLS obligatorio |
| Resolución del host de la base | DNS de la red bridge: `DB_HOST=mi-mysql` | FQDN del servidor: `<servidor>.mysql.database.azure.com` |
| Credenciales | Variables de entorno al ejecutar `docker run` | Secretos de Container Apps referenciados con `secretref:` |
| Imagen | Build local | ACR (SKU Basic, usuario administrador deshabilitado) |

La aplicación es *stateless*: todo el estado reside en MySQL. Las réplicas pueden recrearse o escalar a cero sin pérdida de datos.

## 3. Componentes de la aplicación

### 3.1 Estructura del repositorio

```text
GymAdminApp/
├── app.py               # Factory create_app(): configuración, rutas y manejo de errores
├── dominio.py           # Reglas de negocio puras (sin dependencias de base de datos)
├── modelos.py           # Modelo de datos SQLAlchemy (herencia joined-table)
├── servicios.py         # Casos de uso transaccionales y control de concurrencia
├── templates/           # Vistas Jinja2
├── static/css/          # Bootstrap 5.3.8 servido localmente y estilos propios
├── requirements.txt     # Dependencias de ejecución con versión fija
├── requirements-dev.txt # Dependencias de desarrollo (pytest)
├── Dockerfile           # Imagen de ejecución
├── .dockerignore        # Exclusiones del contexto de build
├── docker-compose.yml   # Alternativa: app + MySQL con health check
├── tests/               # 61 pruebas: unitarias, integración contra MySQL y rutas HTTP
├── docs/                # Especificación funcional (R01–R18) y casos de aceptación
├── evidencias/          # Capturas del laboratorio
├── .claude/skills/      # Automatizaciones para Claude Code: probar-local, desplegar-azure, limpiar-azure
├── .github/workflows/   # CI: pruebas contra MySQL 8.4 y docker build
└── README.md
```

| Módulo | Responsabilidad |
|---|---|
| `app.py` | `create_app()` construye la aplicación Flask: lee la configuración de variables de entorno, habilita CSRF (Flask-WTF), registra rutas y mapea excepciones a respuestas HTTP (`ReglaNegocioError` → 400, `PersistenciaError` → 503, `CSRFError` → 400, 404). |
| `dominio.py` | Validaciones (DNI de 7 a 9 dígitos normalizado, importes `Decimal` con dos decimales), cálculo de vencimiento inclusivo (`inicio + D − 1`), semana lunes–domingo, regla de límite semanal y de renovación. Funciones puras, testeables en aislamiento. |
| `modelos.py` | Mapeo ORM. Jerarquía `Persona → Socio / Empleado → Entrenador` con herencia *joined-table* y discriminador `clase`; `Entrenador` con `polymorphic_load="inline"`. |
| `servicios.py` | Fachada `GymAdmin`. Cada caso de uso se ejecuta en una unidad de trabajo (`session.begin()`) que confirma o revierte por completo. Las escrituras bloquean la fila del socio con `SELECT … FOR UPDATE`. |
| `Dockerfile` | Imagen basada en `python:3.13-slim`, capa de dependencias separada del código, usuario no root y gunicorn en `0.0.0.0:5000` (ver 4.1). |
| `.dockerignore` | Excluye `.git`, `.github`, `tests`, `docs`, `evidencias`, `*.md`, `.env` y entornos virtuales del contexto de build. |

### 3.2 Stack y versiones

| Componente | Versión | Rol |
|---|---|---|
| Python | 3.13 (`python:3.13-slim`) | Runtime |
| Flask | 3.1.3 | Framework web |
| Flask-WTF | 1.3.0 | Protección CSRF de formularios |
| SQLAlchemy | 2.1.9 | ORM y gestión de transacciones |
| PyMySQL[rsa] | 1.2.4 | Driver MySQL. El extra `rsa` incorpora `cryptography`, requerido por `caching_sha2_password` (método de autenticación por defecto de MySQL 8) |
| gunicorn | 27.0.1 | Servidor WSGI de producción |
| tzdata | 2026.6 | Base de zonas horarias para `zoneinfo` (`America/Argentina/Buenos_Aires`) |
| MySQL | 8.4 (local, CI) / 8.0.21 (Azure Flexible Server) | Base de datos |
| pytest | 9.1.1 | Pruebas (solo desarrollo) |

Las versiones están fijadas en `requirements.txt` para garantizar builds reproducibles.

### 3.3 Modelo de datos

Tablas creadas con `Base.metadata.create_all()` al arrancar, en `utf8mb4` / `utf8mb4_unicode_ci`:

| Tabla | Columnas principales | Restricciones |
|---|---|---|
| `personas` | `id`, `clase`, `nombre`, `apellido`, `dni`, `telefono` | PK `id` (AUTO_INCREMENT); `dni` UNIQUE |
| `socios` | `id`, `fecha_inscripcion`, `activo` | PK/FK `id` → `personas.id` |
| `empleados` | `id`, `tipo`, `activo` | PK/FK `id` → `personas.id` |
| `entrenadores` | `id`, `especialidad`, `horario` | PK/FK `id` → `empleados.id` |
| `planes` | `id`, `nombre`, `precio DECIMAL(10,2)`, `duracion_dias`, `limite_semanal`, `activo` | `nombre` UNIQUE |
| `membresias` | `id`, `socio_id`, `plan_id`, `inicio`, `vencimiento`, `precio_acordado DECIMAL(10,2)`, `duracion_dias`, `limite_semanal` | FK a `socios` y `planes`; índice en `socio_id` |
| `pagos` | `id`, `membresia_id`, `fecha_hora`, `importe DECIMAL(10,2)`, `metodo`, `numero_comprobante`, `clave_operacion` | `membresia_id`, `numero_comprobante` y `clave_operacion` UNIQUE |
| `asistencias` | `id`, `socio_id`, `membresia_id`, `ingreso`, `salida`, `socio_abierto_id` | `socio_abierto_id` UNIQUE y NULL al cerrar la visita |

Las membresías copian precio, duración y límite semanal del plan al momento de contratar, de modo que cambios posteriores en el catálogo no alteran contratos vigentes. Las fechas y horas se almacenan en hora local del gimnasio (`America/Argentina/Buenos_Aires`).

### 3.4 Integridad y concurrencia

| Garantía | Mecanismo |
|---|---|
| Atomicidad de contratación (R10) | Membresía y pago se insertan en la misma transacción; cualquier `SQLAlchemyError` revierte ambos y se traduce a HTTP 503 sin detalles internos |
| Idempotencia de contratación (R11) | Cada formulario incluye un UUID (`clave_operacion`) con índice UNIQUE. Un reenvío con la misma clave devuelve el pago existente; con datos distintos, se rechaza |
| Serialización por socio (R18) | Aislamiento `READ COMMITTED` y `SELECT … FOR UPDATE` sobre la fila del socio al inicio de cada escritura. La segunda transacción concurrente espera y luego observa lo confirmado por la primera |
| Una sola visita abierta por socio | `socio_abierto_id` UNIQUE: contiene el ID del socio mientras la visita está abierta y pasa a NULL al registrar la salida (MySQL admite múltiples NULL en un índice UNIQUE) |
| Unicidad de DNI en toda la jerarquía (R01) | Validación previa en el servicio y restricción UNIQUE en `personas.dni` como respaldo |
| Precio definido por el servidor (R08) | El formulario solo envía plan, método de pago y clave; el importe se toma del plan |

### 3.5 Arranque, configuración y seguridad

**Secuencia de arranque.** `create_app()` invoca `GymAdmin.inicializar()`, que reintenta `create_all()` cada 3 segundos hasta `DB_ESPERA_SEGUNDOS` y luego inserta los planes iniciales (Bronce, Plata, Oro) si no existen. Si la base no responde dentro del plazo, el proceso termina con error y el orquestador lo reinicia. Los intentos fallidos se registran con el mensaje del driver, que nunca incluye la contraseña.

**Motor de base de datos.** `isolation_level="READ COMMITTED"`, `pool_pre_ping=True` (descarta conexiones caídas) y `pool_recycle=1800`. Las sesiones usan `expire_on_commit=False` para que las vistas lean objetos ya cargados sin consultas adicionales.

**Variables de entorno:**

| Variable | Valor por defecto | Uso |
|---|---|---|
| `DB_HOST` | `localhost` | Host de MySQL |
| `DB_PORT` | `3306` | Puerto de MySQL |
| `DB_NAME` | `gymadmin` | Base de datos |
| `DB_USER` | `gymadmin` | Usuario |
| `DB_PASSWORD` | — | Contraseña. No se versiona ni se incorpora a la imagen |
| `DB_SSL` | `false` | `true` habilita TLS con verificación de certificado y de nombre de host (obligatorio en Azure) |
| `DB_SSL_CA` | `/etc/ssl/certs/ca-certificates.crt` | Bundle de CA usado cuando `DB_SSL=true` |
| `SECRET_KEY` | aleatoria por proceso | Firma de la sesión y de los tokens CSRF. Debe fijarse cuando hay más de un proceso o réplica |
| `DB_ESPERA_SEGUNDOS` | `60` | Tiempo máximo de espera a MySQL durante el arranque |
| `DATABASE_URL` | — | Sobrescribe la URL completa de SQLAlchemy (usada en pruebas) |

La URL de conexión se construye con `sqlalchemy.engine.URL.create()`, que escapa correctamente caracteres especiales de la contraseña.

**Seguridad.**
- CSRF habilitado en todos los formularios `POST` (Flask-WTF).
- El proceso corre como usuario no privilegiado `gym` (uid 10001).
- Credenciales solo por variables de entorno o secretos de la plataforma; `docker-compose.yml` exige `DB_PASSWORD` y `MYSQL_ROOT_PASSWORD` desde un `.env` excluido por `.gitignore`.
- En Azure, conexión a MySQL con TLS y verificación de certificado contra el bundle de CA del sistema.

### 3.6 Escucha en 0.0.0.0

Cada contenedor tiene su propio *network namespace*, con interfaces y loopback propios. El tráfico publicado con `-p 5000:5000`, o el reenviado por el ingress de Azure, llega por la interfaz `eth0` del contenedor, no por su `127.0.0.1`. Un proceso ligado a `127.0.0.1` rechaza esas conexiones; ligado a `0.0.0.0` (`INADDR_ANY`), acepta en todas las interfaces. Fuera de contenedores, `python app.py` también escucha en `0.0.0.0:5000`.

## 4. Docker local

### 4.1 Imagen

| Decisión | Detalle |
|---|---|
| Imagen base | `python:3.13-slim` (Debian slim con `ca-certificates`) |
| Caché de capas | `COPY requirements.txt` + `pip install` antes de copiar el código: los cambios en `.py` no invalidan la capa de dependencias |
| Contenido mínimo | Solo `app.py`, `dominio.py`, `modelos.py`, `servicios.py`, `templates/` y `static/` |
| Usuario | `useradd --system --create-home --uid 10001 gym`. El home es necesario: gunicorn 27 crea su socket de control en `~/.gunicorn/gunicorn.ctl` |
| Variables | `PYTHONUNBUFFERED=1` (logs sin buffer hacia stdout), `PIP_NO_CACHE_DIR=1`, `TZ=America/Argentina/Buenos_Aires` |
| Proceso | `gunicorn --bind 0.0.0.0:5000 --workers 1 --threads 4 --timeout 120 --access-logfile - "app:create_app()"`. El `timeout` de 120 s cubre la espera inicial a MySQL |
| Tamaño | 254 MB en disco, 59,8 MB de contenido |

### 4.2 Procedimiento

Comandos para PowerShell desde la raíz del repositorio. Requisito único: Docker Desktop (o Docker Engine).

```powershell
# 1. Construir la imagen
docker build -t mi-primera-app:v1 .

# 2. Verificar la imagen: nombre, tag, ID y tamaño  -> evidencias/01-imagen-docker.png
docker images mi-primera-app

# Contraseña local de MySQL: solo en la sesión actual de PowerShell
$DB_PASSWORD = Read-Host "Contraseña local para MySQL"

# MySQL en su propio contenedor, en una red bridge compartida con la app
docker network create gymnet
docker run -d --name mi-mysql --network gymnet `
  -e MYSQL_RANDOM_ROOT_PASSWORD=yes -e MYSQL_DATABASE=gymadmin `
  -e MYSQL_USER=gymadmin -e MYSQL_PASSWORD=$DB_PASSWORD `
  --health-cmd "mysqladmin ping -h 127.0.0.1 --silent" --health-interval 5s --health-retries 40 `
  -v gym-mysql-data:/var/lib/mysql mysql:8.4

# Esperar a que MySQL acepte conexiones TCP (primera inicialización: 30 a 60 s)
do { Start-Sleep 3; $estado = docker inspect -f "{{.State.Health.Status}}" mi-mysql; $estado } until ($estado -eq "healthy")

# 3. Ejecutar la app publicando el puerto 5000
docker run -d --name mi-app --network gymnet -p 5000:5000 `
  -e DB_HOST=mi-mysql -e DB_USER=gymadmin -e DB_PASSWORD=$DB_PASSWORD `
  mi-primera-app:v1

# 4-5. Estado y logs  -> evidencias/02-contenedor-local.png
docker ps
docker logs mi-app        # gunicorn escuchando en 0.0.0.0:5000, sin errores

# Probar las tres rutas  -> evidencias/03-app-local.png
curl.exe http://localhost:5000/health
curl.exe http://localhost:5000/hostname
Start-Process http://localhost:5000

# 6. Detener y eliminar los contenedores (la imagen y el volumen se conservan)
docker stop mi-app mi-mysql
docker rm mi-app mi-mysql
```

Limpieza completa del entorno local: `docker volume rm gym-mysql-data` y `docker network rm gymnet`.

Alternativa declarativa: definir `DB_PASSWORD` y `MYSQL_ROOT_PASSWORD` en un `.env` (no versionado) y ejecutar `docker compose up -d --build`. El servicio `app` depende de `mysql` con `condition: service_healthy`.

**Health check de MySQL.** Durante la primera inicialización, la imagen oficial de MySQL levanta un servidor temporal con `--skip-networking`. Un `mysqladmin ping` por socket Unix respondería con éxito contra ese servidor temporal; con `-h 127.0.0.1` el chequeo usa TCP y solo pasa a `healthy` cuando el servidor definitivo acepta conexiones de red.

| Repositorio | Tag | ID | Tamaño |
|---|---|---|---|
| mi-primera-app | v1 | `d34990d49ef0` | 254 MB |

> **Arquitectura de la imagen:** en hosts ARM (Apple Silicon), construir con `docker build --platform linux/amd64 -t mi-primera-app:v1 .`. Container Apps ejecuta imágenes `linux/amd64`; una imagen ARM falla con `exec format error`.

## 5. Azure: publicación de la imagen en ACR

Requisitos: Azure CLI y una suscripción de laboratorio. Los nombres del ACR y del servidor MySQL son únicos a nivel global; si alguno no está disponible, se debe elegir otro.

```powershell
# Variables del laboratorio
$RG       = "rg-mi-primera-app"
$LOCATION = "brazilsouth"            # o la región indicada por el instructor
$ACR      = "acrgymadminmp01"        # 5-50 caracteres, minúsculas y números
$MYSQL    = "mysql-gymadmin-mp01"
$ENVNAME  = "cae-mi-primera-app"
$APP      = "mi-primera-app"
$IDNAME   = "id-mi-primera-app"

# 7. Iniciar sesión y verificar la suscripción
az login
az account show --query "{suscripcion:name, id:id, usuario:user.name}" -o table
# si no es la de laboratorio:  az account set --subscription "<id>"

# Preparación (una vez por suscripción)
az extension add --name containerapp --upgrade
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
az provider register --namespace Microsoft.ContainerRegistry
az provider register --namespace Microsoft.DBforMySQL

# 8. Resource Group y su región
az group create --name $RG --location $LOCATION
az group show --name $RG --query "{nombre:name, region:location}" -o table

# 9. Container Registry Basic, sin usuario administrador
az acr check-name --name $ACR
az acr create --resource-group $RG --name $ACR --sku Basic --admin-enabled false
$LOGIN_SERVER = az acr show --name $ACR --query loginServer -o tsv

# 10. Autenticar Docker contra el ACR (token de Entra ID de la sesión de az, sin contraseñas)
az acr login --name $ACR

# 11. Etiquetar con el nombre completo del registry y publicar
docker tag mi-primera-app:v1 "$LOGIN_SERVER/mi-primera-app:v1"
docker push "$LOGIN_SERVER/mi-primera-app:v1"

# 12. Verificar repositorio y tag  -> evidencias/04-repositorio-acr.png
az acr repository list --name $ACR -o table
az acr repository show-tags --name $ACR --repository mi-primera-app -o table
```

## 6. Azure: base de datos MySQL

Servicio: **Azure Database for MySQL – Flexible Server**, tier Burstable `Standard_B1ms`, 20 GiB. **Se factura por hora mientras exista**, con independencia de las réplicas de la app.

```powershell
# Contraseña aleatoria: solo en la sesión actual de PowerShell, nunca en un archivo
$DB_ADMIN    = "gymadmin"
$DB_PASSWORD = (-join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })) + "Aa1"
$SECRET_KEY  = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")

# Servidor MySQL. --public-access 0.0.0.0 crea una regla de firewall que permite
# conexiones desde servicios de Azure (incluida la Container App).
az mysql flexible-server create `
  --resource-group $RG --name $MYSQL --location $LOCATION `
  --tier Burstable --sku-name Standard_B1ms --storage-size 20 --version 8.0.21 `
  --admin-user $DB_ADMIN --admin-password $DB_PASSWORD `
  --public-access 0.0.0.0 --yes

# Base de datos de la app
az mysql flexible-server db create --resource-group $RG --server-name $MYSQL `
  --database-name gymadmin --charset utf8mb4 --collation utf8mb4_unicode_ci

$DB_HOST = az mysql flexible-server show -g $RG -n $MYSQL --query fullyQualifiedDomainName -o tsv
```

> Disponibilidad del SKU por región: `az mysql flexible-server list-skus --location $LOCATION -o table`.
>
> **Superficie de red:** la regla `0.0.0.0` habilita conexiones desde cualquier recurso alojado en Azure, no solo desde esta app. El acceso sigue requiriendo credenciales y TLS (`require_secure_transport=ON` por defecto). En producción corresponde integración con VNet o acceso privado.

## 7. Azure: despliegue en Container Apps

### 7.1 Autenticación con el registry: Managed Identity + AcrPull

No se usan credenciales del ACR. Se crea una **identidad administrada asignada por el usuario** y se le otorga el rol **AcrPull** sobre el registry **antes** de crear la app: una identidad asignada por el sistema solo existe después de crear la Container App, por lo que la primera revisión fallaría el *pull*. La asignación de roles requiere **Owner** o **User Access Administrator** sobre la suscripción o el ACR; sin ese permiso, se debe solicitar la asignación o el método de autenticación aprobado por el instructor.

### 7.2 Credenciales de la base: secretos de Container Apps

`DB_PASSWORD` y `SECRET_KEY` se almacenan como **secretos** de la Container App y se exponen al contenedor como variables de entorno mediante `secretref:`. No figuran en el código, en la imagen ni en la salida de `az containerapp show`.

```powershell
# Identidad administrada con rol AcrPull sobre el ACR
az identity create --resource-group $RG --name $IDNAME --location $LOCATION
$IDENTITY_ID  = az identity show -g $RG -n $IDNAME --query id -o tsv
$PRINCIPAL_ID = az identity show -g $RG -n $IDNAME --query principalId -o tsv
$ACR_ID       = az acr show --name $ACR --query id -o tsv
az role assignment create --assignee-object-id $PRINCIPAL_ID --assignee-principal-type ServicePrincipal --role AcrPull --scope $ACR_ID
# Esperar 1 o 2 minutos a que el rol se propague

# 13. Entorno de Container Apps (crea también un workspace de Log Analytics)
az containerapp env create --name $ENVNAME --resource-group $RG --location $LOCATION

# 14-16. Container App: imagen del ACR, puerto 5000, ingress externo, 0..1 réplicas
az containerapp create `
  --name $APP --resource-group $RG --environment $ENVNAME `
  --image "$LOGIN_SERVER/mi-primera-app:v1" `
  --registry-server $LOGIN_SERVER `
  --user-assigned $IDENTITY_ID --registry-identity $IDENTITY_ID `
  --target-port 5000 --ingress external `
  --min-replicas 0 --max-replicas 1 `
  --cpu 0.5 --memory 1.0Gi `
  --secrets "db-password=$DB_PASSWORD" "secret-key=$SECRET_KEY" `
  --env-vars DB_HOST=$DB_HOST DB_USER=$DB_ADMIN DB_NAME=gymadmin DB_SSL=true `
             DB_PASSWORD=secretref:db-password SECRET_KEY=secretref:secret-key

# Verificar configuración  -> evidencias/05-container-app.png
az containerapp show -n $APP -g $RG --query "{estado:properties.runningStatus, puerto:properties.configuration.ingress.targetPort, externo:properties.configuration.ingress.external, min:properties.template.scale.minReplicas, max:properties.template.scale.maxReplicas}" -o table

# 17. FQDN y pruebas  -> evidencias/06-app-azure.png
$FQDN = az containerapp show -n $APP -g $RG --query properties.configuration.ingress.fqdn -o tsv
curl.exe "https://$FQDN/health"
curl.exe "https://$FQDN/hostname"
Start-Process "https://$FQDN/"

# 18. Logs
az containerapp logs show -n $APP -g $RG --tail 50                 # consola: arranque, access log, excepciones
az containerapp logs show -n $APP -g $RG --type system --tail 50   # plataforma: pull de imagen, arranque, escalado
az containerapp replica list -n $APP -g $RG -o table
```

> **Arranque en frío:** con `--min-replicas 0`, la primera solicitud tras un período sin tráfico provoca la creación de una réplica, que además establece la conexión con MySQL. Esa respuesta incurre en latencia adicional; las siguientes no. El estado no se pierde porque reside en MySQL.
>
> **Exposición pública:** GymAdminApp no implementa autenticación de usuarios. Mientras el ingress sea externo, cualquier cliente con la URL puede operar la aplicación. Usar solo datos ficticios y eliminar el Resource Group al finalizar. Para restringir el acceso por IP de origen:
> `az containerapp ingress access-restriction set -n $APP -g $RG --rule-name solo-mi-ip --ip-address <TU_IP>/32 --action Allow`

### 7.3 Recursos de Azure

| Recurso | Nombre | Función |
|---|---|---|
| Resource Group | `rg-mi-primera-app` | Contenedor lógico y unidad de ciclo de vida de todos los recursos del laboratorio |
| Container Registry (Basic) | `acrgymadminmp01` | Registro privado de imágenes; repositorio `mi-primera-app`, tag `v1` |
| Managed Identity (asignada por el usuario) | `id-mi-primera-app` | Principal de seguridad de la app; con AcrPull obtiene tokens para el *pull* de la imagen |
| Azure Database for MySQL Flexible Server (B1ms) | `mysql-gymadmin-mp01` | Base de datos administrada con TLS obligatorio |
| Container Apps Environment | `cae-mi-primera-app` | Límite de red y de logging compartido por las Container Apps |
| Log Analytics workspace | (generado automáticamente) | Destino de los logs de consola y de sistema |
| Container App | `mi-primera-app` | Ejecuta el contenedor, expone el ingress HTTPS y escala entre 0 y 1 réplicas |

## 8. Pruebas y resultados

### 8.1 Pruebas automatizadas

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = "mysql+pymysql://gymadmin:<clave>@127.0.0.1:3306/gymadmin_test?charset=utf8mb4"
.venv\Scripts\pytest -q
```

El nombre de la base de pruebas **debe terminar en `_test`**: cada prueba ejecuta `drop_all()` y `create_all()`. Las 61 pruebas se agrupan en:

| Archivo | Alcance |
|---|---|
| `tests/test_dominio.py` | Reglas puras: normalización de DNI, importes, vencimiento inclusivo, inicio de renovación, semana lunes–domingo, límites semanales, herencia de personal |
| `tests/test_integracion.py` | Casos de aceptación contra MySQL real: alta y búsqueda, unicidad de DNI, contratación con reversión ante fallo del pago, idempotencia, renovaciones, límites semanales con reloj controlado, visitas abiertas, baja lógica, persistencia tras reinicio del motor, ingresos y contrataciones concurrentes con hilos, base caída sin exposición de credenciales |
| `tests/test_web.py` | Rutas HTTP con el cliente de pruebas de Flask: rutas del laboratorio, recorrido completo, errores de formulario y rechazo por CSRF |

**Integración continua** (`.github/workflows/pruebas.yml`): en cada push a `main` y en cada pull request, levanta un *service container* `mysql:8.4` con health check, instala `requirements-dev.txt`, ejecuta `pytest -q` y construye la imagen con `docker build`.

### 8.2 Pruebas del laboratorio

| # | Prueba | Esperado | Obtenido | Evidencia |
|---|---|---|---|---|
| 1 | `docker images mi-primera-app` | Imagen `v1` listada | ✅ `mi-primera-app:v1`, ID `d34990d49ef0`, 254 MB | 01-imagen-docker.png |
| 2 | `docker ps` / `docker logs mi-app` | `mi-app` y `mi-mysql` en estado `Up`; gunicorn escuchando en 5000 | ✅ Ambos `Up`, `0.0.0.0:5000->5000/tcp`; gunicorn en `0.0.0.0:5000` | 02-contenedor-local.png |
| 3 | `http://localhost:5000/` | Panel con el aviso de bienvenida | ✅ HTTP 200 con el aviso de bienvenida | 03-app-local.png |
| 4 | `http://localhost:5000/health` | `{"status":"healthy"}`, HTTP 200 | ✅ `{"status":"healthy"}`, HTTP 200 | 03-app-local.png |
| 5 | `http://localhost:5000/hostname` | ID corto del contenedor (igual al de `docker ps`) | ✅ `de1e8d952246`, igual al CONTAINER ID de `mi-app` | 03-app-local.png |
| 6 | Alta de un socio vía HTTP, `docker restart mi-app`, consulta | El socio persiste (estado en MySQL) | ✅ El socio de prueba sigue registrado después de `docker restart mi-app` | — |
| 7 | `az acr repository show-tags` | Tag `v1` en `mi-primera-app` | Pendiente (Azure) | 04-repositorio-acr.png |
| 8 | `az containerapp show` | Puerto 5000, ingress externo, réplicas 0..1 | Pendiente (Azure) | 05-container-app.png |
| 9 | `https://<fqdn>/`, `/health`, `/hostname` | Bienvenida, `healthy`, nombre de la réplica | Pendiente (Azure) | 06-app-azure.png |

Verificación del código de estado en PowerShell: `(Invoke-WebRequest http://localhost:5000/health).StatusCode` → `200`.

## 9. Problemas encontrados, diagnóstico y solución

### 9.1 Problemas encontrados en la parte local

| Síntoma | Diagnóstico | Solución |
|---|---|---|
| `docker logs mi-app` mostraba `Control server error: [Errno 13] Permission denied: '/home/gym'` | gunicorn 27 crea un socket de control en el home del usuario; `useradd --system` no crea el directorio home | `useradd --system --create-home --uid 10001 gym` en el `Dockerfile` y rebuild. El socket quedó en `/home/gym/.gunicorn/gunicorn.ctl` |
| Tres líneas `La base todavía no responde ... Connection refused` al arrancar | La app iniciaba antes de que MySQL completara su inicialización. Los reintentos de la app resolvían la conexión, pero generaban ruido en los logs | Health check en el contenedor de MySQL (`mysqladmin ping -h 127.0.0.1`) y arranque de la app condicionado al estado `healthy`. Los reintentos de la app se mantienen como resguardo |
| Tras corregir el `Dockerfile`, `/hostname` seguía devolviendo el ID del contenedor anterior | Un contenedor queda asociado al ID de imagen con que fue creado; reconstruir la imagen no modifica contenedores existentes | Recrear los contenedores después de cada build (`docker rm -f mi-app mi-mysql` y `docker run`) y validar el hostname contra el CONTAINER ID de `docker ps` antes de capturar evidencias |

### 9.2 Otros problemas posibles

| Síntoma | Diagnóstico | Solución |
|---|---|---|
| `docker logs mi-app` repite "La base todavía no responde" | MySQL en inicialización, `DB_HOST` incorrecto o contenedores en redes distintas | Verificar que ambos contenedores estén en `gymnet` y que `DB_HOST=mi-mysql` |
| "Access denied for user 'gymadmin'" | Contraseña distinta entre `mi-mysql` y `mi-app` | Usar la misma `$DB_PASSWORD`. Si el volumen se inicializó con otra clave, eliminarlo con `docker volume rm gym-mysql-data` |
| `port is already allocated` | Otro proceso o contenedor ocupa el puerto 5000 del host | `docker ps -a` y eliminar el contenedor previo, o publicar `-p 5001:5000` |
| Revisión de Container Apps en `Failed` con `unauthorized` | La identidad no tiene AcrPull o el rol aún no se propagó | `az role assignment list --assignee $PRINCIPAL_ID --all -o table`; esperar y crear una revisión nueva con `az containerapp update -n $APP -g $RG --image "$LOGIN_SERVER/mi-primera-app:v1"` |
| Logs de Azure con "certificate verify failed" o "Connections using insecure transport are prohibited" | Conexión sin TLS o con un host que no coincide con el certificado | Verificar `DB_SSL=true` y que `DB_HOST` sea el FQDN completo del servidor |
| Logs de Azure con "Can't connect to MySQL server" | Regla de firewall ausente | `az mysql flexible-server firewall-rule list -g $RG -n $MYSQL -o table` debe incluir la regla `0.0.0.0` |
| `exec format error` | Imagen construida para ARM | Rebuild con `--platform linux/amd64` y nuevo push |
| "El formulario venció o no es válido" | Token CSRF firmado con una `SECRET_KEY` distinta (reinicio sin clave fija o varias réplicas) | Recargar el formulario. Fijar `SECRET_KEY` como secreto en Azure |

## 10. Limpieza

```powershell
az group delete --name $RG --yes --no-wait
az group exists --name $RG          # repetir hasta que devuelva false
docker logout $LOGIN_SERVER
Remove-Variable DB_PASSWORD, SECRET_KEY
```

Verificar en Azure Portal → *Resource groups* que `rg-mi-primera-app` ya no figura y conservar esa captura como evidencia. La eliminación del Resource Group borra el servidor MySQL y su contraseña, los secretos de la Container App y la identidad administrada. Al no habilitarse el usuario administrador del ACR, no quedan credenciales para revocar.

## 11. Preguntas de comprensión

**¿Qué diferencia existe entre una imagen Docker y un contenedor?**
La imagen es un artefacto inmutable compuesto por capas de sistema de archivos y metadatos de ejecución (`ENV`, `USER`, `EXPOSE`, `CMD`). El contenedor es un proceso aislado mediante *namespaces* y *cgroups*, creado a partir de una imagen, con una capa de escritura efímera propia. Una misma imagen origina múltiples contenedores; `mi-primera-app:v1` se ejecuta sin cambios en local y en Azure.

**¿Qué representa la opción `-p 5000:5000`?**
Publica un puerto con el formato `puerto_host:puerto_contenedor`: Docker configura un reenvío (NAT) desde el puerto 5000 del host hacia el puerto 5000 del contenedor. Sin `-p`, el puerto solo es alcanzable desde la red de Docker. `mi-mysql` no publica puertos: `mi-app` lo alcanza dentro de `gymnet`.

**¿Por qué la aplicación debe escuchar en 0.0.0.0 dentro del contenedor?**
Porque el contenedor tiene su propio *network namespace*: el tráfico reenviado por Docker o por el ingress de Azure llega por `eth0`, no por el loopback. Un socket ligado a `127.0.0.1` no acepta esas conexiones; `0.0.0.0` (`INADDR_ANY`) acepta en todas las interfaces.

**¿Para qué sirve Azure Container Registry?**
Es un registro privado y administrado, compatible con la API de registros Docker/OCI. Almacena y versiona imágenes por repositorio y tag dentro de Azure. La autenticación se integra con Entra ID (`az acr login`, identidades administradas) y la autorización con roles RBAC como AcrPush y AcrPull, sin publicar las imágenes en un registro público.

**¿Qué responsabilidad asume Azure Container Apps y cuál sigue siendo responsabilidad del equipo?**
La plataforma opera la infraestructura: servidores y orquestación sobre Kubernetes administrado, red, ingress y certificados TLS, escalado basado en reglas (KEDA), reinicio de réplicas y recolección de logs. El equipo conserva la responsabilidad sobre el código y sus dependencias, la imagen y su actualización de seguridad, la configuración (puerto, réplicas, CPU y memoria, variables), los secretos y las identidades, los datos y su persistencia, el control de acceso a la aplicación y la respuesta a incidentes.

**¿Qué significa habilitar ingress externo?**
Que la plataforma publica un FQDN `*.azurecontainerapps.io` accesible desde Internet, termina TLS y reenvía las solicitudes al `targetPort` del contenedor (5000). Con ingress interno, la app solo es accesible dentro del entorno o de su red virtual; sin ingress, no recibe tráfico HTTP.

**¿Qué efecto tiene configurar un mínimo de 0 réplicas?**
En ausencia de tráfico, la regla de escalado HTTP reduce la app a cero réplicas y no se factura cómputo de la app. La siguiente solicitud provoca un arranque en frío con latencia adicional. Como el estado reside en MySQL, el escalado a cero no implica pérdida de datos; el servidor de base de datos, en cambio, sigue activo y facturando.

**¿Qué información aportan los logs cuando una aplicación falla?**
Los logs de consola (stdout/stderr del contenedor) contienen el access log de gunicorn con los códigos HTTP, las excepciones, los errores de configuración y las fallas de conexión a MySQL con su causa (host, TLS, credenciales). Los logs de sistema registran los eventos de la plataforma: *pull* de la imagen (autenticación con el ACR, arquitectura), arranque y reinicios del contenedor, y escalado. Ambos se consultan con `az containerapp logs show` y en Log Analytics; su correlación permite aislar si la falla está en el código, en la configuración, en la base de datos o en la plataforma.

## 12. Conclusiones

### 12.1 Parte local

- **Ciclo de vida imagen–contenedor.** Un contenedor queda asociado al ID de imagen con que fue creado. Tras cada build es necesario recrear los contenedores y verificar el resultado (en este caso, el hostname contra `docker ps`) antes de validar o capturar evidencias.
- **Binding de red.** Dentro de un contenedor, el servicio debe ligarse a `0.0.0.0`; ligarlo a `127.0.0.1` lo hace inalcanzable para el tráfico publicado con `-p` o reenviado por un ingress.
- **Orquestación de dependencias.** Una red bridge definida por el usuario provee resolución DNS por nombre de contenedor y evita publicar el puerto de la base. El orden de arranque se resuelve con un health check por TCP en MySQL; los reintentos en la app aportan tolerancia ante indisponibilidades transitorias.
- **Logs como fuente de diagnóstico.** El error `Errno 13` de gunicorn expuso un usuario de sistema sin directorio home. El principio de mínimo privilegio debe contemplar los recursos que el proceso realmente necesita.
- **Configuración externa (12-factor).** Toda configuración dependiente del entorno se inyecta por variables de entorno o secretos; una única imagen sirve para todos los entornos y ninguna credencial queda versionada.
- **Separación de estado y cómputo.** Con el estado en MySQL, reiniciar `mi-app` no pierde datos (prueba 6). Esta propiedad es la que habilita el escalado a cero en Container Apps.
- **Cobertura de pruebas.** La reescritura a Python quedó respaldada por 61 pruebas que ejercitan las reglas de negocio contra MySQL real, incluidos los escenarios de concurrencia, y se ejecutan en cada push mediante GitHub Actions.

### 12.2 Parte Azure

*(Pendiente: completar al finalizar las actividades C, D y E con el resultado del despliegue, la autenticación con Managed Identity, el comportamiento con 0 réplicas y los problemas encontrados.)*

### 12.3 Próximos pasos

Para un entorno productivo: autenticación de usuarios en la aplicación, acceso privado a la base de datos (integración con VNet en lugar de la regla `0.0.0.0`), `SECRET_KEY` y credenciales gestionadas desde Azure Key Vault, y despliegue continuo desde GitHub Actions.
