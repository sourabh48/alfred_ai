/* Wellbeing companion (3.0, preview): what is typed goes only to this PC. Nothing is kept in the browser, and old entries
   stay folded away until the person opens them. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/behavioral/wellbeing/";
    let kind = "talk";
    if (!$("wellbeing")) return;
    const say = html => Alfred.setHTML($("careAnswer"), html ? `<div class="alert alert-info mb-0">${html}</div>` : "");
    const post = body => Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify(body)});
    const PROFESSIONAL = "This may have gone on for a while. A professional can really help: Tele-MANAS (14416) can guide you, or use \"Find a professional near you\" below.";

    function render(data) {
        $("careOff").hidden = data.on;
        $("careBody").hidden = !data.on;
        $("careDays").value = data.days;
        Alfred.setHTML($("careEntries"), data.entries.map(row => `<li class="d-block"><p class="small mb-1">${esc(new Date(row.at).toLocaleString("en-IN", {day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit"}))} · ${esc(row.label)}</p>
            <p class="mb-1" style="white-space: pre-wrap">${esc(row.text)}</p>${row.reply ? `<p class="mb-1">ALFRED (AI): ${esc(row.reply)}</p>` : ""}
            <button type="button" class="btn btn-sm btn-outline-secondary" data-remove="${esc(row.id)}" aria-label="Delete this entry: ${esc(row.text.slice(0, 40))}">Delete</button></li>`).join("") || "<li>Nothing is saved.</li>");
    }

    function open(id, show) {
        for (const button of $("careExercises").children) {
            const on = show && button.dataset.exercise === id;
            button.setAttribute("aria-expanded", on);
            $(button.getAttribute("aria-controls")).hidden = !on;
            if (on) write(button.dataset.kind || "talk", button.textContent);
        }
        if (!show) write("talk");
    }

    function write(next, title) {
        kind = next;
        $("careLabel").textContent = kind === "talk" ? "How are you feeling?" : `${title}: write here if you want to`;
        $("careSend").textContent = kind === "talk" ? "Send" : "Save";
        $("careTalk").hidden = kind === "talk";
    }

    function crisis(result) {
        Alfred.setHTML($("careAnswer"), `<div class="alert alert-danger mb-0" tabindex="-1" id="careCrisis"><p><strong>${result.helplines.map(line => `${esc(line.name)}: ${line.numbers.map(esc).join(" or ")}`).join(" · ")}</strong></p>
            <p>${esc(result.lines[0])}</p><p class="mb-0" lang="hi">${esc(result.lines[1])}</p></div>`);
        $("careCrisis").focus();
    }

    const load = async () => render(await Alfred.fetchJSON(API));
    const change = async (action, fields, done) => {
        try { render(await post({action, fields})); say(esc(done)); return true; } catch (error) { say(esc(error.message)); return false; }
    };

    $("careOn").addEventListener("click", () => {
        if ($("careUnderstood").checked) change("turn_on", {understood: true}, "It is on. It is an AI, not a psychologist. Write as much or as little as you like.").then(done => done && $("careText").focus());
        else { say("Tick the box first."); $("careUnderstood").focus(); }
    });
    $("careTurnOff").addEventListener("click", () => change("turn_off", {}, "It is off. What you wrote is still kept until its days are over, or until you delete it."));
    $("careDays").addEventListener("change", event => change("keep", {days: Number(event.target.value)}, "Saved."));
    $("careDelete").addEventListener("click", event => {
        const button = event.currentTarget;
        if (button.dataset.sure) { delete button.dataset.sure; button.textContent = "Delete everything"; change("delete_all", {}, "Everything you wrote here is deleted."); }
        else { button.dataset.sure = "1"; button.textContent = "Really delete everything?"; }
    });
    $("careEntries").addEventListener("click", event => {
        const button = event.target.closest("[data-remove]");
        if (button) change("remove", {id: button.dataset.remove}, "Deleted.");
    });
    $("careExercises").addEventListener("click", event => {
        const button = event.target.closest("[data-exercise]");
        if (button) open(button.dataset.exercise, button.getAttribute("aria-expanded") !== "true");
    });
    $("careTalk").addEventListener("click", () => open("", false));
    $("carePlace").addEventListener("submit", event => {
        event.preventDefault();
        window.open(`https://www.google.com/search?q=${encodeURIComponent(`clinical psychologist ${$("carePlaceName").value.trim()}`)}`, "_blank", "noopener,noreferrer");
    });

    $("careForm").addEventListener("submit", async event => {
        event.preventDefault();
        const send = $("careSend"), sent = kind;
        send.disabled = true;
        if (sent === "talk") say("Reading it on this PC…");
        try {
            const result = await post({action: "write", kind: sent, text: $("careText").value});
            $("careText").value = "";
            if (result.crisis) crisis(result);
            else say(`${result.reply ? `<p class="mb-2">${esc(result.reply)}</p>` : "<p class=\"mb-2\">Saved.</p>"}${result.professional ? `<p class="mb-2">${esc(PROFESSIONAL)}</p>` : ""}${result.saved ? "" : "<p class=\"mb-2\">This was not saved.</p>"}<p class="mb-0"><strong>${esc(result.person)}</strong>${result.reply ? " <span class=\"small\">This reply is from an AI, which can be wrong.</span>" : ""}</p>`);
            if (result.exercise) open(result.exercise, true);
            await load().catch(() => {});
        } catch (error) { say(`${esc(error.message || "It could not be read.")} For a person: Tele-MANAS 14416, or 112 in danger.`); }
        finally { send.disabled = false; }
    });

    load().catch(error => say(esc(error.message || "This part could not be opened.")));
});
