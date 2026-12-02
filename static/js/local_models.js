// Settings > Local AI models: the manager picks the main and quick models from those installed in this PC's Ollama.
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("localModelsForm");
    if (!form) return;
    const status = document.getElementById("localModelsStatus"), feedback = document.getElementById("localModelsFeedback");
    const e = Alfred.escapeHtml, url = "/api/settings/local-models/";

    const score = s => s && Number.isInteger(s.passed) && Number.isInteger(s.total) ? ` · test ${s.passed}/${s.total}` : "";

    function render(data) {
        status.textContent = data.error || (data.can_manage ? `${data.installed.length} models installed.`
            : `${data.installed.length} models installed. The person who manages ALFRED on this PC chooses them.`);
        document.getElementById("localModelsChoices").innerHTML = data.choices.map(c => {
            const names = data.installed.includes(c.current) ? data.installed : [c.current, ...data.installed];
            return `<div><label class="form-label small mb-1" for="model-${e(c.name)}">${e(c.label)}</label>
                <select class="form-select form-select-sm" id="model-${e(c.name)}" data-model="${e(c.name)}" ${data.can_manage && data.installed.length ? "" : "disabled"}>
                ${names.map(n => `<option value="${e(n)}" ${n === c.current ? "selected" : ""}>${e(n)}${data.installed.includes(n) ? "" : " (not installed)"}${score(data.scores?.[n])}</option>`).join("")}
                </select></div>`;
        }).join("");
        document.getElementById("localModelsSave").hidden = !data.can_manage || !data.installed.length;
        form.hidden = false;
    }

    async function load() {
        try { render(await Alfred.fetchJSON(url)); } catch (error) { status.textContent = error.message || "Local AI models could not be loaded."; }
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        const models = {};
        form.querySelectorAll("[data-model]").forEach(select => { models[select.dataset.model] = select.value; });
        feedback.textContent = "Saving…";
        try {
            render(await Alfred.fetchJSON(url, { method: "POST", body: JSON.stringify({ models }) }));
            feedback.textContent = "Saved. The next answer uses these models.";
        } catch (error) {
            feedback.textContent = error.message || "Nothing was saved.";
        }
    });
    load();
});
