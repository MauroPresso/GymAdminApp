---
name: desplegar-azure
description: "Publica mi-primera-app:v1 en Azure Container Registry, crea Azure Database for MySQL y despliega la app en Azure Container Apps (actividades C y D del laboratorio). Solo se ejecuta cuando Mauro escribe /desplegar-azure."
disable-model-invocation: true
effort: medium
---

# Desplegar GymAdminApp en Azure

Seguí estos pasos en orden, en PowerShell. Son las secciones 5 a 7 del README.

## Reglas

- **Recursos que se cobran:** antes de crear el ACR, el servidor MySQL y la Container App, decí qué vas a crear y **esperá un "sí" explícito de Mauro**.
- **Secretos:** nunca escribas contraseñas en archivos, en el chat ni en la salida. Se generan y se usan dentro del mismo bloque de PowerShell (pasos 6 y 9).
- **Evidencias:** en los pasos marcados con 📸, mostrá la salida del comando **tal cual**, sin resumirla, y avisá qué captura sacar.
- **Errores:** si un comando falla, mostrá el error textual, explicá la causa probable en una línea y detenete. No improvises comandos destructivos.
- Cada bloque de PowerShell es un proceso nuevo: no cuentes con variables de bloques anteriores. Usá los nombres literales del paso 0 y volvé a consultar con `az` lo que necesites.

## Paso 0 — Datos

Preguntale a Mauro y anotá en tu respuesta:
- **Región** (por defecto `brazilsouth`).
- **Sufijo** de 4 a 8 caracteres, solo minúsculas y números (ej. `mp01`), para los nombres que deben ser únicos en todo Azure.

Nombres:
| Recurso | Nombre |
|---|---|
| Resource Group | `rg-mi-primera-app` |
| ACR | `acrgymadmin<sufijo>` |
| MySQL | `mysql-gymadmin-<sufijo>` |
| Identidad | `id-mi-primera-app` |
| Entorno | `cae-mi-primera-app` |
| Container App | `mi-primera-app` |

## Paso 1 — Herramientas

`az --version` y `docker info`. Si falta Azure CLI o Docker no responde, decilo y terminá. Verificá que exista la imagen local: `docker images mi-primera-app:v1`. Si no existe, sugerí `/probar-local` y terminá.

## Paso 2 — Inicio de sesión (Mauro)

Ejecutá `az account show -o table`. Si no hay sesión, pedile a Mauro que ejecute él `! az login` y esperá. Mostrá la suscripción activa y **preguntá si es la de laboratorio** antes de seguir.

## Paso 3 — Preparación

```powershell
az extension add --name containerapp --upgrade --only-show-errors
foreach ($p in "Microsoft.App","Microsoft.OperationalInsights","Microsoft.ContainerRegistry","Microsoft.DBforMySQL") { az provider register --namespace $p --wait }
az provider show --namespace Microsoft.App --query "resourceTypes[?resourceType=='managedEnvironments'].locations" -o tsv
```
Confirmá que la región elegida aparece en la lista.

## Paso 4 — Resource Group y ACR  (💲 pedir confirmación)

```powershell
az group create --name rg-mi-primera-app --location <region> -o table
az acr check-name --name acrgymadmin<sufijo> -o table
az acr create --resource-group rg-mi-primera-app --name acrgymadmin<sufijo> --sku Basic --admin-enabled false -o table
```
Si el nombre no está disponible, pedí otro sufijo.

## Paso 5 — Publicar la imagen  📸 04-repositorio-acr.png

```powershell
$ls = az acr show --name acrgymadmin<sufijo> --query loginServer -o tsv
az acr login --name acrgymadmin<sufijo>
docker tag mi-primera-app:v1 "$ls/mi-primera-app:v1"
docker push "$ls/mi-primera-app:v1"
az acr repository list --name acrgymadmin<sufijo> -o table
az acr repository show-tags --name acrgymadmin<sufijo> --repository mi-primera-app -o table
```

## Paso 6 — Servidor MySQL  (💲 pedir confirmación; se cobra por hora)

Tarda de 5 a 10 minutos: ejecutalo en segundo plano y consultá el estado cada minuto. La contraseña de este paso es provisoria y no se guarda: el paso 9 la reemplaza.

```powershell
$tmp = ([guid]::NewGuid().ToString("N")) + "Aa1"
az mysql flexible-server create --resource-group rg-mi-primera-app --name mysql-gymadmin-<sufijo> --location <region> --tier Burstable --sku-name Standard_B1ms --storage-size 20 --version 8.0.21 --admin-user gymadmin --admin-password $tmp --public-access 0.0.0.0 --yes -o none
```
Estado: `az mysql flexible-server show -g rg-mi-primera-app -n mysql-gymadmin-<sufijo> --query state -o tsv` hasta `Ready`. Después:

```powershell
az mysql flexible-server db create --resource-group rg-mi-primera-app --server-name mysql-gymadmin-<sufijo> --database-name gymadmin --charset utf8mb4 --collation utf8mb4_unicode_ci -o table
```
Si B1ms no está disponible en la región, mostrá `az mysql flexible-server list-skus --location <region> -o table` y consultá a Mauro.

## Paso 7 — Identidad con AcrPull

```powershell
az identity create --resource-group rg-mi-primera-app --name id-mi-primera-app --location <region> -o none
$pid_ = az identity show -g rg-mi-primera-app -n id-mi-primera-app --query principalId -o tsv
$acr  = az acr show --name acrgymadmin<sufijo> --query id -o tsv
az role assignment create --assignee-object-id $pid_ --assignee-principal-type ServicePrincipal --role AcrPull --scope $acr -o table
```
Si falla por permisos (`AuthorizationFailed`), explicá que asignar roles requiere ser Owner o User Access Administrator y que hay que pedírselo al instructor; detenete. Si funciona, esperá 90 segundos a que el rol se propague.

## Paso 8 — Entorno de Container Apps

```powershell
az containerapp env create --name cae-mi-primera-app --resource-group rg-mi-primera-app --location <region> -o table
```

## Paso 9 — Container App  (💲 pedir confirmación)  📸 05-container-app.png

Un solo bloque: genera la contraseña definitiva, la aplica en MySQL y la carga como secreto de la app. No la muestres.

```powershell
$pw  = ([guid]::NewGuid().ToString("N")) + "Aa1"
$key = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
az mysql flexible-server update -g rg-mi-primera-app -n mysql-gymadmin-<sufijo> --admin-password $pw -o none
$host_ = az mysql flexible-server show -g rg-mi-primera-app -n mysql-gymadmin-<sufijo> --query fullyQualifiedDomainName -o tsv
$ls    = az acr show --name acrgymadmin<sufijo> --query loginServer -o tsv
$id    = az identity show -g rg-mi-primera-app -n id-mi-primera-app --query id -o tsv
az containerapp create --name mi-primera-app --resource-group rg-mi-primera-app --environment cae-mi-primera-app `
  --image "$ls/mi-primera-app:v1" --registry-server $ls --user-assigned $id --registry-identity $id `
  --target-port 5000 --ingress external --min-replicas 0 --max-replicas 1 --cpu 0.5 --memory 1.0Gi `
  --secrets "db-password=$pw" "secret-key=$key" `
  --env-vars DB_HOST=$host_ DB_USER=gymadmin DB_NAME=gymadmin DB_SSL=true DB_PASSWORD=secretref:db-password SECRET_KEY=secretref:secret-key `
  -o none
Remove-Variable pw, key
```

Verificación (mostrar tal cual):
```powershell
az containerapp show -n mi-primera-app -g rg-mi-primera-app --query "{estado:properties.runningStatus, puerto:properties.configuration.ingress.targetPort, externo:properties.configuration.ingress.external, min:properties.template.scale.minReplicas, max:properties.template.scale.maxReplicas, fqdn:properties.configuration.ingress.fqdn}" -o table
```

## Paso 10 — Pruebas  📸 06-app-azure.png

La primera respuesta puede tardar (arranque en frío): reintentá hasta 2 minutos.
```powershell
$fqdn = az containerapp show -n mi-primera-app -g rg-mi-primera-app --query properties.configuration.ingress.fqdn -o tsv
"https://$fqdn"
curl.exe -s "https://$fqdn/health"
curl.exe -s "https://$fqdn/hostname"
```
Pedile a Mauro que abra `https://<fqdn>/`, `/health` y `/hostname` en el navegador para la captura.

## Paso 11 — Logs

```powershell
az containerapp logs show -n mi-primera-app -g rg-mi-primera-app --tail 30
az containerapp logs show -n mi-primera-app -g rg-mi-primera-app --type system --tail 20
```
Si la app no responde, buscá en los logs la causa (TLS, firewall, contraseña, imagen) y comparala con la tabla de problemas del README.

## Resultado

Tabla corta: paso, resultado y dato relevante (login server, FQDN, respuestas). Recordá que **el servidor MySQL se cobra por hora** y que al terminar hay que ejecutar `/limpiar-azure`.
