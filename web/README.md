# Rimay web

Intérprete por turnos para quechua y español. La interfaz usa HTML, CSS y JavaScript. FastAPI sirve la página y procesa el audio con los mismos modelos del prototipo de escritorio. El historial queda en la pestaña del navegador.

La ruta `/biblioteca` añade carga de PDF/DOCX sin inicio de sesión, traducción del español al quechua chanka y preguntas sobre el texto con referencias a página/sección. Los documentos escaneados sin texto seleccionable todavía no admiten OCR.

## Ejecutar localmente

Requiere Python 3.12 y FFmpeg. Desde la raíz del repositorio, con el entorno existente y `uv`:

```sh
cd prototipo_quechua
uv pip install --python .venv/bin/python -r requirements-web.txt
.venv/bin/python -m web.fetch_models
HF_HUB_OFFLINE=1 .venv/bin/python -m uvicorn web.server:app --port 8080
```

Omite `web.fetch_models` si la caché ya contiene los modelos. Abre <http://localhost:8080>. Para un navegador en otro dispositivo, usa HTTPS para que pueda solicitar acceso al micrófono. Haz clic en **Hablar** la primera vez para conceder el permiso y, una vez listo el micrófono, realiza el turno con el botón o manteniendo **Q** o **E**.

La aplicación usa Faster Whisper `medium` en español, QuechuaBase Puno para reconocer quechua y MMS para generar las voces. Gemini es el traductor predeterminado. Para habilitar la traducción, exporta `GEMINI_API_KEY` en la terminal antes de iniciar el servidor. El servidor envía a Gemini la transcripción. Puedes elegir el modelo con `GEMINI_MODEL` o usar traducción local con `TRANSLATION_ENGINE=nllb`.

Si el micrófono está bloqueado, abre Rimay directamente en una pestaña, habilita **Micrófono** en los permisos de ese sitio y recarga. Si el navegador no detecta un dispositivo, comprueba la entrada en los ajustes de sonido del sistema.

## Cuentas, historial, valoraciones y registros (Firebase)

Rimay usa **Firebase Authentication** para las cuentas y **Firestore** para los datos, así que todo se conserva aunque Cloud Run reinicie o escale a cero.

- **Acceso:** correo y contraseña o cuenta de Google, con recuperación de contraseña. El navegador inicia sesión con Firebase y cambia su ID token en `/api/auth/session` por una **cookie de sesión de Firebase** `HttpOnly` de 5 días; el navegador no guarda tokens. Cerrar sesión revoca los tokens del usuario en Firebase. Una sesión revocada desde otro lugar puede seguir válida hasta 5 minutos por la caché del servidor.
- **Historial:** cada turno traducido se guarda en la conversación activa. Se listan, se reabren para continuarlas y se borran desde «Conversaciones guardadas».
- **Valoraciones:** cada traducción tiene 👍 y 👎. Pulsar de nuevo el mismo botón retira la valoración. Se guarda en el mensaje y en la colección `feedback`, junto con el texto original, la traducción, los idiomas y el motor/modelo, para revisar la calidad con hablantes. Los administradores la consultan en `GET /api/admin/feedback?rating=dislike`.
- **Biblioteca:** cada documento pertenece a quien lo subió.
- **Registros:** cada llamada a `/api/*` se escribe en la salida estándar como JSON (Cloud Logging la muestra de forma estructurada). Los eventos importantes (`login`, `logout`, `session_rejected`, `feedback`, `conversation_deleted` y errores) se guardan también en la colección `events`, que los administradores consultan en `GET /api/admin/logs?event=feedback&level=WARNING`. **Los registros no incluyen textos, audio ni contraseñas**; los textos solo se guardan en el historial y en `feedback`.

Estructura en Firestore:

```
users/{uid}                                       perfil (correo, proveedor, aprobado)
users/{uid}/conversations/{cid}/messages/{mid}    original o traducción, con su valoración
users/{uid}/documents/{id}/chunks/{n}             documento y sus fragmentos traducidos
feedback/{uid}_{cid}_{mid}                        una valoración por traducción
events/{id}                                       eventos con vencimiento a 30 días (campo expire_at)
```

### Configurar Firebase (una vez por proyecto)

1. En <https://console.firebase.google.com>, **Agregar proyecto** y elige el proyecto de Google Cloud donde corre Rimay.
2. **Authentication → Método de acceso:** habilita **Correo electrónico/contraseña** y **Google**.
3. **Authentication → Configuración → Dominios autorizados:** agrega el dominio de Cloud Run (por ejemplo `rimay-xxxx.us-central1.run.app`). Sin esto falla el acceso con Google.
4. **Configuración del proyecto → Tus apps → Web (`</>`):** registra una app web y copia `apiKey` y `appId`. Esa `apiKey` identifica el proyecto y no es secreta.
5. Crea la base de Firestore en modo nativo y aplica las reglas del repositorio ([`firestore.rules`](../firestore.rules)), que bloquean todo acceso directo desde navegadores. Rimay solo accede desde el servidor.
   ```sh
   gcloud firestore databases create --location=nam5
   ```
6. Activa el borrado automático de eventos viejos:
   ```sh
   gcloud firestore fields ttls update expire_at --collection-group=events --enable-ttl
   ```
7. Da permisos a la cuenta de servicio de Cloud Run (por defecto `NUMERO-compute@developer.gserviceaccount.com`):
   ```sh
   gcloud projects add-iam-policy-binding PROYECTO --member=serviceAccount:CUENTA --role=roles/datastore.user
   gcloud projects add-iam-policy-binding PROYECTO --member=serviceAccount:CUENTA --role=roles/firebaseauth.admin
   ```

Variables de entorno del servicio:

| Variable | Efecto |
|---|---|
| `FIREBASE_PROJECT_ID` | ID del proyecto de Firebase / Google Cloud. |
| `FIREBASE_API_KEY`, `FIREBASE_APP_ID` | Datos de la app web del paso 4. |
| `FIREBASE_AUTH_DOMAIN` | Opcional; por defecto `PROYECTO.firebaseapp.com`. |
| `RIMAY_INVITE_CODE` | Si se define, cada cuenta nueva debe dar este código la primera vez que entra. **Defínelo en cualquier despliegue público**; sin él, cualquiera puede crear una cuenta. |
| `RIMAY_ADMINS` | Correos (separados por comas) que pueden leer `/api/admin/logs` y `/api/admin/feedback`. |

Para desarrollo local con los emuladores de Firebase, define `FIREBASE_AUTH_EMULATOR_HOST` y `FIRESTORE_EMULATOR_HOST`; la pantalla de acceso se conecta sola al emulador de Auth.

## Almacenamiento de la biblioteca

Los textos extraídos y sus traducciones se guardan en Firestore, por fragmentos. El archivo original no se conserva. Cada documento solo es visible para la cuenta que lo subió. Gemini requiere una clave para traducir y responder preguntas.

## Desplegar todo en Google Cloud con GPU

La interfaz, la API y los modelos se ejecutan juntos en un servicio de Cloud Run. El contenedor instala PyTorch con CUDA 12.8, además de cuBLAS y cuDNN para Faster Whisper. Cloud Run proporciona la GPU NVIDIA L4 y sus controladores. Los pesos de los modelos públicos se descargan durante la construcción de la imagen.

Necesitas un proyecto de Google Cloud con facturación habilitada, `gcloud` configurado y permisos de Cloud Run/Cloud Build. La GPU L4 requiere como mínimo 4 CPU y 16 GiB de memoria. La configuración siguiente limita el servicio a una instancia, permite escalar a cero y desactiva redundancia zonal para reducir el costo. La GPU se factura mientras la instancia está activa.

Guarda la clave de Gemini en Secret Manager (puedes crear el secreto en la consola de Google Cloud) y otorga a la cuenta de servicio de Cloud Run el rol `roles/secretmanager.secretAccessor` sobre ese secreto. Luego, desde la raíz del repositorio:

```sh
gcloud run deploy rimay \
  --source prototipo_quechua \
  --region us-central1 \
  --cpu 4 --memory 16Gi \
  --gpu 1 --gpu-type nvidia-l4 \
  --no-cpu-throttling \
  --min 0 --max 1 --concurrency 1 \
  --timeout 300 \
  --no-gpu-zonal-redundancy \
  --set-secrets GEMINI_API_KEY=rimay-gemini-api-key:latest \
  --allow-unauthenticated
```

Reemplaza `rimay-gemini-api-key` por el secreto de tu proyecto. El servicio publica el frontend y la API en la misma URL de Cloud Run. Con `--allow-unauthenticated` cualquiera puede llegar a la pantalla de acceso: define `RIMAY_INVITE_CODE` y las variables de Firebase (ver [Cuentas](#cuentas-historial-valoraciones-y-registros-firebase)) con `--update-env-vars`. Cloud Run puede pedir habilitar APIs, permisos adicionales o cuota de GPU la primera vez. Si quieres reducir gastos al terminar la hackatón, elimina el servicio con `gcloud run services delete rimay --region us-central1`.

## Operación

- `GET /healthz` comprueba que el servidor responde. Para medir el tiempo de carga y la calidad, prueba un turno completo en ambos sentidos.
- El servicio limita el audio a 20 segundos y 2 MiB por turno. Las traducciones se leen automáticamente de forma predeterminada. El botón **Escuchar** reutiliza el audio guardado en la pestaña y también funciona si la lectura automática está desactivada o el navegador la bloquea.
- La biblioteca admite PDF con texto seleccionable de hasta 20 páginas o 12 MB y DOCX de hasta 12 MB (120 000 caracteres extraídos). El texto y la traducción se guardan localmente hasta que se eliminen; el archivo original no se conserva. Gemini procesa el texto para traducir y contestar. El MVP todavía no hace OCR ni ofrece revisión humana de traducciones.
- Escala aumentando `--max-instances` solo después de revisar cuota y costos. Mantén concurrencia 1 para evitar competir por la GPU. La primera solicitud de una instancia nueva incluye la carga de los modelos.
- Revisa los términos de los modelos antes de usar el servicio comercialmente. NLLB y MMS declaran CC BY-NC 4.0.
