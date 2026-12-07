const get = id => document.getElementById(id);
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const number = value => value.toFixed(4);
const form = get("search");

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function svgNode(name, attrs, label) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (label) {
        const title = document.createElementNS(node.namespaceURI, "title");
        title.textContent = label;
        node.append(title);
    }
    return node;
}

function passageName(row) {
    const boat = row.boat_name || row.pdf_filename.replace(/^SS-\d+_/, "").replace(/\.pdf$/i, "");
    const part = row.report_part && row.report_part !== "1" ? ", part " + row.report_part : "";
    return boat + part + ", section " + (row.position_on_page + 1) + ", page " + row.page_number;
}

function drawMap(map, query, searched = [], nearest = []) {
    const svg = get("map");
    let centersToDraw = map.centers;
    let membersToDraw = map.members;
    if (map.centers.length > 16) {
        const overview = map.centers.filter((row, i) => i % Math.ceil(map.centers.length / 12) === 0);
        const context = nearest.length ? nearest.slice(0, 12) : overview;
        const visible = new Set([...searched, ...context.map(row => row.cluster_id)]);
        centersToDraw = map.centers.filter(row => visible.has(row.cluster_id));
        membersToDraw = map.members.filter(row => visible.has(row.cluster_id));
    }
    const points = [...centersToDraw, ...membersToDraw].map(row => row.xy);
    if (query) points.push(query);
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    const xmin = Math.min(...xs), xmax = Math.max(...xs);
    const ymin = Math.min(...ys), ymax = Math.max(...ys);
    const scale = Math.min(348 / (xmax - xmin || 1), 204 / (ymax - ymin || 1));
    const x = p => 210 + (p[0] - (xmin + xmax) / 2) * scale;
    const y = p => 130 - (p[1] - (ymin + ymax) / 2) * scale;
    const centers = new Map(centersToDraw.map(row => [row.cluster_id, row.xy]));
    const selected = new Set(searched);
    const nodes = [];
    const line = (a, b, cls) => svgNode("line", {x1:x(a), y1:y(a), x2:x(b), y2:y(b), class:cls});
    for (const row of membersToDraw) {
        if (selected.has(row.cluster_id)) nodes.push(line(centers.get(row.cluster_id), row.xy, "link"));
    }
    if (query) {
        for (const id of searched) nodes.push(line(query, centers.get(id), "probe"));
    }
    for (const row of membersToDraw) {
        const cls = selected.has(row.cluster_id) ? "member scanned" : "member";
        nodes.push(svgNode("circle", {cx:x(row.xy), cy:y(row.xy), r:4, class:cls}, passageName(row)));
    }
    for (const row of centersToDraw) {
        const cx = x(row.xy), cy = y(row.xy), id = row.cluster_id;
        nodes.push(svgNode("path", {
            d:`M${cx} ${cy-6}l6 6 -6 6 -6 -6z`, class:selected.has(id) ? "centroid active" : "centroid"
        }, "Cluster " + id));
        const label = svgNode("text", {x:cx+8, y:cy-6});
        label.textContent = id;
        nodes.push(label);
    }
    if (query) {
        const cx = x(query), cy = y(query);
        nodes.push(svgNode("path", {d:`M${cx-6} ${cy}h12 M${cx} ${cy-6}v12`, class:"query"}, "Query"));
    }
    svg.replaceChildren(...nodes);
}

function renderScores(rows) {
    const body = get("scores");
    for (const row of rows) {
        const tr = element("tr", undefined, row.probed ? "scanned" : "");
        tr.append(element("td", passageName(row)), element("td", number(row.cosine_similarity)));
        body.append(tr);
    }
}

function renderDocuments(documents, reranked = false) {
    get("results").hidden = false;
    get("documents").replaceChildren(...documents.map((row, index) => {
        const item = element("li");
        const details = element("details");
        const part = row.report_part && row.report_part !== "1" ? ", part " + row.report_part : "";
        const copy = row.source_occurrence > 1 ? ", OCR copy " + row.source_occurrence : "";
        details.append(element("summary", row.boat_name + part + ", page " + row.page_number + copy), element("div", row.original_ocr_text, "ocr"));
        const metrics = element("ul");
        const cosineRank = reranked ? row.cosine_rank : index + 1;
        metrics.append(element("li", "Cosine similarity " + number(row.cosine_similarity) + " (rank " + cosineRank + ")"));
        if (reranked) metrics.append(element("li", "BGE score " + number(row.rerank_score) + " (rank " + (index + 1) + ")"));
        item.append(details, metrics);
        return item;
    }));
}

async function readJson(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.error || "Search server returned HTTP " + response.status);
    }
    return response.json();
}

async function showTrace(trace, map, query, current, frameDelay) {
    // Both scans have finished in PostgreSQL. Reveal their real results side by side.
    const lists = trace.clusters.filter(row => row.probed);
    const frames = Math.min(6, Math.max(lists.length, 3));
    let previous = 0;
    get("scores").replaceChildren();
    for (let frame = 1; frame <= frames; frame++) {
        if (!current()) return;
        const count = Math.ceil(lists.length * frame / frames);
        const end = Math.ceil(trace.comparisons.length * frame / frames);
        if (map) drawMap(map, query, lists.slice(0, count).map(row => row.cluster_id), trace.clusters);
        renderScores(trace.comparisons.slice(previous, end));
        previous = end;
        await delay(frameDelay);
    }
}

const questionInput = get("question");
const button = form.querySelector("button");
const progress = get("progress");
let currentRevision = 0;
let previewSession = 0;
let lastInput = "";
let previewTimer;
let burstStart = 0;
let pendingPreview;
let previewRunning = false;
let mapPromise;
let answerTimer;
let wantsAnswer = false;
let readyPreview;
let activeAnswer;
const answerPauseMs = 750;

function loadMap() {
    if (!mapPromise) mapPromise = Promise.resolve().then(() => readJson(window.patrolApiBase() + "/api/index-map")).then(map => {
        if (map.coverage) {
            get("coverage-pages").textContent = map.coverage.pages.toLocaleString("en-US");
            get("coverage-boats").textContent = map.coverage.boats.toLocaleString("en-US");
        }
        return map;
    }).catch(error => {
        mapPromise = undefined;
        throw error;
    });
    return mapPromise;
}

function cancelPendingAnswer() {
    clearTimeout(answerTimer);
    wantsAnswer = false;
    readyPreview = undefined;
    if (activeAnswer) {
        const old = activeAnswer;
        activeAnswer = undefined;
        // Cancel after promotion is acknowledged, even if the edit beat the POST response.
        old.started.then(() => fetch(old.url, {method:"DELETE"})).catch(() => {});
    }
}

async function answerWhenReady() {
    if (!wantsAnswer || activeAnswer || !readyPreview || readyPreview.revision !== currentRevision) return;
    const {id, revision, rendered} = readyPreview;
    const api = window.patrolApiBase();
    const url = api + "/api/answer/" + encodeURIComponent(id);
    activeAnswer = {url, started:readJson(url, {method:"POST"})};
    button.disabled = true;
    try {
        await activeAnswer.started;
        await rendered;
        if (revision !== currentRevision) return;
        while (revision === currentRevision) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(id));
            if (revision !== currentRevision) return;
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "waiting") get("step").textContent = "Waiting for Qwen2.5-7B-Instruct. Your ranked pages are below.";
            if (job.stage === "answering") get("step").textContent = "Qwen2.5-7B-Instruct is reading the retrieved pages…";
            if (job.stage === "done") {
                const citations = job.citations.map(c => "[" + c.number + "] " + c.pdf + ", page " + c.page +
                    (c.source_occurrence > 1 ? ", OCR copy " + c.source_occurrence : ""));
                get("answer").textContent = [job.answer, ...citations].join("\n");
                get("response").hidden = false;
                get("step").textContent = "Search complete.";
                progress.open = false;
                activeAnswer = undefined;
                readyPreview = undefined;
                wantsAnswer = false;
                button.disabled = false;
                return;
            }
            await delay(350);
        }
    } catch (error) {
        if (revision === currentRevision) {
            activeAnswer = undefined;
            readyPreview = undefined;
            wantsAnswer = false;
            button.disabled = false;
            get("step").textContent = error.message;
        }
    }
}

function requestAnswer() {
    clearTimeout(answerTimer);
    wantsAnswer = true;
    answerWhenReady();
}

function resetSearch(question) {
    cancelPendingAnswer();
    currentRevision++;
    clearTimeout(previewTimer);
    pendingPreview = undefined;
    button.disabled = false;
    progress.hidden = !question;
    progress.open = Boolean(question);
    get("response").hidden = true;
    if (question) return currentRevision;
    previewSession++;
    get("results").hidden = true;
    for (const id of ["step", "map", "scores", "answer", "documents"])
        get(id).replaceChildren();
    return currentRevision;
}

async function runQuery(question, revision) {
    const session = previewSession;
    const current = () => session === previewSession;
    let finishRendering;
    const rendered = new Promise(resolve => { finishRendering = resolve; });
    try {
        const api = window.patrolApiBase();
        const [map, submission] = await Promise.all([
            loadMap(),
            readJson(api + "/api/preview", {
                method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({question})
            })
        ]);
        if (current() && get("results").hidden) {
            drawMap(map, null);
        }
        let displayed = false;
        for (;;) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(submission.id));
            if (!current()) return;
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "ready" && revision === currentRevision) {
                readyPreview = {id:submission.id, revision, rendered};
                answerWhenReady();
            }
            if (job.stage === "queued" && revision === currentRevision) get("step").textContent = "Waiting for the search server…";
            if (job.stage === "encoding") get("step").textContent = "Encoding the question with google/embeddinggemma-2…";
            if (job.stage === "searching") {
                get("step").textContent = "Searching IVFFlat lists and scoring cosine similarity in parallel…";
                if (get("results").hidden) drawMap(map, job.query_xy);
            }
            if (job.trace && !displayed) {
                await showTrace(job.trace, map, job.query_xy, current, 120);
                if (!current()) return;
                const original = [...job.trace.documents].sort((a,b) => (a.cosine_rank || 0) - (b.cosine_rank || 0));
                renderDocuments(original);
                get("step").textContent = "Reranking passages with BAAI/bge-reranker-base…";
                displayed = true;
                await delay(180);
            }
            if (!current()) return;
            if (job.stage === "ready") {
                renderDocuments(job.trace.documents, true);
                get("step").textContent = revision === currentRevision ? "Live scores and ranks updated." : "Updating scores…";
                return;
            }
            await delay(180);
        }
    } catch (error) {
        if (revision === currentRevision) get("step").textContent = error instanceof TypeError ? "Cannot reach the Docker search server." : error.message;
    } finally {
        finishRendering();
    }
}

async function pumpPreview() {
    if (previewRunning) return;
    previewRunning = true;
    try {
        while (pendingPreview) {
            const {question, revision} = pendingPreview;
            pendingPreview = undefined;
            await runQuery(question, revision);
        }
    } finally {
        previewRunning = false;
    }
}

function editQuestion(event) {
    const question = questionInput.value.trim();
    if (question === lastInput) {
        if (event?.type === "compositionend" && question && !wantsAnswer) {
            clearTimeout(answerTimer);
            answerTimer = setTimeout(requestAnswer, answerPauseMs);
        }
        return;
    }
    const firstEdit = !lastInput || !progress.open;
    const revision = resetSearch(question);
    lastInput = question;
    if (!question) {
        burstStart = 0;
        return;
    }
    if (!event?.isComposing) answerTimer = setTimeout(requestAnswer, answerPauseMs);
    get("step").textContent = "Updating scores…";
    if (firstEdit) {
        // Put the preview in view while keeping the caret in the field.
        if (form.getBoundingClientRect().top > (window.visualViewport?.height || innerHeight) / 3)
            form.scrollIntoView({block:"start"});
        loadMap().then(map => {
            if (progress.open && !get("map").hasChildNodes()) drawMap(map, null);
        }).catch(() => {}); // runQuery reports connection errors in the panel.
    }
    if (!burstStart) burstStart = performance.now();
    const wait = firstEdit ? 0 : Math.min(180, Math.max(0, 500 - (performance.now() - burstStart)));
    previewTimer = setTimeout(() => {
        burstStart = 0;
        pendingPreview = {question, revision};
        pumpPreview();
    }, wait);
}

questionInput.addEventListener("keydown", event => {
    if (event.key !== "Tab" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey ||
        event.isComposing || questionInput.value || !questionInput.placeholder) return;
    event.preventDefault();
    questionInput.value = questionInput.placeholder;
    questionInput.setSelectionRange(questionInput.value.length, questionInput.value.length);
    editQuestion();
});
questionInput.addEventListener("focus", () => {
    loadMap().catch(() => {}); // runQuery reports failures when the reader enters a question.
}, {once:true});
questionInput.addEventListener("compositionstart", () => clearTimeout(answerTimer));
questionInput.addEventListener("input", editQuestion);
questionInput.addEventListener("compositionend", editQuestion);
window.addEventListener("pageshow", () => { if (questionInput.value) editQuestion(); });
form.addEventListener("submit", event => {
    event.preventDefault();
    if (button.disabled) return;
    if (!questionInput.value.trim()) questionInput.value = questionInput.placeholder;
    const question = questionInput.value.trim();
    progress.hidden = false;
    progress.open = true;
    get("response").hidden = true;
    get("step").textContent = "Searching the patrol reports…";
    editQuestion();
    requestAnswer();
    if (!readyPreview && !previewRunning && !pendingPreview) {
        clearTimeout(previewTimer);
        pendingPreview = {question, revision:currentRevision};
        pumpPreview();
    }
});

get("timeline").addEventListener("click", event => {
    const choice = event.target.closest("button");
    if (!choice) return;
    questionInput.value = choice.textContent;
    get("timeline").open = false;
    questionInput.focus();
    editQuestion();
    form.requestSubmit();
});
