// ASSIST2-017: translate an answer or document excerpt with this PC's local AI; the original stays beside it.
window.AlfredTranslate = (() => {
    // Same list as apps/ml_engine/services/local_translation.py LANGUAGES (a test keeps them equal).
    const LANGUAGES = ["English", "Hindi", "Bengali", "Marathi", "Tamil", "Telugu", "Kannada", "Malayalam", "Gujarati", "Punjabi",
        "Urdu", "Odia", "French", "German", "Spanish", "Japanese", "Chinese", "Arabic"];
    let count = 0;
    function controls(text) {
        const box = document.createElement("div"), id = `alfredTranslate${++count}`;
        box.className = "d-flex flex-wrap align-items-center gap-2 mt-2";
        const label = document.createElement("label"), select = document.createElement("select"), button = document.createElement("button");
        const out = document.createElement("div");
        label.htmlFor = id; label.className = "small"; label.textContent = "Translate into";
        select.id = id; select.className = "form-select form-select-sm w-auto";
        select.append(...LANGUAGES.map(name => new Option(name, name)));
        select.value = "Hindi";
        button.type = "button"; button.className = "btn btn-outline-secondary btn-sm"; button.textContent = "Translate on this PC";
        out.className = "w-100"; out.setAttribute("role", "status"); out.setAttribute("aria-live", "polite");
        button.addEventListener("click", async () => {
            button.disabled = true; out.textContent = "The local AI is translating…";
            try {
                const result = await Alfred.fetchJSON("/api/ai/translate/", {method: "POST", body: JSON.stringify({text, language: select.value})});
                const note = document.createElement("p"); note.className = "small text-body-secondary mb-0"; note.textContent = result.note;
                if (result.withheld) { out.replaceChildren(note); return; }
                const translation = document.createElement("p"); translation.className = "mb-1";
                translation.style.whiteSpace = "pre-wrap"; translation.textContent = result.translation;
                out.replaceChildren(translation, note);
            } catch (error) {
                out.textContent = error.message || "The translation could not be made. Nothing was sent anywhere else.";
            } finally { button.disabled = false; }
        });
        box.append(label, select, button, out);
        return box;
    }
    return {controls, LANGUAGES};
})();
