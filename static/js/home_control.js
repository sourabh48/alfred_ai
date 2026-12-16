// Smart home: connect this person's Home Assistant and list its devices; switching is only through approved action cards.
document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("homeAssistant");
    if (!panel) return;
    const URL = "/api/ai/home-assistant/", $ = id => document.getElementById(id), status = $("homeStatus");
    const say = text => { status.textContent = text; };
    function render(data) {
        $("homeConnect").hidden = data.connected; $("homeConnected").hidden = !data.connected;
        $("homeDevices").replaceChildren(...data.devices.map(item => {
            const row = document.createElement("li");
            row.textContent = `${item.name}: ${item.state}${item.unit ? " " + item.unit : ""}${item.switchable ? "" : " (read only)"}`;
            return row;
        }));
        say(data.detail || (data.connected ? `Connected to ${data.url}: ${data.devices.length} device(s).` : "Not connected."));
    }
    const load = () => Alfred.fetchJSON(URL).then(render).catch(error => say(error.message));
    $("homeConnect").addEventListener("submit", event => {
        event.preventDefault(); say("Checking Home Assistant…");
        Alfred.fetchJSON(URL, {method: "POST", body: JSON.stringify({action: "connect", url: $("homeUrl").value, token: $("homeToken").value})})
            .then(data => { $("homeToken").value = ""; render(data); }).catch(error => say(error.message));
    });
    $("homeDisconnect").addEventListener("click", () =>
        Alfred.fetchJSON(URL, {method: "POST", body: JSON.stringify({action: "disconnect"})}).then(render).catch(error => say(error.message)));
    panel.addEventListener("toggle", () => { if (panel.open) load(); }, {once: true});
});
