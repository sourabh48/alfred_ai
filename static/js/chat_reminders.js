// ASSIST2-010: reminders and watches saved from chat; the owner removes them here.
document.addEventListener("DOMContentLoaded", () => {
    const list = document.getElementById("chatRemindersList"), status = document.getElementById("chatRemindersStatus");
    if (!list) return;
    const url = "/api/ai/reminders/";
    const LABELS = {watch: "Watch: ", reminder: "Reminder: ", alarm: "Alarm: ", timer: "Timer: "};
    let revision = null;

    function render(data) {
        revision = data.revision;
        list.replaceChildren(...data.items.map(item => {
            const row = document.createElement("li");
            const text = document.createElement("span");
            text.append(LABELS[item.kind] ?? "", item.text);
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
    // A reminder confirmed in the chat beside it shows here straight away.
    document.addEventListener("alfred:action-done", load);
    window.addEventListener("hashchange", () => { if (location.hash === "#chatReminders") load(); });
    load();
});
