// ASSIST2-028: lasting facts ALFRED noticed in saved chats; kept only when the person says so.
document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("noticedFacts"), list = document.getElementById("noticedFactsList"), status = document.getElementById("noticedFactsStatus");
    if (!panel) return;
    const learning = "/api/ai/memories/learning/";

    async function decide(candidate, input, keep, buttons) {
        buttons.forEach(button => { button.disabled = true; });
        try {
            if (keep) await Alfred.fetchJSON(learning, {method: "POST", body: JSON.stringify({action: "verify", id: candidate.id, verified: true, content: {statement: input.value.trim()}})});
            else await Alfred.fetchJSON(`/api/ai/memories/${candidate.id}/`, {method: "DELETE"});
            status.textContent = keep ? "Remembered. Change or delete it under App health, Memory." : "Not kept. ALFRED will not suggest it again.";
            await load();
        } catch (error) { buttons.forEach(button => { button.disabled = false; }); status.textContent = error.message || "Nothing was changed."; }
    }

    async function load() {
        if (list.contains(document.activeElement) && document.activeElement.matches("input")) return;  // being corrected
        let found = [];
        try { found = (await Alfred.fetchJSON(learning)).candidates.filter(item => item.provenance.source === "noticed in your chat"); }
        catch { return; }  // the memory page says what is wrong; the chat stays usable
        const corrected = new Map([...list.querySelectorAll("input")].filter(input => input.value !== input.defaultValue).map(input => [input.dataset.id, input.value]));
        list.replaceChildren(...found.map(candidate => {
            const row = document.createElement("li"), input = document.createElement("input");
            input.type = "text"; input.className = "form-control form-control-sm"; input.maxLength = 200;
            input.dataset.id = candidate.id; input.defaultValue = candidate.content.statement;
            input.value = corrected.get(String(candidate.id)) ?? candidate.content.statement;
            input.setAttribute("aria-label", "Fact to remember; correct it first if needed");
            const buttons = [["Remember", true, "btn-primary"], ["No", false, "btn-outline-secondary"]].map(([text, keep, look]) => {
                const button = document.createElement("button");
                button.type = "button"; button.className = `btn btn-sm ${look}`; button.textContent = text;
                button.setAttribute("aria-label", `${text}: ${candidate.content.statement}`);
                button.addEventListener("click", () => { if (!keep || input.value.trim()) decide(candidate, input, keep, buttons); });
                return button;
            });
            const actions = document.createElement("span"); actions.className = "d-flex gap-1"; actions.append(...buttons);
            row.className = "d-grid gap-2"; row.append(input, actions);
            return row;
        }));
        panel.hidden = !found.length && !status.textContent;
    }
    // The model reads the chat in the background after the answer.
    document.addEventListener("alfred:answered", () => [15000, 45000].forEach(wait => setTimeout(load, wait)));
    load();
});
