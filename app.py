"""Prueba local de conversación por turnos español / quechua."""
import argparse
from dataclasses import dataclass
import queue
import threading

import numpy as np

if __package__:
    from .models_core import ASR_MODELS, RATE, SPANISH_VOICE, TRANSLATORS, TTS_MODELS, Models
else:
    from models_core import ASR_MODELS, RATE, SPANISH_VOICE, TRANSLATORS, TTS_MODELS, Models


TURN_HINT = "Mantén Q para quechua o E para español. Suelta la tecla para terminar."
RECORDING_KEYS = {"q": "qu", "e": "es"}


@dataclass
class Speech:
    text: str
    voice: str
    audio: tuple[np.ndarray, int] | None = None


class App:
    def __init__(self, root):
        import sounddevice as sd
        import tkinter as tk
        from tkinter import ttk

        self.audio = sd
        self.root = root
        self.root.title("Conversación español / quechua · Prototipo")
        self.root.geometry("1050x700")
        self.models = Models()
        self.events = queue.Queue()
        self.stream = None
        self.frames = []
        self.recording = None
        self.recording_key = None
        self.held_keys = set()
        self.pending_releases = {}
        self.busy = False
        self.asr_choice = tk.StringVar(value=next(iter(ASR_MODELS)))
        self.voice_choice = tk.StringVar(value=next(iter(TTS_MODELS)))
        self.translator_choice = tk.StringVar(value=next(iter(TRANSLATORS)))
        self.quechua_audio = tk.BooleanVar(value=True)
        self.spanish_audio = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value=TURN_HINT)

        controls = ttk.Frame(root, padding=10)
        controls.pack(fill="x")
        ttk.Label(controls, text="STT quechua:").pack(side="left")
        ttk.Combobox(controls, textvariable=self.asr_choice, values=list(ASR_MODELS), state="readonly", width=22).pack(side="left", padx=5)
        ttk.Label(controls, text="Voz quechua:").pack(side="left")
        ttk.Combobox(controls, textvariable=self.voice_choice, values=list(TTS_MODELS), state="readonly", width=18).pack(side="left", padx=5)
        ttk.Checkbutton(controls, text="Audio automático en quechua", variable=self.quechua_audio).pack(side="left", padx=8)
        ttk.Checkbutton(controls, text="Audio automático en español", variable=self.spanish_audio).pack(side="left", padx=8)
        translation_controls = ttk.Frame(root, padding=(10, 0, 10, 0))
        translation_controls.pack(fill="x")
        ttk.Label(translation_controls, text="Traductor").pack(side="left")
        ttk.Combobox(translation_controls, textvariable=self.translator_choice, values=list(TRANSLATORS),
                     state="readonly", width=20).pack(side="left", padx=5)
        panels = ttk.Frame(root, padding=10)
        panels.pack(fill="both", expand=True)
        self.outputs = {}
        for col, (lang, title) in enumerate((("qu", "QUECHUA · Q"), ("es", "ESPAÑOL · E"))):
            panel = ttk.LabelFrame(panels, text=title, padding=8)
            panel.grid(row=0, column=col, sticky="nsew", padx=5)
            panels.columnconfigure(col, weight=1, uniform="panels")
            text = tk.Text(panel, wrap="word", font=("Arial", 15), state="disabled")
            text.pack(fill="both", expand=True)
            self.outputs[lang] = text
            ttk.Button(panel, text="Hablar / terminar", command=lambda l=lang: self.toggle(l)).pack(fill="x", pady=(8, 0))
        panels.rowconfigure(0, weight=1)
        footer = ttk.Frame(root, padding=10)
        footer.pack(fill="x")
        self.clear_button = ttk.Button(footer, text="Limpiar conversación", command=self.clear_conversation)
        self.clear_button.pack(side="right", padx=(10, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=800).pack(side="left", fill="x", expand=True)
        root.bind("<KeyPress>", self.key_press)
        root.bind("<KeyRelease>", self.key_release)
        root.bind("<FocusOut>", lambda _: root.after_idle(self.check_focus))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def key_press(self, event):
        key = event.keycode
        language = RECORDING_KEYS.get(event.keysym.lower())
        if language is None and key not in self.held_keys:
            return
        if self.busy and key not in self.held_keys:
            return "break"
        pending = self.pending_releases.pop(key, None)
        if pending is not None:
            self.root.after_cancel(pending)
        if key not in self.held_keys:
            self.held_keys.add(key)
            self.start(language, key)
        return "break"

    def key_release(self, event):
        key = event.keycode
        if key not in self.held_keys:
            return
        # X11 auto-repeat can send a release followed immediately by a press.
        if key not in self.pending_releases:
            self.pending_releases[key] = self.root.after(35, self.finish_key_release, key)
        return "break"

    def finish_key_release(self, key):
        self.pending_releases.pop(key, None)
        self.held_keys.discard(key)
        if self.recording_key == key:
            self.stop()

    def check_focus(self):
        # A ttk dropdown can own focus through a Tcl widget with no Python wrapper.
        focus_path = str(self.root.tk.call("focus", "-displayof", self.root._w))
        if focus_path and "popdown" not in focus_path.split("."):
            return
        for pending in self.pending_releases.values():
            self.root.after_cancel(pending)
        self.pending_releases.clear()
        self.held_keys.clear()
        if self.recording_key is not None:
            self.stop()

    def toggle(self, language):
        if self.recording == language and self.recording_key is None:
            self.stop()
        else:
            self.start(language)

    def start(self, language, key=None):
        if self.busy or self.recording is not None:
            return
        self.frames = []
        try:
            self.stream = self.audio.InputStream(samplerate=RATE, channels=1, dtype="float32", callback=self.capture)
            self.stream.start()
        except Exception as exc:
            self.stream = None
            self.status.set(f"No se pudo iniciar el micrófono: {exc}")
            return
        self.recording = language
        self.recording_key = key
        self.clear_button.state(["disabled"])
        instruction = "Suelta la tecla para terminar." if key is not None else "Vuelve a pulsar el botón para terminar."
        self.status.set(f"Grabando {'quechua' if language == 'qu' else 'español'}… {instruction}")

    def capture(self, indata, frames, time, status):
        self.frames.append(indata.copy())

    def stop(self):
        language = self.recording
        self.recording = None
        self.recording_key = None
        self.stream.stop()
        self.stream.close()
        self.stream = None
        if not self.frames:
            self.clear_button.state(["!disabled"])
            self.status.set("No se capturó audio. Comprueba el micrófono e inténtalo de nuevo.")
            return
        audio = np.concatenate(self.frames).reshape(-1)
        self.busy = True
        self.frames.clear()
        self.status.set("Transcribiendo…")
        if language == "qu":
            voice, autoplay = SPANISH_VOICE, self.spanish_audio.get()
        else:
            voice = TTS_MODELS[self.voice_choice.get()]
            autoplay = self.quechua_audio.get()
        translator = self.translator_choice.get()
        threading.Thread(
            target=self.process,
            args=(audio, language, ASR_MODELS[self.asr_choice.get()], translator, voice, autoplay),
            daemon=True,
        ).start()

    def process(self, audio, language, asr, translator, voice, autoplay):
        source = "quechua" if language == "qu" else "español"
        stage = f"Reconocimiento de {source}"
        try:
            original = self.models.transcribe(audio, language, asr)
            if not original:
                raise ValueError("No se reconoció ninguna frase. Intenta hablar más cerca del micrófono.")
            self.events.put(("original", language, original))
            stage = f"Traducción con {translator}"
            self.events.put(("status", f"Traduciendo con {translator}…"))
            translated = self.models.translate(original, language, TRANSLATORS[translator])
            speech = Speech(translated, voice)
            self.events.put(("result", language, speech))
            if autoplay:
                stage = "Audio de la traducción"
                self.play(speech)
            self.events.put(("done",))
        except Exception as exc:
            self.events.put(("error", f"{stage}: {exc}"))

    def replay(self, speech):
        if self.busy or self.recording is not None:
            return
        self.busy = True
        self.clear_button.state(["disabled"])
        threading.Thread(target=self.play_replay, args=(speech,), daemon=True).start()

    def play_replay(self, speech):
        try:
            self.play(speech)
            self.events.put(("done",))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def play(self, speech):
        if speech.audio is None:
            self.events.put(("status", "Generando audio…"))
            speech.audio = self.models.synthesize(speech.text, speech.voice)
        self.events.put(("status", "Reproduciendo traducción…"))
        self.audio.play(*speech.audio)
        self.audio.wait()

    def append(self, language, label, value, speech=None):
        from tkinter import ttk

        widget = self.outputs[language]
        widget.configure(state="normal")
        widget.insert("end", label)
        if speech is not None:
            button = ttk.Button(widget, text="Escuchar", command=lambda: self.replay(speech))
            widget.window_create("end", window=button, padx=8, align="center")
        widget.insert("end", f"\n{value}\n\n")
        widget.see("end")
        widget.configure(state="disabled")

    def clear_conversation(self):
        for widget in self.outputs.values():
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.configure(state="disabled")
        self.frames.clear()
        self.status.set(f"Conversación limpia. {TURN_HINT}")

    def poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "original":
                    _, language, original = event
                    self.append(language, "Original", original)
                elif event[0] == "result":
                    _, language, speech = event
                    target = "es" if language == "qu" else "qu"
                    self.append(target, "Traducción", speech.text, speech)
                elif event[0] == "status":
                    self.status.set(event[1])
                elif event[0] == "error":
                    self.busy = False
                    self.clear_button.state(["!disabled"])
                    self.status.set(f"Error: {event[1]}")
                elif event[0] == "done":
                    self.busy = False
                    self.clear_button.state(["!disabled"])
                    self.status.set(f"Listo. {TURN_HINT}")
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def close(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
        self.audio.stop()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--translate", metavar="TEXTO", help="Prueba la traducción sin micrófono ni ventana")
    parser.add_argument("--from", dest="language", choices=("es", "qu"), default="es")
    parser.add_argument("--engine", choices=tuple(TRANSLATORS.values()), default="nllb")
    args = parser.parse_args()
    if args.translate is not None:
        print(Models().translate(args.translate, args.language, args.engine))
        return

    import tkinter as tk

    App(tk.Tk()).root.mainloop()


if __name__ == "__main__":
    main()
