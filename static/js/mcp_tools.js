// ASSIST2-012: the manager's local MCP programs; a read-only tool runs once, only for the question it is picked for.
document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("mcpTools");
    if (!panel) return;
    const URL = "/api/ai/mcp-servers/", $ = id => document.getElementById(id);
    const status = $("mcpStatus"), list = $("mcpServers"), ask = $("mcpAskForm"), tool = $("mcpTool"), fields = $("mcpFields");
    let server = null, tools = [];
    const say = text => { status.textContent = text; };
    const post = body => Alfred.fetchJSON(URL, {method: "POST", body: JSON.stringify(body)});

    function render(data) {
        if (!data.can_manage) { say("Only the person who manages ALFRED on this PC can add programs here."); return; }
        $("mcpManage").hidden = false;
        list.replaceChildren(...data.servers.map(item => {
            const row = document.createElement("li"), use = document.createElement("button"), drop = document.createElement("button");
            row.append(`${item.name} — ${item.command} `);
            use.type = drop.type = "button";
            use.className = "btn btn-link btn-sm"; use.textContent = `Use ${item.name}`;
            drop.className = "btn btn-link btn-sm text-danger"; drop.textContent = `Remove ${item.name}`;
            use.addEventListener("click", () => load(item));
            drop.addEventListener("click", () => post({action: "remove", id: item.id}).then(render).catch(error => say(error.message)));
            row.append(use, drop);
            return row;
        }));
        if (!data.servers.length) say("No programs added.");
    }

    async function load(item) {
        say(`Asking ${item.name} which read-only tools it has…`);
        ask.hidden = true;
        try {
            tools = (await Alfred.fetchJSON(`${URL}?server=${encodeURIComponent(item.id)}`)).tools;
        } catch (error) { say(error.message); return; }
        server = item;
        if (!tools.length) { say(`${item.name} offers no read-only tools.`); return; }
        tool.replaceChildren(...tools.map(entry => new Option(`${entry.name}: ${entry.description}`, entry.name)));
        showFields();
        ask.hidden = false;
        say(`${tools.length} read-only tool(s) from ${item.name}. Nothing runs until you ask.`);
    }

    function showFields() {
        const chosen = tools.find(entry => entry.name === tool.value);
        fields.replaceChildren(...(chosen ? chosen.fields : []).flatMap(field => {
            const label = document.createElement("label"), input = document.createElement("input");
            label.className = "form-label"; label.htmlFor = `mcpField-${field.name}`; label.textContent = field.name;
            input.className = "form-control mb-2"; input.id = `mcpField-${field.name}`; input.dataset.name = field.name;
            input.dataset.type = field.type; input.required = field.required;
            return [label, input];
        }));
    }
    tool.addEventListener("change", showFields);

    $("mcpAddForm").addEventListener("submit", event => {
        event.preventDefault();
        const args = $("mcpArgs").value.split("\n").map(line => line.trim()).filter(Boolean);
        post({action: "add", name: $("mcpName").value, command: $("mcpCommand").value.trim(), args})
            .then(data => { event.target.reset(); render(data); say("Program added."); }).catch(error => say(error.message));
    });

    ask.addEventListener("submit", async event => {
        event.preventDefault();
        const args = {};
        fields.querySelectorAll("input").forEach(input => {
            if (input.value === "") return;
            args[input.dataset.name] = input.dataset.type === "boolean" ? input.value.toLowerCase() === "true"
                : ["number", "integer"].includes(input.dataset.type) ? Number(input.value) : input.value;
        });
        const button = ask.querySelector("button"), out = $("mcpAnswer");
        button.disabled = true; out.replaceChildren(); say(`Running ${tool.value} once…`);
        try {
            const result = await post({action: "ask", id: server.id, tool: tool.value, arguments: args, question: $("mcpQuestion").value, consent: true});
            const answer = document.createElement("p"), note = document.createElement("p");
            answer.textContent = result.answer;
            note.className = "small text-body-secondary";
            note.textContent = `Source: ${tool.value} from ${server.name}, not checked by ALFRED. Model: ${result.local_model || "local"}.`;
            out.append(answer, note);
            say("Answer ready.");
        } catch (error) { say(error.message); } finally { button.disabled = false; }
    });

    panel.addEventListener("toggle", () => {
        if (panel.open && !panel.dataset.loaded) {
            panel.dataset.loaded = "1";
            Alfred.fetchJSON(URL).then(render).catch(error => say(error.message));
        }
    });
});
