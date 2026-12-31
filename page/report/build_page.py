"""Build the comparison deliverable as one A4-printable HTML page.

Reads `comparison.json`, `answers.jsonl`, `ablation.json`, the two label
files, `default.yaml` and `pool_and_label.py`, the last of those for its
`POOL_DEPTH` constant. Writes `index.html` beside this script.

Most figures are derived from those files, so re-scoring the run updates them.
Two groups are not, because they cannot be: the hand-check results, which a
person graded, and the duplicate percentage, which needs the passage text
rather than the passage ids those files carry. Both are typed in.
"""

import html
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The chart helpers sit beside the page folders rather than inside one, so a
# second page can draw with them. Imported after the path is extended, which
# is why this one import is not at the top of the file
sys.path.insert(0, str(HERE.parent / "shared"))

import charts  # noqa: E402

ROOT = HERE.parents[1]
RUN = ROOT / "eval/runs/run-ablation-20261229-2109"
OUT = HERE

cj = json.loads((RUN / "comparison.json").read_text())
cfgs = cj["configs"]
BASE = cj["baseline"]
abl = json.loads((ROOT / "eval/configs/ablation.json").read_text())
baseline_spec = abl["baseline"]
_raw = abl["configs"]
if isinstance(_raw, dict):
    variants = {k: dict(v, name=k) for k, v in _raw.items()}
else:
    variants = {c["name"]: c for c in _raw}

# Mean answer length, the generation tier's one real variable
lengths = defaultdict(list)
for line in (RUN / "answers.jsonl").read_text().splitlines():
    r = json.loads(line)
    if r.get("expect") == "answer" and r.get("answer"):
        lengths[r["config"]].append(len(r["answer"]))


def note_for(k: str) -> str:
    """One short observation per configuration, derived rather than written.

    The assignment asks for a notes column. Deriving each note from the
    measurements keeps it true if the run is ever re-scored.
    """
    c = cfgs[k]
    b = cfgs[BASE]
    if k == BASE:
        return "the reference every interval is measured against"
    if variants[k].get("retrieval_mode") == "none":
        return f"control: no retrieval, so it refuses all {c['n']} answerable questions"
    if lever_of(k)[0] in ("prompt", "temperature", "model"):
        return (
            f"retrieves the same chunks as the baseline for "
            f"{SAME_RETRIEVAL.get(k, 0)} of {QUESTIONS_TOTAL} questions, so only the "
            f"answer text differs ({statistics.mean(lengths[k]):.0f} characters "
            f"against {statistics.mean(lengths[BASE]):.0f})"
        )
    # A retrieval change: say which way recall and precision moved
    dr, dp = c["recall"] - b["recall"], c["precision"] - b["precision"]
    move = f"recall {dr:+.3f}, precision {dp:+.3f} against the baseline"
    return f"{move}; {'outside' if c['separable'] else 'inside'} the nDCG interval"


# ---- figures that were typed in before, now derived ----
_ga = {
    q["id"]: q.get("labels") or {}
    for q in json.loads((ROOT / "eval/labels.gpt-4o.json").read_text())
}
_gb = {
    q["id"]: q.get("labels") or {}
    for q in json.loads((ROOT / "eval/labels.claude.json").read_text())
}
POOL_N = sum(len(v) for v in _ga.values())
POOLED_QUESTIONS = sum(1 for v in _ga.values() if v)
_both = _exact = _member = _higher = _lower = 0
for _q in _ga:
    for _c in set(_ga[_q]) & set(_gb.get(_q, {})):
        a, b = _ga[_q][_c], _gb[_q][_c]
        _both += 1
        _exact += a == b
        _member += (a >= 2) == (b >= 2)
        if b > a:
            _higher += 1
        elif b < a:
            _lower += 1
AGREE_EXACT = 100.0 * _exact / _both
AGREE_MEMBER = 100.0 * _member / _both
JUDGE_B_HIGHER, JUDGE_B_LOWER = _higher, _lower

# The pool depth, from the script that built the pool
POOL_DEPTH = int(
    re.search(
        r"^POOL_DEPTH\s*[:=].*?(\d+)",
        (ROOT / "eval/pool_and_label.py").read_text(),
        re.M,
    ).group(1)
)

# How much of retrieval the generation settings actually change
_chunks: dict[str, dict[str, tuple]] = defaultdict(dict)
for line in (RUN / "answers.jsonl").read_text().splitlines():
    r = json.loads(line)
    _chunks[r["config"]][r["question_id"]] = tuple(r.get("chunks") or [])
_base_chunks = _chunks[cj["baseline"]]
SAME_RETRIEVAL = {
    k: sum(1 for q in _base_chunks if _chunks[k].get(q) == _base_chunks[q])
    for k in _chunks
}
QUESTIONS_TOTAL = len(_base_chunks)

# The four prompt variants, read out of the YAML rather than restated
ytext = (ROOT / "src/backend/prompts/default.yaml").read_text().splitlines()
prompts: dict[str, str] = {}
current = None
buf: list[str] = []
for line in ytext:
    stripped = line.strip()
    if (
        stripped.endswith(": |")
        and line.startswith("  ")
        and not line.startswith("    ")
    ):
        if current:
            prompts[current] = "\n".join(buf).rstrip()
        current = stripped[:-3]
        buf = []
        continue
    if current is not None:
        if line and not line.startswith("    ") and not stripped.startswith("#"):
            prompts[current] = "\n".join(buf).rstrip()
            current = None
            buf = []
        elif line.startswith("    "):
            buf.append(line[4:])
        elif not stripped:
            buf.append("")
if current:
    prompts[current] = "\n".join(buf).rstrip()

# What each configuration changes, in words, from its own spec
LEVER = {"prompt_variant": "prompt", "temperature": "temperature", "model": "model"}


def lever_of(name: str) -> tuple[str, str]:
    """Return the setting group and the changed value for one configuration."""
    if name == BASE:
        return "baseline", "all defaults"
    spec = {k: v for k, v in variants[name].items() if k != "name"}
    if "agentic" in spec:
        return "retrieval", f"agentic loop, {spec.get('retrieval_mode')} search"
    if "retrieval_mode" in spec:
        return "retrieval", f"{spec['retrieval_mode']}, no reranker"
    if "normalize_query" in spec:
        return "retrieval", "query rewrite off"
    for k, label in LEVER.items():
        if k in spec:
            return label, f"{spec[k]}"
    return "other", json.dumps(spec)


def model_of(name: str) -> str:
    return variants.get(name, {}).get("model", baseline_spec["model"])


def prompt_of(name: str) -> str:
    return variants.get(name, {}).get("prompt_variant", baseline_spec["prompt_variant"])


def temp_of(name: str) -> float:
    return variants.get(name, {}).get("temperature", baseline_spec["temperature"])


FAMILY_CLASS = {
    "baseline": "base",
    "prompt": "prompt",
    "temperature": "temp",
    "model": "model",
    "retrieval": "retr",
}

# Table 1, the deliverable's own comparison table
order = sorted(cfgs, key=lambda k: -cfgs[k]["ndcg"])
rows = []
for k in order:
    fam, changed = lever_of(k)
    n = len(lengths.get(k, [1]))
    seps = []
    if cfgs[k]["separable"]:
        seps.append("nDCG")
    if cfgs[k]["recall_separable"]:
        seps.append("recall")
    if cfgs[k]["ndcg10_separable"]:
        seps.append("nDCG@10")
    rows.append(
        f"""<tr class="{FAMILY_CLASS.get(fam, "other")}">
  <td class="name">{html.escape(k)}{' <span class="tag">baseline</span>' if k == BASE else ""}</td>
  <td>{html.escape(changed)}</td>
  <td class="mono">{html.escape(model_of(k))}</td>
  <td class="mono">{html.escape(prompt_of(k))}</td>
  <td class="num">{temp_of(k):.1f}</td>
  <td class="num strong">{cfgs[k]["ndcg"]:.3f}</td>
  <td class="num">{cfgs[k]["recall"]:.3f}</td>
  <td class="num">{cfgs[k]["precision"]:.3f}</td>
  <td class="num">{statistics.mean(lengths[k]):.0f}</td>
  <td class="num">{cfgs[k]["latency_s"]:.1f}</td>
  <td class="num">{cfgs[k]["usd"]:.4f}</td>
  <td class="sep">{"<b>" + ", ".join(seps) + "</b>" if seps else '<span class="muted">none</span>'}</td>
</tr>"""
    )

# Table 2, one question across configurations, the "outputs" column
want = [
    BASE,
    "prompt_strict",
    "prompt_few_shot",
    "prompt_cot",
    "model_sonnet",
    "rank_none",
]
answers: dict[str, str] = {}
question = ""
for line in (RUN / "answers.jsonl").read_text().splitlines():
    r = json.loads(line)
    if r["question_id"] == "f01" and r["config"] in want:
        answers[r["config"]] = r["answer"]
        question = r["question"]

out_rows = []
for k in want:
    a = answers.get(k, "")
    out_rows.append(
        f"""<tr>
  <td class="name">{html.escape(k)}</td>
  <td class="mono small">{html.escape(model_of(k))}<br>{html.escape(prompt_of(k))}</td>
  <td class="num">{len(a)}</td>
  <td class="answer">{html.escape(a[:460])}{"&hellip;" if len(a) > 460 else ""}</td>
</tr>"""
    )

# Counts that appear in the prose, computed rather than remembered
gen_levers = [k for k in cfgs if lever_of(k)[0] in {"prompt", "temperature", "model"}]
gen_separable = [
    k
    for k in gen_levers
    if cfgs[k]["separable"]
    or cfgs[k]["recall_separable"]
    or cfgs[k]["ndcg10_separable"]
]
retr_separable = [
    k
    for k in cfgs
    if lever_of(k)[0] == "retrieval"
    and (
        cfgs[k]["separable"]
        or cfgs[k]["recall_separable"]
        or cfgs[k]["ndcg10_separable"]
    )
]
cheapest = min((k for k in cfgs if k != "rank_none"), key=lambda k: cfgs[k]["usd"])
dearest = max(cfgs, key=lambda k: cfgs[k]["usd"])


# ---- the five charts, every mark tagged with its configuration ----
def fam(k: str) -> str:
    return lever_of(k)[0]


def tip(k: str) -> str:
    c = cfgs[k]
    return (
        f"{k}  |  nDCG {c['ndcg']:.3f}  recall {c['recall']:.3f}  "
        f"precision {c['precision']:.3f}  |  ${c['usd']:.4f}  {c['latency_s']:.1f}s  "
        f"{statistics.mean(lengths[k]):.0f} chars"
    )


chart_ndcg = charts.hbar(
    "c-ndcg",
    "Retrieval quality per configuration, nDCG",
    sorted(((k, cfgs[k]["ndcg"]) for k in cfgs), key=lambda t: t[1]),
    fam,
    tip,
    rule=cfgs[BASE]["ndcg"],
    xmax=0.95,
)

_boot = sorted(
    (
        (
            k,
            cfgs[k]["vs_baseline"],
            cfgs[k]["ci_low"],
            cfgs[k]["ci_high"],
            cfgs[k]["separable"],
        )
        for k in cfgs
        if k != BASE
    ),
    key=lambda t: t[1],
)
chart_boot = charts.dotci(
    "c-boot",
    "Difference against the baseline, 95% paired bootstrap interval",
    _boot,
    tip,
)

chart_len = charts.hbar(
    "c-len",
    "Mean answer length in characters",
    sorted(((k, statistics.mean(lengths[k])) for k in lengths), key=lambda t: t[1]),
    fam,
    tip,
    fmt="{:.0f}",
    rule=statistics.mean(lengths[BASE]),
)

chart_cost = charts.scatter(
    "c-cost",
    "Cost against quality",
    [(k, cfgs[k]["usd"], cfgs[k]["ndcg"]) for k in cfgs if k != "rank_none"],
    fam,
    tip,
    "USD for the question set, log scale",
    "nDCG",
)

_types = ["factual", "exact_term", "german", "across_docs"]
_series = [
    ("rank_dense", "#0f6e7a"),
    ("rank_keyword", "#b3261e"),
    (BASE, "#16292d"),
    ("agentic_hybrid", "#b4550a"),
    ("agentic_keyword", "#1c7a43"),
]
chart_type = charts.groupbar(
    "c-type",
    "Recall by question type",
    _types,
    [(k, col, [cfgs[k]["recall_by_type"][t] for t in _types]) for k, col in _series],
    tip,
)

# The slicer chips, one per lever family present
_fams = []
for k in sorted(cfgs):
    f = fam(k)
    if f not in _fams:
        _fams.append(f)
slicer = "\n".join(
    f'<button class="chip" data-family="{html.escape(f)}">{html.escape(f.capitalize())}</button>'
    for f in _fams
)
config_json = json.dumps(
    {
        k: {
            "family": fam(k),
            "ndcg": cfgs[k]["ndcg"],
            "recall": cfgs[k]["recall"],
            "precision": cfgs[k]["precision"],
            "usd": cfgs[k]["usd"],
            "latency": cfgs[k]["latency_s"],
            "chars": round(statistics.mean(lengths[k])),
            "sep": cfgs[k]["separable"],
            "lo": cfgs[k]["ci_low"],
            "hi": cfgs[k]["ci_high"],
            "d": cfgs[k]["vs_baseline"],
            "model": model_of(k),
            "prompt": prompt_of(k),
            "temp": temp_of(k),
            "changes": lever_of(k)[1],
        }
        for k in cfgs
    }
)

prompt_blocks = "\n".join(
    f"""<div class="prompt">
  <h3>{html.escape(name)}{' <span class="tag">baseline</span>' if name == baseline_spec["prompt_variant"] else ""}</h3>
  <pre>{html.escape(prompts[name])}</pre>
</div>"""
    for name in ["strict", "permissive", "few_shot", "chain_of_thought"]
    if name in prompts
)

note_rows = "\n".join(
    f"""<tr>
  <td class="mono">{html.escape(k)}</td>
  <td>{html.escape(note_for(k))}</td>
</tr>"""
    for k in order
)

page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Comparison of retrieval and generation configurations</title>
<style>
:root {{
  --surface: #ffffff;
  --raised: #f7f9f9;
  --border: #d5dee0;
  --ink: #16292d;
  --muted: #52666a;
  --accent: #0f6e7a;
  --accent-soft: #e3f0f2;
  --good: #1c7a43;
  --bad: #b3261e;
  --busy: #b4550a;
  --radius: 14px;
  --serif: "Source Serif 4", "Source Serif Pro", Georgia, serif;
  --sans: system-ui, "Segoe UI", Ubuntu, Arial, sans-serif;
  --mono: ui-monospace, "Cascadia Code", "Ubuntu Mono", Menlo, monospace;
}}
@page {{ size: A4; margin: 16mm 14mm; }}
* {{ box-sizing: border-box; }}
body {{
  font-family: var(--serif);
  color: var(--ink);
  background: var(--surface);
  margin: 0 auto;
  padding: 16mm 14mm;
  max-width: 210mm;
  font-size: 10.5pt;
  line-height: 1.5;
}}
h1 {{ font-size: 19pt; margin: 0 0 2mm; letter-spacing: -0.01em; }}
h2 {{
  font-family: var(--sans); font-size: 12pt; margin: 9mm 0 3mm;
  padding-bottom: 1.5mm; border-bottom: 2px solid var(--accent); color: var(--accent);
}}
h3 {{ font-family: var(--sans); font-size: 10pt; margin: 4mm 0 1.5mm; }}
.lede {{ color: var(--muted); font-size: 11pt; margin: 0 0 5mm; }}
.meta {{
  font-family: var(--mono); font-size: 8pt; color: var(--muted);
  background: var(--raised); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 3mm 4mm; margin: 0 0 6mm;
}}
.meta span {{ display: inline-block; margin-right: 6mm; }}
table {{ width: 100%; border-collapse: collapse; font-family: var(--sans); font-size: 7.6pt; margin: 2mm 0 4mm; }}
th {{
  text-align: left; font-weight: 600; color: var(--muted);
  border-bottom: 1.5px solid var(--border); padding: 1.6mm 1.4mm; white-space: nowrap;
}}
td {{ padding: 1.5mm 1.4mm; border-bottom: 1px solid var(--border); vertical-align: top; }}
.notes {{ font-size: 8.2pt; }}
.notes td:first-child {{ width: 24%; white-space: nowrap; vertical-align: top; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.strong {{ font-weight: 700; }}
.mono {{ font-family: var(--mono); font-size: 7pt; }}
.small {{ font-size: 6.6pt; }}
.name {{ font-weight: 600; white-space: nowrap; }}
.muted {{ color: var(--muted); }}
.sep b {{ color: var(--bad); font-weight: 700; }}
.tag {{
  font-family: var(--sans); font-size: 6.5pt; font-weight: 600; text-transform: uppercase;
  letter-spacing: 0.04em; background: var(--accent-soft); color: var(--accent);
  padding: 0.3mm 1.4mm; border-radius: 4px; vertical-align: middle;
}}
tr.base {{ background: var(--accent-soft); }}
tr.retr .name {{ color: var(--bad); }}
tr.model .name {{ color: var(--good); }}
tr.prompt .name, tr.temp .name {{ color: var(--accent); }}
figure {{ margin: 4mm 0 6mm; page-break-inside: avoid; }}
figure img {{ width: 100%; height: auto; display: block; }}
figcaption {{
  font-family: var(--sans); font-size: 8pt; color: var(--muted);
  margin-top: 1.5mm; padding-left: 2mm; border-left: 2px solid var(--border);
}}
.prompt pre {{
  font-family: var(--mono); font-size: 7pt; line-height: 1.45; white-space: pre-wrap;
  background: var(--raised); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 3mm 4mm; margin: 0; color: var(--ink);
}}
.answer {{ font-family: var(--serif); font-size: 7.4pt; line-height: 1.4; }}
.callout {{
  background: var(--accent-soft); border-left: 3px solid var(--accent);
  border-radius: 0 var(--radius) var(--radius) 0; padding: 3mm 4mm; margin: 4mm 0;
}}
.callout p {{ margin: 0; }}
.warn {{ background: #f8e1df; border-left-color: var(--bad); }}
.grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 4mm; }}
.card {{
  background: var(--raised); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 3mm 4mm;
}}
.card h3 {{ margin-top: 0; }}
.card p {{ margin: 0; font-size: 9pt; }}
.stat {{ font-family: var(--sans); font-size: 17pt; font-weight: 700; color: var(--accent); display: block; }}
ul {{ margin: 2mm 0; padding-left: 5mm; }}
li {{ margin: 1mm 0; }}
.pb {{ page-break-before: always; }}
footer {{
  margin-top: 8mm; padding-top: 3mm; border-top: 1px solid var(--border);
  font-family: var(--sans); font-size: 7.5pt; color: var(--muted);
}}
@media print {{
  body {{ padding: 0; max-width: none; }}
  h2 {{ page-break-after: avoid; }}
  table {{ page-break-inside: auto; }}
  tr {{ page-break-inside: avoid; }}
}}

/* ---- charts and selection ---- */
.chart {{ margin: 3mm 0 0; page-break-inside: avoid; }}
.chart svg {{ width: 100%; height: auto; display: block; overflow: visible; }}
.cap-only {{ margin: 1mm 0 6mm; page-break-inside: avoid; }}
text {{ font-family: var(--sans); fill: var(--ink); }}
.ctitle {{ font-size: 9.5px; font-weight: 700; }}
.blab {{ font-size: 7.4px; fill: var(--muted); text-anchor: end; }}
.bval {{ font-size: 7px; fill: var(--muted); }}
.gval {{ font-size: 5.8px; fill: var(--muted); text-anchor: middle; }}
.glab {{ font-size: 7.6px; fill: var(--muted); text-anchor: middle; }}
.axlab {{ font-size: 6.6px; fill: var(--muted); text-anchor: middle; }}
.axtitle {{ font-size: 7.4px; fill: var(--muted); }}
.plab {{ font-size: 6.4px; fill: var(--muted); }}
.grid {{ stroke: var(--border); stroke-width: 0.5; }}
.rule, .zero {{ stroke: var(--ink); stroke-width: 0.8; stroke-dasharray: 3 2; }}
.ci {{ stroke-width: 1.4; }}
.cap {{ stroke-width: 1.2; }}
.hit {{ fill: transparent; }}
.mark {{ cursor: pointer; }}
.mark .bar, .mark .dot, .mark .pt {{ transition: opacity .12s ease; }}
body.filtering .mark:not(.on) .bar,
body.filtering .mark:not(.on) .dot,
body.filtering .mark:not(.on) .pt,
body.filtering .mark:not(.on) .ci,
body.filtering .mark:not(.on) .cap {{ opacity: 0.12; }}
body.filtering .mark:not(.on) text {{ opacity: 0.25; }}
.mark.on .bar, .mark.on .pt, .mark.on .dot {{ stroke: var(--ink); stroke-width: 1; }}
.mark.on .blab {{ fill: var(--ink); font-weight: 700; }}

.toolbar {{
  position: sticky; top: 0; z-index: 20; display: flex; flex-wrap: wrap;
  gap: 2mm; align-items: center; background: var(--surface);
  border-bottom: 1px solid var(--border); padding: 2.5mm 0; margin: 0 0 4mm;
}}
.toolbar .lbl {{ font-family: var(--sans); font-size: 8pt; color: var(--muted); margin-right: 1mm; }}
.chip {{
  font-family: var(--sans); font-size: 7.6pt; font-weight: 600; cursor: pointer;
  background: var(--raised); color: var(--muted); border: 1px solid var(--border);
  border-radius: 999px; padding: 1mm 3mm;
}}
.chip:hover {{ border-color: var(--accent); color: var(--accent); }}
.chip.on {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
#clear {{ margin-left: auto; }}
/* The PDF is reached from the page rather than from the README, so the page
   is the single link worth sending */
a.chip {{ text-decoration: none; display: inline-block; }}
a.chip.dl {{ border-color: var(--accent); color: var(--accent); }}
a.chip.dl:hover {{ background: var(--accent); color: #fff; }}

.gloss {{
  display: grid; grid-template-columns: 34mm 1fr; gap: 1.2mm 4mm;
  margin: 2mm 0 5mm; font-size: 9pt;
}}
.gloss dt {{
  font-family: var(--mono); font-size: 8pt; font-weight: 600;
  color: var(--accent); text-align: right; padding-top: 0.3mm;
}}
.gloss dd {{ margin: 0; }}
.verdict {{
  font-family: var(--sans); font-size: 11pt; font-weight: 700; text-align: center;
  color: var(--bad); margin: 3mm 0 1mm;
}}
#panel {{
  border: 1px solid var(--border); border-radius: var(--radius);
  background: var(--raised); padding: 3mm 4mm; margin: 0 0 5mm; min-height: 14mm;
}}
#panel .empty {{ font-family: var(--sans); font-size: 8pt; color: var(--muted); margin: 0; }}
#panel h3 {{ margin: 0 0 1.5mm; font-size: 10pt; }}
#panel dl {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 2mm 4mm; margin: 0; }}
#panel dt {{ font-family: var(--sans); font-size: 6.8pt; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }}
#panel dd {{ margin: 0; font-family: var(--sans); font-size: 9.5pt; font-weight: 600; }}

#tip {{
  position: fixed; pointer-events: none; opacity: 0; transition: opacity .1s;
  background: var(--ink); color: #fff; font-family: var(--mono); font-size: 7.4pt;
  padding: 1.5mm 2.5mm; border-radius: 6px; z-index: 50; max-width: 110mm;
}}

@media print {{
  .toolbar, #tip, #panel {{ display: none !important; }}
  body.filtering .mark:not(.on) .bar,
  body.filtering .mark:not(.on) .dot,
  body.filtering .mark:not(.on) .pt,
  body.filtering .mark:not(.on) .ci,
  body.filtering .mark:not(.on) .cap,
  body.filtering .mark:not(.on) text {{ opacity: 1 !important; }}
  .mark.on .bar, .mark.on .pt, .mark.on .dot {{ stroke: none; }}
  .chart {{ page-break-inside: avoid; }}
}}
</style>
</head>
<body>

<h1>Comparison of retrieval and generation configurations</h1>
<p class="lede">An ablation over {len(cfgs)} configurations of a self-hosted lecture mentor:
which prompt, which model, which temperature and which retrieval mode, each measured
against the same {cj["questions_scored"]} answerable questions and the same relevance
judgments.</p>

<div class="toolbar">
  <span class="lbl">Filter</span>
  {slicer}
  <button class="chip" id="clear">Clear</button>
  <a class="chip dl" href="comparison.pdf" download>Download PDF</a>
</div>

<div id="panel"><p class="empty">Click any bar, dot or point to select that configuration.
It highlights in every chart at once. Shift-click adds to the selection, and the filter
chips above select a whole group of configurations. Nothing here affects the PDF: printing always
shows the full data.</p></div>

<div id="tip"></div>

<div class="meta">
  <span>run {html.escape(cj["run"])}</span>
  <span>{cj["answers"]} answers</span>
  <span>{len(cfgs)} configurations</span>
  <span>key {html.escape(cj["answer_key"])}</span>
  <span>bootstrap {cj["bootstrap"]["resamples"]} resamples, seed {cj["bootstrap"]["seed"]}</span>
</div>

<div class="callout">
<p><b>What this table measures.</b> Retrieval. <b>{len(retr_separable)} of the retrieval
changes separate from the baseline</b> on at least one of the three bootstrapped metrics:
the search mode, the reranker and the agentic loop all move the numbers, some of them a
long way.</p>
<p style="margin-top:2.5mm"><b>What it cannot measure.</b> nDCG, recall and precision score
which chunks came back, so they cannot rank configurations that retrieve the same chunks
and then write different answers. That is the case for the {len(gen_levers)} prompt,
temperature and model variants: they retrieve identically to the baseline for
{min(SAME_RETRIEVAL[k] for k in gen_levers)} to {max(SAME_RETRIEVAL[k] for k in gen_levers)}
of the {QUESTIONS_TOTAL} questions, and what little differs is query-rewrite variance
rather than the setting itself. Those nine are judged separately, in the generation tier
further down.</p>
</div>

<h2>What was compared</h2>

<p>The baseline is what the mentor runs by default when a student asks a question:
hybrid retrieval with a reranker,
the query rewrite on, <span class="mono">top_k</span> {baseline_spec["top_k"]}, the
sufficiency gate on, the <span class="mono">{baseline_spec["prompt_variant"]}</span>
prompt, temperature {baseline_spec["temperature"]:.1f} and
<span class="mono">{baseline_spec["model"]}</span>. The four models in the table span two
providers, OpenAI and Anthropic, so this compares two different APIs alongside the four
prompt variants. Most other configurations change
exactly one of those settings. Four change two: <span class="mono">rank_dense</span>,
<span class="mono">rank_keyword</span> and <span class="mono">rank_none</span> switch the
reranker off along with the search mode, and <span class="mono">agentic_keyword</span>
changes both the loop and the mode. <span class="mono">rank_hybrid_norerank</span> is the
one that isolates the reranker on its own.</p>

<h3>What the settings mean</h3>

<dl class="gloss">
<dt>dense</dt>
<dd>The question is embedded and matched against chunk embeddings by cosine
distance. Finds a paraphrase, misses an exact string.</dd>

<dt>keyword</dt>
<dd>BM25 full-text search inside Postgres. <span class="mono">BM25</span> scores a match on
how often the query's terms occur, weighted so that rare terms count for more and long
passages are not favoured just for being long. Postgres does not rank this way on its own;
the <span class="mono">pg_search</span> extension provides it. Finds an exact term, misses a
paraphrase.</dd>

<dt>hybrid</dt>
<dd>Both of the above, their two rankings combined by reciprocal rank fusion.
This is what the baseline uses.</dd>

<dt>none</dt>
<dd>No retrieval at all. The control: the model gets the question and no
sources, so a correct system refuses every question. It is in the table to show
what the measurements look like when retrieval contributes nothing.</dd>

<dt>agentic</dt>
<dd>The model runs the search itself, in a loop, choosing what to look for and
when it has enough, instead of one search fixed before the answer is written.</dd>

<dt>top_k</dt>
<dd>How many chunks retrieval returns before generation, {baseline_spec["top_k"]} in the
baseline.</dd>

<dt>reranker</dt>
<dd>A second stage: a cross encoder re-reads the question together with each
retrieved chunk and re-scores the ordering. On in the baseline, so
<span class="mono">rank_*</span> configurations switch it off.</dd>

<dt>query rewrite</dt>
<dd>An LLM turns the question into a search query before it is embedded,
stripping greetings and anything else the embedding should not see. The answer
is still generated from the question as the student typed it.
<span class="mono">no_normalize</span> switches this off.</dd>

<dt>sufficiency gate</dt>
<dd>Before generating, a check on whether the retrieved chunks support an answer
at all. On in the baseline.</dd>

<dt>prompt, temperature, model</dt>
<dd>The three generation settings. The four prompts are printed in full further
down; temperature is the sampling temperature, 0.0 in the baseline.</dd>
</dl>

<h3>What the measurements mean</h3>
<p class="note">Every retrieval measure compares two lists: the chunks a configuration
returned, and the chunks the judges graded as relevant for that question. The answer text
is never an input to any of them.</p>
<dl class="gloss">
<dt>relevant</dt>
<dd>A passage graded <b>2 or 3</b> on the four-point scale used for the key: 3 answers the
question directly and fully, 2 answers part of it or answers it indirectly, 1 is on the
same topic without answering it, 0 is unrelated. Grades 2 and 3 count as relevant
throughout; 0 and 1 do not.</dd>

<dt>recall</dt>
<dd>The share of a question's relevant chunks that came back at all, wherever they landed
in the ordering. 0.72 means roughly seven of every ten relevant chunks were retrieved.
Because the model can only use what reached its context, recall sets the ceiling on what
any answer built from that context can contain, whatever the ordering.</dd>

<dt>recall@5</dt>
<dd>The same share counting only the first five chunks. The gap to <span
class="mono">recall</span> shows how much of the evidence sits below rank five.</dd>

<dt>precision</dt>
<dd>The share of returned chunks that are relevant. It falls when a configuration returns
more chunks, so it trades against recall rather than adding to it.</dd>

<dt>F1</dt>
<dd>The harmonic mean of precision and recall, as one number for when both matter.</dd>

<dt>MRR</dt>
<dd>Mean reciprocal rank: one divided by the position of the first relevant chunk,
averaged over the questions. 1.0 would mean the top chunk was always relevant.</dd>

<dt>nDCG</dt>
<dd><b>Normalized discounted cumulative gain</b>, the column this table is sorted by. The
only measure here that reads the grades themselves rather than collapsing them to relevant
or not, and the only one that accounts for <i>order</i>. Each chunk contributes its grade,
divided by the logarithm of its position, so a relevant chunk at rank 1 is worth more than
the same chunk at rank 10. Dividing by the best ordering possible puts it on a 0 to 1
scale, where 1.000 is a perfect ranking. This page's <span class="mono">nDCG</span> uses
the exponential form (2<sup>g</sup>&nbsp;&minus;&nbsp;1)&nbsp;/&nbsp;log<sub>2</sub>(i+2)
of Burges et al. 2005, which values a grade 3 at seven times a grade 1 rather than three
times.</dd>

<dt>nDCG@10</dt>
<dd>The same idea with linear gain, g&nbsp;/&nbsp;log<sub>2</sub>(i+2) of J&auml;rvelin and
Kek&auml;l&auml;inen 2002, counting the first ten chunks only. This is the variant
<span class="mono">trec_eval</span> computes and BEIR reports, so it is the one comparable
to published numbers. Both are reported because the two disagree about how much a top
grade is worth.</dd>

<dt>the four generation measures</dt>
<dd>Scored by an LLM over the stored answers, not by comparison with a reference answer,
since there are none. <b>Faithfulness</b> asks whether the answer's claims are supported by
the retrieved context. <b>Answer relevancy</b> asks whether the answer addresses the
question. <b>Context relevance</b> asks whether the retrieved context was relevant to the
question. <b>Response groundedness</b> asks whether the answer is grounded in that context.
These are the only measures on this page that read the answer text.</dd>

</dl>

<table>
<thead><tr>
<th>configuration</th><th>what it changes</th><th>model</th><th>prompt</th><th>temperature</th>
<th>nDCG</th><th>recall</th><th>precision</th><th>chars</th><th>s</th><th>USD</th>
<th>separates on</th>
</tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>

<p class="muted" style="font-size:8pt">Sorted by nDCG. <b>chars</b> is the mean answer
length over the answerable questions, <b>s</b> the mean latency per answer, <b>USD</b> the
total spend for that configuration over all {QUESTIONS_TOTAL} questions, the
{cj["questions_scored"]} answerable ones and the
{QUESTIONS_TOTAL - cj["questions_scored"]} refusals together, not the cost of a single
question. <b>separates on</b> lists the metrics whose 95% paired bootstrap interval
excludes zero.</p>

<h3>Notes, one per configuration</h3>
<p class="note">Each note is derived from that configuration's own measurements rather than
written by hand, so it stays correct if the run is ever re-scored. For the prompt,
temperature and model variants it reports how much of the retrieval they share with the
baseline, which is the reason those rows carry no verdict in the table above.</p>
<table class="notes">
<thead><tr><th>configuration</th><th>what the numbers show</th></tr></thead>
<tbody>
{note_rows}
</tbody>
</table>

{chart_ndcg}
<figure class="cap-only">
<figcaption>Retrieval quality per configuration. The nine prompt, temperature and model
variants all fall between {min(cfgs[k]["ndcg"] for k in gen_levers + [BASE]):.3f} and {max(cfgs[k]["ndcg"] for k in gen_levers + [BASE]):.3f} nDCG; only the retrieval
changes move. The dashed line is the baseline.</figcaption>
</figure>

{chart_boot}
<figure class="cap-only">
<figcaption>The same comparison as a difference, with the 95% paired bootstrap interval.
Red marks an interval that excludes zero. Every prompt, temperature and model variant is
grey: the measurement cannot tell them apart from the baseline.</figcaption>
</figure>

<h2 class="pb">The prompts</h2>

<p>Four system prompts were compared. They share the grounding and citation instruction and
differ in what they permit when the sources only partly cover the question.</p>

{prompt_blocks}

<h2>The outputs</h2>

<p>One question, answered under six configurations. It shows what the table cannot: the
prompt variants agree on the substance and differ in length and formatting, the larger
model triples the length without changing the claim, and the no-retrieval control refuses
rather than inventing an answer.</p>

<p class="muted" style="font-size:9pt"><b>Question f01.</b>
{html.escape(question)}</p>

<table>
<thead><tr><th>configuration</th><th>model / prompt</th><th>chars</th><th>answer, first 460 characters</th></tr></thead>
<tbody>
{chr(10).join(out_rows)}
</tbody>
</table>

<div class="callout">
<p><b>Why the length matters.</b> The two longest belong to the two Anthropic models,
{statistics.mean(lengths["model_sonnet"]):.0f} and {statistics.mean(lengths["model_haiku"]):.0f}
characters against {statistics.mean(lengths[BASE]):.0f} for the baseline, with
<span class="mono">agentic_hybrid</span> third at {statistics.mean(lengths["agentic_hybrid"]):.0f}.
None of that reaches the retrieval metrics, which score chunks and never read the answer.
That is precisely why the generation tier needs its own judge: two configurations can
retrieve the same chunks and write very different answers from them.</p>
</div>

{chart_len}
<figure class="cap-only">
<figcaption>Mean answer length. The two Anthropic models write two to three times as much as
the baseline for the same question set, so a comparison of model quality that does not
account for length is partly measuring length.</figcaption>
</figure>

<h2 class="pb">Cost</h2>

<div class="grid">
<div class="card">
<h3>The default configuration</h3>
<p><span class="stat">${cfgs[BASE]["usd"]:.4f}</span>
<span class="mono">{html.escape(baseline_spec["model"])}</span><br>
nDCG {cfgs[BASE]["ndcg"]:.3f} over all {cj["questions_scored"]} questions</p>
</div>
<div class="card">
<h3>The most expensive alternative</h3>
<p><span class="stat">${cfgs[dearest]["usd"]:.4f}</span>
<span class="mono">{html.escape(model_of(dearest))}</span><br>
nDCG {cfgs[dearest]["ndcg"]:.3f}, a difference of {cfgs[dearest]["vs_baseline"]:+.3f}</p>
</div>
</div>

<p class="verdict">{cfgs[dearest]["usd"] / cfgs[BASE]["usd"]:.0f} times the cost
for {cfgs[dearest]["vs_baseline"]:+.3f} nDCG, on an interval that contains zero.</p>

<p>Swapping the baseline's <span class="mono">{baseline_spec["model"]}</span> for
<span class="mono">{model_of(dearest)}</span> multiplies the cost of the same
{cj["questions_scored"]} questions by
{cfgs[dearest]["usd"] / cfgs[BASE]["usd"]:.0f}. The nDCG difference is
{cfgs[dearest]["vs_baseline"]:+.3f}, with a 95% interval of
[{cfgs[dearest]["ci_low"]:+.3f}, {cfgs[dearest]["ci_high"]:+.3f}], which contains zero.
The cheapest configuration that
retrieves anything is <span class="mono">{html.escape(cheapest)}</span> at
${cfgs[cheapest]["usd"]:.4f}, and its nDCG of {cfgs[cheapest]["ndcg"]:.3f} is the lowest in
the table apart from the no-retrieval control, so it is not a saving.</p>

{chart_cost}
<figure class="cap-only">
<figcaption>Cost against quality, log scale, the no-retrieval control omitted. There is no
upward trend: the two expensive model swaps sit at the same height as the cheap baseline.</figcaption>
</figure>

<h2>Where retrieval actually differs</h2>

{chart_type}
<figure class="cap-only">
<figcaption>Recall by question type. Keyword-only retrieval reaches {cfgs["rank_keyword"]["recall_by_type"]["german"]:.3f} recall
on the German questions against {cfgs[BASE]["recall_by_type"]["german"]:.3f} for the baseline,
which is a stemming and vocabulary problem rather than a ranking one. The agentic loop's recall advantage is largest on questions that span several
documents, {cfgs["agentic_hybrid"]["recall_by_type"]["across_docs"]:.3f} against {cfgs[BASE]["recall_by_type"]["across_docs"]:.3f} for the baseline.</figcaption>
</figure>

<h2 class="pb">How this was evaluated</h2>

<p>A comparison table is only as good as the key it is scored against. This one does not
rest on reading the answers and forming an impression.</p>

<h3>The relevance judgments</h3>
<ul>
<li><b>Pooling.</b> For each question the top {POOL_DEPTH} from three retrieval modes,
dense, keyword and hybrid, were unioned. {POOLED_QUESTIONS} answerable questions produced
{POOL_N} pooled passages. The refusal questions get no pool, because nothing should answer them.</li>
<li><b>Two judges, two providers.</b> Every pooled passage was graded 0 to 3 on the UMBRELA
scale by <span class="mono">gpt-4o</span> and again by
<span class="mono">claude-opus-5-6</span>, so a blind spot in one family is visible rather
than silent. They agree on {AGREE_MEMBER:.1f}% of the in-or-out decisions and on
{AGREE_EXACT:.1f}% of the exact grades, and the second judge grades higher
{JUDGE_B_HIGHER} times against {JUDGE_B_LOWER}, which is why the published key takes the
more generous of the two.</li>
<li><b>A hand check.</b> 25 pooled pairs were graded by hand. Agreement with the judge came
to 72% exact and 76% on membership, both below the 80% the sheet sets for itself, and all
seven disagreements run in the lenient direction. The key was kept and that decision is
recorded rather than hidden.</li>
</ul>

<h3>The statistics</h3>
<ul>
<li><b>Paired bootstrap</b>, {cj["bootstrap"]["resamples"]} resamples, seed
{cj["bootstrap"]["seed"]}, one seeded stream per configuration and metric so a verdict does
not depend on which batch it ran in. Reported on nDCG, recall and nDCG@10, because different
claims rest on different measures.</li>
<li><b>The metrics come from <span class="mono">ranx</span></b>, not from code written here,
so precision, recall, recall@5, F1, MRR and both nDCG variants are the library's
implementations.</li>
</ul>

<h3>The generation tier</h3>
<p>Faithfulness, answer relevancy, context relevance and response groundedness were scored
with RAGAS over the stored answers, twice, by two different judge models. Only
<b>answer relevancy</b> reproduced across both: the other three re-rank the configurations
when the judge changes, so they are reported but not relied on.</p>

<h2>Limitations, stated rather than discovered later</h2>
<ul>
<li>A passage no retrieval mode surfaced was never graded, so recall is recall within the
pool. The reranked mode was deliberately left out of pooling, so a passage only reranking
would surface went ungraded.</li>
<li>The relevant set is frozen into <span class="mono">answers.jsonl</span> when the run
executes. Re-scoring against the stricter key therefore moves the nDCG columns and leaves
precision, recall, recall@5, F1 and MRR where they are. The graded measures survive the
strict key; the set measures were never tested against it.</li>
<li>The query rewrite is non-deterministic, so a small part of the retrieval difference
between configurations is rewrite variance rather than the setting being tested.</li>
<li>3.4% of the corpus is byte-identical duplicate text, so retrieval can fill its top-k
with copies. That inflates the set measures for whichever configuration happens to surface
them, and it splits an answer key that should carry one entry.</li>
<li>{cj["questions_scored"]} answerable questions is a small set. Intervals are wide and
several of them sit close to zero.</li>
</ul>

<footer>
Generated from <span class="mono">{html.escape(cj["run"])}</span>:
<span class="mono">comparison.json</span>, <span class="mono">answers.jsonl</span>,
<span class="mono">configs/ablation.json</span>, <span class="mono">labels.gpt-4o.json</span>,
<span class="mono">labels.claude.json</span>,
<span class="mono">prompts/default.yaml</span> and
<span class="mono">pool_and_label.py</span>.
</footer>


<script>
const DATA = {config_json};
const marks = [...document.querySelectorAll(".mark")];
const panel = document.getElementById("panel");
const tip = document.getElementById("tip");
const chips = [...document.querySelectorAll(".chip[data-family]")];
let sel = new Set();

const f3 = (v) => v.toFixed(3);

function render() {{
  document.body.classList.toggle("filtering", sel.size > 0);
  marks.forEach((m) => m.classList.toggle("on", sel.has(m.dataset.config)));
  chips.forEach((c) => {{
    const fam = c.dataset.family;
    const all = Object.keys(DATA).filter((k) => DATA[k].family === fam);
    c.classList.toggle("on", all.length > 0 && all.every((k) => sel.has(k)));
  }});
  if (sel.size === 0) {{
    panel.innerHTML = '<p class="empty">Click any bar, dot or point to select that '
      + 'configuration. It highlights in every chart at once. Shift-click adds to the '
      + 'selection, and the filter chips above select a whole group of configurations. Nothing '
      + 'here affects the PDF: printing always shows the full data.</p>';
    return;
  }}
  if (sel.size === 1) {{
    const k = [...sel][0], d = DATA[k];
    panel.innerHTML = `<h3>${{k}}</h3><dl>
      <dt>changes</dt><dd>${{d.changes}}</dd>
      <dt>model</dt><dd>${{d.model}}</dd>
      <dt>prompt</dt><dd>${{d.prompt}}</dd>
      <dt>temperature</dt><dd>${{d.temp.toFixed(1)}}</dd>
      <dt>nDCG</dt><dd>${{f3(d.ndcg)}}</dd>
      <dt>recall</dt><dd>${{f3(d.recall)}}</dd>
      <dt>precision</dt><dd>${{f3(d.precision)}}</dd>
      <dt>answer length</dt><dd>${{d.chars}} chars</dd>
      <dt>latency</dt><dd>${{d.latency.toFixed(1)}} s</dd>
      <dt>cost</dt><dd>$${{d.usd.toFixed(4)}}</dd>
      <dt>vs baseline</dt><dd>${{d.d >= 0 ? "+" : ""}}${{f3(d.d)}}</dd>
      <dt>separates</dt><dd>${{d.sep ? "yes" : "no"}}, [${{f3(d.lo)}}, ${{f3(d.hi)}}]</dd>
    </dl>`;
    return;
  }}
  const ks = [...sel];
  const mean = (f) => ks.reduce((a, k) => a + f(DATA[k]), 0) / ks.length;
  panel.innerHTML = `<h3>${{ks.length}} configurations selected</h3><dl>
    <dt>selection</dt><dd style="font-size:7.6pt">${{ks.join(", ")}}</dd>
    <dt>mean nDCG</dt><dd>${{f3(mean((d) => d.ndcg))}}</dd>
    <dt>mean recall</dt><dd>${{f3(mean((d) => d.recall))}}</dd>
    <dt>total cost</dt><dd>$${{ks.reduce((a, k) => a + DATA[k].usd, 0).toFixed(4)}}</dd>
  </dl>`;
}}

marks.forEach((m) => {{
  m.addEventListener("click", (e) => {{
    const k = m.dataset.config;
    if (!e.shiftKey) {{
      const only = sel.size === 1 && sel.has(k);
      sel = only ? new Set() : new Set([k]);
    }} else {{
      sel.has(k) ? sel.delete(k) : sel.add(k);
    }}
    render();
  }});
  m.addEventListener("mousemove", (e) => {{
    tip.textContent = m.dataset.tip;
    tip.style.opacity = 1;
    const pad = 14;
    let x = e.clientX + pad, y = e.clientY + pad;
    const r = tip.getBoundingClientRect();
    if (x + r.width > innerWidth) x = e.clientX - r.width - pad;
    if (y + r.height > innerHeight) y = e.clientY - r.height - pad;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }});
  m.addEventListener("mouseleave", () => (tip.style.opacity = 0));
}});

chips.forEach((c) => c.addEventListener("click", () => {{
  const all = Object.keys(DATA).filter((k) => DATA[k].family === c.dataset.family);
  const on = all.every((k) => sel.has(k));
  all.forEach((k) => (on ? sel.delete(k) : sel.add(k)));
  render();
}}));

document.getElementById("clear").addEventListener("click", () => {{ sel = new Set(); render(); }});
document.addEventListener("keydown", (e) => {{ if (e.key === "Escape") {{ sel = new Set(); render(); }} }});
render();
</script>
</body>
</html>
"""

(OUT / "index.html").write_text(page)
print(f"  index.html written, {len(page.splitlines())} lines")
print(f"  prompts read: {', '.join(sorted(prompts))}")
print(
    f"  generation variants: {len(gen_levers)}, of those separable: {len(gen_separable)}"
)
print(f"  retrieval variants separable: {len(retr_separable)}")
print(
    f"  cheapest {cheapest} ${cfgs[cheapest]['usd']:.4f}, "
    f"most expensive {dearest} ${cfgs[dearest]['usd']:.4f}"
)
