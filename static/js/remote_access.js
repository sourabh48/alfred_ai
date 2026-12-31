// Settings > Remote access (ALFRED Link, LINK2-001): on or off, Tailscale sign-in, the public address and its safety facts.
(function () {
    const $ = id => document.getElementById(id), URL = "/api/settings/remote-access/", esc = v => Alfred.escapeHtml(String(v ?? ""));
    if (!$("settingsRemoteAccess")) return;
    let timer = null, missed = false;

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
        show("remoteAccessPair", !!(s.on && s.address && s.funnel));
        clearTimeout(timer);
        timer = s.on && (!s.answering || !s.funnel) ? setTimeout(load, 3000) : null;  // follow the sign-in as it happens
        if (missed) { missed = false; say(""); }
    }

    // Phones (LINK2-002): pair with a QR code and a matching code, list, remove.
    const PHONES = "/api/settings/mobile-devices/";
    let ticket = null, pairTimer = null;
    const when = iso => iso ? new Date(iso).toLocaleString() : "never";

    function devices(list) {
        $("remoteAccessDevices").innerHTML = list.map(d => `<li class="mb-2"><strong>${esc(d.name)}</strong>
            ${d.revoked ? " (removed)" : ` · last used ${esc(when(d.last_seen))} · passkey ${esc(when(d.passkey_at))}
            <button type="button" class="btn btn-outline-danger btn-sm ms-1" data-revoke="${esc(d.id)}" aria-label="Remove ${esc(d.name)}">Remove</button>`}
            ${d.audit.length ? `<details><summary>Recent actions</summary><ul class="mb-0">${d.audit.map(a => `<li>${esc(when(a.at))}: ${esc(a.action)} (${esc(a.status)})</li>`).join("")}</ul></details>` : ""}</li>`).join("")
            || "<li>No phones paired.</li>";
    }

    function phones(body) {
        return Alfred.fetchJSON(PHONES, body ? { method: "POST", body: JSON.stringify(body) } : undefined).then(data => { devices(data.devices); return data; });
    }

    function follow() {
        phones({ action: "status", ticket }).then(state => {
            const line = $("remoteAccessPairState");
            show2("remoteAccessDecide", state.state === "ready");
            if (state.state === "waiting") line.textContent = "Waiting for the phone…";
            else if (state.state === "ready") line.textContent = `${state.name} shows the code ${state.code}. Approve only if your phone shows the same code.`;
            if (state.state === "waiting" || state.state === "ready") pairTimer = setTimeout(follow, 2000);
        }).catch(error => {
            $("remoteAccessPairState").textContent = error.message; show2("remoteAccessDecide", false);
            if (!(error.status < 500)) pairTimer = setTimeout(follow, 10000);  // only a lost connection: the code is still good
        });
    }
    const show2 = (id, on) => $(id).classList.toggle("d-none", !on);

    $("remoteAccessPair").addEventListener("click", () => {
        clearTimeout(pairTimer);
        phones({ action: "pair" }).then(data => {
            ticket = data.ticket;
            $("remoteAccessQr").innerHTML = data.qr;
            show2("remoteAccessPairing", true);
            follow();
        }).catch(error => say(error.message, "danger"));
    });
    for (const [id, action, done] of [["remoteAccessApprove", "approve", "Approved. The phone is now paired."], ["remoteAccessReject", "reject", "Rejected."]]) {
        $(id).addEventListener("click", () => {
            clearTimeout(pairTimer);
            phones({ action, ticket }).then(() => { show2("remoteAccessPairing", false); say(done, "success"); })
                .catch(error => say(error.message, "danger"));
        });
    }
    $("remoteAccessDevices").addEventListener("click", event => {
        const button = event.target.closest("[data-revoke]");
        if (!button) return;
        if (!button.dataset.sure) {
            button.dataset.sure = button.getAttribute("aria-label"); button.textContent = "Really remove?";
            button.setAttribute("aria-label", `${button.getAttribute("aria-label").replace("Remove", "Really remove")}? It is blocked and wipes what it kept.`);
            return;
        }
        button.setAttribute("aria-label", button.dataset.sure); button.textContent = "Remove"; delete button.dataset.sure;  // if it fails, the next press asks again
        phones({ action: "revoke", device: button.dataset.revoke }).then(() => say("Removed. That phone is blocked and wipes what it kept.", "success"))
            .catch(error => say(error.message, "danger"));
    });
    phones().catch(() => {});

    const FILES = "/api/settings/phone-files/";
    const scanned = { clean: "scanned, clean", unscanned: "not scanned (Defender did not answer), so it was not read" };
    function files(body) {
        return Alfred.fetchJSON(FILES, body ? { method: "POST", body: JSON.stringify(body) } : undefined).then(data => {
            $("remoteAccessLibraryRule").checked = data.rules.library;
            $("remoteAccessRuleLog").innerHTML = data.rules.log.map(entry => `<li class="mb-1">${esc(when(new Date(entry.at * 1000).toISOString()))} · ${esc(entry.did)}: <strong>${esc(entry.file)}</strong>${entry.undone ? " · undone"
                : ` <button type="button" class="btn btn-outline-secondary btn-sm ms-1" data-undo-file="${esc(entry.upload)}" aria-label="Undo: ${esc(entry.file)}">Undo</button>`}</li>`).join("");
            $("remoteAccessFileList").innerHTML = data.files.map(f => `<li class="mb-2"><strong>${esc(f.name)}</strong> from ${esc(f.device || "a phone")}
                · ${esc(when(f.at && new Date(f.at * 1000).toISOString()))} · ${esc(scanned[f.scan] || f.scan)}${f.state === "draft" ? " · draft to approve" : ""}${f.state === "filed" ? " · in your document library (your rule)" : ""}${f.note ? ` · ${esc(f.note)}` : ""}
                <a class="btn btn-outline-primary btn-sm ms-1" href="${FILES}?open=${encodeURIComponent(f.id)}" aria-label="Open ${esc(f.name)}">Open</a>
                <button type="button" class="btn btn-outline-danger btn-sm ms-1" data-remove-file="${esc(f.id)}" aria-label="Remove ${esc(f.name)}">Remove</button></li>`).join("")
                || "<li>No files from phones.</li>";
        });
    }
    $("remoteAccessLibraryRule").addEventListener("change", event => {
        const box = event.currentTarget, on = box.checked;
        files({ action: "rule", library: on })
            .then(() => say(on ? "Rule on. Files sent to keep go into your document library." : "Rule off.", "success"))
            .catch(error => { box.checked = !on; say(error.message, "danger"); });
    });
    $("remoteAccessRuleLog").addEventListener("click", event => {
        const id = event.target.closest("[data-undo-file]")?.dataset.undoFile;
        if (id) files({ action: "undo", id }).then(() => say("Undone. The file is out of the document library and still here.", "success")).catch(error => say(error.message, "danger"));
    });
    $("remoteAccessFileList").addEventListener("click", event => {
        const id = event.target.closest("[data-remove-file]")?.dataset.removeFile;
        if (id) files({ action: "remove", id }).then(() => say("Removed this copy.", "success")).catch(error => say(error.message, "danger"));
    });
    files().catch(() => {});

    function load() {
        Alfred.fetchJSON(URL).then(render).catch(error => {
            say(error.message, "danger");
            if (timer) { missed = true; timer = setTimeout(load, 15000); }  // still being turned on: keep asking
        });
    }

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
