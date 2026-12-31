"""Grade the same pools a second time with a Claude model.

A single judge decides the answer key on its own, and a judge that is lenient
in one direction has nobody to correct it. This grades every pooled passage a
second time with a model from a different family, so the two judges fail
differently and a disagreement is visible rather than silent.

The rubric is imported from `pool_and_label`, not copied, so both judges read
exactly the same wording and any difference between them is the model.

Requests go through the Message Batches API, which costs half as much as the
same calls made one at a time and suits work that nobody is waiting on. A
batch cannot set `fallbacks`, so a refusal is handled here instead.

Run it after `pool_and_label.py`, then merge the two with `merge_labels.py`:

    uv run python -u label_claude.py questions.json labels.claude.json

Only `question` and `scope` are read from that file, because the pool is
rebuilt from the database here rather than taken from the first judge's
output. Both judges still saw the same 1113 passages: the index does not
change between the two runs, so pooling returns the same candidates.
"""

import json
import sys
import time
from pathlib import Path
from typing import Any

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages import MessageBatch, MessageBatchRequestCounts
from anthropic.types.messages.batch_create_params import Request

from pool_and_label import GRADING_PROMPT, build_pool, parse_grade

# Thinking cannot be turned off on this model and its tokens count towards
# `max_tokens`, so the ceiling has to be far above the two lines of visible
# output the rubric asks for, or the reply is truncated before the grade
MAX_TOKENS = 2000

# The judge reads one short passage against one short question. Effort buys
# depth on hard reasoning, which this is not, and it is billed as output
EFFORT = "low"

MODEL = "claude-opus-5-6"


def api_key() -> str:
    """Read the key from the mounted secret, the env, or fail loudly.

    Returns
    -------
    str
        The Anthropic API key.
    """
    import os

    secret: Path = (
        Path(__file__).resolve().parent.parent / "secrets" / "anthropic_api_key"
    )
    if secret.is_file():
        return secret.read_text().strip()
    key: str | None = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("No ANTHROPIC_API_KEY: set it, or create secrets/anthropic_api_key")
    return key


def grade_of(message: Any) -> tuple[int, str]:
    """Read the grade and reason out of one batch result's message.

    Parameters
    ----------
    message : Any
        The `Message` a succeeded batch result carries.

    Returns
    -------
    tuple[int, str]
        The grade and the reason. A refusal grades 0 with the refusal named,
        which keeps the passage out of the key rather than letting an
        ungraded one in.
    """
    if message.stop_reason == "refusal":
        category: str | None = getattr(message.stop_details, "category", None)
        return 0, f"refused by a safety classifier, category {category}"
    # Thinking blocks come back alongside the text block and are empty unless
    # display is asked for, so the answer is the first text block
    text: str = next((b.text for b in message.content if b.type == "text"), "")
    return parse_grade(text)


def build_requests(
    questions: list[dict[str, Any]],
) -> tuple[list[Request], dict[str, str]]:
    """Pool every answerable question and turn each passage into a request.

    Parameters
    ----------
    questions : list[dict[str, Any]]
        The question set, as `pool_and_label` writes it.

    Returns
    -------
    tuple[list[Request], dict[str, str]]
        The batch requests, and a map from each request's `custom_id` back to
        the question id it belongs to.
    """
    requests: list[Request] = []
    owner: dict[str, str] = {}
    for item in questions:
        if item.get("expect") == "refuse":
            continue
        pool: dict[str, dict[str, Any]] = build_pool(
            item["question"], item.get("scope", {})
        )
        for chunk_id, hit in pool.items():
            custom_id: str = f"{item['id']}--{chunk_id}"
            owner[custom_id] = item["id"]
            requests.append(
                Request(
                    custom_id=custom_id,
                    params=MessageCreateParamsNonStreaming(
                        model=MODEL,
                        max_tokens=MAX_TOKENS,
                        # No temperature: this model rejects the parameter
                        output_config={"effort": EFFORT},
                        messages=[
                            {
                                "role": "user",
                                "content": GRADING_PROMPT.format(
                                    question=item["question"],
                                    passage=hit["content"][:4000],
                                ),
                            }
                        ],
                    ),
                )
            )
        print(f"{item['id']:5} pooled {len(pool):3}")
    return requests, owner


def main() -> None:
    questions_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    # Holds the batch id between runs, so an interrupted poll collects the
    # results that were already paid for instead of submitting them again
    state_path: Path = out_path.with_suffix(".batch.json")

    client = anthropic.Anthropic(api_key=api_key())
    questions: list[dict[str, Any]] = json.loads(questions_path.read_text())

    if state_path.is_file():
        state: dict[str, Any] = json.loads(state_path.read_text())
        batch_id: str = state["batch_id"]
        owner: dict[str, str] = state["owner"]
        print(f"resuming batch {batch_id}, {len(owner)} requests")
    else:
        requests, owner = build_requests(questions)
        print(f"\nsubmitting {len(requests)} requests to {MODEL}")
        batch: MessageBatch = client.messages.batches.create(requests=requests)
        batch_id = batch.id
        state_path.write_text(
            json.dumps({"batch_id": batch_id, "owner": owner}, indent=2) + "\n"
        )
        print(f"batch {batch_id}, state in {state_path}")

    while True:
        batch = client.messages.batches.retrieve(batch_id)
        if batch.processing_status == "ended":
            break
        counts: MessageBatchRequestCounts = batch.request_counts
        print(
            f"  {batch.processing_status}: {counts.processing} processing, "
            f"{counts.succeeded} done, {counts.errored} errored"
        )
        time.sleep(60)

    print(
        f"ended: {batch.request_counts.succeeded} succeeded, "
        f"{batch.request_counts.errored} errored"
    )

    grades: dict[str, dict[str, int]] = {}
    reasons: dict[str, dict[str, str]] = {}
    failed: list[str] = []
    for result in client.messages.batches.results(batch_id):
        question_id: str | None = owner.get(result.custom_id)
        if question_id is None:
            continue
        chunk_id: str = result.custom_id.split("--", 1)[1]
        if result.result.type != "succeeded":
            failed.append(result.custom_id)
            continue
        grade, reason = grade_of(result.result.message)
        grades.setdefault(question_id, {})[chunk_id] = grade
        reasons.setdefault(question_id, {})[chunk_id] = reason

    for item in questions:
        item_grades: dict[str, int] = grades.get(item["id"], {})
        item["labels"] = item_grades
        item["reasons"] = reasons.get(item["id"], {})
        item["expected_chunk_ids"] = sorted(
            cid for cid, g in item_grades.items() if g >= 2
        )
        item["pool_size"] = len(item_grades)
        item["judge"] = MODEL
    out_path.write_text(json.dumps(questions, indent=2, ensure_ascii=False) + "\n")

    graded: int = sum(len(g) for g in grades.values())
    in_key: int = sum(len(q["expected_chunk_ids"]) for q in questions)
    print(f"\n{graded} passages graded, {in_key} in the key, written to {out_path}")
    if failed:
        print(f"{len(failed)} requests did not succeed, first few: {failed[:5]}")


if __name__ == "__main__":
    sys.exit(main())
