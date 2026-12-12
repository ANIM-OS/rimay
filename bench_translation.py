"""Compara los traductores con las mismas entradas, sin micrófono."""

import argparse
from statistics import median
from time import perf_counter

from app import Models


CASES = (
    ("es", "perro", "Conservar el animal: allqu"),
    ("es", "gato", "Conservar el animal, no introducir un número"),
    ("es", "El perro está en la casa.", "Conservar el perro y la ubicación"),
    ("es", "¿Dónde está el mercado?", "Pregunta por la ubicación del mercado"),
    ("es", "No tengo dinero.", "Conservar la negación"),
    ("es", "Tengo tres perros.", "Conservar la cantidad y el animal"),
    ("qu", "allqu", "perro"),
    ("qu", "Allqu wasipi kachkan.", "El perro está en la casa"),
    ("qu", "Maypitaq qatu kachkan?", "¿Dónde está el mercado?"),
    ("qu", "Maymanta kanki?", "¿De dónde eres?"),
    ("qu", "Manam qullqiy kanchu.", "No tengo dinero"),
    ("qu", "Kimsa allquniyuq kani.", "Tengo tres perros"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", action="append", choices=("nllb", "gemma", "gemini"),
                        help="Motor que se va a probar. Puedes repetir esta opción.")
    args = parser.parse_args()
    models = Models()
    for engine in args.engine or ("nllb", "gemma"):
        start = perf_counter()
        models.translate("Hola.", "es", engine)
        print(f"\n{engine}: calentamiento {perf_counter() - start:.2f} s", flush=True)
        durations = []
        for language, text, expected in CASES:
            start = perf_counter()
            try:
                result = models.translate(text, language, engine)
            except RuntimeError as exc:
                print(f"[{language}] {text} → Error: {exc} | {expected}", flush=True)
                continue
            duration = perf_counter() - start
            durations.append(duration)
            print(f"[{language}] {text} → {result} ({duration:.2f} s) | {expected}", flush=True)
        if durations:
            print(f"Mediana en caliente: {median(durations):.2f} s ({len(durations)}/{len(CASES)} respuestas)", flush=True)


if __name__ == "__main__":
    main()
