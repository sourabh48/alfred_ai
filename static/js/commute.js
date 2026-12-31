/* Regular trips (3.0) on the Vehicles page. The server works out every amount; this file only shows it. */
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const API = "/api/ai/commute/";
    let data = null, editing = null, adding = null;
    const say = text => { $("commuteStatus").textContent = text; };
    const day = iso => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", {day: "numeric", month: "short", year: "numeric"});
    const button = (act, id, label, about, extra = "") => `<button type="button" class="btn btn-sm btn-outline-secondary" data-commute="${act}" data-id="${esc(id)}" ${extra} aria-label="${label}: ${esc(about)}">${label}</button>`;

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("commuteList", data.trips.map(row => `<article class="border-bottom pb-3 mb-3" aria-label="${esc(row.name)}">
            <h3 class="h6 mb-1">${esc(row.name)}</h3>
            <p class="small mb-2">${esc(row.km)} km one way, ${row.times} round trips: ${esc(row.km_month)} km a month</p>
            <ul class="home-attention-list mb-2">
                <li><span><strong>${esc(row.vehicle_name || "A vehicle you removed")}</strong>: ${esc(row.own_text)} a month${row.own_time ? `, ${esc(row.own_time)}` : ""}
                    <br><small>${row.parts.map(part => `${esc(part.name)}: ${esc(part.text)} (${esc(part.how)})`).join("<br>")}</small></span></li>
                ${row.options.map(fare => `<li class="flex-wrap"><span><strong>${esc(fare.name)}</strong>: ${esc(fare.text)} a month${fare.time ? `, ${esc(fare.time)}` : ""} ${fare.stale ? '<span class="status-pill status-guarded">Old fare</span>' : ""}
                    <br><small>${esc(fare.fare_text)}, seen ${day(fare.on)}, ${esc(fare.source)}</small></span><span class="ms-auto">${button("remove_fare", row.id, "Remove", fare.name, `data-fare="${esc(fare.id)}"`)}</span></li>`).join("")}</ul>
            ${row.verdict ? `<p class="mb-2"><strong>${esc(row.verdict)}</strong></p>` : ""}
            <div class="d-flex flex-wrap gap-1">${button("fare", row.id, "Add a fare", row.name)}${button("edit", row.id, "Change", row.name)}${button("remove_trip", row.id, "Remove", row.name)}</div></article>`).join("")
            || `<p class="small">${data.vehicles.length ? "No regular trip yet." : "Add your vehicle under Setup first."}</p>`);
        const chosen = $("commuteVehicle").value;
        Alfred.setHTMLIfChanged("commuteVehicle", data.vehicles.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join(""));
        if (data.vehicles.some(row => row.id === chosen)) $("commuteVehicle").value = chosen;
    }
    const load = async () => { render(await Alfred.fetchJSON(API)); say(""); };
    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done);
            return true;
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
            $("commuteStatus").scrollIntoView({block: "center"});
            return false;
        }
    }
    const values = form => Object.fromEntries(new FormData(form));
    function edit(row) {
        const form = $("commuteForm");
        editing = row?.id ?? null;
        form.reset();
        if (row) [...form.elements].forEach(field => { if (field.name) field.value = row[field.name] ?? ""; });
        $("commuteSummary").textContent = row ? `Change ${row.name}` : "Add a regular trip";
        $("commuteBox").open = Boolean(row);
        if (row) $("commuteName").focus();
    }
    const hide = () => { $("fareCard").hidden = true; $("transitResult").replaceChildren(); $("commuteTransit").reset(); };
    $("commuteForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_trip", {...values(event.target), ...(editing && {id: editing})}, "Saved.")) edit(null);
    });
    $("fareForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (await send("save_fare", {id: adding, ...values(event.target)}, "Fare saved.")) hide();
    });
    $("commuteTransit").addEventListener("submit", async event => {
        event.preventDefault();
        const asked = adding;
        $("transitResult").textContent = "Asking Google…";
        try {
            const found = await Alfred.fetchJSON(`${API}transit/`, {method: "POST", body: JSON.stringify({id: asked, ...values(event.target)})});
            if (asked !== adding) return;
            Alfred.setHTML($("transitResult"), `<ul class="home-attention-list mb-2">${found.routes.map(route => `<li><span><strong>${esc(route.lines.join(", ") || "Public transport")}</strong>: ${esc(route.cost)}<br><small>${[route.minutes && `${route.minutes} min one way`, esc(route.time)].filter(Boolean).join(" · ")}</small></span></li>`).join("")}</ul>
                <p class="small mb-0">Seen ${day(found.on)}${found.stale ? ", from an earlier look because Google could not be reached" : ""}. ${esc(found.note)}</p>`);
        } catch (error) { if (asked === adding) $("transitResult").textContent = error.message; }
    });
    document.addEventListener("click", async event => {
        if (event.target.closest("[data-commute-close]")) return hide();
        const target = event.target.closest("[data-commute]");
        if (!target || !data) return;
        const {commute: act, id, fare} = target.dataset, row = data.trips.find(item => item.id === id);
        if (act === "edit") edit(row);
        else if (act === "fare") {
            hide(); adding = id;
            $("fareForm").reset(); $("fareOn").value = $("fareOn").max = data.today;
            $("fareTitle").textContent = `Another way for ${row.name}`;
            $("fareCard").hidden = false; $("fareMode").focus();
        } else if (target.dataset.sure) {
            if (await send(act, {id, ...(fare && {fare})}, "Removed.")) { hide(); if (editing === id) edit(null); }
        } else { target.dataset.sure = "1"; target.textContent = "Really remove?"; }
    });
    load().catch(error => say(error.message || "Your trips could not be opened."));
    window.addEventListener("pageshow", event => { if (event.persisted) load().catch(error => say(error.message)); });  // Back shows the kept page: read the list again
});
