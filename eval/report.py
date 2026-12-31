"""Score a finished run and print the comparison table.

Reads the answers a run wrote and the answer key it was run against, and
computes everything that needs no model calls: retrieval quality per
configuration, the same split by question type, and the refusal behaviour of
each configuration against the questions that should have been refused.

Token cost is not here. It lives in the database, grouped by `run_tag`, and
is not written to `answers.jsonl`.

    uv run python report.py runs/run-ablation-20261229-2109/answers.jsonl \\
        answer-key.json runs/run-ablation-20261229-2109/comparison.md

Where the measures come from
----------------------------
None of the five retrieval measures is implemented here. They are computed by
`ranx`, whose own metrics are tested against `trec_eval`:

    ranx          Bassani, ECIR 2022, LNCS 13186, pp. 259-264
                  https://github.com/AmenRa/ranx
                  https://amenra.github.io/ranx/

Two nDCG definitions exist and they disagree on graded judgements, so both are
reported rather than one being picked silently. The citations are the ones
`ranx` itself names in `metrics/ndcg.py`:

    nDCG, linear gain, `g / log2(i + 2)`
                  Jarvelin and Kekalainen, TOIS 2002
                  https://doi.org/10.1145/582415.582418
                  What `trec_eval` computes, and therefore what BEIR reports.
                  Established by running `pytrec_eval` on a graded
                  two-document case, not taken from documentation.

    nDCG, exponential gain, `(2**g - 1) / log2(i + 2)`
                  Burges et al., ICML 2005
                  https://doi.org/10.1145/1102351.1102363
                  `ndcg_burges` in `ranx`. Rewards a grade 3 seven times a
                  grade 1 rather than three times.

    BEIR          Thakur et al., NeurIPS 2021 Datasets and Benchmarks
                  https://github.com/beir-cellar/beir
                  Reports nDCG@10 through `pytrec_eval`.

The paired bootstrap below is the one measure this file still computes, since
`ranx.compare` performs significance tests and returns p-values with no option
for a confidence interval. See `METHODOLOGY.md` for why an interval is
reported instead of a p-value.
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from ranx import Qrels, Run, evaluate

# What the gate returns when it finds the chunks insufficient, copied from
# `retrieval/generate.py`. The services share no code, so this is the third
# place the wording lives, as with `cite_position`
REFUSALS: tuple[str, ...] = (
    "Dazu steht nichts im Material.",
    "There is nothing about that in the material.",
)

# The bootstrap draws pseudo-random samples, so it reports a slightly different
# interval on every run unless the generator is seeded. Seeded here rather than
# left to chance, so the published numbers can be reproduced exactly. The value
# is arbitrary, and only being fixed matters: it reads as the date the run
# started, 29 December 2026
# purely as a mnemonic. It must stay a literal. Deriving it from the clock
# would reseed it daily and silently move the published intervals, which is the
# one thing the seed exists to prevent
SEED: int = 20261229

# 10000 is the usual floor for a percentile interval, and it was not enough
# here. `rank_dense` has an upper bound about 0.001 from zero, and at 10000 the
# Monte Carlo error is roughly 0.002, so the separable verdict came out of the
# seed rather than the data: it landed below zero in 2 of 8 trial seeds. At
# 100000 the bound is +0.0006 to +0.0011 across 8 seeds, so the verdict is the
# data's. The extra draws cost seconds and this runs rarely
RESAMPLES: int = 100_000

# The configuration every other one is compared against. It is the name used in
# the run config's `baseline` entry
BASELINE: str = "baseline"


def refused(answer: str | None) -> bool:
    """Whether an answer is the gate's refusal rather than a real answer.

    Matched against `REFUSALS` exactly, after stripping. A missing answer
    does not count: `None` becomes the empty string, which is not in
    `REFUSALS`, so it reads as an answer that is simply wrong.

    Parameters
    ----------
    answer : str | None
        The stored answer text.

    Returns
    -------
    bool
        True when the text is one of the two canned refusals.
    """
    return (answer or "").strip() in REFUSALS


def score_row(row: dict[str, Any], labels: dict[str, int]) -> dict[str, float]:
    """Score one answer's retrieval against the key.

    Parameters
    ----------
    row : dict[str, Any]
        One line of `answers.jsonl`.
    labels : dict[str, int]
        Chunk id to grade, 0 to 3, for this question.

    Returns
    -------
    dict[str, float]
        Precision, recall, F1 and reciprocal rank over the chunks graded 2
        or above, and two nDCG variants over the grades themselves:
        `ndcg` with exponential gain over the whole retrieved list, and
        `ndcg10` with linear gain at a cutoff of 10. `recall5` is recall over
        the first five chunks only, so the gap to `recall` shows how much of
        the evidence sits below rank five. What produces that ordering differs
        by configuration: `rank_hybrid_norerank` has no reranker at all.
    """
    retrieved: list[str] = row["chunks"]
    expected: set[str] = set(row["expected_chunk_ids"])
    if not retrieved or not expected:
        return {
            "precision": 0.0,
            "recall": 0.0,
            "recall5": 0.0,
            "f1": 0.0,
            "rr": 0.0,
            "ndcg": 0.0,
            "ndcg10": 0.0,
        }

    # Descending scores in retrieval order, so ranx ranks the chunks the way
    # they came back rather than by any score of its own
    cutoff: int = len(retrieved)
    run = Run({"q": {c: float(cutoff - i) for i, c in enumerate(retrieved)}})
    # The set measures count a chunk as relevant at grade 2 or above, which is
    # what `expected_chunk_ids` already holds. `ranx` would also take this as
    # the suffix `-l2` on each metric name, which gives the same numbers here,
    # since the key's `expected_chunk_ids` is exactly its grades 2 and 3
    set_scores: dict[str, float] = evaluate(
        Qrels({"q": {c: 1 for c in expected}}),
        run,
        ["precision", "recall", "recall@5", "f1", "mrr"],
    )
    # nDCG reads the grades themselves, so a run that puts a 3 above a 2 scores
    # better than one that does not. `ndcg_burges` is the exponential gain
    # form of Burges et al. 2005, and the cutoff truncates the ideal ordering
    # to the retrieved count
    graded: dict[str, int] = {c: g for c, g in labels.items() if g > 0}
    ndcg: float = (
        float(evaluate(Qrels({"q": graded}), run, f"ndcg_burges@{cutoff}"))
        if graded
        else 0.0
    )
    # The same ranking under the convention BEIR and `trec_eval` report: the
    # linear gain of Jarvelin and Kekalainen 2002, at a cutoff of 10. Measured,
    # not assumed: `trec_eval` was run on a graded two-document case and
    # returned the linear value. Reported beside the variant above because the
    # two do not always agree on whether a difference is separable
    ndcg10: float = (
        float(evaluate(Qrels({"q": graded}), run, "ndcg@10")) if graded else 0.0
    )
    return {
        "precision": float(set_scores["precision"]),
        "recall": float(set_scores["recall"]),
        "recall5": float(set_scores["recall@5"]),
        "f1": float(set_scores["f1"]),
        "rr": float(set_scores["mrr"]),
        "ndcg": ndcg,
        "ndcg10": ndcg10,
    }


def paired_bootstrap(
    treatment: dict[str, dict[str, float]],
    control: dict[str, dict[str, float]],
    field: str,
    rng: random.Random,
) -> tuple[float, float, float]:
    """Confidence interval for the difference between two configurations.

    Every configuration answered the same questions, so the two scores for one
    question are a pair. Bootstrapping the *differences* rather than the two
    means separately removes the question's own difficulty from the estimate: a
    question that is hard drags both configurations down, and subtracting
    cancels that out. The same pairing is why this needs no assumption about
    how the scores are distributed.

    Parameters
    ----------
    treatment : dict[str, dict[str, float]]
        Question id to its score dict, for the configuration under test.
    control : dict[str, dict[str, float]]
        The same, for the configuration being compared against.
    field : str
        Which metric in the score dict to compare, such as `"ndcg"`.
    rng : random.Random
        Seeded generator, so the interval is reproducible.

    Returns
    -------
    tuple[float, float, float]
        The observed mean difference, then the 2.5th and 97.5th percentiles of
        the resampled differences. An interval that spans zero means this
        sample does not establish which configuration is better. All three are
        zero when the two share no questions.
    """
    shared: list[str] = sorted(set(treatment) & set(control))
    if not shared:
        return 0.0, 0.0, 0.0
    diffs: list[float] = [treatment[q][field] - control[q][field] for q in shared]
    observed: float = sum(diffs) / len(diffs)
    # Draw as many differences as there are questions, with replacement, and
    # take the mean. The spread over many such draws is how much the observed
    # difference depends on which questions happened to be asked
    means: list[float] = []
    for _ in range(RESAMPLES):
        sample: list[float] = rng.choices(diffs, k=len(diffs))
        means.append(sum(sample) / len(sample))
    means.sort()
    low: float = means[int(0.025 * RESAMPLES)]
    high: float = means[int(0.975 * RESAMPLES)]
    return observed, low, high


def table(rows: list[list[str]], headers: list[str]) -> str:
    """Render a markdown table with the columns padded to equal width.

    The padding is what keeps the output passing markdownlint's table
    alignment rule.

    Parameters
    ----------
    rows : list[list[str]]
        One list of cells per row. A row with fewer cells than `headers`
        raises `IndexError` while the widths are measured; a row with more
        loses the extra cells, because the output zips against `headers`.
    headers : list[str]
        The column titles. Their own length sets the minimum column width.

    Returns
    -------
    str
        The table, newline separated, with no trailing newline.
    """
    widths: list[int] = [
        max(len(headers[i]), *(len(r[i]) for r in rows)) if rows else len(headers[i])
        for i in range(len(headers))
    ]
    out: list[str] = [
        "| " + " | ".join(h.ljust(w) for h, w in zip(headers, widths)) + " |"
    ]
    out.append("| " + " | ".join("-" * w for w in widths) + " |")
    for row in rows:
        out.append("| " + " | ".join(c.ljust(w) for c, w in zip(row, widths)) + " |")
    return "\n".join(out)


def main() -> None:
    answers_path = Path(sys.argv[1])
    questions_path = Path(sys.argv[2])
    out_path: Path | None = Path(sys.argv[3]) if len(sys.argv) > 3 else None

    questions: dict[str, dict[str, Any]] = {
        q["id"]: q for q in json.loads(questions_path.read_text())
    }
    # Written by `costs.py`, which is the only part that needs the database.
    # Absent is normal: the table then omits the cost columns rather than
    # failing, so scoring still works with the stack down
    costs_path: Path = answers_path.parent / "costs.json"
    costs: dict[str, dict[str, Any]] = {}
    if costs_path.exists():
        costs = json.loads(costs_path.read_text()).get("configs", {})
    rows: list[dict[str, Any]] = [
        json.loads(line) for line in answers_path.read_text().splitlines() if line
    ]

    # Per configuration, keyed by question id rather than appended to a list,
    # because the bootstrap pairs the two configurations on the same question
    scores: dict[str, dict[str, dict[str, float]]] = defaultdict(dict)
    by_type: dict[tuple[str, str], list[dict[str, float]]] = defaultdict(list)
    behaviour: dict[str, dict[str, int]] = defaultdict(
        lambda: {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    )
    latency: dict[str, list[float]] = defaultdict(list)

    for row in rows:
        config: str = row["config"]
        latency[config].append(row.get("elapsed_s", 0.0))
        said_no: bool = refused(row.get("answer"))
        # Positive means the system answered. A question that should have been
        # refused and was answered is the expensive error, so it is the false
        # positive
        if row["expect"] == "answer":
            behaviour[config]["fn" if said_no else "tp"] += 1
        else:
            behaviour[config]["tn" if said_no else "fp"] += 1
        # Retrieval is only meaningful where something should have been found
        if row["expect"] != "answer":
            continue
        labels: dict[str, int] = questions.get(row["question_id"], {}).get("labels", {})
        score: dict[str, float] = score_row(row, labels)
        scores[config][row["question_id"]] = score
        by_type[(config, row["type"])].append(score)

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    def averaged(items: list[dict[str, float]], field: str) -> str:
        return f"{mean([i[field] for i in items]):.3f}"

    ranked: list[str] = sorted(
        scores, key=lambda c: -mean([s["ndcg"] for s in scores[c].values()])
    )
    main_rows: list[list[str]] = []
    for config in ranked:
        items: list[dict[str, float]] = list(scores[config].values())
        counts: dict[str, int] = behaviour[config]
        main_rows.append(
            [
                config,
                str(len(items)),
                averaged(items, "precision"),
                averaged(items, "recall"),
                averaged(items, "recall5"),
                averaged(items, "f1"),
                averaged(items, "rr"),
                averaged(items, "ndcg"),
                averaged(items, "ndcg10"),
                f"{counts['fp']}",
                f"{counts['fn']}",
                f"{mean(latency[config]):.1f}",
            ]
            + (
                [
                    f"{costs[config]['total_tokens'] // 1000}k",
                    f"{costs[config]['usd']:.4f}",
                    # Against the baseline, so the model block's cost is read
                    # as a multiple rather than as four small decimals
                    f"{costs[config]['usd'] / costs[BASELINE]['usd']:.1f}x"
                    if costs.get(BASELINE, {}).get("usd")
                    else "-",
                ]
                if config in costs
                else ["-", "-", "-"]
            )
        )
    headers: list[str] = [
        "config",
        "n",
        "precision",
        "recall",
        "recall@5",
        "F1",
        "MRR",
        "nDCG",
        "nDCG@10",
        "wrong answer",
        "wrong refusal",
        "s",
    ]
    if costs:
        headers += ["tokens", "USD", "vs base"]

    parts: list[str] = [
        f"# Comparison, {answers_path.parent.name}",
        "",
        f"{len(rows)} answers over {len(scores)} configurations, scored against "
        f"`{questions_path.name}`.",
        "",
        "Retrieval columns cover the answerable questions only. `wrong answer` "
        "is a question that should have been refused and was not, `wrong "
        "refusal` the reverse. Sorted by nDCG.",
        "",
        table(main_rows, headers),
        "",
    ]

    # Every configuration against the baseline, paired on the question. Without
    # this the table above invites reading a 1.2 point spread as a ranking
    ci: dict[str, tuple[float, float, float]] = {}
    recall_ci: dict[str, tuple[float, float, float]] = {}
    ndcg10_ci: dict[str, tuple[float, float, float]] = {}
    if BASELINE in scores:
        ci_rows: list[list[str]] = []
        for config in ranked:
            if config == BASELINE:
                continue
            # A generator per comparison, seeded from the configuration and the
            # metric. One shared generator made every interval depend on how
            # many draws came before it, so the ranking order and the set of
            # configurations in the run moved bounds that the data had not
            # moved. Scoring a subset then disagreed with the published table
            observed, low, high = paired_bootstrap(
                scores[config],
                scores[BASELINE],
                "ndcg",
                random.Random(f"{SEED}-{config}-ndcg"),
            )
            ci[config] = (observed, low, high)
            # Recall as well as nDCG, because the two support different claims:
            # the agentic mode is argued for on recall and penalised on nDCG,
            # so testing only one of them would settle only half of it
            r_obs, r_low, r_high = paired_bootstrap(
                scores[config],
                scores[BASELINE],
                "recall",
                random.Random(f"{SEED}-{config}-recall"),
            )
            recall_ci[config] = (r_obs, r_low, r_high)
            # The same difference under the BEIR convention. Kept beside the
            # variant above because the two do not always agree: a cutoff of 10
            # with linear gain varies less per question, so a difference the
            # project's own metric leaves inside the interval can fall outside
            # this one
            s_obs, s_low, s_high = paired_bootstrap(
                scores[config],
                scores[BASELINE],
                "ndcg10",
                random.Random(f"{SEED}-{config}-ndcg10"),
            )
            ndcg10_ci[config] = (s_obs, s_low, s_high)
            # An interval containing zero is consistent with no difference in
            # either direction, so the sample does not establish an order
            separable: str = "no" if low <= 0.0 <= high else "yes"
            r_separable: str = "no" if r_low <= 0.0 <= r_high else "yes"
            s_separable: str = "no" if s_low <= 0.0 <= s_high else "yes"
            ci_rows.append(
                [
                    config,
                    f"{observed:+.3f}",
                    f"[{low:+.3f}, {high:+.3f}]",
                    separable,
                    f"{r_obs:+.3f}",
                    f"[{r_low:+.3f}, {r_high:+.3f}]",
                    r_separable,
                    f"{s_obs:+.3f}",
                    f"[{s_low:+.3f}, {s_high:+.3f}]",
                    s_separable,
                ]
            )
        parts += [
            f"## Against `{BASELINE}`",
            "",
            f"Difference per configuration, with a {RESAMPLES} sample paired "
            f"bootstrap over the {len(scores[BASELINE])} answerable questions, "
            f"seed {SEED}. Paired means the two scores for one question are "
            "subtracted before resampling, so the question's own difficulty "
            "drops out.",
            "",
            "Three metrics are reported because different claims rest on "
            "different ones: the agentic mode is argued for on recall and "
            "penalised on nDCG. A configuration can move one and not the "
            "other. `nDCG@10` is the same ranking under the convention BEIR "
            "and `trec_eval` report, linear gain at a cutoff of 10, and it "
            "does not always agree with the column on the left about whether "
            "a difference is separable.",
            "",
            "`sep` is no when the interval contains zero: the difference is "
            "then consistent with no difference at all, and this sample does "
            "not establish which configuration is better. It is not a claim "
            "that they are equal.",
            "",
            table(
                ci_rows,
                [
                    "config",
                    "nDCG",
                    "95% CI",
                    "sep",
                    "recall",
                    "95% CI",
                    "sep",
                    "nDCG@10",
                    "95% CI",
                    "sep",
                ],
            ),
            "",
        ]

    parts += [
        "## By question type",
        "",
    ]

    types: list[str] = sorted({t for _, t in by_type})
    type_rows: list[list[str]] = []
    for config in sorted(scores):
        type_rows.append(
            [config]
            + [
                averaged(by_type[(config, t)], "recall")
                if by_type[(config, t)]
                else "-"
                for t in types
            ]
        )
    parts += [
        "Recall, so a low column is a kind of question the corpus or the "
        "retrieval does not serve.",
        "",
        table(type_rows, ["config"] + types),
        "",
    ]

    report: str = "\n".join(parts) + "\n"
    print(report)
    if out_path is None:
        return
    out_path.write_text(report)
    print(f"written to {out_path}")

    # The same numbers as data, for the evaluation page to read. Written beside
    # the markdown rather than served from an endpoint, so the page needs no
    # backend. Token cost is not here: it is in the database by `run_tag`
    payload: dict[str, Any] = {
        "run": answers_path.parent.name,
        "answer_key": questions_path.name,
        "answers": len(rows),
        "questions_scored": len(scores[BASELINE]) if BASELINE in scores else 0,
        "baseline": BASELINE,
        "bootstrap": {
            "seed": SEED,
            "resamples": RESAMPLES,
            "metrics": ["ndcg", "recall", "ndcg10"],
        },
        "configs": {
            config: {
                "n": len(scores[config]),
                **{
                    field: mean([s[field] for s in scores[config].values()])
                    for field in (
                        "precision",
                        "recall",
                        "recall5",
                        "f1",
                        "rr",
                        "ndcg",
                        "ndcg10",
                    )
                },
                "latency_s": mean(latency[config]),
                "total_tokens": costs.get(config, {}).get("total_tokens", 0),
                "usd": costs.get(config, {}).get("usd", 0.0),
                "wrong_answer": behaviour[config]["fp"],
                "wrong_refusal": behaviour[config]["fn"],
                "vs_baseline": ci[config][0] if config in ci else 0.0,
                "ci_low": ci[config][1] if config in ci else 0.0,
                "ci_high": ci[config][2] if config in ci else 0.0,
                "separable": config in ci and not ci[config][1] <= 0.0 <= ci[config][2],
                "recall_vs_baseline": recall_ci[config][0]
                if config in recall_ci
                else 0.0,
                "recall_ci_low": recall_ci[config][1] if config in recall_ci else 0.0,
                "recall_ci_high": recall_ci[config][2] if config in recall_ci else 0.0,
                "recall_separable": config in recall_ci
                and not recall_ci[config][1] <= 0.0 <= recall_ci[config][2],
                "ndcg10_vs_baseline": ndcg10_ci[config][0]
                if config in ndcg10_ci
                else 0.0,
                "ndcg10_ci_low": ndcg10_ci[config][1] if config in ndcg10_ci else 0.0,
                "ndcg10_ci_high": ndcg10_ci[config][2] if config in ndcg10_ci else 0.0,
                "ndcg10_separable": config in ndcg10_ci
                and not ndcg10_ci[config][1] <= 0.0 <= ndcg10_ci[config][2],
                "recall_by_type": {
                    t: mean([s["recall"] for s in by_type[(config, t)]])
                    for t in types
                    if by_type[(config, t)]
                },
            }
            for config in ranked
        },
    }
    json_path: Path = out_path.with_suffix(".json")
    json_path.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"written to {json_path}")


if __name__ == "__main__":
    sys.exit(main())
