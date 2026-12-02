// Documents > Import from Google Drive (ASSIST2-021): the chosen file is downloaded to this PC and placed in the upload
// form the person picks; they still press that form's own upload button.
(function () {
    const $ = id => document.getElementById(id), esc = value => Alfred.escapeHtml(String(value ?? ""));
    const TARGETS = { documentStatementFile: "Statements", documentLoanFile: "Loan papers", documentVehicleFile: "Vehicle papers",
        documentResumeFile: "Career files", documentCorpusFile: "Private documents to search" };
    if (!$("driveImport")) return;
    const say = text => { $("driveImportStatus").textContent = text; };
    const choices = Object.entries(TARGETS).filter(([id]) => $(id)).map(([id, name]) => `<option value="${id}">${name}</option>`).join("");

    Alfred.fetchJSON("/api/settings/library/").then(data => { if (data.drive) $("driveImport").classList.remove("d-none"); }).catch(() => {});

    $("driveImportSearch").addEventListener("submit", event => {
        event.preventDefault();
        say("Reading your Drive…");
        Alfred.fetchJSON(`/api/settings/library/?drive=${encodeURIComponent($("driveImportQuery").value)}`).then(data => {
            say(data.files.length ? `${data.files.length} file${data.files.length === 1 ? "" : "s"}.` : "No matching files.");
            $("driveImportList").innerHTML = data.files.map((f, i) => `<li class="d-flex flex-wrap gap-2 align-items-end mb-2" data-id="${esc(f.id)}" data-name="${esc(f.name)}">
                <span>${esc(f.name)} <span class="muted">(${esc(f.type.toUpperCase())}, ${esc(f.modified)})</span></span>
                <label class="visually-hidden" for="driveTarget${i}">Put ${esc(f.name)} in</label>
                <select class="form-select form-select-sm w-auto" id="driveTarget${i}">${choices}</select>
                <button type="button" class="btn btn-outline-primary btn-sm">Bring in</button></li>`).join("");
        }).catch(error => say(error.message));
    });

    $("driveImportList").addEventListener("click", async event => {
        const button = event.target.closest("button"), row = event.target.closest("li");
        if (!button || !row) return;
        const target = $(row.querySelector("select").value);
        button.disabled = true;
        say(`Downloading ${row.dataset.name} to this PC…`);
        try {
            const response = await fetch(`/api/settings/library/drive/${encodeURIComponent(row.dataset.id)}/`, { credentials: "same-origin" });
            if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Could not download that file.");
            const name = (response.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || row.dataset.name;
            const transfer = new DataTransfer();
            transfer.items.add(new File([await response.blob()], name, { type: response.headers.get("Content-Type") || "" }));
            target.files = transfer.files;
            target.dispatchEvent(new Event("change", { bubbles: true }));
            target.scrollIntoView({ block: "center" });
            target.focus();
            say(`${name} is in ${TARGETS[target.id]}. Check it and press that form's upload button.`);
        } catch (error) {
            say(error.message);
        } finally {
            button.disabled = false;
        }
    });
})();
