// Settings > Local AI models: the manager picks the main and quick models from those installed in this PC's Ollama.
// Each role is a set of cards (one radio per installed model) showing its size, its synthetic test score and which is in use.
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("localModelsForm");
    if (!form) return;
    const status = document.getElementById("localModelsStatus"), feedback = document.getElementById("localModelsFeedback");
    const e = Alfred.escapeHtml, url = "/api/settings/local-models/";

    const tested = s => s && Number.isInteger(s.passed) && Number.isInteger(s.total) && s.total > 0;
    const size = name => (name.match(/(?:^|[:_-])(\d+(?:\.\d+)?)b(?:$|[^a-z])/i) || [])[1];

    function card(role, name, index, data, disabled) {
        const id = `model-${role.name}-${index}`, score = data.scores?.[name], installed = data.installed.includes(name);
        const percent = tested(score) ? Math.round((score.passed / score.total) * 100) : null;
        return `<label class="model-card" for="${e(id)}">
            <input class="form-check-input" type="radio" id="${e(id)}" name="model-${e(role.name)}" value="${e(name)}"
                ${name === role.current ? "checked" : ""} ${disabled || !installed ? "disabled" : ""}>
            <span class="model-card-body">
                <span class="model-card-name">${e(name)}</span>
                <span class="model-card-tags">
                    ${size(name) ? `<span class="model-tag">${e(size(name))}B size</span>` : ""}
                    ${name === role.current ? '<span class="model-tag model-tag-on">In use</span>' : ""}
                    ${installed ? "" : '<span class="model-tag model-tag-warn">Not installed</span>'}
                </span>
                ${percent === null ? '<span class="model-card-score muted">Not tested yet</span>'
                    : `<span class="model-card-score">Test ${score.passed}/${score.total}
                        <span class="model-score-bar" aria-hidden="true"><span style="width:${percent}%"></span></span></span>`}
            </span>
        </label>`;
    }

    function render(data) {
        status.textContent = data.error || (data.can_manage ? `${data.installed.length} models installed.`
            : `${data.installed.length} models installed. The person who manages ALFRED on this PC chooses them.`);
        const disabled = !data.can_manage || !data.installed.length;
        document.getElementById("localModelsChoices").innerHTML = data.choices.map(role => {
            const names = data.installed.includes(role.current) ? data.installed : [role.current, ...data.installed];
            const [title, ...rest] = String(role.label).split(":");
            return `<fieldset class="model-role" id="model-${e(role.name)}" data-model="${e(role.name)}">
                <legend class="model-role-title">${e(title)}</legend>
                ${rest.length ? `<p class="small muted mb-2">${e(rest.join(":").trim().replace(/^./, first => first.toUpperCase()))}</p>` : ""}
                <div class="model-cards">${names.map((name, index) => card(role, name, index, data, disabled)).join("")}</div>
            </fieldset>`;
        }).join("");
        document.getElementById("localModelsSave").hidden = disabled;
        form.hidden = false;
    }

    async function load() {
        try { render(await Alfred.fetchJSON(url)); } catch (error) { status.textContent = error.message || "Local AI models could not be loaded."; }
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        const models = {};
        form.querySelectorAll("fieldset[data-model]").forEach(role => {
            const picked = role.querySelector("input[type=radio]:checked");
            if (picked) models[role.dataset.model] = picked.value;
        });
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
