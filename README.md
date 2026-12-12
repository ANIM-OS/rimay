# Rimay

Rimay es un prototipo de interpretación por turnos entre español y quechua. Incluye una interfaz web para conversar y una biblioteca para traducir documentos PDF o DOCX y hacer preguntas sobre su contenido.

## Inicio rápido

Requiere Python 3.12, FFmpeg y acceso a internet para instalar las dependencias y descargar los modelos.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-web.txt
.venv/bin/python -m web.fetch_models
# Configura GEMINI_API_KEY en el entorno para usar Gemini.
HF_HUB_OFFLINE=1 .venv/bin/python -m uvicorn web.server:app --port 8080
```

Abre http://localhost:8080. Consulta [la guía web](web/README.md) para conocer la configuración, la biblioteca y el despliegue.

Hay que iniciar sesión (Firebase Authentication: correo o Google) para usar Rimay. Cada cuenta ve solo sus propias conversaciones y documentos, que se guardan en Firestore, y puede valorar cada traducción con 👍 o 👎. Gemini procesa el texto cuando se usa para traducción o preguntas. Consulta [la guía web](web/README.md#cuentas-historial-valoraciones-y-registros-firebase) para configurar Firebase.

## Licencia y modelos

El código de este repositorio se distribuye bajo la [licencia MIT](LICENSE); sus autores conservan el copyright. Los modelos y servicios externos tienen licencias y condiciones propias: NLLB y MMS se distribuyen bajo CC BY-NC 4.0. Comprueba las licencias de cada modelo antes de utilizarlo. Los resultados pueden contener errores y las variantes del quechua requieren evaluación con hablantes.

## Aplicación de escritorio

# Prototipo de conversación quechua / español

La versión para navegador se llama **Rimay**. Consulta [cómo ejecutarla y desplegarla](web/README.md).

Prueba local para comparar reconocimiento, traducción y voz de modelos abiertos. Es una aplicación de escritorio en Python, pensada para comprobar modelos rápidamente en una computadora con micrófono y parlantes. No es todavía una aplicación web.

## Requisitos

- Python 3.10–3.12, Tkinter y PortAudio (en Debian/Ubuntu: `sudo apt install python3-tk libportaudio2`).
- Micrófono, parlantes, espacio en disco de varios GB e internet para descargar dependencias y los modelos que falten. La aplicación guarda los modelos en `prototipo_quechua/models/huggingface/`, una carpeta local excluida de Git.
- CPU o GPU CUDA; la primera carga y la inferencia en CPU pueden tardar bastante. No se garantiza un tiempo de respuesta determinado.

Desde la raíz del repositorio:

```bash
python3.12 -m venv prototipo_quechua/.venv
source prototipo_quechua/.venv/bin/activate
python -m pip install -r prototipo_quechua/requirements.txt
python prototipo_quechua/app.py
```

Si tu instalación de Python se llama de otra forma, sustituye `python3.12` por su ejecutable. En Windows activa el entorno con `prototipo_quechua\.venv\Scripts\activate`.

## Uso

1. Elige el modelo de reconocimiento y la voz de quechua en la parte superior.
2. Mantén **Q** mientras hablas en quechua o **E** mientras hablas en español. Suelta la tecla para terminar. Con el ratón, haz un clic en **Hablar / terminar** para empezar y otro después de hablar.
3. Al terminar el turno, el texto se transcribe y se traduce automáticamente. Usa **Escuchar** junto a cualquier traducción para reproducirla o volver a oírla. Las casillas de **Audio automático** controlan si la aplicación la lee al terminar el turno.
4. Usa frases breves y espera a que termine un turno antes de empezar otro. La ventana debe tener el foco para recibir las teclas.

La aplicación reutiliza los pesos guardados cada vez que arranca y descarga un modelo si falta en la caché. Si ya tienes los que vas a usar, puedes arrancar con `HF_HUB_OFFLINE=1 python prototipo_quechua/app.py` para usar solo los archivos locales. No hace falta configurar `HF_HUB_CACHE`.

En **Traductor** puedes elegir NLLB, TranslateGemma 12B o Gemini. Para usar TranslateGemma, inicia Ollama en otra terminal (`ollama serve` si no está corriendo) y ejecuta `ollama pull translategemma:12b` una sola vez. La app envía la transcripción al servidor local de Ollama.

Para probar únicamente la traducción, sin micrófono ni ventana:

```bash
python prototipo_quechua/app.py --from es --translate '¿Dónde está el mercado?'
python prototipo_quechua/app.py --engine gemma --from qu --translate 'Maypitaq qatu kachkan?'
python prototipo_quechua/bench_translation.py
```

La comparación muestra 12 casos en ambos sentidos y separa el calentamiento de la latencia de traducción. Las referencias son una guía para revisar el significado con hablantes.

En la prueba local con una RTX 5090, la mediana en caliente fue 0,02 s para NLLB y 0,07 s para TranslateGemma 12B. TranslateGemma cambió «El perro está en la casa» y tradujo `Allqu wasipi kachkan` como «Está lloviendo mucho». NLLB también falló en esos casos. NLLB sigue como opción inicial y TranslateGemma queda disponible para comparar. La muestra es pequeña y no mide calidad general.

### Gemini API

Al seleccionar **Gemini (Google)**, la app envía automáticamente a Google la transcripción de cada turno. La grabación, el reconocimiento de voz y la síntesis de voz se procesan localmente. Gemini requiere internet y una clave de Google AI Studio.

En Zsh, carga la clave sin mostrarla en pantalla ni incluirla en el historial:

```zsh
read -rs 'GEMINI_API_KEY?Nueva clave de Gemini: '
export GEMINI_API_KEY
HF_HUB_OFFLINE=1 python prototipo_quechua/app.py
```

Por defecto se usa `gemini-3.8-flash`. Puedes seleccionar otro modelo disponible con `GEMINI_MODEL`. Para comparar Gemini y NLLB con los 12 textos de prueba, ejecuta `python prototipo_quechua/bench_translation.py --engine nllb --engine gemini`.

Si Gemini devuelve HTTP 502, 503 o 504, la aplicación reintenta hasta dos veces. Si sigue fallando el modelo predeterminado, prueba `gemini-3.5-flash-lite` una vez. Fijar `GEMINI_MODEL` desactiva el cambio automático y mantiene los reintentos del modelo elegido.

## Modelos y límites

- Quechua STT: `QuechuaBase/wav2vec2-base-qxp-finetuned` (Puno) o `ivangtorre/wav2vec2-xlsr-300m-quechua`.
- Español STT: Faster Whisper `medium`, configurado para español y con filtro de voz. Usa CUDA con FP16 si está disponible y CPU con INT8 en otro caso.
- Traducción: `facebook/nllb-200-distilled-600M` (`quy_Latn` ↔ `spa_Latn`) o `translategemma:12b` por Ollama (`qu` ↔ `es`). El código `qu` es general y requiere comprobar la variante que produce el modelo.
- Voz quechua: `facebook/mms-tts-quy` o `facebook/mms-tts-quz`.
- Voz española: `facebook/mms-tts-spa`.

Los modelos seleccionables abarcan variantes diferentes; **no se ha establecido su compatibilidad ni calidad conjunta**. NLLB utiliza quechua ayacuchano y el modelo STT de QuechuaBase es de Puno: seleccionarlos juntos no implica precisión para esa variante. Es imprescindible evaluar las frases y voces con hablantes de la variante objetivo. La voz puede sonar robótica y la transcripción o traducción puede ser incorrecta. No usar para decisiones médicas, legales ni otros contextos de riesgo sin verificación humana.

NLLB y MMS TTS tienen licencia CC BY-NC 4.0; NLLB se publica como modelo de investigación, no para producción. Revisa las fichas y licencias de cada modelo antes de otro uso.
