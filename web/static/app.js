"use strict";

const status = document.querySelector("#status");
const records = [...document.querySelectorAll(".record")];
const clear = document.querySelector("#clear");
const autoplay = document.querySelector("#autoplay");
const names = {qu: "quechua", es: "español"};
const audioURLs = new Set();
const placeholders = Object.entries(names).map(([language, name]) => {
    const history = document.querySelector("#history-" + language);
    return [history, "Aquí aparecerán tus frases en " + name + "."];
});
const savedList = document.querySelector("#saved-list");
const savedEmpty = document.querySelector("#saved-empty");
let conversationId = null;
let turn = null;
let busy = false;
let playing = null;
let maxSeconds = 20;

function announce(text, error = false) {
    status.textContent = text;
    status.classList.toggle("error", error);
}

function updateControls() {
    clear.disabled = busy || Boolean(turn);
    for (const button of records) {
        const language = button.dataset.language;
        const active = turn?.language === language;
        button.disabled = busy || Boolean(turn && !active);
        button.setAttribute("aria-pressed", String(active));
        button.querySelector(".record-label").textContent = active ? "Terminar turno" : "Hablar en " + names[language];
    }
}

async function request(url, options) {
    const response = await fetch(url, { ...options, signal: AbortSignal.timeout(110000) });
    if (response.status === 401) {
        location.href = "/login";
        throw new Error("Tu sesión terminó. Inicia sesión de nuevo.");
    }
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === "string" ? body.detail : "No se pudo completar la solicitud.");
    }
    return response;
}

function postMessage(url, language, text) {
    return request(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({language, text}),
    });
}

function append(language, text, translation = false, meta = null) {
    const history = document.querySelector("#history-" + language);
    history.querySelector(".empty")?.remove();
    const article = document.createElement("article");
    article.className = "message";
    const head = document.createElement("div");
    head.className = "message-head";
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = translation ? "Traducción" : "Original";
    head.append(label);
    let play;
    if (translation) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "listen";
        button.textContent = "Escuchar";
        button.setAttribute("aria-label", "Escuchar traducción en " + names[language]);
        let audio;
        play = async () => {
            button.disabled = true;
            try {
                if (!audio) {
                    announce("Generando audio…");
                    const response = await postMessage("/api/speech", language, text);
                    const url = URL.createObjectURL(await response.blob());
                    audioURLs.add(url);
                    audio = new Audio(url);
                    audio.controls = true;
                    audio.style.width = "100%";
                }
                playing?.pause();
                playing = audio;
                audio.currentTime = 0;
                await audio.play();
                announce("Traducción lista.");
            } catch (error) {
                if (error.name === "NotAllowedError" && audio) {
                    article.append(audio);
                    announce("El navegador bloqueó el audio automático. Pulsa Escuchar para reproducirlo.");
                } else {
                    announce("La traducción está lista, pero falló el audio. Pulsa Escuchar para reintentar.", true);
                }
            } finally {
                button.disabled = false;
            }
        };
        button.addEventListener("click", async () => {
            if (turn || busy) return;
            busy = true;
            updateControls();
            try {
                await play();
            } finally {
                busy = false;
                updateControls();
            }
        });
        head.append(button);
        if (meta?.messageId) head.append(feedbackButtons(meta));
    }
    const body = document.createElement("p");
    body.textContent = text;
    article.append(head, body);
    history.append(article);
    history.scrollTop = history.scrollHeight;
    return play;
}

function feedbackButtons(meta) {
    // 👍 / 👎 sobre la traducción; pulsar de nuevo el mismo botón retira la valoración.
    const group = document.createElement("span");
    group.className = "feedback";
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Valorar esta traducción");
    let current = meta.feedback ?? null;
    const buttons = {};
    const paint = () => {
        for (const [rating, button] of Object.entries(buttons)) button.setAttribute("aria-pressed", String(current === rating));
    };
    for (const [rating, symbol, label] of [["like", "👍", "Buena traducción"], ["dislike", "👎", "Mala traducción"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "rate";
        button.textContent = symbol;
        button.title = label;
        button.setAttribute("aria-label", label);
        button.addEventListener("click", async () => {
            const next = current === rating ? null : rating;
            for (const other of Object.values(buttons)) other.disabled = true;
            try {
                await request("/api/feedback", {
                    method: "POST",
                    headers: {"Content-Type": "application/json"},
                    body: JSON.stringify({conversation_id: meta.conversationId, message_id: meta.messageId, rating: next}),
                });
                current = next;
                paint();
                announce(next ? "Gracias, registramos tu valoración." : "Valoración retirada.");
            } catch (error) {
                announce(error.message, true);
            } finally {
                for (const other of Object.values(buttons)) other.disabled = false;
            }
        });
        buttons[rating] = button;
        group.append(button);
    }
    paint();
    return group;
}

async function translate(language, text) {
    append(language, text);
    announce("Traduciendo…");
    const response = await request("/api/translate", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({language, text, conversation_id: conversationId}),
    });
    const result = await response.json();
    if (result.conversation_id) conversationId = result.conversation_id;
    const play = append(result.language, result.text, true,
        result.message_id ? {conversationId, messageId: result.message_id} : null);
    refreshSaved();
    announce("Traducción lista.");
    if (autoplay.checked) await play();
}

function microphoneError(error, streamOpened) {
    if (streamOpened) {
        return "El micrófono se abrió, pero la grabación no inició (" + (error.name || "error desconocido") + ").";
    }
    switch (error.name) {
    case "NotAllowedError":
    case "SecurityError":
        return "El micrófono está bloqueado. Abre Rimay en una pestaña y permite Micrófono en los permisos del sitio.";
    case "NotFoundError":
    case "OverconstrainedError":
        return "El navegador no encontró un micrófono disponible. Revisa la entrada de audio del sistema o conecta uno.";
    case "NotReadableError":
    case "AbortError":
        return "El navegador no pudo usar el micrófono. Comprueba que funcione en Sonido → Entrada y cierra otras apps que lo estén grabando.";
    default:
        return "No se pudo abrir el micrófono (" + (error.name || "error desconocido") + "). Intenta de nuevo.";
    }
}

async function start(language, key = null) {
    if (turn || busy) return;
    if (!window.isSecureContext) {
        announce("Abre Rimay en http://localhost:8080 desde este equipo o mediante HTTPS para usar el micrófono.", true);
        return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
        announce("Esta vista del navegador no admite grabación. Abre Rimay en una pestaña de tu navegador.", true);
        return;
    }
    playing?.pause();
    const current = {language, key};
    turn = current;
    updateControls();
    announce("Activando micrófono…");
    let stream;
    try {
        stream = await navigator.mediaDevices.getUserMedia({audio: true});
        if (turn !== current) {
            stream.getTracks().forEach(track => track.stop());
            return;
        }
        const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find(
            type => MediaRecorder.isTypeSupported?.(type),
        );
        const recorder = mimeType ? new MediaRecorder(stream, {mimeType}) : new MediaRecorder(stream);
        const chunks = [];
        current.recorder = recorder;
        recorder.ondataavailable = event => {
            if (event.data.size) chunks.push(event.data);
        };
        recorder.onerror = () => {
            if (turn !== current) return;
            clearTimeout(current.timer);
            stream.getTracks().forEach(track => track.stop());
            turn = null;
            updateControls();
            announce("No se pudo grabar audio.", true);
        };
        recorder.onstop = async () => {
            stream.getTracks().forEach(track => track.stop());
            if (turn !== current) return;
            clearTimeout(current.timer);
            turn = null;
            busy = true;
            updateControls();
            announce("Reconociendo voz…");
            try {
                const blob = new Blob(chunks, {type: recorder.mimeType});
                const response = await request("/api/transcribe?language=" + language, {method: "POST", body: blob});
                await translate(language, (await response.json()).text);
            } catch (error) {
                announce(error.message, true);
            } finally {
                busy = false;
                updateControls();
            }
        };
        recorder.start();
        current.timer = setTimeout(stop, (maxSeconds - 1) * 1000);
        announce("Grabando en " + names[language] + "…");
    } catch (error) {
        stream?.getTracks().forEach(track => track.stop());
        if (turn === current) {
            turn = null;
            updateControls();
            announce(microphoneError(error, Boolean(stream)), true);
        }
    }
}

function stop() {
    if (!turn) return;
    if (turn.recorder?.state === "recording") turn.recorder.stop();
    else if (!turn.recorder) {
        turn = null;
        updateControls();
        announce("Pulsa de nuevo cuando el micrófono esté listo.");
    }
}

for (const button of records) {
    button.addEventListener("click", () => {
        if (turn?.language === button.dataset.language) stop();
        else start(button.dataset.language);
    });
}
const keys = {KeyQ: "qu", KeyE: "es"};
document.addEventListener("keydown", event => {
    if (!keys[event.code] || event.repeat || event.ctrlKey || event.metaKey || event.altKey ||
        event.target.closest?.("input, textarea, select, [contenteditable]")) return;
    event.preventDefault();
    start(keys[event.code], event.code);
});
document.addEventListener("keyup", event => {
    if (turn?.key === event.code) stop();
});
window.addEventListener("blur", () => {
    if (turn?.key && turn.recorder) stop();
});
function resetConversation() {
    conversationId = null;
    playing?.pause();
    playing = null;
    for (const url of audioURLs) URL.revokeObjectURL(url);
    audioURLs.clear();
    for (const [history, text] of placeholders) {
        const empty = document.createElement("p");
        empty.className = "empty";
        empty.textContent = text;
        history.replaceChildren(empty);
    }
}

clear.addEventListener("click", () => {
    resetConversation();
    announce("Nueva conversación lista.");
});

async function refreshSaved() {
    try {
        const items = await (await request("/api/conversations")).json();
        savedEmpty.hidden = items.length > 0;
        savedList.replaceChildren(...items.map(item => {
            const row = document.createElement("li");
            const open = document.createElement("button");
            open.type = "button";
            open.className = "saved-open";
            const title = document.createElement("strong");
            title.textContent = item.title;
            const meta = document.createElement("small");
            meta.textContent = new Date(item.updated_at).toLocaleString("es", {dateStyle: "medium", timeStyle: "short"});
            open.append(title, meta);
            open.addEventListener("click", () => openConversation(item.id));
            const remove = document.createElement("button");
            remove.type = "button";
            remove.className = "link-button";
            remove.textContent = "Borrar";
            remove.setAttribute("aria-label", "Borrar la conversación " + item.title);
            remove.addEventListener("click", () => deleteConversation(item.id));
            row.append(open, remove);
            return row;
        }));
    } catch (error) {
        announce(error.message, true);
    }
}

async function openConversation(id) {
    if (turn || busy) return;
    try {
        const data = await (await request("/api/conversations/" + id)).json();
        resetConversation();
        conversationId = data.id;
        for (const [history] of placeholders) history.querySelector(".empty")?.remove();
        for (const message of data.messages) {
            append(message.language, message.text, message.kind === "translation",
                {conversationId: data.id, messageId: message.id, feedback: message.feedback});
        }
        announce("Conversación cargada. Puedes seguir hablando en ella.");
        document.querySelector("#conversacion").scrollIntoView({behavior: "smooth"});
    } catch (error) {
        announce(error.message, true);
    }
}

async function deleteConversation(id) {
    if (!window.confirm("¿Borrar esta conversación guardada? No se puede deshacer.")) return;
    try {
        await request("/api/conversations/" + id, {method: "DELETE"});
        if (conversationId === id) resetConversation();
        await refreshSaved();
        announce("Conversación borrada.");
    } catch (error) {
        announce(error.message, true);
    }
}

document.querySelector("#logout").addEventListener("click", async () => {
    await fetch("/api/auth/logout", {method: "POST"}).catch(() => {});
    location.href = "/login";
});
request("/api/auth/me")
    .then(response => response.json())
    .then(data => {
        document.querySelector("#user-name").textContent = data.user ? "Sesión: " + (data.user.email || data.user.name || "") : "";
    })
    .catch(() => {});
refreshSaved();
request("/api/config")
    .then(response => response.json())
    .then(config => {
        maxSeconds = config.max_seconds;
        document.querySelector("#engine").textContent = config.engine === "gemini"
            ? "Gemini recibe la transcripción para traducirla."
            : "La traducción se procesa en este servidor con NLLB.";
    })
    .catch(() => announce("No se pudo consultar la configuración del servidor.", true));
