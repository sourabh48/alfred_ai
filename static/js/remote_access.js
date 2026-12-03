// Settings > Remote access (ALFRED Link, LINK2-001): on or off, Tailscale sign-in, the public address and its safety facts.
(function () {
    const $ = id => document.getElementById(id), URL = "/api/settings/remote-access/", esc = v => Alfred.escapeHtml(String(v ?? ""));
    if (!$("settingsRemoteAccess")) return;
    let timer = null;

    function say(text, kind) {
        $("remoteAccessFeedback").className = text ? `alert alert-${kind} mb-2` : "d-none alert mb-2";
        $("remoteAccessFeedback").textContent = text;
    }

    function render(s) {
        const show = (id, on) => $(id).classList.toggle("d-none", !on);
        let line;
        if (!s.included) line = "This ALFRED build does not include ALFRED Link.";
        else if (!s.on) line = "Off. Nothing on this PC answers from the internet.";
        else if (!s.running) line = "On, but the helper is not running. Turn it off and on again, or restart ALFRED.";
        else if (!s.answering) line = "Starting…";
        else if (s.state === "NeedsLogin") line = "Sign in to Tailscale to finish turning it on.";
        else if (s.address && s.funnel) line = "On. Your phone can reach ALFRED at the address below.";
        else if (s.address) line = "Signed in. Allow public HTTPS for ALFRED (below) to finish.";
        else line = "Connecting to Tailscale…";
        $("remoteAccessStatus").textContent = line;
        show("remoteAccessOn", s.included && !s.on);
        show("remoteAccessOff", s.on);
        show("remoteAccessSignIn", !!s.sign_in_url);
        if (s.sign_in_url) $("remoteAccessSignIn").href = s.sign_in_url;
        $("remoteAccessFacts").innerHTML = s.on && s.answering ? [
            s.address ? `<li>Address: <a href="${esc(s.address)}m/" target="_blank" rel="noopener noreferrer">${esc(s.address)}</a></li>` : "",
            `<li>Public HTTPS: ${s.funnel ? "Yes" : "Not yet"}${!s.funnel && s.funnel_error && s.state === "Running" ? ` (${esc(s.funnel_error)})` : ""}</li>`,
            `<li>Tailscale log upload: ${s.log_upload === false ? "Off" : "Unknown"}</li>`].join("") : "";
        clearTimeout(timer);
        if (s.on && (!s.answering || !s.funnel)) timer = setTimeout(load, 3000);  // follow the sign-in as it happens
    }

    function load() { Alfred.fetchJSON(URL).then(render).catch(error => say(error.message, "danger")); }

    function turn(on, button) {
        button.disabled = true;
        Alfred.fetchJSON(URL, { method: "POST", body: JSON.stringify({ on }) })
            .then(data => { render(data); say(on ? "Turned on." : "Turned off. The address no longer answers.", "success"); })
            .catch(error => say(error.message, "danger")).finally(() => { button.disabled = false; });
    }

    $("remoteAccessOn").addEventListener("click", event => turn(true, event.currentTarget));
    $("remoteAccessOff").addEventListener("click", event => turn(false, event.currentTarget));
    load();
})();
