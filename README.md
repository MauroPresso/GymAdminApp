# Mi primera aplicación Cloud: GymAdminApp

Laboratorio **Training Cloud Engineer / CloudOps**: Docker local + Azure.
Autor: Mauro Presso.

## 1. Introducción y objetivo

El laboratorio pide preparar una aplicación web, empaquetarla en una imagen Docker, ejecutarla en local y desplegar **esa misma imagen** en Azure.

Como aplicación uso **GymAdminApp**, la app de gestión de gimnasios del integrador de Programación II, **reescrita en Python + Flask** para seguir el stack del enunciado. Conserva todas sus funciones: socios, personal, planes, membresías con pago, recepción con control de accesos, vencimientos y comprobantes. Los datos se guardan en **MySQL**.

| Requisito del enunciado | Cómo se cumple |
|---|---|
| `/` muestra una bienvenida e indica que es una app contenerizada | El panel de inicio muestra "¡Bienvenido a GymAdminApp! Esta es mi primera aplicación contenerizada…" |
| `/health` devuelve `{"status":"healthy"}` con HTTP 200 | Función `health()` en `app.py` |
| `/hostname` devuelve el hostname del proceso | Función `hostname()` en `app.py` → `{"hostname":"..."}` |
| Puerto 5000, accesible desde fuera del contenedor | gunicorn escucha en `0.0.0.0:5000` (`Dockerfile`) |

## 2. Arquitectura

```text
ENTORNO LOCAL                         (red Docker "gymnet")
  código ──docker build──► imagen mi-primera-app:v1 ──docker run──► contenedor mi-app ──► contenedor mi-mysql
                                                                         ▲   (puerto 5000)       (MySQL 8.4)
                                                 navegador ── http://localhost:5000

ENTORNO AZURE                         (Resource Group rg-mi-primera-app)
  imagen local ──docker push──► Azure Container Registry (ACR)
                                        │  pull con Managed Identity (rol AcrPull)
                                        ▼
                  Container Apps Environment ──► Container App mi-primera-app (0..1 réplicas)
                                                     │  ingress externo HTTPS → puerto 5000
                                                     │  TLS
                                                     ▼
                                    Azure Database for MySQL (Flexible Server)
                  Log Analytics ◄── logs de la app y del sistema
  navegador ── https://<fqdn>.azurecontainerapps.io
```

La aplicación no guarda estado propio: todos los datos viven en MySQL. Por eso puede escalar a 0 réplicas o recrearse sin perder información.

## 3. Archivos de la aplicación

```text
GymAdminApp/
├── app.py               # Aplicación Flask: configuración y rutas (/, /health, /hostname y pantallas)
├── dominio.py           # Reglas de negocio puras: validaciones, fechas, límites semanales
├── modelos.py           # Tablas de MySQL con SQLAlchemy (herencia Persona → Socio / Empleado → Entrenador)
├── servicios.py         # Casos de uso; cada operación es una transacción con bloqueo por socio
├── templates/           # Vistas HTML (Jinja2)
├── static/css/          # Bootstrap 5.3.8 local y estilos propios
├── requirements.txt     # Dependencias con versión fija
├── requirements-dev.txt # + pytest, solo para desarrollo
├── Dockerfile           # Construcción de la imagen
├── .dockerignore        # Lo que no entra a la imagen
├── docker-compose.yml   # Opcional: app + MySQL con un solo comando
├── tests/               # 61 pruebas (reglas, MySQL real y rutas web)
├── docs/                # Especificación y casos de aceptación
├── evidencias/          # Capturas del laboratorio
├── .claude/skills/      # Automatizaciones para Claude Code: probar-local, desplegar-azure y limpiar-azure
└── README.md
```

| Archivo | Para qué sirve |
|---|---|
| `app.py` | Crea la app Flask, lee la configuración de variables de entorno, define las rutas y los mensajes de error. Protege los formularios contra CSRF. |
| `requirements.txt` | Flask, Flask-WTF (CSRF), SQLAlchemy (ORM), PyMySQL (driver de MySQL), gunicorn (servidor de producción) y tzdata (zona horaria). |
| `Dockerfile` | Parte de `python:3.13-slim`. Instala dependencias en una capa propia para aprovechar la caché, copia solo el código necesario, crea un usuario sin privilegios y arranca gunicorn en `0.0.0.0:5000`. |
| `.dockerignore` | Excluye `.git`, pruebas, documentación, evidencias y archivos `.env`. La imagen es más chica y no lleva archivos sensibles. |

### Variables de entorno

| Variable | Valor por defecto | Uso |
|---|---|---|
| `DB_HOST` | `localhost` | Servidor MySQL |
| `DB_PORT` | `3306` | Puerto de MySQL |
| `DB_NAME` | `gymadmin` | Base de datos |
| `DB_USER` | `gymadmin` | Usuario |
| `DB_PASSWORD` | — | Contraseña. **Nunca** se escribe en archivos del repo |
| `DB_SSL` | `false` | `true` para conexión TLS con verificación de certificado (obligatorio en Azure) |
| `SECRET_KEY` | aleatoria al arrancar | Firma de la sesión y de los formularios |
| `DB_ESPERA_SEGUNDOS` | `60` | Tiempo máximo que la app espera a MySQL al arrancar |

Al arrancar, la app espera a que MySQL responda, crea las tablas que falten y carga los planes Bronce, Plata y Oro.

### ¿Por qué escuchar en 0.0.0.0?

Cada contenedor tiene su propia interfaz de red. Si la app escucha en `127.0.0.1`, solo acepta conexiones que nacen **dentro** del contenedor. El tráfico publicado con `-p 5000:5000` (o el del ingress de Azure) llega por la interfaz de red del contenedor, no por su loopback, y sería rechazado. Con `0.0.0.0` la app escucha en todas las interfaces.

## 4. Docker local

Comandos para PowerShell, desde la carpeta del repositorio. Solo hace falta Docker Desktop: Python corre dentro de la imagen.

```powershell
# 1. Construir la imagen
docker build -t mi-primera-app:v1 .

# 2. Verificar la imagen: nombre, tag, ID y tamaño  -> evidencias/01-imagen-docker.png
docker images mi-primera-app

# Contraseña local de MySQL: se guarda solo en esta sesión de PowerShell
$DB_PASSWORD = Read-Host "Contraseña local para MySQL"

# MySQL en su propio contenedor, en una red compartida con la app
docker network create gymnet
docker run -d --name mi-mysql --network gymnet `
  -e MYSQL_RANDOM_ROOT_PASSWORD=yes -e MYSQL_DATABASE=gymadmin `
  -e MYSQL_USER=gymadmin -e MYSQL_PASSWORD=$DB_PASSWORD `
  --health-cmd "mysqladmin ping -h 127.0.0.1 --silent" --health-interval 5s --health-retries 40 `
  -v gym-mysql-data:/var/lib/mysql mysql:8.4

# Esperar a que MySQL acepte conexiones (la primera vez tarda unos 30 a 60 segundos)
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

# 6. Detener y eliminar los contenedores (la imagen y los datos se conservan)
docker stop mi-app mi-mysql
docker rm mi-app mi-mysql
```

Para borrar también los datos locales y la red: `docker volume rm gym-mysql-data` y `docker network rm gymnet`.

Alternativa con un solo comando: crear un archivo `.env` (no se versiona) con `DB_PASSWORD=...` y `MYSQL_ROOT_PASSWORD=...`, y ejecutar `docker compose up -d --build`.

| Repositorio | Tag | ID | Tamaño |
|---|---|---|---|
| mi-primera-app | v1 | `d34990d49ef0` | 254 MB |

> **Mac con Apple Silicon (M1/M2/M3):** construir con `docker build --platform linux/amd64 -t mi-primera-app:v1 .`. Si no, la imagen sale para ARM y Container Apps no la puede ejecutar.

## 5. Azure: publicar la imagen en ACR

Requisitos: Azure CLI y una suscripción de laboratorio. Los nombres de ACR y del servidor MySQL son globales: si alguno está ocupado, cambialo.

```powershell
# Variables del laboratorio
$RG       = "rg-mi-primera-app"
$LOCATION = "brazilsouth"            # o la región que indique el instructor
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

# 10. Autenticar Docker contra el ACR (usa tu sesión de az, sin contraseñas)
az acr login --name $ACR

# 11. Etiquetar con el nombre completo del registry y publicar
docker tag mi-primera-app:v1 "$LOGIN_SERVER/mi-primera-app:v1"
docker push "$LOGIN_SERVER/mi-primera-app:v1"

# 12. Verificar repositorio y tag  -> evidencias/04-repositorio-acr.png
az acr repository list --name $ACR -o table
az acr repository show-tags --name $ACR --repository mi-primera-app -o table
```

## 6. Azure: base de datos MySQL

La app necesita MySQL también en Azure. Se usa **Azure Database for MySQL – Flexible Server** en el tier más chico (Burstable B1ms). **Es un recurso facturable por hora**: borralo con el Resource Group al terminar.

```powershell
# Contraseña aleatoria: queda solo en esta sesión de PowerShell, nunca en un archivo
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

> Si la región no ofrece B1ms para tu suscripción, consultá las opciones con `az mysql flexible-server list-skus --location $LOCATION -o table`.
>
> **Seguridad:** la regla `0.0.0.0` permite conexiones desde cualquier servicio dentro de Azure, no solo desde esta app. Igual hacen falta usuario y contraseña, y la conexión va cifrada con TLS. Para un laboratorio alcanza. En producción se usaría una red virtual privada.

## 7. Azure: desplegar en Container Apps

### Autenticación con el registry: Managed Identity + AcrPull

No se usan usuario ni contraseña del ACR. Se crea una **identidad administrada asignada por el usuario** y se le da el rol **AcrPull** sobre el registry *antes* de crear la app, así la primera revisión ya puede descargar la imagen. Asignar roles requiere ser **Owner** o **User Access Administrator**. Si tu usuario no lo es, pedile al instructor que asigne el rol o que indique el método aprobado.

### Credenciales de la base: secretos de Container Apps

La contraseña de MySQL y la `SECRET_KEY` se cargan como **secretos** de la Container App y llegan a la app como variables de entorno con `secretref:`. No aparecen en el código, en la imagen ni en la salida de `az containerapp show`.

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
az containerapp logs show -n $APP -g $RG --tail 50                 # consola: arranque, solicitudes, errores
az containerapp logs show -n $APP -g $RG --type system --tail 50   # plataforma: descarga de imagen, arranque, escalado
az containerapp replica list -n $APP -g $RG -o table
```

> **Arranque en frío:** con `min-replicas 0`, la primera solicitud después de un rato sin tráfico enciende una réplica, que además se conecta a MySQL. Esa primera respuesta tarda unos segundos; las siguientes son normales. Los datos no se pierden porque están en MySQL.
>
> **Exposición pública:** GymAdminApp no tiene login. Mientras esté publicada, cualquiera con la URL puede cargar datos. Usá solo datos ficticios y borrá el Resource Group al terminar. Opcionalmente, limitá el acceso a tu IP:
> `az containerapp ingress access-restriction set -n $APP -g $RG --rule-name solo-mi-ip --ip-address <TU_IP>/32 --action Allow`

### Recursos de Azure creados

| Recurso | Nombre | Función |
|---|---|---|
| Resource Group | `rg-mi-primera-app` | Agrupa todos los recursos del laboratorio. Borrarlo elimina todo. |
| Container Registry (Basic) | `acrgymadminmp01` | Registro privado de imágenes. Guarda `mi-primera-app:v1`. |
| Managed Identity | `id-mi-primera-app` | Identidad de la app ante Azure. Con AcrPull descarga la imagen sin contraseñas. |
| Azure Database for MySQL Flexible Server (B1ms) | `mysql-gymadmin-mp01` | Base de datos administrada: socios, membresías, pagos y asistencias. |
| Container Apps Environment | `cae-mi-primera-app` | Red y logging compartidos donde corren las Container Apps. |
| Log Analytics workspace | (generado automáticamente) | Guarda los logs de consola y del sistema. |
| Container App | `mi-primera-app` | Ejecuta el contenedor, publica la URL HTTPS y escala entre 0 y 1 réplicas. |

## 8. Pruebas y resultados

### Pruebas automatizadas

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = "mysql+pymysql://gymadmin:<clave>@127.0.0.1:3306/gymadmin_test?charset=utf8mb4"
.venv\Scripts\pytest -q
```

La base de pruebas **debe terminar en `_test`**: cada prueba borra y recrea las tablas. Las 61 pruebas cubren las reglas de negocio, los casos de aceptación contra MySQL real (contratación con reversión, reenvío idempotente, límites semanales, ingresos y contrataciones simultáneas) y las rutas web, incluida la protección CSRF. GitHub Actions las corre en cada push contra MySQL 8.4 y además construye la imagen (`.github/workflows/pruebas.yml`).

### Pruebas del laboratorio

Completar con los resultados reales. Las capturas van en `evidencias/`.

| # | Prueba | Esperado | Obtenido | Evidencia |
|---|---|---|---|---|
| 1 | `docker images mi-primera-app` | Imagen `v1` listada | ✅ `mi-primera-app:v1`, ID `d34990d49ef0`, 254 MB | 01-imagen-docker.png |
| 2 | `docker ps` / `docker logs mi-app` | `mi-app` y `mi-mysql` en estado `Up`; log de gunicorn escuchando en 5000 | ✅ Ambos `Up`, puerto `0.0.0.0:5000->5000/tcp`; gunicorn en `0.0.0.0:5000` | 02-contenedor-local.png |
| 3 | `http://localhost:5000/` | Panel con el aviso de bienvenida | ✅ HTTP 200 con el aviso de bienvenida | 03-app-local.png |
| 4 | `http://localhost:5000/health` | `{"status":"healthy"}`, HTTP 200 | ✅ `{"status":"healthy"}`, HTTP 200 | 03-app-local.png |
| 5 | `http://localhost:5000/hostname` | ID corto del contenedor (igual al de `docker ps`) | ✅ `de1e8d952246`, igual al CONTAINER ID de `mi-app` | 03-app-local.png |
| 6 | Alta de un socio, reinicio de `mi-app`, consulta | El socio sigue en la lista (datos en MySQL) | ✅ El socio de prueba sigue registrado después de `docker restart mi-app` | — |
| 7 | `az acr repository show-tags` | Tag `v1` en `mi-primera-app` | Pendiente (Azure) | 04-repositorio-acr.png |
| 8 | `az containerapp show` | Puerto 5000, ingress externo, réplicas 0..1 | Pendiente (Azure) | 05-container-app.png |
| 9 | `https://<fqdn>/`, `/health`, `/hostname` | Bienvenida, `healthy`, nombre de la réplica | Pendiente (Azure) | 06-app-azure.png |

Comprobar el código HTTP en PowerShell: `(Invoke-WebRequest http://localhost:5000/health).StatusCode` debe devolver `200`.

## 9. Problemas encontrados, diagnóstico y solución

### Problemas encontrados en la parte local

| Síntoma | Diagnóstico | Solución |
|---|---|---|
| `docker logs mi-app` mostraba `Control server error: [Errno 13] Permission denied: '/home/gym'` | gunicorn 27 abre un socket de control en el home del usuario, y `useradd --system` crea el usuario `gym` sin carpeta personal | Crear el usuario con `useradd --system --create-home --uid 10001 gym` en el `Dockerfile` y reconstruir la imagen. El aviso desapareció y el socket quedó en `/home/gym/.gunicorn/gunicorn.ctl` |
| Tres líneas `La base todavía no responde ... Connection refused` al arrancar | La app arrancaba antes de que MySQL terminara de inicializarse. La app ya reintentaba cada 3 segundos y conectaba sola, pero los errores ensuciaban los logs | Se agregó un chequeo de salud al contenedor de MySQL (`--health-cmd "mysqladmin ping -h 127.0.0.1"`) y la app se inicia recién cuando el estado es `healthy`. Se usa `-h 127.0.0.1` porque durante la inicialización MySQL levanta un servidor temporal sin red, y así el chequeo no da un falso positivo. Los reintentos de la app quedan como resguardo |
| Después de corregir el `Dockerfile`, `/hostname` seguía devolviendo el ID del contenedor anterior | El contenedor viejo seguía corriendo con la imagen anterior: reconstruir la imagen no modifica los contenedores que ya existen | Recrear los contenedores después de cada build (`docker rm -f mi-app mi-mysql` y volver a `docker run`) y comparar el hostname con el CONTAINER ID de `docker ps` antes de sacar evidencias |

### Otros problemas posibles

Estos son los más probables con este stack, sobre todo en Azure:

| Síntoma | Diagnóstico | Solución |
|---|---|---|
| `docker logs mi-app` repite "La base todavía no responde" | MySQL todavía está arrancando, o `DB_HOST` / red incorrectos | Esperar. Si sigue, verificar que ambos contenedores estén en la red `gymnet` y que `DB_HOST=mi-mysql` |
| "Access denied for user 'gymadmin'" | Contraseña distinta entre `mi-mysql` y `mi-app` | Usar la misma `$DB_PASSWORD`. Si el volumen ya existía con otra clave, borrarlo con `docker volume rm gym-mysql-data` |
| `port is already allocated` | Otro proceso o contenedor usa el 5000 | `docker ps -a` y borrar el viejo, o publicar `-p 5001:5000` |
| Revisión de Container Apps en `Failed` con `unauthorized` | La identidad no tiene AcrPull o el rol no se propagó | `az role assignment list --assignee $PRINCIPAL_ID --all -o table`, esperar y crear una nueva revisión con `az containerapp update -n $APP -g $RG --image "$LOGIN_SERVER/mi-primera-app:v1"` |
| Logs de Azure con "certificate verify failed" o "Connections using insecure transport are prohibited" | Falta TLS hacia MySQL | Verificar `DB_SSL=true` y que `DB_HOST` sea el FQDN completo del servidor |
| Logs de Azure con "Can't connect to MySQL server" | Firewall del servidor MySQL | `az mysql flexible-server firewall-rule list -g $RG -n $MYSQL -o table` debe mostrar la regla 0.0.0.0 |
| `exec format error` | Imagen construida para ARM (Mac M1/M2/M3) | Reconstruir con `--platform linux/amd64` y volver a publicar |
| "El formulario venció o no es válido" | Formulario abierto antes de un reinicio sin `SECRET_KEY` fija | Recargar la página. En Azure, `SECRET_KEY` se define como secreto |

## 10. Limpieza

```powershell
az group delete --name $RG --yes --no-wait
az group exists --name $RG          # repetir hasta que devuelva false
docker logout $LOGIN_SERVER
Remove-Variable DB_PASSWORD, SECRET_KEY
```

Verificar también en Azure Portal → *Resource groups* que `rg-mi-primera-app` ya no aparece, y guardar esa captura como evidencia. Al borrar el Resource Group se eliminan el servidor MySQL y su contraseña, los secretos de la Container App y la identidad. El ACR no tenía usuario administrador, así que no quedan credenciales que revocar.

## 11. Preguntas de comprensión

**¿Qué diferencia existe entre una imagen Docker y un contenedor?**
La imagen es una plantilla de solo lectura, en capas: Python, las dependencias, el código y el comando de arranque. El contenedor es una instancia en ejecución de esa imagen, con su propio proceso, red y una capa de escritura temporal. De una misma imagen salen muchos contenedores: la misma `mi-primera-app:v1` corrió en mi PC y en Azure.

**¿Qué representa `-p 5000:5000`?**
Publica un puerto con el formato `puerto_del_equipo:puerto_del_contenedor`. Lo que llega al puerto 5000 de mi PC se reenvía al 5000 del contenedor. Sin esa opción, el contenedor no es accesible desde el navegador. El contenedor de MySQL no publica puertos: la app lo alcanza por la red interna `gymnet`.

**¿Por qué la aplicación debe escuchar en 0.0.0.0 dentro del contenedor?**
Porque el tráfico reenviado por Docker (o por el ingress de Azure) entra por la interfaz de red del contenedor, no por su loopback. Escuchando solo en `127.0.0.1`, la app rechaza esas conexiones. `0.0.0.0` significa "todas las interfaces".

**¿Para qué sirve Azure Container Registry?**
Es un registro privado y administrado de imágenes de contenedores dentro de Azure. Guarda y versiona las imágenes por tag para que servicios como Container Apps las descarguen. El acceso se controla con Entra ID y roles (AcrPush/AcrPull), sin publicar las imágenes en un registro público.

**¿Qué responsabilidad asume Azure Container Apps y cuál sigue siendo del equipo?**
Azure se ocupa de la infraestructura: servidores, orquestación (Kubernetes administrado), red, certificado HTTPS, balanceo, escalado, reinicio de réplicas caídas y recolección de logs. El equipo sigue a cargo del código y sus dependencias, la imagen (vulnerabilidades, base actualizada), la configuración (puerto, réplicas, CPU/memoria, variables), los secretos e identidades, la base de datos y sus datos, el control de acceso a la app y la respuesta ante fallas.

**¿Qué significa habilitar ingress externo?**
Que Container Apps crea un punto de entrada público, con un FQDN y HTTPS, y reenvía ese tráfico al puerto destino del contenedor (5000). Con ingress interno, la app solo sería accesible dentro del entorno o de su red virtual. Sin ingress, no recibiría tráfico HTTP.

**¿Qué efecto tiene configurar un mínimo de 0 réplicas?**
Sin tráfico, Azure apaga todas las réplicas y no se cobra cómputo activo de la app. La siguiente solicitud enciende una réplica, con un **arranque en frío** de unos segundos. Como los datos están en MySQL y no en el contenedor, apagar la réplica no pierde información. El servidor MySQL, en cambio, sigue encendido y facturando.

**¿Qué información aportan los logs cuando una aplicación falla?**
Los logs de consola muestran lo que escribe la app: cada solicitud con su código HTTP, errores de configuración (una variable faltante), fallas de conexión a MySQL con su causa (host, TLS, usuario) y excepciones. Los logs del sistema de Container Apps muestran lo que pasa alrededor: si la imagen se pudo descargar (errores de autenticación con el ACR o de arquitectura), si el contenedor arrancó o se reinicia en bucle, y los eventos de escalado. Juntos indican si el problema está en el código, en la configuración, en la base o en la plataforma.

## 12. Conclusiones

### Parte local

- **Imagen y contenedor son cosas distintas, y eso tiene consecuencias prácticas.** Al corregir el `Dockerfile` reconstruí la imagen, pero `/hostname` seguía devolviendo el ID del contenedor viejo: el contenedor que ya estaba corriendo no se entera de que hay una imagen nueva. Desde entonces, después de cada build recreo los contenedores y verifico el hostname contra `docker ps` antes de sacar evidencias.
- **Dentro de un contenedor, "escuchar en localhost" no alcanza.** El tráfico publicado con `-p 5000:5000` entra por la interfaz de red del contenedor, no por su loopback, así que la app tiene que escuchar en `0.0.0.0`.
- **Una app con base de datos son dos contenedores que se tienen que coordinar.** La app y MySQL se comunican por una red de Docker (`gymnet`) usando el nombre del contenedor como host, y MySQL no publica su puerto hacia afuera. La app arrancaba antes de que MySQL estuviera listo; ya reintentaba sola, pero agregar un chequeo de salud (`healthy`) y arrancarla recién después dejó los logs limpios.
- **Los logs son la primera herramienta de diagnóstico.** El aviso de permisos de gunicorn sobre `/home/gym` no rompía nada, pero mostraba que el usuario sin privilegios se creaba sin carpeta personal. Correr como usuario no root es una buena práctica, y hay que darle a ese usuario lo mínimo que necesita.
- **La configuración va por variables de entorno, nunca dentro de la imagen.** La misma imagen sirve para cualquier entorno porque el host de la base, el usuario y la contraseña se pasan al ejecutar el contenedor. Ninguna contraseña quedó escrita en el repositorio.
- **Separar el estado del cómputo.** Los datos viven en MySQL y no en el contenedor de la app: reiniciar `mi-app` no pierde información (prueba 6).
- **Reescribir la aplicación en Python + Flask** para seguir el stack del enunciado me obligó a entender cada regla de negocio de GymAdminApp y a dejarla cubierta con pruebas automatizadas (61, contra MySQL real).
- **Automatizar las verificaciones repetibles ahorra tiempo y errores.** Dejé una automatización (`.claude/skills/probar-local`) que construye, levanta, prueba y verifica la persistencia en un solo paso, y GitHub Actions corre las pruebas y el `docker build` en cada push.

### Parte Azure

*(Completar al terminar las actividades C, D y E: qué aportó cada servicio, cómo resultó la autenticación con Managed Identity, el comportamiento con 0 réplicas y los problemas encontrados.)*

### Próximos pasos

Para un uso real faltaría agregar autenticación de usuarios, llevar la base de datos a una red privada en lugar de exponerla a los servicios de Azure, y automatizar el despliegue desde GitHub Actions.
