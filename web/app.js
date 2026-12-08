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

function updatePendingQuery(question) {
    const pending = get("pending-query");
    const terms = get("query-terms");
    const words = question.match(/\S+/g) || [];
    pending.hidden = !words.length;
    let i = 0;
    while (i < words.length && terms.children[i]?.textContent === words[i]) i++;
    while (terms.children.length > i) terms.lastElementChild.remove();
    for (const word of words.slice(i)) terms.append(element("span", word));
}

function renderRanking(passages, metric) {
    get("pending-query").hidden = true;
    const body = get("scores");
    const nodes = new Map([...body.rows].map(tr => [tr.dataset.id, tr]));
    const previous = new Map([...nodes].map(([id, tr]) => [id, tr.getBoundingClientRect().top]));
    const ordered = [...passages].sort((a, b) => {
        const left = a[metric] ?? -Infinity, right = b[metric] ?? -Infinity;
        return left === right ? 0 : right - left;
    });
    const cosineStage = metric === "cosine_similarity";
    const rows = ordered.map((passage, index) => {
        let tr = nodes.get(passage.passage_id);
        if (!tr) {
            tr = element("tr");
            tr.dataset.id = passage.passage_id;
            for (let i = 0; i < 6; i++) tr.insertCell();
            const copy = passage.source_occurrence > 1 ? ", OCR copy " + passage.source_occurrence : "";
            tr.cells[1].append(element("span", passage.excerpt, "excerpt"),
                element("span", passageName(passage) + copy, "source"));
        }
        tr.cells[0].textContent = index + 1;
        const scores = [passage.cosine_similarity, cosineStage ? null : passage.bm25_score,
            cosineStage || metric === "bm25_score" ? null : passage.fusion_score, metric === "rerank_score" ? passage.rerank_score : null];
        scores.forEach((score, i) => {
            const cell = tr.cells[i + 2];
            cell.textContent = score == null ? "—" : number(score);
            cell.classList.toggle("pending", score == null);
        });
        return tr;
    });
    // Measure before and after moving the same rows. A new score may arrive mid-animation.
    for (const tr of rows) for (const animation of tr.getAnimations()) animation.cancel();
    body.replaceChildren(...rows);
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
        const offsets = rows.map(tr => previous.has(tr.dataset.id) ?
            previous.get(tr.dataset.id) - tr.getBoundingClientRect().top : 0);
        rows.forEach((tr, i) => {
            if (Math.abs(offsets[i]) > 1) tr.animate([
                {transform: "translateY(" + offsets[i] + "px)", backgroundColor: "#e3e3e3"},
                {transform: "translateY(0)", backgroundColor: "white"}
            ], {duration: 420, easing: "cubic-bezier(.2,.75,.25,1)"});
        });
    }
    for (const th of body.closest("table").querySelectorAll("[data-metric]")) {
        th.setAttribute("aria-sort", th.dataset.metric === metric ? "descending" : "none");
    }
    const count = passages.filter(p => p.rerank_score != null).length;
    const label = {cosine_similarity:"Cosine similarity", bm25_score:"BM25", fusion_score:"Reciprocal rank fusion", rerank_score:"BGE"}[metric];
    get("ranking-stage").textContent = label + " · " + (metric === "rerank_score" ?
        count + " of " + passages.length + " passages scored" : passages.length + " passages");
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

function searchErrorCaption(error) {
    if (error instanceof TypeError) return "The browser could not reach the search server";
    return error.message.replace(/\.$/, "").replace(/\. +/g, " · ");
}

async function readJson(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.error || "Search server returned HTTP " + response.status);
    }
    return response.json();
}

const questionInput = get("question");
const button = form.querySelector("button");
const progress = get("progress");
let currentRevision = 0;
let lastInput = "";
let previewTimer;
let burstStart = 0;
let pendingPreview;
let previewRunning = false;
let mapPromise;
let indexMap;
let overviewPromise;
function showIndexOverview() {
    // Pages can draw this unselected archive sample while an idle Modal worker starts.
    if (!location.hostname.endsWith(".github.io") || new URLSearchParams(location.search).has("api")) return;
    overviewPromise ??= readJson("assets/cluster-overview.json").catch(() => null);
    overviewPromise.then(map => {
        if (map && !indexMap && progress.open) drawMap(map, null);
    });
}
let answerTimer;
let wantsAnswer = false;
let readyPreview;
let activeAnswer;
// Wait for a 750 ms pause before requesting an answer to the latest edit.
const answerPauseMs = 750;

function loadMap() {
    // Share one map request across edits to the question.
    if (!mapPromise) mapPromise = Promise.resolve().then(() => readJson(window.patrolApiBase() + "/api/index-map")).then(map => {
        if (map.coverage) {
            get("coverage-pages").textContent = map.coverage.pages.toLocaleString("en-US");
            get("coverage-boats").textContent = map.coverage.boats.toLocaleString("en-US");
        }
        indexMap = map;
        return map;
    }).catch(error => {
        // Clear the failed request so a later edit can retry.
        mapPromise = undefined;
        throw error;
    });
    return mapPromise;
}

function cancelPendingAnswer() {
    clearTimeout(answerTimer);
    wantsAnswer = false;
    // Discard the ranked passages from the previous question.
    readyPreview = undefined;
    if (activeAnswer) {
        const old = activeAnswer;
        activeAnswer = undefined;
        // Cancel after promotion is acknowledged, even if the edit beat the POST response.
        old.started.then(() => fetch(old.url, {method:"DELETE"})).catch(() => {});
    }
}

async function answerWhenReady() {
    // Start generation only for a finished preview of the current input.
    if (!wantsAnswer || activeAnswer || !readyPreview || readyPreview.revision !== currentRevision) return;
    const {id, revision, rendered} = readyPreview;
    const api = window.patrolApiBase();
    const url = api + "/api/answer/" + encodeURIComponent(id);
    // Reuse the preview job ID so the server can answer from the same passages.
    activeAnswer = {url, started:readJson(url, {method:"POST"})};
    button.disabled = true;
    try {
        await activeAnswer.started;
        await rendered;
        while (revision === currentRevision) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(id));
            // A user can edit the question while a poll is in flight.
            if (revision !== currentRevision) return;
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "waiting") get("step").textContent = "Waiting for qwen2.5-7B";
            if (job.stage === "answering") get("step").textContent = "qwen2.5-7B reading documents and generating answer...";
            if (job.stage === "done") {
                const citations = job.citations.map(c => "[" + c.number + "] " + c.pdf + ", page " + c.page +
                    (c.source_occurrence > 1 ? ", OCR copy " + c.source_occurrence : ""));
                get("answer").textContent = [job.answer, ...citations].join("\n");
                get("response").hidden = false;
                get("step").textContent = "Search complete";
                progress.open = false;
                return;
            }
            await delay(350);
        }
    } catch (error) {
        if (revision === currentRevision) get("step").textContent = searchErrorCaption(error);
    } finally {
        // Only the current answer can release the state for this question.
        if (revision === currentRevision) {
            activeAnswer = undefined;
            readyPreview = undefined;
            wantsAnswer = false;
            button.disabled = false;
        }
    }
}

function requestAnswer() {
    clearTimeout(answerTimer);
    // Remember the answer request even if retrieval is still running.
    wantsAnswer = true;
    answerWhenReady();
}

function resetSearch(question) {
    cancelPendingAnswer();
    // Give the new text a revision so older responses can be identified.
    currentRevision++;
    clearTimeout(previewTimer);
    // Discard any preview that was queued for the previous text.
    pendingPreview = undefined;
    button.disabled = false;
    progress.hidden = !question;
    progress.open = Boolean(question);
    get("response").hidden = true;
    get("scores").replaceChildren();
    updatePendingQuery(question);
    get("ranking-stage").textContent = "";
    get("results").hidden = true;
    get("cluster-scores").hidden = true;
    get("cluster-scores").textContent = "";
    // An edited question must never inherit the previous question's highlighted centers.
    if (question && indexMap) drawMap(indexMap, null);
    else {
        get("map").replaceChildren();
        if (question) showIndexOverview();
    }
    if (question) return currentRevision;
    for (const id of ["step", "map", "answer", "documents"])
        get(id).replaceChildren();
    return currentRevision;
}

async function runQuery(question, revision) {
    // An earlier search can finish after an edit. Only the current revision can update the results.
    const current = () => revision === currentRevision;
    let finishRendering;
    const rendered = new Promise(resolve => { finishRendering = resolve; });
    try {
        const api = window.patrolApiBase();
        if (current()) get("step").textContent = "Waiting for the search server to respond";
        let queryXY;
        let selection;
        let lastMapState;
        function paintClusters() {
            if (!current() || !indexMap) return;
            const selected = selection?.selected || [];
            const key = JSON.stringify([queryXY, selected, selection?.confirmed]);
            if (key === lastMapState) return;
            lastMapState = key;
            drawMap(indexMap, queryXY, selected, selection?.neighbors);
            if (!selection) return;
            const scores = new Map(selection.neighbors.map(row => [row.cluster_id, row.cosine_similarity]));
            const label = selection.confirmed ? "Searched" : "Nearest";
            get("cluster-scores").textContent = label + " by cosine similarity · " +
                selected.map(id => "Cluster " + id + " (" + number(scores.get(id)) + ")").join(" · ");
            get("cluster-scores").hidden = false;
        }
        // Poll as soon as the worker acknowledges the question, even if the map is still in transit.
        loadMap().then(paintClusters, () => {});
        const submission = await readJson(api + "/api/preview", {
            method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({question})
        });
        let receivedTrace = false;
        let lastScoredCount = -1;
        for (;;) {
            // Poll by job ID to get the backend's latest search stage and scores.
            const job = await readJson(api + "/api/search/" + encodeURIComponent(submission.id));
            if (!current()) {
                // Finish polling the old preview before sending the latest edit to the single worker.
                if (!["queued", "encoding", "searching", "reranking"].includes(job.stage)) return;
                await delay(180);
                continue;
            }
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "ready" && revision === currentRevision) {
                // Save the ranked job so a typing pause or form submission can request generation.
                readyPreview = {id:submission.id, revision, rendered};
                answerWhenReady();
            }
            if (job.stage === "queued" && revision === currentRevision) get("step").textContent = "Your question is waiting for the search server";
            if (job.stage === "encoding") get("step").textContent = "google/embeddinggemma-2 is turning your question into a vector";
            if (job.query_xy) queryXY = job.query_xy;
            if (job.cluster_selection) selection = job.cluster_selection;
            else if (job.trace) {
                // Older servers expose the confirmed cluster IDs only in the completed trace.
                selection = {neighbors:job.trace.clusters, confirmed:true,
                    selected:job.trace.clusters.filter(row => row.probed).map(row => row.cluster_id)};
            }
            paintClusters();
            if (job.stage === "searching") {
                get("step").textContent = !selection ? "Comparing your question with the cluster centers" :
                    selection.confirmed ? "Comparing passages across the archive" : "Scoring passages in the nearest clusters";
            }
            if (job.trace && !receivedTrace) {
                receivedTrace = true;
                if (job.stage !== "ready") renderDocuments(job.trace.documents);
                get("step").textContent = "BAAI/bge-reranker-base is comparing each passage with your question";
            }
            const ranking = job.trace?.ranking;
            if (ranking && lastScoredCount < 0) {
                renderRanking(ranking, "cosine_similarity");
                await delay(450);
                if (!current()) continue;
                if (ranking.some(p => p.fusion_score != null)) {
                    if (ranking.some(p => p.bm25_score != null)) {
                        renderRanking(ranking, "bm25_score");
                        await delay(450);
                        if (!current()) continue;
                    }
                    renderRanking(ranking, "fusion_score");
                    await delay(450);
                    if (!current()) continue;
                }
                lastScoredCount = 0;
            }
            if (ranking && job.trace.scored_count > lastScoredCount) {
                renderRanking(ranking, "rerank_score");
                lastScoredCount = job.trace.scored_count;
            }
            if (job.stage === "ready") {
                // A delayed map may still finish and paint this revision independently.
                if (!current()) return;
                renderDocuments(job.trace.documents, true);
                get("step").textContent = "The passages are in rank order";
                return;
            }
            await delay(180);
        }
    } catch (error) {
        if (revision === currentRevision) {
            get("pending-query").hidden = true;
            get("step").textContent = searchErrorCaption(error);
        }
    } finally {
        finishRendering();
    }
}

async function pumpPreview() {
    // Allow only one preview request at a time from this browser.
    if (previewRunning) return;
    previewRunning = true;
    try {
        while (pendingPreview) {
            const {question, revision} = pendingPreview;
            // An edit during this request can replace the next pending preview.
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
        // After text composition finishes, restart the answer timer even if the text matches.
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
    // Wait for the user to finish composing a character before scheduling generation.
    if (!event?.isComposing) answerTimer = setTimeout(requestAnswer, answerPauseMs);
    get("step").textContent = previewRunning ? "Waiting for the previous search" : "Connecting to the search server";
    if (firstEdit) {
        // Put the preview in view while keeping the caret in the field.
        if (form.getBoundingClientRect().top > (window.visualViewport?.height || innerHeight) / 3)
            form.scrollIntoView({block:"start"});
        loadMap().then(map => {
            if (progress.open && !get("map").hasChildNodes()) drawMap(map, null);
        }).catch(() => {}); // runQuery reports connection errors in the panel.
    }
    // While typing continues, cap the wait so a preview can start before the reader finishes.
    if (!burstStart) burstStart = performance.now();
    // Start the first preview immediately and limit the delay across consecutive edits.
    const wait = firstEdit ? 0 : Math.min(180, Math.max(0, 500 - (performance.now() - burstStart)));
    previewTimer = setTimeout(() => {
        burstStart = 0;
        pendingPreview = {question, revision};
        pumpPreview();
    }, wait);
}

questionInput.addEventListener("keydown", event => {
    // Complete the suggested question only for an unmodified Tab in an empty field.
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
// Pause automatic generation while the reader composes text.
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
    editQuestion();
    // An explicit search can request generation before the typing timer fires.
    requestAnswer();
    if (!readyPreview && !previewRunning && !pendingPreview) {
        get("scores").replaceChildren();
        get("ranking-stage").textContent = "";
        updatePendingQuery(question);
        // Replace the delayed preview with an immediate request for this revision.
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
