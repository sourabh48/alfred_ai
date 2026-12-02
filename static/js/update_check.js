// ASSIST2-016: ask whether a newer release exists; read only, nothing is downloaded or installed.
document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("updateCheckButton");
    if (!button) return;
    const status = document.getElementById("updateCheckStatus");
    button.addEventListener("click", async () => {
        button.disabled = true; status.textContent = "Asking GitHub…";
        try {
            const result = await Alfred.fetchJSON("/api/ai/update-check/");
            status.replaceChildren(result.text + (result.current ? ` This build: ${result.current}.` : ""));
            if (result.url) {
                const link = document.createElement("a");
                link.href = result.url; link.target = "_blank"; link.rel = "noopener noreferrer";
                link.textContent = `Read about ${result.release}`;
                status.append(" ", link);
            }
        } catch (error) { status.textContent = error.message; } finally { button.disabled = false; }
    });
});
