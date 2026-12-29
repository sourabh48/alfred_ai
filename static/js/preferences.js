// Settings > What ALFRED should know about you (L3-CTX): stated once, read by every module. An empty line stays unknown.
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("preferencesForm"), API = "/api/ai/preferences/";
    if (!form) return;
    const $ = id => document.getElementById(id), said = text => { $("preferencesStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    let revision = null;

    function render(data) {
        revision = data.revision;
        for (const [name, choices] of Object.entries(data.choices)) {
            const field = form.elements[name];
            if (field.options.length === 1) for (const [value, text] of Object.entries(choices)) field.add(new Option(text, value));
        }
        for (const [name, row] of Object.entries(data.preferences)) {
            if (name === "quiet") {
                $("prefQuietFrom").value = row ? row.value[0] : ""; $("prefQuietTo").value = row ? row.value[1] : "";
            } else form.elements[name].value = row ? [].concat(row.value).join(", ") : "";
            $(`pref${name[0].toUpperCase()}${name.slice(1)}Said`).textContent = !row ? "Not set." : row.on ? `You said this on ${day(row.on)}.` : "You set this earlier.";
        }
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        const from = $("prefQuietFrom").value, to = $("prefQuietTo").value;
        if ((from === "") !== (to === "")) { said("Choose both quiet hours, or off for both."); return; }
        const fields = {...Object.fromEntries(new FormData(form)), quiet: from === "" ? null : [Number(from), Number(to)]};
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action: "save", fields, revision})}));
            said("Saved.");
        } catch (error) {
            if (error.status === 409) await Alfred.fetchJSON(API).then(render).catch(() => {});
            said(error.message || "Nothing was changed.");
        }
    });
    Alfred.whenNear($("settingsPreferences"), async () => {
        try { render(await Alfred.fetchJSON(API)); } catch (error) { said(error.message || "This could not be loaded."); }
    });
});
