document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("documentCenterRoot")) {
        return;
    }

    document.getElementById("documentStatementForm").addEventListener("submit", submitStatementUpload);
    document.getElementById("documentLoanForm").addEventListener("submit", submitLoanUpload);
    document.getElementById("documentVehicleForm").addEventListener("submit", submitVehicleDocument);
    document.getElementById("documentServiceForm").addEventListener("submit", submitServiceDocument);
    document.getElementById("documentResumeForm").addEventListener("submit", submitResumeDocument);
    document.getElementById("documentChatGPTImportForm").addEventListener("submit", submitChatGPTImport);

    loadDocumentCenter();
    initDocumentSources();
    Alfred.enableLiveRefresh("documents-live", loadDocumentCenter, { rootId: "documentCenterRoot", interactionHoldMs: 4500, intervalMs: 30000 });
});

function initDocumentSources() {
    const knowledge=initDocumentKnowledge();
    const kind=document.getElementById('documentSourcesKind'), items=document.getElementById('documentSourcesItems'), status=document.getElementById('documentSourcesStatus');
    const refresh=document.getElementById('documentSourcesRefresh'), documents=document.getElementById('documentSourcesDocuments');
    const previous=document.getElementById('documentSourcesPrevious'), next=document.getElementById('documentSourcesNext');
    const filterForm=document.getElementById('documentSourcesFilters'), name=document.getElementById('documentSourcesName');
    const from=document.getElementById('documentSourcesFrom'), to=document.getElementById('documentSourcesTo');
    const filterControls=[name,from,to,document.getElementById('documentSourcesApply'),document.getElementById('documentSourcesClear')];
    let appliedFilters={name:'',date_from:'',date_to:''};
    let active=true, generation=0, controller=null, documentId=null, cursors=[null], index=0, nextCursor=null;
    const readable=value => String(value || 'not recorded').replaceAll('_',' ');
    function link(parent, text, url) {
        const target=new URL(url,location.origin);
        if (target.origin!==location.origin || !/^\/(?:documents\/|ai\/insights\/)/.test(target.pathname)) return;
        const anchor=document.createElement('a'); anchor.className='btn btn-sm btn-outline-primary me-2 mb-2'; anchor.textContent=text; anchor.href=target.pathname+target.search; parent.append(anchor);
    }
    function reset(selected=null) { documentId=selected; cursors=[null]; index=0; nextCursor=null; return load(); }
    async function load() {
        if (!active) return;
        knowledge.reset();
        controller?.abort(); const request=new AbortController(), ticket=++generation; controller=request;
        items.replaceChildren(); items.setAttribute('aria-busy','true'); status.textContent='Checking your document sources…';
        [kind,refresh,documents,previous,next,...filterControls].forEach(control => { control.disabled=true; });
        const timer=setTimeout(() => request.abort(),30000);
        try {
            const filtered=documentId===null && Object.values(appliedFilters).some(Boolean);
            const path=`/api/ai/financial-documents/${kind.value}/${documentId===null ? '' : documentId+'/'}${!filtered && cursors[index] ? '?cursor='+encodeURIComponent(cursors[index]) : ''}`;
            const options={signal:request.signal};
            if (filtered) Object.assign(options,{method:'POST',body:JSON.stringify({...appliedFilters,...(cursors[index] ? {cursor:cursors[index]} : {})})});
            const page=await Alfred.fetchJSON(path,options);
            if (!active || ticket!==generation) return;
            cursors[index]=page.page_cursor; nextCursor=page.next_cursor;
            status.textContent=`${page.level==='documents' ? 'Documents'+(filtered ? ' that match' : '') : page.document_name+' · records made from it'} · page ${index+1} · ${page.count} in all`;
            knowledge.reset(page);
            if (!page.items.length) items.textContent=filtered ? 'No files match. Change the name or the dates.' : page.level==='documents' ? 'No files of this kind yet. Add one under Upload.' : 'ALFRED made no records from this file.';
            if (page.level==='records' && page.count) link(items,'Ask ALFRED about these records',`/ai/insights/?scope=financial_document&record_type=${page.kind}&document_id=${page.document_id}`);
            page.items.forEach(item => {
                const card=document.createElement('article'); card.className='mini-card';
                const title=document.createElement('h3'); title.className='h6'; title.textContent=page.level==='documents' ? item.name : `${readable(item.record_type)} ${item.record_id}`; card.append(title);
                if (page.level==='documents') {
                    const meta=document.createElement('p'); meta.textContent=`${readable(item.type)} · added ${Alfred.formatDateTime(item.uploaded_at)}`;
                    const open=document.createElement('button'); open.type='button'; open.className='btn btn-sm btn-outline-primary'; open.dataset.documentId=item.document_id;
                    open.textContent='See the records'; open.addEventListener('click',() => reset(item.document_id)); card.append(meta,open);
                } else {
                    const eligibility=document.createElement('p'); eligibility.textContent=`${item.selectable ? 'Ask ALFRED can use this' : 'Ask ALFRED cannot use this yet'}: ${readable(item.grounding?.status || item.verification)}. Checked by you: ${(item.grounding?.eligible_fields || []).map(readable).join(', ') || 'nothing yet'}.`;
                    const original=document.createElement('p'); original.textContent=`In the file: ${typeof item.original_evidence==='string' ? readable(item.original_evidence) : Object.entries(item.original_evidence || {}).map(([field,value]) => `${readable(field)}: ${readable(value)}`).join('; ') || 'not kept'}. Your corrections always win.`;
                    card.append(eligibility,original);
                    if (item.url) link(card,'Check this record',item.url);
                    if (item.selectable) link(card,'Ask ALFRED about it',`/ai/insights/?scope=financial_records&record_type=${item.record_type}&record_id=${item.record_id}`);
                }
                items.append(card);
            });
        } catch (error) {
            if (!active || ticket!==generation) return;
            nextCursor=null; items.replaceChildren(); status.textContent=`This list could not be loaded, or it changed. Press Refresh. ${error.name==='AbortError' ? 'The request took too long and stopped.' : error.message}`;
            if ([401,403].includes(error.status)) window.dispatchEvent(new Event('pagehide'));
        } finally {
            clearTimeout(timer);
            if (ticket===generation) {
                controller=null; items.setAttribute('aria-busy','false'); kind.disabled=refresh.disabled=!active;
                filterControls.forEach(control => { control.disabled=!active || documentId!==null; });
                documents.disabled=!active || documentId===null; previous.disabled=!active || index===0; next.disabled=!active || !nextCursor;
            }
        }
    }
    filterForm.addEventListener('submit',event => {
        event.preventDefault(); if (!active || documentId!==null) return;
        appliedFilters={name:name.value.trim(),date_from:from.value,date_to:to.value}; reset();
    });
    document.getElementById('documentSourcesClear').addEventListener('click',() => {
        filterForm.reset(); appliedFilters={name:'',date_from:'',date_to:''}; reset();
    });
    kind.addEventListener('change',() => reset()); refresh.addEventListener('click',() => reset(documentId)); documents.addEventListener('click',() => reset());
    next.addEventListener('click',() => { if (nextCursor) { cursors[++index]=nextCursor; load(); } });
    previous.addEventListener('click',() => { if (index>0) { index--; load(); } });
    window.addEventListener('pagehide',() => {
        knowledge.reset();
        active=false; generation++; controller?.abort(); controller=null; documentId=null; cursors=[null]; index=0; nextCursor=null;
        filterForm.reset(); appliedFilters={name:'',date_from:'',date_to:''};
        items.replaceChildren(); status.textContent=''; items.setAttribute('aria-busy','false');
        [kind,refresh,documents,previous,next,...filterControls].forEach(control => { control.disabled=true; });
    });
    window.addEventListener('pageshow',event => { if (event.persisted) { active=true; reset(); } });
    load();
}

function initDocumentKnowledge() {
    const form=document.getElementById('documentKnowledgeForm'), query=document.getElementById('documentKnowledgeQuery');
    const status=document.getElementById('documentKnowledgeStatus'), results=document.getElementById('documentKnowledgeResults');
    const submit=form.querySelector('button[type="submit"]');
    let selected=null, generation=0, controller=null;
    const corpus=initDocumentCorpus(()=>selected);
    function reset(page=null) {
        generation++; controller?.abort(); controller=null;
        const hadSelection=selected!==null;
        selected=page?.level==='records' ? page : null;
        if (hadSelection || selected!==null) corpus.selectionChanged();
        form.hidden=!selected; query.value=''; status.textContent=''; results.replaceChildren();
        document.getElementById('documentCorpusIngest').hidden=!selected;
        results.setAttribute('aria-busy','false'); submit.disabled=false; query.disabled=false;
    }
    form.addEventListener('submit',async event => {
        event.preventDefault(); if (!selected) return;
        controller?.abort(); const request=new AbortController(), ticket=++generation; controller=request;
        results.replaceChildren(); results.setAttribute('aria-busy','true'); submit.disabled=true; query.disabled=true; status.textContent='Searching this file…';
        const timer=setTimeout(() => request.abort(),30000);
        try {
            const page=selected;
            const answer=await Alfred.fetchJSON(`/api/ai/financial-documents/${page.kind}/${page.document_id}/search/`,{
                method:'POST',signal:request.signal,body:JSON.stringify({query:query.value.trim(),catalog_token:page.catalog_token})});
            if (ticket!==generation) return;
            const states={source_unavailable:'The original file is not available. Press Refresh and try again.',
                extraction_unavailable:'ALFRED keeps no searchable text for this document.',extraction_limit:'The text of this document is too long to search.'};
            status.textContent=states[answer.status] || (answer.results.length ? `Found ${answer.results.length} matching part${answer.results.length===1 ? '' : 's'} in ${answer.document_name}${answer.more_matches ? '. There are more: use more exact words' : ''}.` : 'Nothing matched. The file may still say it in other words.');
            const warning=document.createElement('p'); warning.textContent=answer.limitation; results.append(warning);
            answer.results.forEach(hit => {
                const card=document.createElement('article'); card.className='surface-card';
                const label=document.createElement('p'); label.textContent=`${answer.text_origin==='original_text_layer' ? 'Text in the PDF' : 'Text ALFRED read'}, characters ${hit.start+1} to ${hit.end}. Check it against the file.`;
                const excerpt=document.createElement('p'); excerpt.className='text-break'; excerpt.style.whiteSpace='pre-wrap'; excerpt.textContent=hit.excerpt;
                card.append(label,excerpt); if (window.AlfredTranslate) card.append(AlfredTranslate.controls(hit.excerpt));  // ASSIST2-017: original kept above
                results.append(card);
            });
            if (answer.source_url) {
                const url=new URL(answer.source_url,location.origin);
                if (url.origin===location.origin && url.pathname.startsWith('/media/')) {
                    const link=document.createElement('a'); link.href=url.pathname; link.textContent='Open the original file'; results.append(link);
                }
            }
        } catch (error) {
            if (ticket!==generation) return;
            results.replaceChildren(); status.textContent=error.status===409 ? 'This file changed. Press Refresh and search again.' : error.status===400 ? 'Use one to eight words of at least two letters.' : 'Search is not available right now. Your words are still here; try again.';
            if ([401,403].includes(error.status)) window.dispatchEvent(new Event('pagehide'));
        } finally {
            clearTimeout(timer);
            if (ticket===generation) { controller=null; submit.disabled=false; query.disabled=false; results.setAttribute('aria-busy','false'); }
        }
    });
    return {reset};
}

const reviewQueueState = new Map();
const documentCenterCache = new Map();

const documentCenterResources = [
    { key: "statementUploads", url: "/api/expenses/uploads/", fallback: [], list: "documentStatementList" },
    { key: "loanUploads", url: "/api/loans/import-uploads/", fallback: [], list: "documentLoanList" },
    { key: "bikeDashboard", url: "/api/mobility/bike-service-dashboard/", fallback: { bike_profiles: [], bike_documents: [] }, list: "documentVehicleList" },
    { key: "careerFiles", url: "/api/career/resumes/", fallback: [], list: "documentResumeList" },
    { key: "chatgptImports", url: "/api/reports/chatgpt-imports/", fallback: [], list: "documentChatGPTImportList" },
    { key: "reviewQueue", url: "/api/documents/review-queue/", fallback: { results: [] }, list: "documentReviewQueue" },
    { key: "diagnostics", url: "/api/documents/diagnostics/", fallback: { results: [] }, list: "documentDiagnosticsList" },
];

function loadDocumentCenter(options = {}) {
    return Promise.all(documentCenterResources.map(loadDocumentResource))
        .then(results => {
            // A request can finish after the user opens a form or starts typing.
            // Keep its DOM intact; the next idle refresh will load fresh data.
            if (options.live && Alfred.shouldPauseLiveRefresh(document.getElementById("documentCenterRoot"))) {
                return false;
            }
            const payload = Object.fromEntries(results.map(result => [result.key, result.data]));
            const failures = results.filter(result => result.error);

            // A list that could not be read and has nothing to show from before must not say that all is well.
            const unread = new Set(failures.filter(result => !documentCenterItems(result.data?.bike_documents || result.data).length).map(result => result.key));
            const statementUploads = payload.statementUploads || [];
            const loanUploads = payload.loanUploads || [];
            const bikeDashboard = payload.bikeDashboard || { bike_profiles: [], bike_documents: [] };
            const careerFiles = payload.careerFiles || [];
            const chatgptImports = documentCenterItems(payload.chatgptImports || []);
            const reviewQueue = payload.reviewQueue || { results: [] };
            const diagnostics = payload.diagnostics || { results: [] };

            if (!unread.has("bikeDashboard")) hydrateVehicleProfiles(bikeDashboard.bike_profiles || []);
            renderDocumentSummary(statementUploads, loanUploads, bikeDashboard.bike_documents || [], careerFiles, chatgptImports, unread);
            renderStatementUploads(statementUploads);
            renderLoanUploads(loanUploads);
            renderVehicleDocuments(bikeDashboard.bike_documents || []);
            renderCareerFiles(careerFiles);
            renderChatGPTImports(chatgptImports);
            renderReviewQueue(reviewQueue.results || []);
            renderDiagnostics(diagnostics.results || []);
            documentCenterResources.filter(resource => unread.has(resource.key)).forEach(resource => Alfred.setHTMLIfChanged(resource.list,
                `<div class="empty-state" data-list-unread>ALFRED could not load this list just now, so it does not know what is in it. Your files are safe.
                    <button type="button" class="btn btn-sm btn-outline-primary mt-2" data-do="reloadDocuments">Try again</button></div>`));

            if (failures.length) {
                failures.forEach(result => {
                    Alfred.logClientIssue({
                        module: "documents",
                        category: "api",
                        scope: result.key,
                        eventType: "panel_refresh_failure",
                        severity: "warning",
                        message: result.error.message,
                        payload: { url: result.url },
                    });
                });
                Alfred.upsertPageAlert(
                    "documentCenterRoot",
                    `Some lists could not be refreshed, so they may be old: ${failures.map(result => result.label).join(", ")}.`,
                    "warning"
                );
                return;
            }

            Alfred.clearPageAlert("documentCenterRoot");
        })
        .catch(error => {
            Alfred.logClientIssue({
                module: "documents",
                category: "visualization",
                scope: "document_center",
                eventType: "render_failure",
                severity: "error",
                message: error.message,
            });
            Alfred.upsertPageAlert("documentCenterRoot", error.message, "danger");
        });
}

function loadDocumentResource(resource) {
    return Alfred.fetchJSON(resource.url)
        .then(data => {
            documentCenterCache.set(resource.key, data);
            return {
                ...resource,
                label: documentCenterLabel(resource.key),
                data,
                error: null,
            };
        })
        .catch(error => {
            const cached = documentCenterCache.has(resource.key)
                ? documentCenterCache.get(resource.key)
                : resource.fallback;
            return {
                ...resource,
                label: documentCenterLabel(resource.key),
                data: cached,
                error: new Error(`${documentCenterLabel(resource.key)}: ${error.message}`),
            };
        });
}

function documentCenterLabel(key) {
    const labels = {
        statementUploads: "Statements",
        loanUploads: "Loan papers",
        bikeDashboard: "Vehicle papers",
        careerFiles: "Career files",
        chatgptImports: "ChatGPT chats",
        reviewQueue: "Waiting for review",
        diagnostics: "Import log",
    };
    return labels[key] || key;
}

function documentCenterItems(payload) {
    if (Array.isArray(payload)) {
        return payload;
    }
    if (Array.isArray(payload?.results)) {
        return payload.results;
    }
    return [];
}

function setDocumentCenterBusy(isBusy) {
    const root = document.getElementById("documentCenterRoot");
    if (!root) {
        return;
    }
    root.dataset.liveRefreshBusy = isBusy ? "true" : "false";
}

function reviewQueueKey(scope, id) {
    return `${scope}:${id}`;
}

function snapshotReviewQueueState() {
    const container = document.getElementById("documentReviewQueue");
    if (!container) {
        return;
    }
    container.querySelectorAll("details[data-review-key]").forEach(details => {
        const key = details.dataset.reviewKey;
        if (!key) {
            return;
        }
        const form = details.querySelector("form");
        const nextState = { open: details.open };
        if (form) {
            // Only what the person changed: an untouched field takes the new reading.
            nextState.values = Object.fromEntries([...form.querySelectorAll("[name]")].filter(isReviewFieldEdited).map(field => [field.name, field.value]));
            const activeElement = document.activeElement;
            if (activeElement instanceof Element && form.contains(activeElement) && activeElement.name) {
                nextState.activeField = activeElement.name;
            }
        }
        reviewQueueState.set(key, nextState);
    });
}

// The value in the page is what the server sent, as the browser would show it in that kind of field.
function isReviewFieldEdited(field) {
    const sent = field.cloneNode();
    sent.value = field.defaultValue;
    return field.value !== sent.value;
}

function pruneReviewQueueState(activeKeys) {
    Array.from(reviewQueueState.keys()).forEach(key => {
        if (!activeKeys.has(key)) {
            reviewQueueState.delete(key);
        }
    });
}

function formatReviewFieldValue(field, value) {
    if (field?.type === "json") {
        if (typeof value === "string") {
            return value;
        }
        if (value === null || value === undefined || value === "") {
            return "";
        }
        try {
            return JSON.stringify(value, null, 2);
        } catch (_error) {
            return String(value);
        }
    }
    return String(value ?? "");
}

function hydrateVehicleProfiles(profiles) {
    ["documentVehicleProfile", "documentServiceProfile"].forEach(id => {
        Alfred.syncSelectOptions(id, profiles, {
            includeBlank: !profiles.length,
            blankLabel: "Add a vehicle first",
            getValue: profile => profile.id,
            getLabel: profile => profile.display_name,
            disableWhenEmpty: true,
        });
    });
}

function renderDocumentSummary(statementUploads, loanUploads, vehicleDocuments, resumes, chatgptImports = [], unread = new Set()) {
    const recentConfidence = [
        ...statementUploads.map(item => Number(item.parse_confidence || 0)),
        ...loanUploads.map(item => Number(item.parse_confidence || 0)),
        ...vehicleDocuments.map(item => Number(item.parse_confidence || 0)),
        ...resumes.map(item => Number(item.parse_confidence || 0)),
    ].filter(value => value > 0);
    // With nothing read yet there is no confidence to show: a dash, not a made-up 0%.
    const avgConfidence = recentConfidence.length
        ? `${Math.round((recentConfidence.reduce((sum, value) => sum + value, 0) / recentConfidence.length) * 100)}%`
        : "—";

    Alfred.setTextIfChanged("documentConfidenceValue", avgConfidence);
    Alfred.setTextIfChanged("documentCenterMeta", statementUploads.length || loanUploads.length || vehicleDocuments.length || resumes.length || chatgptImports.length || unread.size
        ? "" : "No files yet.");

    const cards = [
        { label: "Statements", key: "statementUploads", value: statementUploads.length, copy: "Bank and card statements" },
        { label: "Loan papers", key: "loanUploads", value: loanUploads.length, copy: "Sanction letters, schedules and loan statements" },
        { label: "Vehicle files", key: "bikeDashboard", value: vehicleDocuments.length, copy: "Insurance, registration and service records" },
        { label: "Resumes", key: "careerFiles", value: resumes.length, copy: "CVs Career reads your skills from" },
        { label: "ChatGPT chats", key: "chatgptImports", value: chatgptImports.length, copy: "Imported chats kept for your review" },
    ];
    Alfred.setHTMLIfChanged("documentCenterCards", cards.map(card => `
        <article class="surface-card">
            <p class="metric-kicker">${Alfred.escapeHtml(card.label)}</p>
            <p class="metric-value">${unread.has(card.key) ? "—" : card.value}</p>
            <p class="metric-caption mb-0">${Alfred.escapeHtml(card.copy)}</p>
        </article>
    `).join(""));
}

// The newest files first; the rest stay one press away, so an old file can still be read again or deleted.
const documentListShown = new Map(), documentListDraw = new Map();
function drawDocumentList(target, items, first, card) {
    const shown = documentListShown.get(target.id) || first, left = items.length - shown;
    documentListDraw.set(target.id, () => drawDocumentList(target, items, first, card));
    Alfred.setHTMLIfChanged(target, items.slice(0, shown).map(card).join("")
        + (left > 0 ? `<button type="button" class="btn btn-link btn-sm px-0" data-do="moreDocuments" data-list="${target.id}" data-shown="${shown}">Show more (${left} left)</button>` : ""));
}

function showMoreDocuments(button) {
    const { list, shown } = button.dataset;
    documentListShown.set(list, Number(shown) + 20);
    documentListDraw.get(list)();
    document.getElementById(list).children[Number(shown)]?.querySelector("a, button")?.focus();
}

function renderStatementUploads(items) {
    const target = document.getElementById("documentStatementList");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No statements yet. Add one under Upload.</div>`);
        return;
    }

    drawDocumentList(target, items, 10, item => {
        const importedCount = Number(item.imported_count || 0);
        const previewInfo = statementPreviewInfo(item);
        const summary = previewInfo
            ? previewInfo
            : (importedCount
                ? `${Alfred.formatNumber(importedCount, 0)} transaction${importedCount === 1 ? "" : "s"} added`
                : "Nothing added yet");
        const institution = item.bank_name || item.institution_name || "Bank not found";
        const period = item.statement_start || item.statement_end
            ? `${item.statement_start ? Alfred.formatDate(item.statement_start) : "?"} to ${item.statement_end ? Alfred.formatDate(item.statement_end) : "?"}`
            : "Dates not found";
        return `
            <div class="mini-card">
                <div class="fw-semibold">${Alfred.escapeHtml(item.file_name)}</div>
                <div class="muted small">${Alfred.escapeHtml(institution)}${item.account_number ? ` · ${Alfred.escapeHtml(maskAccount(item.account_number))}` : ""} · ${Alfred.escapeHtml(period)}</div>
                <div class="small mt-1">${Alfred.escapeHtml(summary)}</div>
                <div class="muted small">Added ${Alfred.formatDateTime(item.uploaded_at)}</div>
                ${item.extracted_payload?.background_retry?.state ? `<div class="small mt-2">Reading it again: ${Alfred.escapeHtml(item.extracted_payload.background_retry.state)}</div>` : ""}
                ${item.parser_notes ? `<div class="small mt-2">${Alfred.escapeHtml(item.parser_notes)}</div>` : ""}
                <div class="list-actions mt-3">
                    ${item.extracted_payload?.import_review ? `<a class="btn btn-sm btn-outline-primary" href="/expenses/uploads/${Number(item.id)}/review/">Check transactions</a>` : ""}
                    ${Number(item.imported_count) ? `<a class="btn btn-sm btn-outline-primary" href="/expenses/uploads/${Number(item.id)}/check/">Check my records</a>` : ""}
                    <button class="btn btn-sm btn-outline-primary" type="button" data-do="retryReviewItem" data-scope="statement_document" data-id="${item.id}">Read again</button>
                    <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteDocumentCenterItem" data-scope="statement_document" data-id="${item.id}" aria-label="Delete statement ${Alfred.escapeHtml(item.file_name)}">Delete</button>
                </div>
            </div>
        `;
    });
}

function renderLoanUploads(items) {
    const target = document.getElementById("documentLoanList");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No loan papers yet. Add one under Upload.</div>`);
        return;
    }

    drawDocumentList(target, items, 10, item => {
        const linkedLoans = Array.isArray(item.linked_loans) ? item.linked_loans : [];
        const summary = linkedLoans.length
            ? `${linkedLoans.length} loan${linkedLoans.length === 1 ? "" : "s"} added or updated`
            : "Nothing added yet";
        return `
            <div class="mini-card">
                <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || "Loan document")}</div>
                <div class="muted small">${Alfred.escapeHtml(formatDocType(item.document_type || "other"))} · added ${Alfred.formatDateTime(item.created_at)}</div>
                <div class="small mt-1">${Alfred.escapeHtml(summary)}</div>
                <div class="small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
                <div class="list-actions mt-3">
                    <button class="btn btn-sm btn-outline-primary" type="button" data-do="retryReviewItem" data-scope="loan_document" data-id="${item.id}">Read again</button>
                    ${item.review_state ? `<a class="btn btn-sm btn-outline-primary" href="/loans/import-uploads/${Number(item.id)}/review/">${item.review_state === "confirmed" ? "See what you confirmed" : "Check the loans"}</a>` : ""}
                    <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteDocumentCenterItem" data-scope="loan_document" data-id="${item.id}" aria-label="Delete ${Alfred.escapeHtml(item.file_name || "loan document")}">Delete</button>
                </div>
            </div>
        `;
    });
}

function renderVehicleDocuments(items) {
    const target = document.getElementById("documentVehicleList");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No vehicle papers yet. Add one under Upload.</div>`);
        return;
    }

    drawDocumentList(target, items, 10, item => `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.document_type_label || item.document_type)}</div>
            <div class="muted small">${Alfred.escapeHtml(item.bike_name || item.bike_profile_name || "Vehicle")} · added ${Alfred.formatDateTime(item.created_at)}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(item.verification_status_label || item.verification_status || "Unknown")}${item.expiry_date ? ` · ends ${Alfred.formatDate(item.expiry_date)}` : ""}</div>
            <div class="list-actions mt-3">
                <button class="btn btn-sm btn-outline-primary" type="button" data-do="retryReviewItem" data-scope="vehicle_document" data-id="${item.id}">Read again</button>
                <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteDocumentCenterItem" data-scope="vehicle_document" data-id="${item.id}" aria-label="Delete ${Alfred.escapeHtml(item.document_type_label || item.document_type)} for ${Alfred.escapeHtml(item.bike_name || item.bike_profile_name || "vehicle")}">Delete</button>
            </div>
        </div>
    `);
}

function renderCareerFiles(items) {
    const target = document.getElementById("documentResumeList");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No CV yet. Add one under Upload.</div>`);
        return;
    }

    drawDocumentList(target, items, 10, item => `
        <div class="mini-card">
            <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || "Resume")}</div>
            <div class="muted small">${item.created_at ? `Added ${Alfred.formatDateTime(item.created_at)}` : ""}</div>
            <div class="muted small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
            <div class="list-actions mt-3">
                <button class="btn btn-sm btn-outline-primary" type="button" data-do="retryReviewItem" data-scope="resume_document" data-id="${item.id}">Read again</button>
                <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteDocumentCenterItem" data-scope="resume_document" data-id="${item.id}" aria-label="Delete resume ${Alfred.escapeHtml(item.file_name || "Resume")}">Delete</button>
            </div>
        </div>
    `);
}

function renderChatGPTImports(items) {
    const target = document.getElementById("documentChatGPTImportList");
    if (!target) {
        return;
    }
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No chats yet. Paste one on the left.</div>`);
        return;
    }

    drawDocumentList(target, items, 8, item => {
        const modules = Array.isArray(item.detected_modules) ? item.detected_modules : [];
        const moduleChips = modules.slice(0, 5).map(module => `
            <span class="chip-neutral">${Alfred.escapeHtml(formatDocType(module.module || "context"))}</span>
        `).join("");
        const payload = item.parsed_payload || {};
        const sourceMeta = [
            item.import_type_label || formatDocType(item.import_type || "chat_transcript"),
            item.status_label || formatDocType(item.status || "review_ready"),
            payload.message_count ? `${Alfred.formatNumber(payload.message_count, 0)} messages` : "",
            payload.word_count ? `${Alfred.formatNumber(payload.word_count, 0)} words` : "",
        ].filter(Boolean).join(" · ");
        return `
            <div class="mini-card">
                <div class="fw-semibold">${Alfred.escapeHtml(item.title || "ChatGPT import")}</div>
                <div class="muted small">${Alfred.escapeHtml(item.source_label || "ChatGPT")} · ${Alfred.escapeHtml(sourceMeta)} · ${Alfred.formatDateTime(item.created_at)}</div>
                ${moduleChips ? `<div class="chip-row mt-2">${moduleChips}</div>` : ""}
                <div class="small mt-2">${Alfred.escapeHtml(item.summary || item.preview || "Saved for review.")}</div>
            </div>
        `;
    });
}

function renderDiagnostics(items) {
    const target = document.getElementById("documentDiagnosticsList");
    if (!items.length) {
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">No problems. Every file you added was read.</div>`);
        return;
    }

    Alfred.setHTMLIfChanged(target, items.map(item => `
        <div class="mini-card">
            <div class="d-flex justify-content-between gap-3 align-items-start">
                <div>
                    <div class="fw-semibold">${Alfred.escapeHtml(item.file_name || formatDocType(item.event_type || "event"))}</div>
                    <div class="muted small">${Alfred.escapeHtml(formatDocType(item.module || "general"))} · ${Alfred.formatDateTime(item.created_at)}</div>
                </div>
                <div class="alfred-chip">${Alfred.escapeHtml(formatDocType(item.category || "document"))}</div>
            </div>
            <div class="small mt-2">${Alfred.escapeHtml(item.message || "")}</div>
        </div>
    `).join(""));
}

function renderReviewQueue(items) {
    const target = document.getElementById("documentReviewQueue");
    snapshotReviewQueueState();
    if (!items.length) {
        pruneReviewQueueState(new Set());
        Alfred.setHTMLIfChanged(target, `<div class="empty-state">Nothing is waiting. ALFRED was sure about every file you added.</div>`);
        return;
    }

    const activeKeys = new Set();
    Alfred.setHTMLIfChanged(target, items.map(item => {
        const key = reviewQueueKey(item.scope, item.id);
        activeKeys.add(key);
        const state = reviewQueueState.get(key) || {};
        const formId = `review-form-${item.scope}-${item.id}`;
        // An unavailable retry says what to do ("Upload the source again"); only the bare state was shown (in-app check 2026-12-12).
        const retryState = item.background_retry?.state ? `Reading it again: ${item.background_retry.state}${item.background_retry.resolution && item.background_retry.reason ? `. ${item.background_retry.reason}` : ""}` : "";
        const acceptedCorrections = formatAcceptedCorrections(item);
        const reviewArtifacts = renderReviewArtifacts(item.review_artifacts, formId, item.review_fields || []);
        return `
            <div class="mini-card timeline-card">
                <div class="d-flex justify-content-between gap-3 align-items-start">
                    <div>
                        <div class="fw-semibold">${Alfred.escapeHtml(item.file_name)}</div>
                        <div class="muted small">${Alfred.escapeHtml(formatDocType(item.scope).replace(/ Document$/, ""))}${Number(item.parse_confidence || 0) ? ` · ALFRED is ${(Number(item.parse_confidence) * 100).toFixed(0)}% sure` : ""}</div>
                        <div class="small mt-2">${Alfred.escapeHtml(item.summary || "")}</div>
                        ${item.notes ? `<div class="small mt-2">${Alfred.escapeHtml(item.notes)}</div>` : ""}
                        ${acceptedCorrections ? `<div class="small mt-2"><strong>Your correction:</strong><div class="mt-1">${acceptedCorrections}</div></div>` : ""}
                        ${reviewArtifacts}
                        ${retryState ? `<div class="muted small mt-2">${Alfred.escapeHtml(retryState)}</div>` : ""}
                    </div>
                    <div class="list-actions">
                        <button class="btn btn-sm btn-outline-primary" type="button" data-do="retryReviewItem" data-scope="${item.scope}" data-id="${item.id}">Read again</button>
                        ${item.scope === "investment_document" ? `<a class="btn btn-sm btn-outline-primary" href="/investments/import-uploads/${Number(item.id)}/review/">Check the holdings</a>` : ""}
                        <button class="btn btn-sm btn-outline-danger" type="button" data-do="deleteDocumentCenterItem" data-scope="${item.scope}" data-id="${item.id}" aria-label="Delete ${Alfred.escapeHtml(item.file_name)}">Delete</button>
                    </div>
                </div>
                <details class="mt-3" data-review-key="${Alfred.escapeHtml(key)}"${state.open ? " open" : ""}>
                    <summary class="small fw-semibold">Correct it yourself</summary>
                    <form id="${formId}" class="soft-grid mt-3" data-do="submitDocumentCorrection" data-scope="${item.scope}" data-id="${item.id}">
                        <div class="row g-3">
                            ${(item.review_fields || []).map(field => `
                                <div class="col-md-6">
                                    <label class="form-label" for="${formId}-${field.name}">${Alfred.escapeHtml(field.label)}</label>
                                    ${field.type === "json"
                                        ? `
                                            <textarea
                                                id="${formId}-${field.name}"
                                                name="${field.name}"
                                                class="form-control"
                                                rows="5"
                                            >${Alfred.escapeHtml(formatReviewFieldValue(field, item.fields?.[field.name]))}</textarea>
                                        `
                                        : `
                                            <input
                                                id="${formId}-${field.name}"
                                                name="${field.name}"
                                                type="${field.type === "number" ? "number" : (field.type === "date" ? "date" : "text")}"
                                                ${field.type === "number" ? 'step="any"' : ""}
                                                class="form-control"
                                                value="${Alfred.escapeHtml(formatReviewFieldValue(field, item.fields?.[field.name]))}"
                                            >
                                        `}
                                </div>
                            `).join("")}
                        </div>
                        <div class="mt-3">
                            <button class="btn btn-sm btn-primary" type="submit">Save correction</button>
                        </div>
                    </form>
                </details>
            </div>
        `;
    }).join(""));
    pruneReviewQueueState(activeKeys);
    items.forEach(item => {
        const key = reviewQueueKey(item.scope, item.id);
        const state = reviewQueueState.get(key);
        const details = Array.from(target.querySelectorAll("details[data-review-key]"))
            .find(node => node.dataset.reviewKey === key);
        Object.entries(state?.values || {}).forEach(([name, value]) => {
            const field = details?.querySelector(`[name="${name}"]`);
            if (field) field.value = value;
        });
        if (!state?.activeField) {
            return;
        }
        const input = details?.querySelector(`[name="${state.activeField}"]`);
        if (input instanceof HTMLElement && document.activeElement !== input) {
            input.focus({ preventScroll: true });
        }
    });
}

function submitStatementUpload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    runBatchUpload({
        form,
        fileFieldName: "statement",
        feedbackId: "documentStatementFeedback",
        emptyMessage: "Choose at least one PDF first.",
        pendingText: "Uploading...",
        itemLabel: "statement",
        successVerb: "processed",
        uploadFile: (_file, payload, uploadContext) => Alfred.uploadJSON("/api/expenses/import-statement/", {
            method: "POST",
            body: payload,
            onUploadState: uploadContext?.reportProgress,
        }),
        summarizeResults: summarizeStatementBatch,
        onSuccess: loadDocumentCenter,
    });
}

function submitLoanUpload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    runBatchUpload({
        form,
        fileFieldName: "file",
        feedbackId: "documentLoanFeedback",
        emptyMessage: "Choose at least one PDF first.",
        pendingText: "Importing...",
        itemLabel: "loan document",
        successVerb: "processed",
        uploadFile: (_file, payload, uploadContext) => Alfred.uploadJSON("/api/loans/import-pdf/", {
            method: "POST",
            body: payload,
            onUploadState: uploadContext?.reportProgress,
        }),
        summarizeResults: summarizeLoanBatch,
        onSuccess: loadDocumentCenter,
    });
}

function submitVehicleDocument(event) {
    event.preventDefault();
    const form = event.currentTarget;
    runBatchUpload({
        form,
        fileFieldName: "document_file",
        feedbackId: "documentVehicleFeedback",
        emptyMessage: "Choose at least one file first.",
        pendingText: "Uploading...",
        itemLabel: "vehicle document",
        successVerb: "uploaded",
        uploadFile: (_file, payload, uploadContext) => Alfred.uploadJSON("/api/mobility/bike-documents/upload/", {
            method: "POST",
            body: payload,
            onUploadState: uploadContext?.reportProgress,
        }),
        summarizeResults: results => Alfred.summarizeUploadBatch(results, { itemLabel: "vehicle document", successVerb: "uploaded" }),
        onSuccess: loadDocumentCenter,
    });
}

function submitServiceDocument(event) {
    event.preventDefault();
    const form = event.currentTarget;
    runBatchUpload({
        form,
        fileFieldName: "service_file",
        feedbackId: "documentServiceFeedback",
        emptyMessage: "Choose at least one bill first.",
        pendingText: "Importing...",
        itemLabel: "service file",
        successVerb: "imported",
        uploadFile: (_file, payload, uploadContext) => Alfred.uploadJSON("/api/mobility/bike-services/import/", {
            method: "POST",
            body: payload,
            onUploadState: uploadContext?.reportProgress,
        }),
        summarizeResults: summarizeServiceBatch,
        onSuccess: loadDocumentCenter,
    });
}

function submitResumeDocument(event) {
    event.preventDefault();
    const form = event.currentTarget;
    runBatchUpload({
        form,
        fileFieldName: "resume",
        feedbackId: "documentResumeFeedback",
        emptyMessage: "Choose at least one CV first.",
        pendingText: "Uploading...",
        itemLabel: "career file",
        successVerb: "uploaded",
        uploadFile: (_file, payload, uploadContext) => Alfred.uploadJSON("/api/career/resumes/upload/", {
            method: "POST",
            body: payload,
            onUploadState: uploadContext?.reportProgress,
        }),
        summarizeResults: summarizeResumeBatch,
        onSuccess: loadDocumentCenter,
    });
}

function submitChatGPTImport(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const rawText = String(form.elements.raw_text?.value || "").trim();
    if (!rawText) {
        showFormFeedback("documentChatGPTFeedback", "Paste a chat first.", "warning");
        return;
    }

    const submitButton = form.querySelector("button[type='submit']");
    if (submitButton) {
        submitButton.disabled = true;
    }
    setDocumentCenterBusy(true);
    showFormFeedback("documentChatGPTFeedback", "Reading the chat...", "info");

    Alfred.fetchJSON("/api/reports/chatgpt-imports/", {
        method: "POST",
        body: JSON.stringify(Object.fromEntries(new FormData(form).entries())),
    })
        .then(result => {
            form.reset();
            document.getElementById("documentChatGPTSource").value = "ChatGPT";
            showFormFeedback("documentChatGPTFeedback", `Added ${result.title || "the chat"}. Check it in the list.`, "success");
            return loadDocumentCenter();
        })
        .catch(error => {
            Alfred.logClientIssue({
                module: "documents",
                category: "api",
                scope: "chatgpt_import",
                eventType: "chatgpt_import_failure",
                severity: "warning",
                message: error.message,
            });
            showFormFeedback("documentChatGPTFeedback", error.message, "danger");
        })
        .finally(() => {
            setDocumentCenterBusy(false);
            if (submitButton) {
                submitButton.disabled = false;
            }
        });
}

function runBatchUpload(config) {
    const { form, fileFieldName, feedbackId, emptyMessage, pendingText, uploadFile, summarizeResults, onSuccess } = config;
    const fileInput = form.elements[fileFieldName];
    const files = Array.from(fileInput?.files || []);
    if (!files.length) {
        showFormFeedback(feedbackId, emptyMessage, "warning");
        return;
    }

    const submitButton = form.querySelector("button[type='submit']");
    if (submitButton) {
        submitButton.disabled = true;
    }

    Alfred.showUploadProgress(feedbackId, {
        phase: "preparing",
        percent: 0,
        current: 1,
        total: files.length,
    });

    Alfred.uploadFilesSequentially(
        files,
        (file, uploadContext) => uploadFile(file, Alfred.buildSingleFileFormData(form, fileFieldName, file), uploadContext),
        {
            onProgress: state => Alfred.showUploadProgress(feedbackId, state),
        },
    )
        .then(results => {
            const summary = summarizeResults(results);
            if (summary.failed?.length) {
                Alfred.logClientIssue({
                    module: "documents",
                    category: "api",
                    scope: fileFieldName,
                    eventType: "batch_upload_failure",
                    severity: summary.succeeded.length ? "warning" : "error",
                    message: summary.message,
                });
            }
            if (summary.succeeded?.length) {
                form.reset();
                Promise.resolve(onSuccess ? onSuccess(results) : null).catch(() => {});
            }
            showFormFeedback(feedbackId, summary.message, summary.tone);
        })
        .finally(() => {
            if (submitButton) {
                submitButton.disabled = false;
            }
        });
}

function summarizeStatementBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "statement", successVerb: "processed" });
    const importedCount = summary.succeeded.reduce((sum, result) => sum + Number(result.data?.imported_count || 0), 0);
    const skippedCount = summary.succeeded.reduce((sum, result) => sum + Number(result.data?.skipped_count || 0), 0);
    const metadataOnly = summary.succeeded.filter(result => Number(result.data?.imported_count || 0) === 0).length;
    const partialImports = summary.succeeded.filter(result => result.data?.upload?.extracted_payload?.preview_only).length;
    const reviewNote = summary.succeeded
        .map(result => result.data?.parser_notes)
        .find(note => note && String(note).trim());
    const extras = [];

    if (summary.succeeded.length) {
        extras.push(`${Alfred.formatNumber(importedCount, 0)} transactions imported`);
    }
    if (skippedCount) {
        extras.push(`${Alfred.formatNumber(skippedCount, 0)} duplicates skipped`);
    }
    if (metadataOnly) {
        extras.push(`${metadataOnly} awaiting review; open Review extracted rows before confirming transactions`);
    }
    if (partialImports) {
        extras.push(`${partialImports} partial OCR import${partialImports === 1 ? "" : "s"} still deepening in background`);
    }
    if (metadataOnly && reviewNote) {
        extras.push(String(reviewNote));
    }

    return appendBatchExtras(summary, extras);
}

function summarizeLoanBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "loan document", successVerb: "processed" });
    const totalLoans = summary.succeeded.reduce((sum, result) => sum + Number(result.data?.loans?.length || 0), 0);
    const reviewCount = summary.succeeded.filter(result => result.data?.upload?.parser_status !== "parsed").length;
    const documentTypes = [...new Set(
        summary.succeeded
            .map(result => result.data?.document_type)
            .filter(Boolean)
            .map(formatDocType)
    )];
    const extras = [];

    if (summary.succeeded.length) {
        extras.push(`${Alfred.formatNumber(totalLoans, 0)} loan record${totalLoans === 1 ? "" : "s"} created or updated`);
    }
    if (reviewCount) {
        extras.push(`${reviewCount} saved for review`);
    }
    if (documentTypes.length) {
        extras.push(`types: ${documentTypes.join(", ")}`);
    }

    return appendBatchExtras(summary, extras);
}

function summarizeServiceBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "service file", successVerb: "imported" });
    const createdLogs = summary.succeeded.filter(result => result.data?.service_record).length;
    const held = summary.succeeded.filter(result => result.data?.cost_held_for_review).length;
    const extras = createdLogs ? [`${createdLogs} service log${createdLogs === 1 ? "" : "s"} created`] : [];
    if (held) {
        extras.push(`${held} cost${held === 1 ? "" : "s"} not counted until reviewed below`);
    }
    return appendBatchExtras(summary, extras, held && !summary.failed.length ? "warning" : summary.tone);
}

function summarizeResumeBatch(results) {
    const summary = Alfred.summarizeUploadBatch(results, { itemLabel: "career file", successVerb: "uploaded" });
    const parsedCount = summary.succeeded.filter(result => result.data?.resume?.parser_status === "parsed").length;
    const reviewCount = summary.succeeded.length - parsedCount;
    const extras = [];

    if (parsedCount) {
        extras.push(`${parsedCount} parsed cleanly`);
    }
    if (reviewCount) {
        extras.push(`${reviewCount} marked for review`);
    }

    return appendBatchExtras(summary, extras, reviewCount && !summary.failed.length ? "warning" : summary.tone);
}

function appendBatchExtras(summary, extras, tone = summary.tone) {
    if (!extras.length) {
        return { ...summary, tone };
    }
    return {
        ...summary,
        tone,
        message: `${summary.message} ${extras.join(" | ")}.`,
    };
}

function formatDocType(value) {
    if (!value) {
        return "";
    }
    return String(value)
        .replaceAll("_", " ")
        .replace(/\b\w/g, match => match.toUpperCase());
}

function showFormFeedback(elementId, message, tone) {
    const target = document.getElementById(elementId);
    target.className = `alert alert-${tone} mb-0`;
    target.textContent = message;
    target.classList.remove("d-none");
}

function submitDocumentCorrection(form, scope, id) {
    const corrections = Object.fromEntries(new FormData(form).entries());
    setDocumentCenterBusy(true);
    Alfred.fetchJSON("/api/documents/review-queue/resolve/", {
        method: "POST",
        body: JSON.stringify({ scope, id, corrections }),
    })
        .then(() => {
            // Saved, so no longer a change waiting to be saved. Text typed since then still is.
            form.querySelectorAll("[name]").forEach(field => { if (field.value === corrections[field.name]) field.defaultValue = field.value; });
            return loadDocumentCenter();
        })
        .then(() => Alfred.upsertPageAlert("documentCenterRoot", "Your correction is saved.", "success"))
        .catch(error => {
            Alfred.logClientIssue({
                module: "documents",
                category: "api",
                scope,
                eventType: "correction_failure",
                severity: "error",
                message: error.message,
                payload: { document_id: id },
            });
            Alfred.upsertPageAlert("documentCenterRoot", error.message, "danger", true);
        })
        .finally(() => {
            setDocumentCenterBusy(false);
        });
}

function retryReviewItem(scope, id) {
    setDocumentCenterBusy(true);
    Alfred.fetchJSON("/api/documents/review-queue/retry/", {
        method: "POST",
        body: JSON.stringify({ scope, id }),
    })
        .then(() => loadDocumentCenter())
        .catch(error => {
            Alfred.logClientIssue({
                module: "documents",
                category: "api",
                scope,
                eventType: "retry_failure",
                severity: "error",
                message: error.message,
                payload: { document_id: id },
            });
            Alfred.upsertPageAlert("documentCenterRoot", error.message, "danger", true);
        })
        .finally(() => {
            setDocumentCenterBusy(false);
        });
}

function deleteDocumentCenterItem(scope, id) {
    const message = ["loan_document", "investment_document"].includes(scope)
        ? (scope === "loan_document" ? "Delete this file and what ALFRED read from it? Your loans, balances and payments stay. Backups keep their own copy." : "Delete this file and what ALFRED read from it? Your holdings stay. Backups keep their own copy.")
        : "Delete this file and the records made only from it? Backups made before now keep their own copy.";
    if (!window.confirm(message)) {
        return;
    }
    setDocumentCenterBusy(true);
    Alfred.fetchJSON(`/api/documents/items/${scope}/${id}/`, { method: "DELETE" })
        // The reload clears page alerts, so the confirmation is shown after it.
        .then(() => loadDocumentCenter())
        .then(() => Alfred.upsertPageAlert("documentCenterRoot", "Deleted. Backups made before now keep their own copy.", "success"))
        .catch(error => {
            Alfred.logClientIssue({
                module: "documents",
                category: "api",
                scope,
                eventType: "delete_failure",
                severity: "error",
                message: error.message,
                payload: { document_id: id },
            });
            Alfred.upsertPageAlert("documentCenterRoot", error.message, "danger", true);
        })
        .finally(() => {
            setDocumentCenterBusy(false);
        });
}

function statementPreviewInfo(upload) {
    const payload = upload?.extracted_payload || {};
    const progress = payload.ocr_progress || {};
    const isPartial = Boolean(payload.preview_only || progress.is_partial);
    if (!isPartial) {
        return "";
    }
    const importedCount = Number(upload?.imported_count || payload.preview_transaction_count || 0);
    const processedPages = Number(progress.processed_pages || 0);
    const totalPages = Number(progress.total_pages || processedPages || 0);
    const parts = [];
    if (importedCount) {
        parts.push(`${Alfred.formatNumber(importedCount, 0)} transaction${importedCount === 1 ? "" : "s"} added`);
    } else if (Number(payload.preview_transaction_count || 0)) {
        const previewCount = Number(payload.preview_transaction_count || 0);
        parts.push(`${Alfred.formatNumber(previewCount, 0)} transaction${previewCount === 1 ? "" : "s"} found`);
    } else {
        parts.push("only part of the scanned text was read");
    }
    if (processedPages) {
        parts.push(`${processedPages} of ${totalPages || processedPages} pages read`);
    }
    return `Read in part: ${parts.join(", ")}`;
}

function formatAcceptedCorrections(item) {
    const corrections = item?.accepted_corrections || {};
    const entries = Object.entries(corrections).filter(([, value]) => value !== "" && value !== null && value !== undefined);
    if (!entries.length) {
        return "";
    }
    const labelMap = Object.fromEntries((item.review_fields || []).map(field => [field.name, field.label]));
    return entries.map(([key, value]) => {
        const label = labelMap[key] || formatDocType(key);
        return `<div><span class="muted">${Alfred.escapeHtml(label)}:</span> ${Alfred.escapeHtml(String(value))}</div>`;
    }).join("");
}

function renderReviewArtifacts(artifacts, formId = "", reviewFields = []) {
    if (!artifacts || (typeof artifacts === "object" && !Object.keys(artifacts).length)) {
        return "";
    }
    const steps = Array.isArray(artifacts.recovery_steps) ? artifacts.recovery_steps : [];
    const attempts = Array.isArray(artifacts.attempts) ? artifacts.attempts : [];
    const variants = Array.isArray(artifacts.attempted_variants) ? artifacts.attempted_variants : [];
    const pages = Array.isArray(artifacts.ocr_pages) ? artifacts.ocr_pages : [];
    const fieldCandidates = Array.isArray(artifacts.field_candidates) ? artifacts.field_candidates : [];
    const correctedFields = Array.isArray(artifacts.corrected_fields) ? artifacts.corrected_fields : [];
    const retryOutcome = artifacts.retry_outcome || {};
    const invoiceSummary = artifacts.invoice_summary || {};
    const overlaySummary = artifacts.overlay_summary || {};
    const editableFieldNames = new Set(reviewFields.map(field => field.name));
    const chips = [];
    if (artifacts.extraction_method) {
        chips.push(`<span class="chip-neutral">${Alfred.escapeHtml(formatDocType(String(artifacts.extraction_method).replace(/^repaired_/, "")))}</span>`);
    }
    if (artifacts.review_resolution) {
        chips.push(`<span class="chip-neutral">Resolution: ${Alfred.escapeHtml(formatDocType(artifacts.review_resolution))}</span>`);
    }
    steps.forEach(step => {
        if (step.step && step.status) {
            chips.push(`<span class="chip-neutral">${Alfred.escapeHtml(formatDocType(step.step))}: ${Alfred.escapeHtml(step.status)}</span>`);
        }
    });
    if (retryOutcome.state) {
        chips.push(`<span class="chip-neutral">Retry ${Alfred.escapeHtml(retryOutcome.state)}</span>`);
    }
    const noteLine = [
        attempts.length ? `${attempts.length} extractor path${attempts.length === 1 ? "" : "s"} scored` : "",
        variants.length ? `${variants.length} image variant${variants.length === 1 ? "" : "s"} tried` : "",
        pages.length ? `${pages.length} OCR page overlay${pages.length === 1 ? "" : "s"}` : "",
        fieldCandidates.length ? `${fieldCandidates.length} field candidate${fieldCandidates.length === 1 ? "" : "s"}` : "",
        correctedFields.length ? `${correctedFields.length} accepted correction${correctedFields.length === 1 ? "" : "s"}` : "",
        overlaySummary.low_confidence_regions ? `${overlaySummary.low_confidence_regions} low-confidence OCR region${Number(overlaySummary.low_confidence_regions) === 1 ? "" : "s"}` : "",
    ].filter(Boolean).join(" | ");
    const invoiceNote = invoiceSummary.line_item_count
        ? `Invoice signals: ${Alfred.formatNumber(invoiceSummary.line_item_count || 0, 0)} line item(s) | ${Alfred.formatNumber(invoiceSummary.parts_item_count || 0, 0)} part row(s) | ${Alfred.formatNumber(invoiceSummary.labour_item_count || 0, 0)} labour row(s)${invoiceSummary.recovered_edge_rows ? ` | ${Alfred.formatNumber(invoiceSummary.recovered_edge_rows, 0)} OCR edge row(s) recovered` : ""}${invoiceSummary.compact_ocr_rows ? ` | ${Alfred.formatNumber(invoiceSummary.compact_ocr_rows, 0)} compact row(s)` : ""}`
        : "";
    const candidateRows = fieldCandidates.slice(0, 8).map(candidate => {
        const fieldName = candidate.field_name || "";
        const canApply = formId && fieldName && editableFieldNames.has(fieldName);
        const source = [candidate.source || "", candidate.page ? `p${candidate.page}` : ""].filter(Boolean).join(" | ");
        return `
            <div class="d-flex justify-content-between gap-2 align-items-start border-top pt-2 mt-2">
                <div>
                    <div class="small"><strong>${Alfred.escapeHtml(candidate.label || formatDocType(candidate.field_type || "candidate"))}</strong>: ${Alfred.escapeHtml(String(candidate.value || ""))}</div>
                    <div class="muted small">${Alfred.escapeHtml(source)}${candidate.confidence ? ` | ${Math.round(Number(candidate.confidence || 0) * 100)}%` : ""}</div>
                    ${candidate.context ? `<div class="muted small">${Alfred.escapeHtml(candidate.context)}</div>` : ""}
                </div>
                ${canApply ? `<button class="btn btn-sm btn-outline-primary" type="button" data-form-id="${Alfred.escapeHtml(formId)}" data-field-name="${Alfred.escapeHtml(fieldName)}" data-field-value="${Alfred.escapeHtml(String(candidate.value || ""))}" data-do="fillReviewCandidate">Use</button>` : ""}
            </div>
        `;
    }).join("");
    return `
        <details class="mt-3">
            <summary class="small fw-semibold">How ALFRED read it</summary>
            ${chips.length ? `<div class="chip-row mt-2">${chips.join("")}</div>` : ""}
            ${noteLine ? `<div class="muted small mt-2">${Alfred.escapeHtml(noteLine)}</div>` : ""}
            ${invoiceNote ? `<div class="muted small mt-2">${Alfred.escapeHtml(invoiceNote)}</div>` : ""}
            ${candidateRows ? `<div class="mt-2">${candidateRows}</div>` : ""}
            ${correctedFields.length ? `<div class="small mt-2"><strong>Accepted fields:</strong> ${correctedFields.map(item => Alfred.escapeHtml(formatDocType(item))).join(", ")}</div>` : ""}
            ${retryOutcome.retry_count ? `<div class="small mt-2"><strong>Retry outcome:</strong> attempt ${Alfred.escapeHtml(String(retryOutcome.retry_count))}${retryOutcome.resolution ? ` | ${Alfred.escapeHtml(formatDocType(retryOutcome.resolution))}` : ""}${retryOutcome.last_attempt_at ? ` | ${Alfred.escapeHtml(Alfred.formatDateTime(retryOutcome.last_attempt_at))}` : ""}</div>` : ""}
            ${artifacts.raw_text_excerpt ? `<pre class="small mt-2 mb-0" style="white-space: pre-wrap; overflow-wrap: anywhere;">${Alfred.escapeHtml(artifacts.raw_text_excerpt)}</pre>` : ""}
            ${attempts.length ? `<div class="small mt-2"><strong>Scored paths:</strong> ${attempts.map(item => `${Alfred.escapeHtml(item.method || "path")} ${Math.round(Number(item.quality || 0) * 100)}%`).join(" | ")}</div>` : ""}
            ${renderOcrOverlayPages(pages)}
        </details>
    `;
}

function fillReviewCandidate(button) {
    const form = document.getElementById(button?.dataset?.formId || "");
    if (!form) {
        return;
    }
    const field = form.querySelector(`[name="${button.dataset.fieldName}"]`);
    if (!field) {
        return;
    }
    field.value = button.dataset.fieldValue || "";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
    field.focus({ preventScroll: true });
}

function renderOcrOverlayPages(pages) {
    if (!pages.length) {
        return "";
    }
    return `
        <div class="row g-3 mt-1">
            ${pages.map(page => {
                const width = Number(page.width || 0) || 1;
                const height = Number(page.height || 0) || 1;
                const boxes = (page.regions || []).map(region => {
                    const points = Array.isArray(region.bbox) ? region.bbox : [];
                    if (!points.length) {
                        return "";
                    }
                    const xs = points.map(point => Number(point[0] || 0));
                    const ys = points.map(point => Number(point[1] || 0));
                    const x = Math.min(...xs);
                    const y = Math.min(...ys);
                    const boxWidth = Math.max(...xs) - x;
                    const boxHeight = Math.max(...ys) - y;
                    const fieldMatches = Array.isArray(region.field_matches) ? region.field_matches : [];
                    const confidence = Number(region.confidence || 0);
                    const isLowConfidence = confidence > 0 && confidence < 0.55;
                    const fill = fieldMatches.length ? "rgba(37, 99, 235, 0.18)" : isLowConfidence ? "rgba(217, 119, 6, 0.18)" : "rgba(22, 163, 74, 0.15)";
                    const stroke = fieldMatches.length ? "rgba(37, 99, 235, 0.78)" : isLowConfidence ? "rgba(217, 119, 6, 0.78)" : "rgba(22, 163, 74, 0.65)";
                    return `<rect x="${((x / width) * 100).toFixed(2)}" y="${((y / height) * 100).toFixed(2)}" width="${((boxWidth / width) * 100).toFixed(2)}" height="${((boxHeight / height) * 100).toFixed(2)}" fill="${fill}" stroke="${stroke}" stroke-width="0.8"></rect>`;
                }).join("");
                const lines = (page.regions || []).slice(0, 3).map(region => {
                    const matches = Array.isArray(region.field_matches) && region.field_matches.length
                        ? ` | corrected: ${region.field_matches.map(item => formatDocType(item)).join(", ")}`
                        : "";
                    return `<div>${Alfred.escapeHtml(region.text || "")}${matches ? `<span class="muted">${Alfred.escapeHtml(matches)}</span>` : ""}</div>`;
                }).join("");
                return `
                    <div class="col-md-6">
                        <div class="mini-card h-100">
                            <div class="d-flex justify-content-between align-items-center gap-2">
                                <div class="fw-semibold small">Page ${Alfred.escapeHtml(String(page.page || 1))}</div>
                                <div class="muted small">${Alfred.escapeHtml(page.variant || "ocr")} ${page.rotation ? `| ${Alfred.escapeHtml(`${page.rotation}°`)}` : ""}</div>
                            </div>
                            <svg viewBox="0 0 100 140" class="w-100 mt-2" style="max-height: 10rem; border-radius: 0.8rem; background: linear-gradient(180deg, rgba(245,247,250,0.95), rgba(228,234,240,0.92));">
                                <rect x="7" y="5" width="86" height="130" rx="5" fill="rgba(255,255,255,0.95)" stroke="rgba(16,37,63,0.12)"></rect>
                                <g transform="translate(7 5) scale(0.86 0.93)">${boxes}</g>
                            </svg>
                            ${page.preview ? `<div class="small mt-2">${Alfred.escapeHtml(page.preview)}</div>` : ""}
                            ${lines ? `<div class="muted small mt-2">${lines}</div>` : ""}
                        </div>
                    </div>
                `;
            }).join("")}
        </div>
    `;
}

Alfred.onAction({
    reloadDocuments: () => loadDocumentCenter(),
    moreDocuments: showMoreDocuments,
    retryReviewItem: button => retryReviewItem(button.dataset.scope, Number(button.dataset.id)),
    deleteDocumentCenterItem: button => deleteDocumentCenterItem(button.dataset.scope, Number(button.dataset.id)),
    submitDocumentCorrection: (form, event) => {
        event.preventDefault();
        submitDocumentCorrection(form, form.dataset.scope, Number(form.dataset.id));
    },
    fillReviewCandidate: button => fillReviewCandidate(button),
});
