// ASSIST2-029/030/032: remembered approvals, the log of what ALFRED did, and the notes folder.
document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("assistantRules");
    if (!panel) return;
    const url = "/api/ai/rules/", rules = document.getElementById("assistantRulesList"), state = document.getElementById("assistantLogState");
    const when = value => new Date(value).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
    const line = (tag, text) => Object.assign(document.createElement(tag), {textContent: text});

    function render(data) {
        rules.replaceChildren(...(data.remembered.length ? data.remembered.map(item => {
            const row = document.createElement("li"), stop = line("button", "Ask me again");
            stop.type = "button"; stop.className = "btn btn-sm btn-outline-secondary ms-auto"; stop.setAttribute("aria-label", `Ask me again: ${item.label}`);
            stop.addEventListener("click", async () => {
                stop.disabled = true;
                try { render(await Alfred.fetchJSON(url, {method: "POST", body: JSON.stringify({forget: item.key})})); }
                catch (error) { stop.disabled = false; state.textContent = error.message; }
            });
            row.append(line("span", item.label), stop);
            return row;
        }) : [line("li", "Nothing. ALFRED asks before each of these.")]));
        const log = data.log;
        state.textContent = !log.count ? "Nothing yet." : log.intact ? `${log.count} entries. Checked now: none was changed or removed.`
            : `${log.count} entries. Warning: entry ${log.broken_at} was changed or removed outside ALFRED.`;
        document.getElementById("assistantLogList").replaceChildren(...log.entries.map(entry => {
            const row = document.createElement("li"), text = line("span", entry.what);
            text.append(document.createElement("br"), line("small", `${when(entry.at)} · ${entry.how}`));
            row.append(text);
            return row;
        }));
    }
    Alfred.whenNear(panel, async () => {
        try { render(await Alfred.fetchJSON(url)); } catch (error) { state.textContent = error.message || "This could not be loaded."; }
    });
});
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("notesFolderForm");
    if (!form) return;
    const url = "/api/ai/notes-folder/", path = document.getElementById("notesFolderPath"), stop = document.getElementById("notesFolderStop");
    const said = document.getElementById("notesFolderStatus");
    function render(data) {
        path.value = data.path || ""; stop.hidden = !data.path;
        said.textContent = data.path ? `ALFRED reads ${data.notes} note${data.notes === 1 ? "" : "s"} there${data.notes >= data.most ? " (the most it reads)" : ""}.` : "No folder chosen.";
    }
    async function save(value) {
        said.textContent = "Checking the folder…";
        try { render(await Alfred.fetchJSON(url, {method: "PUT", body: JSON.stringify({path: value})})); }
        catch (error) { said.textContent = error.message || "Not changed. Try again."; }
    }
    form.addEventListener("submit", event => { event.preventDefault(); save(path.value); });
    stop.addEventListener("click", () => save(""));
    Alfred.whenNear(document.getElementById("notesFolder"), async () => {
        try { render(await Alfred.fetchJSON(url)); } catch (error) { said.textContent = error.message || "This could not be loaded."; }
    });
});
