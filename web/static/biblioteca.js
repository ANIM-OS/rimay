const $ = (selector) => document.querySelector(selector);
const libraryStatus = $("#library-status");
let selectedDocument;
let selectedStatus;
let pollTimer;
let hasProcessing = false;

function status(message, error = false, target = libraryStatus) {
    target.textContent = message;
    target.classList.toggle("error", error);
}

async function api(path, options = {}) {
    const response = await fetch(path, {
        ...options,
        signal: AbortSignal.timeout(120000),
    });
    if (response.status === 401) {
        location.href = "/login";
        throw new Error("Tu sesión terminó. Inicia sesión de nuevo.");
    }
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === "string" ? body.detail : "La solicitud no pudo completarse.");
    }
    return response.status === 204 ? null : response.json();
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char]));
}

async function loadList() {
    const items = await api("/api/documents");
    hasProcessing = items.some(item => item.status === "processing");
    const list = $("#document-list");
    list.replaceChildren();
    if (!items.length) {
        list.innerHTML = '<p class="muted">Todavía no has subido documentos.</p>';
        return items;
    }
    for (const item of items) {
        const row = document.createElement("div");
        row.className = "document-row";
        const open = document.createElement("button");
        open.type = "button";
        open.className = "document-open";
        open.innerHTML = `<span class="document-mark">DOC</span><span class="document-row-copy"><strong>${escapeHTML(item.name)}</strong><small>${item.status === "ready" ? `${item.pages} ${item.locationLabel === "Página" ? "página(s)" : "sección(es)"} · listo` : item.status === "error" ? "Error al procesar" : "Traduciendo…"}</small></span>`;
        open.addEventListener("click", () => showDocument(item.id));
        row.append(open);
        if (item.status === "error") {
            const errorText = document.createElement("small");
            errorText.className = "document-error";
            errorText.textContent = item.error || "No se pudo procesar.";
            row.append(errorText);
        }
        list.append(row);
    }
    return items;
}

async function showDocument(id) {
    selectedDocument = id;
    selectedStatus = null;
    const view = $("#document-view");
    view.innerHTML = '<p class="muted">Abriendo documento…</p>';
    try {
        const doc = await api(`/api/documents/${encodeURIComponent(id)}`);
        if (selectedDocument !== id) return;
        selectedStatus = doc.status;
        if (doc.status === "processing") {
            view.innerHTML = `<div class="document-placeholder"><span class="spinner"></span><h2>${escapeHTML(doc.name)}</h2><p>Gemini está traduciendo el contenido. Puedes dejar esta página abierta; se actualizará automáticamente.</p></div>`;
            return;
        }
        if (doc.status === "error") {
            view.innerHTML = `<div class="document-placeholder"><h2>No se pudo traducir</h2><p>${escapeHTML(doc.error)}</p></div>`;
            return;
        }
        const heading = document.createElement("div");
        heading.className = "document-view-head";
        heading.innerHTML = `<div><p class="about-eyebrow">DOCUMENTO TRADUCIDO</p><h2>${escapeHTML(doc.name)}</h2><p>${doc.pages} ${doc.locationLabel === "Página" ? "página(s)" : "sección(es)"} · Quechua chanka</p></div>`;
        const deleteButton = document.createElement("button");
        deleteButton.className = "text-action delete-action";
        deleteButton.type = "button";
        deleteButton.textContent = "Eliminar documento";
        deleteButton.addEventListener("click", () => deleteDocument(id, doc.name));
        heading.append(deleteButton);
        const chunks = document.createElement("div");
        chunks.className = "translated-chunks";
        for (const chunk of doc.chunks || []) {
            const item = document.createElement("article");
            item.className = "translation-pair";
            item.innerHTML = `<p class="page-label">${escapeHTML(chunk.location || `Página ${chunk.page}`)}</p><div class="pair-columns"><div><span>ESPAÑOL · ORIGINAL</span><p>${escapeHTML(chunk.source)}</p></div><div><span>QUECHUA · TRADUCCIÓN</span><p>${escapeHTML(chunk.translation)}</p></div></div>`;
            chunks.append(item);
        }
        const chat = document.createElement("section");
        chat.className = "document-chat";
        chat.innerHTML = '<p class="about-eyebrow">PREGUNTA AL DOCUMENTO</p><h3>¿Qué quieres saber?</h3><div class="chat-messages" aria-live="polite"></div><form class="question-form"><textarea name="question" maxlength="1000" rows="2" placeholder="Pregunta en español o quechua…" required></textarea><button class="primary-action" type="submit">Preguntar</button></form><p class="chat-hint">Las respuestas se basan en fragmentos del documento e incluyen páginas de referencia.</p>';
        chat.querySelector("form").addEventListener("submit", event => askQuestion(event, chat, id));
        view.replaceChildren(heading, chunks, chat);
    } catch (error) {
        status(error.message, true);
    }
}

async function askQuestion(event, chat, id) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.question;
    const question = input.value.trim();
    if (!question) return;
    const messages = chat.querySelector(".chat-messages");
    const userMessage = document.createElement("p");
    userMessage.className = "chat-question";
    userMessage.textContent = question;
    messages.append(userMessage);
    input.value = "";
    const submit = form.querySelector("button");
    submit.disabled = true;
    submit.textContent = "Consultando…";
    try {
        const result = await api(`/api/documents/${encodeURIComponent(id)}/ask`, {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({question}),
        });
        const answer = document.createElement("article");
        answer.className = "chat-answer";
        const text = document.createElement("p");
        text.textContent = result.answer;
        answer.append(text);
        if (result.sources?.length) {
            const cites = document.createElement("small");
            cites.textContent = "Fragmentos consultados: " + result.sources.join(", ");
            answer.append(cites);
        }
        messages.append(answer);
        answer.scrollIntoView({block: "nearest", behavior: "smooth"});
    } catch (error) {
        const message = document.createElement("p");
        message.className = "chat-error";
        message.textContent = error.message;
        messages.append(message);
    } finally {
        submit.disabled = false;
        submit.textContent = "Preguntar";
        input.focus();
    }
}

async function deleteDocument(id, name) {
    if (!window.confirm(`¿Eliminar “${name}” y sus traducciones?`)) return;
    try {
        await api(`/api/documents/${encodeURIComponent(id)}`, {method: "DELETE"});
        selectedDocument = null;
        $("#document-view").innerHTML = '<div class="document-placeholder"><span>R</span><h2>Elige un documento</h2><p>Verás aquí el original y su traducción cuando termine el procesamiento.</p></div>';
        await loadList();
        status("Documento y traducción eliminados.");
    } catch (error) {
        status(error.message, true);
    }
}

async function refreshLibrary() {
    try {
        const items = await loadList();
        const selected = items.find(item => item.id === selectedDocument);
        if (selected && selected.status !== selectedStatus) await showDocument(selectedDocument);
        if (!items.some(item => item.status === "processing")) clearInterval(pollTimer);
    } catch (error) {
        status(error.message, true);
    }
}

$("#refresh").addEventListener("click", refreshLibrary);
$("#document-file").addEventListener("change", event => {
    $("#file-name").textContent = event.target.files[0]?.name || "Ningún archivo seleccionado";
});
$("#upload-form").addEventListener("submit", async event => {
    event.preventDefault();
    const file = $("#document-file").files[0];
    if (!file || !$("#consent").checked) return;
    const form = event.currentTarget;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    button.textContent = "Subiendo…";
    status("Subiendo el documento…");
    try {
        const result = await api("/api/documents", {method: "POST", body: (() => { const data = new FormData(); data.append("file", file); return data; })()});
        form.reset();
        $("#file-name").textContent = "Ningún archivo seleccionado";
        selectedDocument = result.id;
        await refreshLibrary();
        clearInterval(pollTimer);
        pollTimer = setInterval(refreshLibrary, 5000);
        status("Archivo recibido. La traducción continúa en segundo plano.");
    } catch (error) {
        status(error.message, true);
    } finally {
        button.disabled = false;
        button.textContent = "Subir y traducir";
    }
});

async function initialize() {
    await refreshLibrary();
    if (hasProcessing) pollTimer = setInterval(refreshLibrary, 5000);
}

initialize();
