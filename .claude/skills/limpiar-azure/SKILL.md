---
name: limpiar-azure
description: "Elimina el Resource Group rg-mi-primera-app con todos sus recursos y verifica la eliminación (actividad E del laboratorio). Solo se ejecuta cuando Mauro escribe /limpiar-azure."
disable-model-invocation: true
effort: low
---

# Limpiar los recursos de Azure

1. Mostrá qué se va a borrar:
   ```powershell
   az account show --query "{suscripcion:name}" -o table
   az resource list --resource-group rg-mi-primera-app --query "[].{nombre:name, tipo:type}" -o table
   ```
2. Avisá que la eliminación **no se puede deshacer** (incluye la base MySQL y sus datos) y **esperá un "sí" explícito de Mauro**.
3. Eliminá:
   ```powershell
   az group delete --name rg-mi-primera-app --yes --no-wait
   ```
4. Consultá cada minuto, hasta 15 minutos, `az group exists --name rg-mi-primera-app` hasta que devuelva `false`. Mostrá la salida final tal cual: es la evidencia de la limpieza.
5. Cerrá la sesión de Docker con el registry: `docker logout acrgymadmin<sufijo>.azurecr.io` (preguntá el sufijo si no lo sabés).
6. Pedile a Mauro una captura de Azure Portal → Resource groups donde ya no aparezca `rg-mi-primera-app`, para `evidencias/`.
