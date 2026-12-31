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
    let active=true, busy=false, generation=0, controller=null, expiryTimer=null, waitMs=30000, listed=false;
    function clearResults() { clearTimeout(expiryTimer); expiryTimer=null; results.replaceChildren(); }
    function node(tag, text, className='') {
        const element=document.createElement(tag); element.textContent=text; element.className=className; return element;
    }
    const size=bytes=>bytes>=1048576 ? `${Math.round(bytes/104857.6)/10} MB` : `${Math.round(bytes/1024)} KB`;
    const when=value=>new Date(value).toLocaleString([],{dateStyle:'medium',timeStyle:'short'});
    function controls() {
        // The list also loads by itself: that must not lock the boxes someone is typing in.
        [query,question].forEach(box => { box.disabled=!active || busy===true; });
        [ingest,consent,days,refresh,ask,contextMode,...uploadForm.elements,...form.querySelectorAll('button'),...listing.querySelectorAll('input,button')]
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
        listed=true; listing.replaceChildren(); days.max=uploadDays.max=String(data.maximum_retention_days);
        days.value=String(Math.min(Number(days.value),data.maximum_retention_days));
        uploadDays.value=String(Math.min(Number(uploadDays.value),data.maximum_retention_days));
        // The local model may take up to the owner's configured timeout; wait a little longer than the server.
        waitMs=(Number(data.local_ai_timeout_seconds)||30)*1000+15000;
        limits.textContent=`Tick the files to search, or tick none to search them all. ALFRED keeps up to ${data.maximum_documents} files of up to ${size(data.maximum_upload_bytes)} each, for at most ${data.maximum_retention_days} days.`;
        data.documents.forEach(source => {
            const card=node('article','','surface-card');
            const label=node('label','','form-check-label'), check=document.createElement('input');
            check.type='checkbox'; check.value=source.id; check.className='form-check-input me-2'; check.checked=selected.has(source.id);
            check.addEventListener('change',()=>{
                if (listing.querySelectorAll('input:checked').length>data.maximum_selected) {
                    check.checked=false; status.textContent=`Tick at most ${data.maximum_selected} files.`;
                }
                clearResults();
            });
            label.append(check,document.createTextNode(source.document_name)); card.append(label);
            card.append(node('p',`Kept since ${when(source.created_at)}, until ${when(source.expires_at)}`,'small text-break'));
            original(card,source);
            const remove=node('button','Remove','btn btn-outline-danger ms-2'); remove.type='button';
            remove.setAttribute('aria-label',`Remove private copy of ${source.document_name}`);
            remove.addEventListener('click',()=>perform(async signal=>{
                await Alfred.fetchJSON(base+source.id+'/',{method:'DELETE',signal});
                return {listing:await Alfred.fetchJSON(base,{signal}), message:'Private copy removed. The original file and your records are unchanged.'};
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
        if (!data.documents.length && !(data.scans||[]).length) listing.append(node('p','No files here yet. Add one above.'));
    }
    function renderResults(data) {
        if (data.context_mode==='full_extraction') {
            results.append(node('p', data.context_complete ?
                'ALFRED read all the text of the files you ticked. Still check the answer against the file.' :
                'The files were too long to read in full, so there is no answer.', 'small'));
        }
        data.results.forEach(hit=>{
            const card=node('article','','surface-card'); card.append(node('h3',hit.document_name,'h6'));
            if (hit.match) card.append(node('p',`Found by ${hit.match}`,'small text-body-secondary mb-1'));
            const quote=node('p',hit.excerpt,'text-break'); quote.style.whiteSpace='pre-wrap'; card.append(quote);
            const about=node('details','','small text-break mb-2'); about.append(node('summary','About this copy'),
                node('p',`Characters ${hit.start} to ${hit.end} of the text. File fingerprint (SHA-256): ${hit.source_fingerprint}`,'mb-1'),
                node('p',`${hit.text_origin.replaceAll('_',' ')} · checked ${when(data.checked_at)} · kept until ${when(hit.expires_at)}`,'mb-1'));
            card.append(about);
            original(card,hit); results.append(card);
        });
        if (data.meaning===false) results.append(node('p','Some copies are still being read for search by meaning. Until then they are searched by whole words.','small'));
        results.append(node('p',data.limitation,'small'));
        if (data.results.length) {
            const remaining=Math.min(...data.results.map(hit=>Date.parse(hit.expires_at)))-Date.now();
            expiryTimer=setTimeout(()=>{clearResults();status.textContent='These results are too old. Press Refresh and search again.';},Math.max(0,Math.min(remaining,2147483647)));
        }
    }
    async function perform(job,listOnly=false) {
        if (!active || busy) return;
        const ticket=++generation, request=new AbortController(); controller=request; busy=listOnly ? 'list' : true;
        clearResults(); status.textContent='Searching your files…'; controls();
        const timer=setTimeout(()=>request.abort(),waitMs);
        try {
            const data=await job(request.signal);
            if (!active || ticket!==generation) return;
            if (data.listing) renderList(data.listing);
            if (data.results) renderResults(data);
            status.textContent=data.answer || data.message || (data.results.length ? `Found ${data.results.length} matching part${data.results.length===1 ? "" : "s"}. Check each one against its file.`+
                (data.more_matches ? ' More matches exist; ask something more exact.' : '') : 'Nothing matched. The file may still say it in other words.');
        } catch(error) {
            if (ticket!==generation) return;
            clearResults();
            status.textContent=error.status===409 ? 'These files changed, or were removed. Press Refresh and add the file again.' :
                error.code==='local_model_unavailable' ? 'The local AI did not answer in time. Your question is still here: try again, or look at App health.' :
                error.status===413 ? 'This file is too big. Choose a smaller one.' :
                error.status===400 ? 'Something is missing: check the box, the number of days, your search words and the ticked files.' :
                'This is not available right now. Your files are safe. Reload the page and try again.';
            if ([401,403].includes(error.status)) window.dispatchEvent(new Event('pagehide'));
        } finally {
            clearTimeout(timer);
            if (ticket===generation) { controller=null; busy=false; controls(); }
        }
    }
    const readList=()=>perform(async signal=>({listing:await Alfred.fetchJSON(base,{signal}),message:'The list is up to date.'}),true);
    refresh.addEventListener('click',readList);
    // Read once the person opens this part: it shows the files already kept and how long this PC's model may take to answer.
    new IntersectionObserver(entries=>{if(!listed && entries.at(-1).isIntersecting) readList();}).observe(form);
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
                return {listing:await Alfred.fetchJSON(base,{signal}),message:'This PDF is a scan. It is being read on this PC in the background. Press Refresh to see when it is ready.'};
            }
            if (!saved.stored) return {message:'Not added: ALFRED found no readable text in it.'};
            uploadForm.reset();
            return {listing:await Alfred.fetchJSON(base,{signal}),message:`File added, stored encrypted. ${saved.same_name_since
                ? `You already had a file with this name, from ${when(saved.same_name_since)}, and ALFRED searches both. If the new one replaces it, remove the older one below.`
                : 'Tick it below to search only this one.'}`};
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
            if (!saved.stored) return {message:'Not added: ALFRED could not read its text, or it is too long.'};
            return {listing:await Alfred.fetchJSON(base,{signal}),message:'Copy added, stored encrypted. Tick it below to search only this one.'};
        });
    });
    form.addEventListener('submit',event=>{
        event.preventDefault();
        const ids=[...listing.querySelectorAll('input:checked')].map(input=>input.value);
        perform(signal=>Alfred.fetchJSON(base+'search/',{method:'POST',body:JSON.stringify({ids,query:query.value}),signal}));
    });
    ask.addEventListener('click',()=>{
        const ids=[...listing.querySelectorAll('input:checked')].map(input=>input.value);
        if (!ids.length && contextMode.value!=='keywords') { status.textContent='Tick the files to read in full first.'; return; }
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
        active=false; listed=false; selectionChanged(); listing.replaceChildren(); query.value=''; limits.textContent='';
        question.value='';
        contextMode.value='keywords';
        uploadForm.reset();
    });
    window.addEventListener('pageshow',event=>{if(event.persisted){active=true;controls();}});
    document.addEventListener('visibilitychange',()=>{if(document.hidden && !busy) selectionChanged();});  // an upload or a long question goes on
    controls();
    return {selectionChanged};
}
