"""Compare two judges' labels and merge them into one answer key.

Two judges from different model families grade the same pools with the same
rubric. Where they agree, the grade is not in question. Where they disagree,
no rule is obviously right, so this reports what each rule would cost before
writing anything: a strict rule keeps precision and loses recall, a lenient
one does the reverse, and the gap between them is the uncertainty the labels
carry no matter which is chosen.

Called with two files it reports and writes nothing. Called with an output
path and a rule it writes the merged key:

    uv run python merge_labels.py labels.gpt-4o.json labels.claude.json
    uv run python merge_labels.py labels.gpt-4o.json labels.claude.json \\
        answer-key.min.json min

Rules, applied per passage to the two grades:

    min     the stricter grade wins, highest precision
    max     the more lenient grade wins, highest recall
    mean    the average, rounded down, so a 1 against a 3 lands on 2
"""

import json
import sys
from pathlib import Path
from typing import Any

RULES = ("min", "max", "mean")

# A passage is in the answer key at this grade or above, the threshold the
# UMBRELA scale and `pool_and_label` already use
RELEVANT = 2


def apply_rule(first: int, second: int, rule: str) -> int:
    """Combine two grades for one passage.

    Parameters
    ----------
    first, second : int
        The two judges' grades, 0 to 3.
    rule : str
        One of `min`, `max` or `mean`.

    Returns
    -------
    int
        The merged grade.
    """
    if rule == "min":
        return min(first, second)
    if rule == "max":
        return max(first, second)
    return (first + second) // 2


def main() -> None:
    a_path = Path(sys.argv[1])
    b_path = Path(sys.argv[2])
    out_path: Path | None = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    rule: str | None = sys.argv[4] if len(sys.argv) > 4 else None
    if out_path is not None and rule not in RULES:
        sys.exit(f"Rule must be one of {', '.join(RULES)}")

    a_items: list[dict[str, Any]] = json.loads(a_path.read_text())
    b_labels: dict[str, dict[str, int]] = {
        item["id"]: item.get("labels", {}) for item in json.loads(b_path.read_text())
    }
    b_reasons: dict[str, dict[str, str]] = {
        item["id"]: item.get("reasons", {}) for item in json.loads(b_path.read_text())
    }

    compared = identical = same_membership = 0
    # Only the passages whose key membership the two judges differ on, which
    # is the set any merge rule actually decides
    contested: list[tuple[str, str, int, int]] = []
    # Passages one judge saw and the other did not, which a merge cannot
    # resolve because there is no second opinion to weigh
    only_a = only_b = 0

    for item in a_items:
        grades_a: dict[str, int] = item.get("labels", {})
        grades_b: dict[str, int] = b_labels.get(item["id"], {})
        only_a += len(set(grades_a) - set(grades_b))
        only_b += len(set(grades_b) - set(grades_a))
        for chunk_id in set(grades_a) & set(grades_b):
            first, second = grades_a[chunk_id], grades_b[chunk_id]
            compared += 1
            identical += first == second
            if (first >= RELEVANT) == (second >= RELEVANT):
                same_membership += 1
            else:
                contested.append((item["id"], chunk_id, first, second))

    print(f"  compared          {compared}")
    if compared:
        print(f"  identical grade   {identical} ({identical / compared * 100:.0f}%)")
        print(
            f"  same membership   {same_membership} "
            f"({same_membership / compared * 100:.0f}%)"
        )
    print(f"  contested         {len(contested)}")
    print(f"  graded only by A  {only_a}")
    print(f"  graded only by B  {only_b}")

    print("\n  key size by rule")
    for candidate in RULES:
        size: int = 0
        for item in a_items:
            grades_a = item.get("labels", {})
            grades_b = b_labels.get(item["id"], {})
            for chunk_id in set(grades_a) & set(grades_b):
                if apply_rule(grades_a[chunk_id], grades_b[chunk_id], candidate) >= (
                    RELEVANT
                ):
                    size += 1
        print(f"    {candidate:5} {size}")

    if out_path is None:
        print("\n  reported only, nothing written. Pass an output path and a rule.")
        return

    for item in a_items:
        grades_a = item.get("labels", {})
        grades_b = b_labels.get(item["id"], {})
        merged: dict[str, int] = {}
        for chunk_id in set(grades_a) & set(grades_b):
            merged[chunk_id] = apply_rule(grades_a[chunk_id], grades_b[chunk_id], rule)
        item["labels"] = merged
        item["labels_judge_b"] = grades_b
        item["reasons_judge_b"] = b_reasons.get(item["id"], {})
        item["expected_chunk_ids"] = sorted(
            cid for cid, g in merged.items() if g >= RELEVANT
        )
        item["pool_size"] = len(merged)
        item["merge_rule"] = rule
    out_path.write_text(json.dumps(a_items, indent=2, ensure_ascii=False) + "\n")
    in_key: int = sum(len(item["expected_chunk_ids"]) for item in a_items)
    print(f"\n  wrote {out_path}, rule {rule}, {in_key} chunks in the key")


if __name__ == "__main__":
    sys.exit(main())
