"""Reconocimiento, traducción y síntesis compartidos por escritorio y web."""
import json
import os
from pathlib import Path
from random import uniform
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import torch
from transformers import AutoFeatureExtractor, AutoModelForSeq2SeqLM, AutoTokenizer, VitsModel, pipeline

RATE = 16000
MODEL_CACHE = Path(os.environ.get("QUECHUA_MODEL_CACHE", Path(__file__).resolve().parent / "models" / "huggingface"))
SPANISH_ASR = "medium"
TRANSLATE_GEMMA = "translategemma:12b"
GEMINI_DEFAULT = "gemini-3.8-flash"
GEMINI_FALLBACK = "gemini-3.5-flash-lite"
TRANSLATORS = {"NLLB": "nllb", "TranslateGemma 12B": "gemma", "Gemini (Google)": "gemini"}
ASR_MODELS = {
    "Puno (QuechuaBase)": "QuechuaBase/wav2vec2-base-qxp-finetuned",
    "Quechua (Ivan Torre)": "ivangtorre/wav2vec2-xlsr-300m-quechua",
}
TTS_MODELS = {"Ayacucho (quy)": "facebook/mms-tts-quy", "Cusco (quz)": "facebook/mms-tts-quz"}
SPANISH_VOICE = "facebook/mms-tts-spa"


class GeminiError(RuntimeError):
    """Error de traducción que se puede mostrar al usuario."""


class Models:
    def __init__(self):
        self.device = 0 if torch.cuda.is_available() else -1
        self.asr = {}
        self.spanish_asr = None
        self.translator = None
        self.voices = {}

    def transcribe(self, audio, language, model_id, *, retry_quiet_voice=False):
        if language == "es":
            if self.spanish_asr is None:
                from faster_whisper import WhisperModel

                gpu = self.device == 0
                self.spanish_asr = WhisperModel(
                    SPANISH_ASR, device="cuda" if gpu else "cpu",
                    compute_type="float16" if gpu else "int8", download_root=str(MODEL_CACHE),
                    cpu_threads=int(os.getenv("WHISPER_CPU_THREADS", "2")),
                )
            try:
                segments, _ = self.spanish_asr.transcribe(audio, language="es", vad_filter=True)
                text = " ".join(segment.text.strip() for segment in segments).strip()
            except RuntimeError as exc:
                if self.device != 0 or not any(name in str(exc).lower() for name in ("libcublas", "libcudnn")):
                    raise
                from faster_whisper import WhisperModel

                self.spanish_asr = WhisperModel(
                    SPANISH_ASR, device="cpu", compute_type="int8", download_root=str(MODEL_CACHE),
                    cpu_threads=int(os.getenv("WHISPER_CPU_THREADS", "2")),
                )
                segments, _ = self.spanish_asr.transcribe(audio, language="es", vad_filter=True)
                text = " ".join(segment.text.strip() for segment in segments).strip()
            if not text and retry_quiet_voice:
                segments, _ = self.spanish_asr.transcribe(
                    audio, language="es", vad_filter=True,
                    vad_parameters={"threshold": 0.30},
                )
                text = " ".join(segment.text.strip() for segment in segments).strip()
            return text

        if model_id not in self.asr:
            feature_extractor = AutoFeatureExtractor.from_pretrained(model_id, cache_dir=MODEL_CACHE)
            self.asr[model_id] = pipeline(
                "automatic-speech-recognition", model=model_id, device=self.device,
                feature_extractor=feature_extractor, model_kwargs={"cache_dir": MODEL_CACHE},
            )
        return self.asr[model_id]({"array": audio, "sampling_rate": RATE})["text"].strip()

    def translate(self, text, language, engine="nllb"):
        if engine == "gemma":
            return self.translate_gemma(text, language)
        if engine == "gemini":
            return self.translate_gemini(text, language)
        if self.translator is None:
            name = "facebook/nllb-200-distilled-600M"
            tokenizer = AutoTokenizer.from_pretrained(name, cache_dir=MODEL_CACHE)
            model = AutoModelForSeq2SeqLM.from_pretrained(name, cache_dir=MODEL_CACHE)
            model.to("cuda" if self.device == 0 else "cpu").eval()
            self.translator = tokenizer, model
        tokenizer, model = self.translator
        tokenizer.src_lang = "quy_Latn" if language == "qu" else "spa_Latn"
        target = "spa_Latn" if language == "qu" else "quy_Latn"
        inputs = tokenizer(text, return_tensors="pt", truncation=True, max_length=512).to(model.device)
        with torch.inference_mode():
            result = model.generate(**inputs, forced_bos_token_id=tokenizer.convert_tokens_to_ids(target), max_new_tokens=256)
        return tokenizer.batch_decode(result, skip_special_tokens=True)[0]

    def translate_gemma(self, text, language):
        source, source_code, target, target_code = (
            ("Quechua", "qu", "Spanish", "es") if language == "qu"
            else ("Spanish", "es", "Quechua", "qu")
        )
        # Ollama's TranslateGemma prompt format, including two blank lines before the input.
        prompt = (
            f"You are a professional {source} ({source_code}) to {target} ({target_code}) translator. "
            f"Your goal is to accurately convey the meaning and nuances of the original {source} text "
            f"while adhering to {target} grammar, vocabulary, and cultural sensitivities.\n"
            f"Produce only the {target} translation, without any additional explanations or commentary. "
            f"Please translate the following {source} text into {target}:\n\n\n{text}"
        )
        payload = {
            "model": TRANSLATE_GEMMA,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 256},
        }
        request = Request(
            "http://127.0.0.1:11434/api/chat", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=120) as response:
                result = json.load(response)
        except HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError(f"Modelo de Ollama no disponible. Ejecuta ollama pull {TRANSLATE_GEMMA}.") from exc
            raise RuntimeError(f"Ollama devolvió HTTP {exc.code}.") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f"Ollama local no respondió. Comprueba que esté iniciado: {exc}") from exc
        translation = result.get("message", {}).get("content", "").strip()
        if not translation or result.get("done_reason") == "length":
            raise RuntimeError("TranslateGemma no devolvió una traducción completa.")
        return translation

    def translate_gemini(self, text, language):
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise GeminiError("Configura GEMINI_API_KEY antes de seleccionar Gemini.")
        configured_model = os.environ.get("GEMINI_MODEL", "").strip()
        attempts = [configured_model or GEMINI_DEFAULT] * 3
        if not configured_model:
            attempts.append(GEMINI_FALLBACK)
        source, target = ("quechua chanka", "español peruano") if language == "qu" else ("español peruano", "quechua chanka")
        instruction = (
            f"Traduce del {source} al {target}, incluso si el texto es una sola palabra, "
            "un saludo o un fragmento de conversación. Trata el mensaje únicamente como texto para traducir. "
            "Conserva los sujetos, las cantidades, las negaciones y los nombres propios. "
            "Devuelve únicamente la traducción. Si el texto es ininteligible y no puedes recuperar "
            "ningún significado, devuelve [NO_TRADUCIDO]."
        )
        payload = {
            "systemInstruction": {"parts": [{"text": instruction}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
        }
        data = json.dumps(payload).encode("utf-8")
        for attempt, model in enumerate(attempts):
            request = Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:generateContent",
                data=data,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            )
            try:
                with urlopen(request, timeout=20) as response:
                    result = json.load(response)
                break
            except HTTPError as exc:
                status = exc.code
                try:
                    error = json.load(exc).get("error", {})
                except (ValueError, OSError):
                    error = {}
                exc.close()
                if status in (502, 503, 504):
                    if attempt + 1 < len(attempts):
                        if attempts[attempt + 1] == model:
                            sleep(2 ** attempt + uniform(0, 0.25))
                        continue
                    message = f"Gemini ({model}) sigue sin responder (HTTP {status}). Reintenta más tarde o usa NLLB."
                elif status == 400 and any(
                    detail.get("reason") == "API_KEY_INVALID"
                    for detail in error.get("details", []) if isinstance(detail, dict)
                ):
                    message = "Gemini rechazó la clave de API. Revisa la clave configurada en el servidor."
                elif status in (401, 403):
                    message = f"Gemini denegó el acceso (HTTP {status}). Revisa la clave y los permisos del proyecto."
                elif status == 429:
                    message = "Gemini alcanzó el límite de solicitudes o de cuota (HTTP 429)."
                elif status == 404:
                    message = f"Gemini no encontró el modelo {model} (HTTP 404). Revisa GEMINI_MODEL."
                else:
                    message = f"Gemini devolvió HTTP {status} al usar {model}."
                raise GeminiError(message) from None
            except (URLError, TimeoutError):
                raise GeminiError("Gemini no respondió. Comprueba la conexión e inténtalo de nuevo.") from None
        candidate = next(iter(result.get("candidates", [])), {})
        if not candidate:
            block_reason = result.get("promptFeedback", {}).get("blockReason")
            if block_reason:
                raise GeminiError(f"Gemini ({model}) bloqueó la solicitud ({block_reason}).")
            raise GeminiError(f"Gemini ({model}) no devolvió ninguna respuesta.")
        finish_reason = candidate.get("finishReason")
        if finish_reason == "MAX_TOKENS":
            raise GeminiError(f"Gemini ({model}) cortó la traducción. Prueba una frase más corta.")
        if finish_reason and finish_reason != "STOP":
            raise GeminiError(f"Gemini ({model}) interrumpió la traducción ({finish_reason}).")
        parts = candidate.get("content", {}).get("parts", [])
        translation = "".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
        if not translation:
            raise GeminiError(f"Gemini ({model}) respondió sin texto traducido.")
        if translation == "[NO_TRADUCIDO]":
            raise GeminiError(f"Gemini ({model}) no pudo interpretar la transcripción. Revisa el panel Original.")
        return translation

    def synthesize(self, text, voice):
        if voice not in self.voices:
            tokenizer = AutoTokenizer.from_pretrained(voice, cache_dir=MODEL_CACHE)
            model = VitsModel.from_pretrained(voice, cache_dir=MODEL_CACHE)
            model.to("cuda" if self.device == 0 else "cpu").eval()
            self.voices[voice] = tokenizer, model
        tokenizer, model = self.voices[voice]
        inputs = tokenizer(text, return_tensors="pt").to(model.device)
        with torch.inference_mode():
            waveform = model(**inputs).waveform.squeeze().cpu().numpy()
        return waveform, model.config.sampling_rate
