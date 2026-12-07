const get = (id) => document.getElementById(id);
const form = get("search");
const number = (value) => value.toFixed(4);

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function renderTrace(trace) {
    get("results").hidden = false;
    get("cluster-summary").textContent =
        `The query is nearest to cluster ${trace.clusters[0].cluster_id}. IVFFlat searched ${trace.probes} of ${trace.clusters.length} lists and compared ${trace.candidates.length} of ${trace.indexed_count} passages.`;
    const scanned = new Set(trace.candidates.map(row => row.passage_id));
    get("clusters").replaceChildren(...trace.clusters.map(cluster => {
        const box = element("div", undefined, cluster.probed ? "cluster selected" : "cluster");
        box.append(element("strong", `Cluster ${cluster.cluster_id}`));
        const state = cluster.nearest ? "Nearest to query" : cluster.probed ? "Searched" : "Skipped";
        box.append(element("small", `${state} · ${number(cluster.cosine_similarity)} cosine`));
        box.append(element("small", `${cluster.passage_count} passages`));
        const members = element("div", undefined, "members");
        const names = trace.candidates.filter(row => row.cluster_id === cluster.cluster_id);
        // The count remains exact when a large list has more dots than fit on screen.
        for (let index = 0; index < Math.min(cluster.passage_count, 64); index++) {
            const dot = element("span", undefined, "dot");
            if (names[index]) dot.title = passageName(names[index]);
            members.append(dot);
        }
        members.setAttribute("aria-hidden", "true");
        box.append(members);
        return box;
    }));
    const rows = trace.comparisons;
    get("cosine-summary").textContent =
        `Cosine = dot product ÷ (query norm × passage norm). Showing ${rows.length} of ${trace.indexed_count} indexed vectors. Shaded rows belong to searched lists.`;
    get("scores").replaceChildren(...rows.map(row => {
        const tr = element("tr", undefined, scanned.has(row.passage_id) ? "scanned" : "");
        [passageName(row), row.cluster_id, number(row.dot_product), number(trace.query_norm),
            number(row.vector_norm), number(row.cosine_similarity)].forEach(value => tr.append(element("td", value)));
        return tr;
    }));
    get("documents").replaceChildren(...trace.documents.map(row => {
        const item = element("li");
        item.append(element("strong", `${row.boat_name} · ${row.pdf_filename} · p. ${row.page_number}`),
            element("span", `${number(row.cosine_similarity)} cosine`, "doc-score"));
        const details = element("details");
        details.append(element("summary", "Full text"), element("div", row.original_ocr_text, "ocr"));
        item.append(details);
        return item;
    }));
}

function passageName(row) {
    return `${row.pdf_filename} · p. ${row.page_number} · passage ${row.position_on_page + 1}`;
}

function renderSteps(job) {
    const steps = ["Question submitted."];
    if (job.stage !== "queued") steps.push("Encoding the question with EmbeddingGemma 2.");
    if (["searching", "answering", "done"].includes(job.stage) || job.trace)
        steps.push("Comparing the query with IVFFlat centers and scoring indexed passages.");
    if (job.trace) steps.push(`Ranked ${job.trace.documents.length} distinct pages by their best matching passage.`);
    if (job.stage === "answering") steps.push("Qwen 7B is reading the retrieved passages.");
    if (job.stage === "done") steps.push(job.citations.length ? "Checked the quoted text against its source page." : "Qwen finished without a verified quotation.");
    if (job.error) steps.push(job.error);
    get("steps").replaceChildren(...steps.map(step => element("li", step)));
}

async function readJson(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.error || `Search server returned HTTP ${response.status}.`);
    }
    return response.json();
}

form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = get("question").value.trim();
    if (!question) return;
    const button = form.querySelector("button");
    button.disabled = true;
    get("results").hidden = true;
    get("progress").hidden = false;
    renderSteps({stage: "queued"});
    let displayed = false;
    try {
        const api = window.patrolApiBase();
        const {id} = await readJson(api + "/api/search", {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({question})
        });
        for (;;) {
            const job = await readJson(api + "/api/search/" + encodeURIComponent(id));
            renderSteps(job);
            if (job.trace && !displayed) {
                renderTrace(job.trace);
                get("answer").textContent = "Qwen 7B is reading the retrieved passages.";
                displayed = true;
            }
            if (job.stage === "done") {
                const citations = job.citations.map(c => `[${c.number}] ${c.pdf}, page ${c.page}`);
                get("answer").textContent = [job.answer, ...citations].join("\n");
                break;
            }
            if (job.stage === "error") {
                if (displayed) get("answer").textContent = job.error;
                break;
            }
            await new Promise(resolve => setTimeout(resolve, 900));
        }
    } catch (error) {
        const message = error instanceof TypeError ? "Cannot reach the search server. Check that the Docker API and HTTPS tunnel are running." : error.message;
        get("steps").append(element("li", message));
        if (displayed) get("answer").textContent = message;
    } finally {
        button.disabled = false;
    }
});
