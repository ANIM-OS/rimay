// Inicio de sesión con Firebase Authentication. El navegador obtiene un ID token de Firebase y lo
// cambia en el servidor por una cookie de sesión HttpOnly; Firebase no guarda nada en el navegador.
import {initializeApp} from "https://www.gstatic.com/firebasejs/12.6.0/firebase-app.js";
import {
    GoogleAuthProvider, connectAuthEmulator, createUserWithEmailAndPassword, getAuth,
    inMemoryPersistence, sendPasswordResetEmail, setPersistence, signInWithEmailAndPassword,
    signInWithPopup, signOut,
} from "https://www.gstatic.com/firebasejs/12.6.0/firebase-auth.js";

const form = document.querySelector("#auth-form");
const statusLine = document.querySelector("#auth-status");
const submit = document.querySelector("#submit");
const google = document.querySelector("#google");
const reset = document.querySelector("#reset");
const tabs = {login: document.querySelector("#tab-login"), register: document.querySelector("#tab-register")};
const inviteField = document.querySelector("#invite-field");
let mode = "login";
let auth = null;

const messages = {
    "auth/invalid-credential": "Correo o contraseña incorrectos.",
    "auth/wrong-password": "Correo o contraseña incorrectos.",
    "auth/user-not-found": "Correo o contraseña incorrectos.",
    "auth/invalid-email": "Escribe un correo válido.",
    "auth/email-already-in-use": "Ya existe una cuenta con ese correo. Usa «Entrar».",
    "auth/weak-password": "La contraseña debe tener al menos 8 caracteres.",
    "auth/too-many-requests": "Demasiados intentos. Espera unos minutos e inténtalo de nuevo.",
    "auth/network-request-failed": "No hay conexión con Firebase. Revisa tu internet.",
    "auth/popup-closed-by-user": "Cerraste la ventana de Google antes de terminar.",
    "auth/popup-blocked": "El navegador bloqueó la ventana de Google. Permite ventanas emergentes para este sitio.",
    "auth/operation-not-allowed": "Este método de acceso no está habilitado en Firebase.",
    "auth/unauthorized-domain": "Este dominio no está autorizado en Firebase Authentication.",
    "auth/user-disabled": "Esta cuenta está deshabilitada.",
};

function say(text, error = false) {
    statusLine.textContent = text;
    statusLine.classList.toggle("error", error);
}

function explain(error) {
    return messages[error.code] || error.message || "No se pudo iniciar sesión.";
}

function setBusy(busy) {
    submit.disabled = busy || !auth;
    google.disabled = busy || !auth;
    reset.disabled = busy || !auth;
}

function setMode(next) {
    mode = next;
    for (const [name, tab] of Object.entries(tabs)) tab.setAttribute("aria-selected", String(name === mode));
    for (const element of document.querySelectorAll(".register-only")) element.hidden = mode !== "register";
    for (const element of document.querySelectorAll(".login-only")) element.hidden = mode !== "login";
    submit.textContent = mode === "register" ? "Crear cuenta" : "Entrar";
    form.password.autocomplete = mode === "register" ? "new-password" : "current-password";
    say("");
}

async function openSession(credential) {
    const response = await fetch("/api/auth/session", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({id_token: await credential.user.getIdToken(), invite_code: form.invite.value.trim() || null}),
        signal: AbortSignal.timeout(30000),
    });
    await signOut(auth);
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        if (response.status === 403) inviteField.hidden = false;
        throw new Error(typeof data.detail === "string" ? data.detail : "El servidor no aceptó el inicio de sesión.");
    }
    location.href = "/";
}

async function run(action, pending) {
    setBusy(true);
    say(pending);
    try {
        await openSession(await action());
    } catch (error) {
        say(error.code ? explain(error) : error.message, true);
        setBusy(false);
    }
}

tabs.login.addEventListener("click", () => setMode("login"));
tabs.register.addEventListener("click", () => setMode("register"));

form.addEventListener("submit", event => {
    event.preventDefault();
    const email = form.email.value.trim();
    const password = form.password.value;
    if (!email || !password) return say("Escribe tu correo y tu contraseña.", true);
    if (mode === "register" && password.length < 8) return say("La contraseña debe tener al menos 8 caracteres.", true);
    run(
        () => mode === "register"
            ? createUserWithEmailAndPassword(auth, email, password)
            : signInWithEmailAndPassword(auth, email, password),
        mode === "register" ? "Creando cuenta…" : "Entrando…",
    );
});

google.addEventListener("click", () => run(() => signInWithPopup(auth, new GoogleAuthProvider()), "Abriendo Google…"));

reset.addEventListener("click", async () => {
    const email = form.email.value.trim();
    if (!email) return say("Escribe tu correo y vuelve a pulsar «¿Olvidaste tu contraseña?».", true);
    try {
        await sendPasswordResetEmail(auth, email);
        say("Si existe una cuenta con ese correo, te enviamos un enlace para cambiar la contraseña.");
    } catch (error) {
        say(explain(error), true);
    }
});

try {
    const config = await (await fetch("/api/auth/config")).json();
    if (!config.configured) {
        say("El inicio de sesión todavía no está configurado en este servidor (faltan los datos de Firebase).", true);
    } else {
        auth = getAuth(initializeApp(config.firebase));
        if (config.emulator) connectAuthEmulator(auth, config.emulator, {disableWarnings: true});
        await setPersistence(auth, inMemoryPersistence);
        inviteField.hidden = !config.invite_required;
        setMode("login");
        setBusy(false);
    }
} catch {
    say("No se pudo cargar la configuración de inicio de sesión. Recarga la página.", true);
}
