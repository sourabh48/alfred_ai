document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("intelligencePanel")) return;
    if(new URLSearchParams(location.search).has("scope"))document.getElementById("intelligenceOptions").open=true;
    const query = document.getElementById("intelligenceQuery");
    const scope = document.getElementById("intelligenceScope");
    const documentChoice = document.getElementById("intelligenceDocument");
    const statementChoice = document.getElementById("intelligenceStatement");
    const financialChoice = document.getElementById("intelligenceFinancial");
    const webSearch = document.getElementById("intelligenceWebSearch");
    const feedback = document.getElementById("intelligenceFeedback");
    const answers = document.getElementById("intelligenceAnswers");
    const memoryText = document.getElementById("intelligenceMemoryText");
    const verified = document.getElementById("intelligenceMemoryVerified");
    const form = document.getElementById("intelligenceForm");
    const newConversation = document.getElementById("intelligenceNew");
    const retry = document.getElementById("intelligenceRetry");
    const empty = document.getElementById("intelligenceEmpty");
    // Suggestion chips ask straight away, like typing the question and pressing Ask.
    empty.querySelectorAll("[data-ask]").forEach(chip => chip.addEventListener("click", () => { query.value = chip.dataset.ask; form.requestSubmit(); }));
    const localStatus = document.getElementById("intelligenceLocalStatus");
    const historyForm = document.getElementById("conversationHistoryForm");
    const historyConsent = document.getElementById("conversationHistoryConsent");
    const historyDays = document.getElementById("conversationHistoryDays");
    const historyTitle = document.getElementById("conversationHistoryTitle");
    const historyRename = document.getElementById("conversationHistoryRename");
    const historySearch = document.getElementById("conversationHistorySearch");
    const historySearchMessages = document.getElementById("conversationHistorySearchMessages");
    const historyList = document.getElementById("conversationHistoryList");
    const historyFeedback = document.getElementById("conversationHistoryFeedback");
    const historyCurrent = document.getElementById("conversationHistoryCurrent");
    const historyClear = document.getElementById("conversationHistoryClear");
    const historyDisable = document.getElementById("conversationHistoryDisable");
    const historyRefresh = document.getElementById("conversationHistoryRefresh");
    const sourcePanel = document.getElementById("intelligenceSources");
    const sourceItems = document.getElementById("intelligenceSourceItems");
    const sourceStatus = document.getElementById("intelligenceSourcesStatus");
    const sourceSelected = document.getElementById("intelligenceSourcesSelected");
    const sourcePrevious = document.getElementById("intelligenceSourcesPrevious");
    const sourceNext = document.getElementById("intelligenceSourcesNext");
    const sourceRefresh = document.getElementById("intelligenceSourcesRefresh");
    const sourceReset = document.getElementById("intelligenceSourcesReset");
    let active = true, generation = 0, cloudAvailable = false, pending = false;
    let historyPolicy = null, conversation = null, requestToken = null, historyBlocked = false;
    let historyMessageMatches = null;
    let controlsLoading = true;
    let pageDialogue = [];
    let registeredTools = [];
    const toolPolicy = document.getElementById('intelligenceToolPolicy');
    const toolList = document.getElementById('intelligenceToolsList');
    let streamRequest = null;
    const stopGeneration = document.getElementById('intelligenceStop');
    stopGeneration.addEventListener('click', () => streamRequest?.abort());
    let sourceRequest = 0, picker = null;
    const mic = document.getElementById("intelligenceMic"), speechHint = document.getElementById("intelligenceSpeechHint");
    let speech = {listen:false, speak:false};
    function resetSources() {
        sourceRequest++; picker = null; sourcePanel.classList.add("d-none");
        sourceItems.replaceChildren(); sourceSelected.replaceChildren(); sourceStatus.textContent = "";
    }
    function sourceControls() {
        const locked = !active || pending || picker?.loading || picker?.blocked;
        form.querySelector('button[type="submit"]').disabled = !active || pending || Boolean(picker?.loading);
        sourcePrevious.disabled = locked || !picker?.index;
        sourceNext.disabled = locked || !picker?.next;
        sourceRefresh.disabled = !active || pending || picker?.loading;
        sourceReset.disabled = !active || pending || picker?.loading || picker?.blocked;
        sourceItems.querySelectorAll("input").forEach(input => { input.disabled = locked || input.dataset.selectable !== "true"; });
        sourceSelected.querySelectorAll("button").forEach(button => { button.disabled = locked; });
    }
    function renderSelection() {
        sourceSelected.replaceChildren();
        for (const item of picker.selected.values()) {
            const row = document.createElement("li"); row.className = "d-flex flex-wrap gap-2 align-items-center mb-2";
            const text = document.createElement("span"); text.textContent = picker.documentMode ? `${item.record_type} record #${item.record_id} · ${item.name}` : item.name;
            const remove = document.createElement("button"); remove.type = "button"; remove.className = "btn btn-outline-secondary btn-sm";
            remove.textContent = "Remove"; remove.setAttribute("aria-label", `Remove ${text.textContent}`);
            remove.addEventListener("click", () => {
                const identity = picker.documentMode ? item.record_id : item.document_id;
                picker.explicit = true; picker.selected.delete(identity);
                const input = sourceItems.querySelector(`input[value="${identity}"]`); if (input) input.checked = false;
                renderSelection();
            });
            row.append(text,remove); sourceSelected.append(row);
        }
        if (!picker.selected.size) {
            const item = document.createElement("li"); item.textContent = picker.explicit || picker.count > 5
                ? (picker.documentMode ? "No records selected. Select reviewed records before sending." : "No sources selected. Select a reviewed file before sending.")
                : "Automatic review of all linked files (up to five); choose files to use explicit selection.";
            sourceSelected.append(item);
        }
        sourceStatus.textContent = `Page ${picker.index + 1} · ${picker.count} linked ${picker.documentMode ? 'records' : 'files'} · ${picker.selected.size}/${picker.limit} selected. ${picker.documentMode || picker.count > 5 ? 'Explicit selection required.' : ''}`;
        sourceReset.textContent = picker.documentMode || picker.count > 5 ? "Clear selection" : "Use automatic sources";
        sourceControls();
    }
    async function loadSourcePage(cursor = null, index = 0) {
        if (!picker || pending || !active) return;
        const request = ++sourceRequest, state = picker, ticket = generation;
        state.loading = true; state.blocked = false; sourceStatus.textContent = "Checking source revisions…";
        sourcePanel.classList.remove("d-none"); sourcePanel.setAttribute("aria-busy", "true"); sourceControls();
        const [kind,id] = state.key.split(":");
        try {
            const path = state.documentMode ? `/api/ai/financial-documents/${kind}/${id}/` : `/api/ai/financial-evidence/${kind}/${id}/documents/`;
            const page = await Alfred.fetchJSON(`${path}${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`);
            if (!active || ticket !== generation || request !== sourceRequest || picker !== state) return;
            if ((!state.documentMode && !page.supported) || !page.count) {
                state.count = 0;
                if (state.documentMode) { state.blocked = true; sourceItems.replaceChildren(); sourceStatus.textContent = "No supported linked records. Choose another document in Documents; no evidence can be inferred."; }
                else sourcePanel.classList.add("d-none");
                return;
            }
            if (state.catalog && state.catalog !== page.catalog_token) throw Object.assign(new Error("The source list changed. Refresh and select current revisions."), {status:409});
            state.catalog = page.catalog_token; state.count = page.count; state.next = page.next_cursor; state.index = index;
            state.pages[index] = page.page_cursor; sourceItems.replaceChildren();
            if (state.documentMode) document.getElementById("intelligenceFinancialDocumentContext").textContent = `${page.document_name} · ${kind} import · reviewed fields only. Answers are page-only, not saved to history. No totals, inferred currency or arbitrary PDF questions.`;
            page.items.forEach(item => {
                const row = document.createElement("li"); row.className = "mb-3";
                const label = document.createElement("label"); label.className = "d-flex gap-2 align-items-start";
                const identity = state.documentMode ? item.record_id : item.document_id;
                const input = document.createElement("input"); input.type = "checkbox"; input.value = identity;
                input.dataset.selectable = String(item.selectable); input.checked = state.selected.has(identity);
                const detail = document.createElement("span"); detail.textContent = `${state.documentMode ? `${item.record_type} record #${item.record_id} · ` : ''}${item.name || 'Source unavailable'} · ${(item.type || kind).replaceAll('_',' ')} · uploaded ${item.uploaded_at ? new Date(item.uploaded_at).toLocaleDateString() : 'not recorded'} · ${(item.verification || 'unavailable').replaceAll('_',' ')} · ${(item.freshness || 'unavailable').replaceAll('_',' ')}`;
                input.addEventListener("change", () => {
                    if (input.checked && state.selected.size >= state.limit) { input.checked = false; sourceStatus.textContent = `${state.documentMode ? 'Three-record' : 'Five-source'} limit reached. Remove a selected source first; your selection is preserved.`; return; }
                    state.explicit = true;
                    if (input.checked) state.selected.set(identity,item); else state.selected.delete(identity);
                    renderSelection();
                });
                label.append(input,detail); row.append(label);
                const eligibility = document.createElement("p"); eligibility.className = "small mb-1";
                const grounding = item.grounding;
                eligibility.textContent = grounding?.status === "reviewed_fields_only"
                    ? `Eligible fields only: ${grounding.eligible_fields.map(field => field.replaceAll('_',' ')).join(', ')}. `
                    : `Not eligible: ${(grounding?.status || 'source_unavailable').replaceAll('_',' ')}. `;
                eligibility.append(document.createTextNode("Full-document Q&A is unsupported. Owner review is not bank/broker authentication; currency is not inferred. Sources are rechecked when sending."));
                row.append(eligibility);
                if (safeCitation(item.url)) { const link = document.createElement("a"); link.href = item.url; link.textContent = "Review source"; row.append(link); }
                sourceItems.append(row);
            });
            renderSelection();
        } catch (error) {
            if (!active || ticket !== generation || request !== sourceRequest || picker !== state) return;
            state.blocked = true; sourceStatus.textContent = `${error.message} Refresh the source list; your question draft is preserved.`;
            if ([401,403].includes(error.status)) forgetPrivatePage();
        } finally {
            if (picker === state && request === sourceRequest) { state.loading = false; sourcePanel.setAttribute("aria-busy", "false"); sourceControls(); }
        }
    }
    function ensureSources() {
        const documentMode = scope.value === "financial_document";
        const key = active ? (documentMode ? requestedDocumentKey : scope.value === "financial_records" ? financialChoice.value : "") : "";
        if (picker?.key === key && picker?.documentMode === documentMode) { sourceControls(); return; }
        if (pending) { sourceControls(); return; }
        resetSources();
        if (!key) return;
        document.getElementById("intelligenceSourcesTitle").textContent = documentMode ? "Choose reviewed records from this document" : "Choose financial source documents";
        document.getElementById("intelligenceSourcesHelp").textContent = documentMode ? "Select one to three current reviewed records across pages. No records are chosen automatically; only reviewed fields from this document are used. Owner review does not establish independent authenticity." : "Browse every linked source. Select one to five reviewed files across pages. Only selected revisions will be used; other files are not silently included. Owner confirmation is not independent authentication.";
        picker = {key,documentMode,limit:documentMode ? 3 : 5,loading:false,blocked:false,count:0,catalog:null,next:null,index:0,pages:[null],explicit:documentMode,selected:new Map()};
        loadSourcePage();
    }
    sourcePrevious.addEventListener("click", () => loadSourcePage(picker.pages[picker.index - 1],picker.index - 1));
    sourceNext.addEventListener("click", () => loadSourcePage(picker.next,picker.index + 1));
    sourceRefresh.addEventListener("click", () => { resetSources(); ensureSources(); });
    sourceReset.addEventListener("click", () => {
        picker.selected.clear(); picker.explicit = picker.documentMode || picker.count > 5;
        sourceItems.querySelectorAll("input").forEach(input => { input.checked = false; }); renderSelection();
    });
    const historyEnabled = () => Boolean(historyPolicy?.available && historyPolicy.enabled);
    function updateHistoryControls() {
        historyRefresh.disabled = !active || pending || controlsLoading;
        const locked = !active || pending || !historyPolicy?.available;
        historyConsent.disabled = locked; historyDays.disabled = locked;
        historyForm.querySelector("button").disabled = locked;
        historyTitle.disabled = locked || !historyEnabled();
        historyRename.disabled = locked || !historyEnabled() || !conversation;
        historySearch.disabled = locked || !historyEnabled();
        historySearchMessages.disabled = locked || !historyEnabled() || !historySearch.value.trim();
        historyClear.disabled = !active || pending || !historyPolicy?.conversations;
        historyDisable.disabled = !active || pending || !(historyPolicy?.enabled || historyPolicy?.conversations);
        historyList.querySelectorAll("button").forEach(button => { button.disabled = !active || pending; });
        updateScope();
    }
    function clearConversation(clearDraft = false) {
        streamRequest?.abort();
        generation++; conversation = null; requestToken = null; historyBlocked = false;
        pageDialogue = [];
        resetSources();
        answers.replaceChildren(); empty.hidden = false; retry.hidden = true;
        if (clearDraft) { query.value = ""; historyTitle.value = ""; }
        updateHistoryControls();
    }
    function forgetPrivatePage() {
        streamRequest?.abort();
        active = false; generation++; conversation = null; historyPolicy = null; requestToken = null; historyBlocked = false;
        pageDialogue = [];
        resetSources();
        answers.replaceChildren(); documentChoice.replaceChildren(); statementChoice.replaceChildren(); financialChoice.replaceChildren(); empty.hidden = false;
        document.getElementById("intelligenceFinancialDocumentContext").textContent = "";
        historyList.replaceChildren(); historyTitle.value = ""; historySearch.value = "";
        historyMessageMatches = null;
        document.getElementById("conversationHistoryMatches").textContent = "";
        historyConsent.checked = false; historyDays.value = "7";
        query.value = ""; memoryText.value = ""; verified.checked = false;
        feedback.textContent = ""; historyFeedback.textContent = ""; retry.hidden = true;
        document.getElementById("conversationHistoryStatus").textContent = "Checking local policy";
        updateHistoryControls();
    }
    function applyHistory(data) {
        historyPolicy = data.policy;
        historyMessageMatches = data.message_search
            ? new Set(data.conversations.filter(record => record.matches_search).map(record => record.id)) : null;
        if (!historyEnabled()) historySearch.value = "";
        if (conversation && (!historyEnabled() || !(data.conversations || []).some(record => record.id === conversation.id))) {
            clearConversation();
            historyFeedback.textContent = "Conversation no longer available. Its displayed turns were cleared; your unsent draft is preserved.";
        }
        document.getElementById("conversationHistoryStatus").textContent = !historyPolicy.available
            ? "Switched off on this PC" : historyEnabled() ? "On · local only" : "Off";
        historyDays.value = historyPolicy.retention_days || "";
        historyList.replaceChildren();
        (data.conversations || []).forEach(record => {
            const item = document.createElement("li"); item.className = "d-flex flex-wrap gap-2 align-items-center mb-2";
            item.dataset.conversationId = record.id;
            const open = document.createElement("button"); open.type = "button"; open.className = "btn btn-outline-primary btn-sm";
            open.textContent = record.title; open.setAttribute("aria-label", `Reopen ${record.title}`);
            open.addEventListener("click", () => historyRequest(`/api/ai/conversations/${record.id}/`, {}, saved => {
                clearConversation(); conversation = saved;
                historyTitle.value = saved.title;
                saved.turns.forEach(turn => renderTurn(turn, turn, generation, true));
                historyFeedback.textContent = "Historical hypotheses only. Reopen source records or ask again for current evidence. Your unsent draft is preserved.";
            }));
            const remove = document.createElement("button"); remove.type = "button"; remove.className = "btn btn-outline-danger btn-sm";
            remove.textContent = "Delete"; remove.setAttribute("aria-label", `Delete ${record.title}`);
            remove.addEventListener("click", () => {
                if (!confirm("Delete this conversation from current local history? Older backups may retain it.")) return;
                historyRequest(`/api/ai/conversations/${record.id}/`, {method:"DELETE"}, () => {
                    if (conversation?.id === record.id) clearConversation();
                    historyFeedback.textContent = "Conversation deleted locally. Older backups may retain copies.";
                }, true);
            });
            const age = document.createElement("span"); age.className = "small text-muted";
            age.textContent = new Date(record.updated_at).toLocaleString([], {dateStyle:"medium", timeStyle:"short"});
            item.append(open, remove, age); historyList.append(item);
        });
        filterHistory();
        updateHistoryControls();
        if (requestedChat && historyEnabled()) {  // a recent conversation chosen on Home; opened once, after this load ends
            const row = [...historyList.children].find(item => item.dataset.conversationId === requestedChat);
            requestedChat = "";
            if (row) setTimeout(() => row.querySelector("button").click()); else historyFeedback.textContent = "That conversation is no longer saved.";
        }
    }
    function filterHistory() {
        const term = historySearch.value.trim().toLocaleLowerCase();
        let matches = 0;
        historyList.querySelectorAll("li").forEach(item => {
            const match = historyMessageMatches ? historyMessageMatches.has(item.dataset.conversationId)
                : item.firstElementChild.textContent.toLocaleLowerCase().includes(term);
            item.classList.toggle("d-none", !match);
            if (match) matches++;
        });
        document.getElementById("conversationHistoryMatches").textContent = historyEnabled()
            ? `Showing ${matches} of ${historyList.children.length} saved ${historyMessageMatches ? 'conversations. Titles and saved messages searched locally.' : 'titles. Search stays on this page.'}` : "";
    }
    historySearch.addEventListener("input", () => { historyMessageMatches = null; filterHistory(); updateHistoryControls(); });
    historySearchMessages.addEventListener('click', async () => {
        if (!historyEnabled() || !historySearch.value.trim()) return;
        await historyRequest('/api/ai/conversations/search/', {method:'POST',body:JSON.stringify({query:historySearch.value})}, data => {
            applyHistory(data);
            historyFeedback.textContent = 'Saved messages searched locally. Your draft is preserved.';
        });
        if (active && !historySearchMessages.disabled) historySearchMessages.focus();
    });
    function chatTitle(text) {  // named after its first question, like a chat app; 30 characters stay inside the 128-byte limit
        const letters = Array.from(text.replace(/\s+/g, " ").trim());
        return letters.length ? letters.slice(0, 30).join("") + (letters.length > 30 ? "…" : "") : "Chat";
    }
    function dialogueSnippet(text) {
        const encoder = new TextEncoder(); let snippet = "", size = 0;
        for (const character of text) {
            const bytes = encoder.encode(character).length;
            if (size + bytes > 768) break;
            snippet += character; size += bytes;
        }
        return snippet;
    }
    document.getElementById("conversationTitleForm").addEventListener("submit", event => {
        event.preventDefault();
        if (!conversation || !historyEnabled()) return;
        historyRequest(`/api/ai/conversations/${conversation.id}/`, {method:"PATCH",body:JSON.stringify({title:historyTitle.value,revision:conversation.revision})}, saved => {
            conversation = {...conversation,...saved}; requestToken = null;
            historyFeedback.textContent = "Title saved locally. The transcript and original expiry are unchanged.";
        }, true);
    });
    async function refreshHistory() {
        const ticket = generation;
        let data;
        try { data = await Alfred.fetchJSON("/api/ai/conversations/"); }
        catch (error) { if (active && ticket === generation && [401,403].includes(error.status)) forgetPrivatePage(); throw error; }
        if (active && ticket === generation) applyHistory(data);
    }
    async function historyRequest(url, options, completed, refresh = false) {
        if (pending || !active) return;
        const ticket = generation, askButton = form.querySelector('button[type="submit"]');
        pending = true; query.readOnly = true; askButton.disabled = true; answers.setAttribute("aria-busy", "true");
        updateHistoryControls(); newConversation.disabled = true;
        try {
            const data = await Alfred.fetchJSON(url, options);
            if (!active || ticket !== generation) return;
            completed(data);
            if (refresh) {
                historyPolicy = null;
                await refreshHistory().catch(error => { if (active) historyFeedback.textContent = `History status could not refresh. Reload before sending. ${error.message}`; });
            }
        } catch (error) {
            if (active && ticket === generation) {
                if ([401,403].includes(error.status)) forgetPrivatePage();
                historyFeedback.textContent = error.message;
                if (error.status === 409 && conversation) {
                    historyBlocked = true;
                    historyFeedback.textContent += " Reopen the conversation before another change. Your draft is preserved.";
                }
            }
        }
        finally {
            pending = false; query.readOnly = false; askButton.disabled = !active;
            answers.setAttribute("aria-busy", "false"); newConversation.disabled = !active; updateHistoryControls();
        }
    }
    historyRefresh.addEventListener('click', async () => {
        historyPolicy = null;
        await historyRequest('/api/ai/conversations/', {}, data => {
            applyHistory(data);
            if (!conversation) historyBlocked = false;
            historyFeedback.textContent = 'History status refreshed. Your draft and retention choices are preserved.';
        });
        if (active) historyRefresh.focus();
    });
    historyForm.addEventListener("submit", event => {
        event.preventDefault();
        historyRequest("/api/ai/conversations/policy/", {method:"PUT", body:JSON.stringify({enabled:true, consent:historyConsent.checked, days:historyDays.value ? Number(historyDays.value) : null})}, () => {
            historyConsent.checked = false;
            historyFeedback.textContent = "Local history choice saved. Earlier page-only messages are not imported.";
            clearConversation();
        }, true);
    });
    historyDisable.addEventListener("click", () => {
        if (!confirm("Disable history and clear all current local conversations? Backups may retain copies.")) return;
        historyRequest("/api/ai/conversations/policy/", {method:"PUT", body:JSON.stringify({enabled:false})}, () => {
            clearConversation(); historyConsent.checked = false; historyFeedback.textContent = "History disabled and cleared locally.";
        }, true);
    });
    historyClear.addEventListener("click", () => {
        if (!confirm("Clear all current local conversations? Your history choice stays on; backups may retain copies.")) return;
        historyRequest("/api/ai/conversations/clear/", {method:"POST", body:JSON.stringify({confirm:true})}, () => {
            clearConversation(); historyFeedback.textContent = "All current local conversations cleared. Backups may retain copies.";
        }, true);
    });
    function setLocalStatus(text, state) {
        localStatus.textContent = text; localStatus.dataset.state = state;
        if (text.startsWith("Ollama")) document.dispatchEvent(new CustomEvent("alfred:engine", {detail: {online: state === "ready"}}));  // the ALFRED core is never "ready" without its engine
    }
    function updateScope() {
        const tool = active ? registeredTools.find(item => item.scope === scope.value) : null;
        toolPolicy.textContent = !active ? 'Tool access is unavailable. Sign in or reload to check your session.' : scope.value === 'general'
            ? "Choose local records to include a module's evidence for this question."
            : scope.value === 'research' ? 'ALFRED picks, step by step, which of your money, savings-goal, family, trip and Career records to read (at most five reads). Reads only; nothing is changed or sent off this PC.'
            : tool ? `Selected data tool: ${tool.title}. Reads only your records; does not change them or contact external providers.`
            : 'Tool permission details are unavailable. Source reads still require server checks; reload to recheck permissions.';
        toolPolicy.dataset.tool = tool?.name || '';
        if (active && scope.value === 'career') toolPolicy.textContent += ' Page-only progress snapshot; saved stages do not verify submissions. Open Career to review or update them.';
        scope.disabled = !active || pending;
        const documents = scope.value === "documents";
        document.getElementById("intelligenceDocumentField").classList.toggle("d-none", !documents);
        documentChoice.disabled = !documents || pending || !active;
        const statements = scope.value === "bank_statements";
        document.getElementById("intelligenceStatementField").classList.toggle("d-none", !statements);
        statementChoice.disabled = !statements || pending || !active;
        const financial = scope.value === "financial_records";
        document.getElementById("intelligenceFinancialField").classList.toggle("d-none", !financial);
        financialChoice.disabled = !financial || pending || !active;
        const documentQuestion = scope.value === "financial_document";
        document.getElementById("intelligenceFinancialDocumentField").classList.toggle("d-none", !documentQuestion);
        historyCurrent.textContent = documentQuestion ? "Document questions are page-only · never saved to conversation history"
            : scope.value === 'career' ? 'Career progress is page-only · never saved to conversation history'
            : scope.value === 'research' ? 'Questions across your records are page-only · never saved to conversation history'
            : conversation ? `Saved locally: ${conversation.title} · expires ${new Date(conversation.expires_at).toLocaleString()}`
            : historyEnabled() ? "New local conversation · saved only after a successful local answer" : "Page-only conversation";
        ensureSources();
        if (scope.value !== "general") webSearch.checked = false;
        webSearch.disabled = scope.value !== "general";
    }
    async function refreshControls() {
        const ticket = generation;
        cloudAvailable = false;
        // Cloud policy status must not gate independent owner-only source browsing.
        const [insights, history, policy, tools] = await Promise.all([
            Alfred.fetchJSON("/api/ai/personal-insights/?assistant_status=1"),
            Alfred.fetchJSON("/api/ai/conversations/").catch(error => {
                // One local read retry covers transient cold-vault contention; auth errors never retry.
                if (active && ticket === generation && error.status === 503) return Alfred.fetchJSON("/api/ai/conversations/");
                throw error;
            }).then(data => ({data}), error => ({error})),
            Alfred.fetchJSON("/api/ai/memories/reason/").then(data => ({data}), error => ({error})),
            Alfred.fetchJSON('/api/ai/tools/').then(data => ({data}), error => ({error}))
        ]);
        if (!active || ticket !== generation) return;
        if ([policy.error,history.error,tools.error].some(error => error && [401,403].includes(error.status))) {
            forgetPrivatePage(); feedback.textContent = "Session or policy permission is no longer available. Sign in or reload before continuing."; return;
        }
        const reasoning = policy.data;
        registeredTools = Array.isArray(tools.data?.tools) ? tools.data.tools : [];
        toolList.replaceChildren();
        registeredTools.forEach(tool => {
            const item = document.createElement('li'); item.textContent = `${tool.title} · Read only · Your records only`;
            toolList.append(item);
        });
        if (!registeredTools.length) { const item = document.createElement('li'); item.textContent = 'Tool permissions are unavailable. Reload to retry.'; toolList.append(item); }
        if (history.data) applyHistory(history.data);
        else {
            historyPolicy=null; historyBlocked=true; conversation=null; requestToken=null;
            historyList.replaceChildren(); updateHistoryControls();
            document.getElementById('conversationHistoryStatus').textContent='Unavailable · reload to recheck';
            historyFeedback.textContent='History is unavailable. Page-only Career and reviewed-document questions can still use selected local sources. Retry history status before using conversation modes. Your draft is preserved.';
        }
        documentChoice.replaceChildren(new Option("Choose verified evidence", ""));
        (insights.assistant_documents || []).forEach(item => documentChoice.append(new Option(item.label, item.id)));
        const selectedDocument = documentChoice.value || requestedDocument;
        if (/^[1-9]\d{0,15}$/.test(selectedDocument || "") && ![...documentChoice.options].some(option => option.value === selectedDocument)) {
            const record = await Alfred.fetchJSON(`/api/ai/closure-evidence/${selectedDocument}/`);
            if (!active || ticket !== generation) return;
            documentChoice.append(new Option(`Verified closure record #${record.record_id}`, record.record_id));
        }
        if ([...documentChoice.options].some(option => option.value === selectedDocument)) documentChoice.value = selectedDocument;
        const selectedStatement = statementChoice.value || requestedTransaction;
        statementChoice.replaceChildren(new Option("Choose a source transaction", ""));
        (insights.assistant_statement_records || []).forEach(item => statementChoice.append(new Option(item.label, item.id)));
        if (/^[1-9]\d{0,15}$/.test(selectedStatement || "") && ![...statementChoice.options].some(option => option.value === selectedStatement)) {
            const record = await Alfred.fetchJSON(`/api/ai/statement-evidence/${selectedStatement}/`);
            if (!active || ticket !== generation) return;
            statementChoice.append(new Option(`${record.statement.document_name} · ${record.current.transaction_date} · record #${record.transaction_id}`, record.transaction_id));
        }
        if ([...statementChoice.options].some(option => option.value === selectedStatement)) statementChoice.value = selectedStatement;
        const selectedFinancial = financialChoice.value || requestedFinancial;
        financialChoice.replaceChildren(new Option("Choose a canonical record", ""));
        (insights.assistant_financial_records || []).forEach(item => financialChoice.append(new Option(item.label, `${item.kind}:${item.id}`)));
        if (/^(expense|budget|loan|investment|baseline):[1-9]\d{0,15}$/.test(selectedFinancial || "") && ![...financialChoice.options].some(option => option.value === selectedFinancial)) {
            const [kind,id] = selectedFinancial.split(":");
            const record = await Alfred.fetchJSON(`/api/ai/financial-evidence/${kind}/${id}/`);
            if (!active || ticket !== generation) return;
            financialChoice.append(new Option(`${kind} record #${record.record_id}`, selectedFinancial));
        }
        if ([...financialChoice.options].some(option => option.value === selectedFinancial)) financialChoice.value = selectedFinancial;
        cloudAvailable = Boolean(reasoning?.provider_available && reasoning.policy.enabled);
        setLocalStatus(insights.local_model_status === "available" ? "Ollama available" : "Ollama unavailable", insights.local_model_status === "available" ? "ready" : "unavailable");
        document.getElementById("intelligenceCloudStatus").textContent = !reasoning ? "Cloud policy unavailable · cloud disabled" : !reasoning.real_provider_enabled
            ? (cloudAvailable ? "Synthetic cloud testing · Gemini disabled" : "Gemini disabled")
            : (cloudAvailable ? "Gemini · answers public questions by itself; personal ones stay on this PC" : "Gemini · add your key and tick the opt-in in Settings");
        if (policy.error) feedback.textContent = `${policy.error.message} Cloud is disabled. Reload to recheck its policy; local sources remain available.`;
        updateScope();
    }
    scope.addEventListener("change", updateScope);
    financialChoice.addEventListener("change", ensureSources);
    const requestedScope = new URLSearchParams(location.search).get("scope");
    const requestedTransaction = new URLSearchParams(location.search).get("transaction");
    const requestedDocument = new URLSearchParams(location.search).get("document");
    const requestedFinancial = `${new URLSearchParams(location.search).get("record_type")}:${new URLSearchParams(location.search).get("record_id")}`;
    const documentKind = new URLSearchParams(location.search).get("record_type"), documentId = new URLSearchParams(location.search).get("document_id");
    const requestedDocumentKey = /^(expense|loan|investment)$/.test(documentKind || "") && /^[1-9]\d*$/.test(documentId || "") && Number.isSafeInteger(Number(documentId)) ? `${documentKind}:${documentId}` : "";
    if (["finance","travel","career","bank_statements","financial_records","financial_document","documents","research"].includes(requestedScope)) scope.value = requestedScope;
    let requestedChat = new URLSearchParams(location.hash.slice(1)).get("chat") || "";
    if (requestedChat) history.replaceState(null, "", location.pathname + location.search);
    const requestedAsk = new URLSearchParams(location.hash.slice(1)).get("ask");  // APP2-012: a money alert's question, filled in, not sent
    if (requestedAsk) { query.value = requestedAsk.slice(0, 1024); history.replaceState(null, "", location.pathname + location.search); query.focus(); }
    query.addEventListener("keydown", event => {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
    });
    retry.addEventListener("click", () => form.requestSubmit());
    newConversation.addEventListener("click", () => {
        if (pending) return;
        clearConversation(true);
        feedback.textContent = "New conversation. Previous messages cleared from this page."; retry.hidden = true; query.focus();
    });
    function safeCitation(url) {
        return ['/career/','/loans/','/expenses/','/mobility/','/bike-service/'].includes(url) || /^\/settings\/#memory-[a-f0-9]{32}$/.test(url || "") || /^\/documents\/statements\/\d+\/transactions\/\d+\/$/.test(url || "") || /^\/documents\/(investments|loans)\/\d+\/records\/\d+\/$/.test(url || "") || /^\/documents\/loan-closures\/\d+\/$/.test(url || "") || /^\/ai\/financial-records\/(expense|budget|loan|investment|baseline)\/\d+\/$/.test(url || "");
    }
    function renderTurn(payload, result, ticket, historical = false) {
        const row = document.createElement("article");
        const userMessage = document.createElement("div"); userMessage.className = "conversation-message conversation-message--user";
        const userLabel = document.createElement("span"); userLabel.className = "conversation-label"; userLabel.textContent = "You";
        const question = document.createElement("p"); question.textContent = payload.query; userMessage.append(userLabel, question);
        const assistantMessage = document.createElement("div"); assistantMessage.className = "conversation-message mt-3";
        const label = document.createElement("span"); label.className = "conversation-label";
        label.textContent = result.grounding === "canonical_record_overview" ? "Recorded sources · AI unavailable" : result.provider === "local_evidence" ? "Local evidence check · no model used" : `AI hypothesis · ${result.provider === "ollama" ? "Ollama (local)" : result.provider === "mock" ? "Mock (synthetic)" : result.provider === "gemini" ? "Gemini (your key)" : "Approved cloud"}`;
        if (result.provider === "ollama" && typeof result.local_model === "string") label.textContent += ` · ${result.local_model}`;
        if (result.provider === "ollama" && Number.isFinite(result.answer_seconds)) label.textContent += ` · ${result.answer_seconds} s`;
        if (typeof result.skill_used === "string") label.textContent += ` · skill: ${result.skill_used}`;
        const answer = result.provider !== 'local_evidence' && !result.narrative_withheld
            ? Alfred.renderAnswerMarkdown(result.answer) : document.createElement('p');
        if (result.provider === 'local_evidence' || result.narrative_withheld) answer.textContent = result.answer;
        if (historical) label.textContent = `Historical AI hypothesis · ${result.provider === 'gemini' ? 'Gemini (your key)' : 'Ollama (local)'} · saved ${new Date(result.saved_at).toLocaleString()}`;
        assistantMessage.append(label, answer); row.append(userMessage, assistantMessage);
        if (typeof result.web_search_text === "string" && result.web_search_text) {
            const searched = document.createElement("p"); searched.className = "small text-body-secondary mt-2";
            const found = (result.sources || []).filter(source => source.classification === "public_web_result").length;
            searched.textContent = `Searched ${result.web_search_text} · ${found} result${found === 1 ? "" : "s"} used`;
            assistantMessage.append(searched);
        }
        if (result.how) {  // APP2-004: who answered, the steps, the sources and what the number check removed
            const how = document.createElement("details"); how.className = "answer-how";
            const title = document.createElement("summary"); title.textContent = `How I got this · ${result.how.brain}`;
            const steps = document.createElement("ol");
            steps.append(...[...result.how.steps, ...result.how.removed.map(line => `Removed: ${line}`)].map(text => Object.assign(document.createElement("li"), { textContent: text })));
            how.append(title, steps);
            if (result.how.sources.length) how.append(Object.assign(document.createElement("p"), { className: "small text-body-secondary", textContent: "Sources: " + result.how.sources.map(source => `${source.ref} (${source.kind})`).join(", ") }));
            assistantMessage.append(how);
        }
        if (!historical && typeof result.answer === "string" && result.answer.trim()) {  // APP2-015: rate or correct; teaches ALFRED for you only
            const rate = document.createElement("form"); rate.className = "answer-feedback d-flex flex-wrap gap-2 mt-2 align-items-center";
            const up = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-outline-secondary btn-sm", textContent: "👍 Helpful" });
            const down = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-outline-secondary btn-sm", textContent: "👎 Wrong" });
            const fix = Object.assign(document.createElement("input"), { type: "text", className: "form-control form-control-sm w-auto flex-grow-1", maxLength: 1000, hidden: true, placeholder: "That's wrong, it's…" });
            fix.setAttribute("aria-label", "The right answer");
            const save = Object.assign(document.createElement("button"), { type: "submit", className: "btn btn-primary btn-sm", textContent: "Save correction", hidden: true });
            const said = Object.assign(document.createElement("span"), { className: "small" }); said.setAttribute("role", "status");
            const send = async body => {
                try {
                    const reply = await Alfred.fetchJSON("/api/ai/corrections/", { method: "POST", body: JSON.stringify({ question: payload.query, answer: result.answer, ...body }) });
                    said.textContent = reply.message; up.disabled = down.disabled = save.disabled = fix.disabled = true;
                } catch (error) { said.textContent = error.message || "Not saved. Try again."; }
            };
            up.addEventListener("click", () => send({ verdict: "up" }));
            down.addEventListener("click", () => { fix.hidden = save.hidden = false; fix.focus(); });
            rate.addEventListener("submit", event => { event.preventDefault(); send(fix.value.trim() ? { verdict: "down", correction: fix.value.trim() } : { verdict: "down" }); });
            rate.append(up, down, fix, save, said); assistantMessage.append(rate);
        }
        const evidence = document.createElement("details"); evidence.className = "conversation-evidence";
        const summary = document.createElement("summary"); summary.textContent = `Sources & evidence (${(result.sources || []).length})`;
        evidence.append(summary); assistantMessage.append(evidence);
        if (!result.sources?.length) { const note = document.createElement("p"); note.textContent = result.grounding?.startsWith("instant_") ? "No personal records were needed for this answer." : "Insufficient evidence for personal facts. This answer has no matching verified source."; evidence.append(note); }
        (result.sources || []).forEach(source => {
            const reference = document.createElement("p"); reference.textContent = `Source: ${source.ref} · ${source.classification}`;
            evidence.append(reference);
            const types = {owner_reviewed_document_record:"Owner-reviewed document fields · not independent authentication", owner_verified_statement:"Owner-confirmed memory", canonical_financial_baseline:"Canonical financial records (currency-limited)", canonical_record:"Canonical stored record · not independent authentication", owner_travel_preferences:"Your saved Travel preferences", verified_document_evidence:"Verified loan closure evidence", owner_confirmed_statement_record:"Owner-confirmed bank-statement record (not independently bank-authenticated)", unverified_statement_record:"Bank-statement record · source review required", public_web_result:"Public web result · not checked by ALFRED", statute_section:"Bharatiya Nyaya Sanhita, 2023 · official NCRB text, for reference"};
            const description = document.createElement("p"); description.textContent = `${types[source.classification] || 'Source'} · ${source.verified_at ? `Checked ${new Date(source.verified_at).toLocaleString()}` : 'Verification timestamp not recorded'}`; evidence.append(description);
            if (historical) description.textContent = "Saved reference only; current existence and verification have not been checked.";
            if (!historical && source.source_file_status === "not_retained") {
                const note = document.createElement("p"); note.textContent = "Verified metadata record only; original source file is not retained. This does not prove independent bank authenticity."; evidence.append(note);
            }
            if (["public_web_result", "statute_section"].includes(source.classification) && /^https:\/\//.test(source.url || "")) {
                const link = document.createElement("a"); link.href = source.url; link.target = "_blank"; link.rel = "noopener noreferrer nofollow";
                link.textContent = source.classification === "statute_section" ? `BNS section ${source.data?.section}: ${source.data?.heading} (NCRB)`
                    : `${source.data?.title || "Open result"} (${source.data?.source || "web"})`; evidence.append(link);
            } else if (safeCitation(source.url)) {
                const link = document.createElement("a"); link.href = source.url; link.textContent = source.classification === "owner_verified_statement" ? "Review or correct this memory" : "Open source records"; evidence.append(link);
            }
            if (!historical) (source.data?.document_sources || []).forEach(item => {
                if (item.url === source.url || !safeCitation(item.url)) return;
                const reference = document.createElement("p");
                const link = document.createElement("a"); link.href = item.url; link.textContent = `Source document: ${item.name}`;
                reference.append(link,document.createTextNode(` · ${item.verification.replaceAll('_',' ')} · ${item.freshness.replaceAll('_',' ')}`)); evidence.append(reference);
            });
            if (!historical && source.data) Object.entries(source.data).forEach(([key, value]) => {
                if (["metric_states","amounts","document_sources","document_selection","applied_payment_source","other_currencies"].includes(key) || Object.hasOwn(source.data.amounts || {},key)) return;
                const fact = document.createElement("p");
                if (['limitations','progress','recent_opportunities'].includes(key) && Array.isArray(value) && value.every(item => typeof item === 'string')) {
                    fact.textContent = `${key.replaceAll('_',' ')}: ${value.length ? '' : 'None recorded'}`;
                    evidence.append(fact);
                    if (value.length) {
                        const list = document.createElement('ul');
                        value.forEach(text => { const item = document.createElement('li'); item.textContent = text; list.append(item); });
                        evidence.append(list);
                    }
                    return;
                }
                const display = value === null ? "Not recorded" : (typeof value === "object" ? JSON.stringify(value) : String(value));
                const state = source.data.metric_states?.[key]?.status;
                fact.textContent = `${key.replaceAll("_", " ")}: ${display}${state ? ` (${state})` : ""}`;
                evidence.append(fact);
            });
            Object.entries(historical ? {} : source.data?.amounts || {}).forEach(([key,value]) => {
                const fact = document.createElement("p"); fact.className = "recorded-amount";
                fact.textContent = `${key.replaceAll('_',' ')}: ${Alfred.formatRecordedMoney(value)} · ${value.evidence_status}`;
                evidence.append(fact);
            });
        });
        answers.append(row); empty.hidden = true;
        const reviewButton = document.createElement("button"); reviewButton.type = "button"; reviewButton.className = "btn btn-outline-secondary btn-sm mt-3"; reviewButton.textContent = "Save answer as an unverified suggestion";
        reviewButton.addEventListener("click", async () => {
            reviewButton.disabled = true;
            try { await Alfred.fetchJSON("/api/ai/memories/learning/",{method:"POST",body:JSON.stringify({action:"extract",text:result.answer.replaceAll("\n"," "),provenance:{source:"owner-proposed AI hypothesis",source_refs:(result.sources || []).map(source=>source.ref)},sensitivity:"sensitive"})}); if (active && ticket===generation) feedback.textContent = "Suggestion saved for review under App health › Memory. It is not a verified fact."; }
            catch (error) { if (active && ticket===generation) feedback.textContent = error.message; reviewButton.disabled = false; }
        });
        assistantMessage.append(reviewButton, readAloudButton(result.answer));
        if (!result.narrative_withheld && window.AlfredTranslate) assistantMessage.append(AlfredTranslate.controls(result.answer));  // ASSIST2-017
        reviewButton.hidden = historical || Boolean(result.narrative_withheld) || result.provider === "local_evidence";
        while (answers.children.length > 20) answers.firstElementChild.remove();  // sources stay collapsed (owner 2026-11-26)
    }
    document.addEventListener("alfred:proposal", event => {  // APP2-003: a receipt photo's spend card
        renderActionProposal(event.detail.text, {proposal: event.detail.proposal});
        answers.lastElementChild?.scrollIntoView({block: "nearest"});
    });
    function renderActionProposal(text, result) {
        // AI-17: a proposed change is shown with its exact values; only Confirm saves it.
        const row = document.createElement("article"); row.dataset.actionProposal = "true";
        const userMessage = document.createElement("div"); userMessage.className = "conversation-message conversation-message--user";
        const userLabel = document.createElement("span"); userLabel.className = "conversation-label"; userLabel.textContent = "You";
        const question = document.createElement("p"); question.textContent = text; userMessage.append(userLabel, question);
        const reply = document.createElement("div"); reply.className = "conversation-message mt-3";
        const label = document.createElement("span"); label.className = "conversation-label"; label.textContent = "Action review · no model used";
        const summary = document.createElement("p"); summary.textContent = result.proposal ? result.proposal.summary : result.detail;
        reply.append(label, summary); row.append(userMessage, reply);
        if (result.proposal) {
            const status = document.createElement("p"); status.className = "small"; status.setAttribute("role", "status");
            status.textContent = `Review the exact values above. This proposal expires at ${new Date(result.proposal.expires_at).toLocaleTimeString()}.`;
            // WEALTH2-002: what this review relied on; the server checks it again on Confirm and refuses a stale card.
            const depends = document.createElement("p"); depends.className = "small text-body-secondary"; depends.dataset.actionDepends = "true";
            depends.textContent = `Checked again when you confirm: ${(result.proposal.depends_on || []).join("; ")}.`;
            if (result.proposal.depends_on?.length) reply.append(depends);
            const actions = document.createElement("div"); actions.className = "d-flex gap-2";
            const confirmButton = document.createElement("button"); confirmButton.type = "button"; confirmButton.className = "btn btn-primary btn-sm"; confirmButton.textContent = "Confirm";
            const cancelButton = document.createElement("button"); cancelButton.type = "button"; cancelButton.className = "btn btn-outline-secondary btn-sm"; cancelButton.textContent = "Cancel";
            // APP2-007: Edit discards this card and puts the request back in the box to change and send again.
            const editButton = document.createElement("button"); editButton.type = "button"; editButton.className = "btn btn-outline-secondary btn-sm"; editButton.textContent = "Edit";
            const finish = message => { actions.remove(); status.textContent = message; status.tabIndex = -1; status.focus(); };
            confirmButton.addEventListener("click", async () => {
                confirmButton.disabled = cancelButton.disabled = true;
                try {
                    const {proposal_id, action, fields} = result.proposal;
                    const saved = await Alfred.fetchJSON("/api/ai/actions/confirm/", {method:"POST", body:JSON.stringify({proposal_id, action, fields, confirmed:true})});
                    finish(saved.message);
                    const link = document.createElement("a"); link.href = saved.url; link.textContent = saved.link_text || "Open Budgets"; status.append(" ", link);
                } catch (error) { confirmButton.disabled = cancelButton.disabled = false; status.textContent = `${error.message} Retry this same card safely, or check Budgets.`; }
            });
            const discard = async editing => {
                confirmButton.disabled = cancelButton.disabled = editButton.disabled = true;
                try {
                    const cancelled = await Alfred.fetchJSON("/api/ai/actions/cancel/", {method:"POST", body:JSON.stringify({proposal_id:result.proposal.proposal_id})});
                    finish(editing ? "Discarded. Change the request below and send it again." : cancelled.message);
                    if (editing) { query.value = text; query.focus(); }
                } catch (error) { confirmButton.disabled = cancelButton.disabled = editButton.disabled = false; status.textContent = error.message; }
            };
            cancelButton.addEventListener("click", () => discard(false));
            editButton.addEventListener("click", () => discard(true));
            actions.append(confirmButton, cancelButton, editButton); reply.append(actions, status);
        }
        reply.append(readAloudButton(summary.textContent));
        answers.append(row);
        while (answers.children.length > 20) answers.firstElementChild.remove();
    }
    // AI-18: offline speech (static/js/voice.js). Listening stops by itself when you pause. Hands-free asks the question,
    // reads the answer aloud and listens again, like a smart speaker, until nothing is said. Changes still need Confirm.
    const handsFree = document.getElementById("intelligenceHandsFree");
    let speakNext = false;
    // L3-WAKE (static/js/wake_word.js): a question asked with "Hey ALFRED" is answered aloud with one short follow-up,
    // like hands-free. Saying "stop" or "cancel" ends it; voice never presses Confirm.
    let voiceTurn = false, wakeHeld = false, listening = null, voiceWaiting = null;
    const handsOn = () => handsFree.checked || voiceTurn;
    const STOP_WORDS = /^\W*(?:stop|cancel|never ?mind|that'?s all|no thanks?|be quiet|quiet)\W*$/i;
    try { handsFree.checked = localStorage.getItem("alfred.handsFree") === "on"; } catch {}
    handsFree.addEventListener("change", () => { try { localStorage.setItem("alfred.handsFree", handsFree.checked ? "on" : "off"); } catch {} });
    function readAloudButton(text) {
        const button = document.createElement("button"); button.type = "button"; button.className = "btn btn-outline-secondary btn-sm mt-3 ms-2";
        button.textContent = "Read aloud"; button.dataset.readAloud = "true"; button.hidden = !speech.speak;
        button.addEventListener("click", async () => {
            button.disabled = true;
            try { await AlfredVoice.speak(text); } catch (error) { feedback.textContent = error.message; }
            finally { button.disabled = false; }
        });
        if (speakNext) { speakNext = false; converse(text); }
        return button;
    }
    async function converse(text) {
        try { if (speech.speak) await AlfredVoice.speak(text); } catch (error) { feedback.textContent = error.message; return; }
        while (pending) await new Promise(resolve => setTimeout(resolve, 100));
        if (handsOn() && speech.listen && active && !wakeHeld) listenOnce();
    }
    async function listenOnce() {
        if (AlfredVoice.listening) { AlfredVoice.stop(); return; }
        const idle = () => { mic.textContent = "Speak"; mic.setAttribute("aria-pressed", "false"); };
        mic.textContent = "Stop listening"; mic.setAttribute("aria-pressed", "true");
        const capture = listening = new AbortController();
        try {
            const text = await AlfredVoice.listen(stage => {
                if (stage === "listening") feedback.textContent = handsOn() ? "Listening. Ask your question; ALFRED asks it when you pause." : "Listening. Pause or press Stop listening when you finish.";
                else { idle(); mic.disabled = true; feedback.textContent = "Turning your speech into text on this PC."; }
            }, capture.signal);
            if (capture.signal.aborted) return;  // "Hey ALFRED" was said over the follow-up: wake_word.js takes the question
            if (STOP_WORDS.test(text) && handsOn()) { voiceTurn = false; feedback.textContent = "Stopped. Nothing was asked."; return; }
            if (!text) voiceTurn = false;
            // ASSIST2-014: a hands-free "Good morning" (or afternoon/evening) reads today's briefing instead of asking the model.
            if (text && handsOn() && /^\s*(?:hi |hello |ok )?(?:alfred,? )?good (?:morning|afternoon|evening)\b[\s,.!]*(?:alfred)?[\s.!]*$/i.test(text)) {
                readBriefing(); return;  // not awaited: like a hands-free question, it goes on after this listen has closed
            }
            if (text && !query.readOnly) query.value = [query.value.trim(), text].filter(Boolean).join(" ");
            if (text && handsOn()) form.requestSubmit();
            else feedback.textContent = text ? "Check the text, then press Ask ALFRED. Nothing has been asked yet."
                : handsFree.checked ? "Nothing was heard, so hands-free is waiting. Press Speak to go on." : "No speech was heard.";
            query.focus();
        } catch (error) {
            feedback.textContent = error.name === "NotAllowedError" ? "Microphone access was not allowed."
                : error instanceof DOMException ? "The microphone could not start." : error.message;
        } finally { if (listening === capture) listening = null; idle(); mic.disabled = false; }
    }
    document.addEventListener("alfred:wake", () => { wakeHeld = true; listening?.abort(); });
    document.addEventListener("alfred:voice-question", event => askByVoice(event.detail?.text || ""));
    try { voiceWaiting = sessionStorage.getItem("alfred.voiceQuestion"); sessionStorage.removeItem("alfred.voiceQuestion"); } catch {}
    async function askByVoice(text) {
        wakeHeld = false;
        if (!text) return;
        if (STOP_WORDS.test(text)) { voiceTurn = false; AlfredVoice.stopSpeaking(); feedback.textContent = "Stopped. Nothing was asked."; return; }
        if (controlsLoading) { voiceWaiting = text; return; }  // asked again once this page has loaded its history rules
        if (pending) { feedback.textContent = "ALFRED is still answering the last question. Ask again when it finishes."; return; }
        speech = await AlfredVoice.status();
        voiceTurn = true; query.value = text; form.requestSubmit();
    }
    async function readBriefing() {
        let text;
        try { text = (await Alfred.fetchJSON("/api/ai/briefing/")).text; }
        catch (error) { feedback.textContent = error.message; return; }
        feedback.textContent = speech.speak ? "Reading today's briefing aloud. Nothing was asked of the AI." : `Today's briefing: ${text}`;
        feedback.dataset.briefing = text;
        await converse(text);  // speaks it (when a voice is installed), then listens again while hands-free stays on
    }
    mic.addEventListener("click", () => { AlfredVoice.stopSpeaking(); listenOnce(); });
    AlfredVoice.status().then(state => {
        speech = state; mic.hidden = speechHint.hidden = handsFree.parentElement.hidden = !state.listen || !navigator.mediaDevices?.getUserMedia;
        document.querySelectorAll("[data-read-aloud]").forEach(button => { button.hidden = !state.speak; });
    });
    async function streamAnswer(payload, ticket) {
        const controller = new AbortController(); streamRequest = controller;
        stopGeneration.hidden = false;
        const partial = document.createElement('article'); partial.className = 'conversation-message mt-3';
        partial.dataset.status = 'generating'; partial.setAttribute('aria-live','off');
        const label = document.createElement('span'); label.className = 'conversation-label';
        // UI2-005: say which read-only tool is working while the answer is buffered.
        const tool = registeredTools.find(item => item.scope === payload.scope);
        label.textContent = payload.scope === 'general'
            ? 'Unverified local preview - still generating. Figures and sources are buffered.'
            : `${tool ? `Using ${tool.title} (read only, your records only). ` : ''}Reading and validating local sources. The answer stays buffered until checks complete.`;
        label.dataset.toolActivity = tool?.name || '';
        const text = document.createElement('p'); partial.append(label,text); answers.append(partial); empty.hidden = true;
        let reader, timedOut = false, received = 0, buffer = '', preview = '';
        // Inactivity limit, not a total one: the server sends a heartbeat every 0.2 s and enforces the owner's own
        // local AI timeout, so a long answer or a thinking model is not cut off while it is still working.
        let timeout;
        const arm = () => { clearTimeout(timeout); timeout = setTimeout(() => { timedOut = true; controller.abort(); },33000); };
        arm();
        try {
            const response = await fetch('/api/ai/personal-insights/stream/', {method:'POST',credentials:'same-origin',
                signal:controller.signal,headers:{'Content-Type':'application/json','X-CSRFToken':getCookie('csrftoken')},body:JSON.stringify(payload)});
            if (!response.ok) {
                const data = await response.json().catch(() => ({}));
                throw Object.assign(new Error(data.detail || 'Local stream unavailable. Your draft is preserved.'),{status:response.status,code:data.code,reference:data.error_id});
            }
            if (!response.body || response.headers.get('Content-Type')?.split(';')[0] !== 'application/x-ndjson') throw new Error('Invalid local stream. Your draft is preserved.');
            reader = response.body.getReader();
            const decoder = new TextDecoder('utf-8',{fatal:true});
            while (true) {
                const {done,value} = await reader.read();
                if (done) break;
                if (!active || ticket !== generation) throw new Error('This page no longer owns the stream.');
                arm();
                received += value.byteLength;
                if (received > 262144) throw new Error('Local stream exceeded its limit.');
                buffer += decoder.decode(value,{stream:true});
                let newline;
                while ((newline = buffer.indexOf('\n')) >= 0) {
                    const line = buffer.slice(0,newline); buffer = buffer.slice(newline+1);
                    if (new TextEncoder().encode(line).length > 65536) throw new Error('Local stream frame exceeded its limit.');
                    const event = JSON.parse(line);
                    if (event.type === 'delta') {
                        if (payload.scope !== 'general' || typeof event.text !== 'string' || /[\p{N}\p{Sc}]/u.test(event.text)) throw new Error('Invalid unverified preview.');
                        preview += event.text;
                        if (new TextEncoder().encode(preview).length > 8192) throw new Error('Local preview exceeded its limit.');
                        text.textContent = preview;
                    } else if (event.type === 'thinking') {
                        document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: "thinking"}}));
                        label.textContent = 'Thinking through this step by step on your PC. Hard questions can take a few minutes.';
                    } else if (event.type === 'buffering') {
                        preview = ''; text.textContent = ''; label.textContent = 'Validating full local output. Figures and sources are buffered.';
                    } else if (event.type === 'error') {
                        throw Object.assign(new Error(event.detail || 'Local output is incomplete. Your draft is preserved.'),{status:event.status,code:event.code,reference:event.error_id});
                    } else if (event.type === 'final') {
                        if (!event.result || !['ollama','local_evidence','gemini','mock'].includes(event.result.provider) || typeof event.result.answer !== 'string') throw new Error('Invalid final local answer.');
                        partial.remove(); return event.result;
                    } else if (!['started','heartbeat'].includes(event.type)) throw new Error('Invalid local stream event.');
                }
                if (new TextEncoder().encode(buffer).length > 65536) throw new Error('Local stream frame exceeded its limit.');
            }
            throw new Error('Connection ended before validation. Your draft is preserved; retry when ready.');
        } catch (error) {
            if (active && ticket === generation) {
                // Nothing shown and the model never ran: no turn can have been saved, so no 'partial' card (in-app check 2026-12-12).
                // 429: the request limiter answered before the model ran (in-app check 2026-12-16).
                if ([401,403,409,429].includes(error.status) || (!text.textContent.trim() && (!payload.conversation_id || error.code === 'local_model_unavailable'))) partial.remove();
                else {
                    partial.dataset.status = 'partial'; label.textContent = payload.conversation_id
                        ? 'Partial, unverified preview. A completed turn may already be saved; reopen history or retry safely.'
                        : 'Partial, unverified - not saved. Retry to request a complete answer.';
                }
            }
            if (controller.signal.aborted) throw Object.assign(new Error(timedOut
                ? 'Local generation timed out. Your draft is preserved; retry when ready.'
                : payload.conversation_id ? 'Local generation stopped. Your draft is preserved; a completed turn may already be saved. Reopen history or retry safely.'
                : 'Local generation stopped. The partial preview is unverified and not saved; your draft is preserved.'),{code:timedOut ? 'local_stream_timeout' : 'local_stream_stopped'});
            throw error;
        } finally {
            clearTimeout(timeout);
            await reader?.cancel().catch(() => {});
            reader?.releaseLock(); controller.abort();
            if (streamRequest === controller) streamRequest = null;
            const restoreFocus = document.activeElement === stopGeneration;
            stopGeneration.hidden = true;
            if (restoreFocus && active && ticket === generation) query.focus();
        }
    }
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (pending) return;
        if (!["financial_document","career","research"].includes(scope.value) && (!historyPolicy || historyBlocked)) { feedback.textContent = "Reopen the saved conversation or reload local history status before sending. Your draft is preserved."; return; }
        if ((scope.value === "financial_document" && !picker) || (["financial_records","financial_document"].includes(scope.value) && picker && (picker.loading || picker.blocked || ((picker.explicit || picker.count > 5) && !picker.selected.size)))) {
            feedback.textContent = "Choose current reviewed source documents, or refresh the source list before sending. Your draft is preserved."; return;
        }
        const ticket = generation, button = event.target.querySelector('button[type="submit"]');
        pending = true; button.disabled = true; newConversation.disabled = true; query.readOnly = true; retry.hidden = true;
        speakNext = handsOn();  // hands-free reads this answer aloud, then listens again
        document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: scope.value === "general" ? "thinking" : "retrieving"}}));  // the ALFRED core
        updateHistoryControls();
        answers.setAttribute("aria-busy", "true");
        setLocalStatus("Local model processing", "processing");
        feedback.textContent = "ALFRED is processing locally.";
        const spinner = document.createElement("span"); spinner.className = "conversation-spinner me-2"; spinner.setAttribute("aria-hidden", "true"); feedback.prepend(spinner);
        button.textContent = "Thinking…";
        const payload = {query: query.value, scope: scope.value, answer_style:document.getElementById('intelligenceAnswerStyle').value, cloud_consent: false, query_sensitivity: "sensitive"};  // ALFRED decides: public questions go to Gemini on the server, private ones stay here
        if (webSearch.checked && scope.value === "general") payload.web_search = true;
        if (!historyEnabled() && payload.scope === "general" && !payload.cloud_consent && pageDialogue.length) payload.page_context = pageDialogue;
        if (scope.value === "documents") payload.document_id = Number(documentChoice.value);
        if (scope.value === "bank_statements") payload.transaction_id = Number(statementChoice.value);
        if (scope.value === "financial_document") {
            const [kind,id] = picker.key.split(":");
            Object.assign(payload, {record_type:kind,document_id:Number(id),source_catalog:picker.catalog,
                selected_records:[...picker.selected.values()].map(item => ({id:item.record_id,revision:item.revision}))});
        }
        if (scope.value === "financial_records") {
            const [kind,id] = financialChoice.value.split(":");
            payload.record_type = kind; payload.record_id = Number(id);
            if (picker?.explicit) {
                payload.selected_documents = [...picker.selected.values()].map(item => ({id:item.document_id,revision:item.revision}));
                payload.source_catalog = picker.catalog;
            }
        }
        try {
            const action = await Alfred.fetchJSON("/api/ai/actions/propose/", {method:"POST", body:JSON.stringify({text:query.value})});
            if (!active || ticket !== generation) return;
            if (action?.proposal || action?.detail) {
                renderActionProposal(query.value, action);
                feedback.textContent = action.proposal ? "Review the proposed change. Nothing is saved until you press Confirm." : "That request could not be turned into an action. Nothing was saved.";
                setLocalStatus("Action proposal · no model used", "ready");
                query.value = ""; requestToken = null;
                return;
            }
            if (historyEnabled() && !["financial_document","career","research"].includes(payload.scope)) {
                if (!conversation) conversation = await Alfred.fetchJSON("/api/ai/conversations/", {method:"POST", body:JSON.stringify({title:historyTitle.value.trim() || chatTitle(query.value)})});
                if (!active || ticket !== generation) return;
                const fingerprint = JSON.stringify(payload);
                if (requestToken?.fingerprint !== fingerprint) requestToken = {fingerprint, id:crypto.randomUUID().replaceAll("-", "")};
                Object.assign(payload, {cloud_consent:false, conversation_id:conversation.id, conversation_revision:conversation.revision, request_id:requestToken.id});
                delete payload.provider;
            }
            const result = ['general','finance','financial_records','bank_statements','documents','travel'].includes(payload.scope) && !payload.cloud_consent && window.ReadableStream && window.AbortController
                ? await streamAnswer(payload,ticket)
                : await Alfred.fetchJSON("/api/ai/personal-insights/", {method: "POST", body: JSON.stringify(payload)});
            if (!active || ticket !== generation) return;
            if (result.conversation) conversation.revision = result.conversation.revision;
            renderTurn(payload, result, ticket, Boolean(result.historical));
            feedback.textContent = result.retrieval_error?.detail || "Answer ready. Review the sources before acting.";
            if (result.conversation_context_turns) feedback.textContent += ` Used ${result.conversation_context_turns} recent local turn(s) as unverified follow-up context.`;
            if (result.narrative_withheld) feedback.textContent = `Unsupported model figures were withheld. Only source-card amounts are shown. ${result.retrieval_error?.detail || ''}`;
            if (result.provider === "local_evidence") {
                // Record answers are never saved as turns, so a conversation made just for this question would sit in history empty (in-app check 2026-12-12).
                if (conversation?.revision === 0 && result.conversation) { const empty = conversation; conversation = null; await Alfred.fetchJSON(`/api/ai/conversations/${empty.id}/`, {method:"DELETE"}).catch(() => {}); }
                if (result.grounding === "recorded_career_progress") {
                    feedback.textContent = 'Recorded Career progress ready. Review the source records; no model or saved conversation turn was used.';
                    setLocalStatus('Career records ready', 'ready');
                    query.value = ''; requestToken = null; retry.hidden = true;
                } else if (result.grounding === "canonical_record_overview") {
                    feedback.textContent = "Recorded values ready. Local AI is unavailable; review the current source cards. No cloud fallback was used and no conversation turn was saved.";
                    setLocalStatus("Recorded sources · AI unavailable", "review");
                    retry.hidden = false;
                } else if (["owner_confirmed_transaction_date", "owner_confirmed_transaction_classification", "owner_confirmed_statement_period", "owner_confirmed_transaction_direction"].includes(result.grounding)) {
                    const label = result.grounding === "owner_confirmed_statement_period" ? "statement periods"
                        : result.grounding === "owner_confirmed_transaction_direction" ? "transaction directions"
                        : result.grounding === "owner_confirmed_transaction_date" ? "transaction dates" : "transaction classifications";
                    feedback.textContent = `Recorded ${label} ready. Review the owner-only sources. No model, cloud or saved conversation turn was used.`;
                    setLocalStatus("Owner-reviewed evidence · no model used", "ready");
                    query.value = ""; requestToken = null; retry.hidden = true;
                } else if (result.grounding !== "insufficient_evidence" && (result.sources?.length || result.grounding?.startsWith("instant_"))) {
                    // Audit V7 (2026-12-09): an answer from the records said "Insufficient evidence" under a correct figure.
                    // A calendar answer (today's date, a weekday) needs no records, so it has no sources.
                    feedback.textContent = result.sources?.length
                        ? "Answered from your records. Review the sources; no model or cloud was used, and this answer is not added to the conversation."
                        : "Answered from the calendar on this PC. No records, model or cloud were needed, and this answer is not added to the conversation.";
                    setLocalStatus("Answered from your records · no model used", "ready");
                    query.value = ""; requestToken = null; retry.hidden = true;
                } else {
                    feedback.textContent = "Insufficient evidence. Review the source citation, then retry. Your draft is preserved; no model or cloud was used and no turn was saved.";
                    setLocalStatus("Evidence review required · no model used", "review");
                    retry.hidden = false;
                }
            } else {
                if (result.provider === "gemini") setLocalStatus("Answered by Gemini · local model not used", "ready");
                else setLocalStatus(result.provider === "ollama" ? "Ollama available" : "Ollama unavailable · consented fallback used", result.provider === "ollama" ? "ready" : "unavailable");
                query.value = ""; requestToken = null;
            }
            if (!historyEnabled() && payload.scope === "general" && !payload.cloud_consent && result.provider === "ollama" && !result.narrative_withheld) {
                pageDialogue = [...pageDialogue, {role:"user",content:dialogueSnippet(payload.query)},
                    {role:"assistant",content:dialogueSnippet(result.answer)}].slice(-6);
            }
            if (historyEnabled() && !["financial_document","career","research"].includes(payload.scope)) await refreshHistory().catch(() => { historyPolicy = null; historyFeedback.textContent = `${result.conversation_saved === true ? 'Answer saved, but history' : 'History'} status could not refresh. Reload before another question.`; });
        } catch (error) {
            if (active && ticket === generation) {
                feedback.textContent = `${error.message}${error.reference ? ` Reference: ${error.reference}` : ""}`;
                retry.hidden = error.status === 409 || error.status === 429 || error.status === 400;
                if (picker && (error.code === "financial_sources_changed" || (picker.documentMode && [404,409].includes(error.status)))) {
                    answers.replaceChildren(); empty.hidden = false;
                    picker.blocked = true; sourceStatus.textContent = "Selected evidence changed or is unavailable. Refresh the source list and select current revisions. Your draft is preserved.";
                } else if (error.status === 409 && conversation) {
                    historyBlocked = true; feedback.textContent += " Reopen this conversation to review newer turns; your draft is preserved.";
                    await refreshHistory().catch(() => { historyPolicy = null; });
                    if (active && !conversation) feedback.textContent = "Conversation no longer available. Displayed turns cleared; your draft is preserved for a new conversation.";
                }
                if (conversation?.revision === 0 && error.status !== 409 && error.code !== 'local_stream_stopped') {  // after Stop, Retry fills the same chat
                    // A first question that failed may have saved nothing, and the chat made for it sat in history empty
                    // (in-app check 2026-12-13). It goes only when the PC confirms it holds no turn.
                    const empty = conversation;
                    try {
                        const saved = await Alfred.fetchJSON(`/api/ai/conversations/${empty.id}/`);
                        if (!saved.turns?.length) {
                            await Alfred.fetchJSON(`/api/ai/conversations/${empty.id}/`, {method:"DELETE"});
                            if (conversation === empty) conversation = null;
                            await refreshHistory();
                        }
                    } catch { /* kept; the next answer still uses it */ }
                }
                setLocalStatus(error.code === 'local_stream_stopped' ? 'Local generation stopped'
                    : error.code === "local_model_unavailable" ? "Ollama unavailable" : "Local request did not complete",
                    error.code === 'local_stream_stopped' ? 'ready' : 'unavailable');
                if (error.code === "reasoning_budget_reached") document.getElementById("intelligenceCloudStatus").textContent = "Cloud budget reached";
                if ([401,403].includes(error.status)) { forgetPrivatePage(); feedback.textContent = "Session or history permission is no longer available. Sign in or reload before continuing."; }
            }
        }
        finally { document.dispatchEvent(new CustomEvent("alfred:voice-state", {detail: {state: "idle"}}));
            pending = false; button.disabled = !active; button.textContent = "Ask ALFRED"; newConversation.disabled = !active; query.readOnly = false; answers.setAttribute("aria-busy", "false"); updateHistoryControls(); }
    });
    document.getElementById("intelligenceMemoryForm").addEventListener("submit", async event => {
        event.preventDefault();
        if (!verified.checked) return;
        const ticket = generation, button = event.target.querySelector("button");
        button.disabled = true;
        try {
            await Alfred.fetchJSON("/api/ai/memories/", {method: "POST", body: JSON.stringify({content: {statement: memoryText.value}, provenance: {source: "owner verification in Insights"}, sensitivity: document.getElementById("intelligenceMemorySensitivity").value, verified: true})});
            if (!active || ticket !== generation) return;
            memoryText.value = ""; verified.checked = false;
            feedback.textContent = "Verified memory saved locally.";
        } catch (error) { if (active && ticket === generation) feedback.textContent = error.message; }
        finally { button.disabled = false; }
    });
    refreshControls().catch(error => { if (active) feedback.textContent = error.message; })
        .finally(() => { controlsLoading = false; updateHistoryControls(); if (voiceWaiting) { askByVoice(voiceWaiting); voiceWaiting = null; } });
    window.addEventListener("pagehide", () => {
        forgetPrivatePage();
        document.getElementById("intelligenceMemorySensitivity").value = "sensitive";
    });
    window.addEventListener("pageshow", event => {
        active = true;
        if (event.persisted) {
            controlsLoading = true; historyRefresh.disabled = true;
            refreshControls().catch(error => { if (active) feedback.textContent = error.message; })
                .finally(() => { controlsLoading = false; updateHistoryControls(); });
        }
    });
});
document.addEventListener("DOMContentLoaded", () => {  // APP2-015: the person's own corrections, each with Undo
    const panel = document.getElementById("correctionsPanel");
    if (!panel) return;
    const list = document.getElementById("correctionsList"), said = document.getElementById("correctionsFeedback");
    const pause = document.getElementById("pauseLearning");  // APP2-006: same switch as the phone's
    pause.addEventListener("change", async () => {
        try {
            const reply = await Alfred.fetchJSON("/api/ai/corrections/", { method: "PUT", body: JSON.stringify({ learning_paused: pause.checked }) });
            pause.checked = reply.learning_paused;
            said.textContent = reply.learning_paused ? "Learning is paused on this PC and your phone." : "Learning is on again.";
        } catch (error) { pause.checked = !pause.checked; said.textContent = error.message || "Not changed. Try again."; }
    });
    async function load() {
        try {
            const data = await Alfred.fetchJSON("/api/ai/corrections/");
            pause.checked = data.learning_paused === true;
            list.replaceChildren(...(data.items.length ? data.items.map(item => {
                const row = Object.assign(document.createElement("li"), { className: "mb-2" });
                const text = Object.assign(document.createElement("span"), {
                    textContent: `${item.verdict === "up" ? "👍" : "👎"} ${item.question}${item.correction ? ` → ${item.correction}` : ""} ` });
                const undo = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-outline-secondary btn-sm", textContent: "Undo" });
                undo.setAttribute("aria-label", `Undo: ${item.question}`);
                undo.addEventListener("click", async () => {
                    try {
                        await Alfred.fetchJSON(`/api/ai/corrections/${encodeURIComponent(item.id)}/`, { method: "DELETE" });
                        said.textContent = "Removed. ALFRED no longer uses it."; await load();
                    } catch (error) { said.textContent = error.message || "Not removed. Try again."; }
                });
                row.append(text, undo);
                return row;
            }) : [Object.assign(document.createElement("li"), { textContent: "Nothing yet." })]));
        } catch (error) { said.textContent = error.message || "Your corrections could not be loaded."; }
    }
    panel.addEventListener("toggle", () => { if (panel.open) load(); });
});

// Save conversation: what is on screen becomes a Markdown file the browser saves on this PC; nothing is sent anywhere.
document.addEventListener("DOMContentLoaded", () => {
    const answers = document.getElementById("intelligenceAnswers"), button = document.getElementById("intelligenceExport");
    if (!answers || !button) return;
    const messages = () => [...answers.querySelectorAll(".conversation-message")];
    const sync = () => { button.disabled = !messages().length; };
    new MutationObserver(sync).observe(answers, { childList: true, subtree: true }); sync();
    button.addEventListener("click", () => {
        const parts = messages().map(message => {
            const label = message.querySelector(".conversation-label")?.textContent.trim() || "ALFRED";
            const copy = message.cloneNode(true);
            copy.querySelectorAll(".conversation-label, details, form, button, .visually-hidden").forEach(node => node.remove());
            return `### ${label}\n\n${copy.innerText.trim()}`;
        }).filter(Boolean);
        if (!parts.length) return;
        const stamp = new Date(), pad = n => String(n).padStart(2, "0");
        const name = `alfred-conversation-${stamp.getFullYear()}-${pad(stamp.getMonth() + 1)}-${pad(stamp.getDate())}-${pad(stamp.getHours())}${pad(stamp.getMinutes())}.md`;
        const text = `# ALFRED conversation\n\nSaved ${stamp.toLocaleString()} on this PC. AI answers are hypotheses; check figures against your records.\n\n${parts.join("\n\n")}\n`;
        const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([text], { type: "text/markdown" })), download: name });
        document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
});
