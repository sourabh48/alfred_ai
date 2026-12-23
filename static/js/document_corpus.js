function initDocumentCorpus(getSelected) {
    const base='/api/ai/document-corpus/';
    const ingest=document.getElementById('documentCorpusStore'), consent=document.getElementById('documentCorpusConsent');
    const days=document.getElementById('documentCorpusDays'), refresh=document.getElementById('documentCorpusRefresh');
    const form=document.getElementById('documentCorpusSearch'), query=document.getElementById('documentCorpusQuery');
    const listing=document.getElementById('documentCorpusList'), results=document.getElementById('documentCorpusResults');
    const status=document.getElementById('documentCorpusStatus'), limits=document.getElementById('documentCorpusLimits');
    const uploadForm=document.getElementById('documentCorpusUpload'), uploadFile=document.getElementById('documentCorpusFile');
    const uploadConsent=document.getElementById('documentCorpusUploadConsent');
    const question=document.getElementById('documentCorpusQuestion'), ask=document.getElementById('documentCorpusAsk');
    const contextMode=document.getElementById('documentCorpusContextMode');
    const uploadDays=document.getElementById('documentCorpusUploadDays');
    let active=true, busy=false, generation=0, controller=null, expiryTimer=null, waitMs=30000;
    function clearResults() { clearTimeout(expiryTimer); expiryTimer=null; results.replaceChildren(); }
    function node(tag, text, className='') {
        const element=document.createElement(tag); element.textContent=text; element.className=className; return element;
    }
    function controls() {
        [ingest,consent,days,refresh,query,question,ask,contextMode,...uploadForm.elements,...form.querySelectorAll('button'),...listing.querySelectorAll('input,button')]
            .forEach(control => { control.disabled=!active || busy; });
        ingest.disabled=!active || busy || !getSelected() || !consent.checked;
        listing.setAttribute('aria-busy',String(busy)); results.setAttribute('aria-busy',String(busy));
        results.dataset.liveRefreshBusy=String(busy);
    }
    function original(parent, source) {
        if (!source.source_url) return;
        const url=new URL(source.source_url,location.origin);
        if (url.origin!==location.origin || !(url.pathname.startsWith('/media/') || /^\/api\/ai\/document-corpus\/[a-f0-9]{32}\/original\/$/.test(url.pathname))) return;
        const link=node('a','Review original file'); link.href=url.pathname; parent.append(link);
    }
    function renderList(data) {
        const selected=new Set([...listing.querySelectorAll('input:checked')].map(input=>input.value));
        listing.replaceChildren(); days.max=uploadDays.max=String(data.maximum_retention_days);
        days.value=String(Math.min(Number(days.value),data.maximum_retention_days));
        uploadDays.value=String(Math.min(Number(uploadDays.value),data.maximum_retention_days));
        // The local model may take up to the owner's configured timeout; wait a little longer than the server.
        waitMs=(Number(data.local_ai_timeout_seconds)||30)*1000+15000;
        limits.textContent=`Up to ${data.maximum_documents} copies. With none selected, the best ${data.result_limit} passages across all copies are searched. `+
            `${data.maximum_text_bytes/1024} KiB of text and ${data.maximum_index_tokens} indexed words per document, `+
            `${data.maximum_linked_records} linked records per source, ${data.maximum_owner_bytes/1048576} MiB encrypted storage per owner. `+
            `General PDF/text uploads are at most ${data.maximum_upload_bytes/1024} KiB including the original. `+
            `The combined original, text and index record is limited to ${data.maximum_record_bytes/1048576} MiB before encryption. `+
            `Retention is at most ${data.maximum_retention_days} days and follows any shorter Memory retention policy. `+
            'Remove retained copies before rolling back to an older app version. Protected backups have their own retention.';
        data.documents.forEach(source => {
            const card=node('article','','surface-card');
            const label=node('label','','form-check-label'), check=document.createElement('input');
            check.type='checkbox'; check.value=source.id; check.className='form-check-input me-2'; check.checked=selected.has(source.id);
            check.addEventListener('change',()=>{
                if (listing.querySelectorAll('input:checked').length>data.maximum_selected) {
                    check.checked=false; status.textContent=`Select at most ${data.maximum_selected} private documents.`;
                }
                clearResults();
            });
            label.append(check,document.createTextNode(source.document_name)); card.append(label);
            card.append(node('p',`${source.kind} · retained ${source.created_at} · expires ${source.expires_at}`,'small text-break'));
            original(card,source);
            const remove=node('button','Remove private copy','btn btn-outline-danger ms-2'); remove.type='button';
            remove.setAttribute('aria-label',`Remove private copy of ${source.document_name}`);
            remove.addEventListener('click',()=>perform(async signal=>{
                await Alfred.fetchJSON(base+source.id+'/',{method:'DELETE',signal});
                return {listing:await Alfred.fetchJSON(base,{signal}), message:'Private copy removed. The original and financial records are unchanged.'};
            }));
            card.append(remove); listing.append(card);
        });
        (data.scans||[]).forEach(scan => {
            // DOC-07: a scanned PDF is read by local OCR in the background; it appears above once stored.
            const card=node('article','','surface-card'); card.append(node('p',scan.document_name,'fw-semibold text-break'));
            card.append(node('p',scan.state==='reading' ? `Reading the scan on this PC (up to ${data.ocr_pages} pages). Press Refresh to check.` :
                `Could not read this scan: ${scan.note}`,'small text-break'));
            const remove=node('button',scan.state==='reading' ? 'Cancel' : 'Remove','btn btn-outline-danger'); remove.type='button';
            remove.setAttribute('aria-label',`${remove.textContent} scan ${scan.document_name}`);
            remove.addEventListener('click',()=>perform(async signal=>{
                await Alfred.fetchJSON(base+scan.id+'/',{method:'DELETE',signal});
                return {listing:await Alfred.fetchJSON(base,{signal}), message:'Scan removed. Nothing was stored from it.'};
            }));
            card.append(remove); listing.append(card);
        });
        if (!data.documents.length && !(data.scans||[]).length) listing.append(node('p','No current private document copies. Select an original above to store one.'));
    }
    function renderResults(data) {
        if (data.context_mode==='full_extraction') {
            results.append(node('p', data.context_complete ?
                'All selected retained extracted text was supplied to the local model. This does not verify original extraction or answer accuracy.' :
                'Complete extracted context was not supplied; no answer was accepted.', 'small'));
        }
        data.results.forEach(hit=>{
            const card=node('article','','surface-card'); card.append(node('h3',hit.document_name,'h6'));
            if (hit.match) card.append(node('p',`Found by ${hit.match}`,'small text-body-secondary mb-1'));
            const quote=node('p',hit.excerpt,'text-break'); quote.style.whiteSpace='pre-wrap'; card.append(quote);
            const when=value=>new Date(value).toLocaleString([],{dateStyle:'medium',timeStyle:'short'});
            const about=node('details','','small text-break mb-2'); about.append(node('summary','About this copy'),
                node('p',`Extracted characters ${hit.start}–${hit.end} (end excluded). Original SHA-256: ${hit.source_fingerprint}`,'mb-1'),
                node('p',`${hit.text_origin.replaceAll('_',' ')} · source checked ${when(data.checked_at)} · copy expires ${when(hit.expires_at)}`,'mb-1'));
            card.append(about);
            original(card,hit); results.append(card);
        });
        if (data.meaning===false) results.append(node('p','Some copies are still being read for search by meaning. Until then they are searched by whole words.','small'));
        results.append(node('p',data.limitation,'small'));
        if (data.results.length) {
            const remaining=Math.min(...data.results.map(hit=>Date.parse(hit.expires_at)))-Date.now();
            expiryTimer=setTimeout(()=>{clearResults();status.textContent='Displayed copies expired. Refresh private knowledge before searching again.';},Math.max(0,Math.min(remaining,2147483647)));
        }
    }
    async function perform(job) {
        if (!active || busy) return;
        const ticket=++generation, request=new AbortController(); controller=request; busy=true;
        clearResults(); status.textContent='Checking private document knowledge…'; controls();
        const timer=setTimeout(()=>request.abort(),waitMs);
        try {
            const data=await job(request.signal);
            if (!active || ticket!==generation) return;
            if (data.listing) renderList(data.listing);
            if (data.results) renderResults(data);
            status.textContent=data.answer || data.message || (data.results.length ? `${data.results.length} unverified excerpt${data.results.length===1 ? "" : "s"}.`+
                (data.more_matches ? ' More matches exist; ask something more exact.' : '') : 'No matching excerpt. This does not prove absence from the original.');
        } catch(error) {
            if (ticket!==generation) return;
            clearResults();
            status.textContent=error.status===409 ? 'Private sources changed, expired or were cleared. Refresh and re-ingest the selected original.' :
                error.code==='local_model_unavailable' ? 'The local model is unavailable or did not complete within its configured deadline. Your question and keywords are preserved; no cloud fallback or answer was accepted.' :
                error.status===413 ? 'The document exceeds a processing or storage limit. Choose a smaller file.' :
                error.status===400 ? 'Check explicit consent, retention, keywords, selected documents and storage limits. Your query is preserved.' :
                'Encrypted document knowledge is unavailable. Existing vault data is preserved. Refresh and check your session before retrying.';
            if ([401,403].includes(error.status)) window.dispatchEvent(new Event('pagehide'));
        } finally {
            clearTimeout(timer);
            if (ticket===generation) { controller=null; busy=false; controls(); }
        }
    }
    refresh.addEventListener('click',()=>perform(async signal=>({listing:await Alfred.fetchJSON(base,{signal}),message:'Private knowledge list refreshed; sources and expiry checked.'})));
    uploadFile.addEventListener('change',()=>{uploadConsent.checked=false;});
    uploadForm.addEventListener('submit',event=>{
        event.preventDefault();
        if (!uploadForm.reportValidity() || !uploadConsent.checked) return;
        const data=new FormData(uploadForm);
        data.delete('csrfmiddlewaretoken');
        perform(async signal=>{
            const saved=await Alfred.fetchJSON(base+'upload/',{method:'POST',body:data,signal});
            if (saved.status==='reading') {
                uploadForm.reset();
                return {listing:await Alfred.fetchJSON(base,{signal}),message:'This PDF is a scan. It is being read on this PC in the background; press Refresh to see when it is stored.'};
            }
            if (!saved.stored) return {message:'No copy stored: no readable text was found, even with local OCR.'};
            uploadForm.reset();
            return {listing:await Alfred.fetchJSON(base,{signal}),message:'Original and searchable extraction stored encrypted. Explicitly select the private document below.'};
        });
    });
    consent.addEventListener('change',controls);
    [query,question].forEach(input=>input.addEventListener('input',()=>{clearResults();status.textContent='';}));
    contextMode.addEventListener('change',()=>{clearResults();status.textContent='';});
    ingest.addEventListener('click',()=>{
        const selected=getSelected();
        if (!selected || !consent.checked || !days.reportValidity()) return;
        const payload={kind:selected.kind,document_id:selected.document_id,catalog_token:selected.catalog_token,consent:true,days:Number(days.value)};
        perform(async signal=>{
            const saved=await Alfred.fetchJSON(base,{method:'POST',body:JSON.stringify(payload),signal});
            if (!saved.stored) return {message:'No copy stored: the original text is unavailable, unsupported or exceeds extraction limits.'};
            return {listing:await Alfred.fetchJSON(base,{signal}),message:'Encrypted copy stored. Explicitly select it below to search. It remains unverified extraction.'};
        });
    });
    form.addEventListener('submit',event=>{
        event.preventDefault();
        const ids=[...listing.querySelectorAll('input:checked')].map(input=>input.value);
        perform(signal=>Alfred.fetchJSON(base+'search/',{method:'POST',body:JSON.stringify({ids,query:query.value}),signal}));
    });
    ask.addEventListener('click',()=>{
        const ids=[...listing.querySelectorAll('input:checked')].map(input=>input.value);
        if (!ids.length && contextMode.value!=='keywords') { status.textContent='Select the documents to read in full, or use keywords to search all copies.'; return; }
        if (!question.reportValidity()) return;
        const body={ids,question:question.value,context_mode:contextMode.value};
        if (contextMode.value==='keywords' && query.value.trim()) body.keywords=query.value;
        perform(signal=>Alfred.fetchJSON(base+'question/',{method:'POST',
            body:JSON.stringify(body),signal}));
    });
    function selectionChanged() {
        generation++; controller?.abort(); controller=null; busy=false; consent.checked=false;
        clearResults(); status.textContent='';
        listing.querySelectorAll('input:checked').forEach(input=>{input.checked=false;}); controls();
    }
    window.addEventListener('pagehide',()=>{
        active=false; selectionChanged(); listing.replaceChildren(); query.value=''; limits.textContent='';
        question.value='';
        contextMode.value='keywords';
        uploadForm.reset();
    });
    window.addEventListener('pageshow',event=>{if(event.persisted){active=true;controls();}});
    document.addEventListener('visibilitychange',()=>{if(document.hidden) selectionChanged();});
    controls();
    return {selectionChanged};
}
