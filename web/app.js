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

function renderDocuments(documents) {
    get("results").hidden = false;
    get("documents").replaceChildren(...documents.map(row => {
        const item = element("li");
        item.append(element("strong", row.boat_name + " · " + row.pdf_filename + " · p. " + row.page_number),
            element("span", number(row.cosine_similarity) + " cosine", "doc-score"));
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

async function showTrace(trace, map, query) {
    // Both scans have finished in PostgreSQL. Reveal their real results side by side.
    const lists = trace.clusters.filter(row => row.probed);
    const frames = Math.min(6, Math.max(lists.length, 3));
    let previous = 0;
    get("scores").replaceChildren();
    for (let frame = 1; frame <= frames; frame++) {
        const count = Math.ceil(lists.length * frame / frames);
        const end = Math.ceil(trace.comparisons.length * frame / frames);
        if (map) drawMap(map, query, lists.slice(0, count).map(row => row.cluster_id));
        renderScores(trace.comparisons.slice(previous, end), trace);
        previous = end;
        get("cluster-summary").textContent = "Nearest center: " + trace.clusters[0].cluster_id +
            ". Showing " + count + " of " + lists.length + " searched lists.";
        get("cosine-summary").textContent = "Showing " + end + " of " + trace.indexed_count + " passage scores.";
        await delay(340);
    }
    get("cluster-summary").textContent = "IVFFlat searched " + lists.length + " of " + trace.clusters.length +
        " lists and compared " + trace.candidates.length + " passages. Nearest center: " + trace.clusters[0].cluster_id + ". The map projects 768 dimensions into two.";
    if (map && map.members.length < trace.indexed_count)
        get("cluster-summary").textContent += " The map shows " + map.members.length + " sampled passages.";
    get("cosine-summary").textContent += " Shading marks passages from searched lists.";
}

form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = get("question").value.trim();
    if (!question) return;
    const progress = get("progress"), button = form.querySelector("button");
    button.disabled = true;
    progress.hidden = false;
    progress.open = true;
    get("results").hidden = true;
    get("response").hidden = true;
    for (const id of ["map", "scores", "cluster-summary", "cosine-summary", "answer", "documents"]) get(id).replaceChildren();
    let lastStep = 0;
    async function step(message) {
        await delay(Math.max(0, 480 - (performance.now() - lastStep)));
        get("step").textContent = message;
        lastStep = performance.now();
    }
    get("step").textContent = "Sending your question…";
    lastStep = performance.now();
    try {
        const api = window.patrolApiBase();
        const [map, submission] = await Promise.all([
            readJson(api + "/api/index-map"),
            readJson(api + "/api/search", {
                method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({question})
            })
        ]);
        drawMap(map, null);
        get("cluster-summary").textContent = "Each dot is a passage. Diamonds mark the cluster centers. The map projects 768 dimensions into two.";
        let encoded = false, displayed = false;
        for (;;) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(submission.id));
            if (job.stage === "queued") {
                if (get("step").textContent !== "Waiting for the search engine…") await step("Waiting for the search engine…");
            } else if (!encoded && job.stage !== "error") {
                await step("Encoding the question with EmbeddingGemma 2…");
                encoded = true;
            }
            if (job.query_xy && !displayed && get("map").querySelector(".query") === null) {
                await step("Searching IVFFlat lists and scoring cosine similarity in parallel…");
                drawMap(map, job.query_xy);
            }
            if (job.trace && !displayed) {
                await showTrace(job.trace, map, job.query_xy);
                await step("Ranking the five pages by their closest passage…");
                renderDocuments(job.trace.documents);
                await step("Qwen 7B is reading the retrieved passages…");
                displayed = true;
            }
            if (job.stage === "error") throw new Error(job.error);
            if (job.stage === "done") {
                const citations = job.citations.map(c => "[" + c.number + "] " + c.pdf + ", page " + c.page);
                get("answer").textContent = [job.answer, ...citations].join("\n");
                get("response").hidden = false;
                get("step").textContent = "Search complete.";
                progress.open = false;
                break;
            }
            await delay(360);
        }
    } catch (error) {
        progress.open = true;
        get("step").textContent = error instanceof TypeError ? "Cannot reach the Docker search server." : error.message;
    } finally {
        button.disabled = false;
    }
});
