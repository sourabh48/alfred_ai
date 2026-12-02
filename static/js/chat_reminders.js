// ASSIST2-010: reminders and watches saved from chat; the owner removes them here.
document.addEventListener("DOMContentLoaded", () => {
    const list = document.getElementById("chatRemindersList"), status = document.getElementById("chatRemindersStatus");
    if (!list) return;
    const url = "/api/ai/reminders/";
    let revision = null;

    function render(data) {
        revision = data.revision;
        list.replaceChildren(...data.items.map(item => {
            const row = document.createElement("li");
            const text = document.createElement("span");
            text.append(item.kind === "watch" ? "Watch: " : "Reminder: ", item.text);
            const when = document.createElement("small"); when.textContent = item.when;
            text.append(document.createElement("br"), when);
            const remove = document.createElement("button");
            remove.type = "button"; remove.className = "btn btn-sm btn-outline-secondary ms-auto"; remove.textContent = "Remove";
            remove.setAttribute("aria-label", `Remove ${item.text}`);
            remove.addEventListener("click", async () => {
                remove.disabled = true;
                try {
                    render(await Alfred.fetchJSON(url, {method: "POST", body: JSON.stringify({action: "remove", id: item.id, revision})}));
                    status.textContent = `Removed. ${status.textContent}`;
                } catch (error) { remove.disabled = false; status.textContent = error.message || "Nothing was removed."; }
            });
            row.append(text, remove);
            return row;
        }));
        status.textContent = data.items.length ? `${data.items.length} saved.` : "None yet.";
    }

    async function load() {
        try { render(await Alfred.fetchJSON(url)); } catch (error) { status.textContent = error.message || "Reminders could not be loaded."; }
    }
    document.getElementById("chatReminders").addEventListener("toggle", event => { if (event.target.open) load(); });
    // "See your reminders" after a Confirm on this same page only changes the hash: open the list and reload it.
    const reveal = () => { if (location.hash === "#chatReminders") { const panel = document.getElementById("chatReminders"); if (panel.open) load(); else panel.open = true; } };
    window.addEventListener("hashchange", reveal);
    reveal();
    load();
});
