// ALFRED installed as a Windows app (Edge): title bar colour, count on the taskbar icon, shortcuts, "Open with", and Install in Settings.
(() => {
    const root = document.documentElement, bar = document.querySelector('meta[name="theme-color"]');
    const paint = () => { bar.content = getComputedStyle(document.body).backgroundColor; };
    new MutationObserver(paint).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    paint();

    const count = document.getElementById("notifyCount");
    if (count && navigator.setAppBadge) {
        const badge = () => (count.hidden ? navigator.clearAppBadge() : navigator.setAppBadge(parseInt(count.textContent, 10) || 0)).catch(() => {});
        new MutationObserver(badge).observe(count, { attributes: true, childList: true });
        badge();
    } else navigator.clearAppBadge?.().catch(() => {});  // signed out: no count left on the icon

    // A PDF opened with ALFRED is only put in the Statements box; nothing is read until the person presses Upload.
    const STORE = "alfred-opened-file", KEY = "/opened-file";
    const input = document.getElementById("documentStatementFile");
    function fill(files) {
        const transfer = new DataTransfer();
        files.forEach(file => transfer.items.add(file));
        input.files = transfer.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
        document.getElementById("docUpload").scrollIntoView({ block: "center" });
        const note = document.getElementById("documentStatementFeedback");
        note.className = "alert alert-info mb-0";
        note.textContent = `${files.map(file => file.name).join(", ")} is ready. Choose the type if you know it, then press Upload statements. For a loan, vehicle or fund document, use its own box.`;
        input.focus();
    }
    window.launchQueue?.setConsumer(async launch => {
        const files = await Promise.all((launch.files || []).map(handle => handle.getFile()));
        if (files.length && input) return fill(files);
        if (files.length) {
            // The open page is another one: keep the first file only until the Documents page takes it.
            const store = await caches.open(STORE);
            await store.put(KEY, new Response(files[0], { headers: { "X-Name": encodeURIComponent(files[0].name) } }));
            location.assign("/documents/#docUpload");
        } else if (launch.targetURL) {
            const target = new URL(launch.targetURL);
            if (target.pathname !== "/" && target.pathname !== location.pathname) location.assign(target.href);
        }
    });
    if (window.caches) (async () => {
        if (!await caches.has(STORE)) return;
        const kept = await (await caches.open(STORE)).match(KEY);
        const file = kept && input && new File([await kept.blob()], decodeURIComponent(kept.headers.get("X-Name")), { type: "application/pdf" });
        await caches.delete(STORE);
        if (file) fill([file]);
    })();

    const install = document.getElementById("installApp"), status = document.getElementById("installAppStatus");
    if (!install) return;
    let offer = null;
    window.addEventListener("beforeinstallprompt", event => {
        event.preventDefault();
        offer = event;
        install.hidden = false;
        status.textContent = "Ready to install on this PC.";
    });
    install.addEventListener("click", async () => {
        const asked = offer;
        offer = null;
        install.hidden = true;  // Edge allows each offer to be used once
        const { outcome } = await asked.prompt();
        if (outcome !== "accepted") status.textContent = "Not installed. Reload this page to try again.";
    });
    window.addEventListener("appinstalled", () => {
        status.textContent = "Installed. Open ALFRED from Start, and right-click its taskbar icon to pin it.";
    });
})();
