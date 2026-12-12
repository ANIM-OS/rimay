"""Prepare exactly the model set used by the web service."""
from huggingface_hub import snapshot_download

from models_core import ASR_MODELS, MODEL_CACHE, SPANISH_ASR, SPANISH_VOICE, TTS_MODELS


def main():
    targets = {
        f"Systran/faster-whisper-{SPANISH_ASR}": ["*.json", "model.bin", "vocabulary.*"],
        next(iter(ASR_MODELS.values())): ["*.json", "model.safetensors"],
        SPANISH_VOICE: ["*.json", "model.safetensors"],
        TTS_MODELS["Ayacucho (quy)"]: ["*.json", "model.safetensors"],
        "facebook/nllb-200-distilled-600M": ["*.json", "sentencepiece.bpe.model", "pytorch_model.bin"],
    }
    for repo, files in targets.items():
        snapshot_download(repo, cache_dir=MODEL_CACHE, allow_patterns=files, token=False)


if __name__ == "__main__":
    main()
