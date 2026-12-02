// ASSIST2-011: ask the local vision model about a photo; the raw image goes only to this PC's ALFRED, nothing is saved.
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("imageQuestionForm");
    if (!form) return;
    const file = document.getElementById("imageQuestionFile"), text = document.getElementById("imageQuestionText");
    const status = document.getElementById("imageQuestionStatus"), out = document.getElementById("imageQuestionAnswer");
    form.addEventListener("submit", async event => {
        event.preventDefault();
        const photo = file.files[0];
        if (!photo) { status.textContent = "Choose a photo first."; return; }
        if (photo.size > 8 * 1024 * 1024) { status.textContent = "Photos are limited to 8 MB."; return; }
        const button = form.querySelector("button"); button.disabled = true; out.replaceChildren();
        status.textContent = "The local AI is reading the photo…";
        try {
            const result = await Alfred.fetchJSON("/api/ai/image-question/", {method: "POST", body: photo,
                headers: {"Content-Type": photo.type || "application/octet-stream", "X-Alfred-Question": encodeURIComponent(text.value)}});
            const answer = document.createElement("p"); answer.textContent = result.answer;
            const note = document.createElement("p"); note.className = "small text-body-secondary"; note.textContent = `${result.note} Model: ${result.local_model}.`;
            out.append(answer, note);
            status.textContent = "Answer ready.";
        } catch (error) {
            status.textContent = error.message || "The photo could not be read. Nothing was sent anywhere else.";
        } finally { button.disabled = false; }
    });
});
