// Settings > Photos on the wall display (L3-FRAME): tick trips, choose one folder, hide single pictures.
document.addEventListener("DOMContentLoaded", () => {
    const $ = id => document.getElementById(id), API = "/api/ai/photo-frame/", e = value => Alfred.escapeHtml(String(value ?? ""));
    if (!$("photoFrame")) return;
    const say = text => { $("photoStatus").textContent = text; };
    let data = null;

    function render(next) {
        data = next;
        Alfred.setHTMLIfChanged("photoTripList", data.trips.map(trip => `<label class="d-flex gap-2 py-1"><input class="form-check-input flex-shrink-0" type="checkbox" value="${trip.id}"${trip.on ? " checked" : ""}>
            <span>${e(trip.title)} <small>${trip.count} photo${trip.count === 1 ? "" : "s"}</small></span></label>`).join("") || `<p class="small mb-0">No trip has photos yet. Add them on the Travel page.</p>`);
        $("photoTripsSave").hidden = !data.trips.length;
        if (document.activeElement !== $("photoFolderPath")) $("photoFolderPath").value = data.folder;
        $("photoFolderStop").hidden = !data.folder;
        $("photoPictures").hidden = !data.pictures.length;
        const hidden = data.pictures.filter(row => row.hidden).length;
        $("photoPicturesSummary").textContent = `Pictures in the frame (${data.pictures.length - hidden}${hidden ? `, ${hidden} hidden` : ""})`;
        Alfred.setHTMLIfChanged("photoGrid", data.pictures.map((row, index) => `<li><button type="button" data-photo="${e(row.id)}" data-no-icon aria-pressed="${row.hidden}" aria-label="Hide picture ${index + 1}">
            <img src="/display/photo/${encodeURIComponent(row.id)}/?small=1" alt="" loading="lazy" width="120" height="90">${row.hidden ? "<span>Hidden</span>" : ""}</button></li>`).join(""));
    }
    const words = () => data.folder && !data.found ? "That folder has no pictures now, or its drive is not connected."
        : data.folder ? `${data.found} picture${data.found === 1 ? "" : "s"} in the folder${data.found >= data.most ? ", the most it shows" : ""}.` : "";
    const load = async () => { render(await Alfred.fetchJSON(API)); say(words()); };

    async function send(action, fields, done) {
        try {
            render(await Alfred.fetchJSON(API, {method: "POST", body: JSON.stringify({action, fields, revision: data.revision})}));
            say(done || words());
        } catch (error) {
            if (error.status === 409) await load().catch(() => {});
            say(error.message || "Nothing was changed.");
        }
    }
    $("photoTrips").addEventListener("submit", event => {
        event.preventDefault();
        send("trips", {trips: [...document.querySelectorAll("#photoTripList input:checked")].map(box => Number(box.value))}, "Saved.");
    });
    $("photoFolder").addEventListener("submit", event => { event.preventDefault(); send("folder", {path: $("photoFolderPath").value}); });
    $("photoFolderStop").addEventListener("click", () => send("folder", {path: ""}, "ALFRED no longer uses that folder."));
    $("photoGrid").addEventListener("click", async event => {
        const button = event.target.closest("[data-photo]");
        if (!button) return;
        const {photo} = button.dataset, hide = button.getAttribute("aria-pressed") !== "true";
        await send(hide ? "hide" : "show", {id: photo}, hide ? "Hidden from the frame." : "Back in the frame.");
        document.querySelector(`[data-photo="${CSS.escape(photo)}"]`)?.focus();
    });
    Alfred.whenNear($("photoFrame"), () => load().catch(error => say(error.message || "This could not be loaded.")));
});
