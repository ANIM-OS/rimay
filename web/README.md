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

## Almacenamiento de la biblioteca

Los textos extraídos y sus traducciones se guardan en SQLite en `data/documents.sqlite3`, o en la carpeta indicada por `RIMAY_DATA_DIR`. El archivo original no se conserva. La biblioteca no tiene autenticación: cualquier persona con acceso al servidor puede ver y eliminar los documentos. Gemini requiere una clave para traducir y responder preguntas.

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

Reemplaza `rimay-gemini-api-key` por el secreto de tu proyecto. El servicio publica el frontend y la API en la misma URL de Cloud Run. Con `--allow-unauthenticated`, cualquier visitante puede acceder a los documentos; el almacenamiento local de Cloud Run es temporal y no se comparte entre instancias. Cloud Run puede pedir habilitar APIs, permisos adicionales o cuota de GPU la primera vez. Si quieres reducir gastos al terminar la hackatón, elimina el servicio con `gcloud run services delete rimay --region us-central1`.

## Operación

- `GET /healthz` comprueba que el servidor responde. Para medir el tiempo de carga y la calidad, prueba un turno completo en ambos sentidos.
- El servicio limita el audio a 20 segundos y 2 MiB por turno. Las traducciones se leen automáticamente de forma predeterminada. El botón **Escuchar** reutiliza el audio guardado en la pestaña y también funciona si la lectura automática está desactivada o el navegador la bloquea.
- La biblioteca admite PDF con texto seleccionable de hasta 20 páginas o 12 MB y DOCX de hasta 12 MB (120 000 caracteres extraídos). El texto y la traducción se guardan localmente hasta que se eliminen; el archivo original no se conserva. Gemini procesa el texto para traducir y contestar. El MVP todavía no hace OCR ni ofrece revisión humana de traducciones.
- Escala aumentando `--max-instances` solo después de revisar cuota y costos. Mantén concurrencia 1 para evitar competir por la GPU. La primera solicitud de una instancia nueva incluye la carga de los modelos.
- Revisa los términos de los modelos antes de usar el servicio comercialmente. NLLB y MMS declaran CC BY-NC 4.0.
