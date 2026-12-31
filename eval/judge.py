"""Score the generation tier of a finished run with RAGAS.

Tier 2 measures which chunks came back. It cannot separate configurations that
retrieve the same chunks and then write different answers from them, which is
nine of the seventeen in this ablation: the three prompts, the three
temperatures and the three models retrieve 38 to 42 of 50 question pools
identically. This reads the stored answers and judges the answers themselves.

Four reference-free metrics, since there are no reference answers:

    Faithfulness          are the answer's claims supported by the context
    AnswerRelevancy       does the answer address the question
    ContextRelevance      was the retrieved context relevant to the question
    ResponseGroundedness  is the answer grounded in the context

Faithfulness has to be read next to a retrieval metric. An answer that
faithfully says it does not know scores perfectly, which is why only questions
whose `expect` is `answer` are judged here and the refusals are left to the
refusal rate in `report.py`.

`answers.jsonl` stores chunk **ids**, not chunk text, so the context is joined
back from the `chunks` table. That join is the only reason this needs the
database; everything else is offline over the stored file.

Resumable: every finished row is appended to `judge-<model>.jsonl` as it
completes, and
a rerun skips what is already there. The run costs money, so an interruption
must not mean paying twice.

    uv run python judge.py run-ablation-20261229-2109
    uv run python judge.py run-ablation-20261229-2109 --model gpt-4.1-mini
    uv run python judge.py run-ablation-20261229-2109 --only baseline,temp_09
    uv run python judge.py run-ablation-20261229-2109 --limit 5

Each judge writes `judge-<model>.jsonl` and `judge-<model>.json`, so the same
run can be scored by two graders and their agreement reported, the way the
answer key was built from two.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI, OpenAI
from ragas.embeddings.base import embedding_factory
from ragas.llms import llm_factory
from ragas.metrics.collections import (
    AnswerRelevancy,
    ContextRelevance,
    Faithfulness,
    ResponseGroundedness,
)

ROOT: Path = Path(__file__).resolve().parent.parent

# The judge must not be one of the models under test, or it grades its own
# output, and it must be one model for every configuration, or a quality
# difference cannot be told apart from a grader difference. `gpt-6-luna` is
# in neither role, and unlike the GPT-4 family it is not scheduled for
# shutdown on 14 January 2027
JUDGE_MODEL = "gpt-6-luna"
EMBEDDING_MODEL = "text-embedding-3-small"

# Faithfulness checks the answer in two calls: one that splits it into atomic
# statements, then one that returns a verdict and a written reason for each.
# The second reply therefore grows with answer length, RAGAS caps it at 1024
# by default, and `instructor` raises on a truncated reply instead of retrying
# it, since a retry at the same ceiling fails identically. Long answers failed
# for that reason alone. 4096 is RAGAS's own recommendation. On a model it
# classifies as reasoning, `gpt-6-luna` included, this budget also has to
# cover the reasoning tokens
JUDGE_MAX_TOKENS = 4096

# The judges cannot be made to share a temperature. RAGAS forces 1.0 on a
# model it reads as reasoning and leaves 0.01 on one it does not, and OpenAI's
# own guidance for GPT-6 is to omit the parameter rather than set it. A seed is
# the only reproducibility lever the API offers, documented as best effort with
# determinism explicitly not guaranteed. The run's date, so a later re-judge
# reads as a different measurement rather than a silent one
JUDGE_SEED = 20261231

# Concurrency against the OpenAI account, not against the backend. Each scored
# answer is several calls, since Faithfulness decomposes it into claims first
CONCURRENCY = 8


def api_key() -> str:
    """Read the key from the mounted secret, the env, or fail loudly.

    The file wins over the environment, so a container that mounts the
    secret does not also need the variable set.

    Returns
    -------
    str
        The OpenAI key, stripped of surrounding whitespace.

    Raises
    ------
    SystemExit
        When neither `secrets/openai_api_key` nor `OPENAI_API_KEY` is set.
    """
    secret: Path = ROOT / "secrets" / "openai_api_key"
    if secret.is_file():
        return secret.read_text().strip()
    key: str | None = os.environ.get("OPENAI_API_KEY")
    if not key:
        sys.exit("No OPENAI_API_KEY: set it, or create secrets/openai_api_key")
    return key


def chunk_text(ids: set[str]) -> dict[str, str]:
    """Fetch the text of every chunk the run cited.

    Reaches the database through `docker compose exec db psql`, the same way
    `costs.py` does, so this needs no connection string and no database driver
    in this virtual environment.

    Parameters
    ----------
    ids
        Chunk ids, as they appear in `answers.jsonl`.

    Returns
    -------
    dict of str to str
        Chunk id to its content, newlines flattened to spaces so one row of
        psql output is one chunk.

    Raises
    ------
    RuntimeError
        If psql cannot be reached, or returns fewer chunks than were asked
        for, since a missing chunk would silently shorten a context.
    """
    # A configuration that retrieves nothing, `rank_none`, reaches this with an
    # empty set, and `IN ()` is a syntax error rather than an empty result. The
    # caller wants no chunks back, which is what an empty mapping says
    if not ids:
        return {}
    # psql takes no bind parameters from the command line. These are uuids
    # straight out of the database, so they are validated rather than quoted
    for cid in ids:
        if not all(c in "0123456789abcdef-" for c in cid):
            raise RuntimeError(f"not a chunk id: {cid!r}")
    joined: str = ",".join(f"'{cid}'" for cid in sorted(ids))
    sql: str = (
        "SELECT id::text, replace(replace(content, chr(10), ' '), chr(13), ' ') "
        f"FROM chunks WHERE id::text IN ({joined});"
    )
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "db",
            "psql",
            "-U",
            "postgres",
            "-d",
            "app",
            "-t",
            "-A",
            "-F",
            "\t",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"psql failed, is the stack up?\n{result.stderr.strip()[:400]}"
        )
    text: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "\t" in line:
            cid, content = line.split("\t", 1)
            text[cid] = content
    missing: set[str] = ids - set(text)
    if missing:
        raise RuntimeError(
            f"{len(missing)} chunks are in the run but not in the database, "
            f"first: {sorted(missing)[0]}"
        )
    return text


def resolved_settings(model: str) -> dict[str, Any]:
    """Report what RAGAS will actually send for this judge model.

    RAGAS rewrites model arguments per model: a name it reads as a reasoning
    model has `max_tokens` renamed to `max_completion_tokens`, `temperature`
    forced to 1.0 and `top_p` dropped, while a name it does not keeps all
    three. Two judges configured identically therefore do not necessarily run
    identically, which is worth recording next to the scores rather than
    discovering later.

    Constructing the client sends no request, so this needs no real key and
    costs nothing.

    Parameters
    ----------
    model
        The judge model id.

    Returns
    -------
    dict
        The arguments as RAGAS resolves them, plus the seed, which the mapping
        passes through untouched.
    """
    # Not a credential: the client is built only so the mapping can be read
    # back, and no request is ever made with it
    probe = llm_factory(
        model,
        provider="openai",
        client=OpenAI(api_key="unused-no-request-is-made"),
        max_tokens=JUDGE_MAX_TOKENS,
        seed=JUDGE_SEED,
    )
    return dict(probe._map_openai_params())


async def score_one(
    row: dict[str, Any],
    contexts: list[str],
    scorers: dict[str, Any],
    limit: asyncio.Semaphore,
) -> dict[str, Any]:
    """Run every metric over one stored answer.

    Each metric is awaited separately rather than gathered, because they share
    one judge model and one account: the semaphore is what bounds concurrency,
    and nesting a gather inside it would let one row use four slots.

    Parameters
    ----------
    row
        One record from `answers.jsonl`.
    contexts
        The text of the chunks that answer was written from.
    scorers
        Metric name to an instantiated RAGAS metric.
    limit
        Bounds how many answers are judged at once.

    Returns
    -------
    dict
        The row's identifiers and one float per metric. A metric that produced
        no value is recorded as None rather than dropped, so a gap is visible,
        and which kind of gap it is appears in one of two keys: `undefined`
        lists metrics with nothing to measure against, `error` holds the first
        real failure.
    """
    out: dict[str, Any] = {
        "config": row["config"],
        "question_id": row["question_id"],
        "type": row["type"],
    }
    async with limit:
        for name, scorer in scorers.items():
            kwargs: dict[str, Any] = {
                "user_input": row["question"],
                "response": row["answer"],
                "retrieved_contexts": contexts,
            }
            # Each metric takes only the fields it declares, and passing one
            # it does not accept is a TypeError rather than an ignored kwarg
            accepted = scorer.ascore.__annotations__
            try:
                result = await scorer.ascore(
                    **{k: v for k, v in kwargs.items() if k in accepted}
                )
                out[name] = float(result.value)
            except Exception as exc:  # noqa: BLE001
                out[name] = None
                # A metric with nothing to measure against and a metric that
                # broke are not the same outcome, and flattening both into
                # `error` makes a correct N/A indistinguishable from a defect.
                # `rank_none` retrieves no chunks by design, so faithfulness
                # there has no defined value rather than a failed one
                if "retrieved_contexts is missing" in str(exc):
                    out.setdefault("undefined", []).append(name)
                else:
                    out.setdefault("error", f"{name}: {exc}"[:200])
    return out


def summarise(
    rows: list[dict[str, Any]],
    metrics: list[str],
    judge_model: str,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Average each metric per configuration.

    Parameters
    ----------
    rows
        Everything in this judge's `judge-<model>.jsonl`.
    metrics
        The metric names to average.
    judge_model
        The model that produced these grades, recorded in the output so a
        second judge's file is never mistaken for the same measurement.
    settings
        What the judge was actually called with, as RAGAS resolved it rather
        than as it was requested. RAGAS rewrites these per model, so two runs
        that look identically configured are not necessarily comparable, and
        recording the resolved values is what makes that visible.

    Returns
    -------
    dict
        `configs` mapping each configuration to its means, the number of
        answers behind each mean, and counts of undefined and failed metrics,
        plus the judge model and its resolved settings.
    """
    configs: dict[str, dict[str, Any]] = {}
    for row in rows:
        configs.setdefault(row["config"], {"answers": 0, "errors": 0, "undefined": 0})
        configs[row["config"]]["answers"] += 1
        # Counted apart, because an undefined metric is a correct outcome and
        # an errored one is not
        if row.get("error"):
            configs[row["config"]]["errors"] += 1
        if row.get("undefined"):
            configs[row["config"]]["undefined"] += 1
    for config, summary in configs.items():
        for metric in metrics:
            scored: list[float] = [
                r[metric]
                for r in rows
                if r["config"] == config and r.get(metric) is not None
            ]
            summary[metric] = round(sum(scored) / len(scored), 4) if scored else None
            summary[f"{metric}_n"] = len(scored)
    return {
        "judge_model": judge_model,
        "judge_settings": settings,
        "configs": configs,
    }


async def main() -> int:
    """Judge a run's answers and write `judge-<model>.jsonl` and its summary.

    Returns
    -------
    int
        0 when every answer was scored, 1 when any metric failed, so a
        partial run is visible to a shell rather than only in the output.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", help="the run directory under eval/runs/")
    parser.add_argument("--only", help="comma separated configurations")
    parser.add_argument("--limit", type=int, help="first N answers, to try it")
    parser.add_argument(
        "--model",
        default=JUDGE_MODEL,
        help=f"the judge model, default {JUDGE_MODEL}. Each judge writes its "
        "own files, so two judges can score the same run and be compared",
    )
    args = parser.parse_args()
    judge_model: str = args.model

    run_dir: Path = ROOT / "eval" / "runs" / args.run
    answers_path: Path = run_dir / "answers.jsonl"
    if not answers_path.is_file():
        sys.exit(f"no answers at {answers_path}")

    rows: list[dict[str, Any]] = [
        json.loads(line)
        for line in answers_path.read_text().splitlines()
        if line.strip()
    ]
    # A refusal that correctly refuses is faithful by construction, so judging
    # it would reward refusing everything. The refusal rate measures that
    rows = [r for r in rows if r["expect"] == "answer"]
    if args.only:
        wanted: set[str] = {c.strip() for c in args.only.split(",")}
        rows = [r for r in rows if r["config"] in wanted]
    if args.limit:
        rows = rows[: args.limit]

    # Named after the judge, so scoring the same run with a second grader
    # neither overwrites the first nor mixes two graders into one mean
    out_path: Path = run_dir / f"judge-{judge_model}.jsonl"
    done: set[tuple[str, str]] = set()
    if out_path.is_file():
        for line in out_path.read_text().splitlines():
            if line.strip():
                prev = json.loads(line)
                done.add((prev["config"], prev["question_id"]))
    todo: list[dict[str, Any]] = [
        r for r in rows if (r["config"], r["question_id"]) not in done
    ]
    print(f"{len(rows)} answers, {len(done)} already judged, {len(todo)} to do")
    if not todo:
        print("nothing to do")

    if todo:
        ids: set[str] = {cid for r in todo for cid in r["chunks"]}
        print(f"fetching {len(ids)} chunks")
        text: dict[str, str] = chunk_text(ids)

        key: str = api_key()
        llm = llm_factory(
            judge_model,
            provider="openai",
            client=OpenAI(api_key=key),
            max_tokens=JUDGE_MAX_TOKENS,
            seed=JUDGE_SEED,
        )
        embeddings = embedding_factory(
            provider="openai",
            model=EMBEDDING_MODEL,
            client=AsyncOpenAI(api_key=key),
        )
        scorers: dict[str, Any] = {
            "faithfulness": Faithfulness(llm=llm),
            "answer_relevancy": AnswerRelevancy(llm=llm, embeddings=embeddings),
            "context_relevance": ContextRelevance(llm=llm),
            "response_groundedness": ResponseGroundedness(llm=llm),
        }

        limit = asyncio.Semaphore(CONCURRENCY)
        tasks = [
            score_one(r, [text[cid] for cid in r["chunks"]], scorers, limit)
            for r in todo
        ]
        # Appended as each finishes, so an interrupted run keeps what it paid
        # for rather than losing the batch
        with out_path.open("a") as handle:
            for n, task in enumerate(asyncio.as_completed(tasks), 1):
                scored: dict[str, Any] = await task
                handle.write(json.dumps(scored) + "\n")
                handle.flush()
                if n % 25 == 0 or n == len(tasks):
                    print(f"  {n}/{len(tasks)}")

    everything: list[dict[str, Any]] = [
        json.loads(line) for line in out_path.read_text().splitlines() if line.strip()
    ]
    metrics: list[str] = [
        "faithfulness",
        "answer_relevancy",
        "context_relevance",
        "response_groundedness",
    ]
    summary: dict[str, Any] = summarise(
        everything, metrics, judge_model, resolved_settings(judge_model)
    )
    summary_path: Path = run_dir / f"judge-{judge_model}.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    failed: int = sum(1 for r in everything if r.get("error"))
    print(f"wrote {summary_path}, {len(everything)} answers, {failed} errors")
    for config, s in sorted(summary["configs"].items()):
        print(f"  {config:24s} " + "  ".join(f"{m}={s[m]}" for m in metrics))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
