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
    return row.pdf_filename + " · p. " + row.page_number + " · passage " + (row.position_on_page + 1);
}

function drawMap(map, query, searched = []) {
    const svg = get("map");
    const points = [...map.centers, ...map.members].map(row => row.xy);
    if (query) points.push(query);
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    const xmin = Math.min(...xs), xmax = Math.max(...xs);
    const ymin = Math.min(...ys), ymax = Math.max(...ys);
    const scale = Math.min(348 / (xmax - xmin || 1), 204 / (ymax - ymin || 1));
    const x = p => 210 + (p[0] - (xmin + xmax) / 2) * scale;
    const y = p => 130 - (p[1] - (ymin + ymax) / 2) * scale;
    const centers = new Map(map.centers.map(row => [row.cluster_id, row.xy]));
    const selected = new Set(searched);
    const nodes = [];
    const line = (a, b, cls) => svgNode("line", {x1:x(a), y1:y(a), x2:x(b), y2:y(b), class:cls});
    for (const row of map.members) {
        if (selected.has(row.cluster_id)) nodes.push(line(centers.get(row.cluster_id), row.xy, "link"));
    }
    if (query) {
        for (const id of searched) nodes.push(line(query, centers.get(id), "probe"));
    }
    for (const row of map.members) {
        const cls = selected.has(row.cluster_id) ? "member scanned" : "member";
        nodes.push(svgNode("circle", {cx:x(row.xy), cy:y(row.xy), r:4, class:cls}, passageName(row)));
    }
    for (const row of map.centers) {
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

function renderScores(rows, trace) {
    const body = get("scores");
    for (const row of rows) {
        const tr = element("tr", undefined, row.probed ? "scanned" : "");
        const values = [
            row.pdf_filename.replace(/^SS-\d+_/, "").replace(/\.pdf$/, "") + " · p. " + row.page_number + " ¶" + (row.position_on_page + 1),
            row.cluster_id, number(row.dot_product), number(trace.query_norm), number(row.vector_norm), number(row.cosine_similarity)
        ];
        values.forEach(value => tr.append(element("td", value)));
        body.append(tr);
    }
}

function renderDocuments(documents, reranked = false) {
    get("results").hidden = false;
    get("documents").replaceChildren(...documents.map((row, index) => {
        const item = element("li");
        item.append(element("strong", row.boat_name + " · " + row.pdf_filename + " · p. " + row.page_number),
            element("span", number(row.cosine_similarity) + " cosine", "doc-score"));
        if (reranked) item.append(element("span",
            "cosine #" + row.cosine_rank + " → BGE #" + (index + 1) + " · BGE score " + number(row.rerank_score), "doc-score"));
        const details = element("details");
        details.append(element("summary", "Full text"), element("div", row.original_ocr_text, "ocr"));
        item.append(details);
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
        if (map) drawMap(map, query, lists.slice(0, count).map(row => row.cluster_id));
        renderScores(trace.comparisons.slice(previous, end), trace);
        previous = end;
        get("cluster-summary").textContent = "Nearest center: " + trace.clusters[0].cluster_id +
            ". Showing " + count + " of " + lists.length + " searched lists.";
        get("cosine-summary").textContent = "Showing " + end + " of " + trace.indexed_count + " passage scores.";
        await delay(frameDelay);
    }
    if (!current()) return;
    get("cluster-summary").textContent = "IVFFlat searched " + lists.length + " of " + trace.clusters.length +
        " lists and compared " + trace.candidates.length + " passages. Nearest center: " + trace.clusters[0].cluster_id + ". The map projects 768 dimensions into two.";
    if (map && map.members.length < trace.indexed_count)
        get("cluster-summary").textContent += " The map shows " + map.members.length + " sampled passages.";
    get("cosine-summary").textContent += " Shading marks passages from searched lists.";
}

function renderCalculation(question, trace) {
    const top = trace.comparisons[0];
    get("formula").textContent = "“" + question + "” · " + formula + (top ? ". " + passageName(top) + ": " +
        number(top.dot_product) + " ÷ (" + number(trace.query_norm) + " × " +
        number(top.vector_norm) + ") ≈ " + number(top.cosine_similarity) : "");
}

const questionInput = get("question");
const button = form.querySelector("button");
const progress = get("progress");
const formula = get("formula").textContent;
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
    if (!mapPromise) mapPromise = Promise.resolve().then(() => readJson(window.patrolApiBase() + "/api/index-map")).catch(error => {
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
        get("step").textContent = "Qwen 7B is reading the retrieved passages…";
        while (revision === currentRevision) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(id));
            if (revision !== currentRevision) return;
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "done") {
                const citations = job.citations.map(c => "[" + c.number + "] " + c.pdf + ", page " + c.page);
                get("answer").textContent = [job.answer, ...citations].join("\n");
                get("response").hidden = false;
                get("step").textContent = "Search complete.";
                progress.open = false;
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
    get("formula").textContent = formula;
    for (const id of ["step", "map", "scores", "cluster-summary", "cosine-summary", "answer", "documents"])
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
            get("cluster-summary").textContent = "Each dot is a passage. Diamonds mark the cluster centers. The map projects 768 dimensions into two.";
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
            if (job.stage === "encoding") get("step").textContent = "Encoding the question with EmbeddingGemma 2…";
            if (job.stage === "searching") {
                get("step").textContent = "Searching IVFFlat lists and scoring cosine similarity in parallel…";
                if (get("results").hidden) drawMap(map, job.query_xy);
            }
            if (job.trace && !displayed) {
                renderCalculation(question, job.trace);
                await showTrace(job.trace, map, job.query_xy, current, 120);
                if (!current()) return;
                const original = [...job.trace.documents].sort((a,b) => (a.cosine_rank || 0) - (b.cosine_rank || 0));
                renderDocuments(original);
                get("step").textContent = "Reranking the five pages with BGE…";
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

questionInput.addEventListener("focus", () => {
    loadMap().catch(() => {}); // runQuery reports failures when the reader enters a question.
}, {once:true});
questionInput.addEventListener("compositionstart", () => clearTimeout(answerTimer));
questionInput.addEventListener("input", editQuestion);
questionInput.addEventListener("compositionend", editQuestion);
window.addEventListener("pageshow", () => { if (questionInput.value) editQuestion(); });
form.addEventListener("submit", event => {
    event.preventDefault();
    const question = questionInput.value.trim();
    if (!question || button.disabled) return;
    editQuestion();
    requestAnswer();
    if (!readyPreview && !previewRunning && !pendingPreview) {
        clearTimeout(previewTimer);
        pendingPreview = {question, revision:currentRevision};
        pumpPreview();
    }
});
