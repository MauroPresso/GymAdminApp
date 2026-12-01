---
name: probar-local
description: "Construye la imagen mi-primera-app:v1, la levanta con MySQL en Docker, prueba /, /health y /hostname en http://localhost:5000 y verifica que los datos sobrevivan un reinicio de la app. Solo se ejecuta cuando Mauro escribe /probar-local."
disable-model-invocation: true
effort: low
---

# Probar GymAdminApp en local

Tarea operativa y repetitiva: ejecutá los pasos tal como están, sin explorar el proyecto ni leer otros archivos. Mostrá tal cual, sin resumir, la salida de `docker images`, `docker ps` y `docker logs`.

## Pasos

1. Verificá que Docker responda con `docker info`. Si falla, decí que hay que abrir Docker Desktop y terminá.

2. Construí la imagen:

   ```powershell
   docker build -t mi-primera-app:v1 .
   ```

3. Levantá MySQL y la app en **un solo bloque de PowerShell**, para que la contraseña aleatoria viva solo en ese proceso. No muestres la contraseña. Siempre se borran y se recrean los contenedores, así la prueba usa la imagen recién construida. MySQL corre sin volumen: los datos de prueba se borran al eliminar su contenedor. La app arranca recién cuando MySQL acepta conexiones por TCP.

   ```powershell
   $pw = [guid]::NewGuid().ToString("N")
   docker rm -f mi-app mi-mysql 2>$null
   docker network create gymnet 2>$null
   docker run -d --name mi-mysql --network gymnet -e MYSQL_RANDOM_ROOT_PASSWORD=yes -e MYSQL_DATABASE=gymadmin -e MYSQL_USER=gymadmin -e MYSQL_PASSWORD=$pw --health-cmd "mysqladmin ping -h 127.0.0.1 --silent" --health-interval 5s --health-retries 40 mysql:8.4
   $fin = (Get-Date).AddSeconds(180)
   do { Start-Sleep 3; $estado = docker inspect -f "{{.State.Health.Status}}" mi-mysql } until ($estado -eq "healthy" -or (Get-Date) -gt $fin)
   "MySQL: $estado"
   docker run -d --name mi-app --network gymnet -p 5000:5000 -e DB_HOST=mi-mysql -e DB_USER=gymadmin -e DB_PASSWORD=$pw mi-primera-app:v1
   ```

4. Esperá hasta 60 segundos a que la app responda:

   ```powershell
   $fin = (Get-Date).AddSeconds(60)
   do { Start-Sleep 2; try { $ok = (Invoke-WebRequest http://localhost:5000/health -UseBasicParsing).StatusCode -eq 200 } catch { $ok = $false } } until ($ok -or (Get-Date) -gt $fin)
   ```

5. Probá las tres rutas y mostrá el código HTTP de cada una:
   - `/` debe devolver 200 y contener "primera aplicación contenerizada".
   - `/health` debe devolver 200 y `{"status":"healthy"}`.
   - `/hostname` debe devolver el ID corto del contenedor.

6. Mostrá `docker images mi-primera-app`, `docker ps --filter name=mi-` y las últimas 20 líneas de `docker logs mi-app`.

7. Prueba de persistencia: da de alta un socio por la web, reinicia solo el contenedor de la app y verifica que el socio siga estando.

   ```powershell
   $s = New-Object Microsoft.PowerShell.Commands.WebRequestSession
   $form = Invoke-WebRequest http://localhost:5000/socios/nuevo -WebSession $s -UseBasicParsing
   $token = [regex]::Match($form.Content, 'name="csrf_token" value="([^"]+)"').Groups[1].Value
   $dni = "4" + (Get-Random -Minimum 1000000 -Maximum 9999999)
   $alta = Invoke-WebRequest http://localhost:5000/socios -Method Post -WebSession $s -UseBasicParsing -Body @{ csrf_token = $token; nombre = "Prueba"; apellido = "Persistencia"; dni = $dni; telefono = "" }
   "Alta: HTTP $($alta.StatusCode), DNI $dni"
   docker restart mi-app
   $fin = (Get-Date).AddSeconds(60)
   do { Start-Sleep 2; try { $ok = (Invoke-WebRequest http://localhost:5000/health -UseBasicParsing).StatusCode -eq 200 } catch { $ok = $false } } until ($ok -or (Get-Date) -gt $fin)
   $lista = Invoke-WebRequest "http://localhost:5000/socios?q=$dni" -UseBasicParsing
   "Después del reinicio: " + $(if ($lista.Content -match "Persistencia, Prueba") { "el socio sigue registrado" } else { "NO se encontró el socio" })
   ```

## Resultado

Respondé en español con una tabla corta: paso, resultado (OK / Falló) y dato relevante (ID y tamaño de la imagen, códigos HTTP, hostname, resultado de la persistencia).

Si un paso falla, **no intentes corregirlo**: mostrá el error y las últimas 30 líneas de `docker logs mi-app`, y sugerí diagnosticarlo con `/profundo`.

Al final, recordá que los contenedores siguen corriendo y que se detienen con `docker rm -f mi-app mi-mysql`.
