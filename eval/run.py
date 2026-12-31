"""Run the question set against every configuration and record the answers.

Talks to the backend over HTTP, so it exercises the same path a user does
rather than calling retrieval as a library. A bug in the route layer stays
visible.

The configurations come from one config file, and that file is copied into the
run directory before the first question is asked. The copy is what the
comparison table cites, so editing the original later cannot rewrite the
history of a finished run.

The run name is an argument rather than part of the config, so the config says
what is run and the name says which run it is. Left out, the name is built
from the config's `batch` label and the time, which is why a fresh run cannot
silently continue an older one.

    uv run python run.py configs/ablation.json            # run-ablation-20261230-2230
    uv run python run.py configs/ablation.json run-ablation-20261229-2109
    uv run python run.py configs/ablation.json --only baseline

Resumable: each answer is appended to answers.jsonl as it arrives, and naming
a run that already exists skips every question it has already recorded.
"""

import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def git_commit() -> str:
    """The commit of this checkout, with a marker when the tree is dirty.

    Recorded in the run's `config.json`, so a result can be traced back to
    the code that produced it. It describes the repository the runner was
    started from, which is not necessarily the code inside the running
    backend container.

    Returns
    -------
    str
        The short hash, suffixed `-dirty` when `git status --porcelain`
        reports anything. `unknown` when git is missing, times out, or the
        directory is not a repository.
    """
    try:
        head: str = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        dirty: str = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        return f"{head}-dirty" if dirty else head
    except Exception:
        return "unknown"


def post(url: str, body: dict[str, Any], timeout: int = 300) -> dict[str, Any]:
    """POST json, return the parsed reply.

    Parameters
    ----------
    url : str
        The full URL to post to.
    body : dict[str, Any]
        Serialised to JSON as the request body.
    timeout : int, optional
        Seconds to wait for the reply, 300 by default.

    Returns
    -------
    dict[str, Any]
        The decoded JSON reply.

    Raises
    ------
    urllib.error.HTTPError
        For any non-2xx status. Not handled here: `main` catches it so one
        failed question does not end the run.
    """
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def configs_from(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Merge each named override onto the baseline.

    Parameters
    ----------
    config : dict[str, Any]
        A run config, holding `baseline` and optionally `configs`.

    Returns
    -------
    dict[str, dict[str, Any]]
        One complete parameter set per configuration, with the untouched
        baseline included under the name `baseline`. An entry in `configs`
        called `baseline` replaces it rather than adding to it.

    Raises
    ------
    KeyError
        When the config has no `baseline`. Every other key is optional.
    """
    baseline: dict[str, Any] = config["baseline"]
    merged: dict[str, dict[str, Any]] = {"baseline": dict(baseline)}
    for name, override in config.get("configs", {}).items():
        merged[name] = {**baseline, **override}
    return merged


def main() -> None:
    # `argparse` rather than positions, because the run name is optional and a
    # second optional position would be indistinguishable from `--only`: both
    # are bare strings, and a parser fills positions from the left
    parser = argparse.ArgumentParser(
        description="Run the question set against every configuration."
    )
    parser.add_argument("config", type=Path, help="the config file to read")
    parser.add_argument(
        "name",
        nargs="?",
        help=(
            "the run directory under eval/runs/. Naming one that exists resumes "
            "it. Left out, a name is built from the config's `batch` label and "
            "the time, so a fresh run cannot land in an older one"
        ),
    )
    parser.add_argument(
        "--only", help="run this one configuration rather than all of them"
    )
    args: argparse.Namespace = parser.parse_args()

    config: dict[str, Any] = json.loads(args.config.read_text())
    # The config's `batch` says what is being run, the timestamp says which run
    # it is. Local time, because a person reads this name in `eval/runs/`
    run_name: str = args.name or (
        f"run-{config.get('batch', 'run')}-{datetime.now():%Y%m%d-%H%M}"
    )
    only: str | None = args.only

    base_url: str = config.get("backend_url", "http://localhost:5000")
    questions: list[dict[str, Any]] = json.loads(
        (ROOT / config["questions"]).read_text()
    )
    if config.get("limit"):
        questions = questions[: config["limit"]]
    runs: dict[str, dict[str, Any]] = configs_from(config)
    if only:
        runs = {only: runs[only]}

    run_dir: Path = ROOT / "eval" / "runs" / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    answers_path: Path = run_dir / "answers.jsonl"

    # Frozen before the first question, so a later edit cannot rewrite history
    snapshot: Path = run_dir / "config.json"
    if not snapshot.is_file():
        snapshot.write_text(
            json.dumps(
                {
                    "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "git_commit": git_commit(),
                    "config": config,
                    "resolved_configs": runs,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )
        print(f"froze config to {snapshot.relative_to(ROOT)}")

    done: set[tuple[str, str]] = set()
    if answers_path.is_file():
        for line in answers_path.read_text().splitlines():
            if line.strip():
                row: dict[str, Any] = json.loads(line)
                done.add((row["config"], row["question_id"]))
        print(f"resuming, {len(done)} answers already recorded")

    todo: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
        (name, settings, question)
        for name, settings in runs.items()
        for question in questions
        if (name, question["id"]) not in done
    ]
    print(
        f"{len(todo)} answers to generate "
        f"({len(runs)} configs x {len(questions)} questions)"
    )

    started: float = time.time()
    with answers_path.open("a") as out:
        for index, (name, settings, question) in enumerate(todo, 1):
            body: dict[str, Any] = {
                "question": question["question"],
                "run_tag": f"{run_name}/{name}",
                **{k: v for k, v in settings.items() if k != "note"},
                **question.get("scope", {}),
            }
            began: float = time.time()
            try:
                reply: dict[str, Any] = post(f"{base_url}/chat", body)
            except urllib.error.HTTPError as error:
                detail: str = error.read()[:200].decode(errors="replace")
                print(
                    f"  [{index}/{len(todo)}] {name}/{question['id']} "
                    f"FAILED {error.code}: {detail}"
                )
                continue
            row = {
                "config": name,
                "question_id": question["id"],
                "type": question["type"],
                "expect": question["expect"],
                "question": question["question"],
                "answer": reply.get("answer"),
                "citations": reply.get("citations"),
                # `/chat` calls them sources, in the order their [S1] labels
                # used, so this list is the ranking the metrics score
                "chunks": [s.get("chunk_id") for s in reply.get("sources", [])],
                "expected_chunk_ids": question.get("expected_chunk_ids", []),
                "elapsed_s": round(time.time() - began, 2),
            }
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            rate: float = (time.time() - started) / index
            left: float = (len(todo) - index) * rate / 60
            print(
                f"  [{index}/{len(todo)}] {name}/{question['id']} "
                f"{row['elapsed_s']}s  ~{left:.0f} min left"
            )

    print(f"\ndone, answers in {answers_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
