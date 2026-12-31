// Family calendar (L3-FAMCAL): the week ahead of everyone linked, and which of this person's calendars they show.
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), API = "/api/ai/family-calendar/", e = value => Alfred.escapeHtml(String(value ?? ""));
    const say = text => { $("familyCalendarStatus").textContent = text; };
    const dayName = iso => new Date(`${iso}T00:00`).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"});
    let data = null;

    const choices = (id, chosen) => `<select class="form-select" id="${id}">${Object.entries(data.show).map(([value, label]) => `<option value="${value}"${value === chosen ? " selected" : ""}>${e(label)}</option>`).join("")}</select>`;
    const other = (row, index) => `<div class="row g-2 mb-3 align-items-end" data-other>
        <div class="col-md-3"><label class="form-label" for="otherName${index}">Name</label><input class="form-control" id="otherName${index}" maxlength="60" value="${e(row.name)}" required></div>
        <div class="col-md-5"><label class="form-label" for="otherAddress${index}">Calendar ID</label><input class="form-control" id="otherAddress${index}" maxlength="250" value="${e(row.address)}" placeholder="name@group.calendar.google.com" autocomplete="off" required></div>
        <div class="col-md-3"><label class="form-label" for="otherShow${index}">Shows</label>${choices(`otherShow${index}`, row.show)}</div>
        <div class="col-md-1"><button type="button" class="btn btn-outline-secondary btn-sm" data-remove aria-label="Remove ${e(row.name) || "this calendar"}">Remove</button></div></div>`;
    const typed = () => [...document.querySelectorAll("[data-other]")].map(box => { const [name, address, show] = box.querySelectorAll("input, select"); return {name: name.value, address: address.value, show: show.value}; });
    function others(rows) {
        $("familyCalendarOthers").innerHTML = rows.map(other).join("");
        $("familyCalendarAdd").hidden = rows.length >= data.most;
    }

    function render(next, form = true) {
        data = next;
        Alfred.setHTMLIfChanged("familyCalendarRows", data.rows.map(row => `<li><span><strong>${e(row.who)}: ${e(row.title)}</strong><br><small>${e(dayName(row.on))}, ${e(row.when)}</small></span></li>`).join("")
            || `<li>${Object.values(data.shows).some(Boolean) || data.others.some(row => row.show) || data.linked ? "No events in the next 7 days." : "No calendar shows here yet. Choose one below."}</li>`);
        $("familyCalendarRows").setAttribute("aria-busy", "false");
        $("familyCalendarProblems").hidden = !data.problems.length;
        Alfred.setHTMLIfChanged("familyCalendarProblems", data.problems.map(text => `<li>${e(text)}</li>`).join(""));
        if (!form) return;
        $("familyCalendarSources").innerHTML = Object.entries(data.sources).map(([key, label]) => `<div class="col-md-6"><label class="form-label" for="source-${key}">${e(label)}</label>${choices(`source-${key}`, data.shows[key])}</div>`).join("");
        others(data.others);
    }
    const load = async form => render(await Alfred.fetchJSON(API), form);

    $("familyCalendarAdd").addEventListener("click", () => { const rows = [...typed(), {name: "", address: "", show: "busy"}]; others(rows); $(`otherName${rows.length - 1}`).focus(); });
    $("familyCalendarOthers").addEventListener("click", event => {
        const button = event.target.closest("[data-remove]");
        if (!button) return;
        const at = [...document.querySelectorAll("[data-remove]")].indexOf(button);
        others(typed().filter((_, index) => index !== at));
        $("familyCalendarAdd").focus();
    });
    $("familyCalendarForm").addEventListener("submit", async event => {
        event.preventDefault();
        const shows = Object.fromEntries(Object.keys(data.sources).map(key => [key, $(`source-${key}`).value]));
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action: "save", fields: {shows, others: typed()}, revision: data.revision})}));
            say("Saved.");
        } catch (error) {
            if (error.status === 409) await load(true).catch(() => {});
            say(error.message || "Nothing was changed.");
        }
    });
    load(true).catch(error => { $("familyCalendarRows").setAttribute("aria-busy", "false"); say(error.message || "The family calendar could not be loaded."); });
    Alfred.enableLiveRefresh("family-calendar", () => load(!$("familyCalendarChoose").open), {rootId: "familyCalendar"});
});
