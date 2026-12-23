// ASSIST2-010: reminders and watches saved from chat; the owner removes them here.
document.addEventListener("DOMContentLoaded", () => {
    const list = document.getElementById("chatRemindersList"), status = document.getElementById("chatRemindersStatus");
    if (!list) return;
    const url = "/api/ai/reminders/";
    const LABELS = {question: "Question: ", topic: "News: ", page: "Page: ", watch: "Watch: ", reminder: "Reminder: ", alarm: "Alarm: ", timer: "Timer: ", routine: "Routine: "};
    let revision = null;

    function button(item, label, said) {
        const control = document.createElement("button");
        control.type = "button"; control.className = "btn btn-sm btn-outline-secondary"; control.textContent = label;
        control.setAttribute("aria-label", `${label} ${item.text}`);
        control.addEventListener("click", async () => {
            control.disabled = true;
            try {
                render(await Alfred.fetchJSON(url, {method: "POST", body: JSON.stringify({action: label.toLowerCase(), id: item.id, revision})}));
                status.textContent = `${said} ${status.textContent}`;
            } catch (error) { control.disabled = false; status.textContent = error.message || "Nothing was changed."; }
        });
        return control;
    }

    // ASSIST2-027: the last answer of a scheduled question, the new headlines of a topic, or what changed on a page
    function answer(result) {
        const box = document.createElement("details"), title = document.createElement("summary");
        title.className = "small"; title.textContent = `Last answer, ${new Date(result.at).toLocaleString([], {dateStyle: "medium", timeStyle: "short"})}`;
        box.append(title);
        if (result.links.length) {
            const links = document.createElement("ul");
            links.append(...result.links.filter(link => /^https:\/\//.test(link.url)).map(link => {
                const row = document.createElement("li"), anchor = document.createElement("a");
                anchor.href = link.url; anchor.target = "_blank"; anchor.rel = "noopener noreferrer nofollow"; anchor.textContent = link.title;
                row.append(anchor); return row;
            }));
            box.append(links);
        } else box.append(Alfred.renderAnswerMarkdown(result.text));
        return box;
    }

    function render(data) {
        revision = data.revision;
        list.replaceChildren(...data.items.map(item => {
            const row = document.createElement("li");
            const text = document.createElement("span");
            const label = LABELS[item.kind] ?? "";
            text.append(label === `${item.text}: ` ? "" : label, item.text);  // an unnamed alarm is not "Alarm: Alarm"
            const when = document.createElement("small"); when.textContent = item.when;
            text.append(document.createElement("br"), when);
            if (item.result) text.append(answer(item.result));
            const buttons = document.createElement("span"); buttons.className = "ms-auto d-flex gap-1";
            if ("paused" in item) buttons.append(button(item, item.paused ? "Resume" : "Pause", item.paused ? "Resumed." : "Paused."));
            buttons.append(button(item, "Remove", "Removed."));
            row.append(text, buttons);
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
