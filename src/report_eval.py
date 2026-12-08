"""We turn the evaluation and benchmark JSON into CSV tables and PNG charts for the report."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

TEXT = "#191919"
MUTED = "#666666"
GRID = "#e6e6e6"
# Categorical slots in a fixed order. Each question set keeps its slot in every chart.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
NAMES = {
    "exact": "Exact\n(brute force)",
    "ivfflat": "IVFFlat",
    "bm25": "BM25",
    "hybrid": "Hybrid\n(RRF)",
    "hybrid_rerank": "Hybrid\n+ BGE",
}
# Report the course's own question set first and the partner team's set second.
PREFERRED_SETS = ("team", "partner")


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            # Join lists of pages so each question stays on one spreadsheet row.
            writer.writerow({k: "; ".join(v) if isinstance(v, list) else v for k, v in row.items()})


def benchmark_rows(benchmark):
    rows = []
    for result in benchmark["results"]:
        for method, milliseconds in result["median_ms"].items():
            rows.append({
                "probes": result["probes"],
                "method": method,
                "median_ms": milliseconds,
                "queries_per_second": result["queries_per_second"][method],
                # Index recall describes IVFFlat. Hybrid search also uses IVFFlat for its vector list.
                "index_recall_at_10": result["index_recall_at_10"] if method == "ivfflat" else None,
                "samples": result["samples_per_method"],
            })
    return rows


def question_sets(summary):
    names = {row["question_set"] for row in summary}
    ordered = [name for name in PREFERRED_SETS if name in names] + sorted(names - set(PREFERRED_SETS))
    if len(ordered) > len(SERIES):
        raise ValueError("Combine question sets before charting: the palette has eight slots.")
    return ordered


def style(axis):
    axis.spines[["top", "right", "left"]].set_visible(False)
    axis.spines["bottom"].set_color(MUTED)
    axis.tick_params(colors=MUTED, labelcolor=TEXT, labelsize=9)
    axis.grid(axis="y", color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.xaxis.label.set_color(TEXT)
    axis.yaxis.label.set_color(TEXT)


def plot_tradeoff(benchmark, path):
    rows = sorted(
        (row for row in benchmark["results"] if row["index_recall_at_10"] is not None),
        key=lambda row: row["probes"],
    )
    qps = [row["queries_per_second"]["ivfflat"] for row in rows]
    recall = [row["index_recall_at_10"] for row in rows]
    # Exact search does not depend on the probe count. Use its median across the settings.
    exact_qps = median(row["queries_per_second"]["exact"] for row in benchmark["results"])
    figure, axis = plt.subplots(figsize=(7, 4.2), dpi=200)
    axis.plot(qps, recall, color=SERIES[0], linewidth=2, marker="o", markersize=8,
              markeredgecolor="white", markeredgewidth=2, zorder=3)
    for x, y, row in zip(qps, recall, rows):
        axis.annotate(f"{row['probes']}", (x, y), xytext=(0, -16), textcoords="offset points",
                      ha="center", fontsize=8, color=MUTED)
    lists = benchmark["metadata"]["index_lists"]
    # The fastest setting sits at the right edge, so its label goes below and to the left.
    axis.annotate(f"IVFFlat, {lists} lists\n(numbers = lists probed)", (qps[0], recall[0]),
                  xytext=(-14, -10), textcoords="offset points", ha="right", va="top",
                  fontsize=8.5, color=TEXT)
    axis.plot([exact_qps], [1.0], marker="D", markersize=8, color=SERIES[1], linestyle="none",
              markeredgecolor="white", markeredgewidth=2, zorder=3)
    axis.annotate("Exact (brute force)", (exact_qps, 1.0), xytext=(10, -4), textcoords="offset points",
                  fontsize=8.5, color=TEXT)
    axis.set_xscale("log")
    axis.set_ylim(0, 1.08)
    axis.set_xlabel("Queries per second (log scale, higher is faster)")
    axis.set_ylabel("Index recall@10 against exact search")
    passages = benchmark["metadata"]["indexed_passages"]
    axis.set_title(f"Recall and speed of IVFFlat on {passages:,} passages", loc="left",
                   fontsize=11, color=TEXT)
    style(axis)
    figure.tight_layout()
    figure.savefig(path, facecolor="white")
    plt.close(figure)


def plot_configurations(summary, path, probes, metric):
    rows = [row for row in summary if row["probes"] in (None, probes)]
    sets = question_sets(rows)
    configurations = [name for name in NAMES if any(row["configuration"] == name for row in rows)]
    values = {(row["question_set"], row["configuration"]): row[metric] for row in rows}
    counts = {row["question_set"]: row["question_count"] for row in rows}
    figure, axis = plt.subplots(figsize=(max(6, 1.5 * len(configurations) + 1), 4.2), dpi=200)
    group_width = 0.8
    width = group_width / len(sets)
    for slot, question_set in enumerate(sets):
        positions = [i - group_width / 2 + width * (slot + 0.5) for i in range(len(configurations))]
        heights = [values.get((question_set, name)) for name in configurations]
        # Leave a two-point gap between neighboring bars.
        bars = axis.bar(positions, [h or 0 for h in heights], width, color=SERIES[slot],
                        edgecolor="white", linewidth=2, label=f"{question_set} (n={counts[question_set]})")
        axis.bar_label(bars, labels=["n/a" if h is None else f"{h:.2f}" for h in heights],
                       padding=2, fontsize=7.5, color=TEXT)
    axis.set_xticks(range(len(configurations)), [NAMES[name] for name in configurations])
    axis.set_ylim(0, 1.12)
    axis.set_ylabel(metric.replace("_", " ").replace("doc ", "document ").replace(" at ", "@"))
    axis.set_title(f"Retrieval quality by configuration (IVFFlat probes = {probes})", loc="left",
                   fontsize=11, color=TEXT)
    style(axis)
    axis.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="upper left", ncols=len(sets))
    figure.tight_layout()
    figure.savefig(path, facecolor="white")
    plt.close(figure)


def plot_probe_recall(summary, path, metric):
    sets = question_sets(summary)
    all_probes = sorted({row["probes"] for row in summary if row["configuration"] == "ivfflat"})
    figure, axis = plt.subplots(figsize=(7, 4.2), dpi=200)
    for slot, question_set in enumerate(sets):
        rows = sorted(
            (row for row in summary
             if row["question_set"] == question_set and row["configuration"] == "ivfflat"),
            key=lambda row: row["probes"],
        )
        probes = [row["probes"] for row in rows]
        axis.plot(probes, [row[metric] for row in rows], color=SERIES[slot], linewidth=2, marker="o",
                  markersize=8, markeredgecolor="white", markeredgewidth=2, label=f"{question_set}, IVFFlat")
        exact = next((row[metric] for row in summary
                      if row["question_set"] == question_set and row["configuration"] == "exact"), None)
        if exact is not None:
            # The dashed line marks the brute-force result that more probes approach.
            axis.axhline(exact, color=SERIES[slot], linewidth=1.5, linestyle="--",
                         label=f"{question_set}, exact")
    axis.set_xscale("log", base=2)
    axis.set_xticks(all_probes, [str(p) for p in all_probes])
    axis.set_ylim(0, 1.08)
    axis.set_xlabel("IVFFlat lists probed (log scale)")
    axis.set_ylabel(metric.replace("_", " ").replace("doc ", "document ").replace(" at ", "@"))
    axis.set_title("Does a faster index lose the labeled evidence?", loc="left", fontsize=11, color=TEXT)
    style(axis)
    axis.legend(frameon=False, fontsize=8.5, labelcolor=TEXT, loc="lower right")
    figure.tight_layout()
    figure.savefig(path, facecolor="white")
    plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation", type=Path, help="JSON printed by src/evaluate.py")
    parser.add_argument("--benchmark", type=Path, help="JSON printed by src/benchmark_search.py")
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--metric", default="doc_recall_at_5", help="Summary metric to chart")
    parser.add_argument("--probes", type=int, default=2, help="Probe count to chart for IVFFlat configurations")
    args = parser.parse_args()
    if not args.evaluation and not args.benchmark:
        parser.error("Give --evaluation, --benchmark or both.")
    args.output.mkdir(parents=True, exist_ok=True)
    written = []
    if args.evaluation:
        evaluation = json.loads(args.evaluation.read_text(encoding="utf-8"))
        summary = evaluation["summary"]
        write_csv(args.output / "evaluation_summary.csv", summary)
        write_csv(args.output / "evaluation_results.csv", evaluation["results"])
        plot_configurations(summary, args.output / "configurations.png", args.probes, args.metric)
        written += ["evaluation_summary.csv", "evaluation_results.csv", "configurations.png"]
        # Draw the probe curve only when the evaluation compared several probe counts.
        if len({row["probes"] for row in summary if row["configuration"] == "ivfflat"}) > 1:
            plot_probe_recall(summary, args.output / "probe_recall.png", args.metric)
            written.append("probe_recall.png")
    if args.benchmark:
        benchmark = json.loads(args.benchmark.read_text(encoding="utf-8"))
        write_csv(args.output / "benchmark.csv", benchmark_rows(benchmark))
        plot_tradeoff(benchmark, args.output / "tradeoff.png")
        written += ["benchmark.csv", "tradeoff.png"]
    for name in written:
        print(args.output / name)
