"""Build graded relevance labels for the question set.

Follows the pooling method used to build IR test collections: every
retrieval mode contributes its top results, the union is the pool, and each
pooled chunk is graded on its own. Grading never sees a chunk's rank or
which mode found it, so no mode is favoured by the labels it will later be
scored against.

Grades follow the 0 to 3 scale used by UMBRELA in TREC 2024 RAG.
`expected_chunk_ids` is every chunk graded 2 or 3.

The judge is a model, which is cheaper than hand labelling and correlates
well with human judgements, but it grades more leniently than a person. A
sample was checked by hand and came in below its own agreement threshold,
with every disagreement in the lenient direction. See METHODOLOGY.md for the
references and SPOTCHECK.md for the sheet.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

BASE = "http://localhost:5000"
# Depth beats breadth for a pool: three modes at 20 reach further into the
# corpus than four at 10, and skip the reranker, which only reorders chunks
# these modes already surfaced and runs 20x slower without a GPU
POOL_DEPTH = 20
MODES: list[dict[str, Any]] = [
    {"retrieval_mode": "dense", "rerank": False},
    {"retrieval_mode": "keyword", "rerank": False},
    {"retrieval_mode": "hybrid", "rerank": False},
]

# Graded relevance judgements are highly sensitive to the wording of this
# prompt, more so than to the size of the model behind it (Arabzadeh and
# Clarke, SIGIR 2025). The earlier version of this rubric asked for a bare
# digit and said nothing about truncation, and a blind second grader put 4 of
# 26 sampled passages out of the answer key that it had let in, every one of
# them a passage that carried the right heading and stopped before the answer.
# The three additions below target that: say what the passages look like,
# refuse credit for topic alone, and make the grader state its reading first
GRADING_PROMPT = """You are grading how well a passage answers a student's question about their course material.

3 = the passage directly and fully answers the question
2 = the passage answers part of the question, or answers it indirectly
1 = the passage is on the same topic but does not answer the question
0 = the passage is unrelated to the question

Grade only what the passage actually states. These passages are extracted
from lecture slides and are frequently cut off mid-sentence, and formulas are
often missing or mangled. A passage that introduces the right subject, sits
under the right heading, or sets up a derivation but stops before stating the
answer is a 1, not a 2. Do not use your own knowledge of the subject to fill
a gap the passage leaves, and do not reward a passage for being on the right
topic. Ignore how well written it is, how long it is, and whether other
passages might be better.

QUESTION
{question}

PASSAGE
{passage}

Answer in exactly two lines:
REASON: <one sentence on what the passage does or does not state>
GRADE: <0, 1, 2 or 3>"""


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
    secret: Path = Path(__file__).resolve().parent.parent / "secrets" / "openai_api_key"
    if secret.is_file():
        return secret.read_text().strip()
    key: str | None = os.environ.get("OPENAI_API_KEY")
    if not key:
        sys.exit("No OPENAI_API_KEY: set it, or create secrets/openai_api_key")
    return key


def search(
    question: str, scope: dict[str, Any], mode: dict[str, Any]
) -> list[dict[str, Any]]:
    """Run one retrieval mode and return its ranked chunks.

    `normalize_query` is forced off, so the pool does not depend on a query
    rewrite that varies between calls.

    Parameters
    ----------
    question : str
        The question, sent verbatim.
    scope : dict[str, Any]
        Course or edition filters. Merged in after the defaults, so a key
        it shares with them wins.
    mode : dict[str, Any]
        One entry of `MODES`, naming `retrieval_mode` and `rerank`.

    Returns
    -------
    list[dict[str, Any]]
        The hits as `/search` returns them, at most `POOL_DEPTH` of them,
        in rank order.
    """
    body: dict[str, Any] = {
        "question": question,
        "normalize_query": False,
        "top_k": POOL_DEPTH,
        **mode,
        **scope,
    }
    request = urllib.request.Request(
        f"{BASE}/search",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)


def build_pool(question: str, scope: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Union the top results of every mode, keyed by chunk id.

    A chunk that more than one mode returns keeps the hit from the first
    mode in `MODES` that found it, rather than a combined one.

    Parameters
    ----------
    question : str
        The question to pool candidates for.
    scope : dict[str, Any]
        Course or edition filters, passed to every search unchanged.

    Returns
    -------
    dict[str, dict[str, Any]]
        Every candidate, keyed by `chunk_id`. Insertion order follows
        `MODES` and the rank within each, not relevance across modes.
    """
    pool: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        for hit in search(question, scope, mode):
            pool.setdefault(hit["chunk_id"], hit)
    return pool


def grade(question: str, passage: str, key: str, model: str) -> tuple[int, str]:
    """Ask the model for one relevance grade, 0 to 3, and its reading.

    Parameters
    ----------
    question : str
        The question being graded against.
    passage : str
        The chunk's text, truncated to what the rubric can act on.
    key : str
        The OpenAI API key.
    model : str
        The model id to grade with.

    Returns
    -------
    tuple[int, str]
        The grade and the one-sentence reason behind it.
    """
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": GRADING_PROMPT.format(
                    question=question, passage=passage[:4000]
                ),
            }
        ],
        # Room for the reason as well as the digit. The reason is what makes
        # the grader read the passage before committing to a number, and it
        # is kept so a label can be argued with later
        "max_tokens": 120,
        "temperature": 0,
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        text: str = json.load(response)["choices"][0]["message"]["content"].strip()
    return parse_grade(text)


def parse_grade(text: str) -> tuple[int, str]:
    """Read the grade and the reason out of a two-line reply.

    The grade is taken from the `GRADE:` line rather than from the first digit
    in the reply. The reason is written first and this course material is full
    of digits, so a reason opening "3D reconstruction ..." would otherwise be
    read as a grade of 3.

    Parameters
    ----------
    text : str
        The model's reply.

    Returns
    -------
    tuple[int, str]
        The grade, and the reason if one was given. An unreadable reply grades
        0, which keeps the passage out of the answer key rather than letting
        an unparsed one in.
    """
    grade: int = 0
    reason: str = ""
    for line in text.splitlines():
        stripped: str = line.strip()
        if stripped.upper().startswith("GRADE:"):
            digits: list[str] = [c for c in stripped[6:] if c in "0123"]
            if digits:
                grade = int(digits[0])
        elif stripped.upper().startswith("REASON:"):
            reason = stripped[7:].strip()
    return grade, reason


def main() -> None:
    questions_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    # A cheap grader reads the whole pool, a strong one re-reads only what the
    # cheap one called relevant. Grades 0 and 1 are rarely contentious; the
    # leniency a small grader shows lives at the 2 boundary, which is what the
    # second pass re-checks. The stricter of the two grades wins
    model: str = sys.argv[3] if len(sys.argv) > 3 else "gpt-4.1-mini"
    adjudicator: str = sys.argv[4] if len(sys.argv) > 4 else "gpt-4o"
    key: str = api_key()
    questions: list[dict[str, Any]] = json.loads(questions_path.read_text())

    # Resume: anything already graded is kept and skipped, so an interrupted
    # run costs nothing to restart
    labelled: list[dict[str, Any]] = []
    if out_path.is_file():
        labelled = json.loads(out_path.read_text())
        done: set[str] = {q["id"] for q in labelled}
        if done:
            print(f"resuming, {len(done)} already graded")
        questions = [q for q in questions if q["id"] not in done]

    for item in questions:
        if item.get("expect") == "refuse":
            # Nothing should answer it, so there is no pool to grade
            item["expected_chunk_ids"] = []
            item["labels"] = {}
            labelled.append(item)
            print(f"{item['id']:5} refuse, no pool")
            continue
        pool: dict[str, dict[str, Any]] = build_pool(
            item["question"], item.get("scope", {})
        )
        grades: dict[str, int] = {}
        # Why each grade was given, kept so a label can be argued with later
        # rather than only counted
        reasons: dict[str, str] = {}
        for chunk_id, hit in pool.items():
            grades[chunk_id], reasons[chunk_id] = grade(
                item["question"], hit["content"], key, model
            )
        # Second pass, only over the candidates the first pass called relevant.
        # Skipped when both passes are the same model, because at temperature 0
        # with the same rubric it would return the same grade and bill twice
        adjudicated: dict[str, int] = {}
        for chunk_id, first in grades.items():
            if first < 2 or adjudicator == model:
                continue
            second, second_reason = grade(
                item["question"], pool[chunk_id]["content"], key, adjudicator
            )
            adjudicated[chunk_id] = second
            if second < first:
                # The stricter grade wins, so record the reading behind it
                reasons[chunk_id] = second_reason
            grades[chunk_id] = min(first, second)
        # Misnamed and kept for compatibility with the files already written:
        # this holds the ADJUDICATOR's grades, not the first pass's. Empty
        # whenever no second pass ran, which is the case for the published key
        item["first_pass"] = {c: g for c, g in adjudicated.items()}
        relevant: list[str] = sorted(cid for cid, g in grades.items() if g >= 2)
        item["expected_chunk_ids"] = relevant
        item["labels"] = grades
        item["reasons"] = reasons
        item["pool_size"] = len(pool)
        labelled.append(item)
        # Written every question, so an interrupted run keeps what it graded
        out_path.write_text(json.dumps(labelled, indent=2, ensure_ascii=False) + "\n")
        spread: dict[int, int] = {
            g: sum(1 for v in grades.values() if v == g) for g in (3, 2, 1, 0)
        }
        print(
            f"{item['id']:5} pool {len(pool):3}  "
            f"3:{spread[3]:2} 2:{spread[2]:2} 1:{spread[1]:2} 0:{spread[0]:2}  "
            f"-> {len(relevant)} relevant"
        )

    out_path.write_text(json.dumps(labelled, indent=2, ensure_ascii=False) + "\n")
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main()
