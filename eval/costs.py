"""Export what a finished run cost, per configuration, from the database.

`answers.jsonl` does not carry token counts: they are written to
`chat_answers`, tagged with `run_tag` as `"<run>/<config>"`. This reads them
back, applies `prices.json` and writes `costs.json` beside the run, so
`report.py` can add the cost columns without needing a database itself.

Two things this gets right that a hand-written query usually does not.

The gate's own judge tokens live inside the `gate` JSONB column, not in
`input_tokens`. Reading only `input_tokens` understates every gated
configuration, so both are summed here.

A refused question has no generation call at all, so its `input_tokens` is
SQL NULL rather than zero. `COALESCE` keeps those rows in the average instead
of dropping them, because a configuration that refuses cheaply is genuinely
cheaper and the comparison should show that.

Reaches the database through `docker compose exec db psql`, the same way the
rest of this project is operated, so it needs no connection string and no
database driver in this virtual environment.

    uv run python costs.py run-ablation-20261229-2109
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# The agentic path records the model as the API resolved it, with a dated
# snapshot suffix such as `gpt-4o-mini-2024-07-18`, while the direct path
# records the short name that was configured. Both bill at the same rate, so
# the suffix is stripped before the price table is consulted
SNAPSHOT_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")


def base_model(model: str) -> str:
    """Strip a dated snapshot suffix, so one price entry covers both forms.

    Parameters
    ----------
    model : str
        A model identifier, with or without a trailing `-YYYY-MM-DD`.

    Returns
    -------
    str
        The identifier without that suffix, unchanged when it has none.
    """
    return SNAPSHOT_SUFFIX.sub("", model)


# One row per configuration. `gate` is NULL when the gate is off, so every
# extraction from it is wrapped: without that, a run with the gate disabled
# returns NULL for the whole sum rather than the generation tokens alone
QUERY = """
SELECT split_part(run_tag, '/', 2) AS config,
       model,
       count(*) AS answers,
       sum(COALESCE(input_tokens, 0)) AS gen_in,
       sum(COALESCE(output_tokens, 0)) AS gen_out,
       sum(COALESCE((gate->>'input_tokens')::int, 0)) AS gate_in,
       sum(COALESCE((gate->>'output_tokens')::int, 0)) AS gate_out,
       count(*) FILTER (WHERE input_tokens IS NULL) AS no_generation,
       round(avg(latency_ms)) AS latency_ms
FROM chat_answers
WHERE run_tag LIKE %(run_name)s
GROUP BY 1, 2
ORDER BY 1;
"""


def fetch(run_name: str) -> list[dict[str, Any]]:
    """Read the per-configuration token totals for one run.

    Parameters
    ----------
    run_name : str
        The run name, such as `"run-ablation-20261229-2109"`, matching the
        first segment of `run_tag`.

    Returns
    -------
    list[dict[str, Any]]
        One entry per configuration and model, with the token sums as ints.

    Raises
    ------
    RuntimeError
        If psql cannot be reached or returns no rows, since an empty result
        here means the run was not recorded rather than that it was free.
    """
    # psql does not take bind parameters from the command line, and the run
    # name reaches this from the shell, so it is quoted into the LIKE pattern
    # rather than interpolated raw
    pattern: str = run_name.replace("'", "''") + "/%"
    sql: str = QUERY.replace("%(run_name)s", f"'{pattern}'")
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
        cwd=Path(__file__).resolve().parent.parent,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"psql failed, is the stack up?\n{result.stderr.strip()[:400]}"
        )
    fields: tuple[str, ...] = (
        "config",
        "model",
        "answers",
        "gen_in",
        "gen_out",
        "gate_in",
        "gate_out",
        "no_generation",
        "latency_ms",
    )
    rows: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        line: str = line.strip()
        if not line or "\t" not in line:
            continue
        values: list[str] = line.split("\t")
        if len(values) != len(fields):
            continue
        row: dict[str, Any] = dict(zip(fields, values))
        for key in fields[2:]:
            row[key] = int(float(row[key] or 0))
        rows.append(row)
    if not rows:
        raise RuntimeError(
            f"no rows for run {run_name!r}. Check the name against "
            "SELECT DISTINCT run_tag FROM chat_answers"
        )
    return rows


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    run_name: str = sys.argv[1]
    here: Path = Path(__file__).resolve().parent
    prices: dict[str, Any] = json.loads((here / "prices.json").read_text())
    rate: float = prices["_rate_usd_to_eur"]
    table: dict[str, dict[str, Any]] = prices["models"]

    rows: list[dict[str, Any]] = fetch(run_name)

    # A run can use more than one model per configuration only if a
    # configuration changed model mid-run, which would itself be a defect, so
    # the per-model rows are summed per configuration and the models recorded
    configs: dict[str, dict[str, Any]] = {}
    unpriced: set[str] = set()
    for row in rows:
        config: dict[str, Any] = configs.setdefault(
            row["config"],
            {
                "models": [],
                "answers": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "gate_input_tokens": 0,
                "gate_output_tokens": 0,
                "refused_without_generating": 0,
                "usd": 0.0,
                # Taken from the first row for this configuration, not averaged
                # across them. The query groups by model as well as config, so
                # a configuration that used two models would report only the
                # first model's latency. No run so far has one: every
                # configuration in the published run resolved to a single model
                "latency_ms": row["latency_ms"],
            },
        )
        model: str = base_model(row["model"])
        if model not in config["models"]:
            config["models"].append(model)
        config["answers"] += row["answers"]
        config["input_tokens"] += row["gen_in"]
        config["output_tokens"] += row["gen_out"]
        config["gate_input_tokens"] += row["gate_in"]
        config["gate_output_tokens"] += row["gate_out"]
        config["refused_without_generating"] += row["no_generation"]

        price: dict[str, Any] | None = table.get(model)
        if price is None:
            unpriced.add(model)
            continue
        # The gate runs on the same model as the answer, so its tokens are
        # billed at the same rate
        total_in: int = row["gen_in"] + row["gate_in"]
        total_out: int = row["gen_out"] + row["gate_out"]
        config["usd"] += (
            total_in * price["input"] / 1_000_000
            + total_out * price["output"] / 1_000_000
        )

    for config in configs.values():
        config["eur"] = config["usd"] * rate
        config["usd_per_answer"] = (
            config["usd"] / config["answers"] if config["answers"] else 0.0
        )
        config["total_tokens"] = (
            config["input_tokens"]
            + config["output_tokens"]
            + config["gate_input_tokens"]
            + config["gate_output_tokens"]
        )

    out_dir: Path = here / "runs" / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path: Path = out_dir / "costs.json"
    payload: dict[str, Any] = {
        "run": run_name,
        "prices_as_of": prices["_as_of"],
        "rate_usd_to_eur": rate,
        "unverified_prices": sorted(
            m for m, p in table.items() if not p.get("verified", False)
        ),
        "unpriced_models": sorted(unpriced),
        "configs": configs,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")

    width: int = max(len(c) for c in configs)
    print(f"{'config'.ljust(width)}  answers   tokens      USD      EUR   no-gen")
    for name in sorted(configs, key=lambda c: -configs[c]["usd"]):
        c: dict[str, Any] = configs[name]
        print(
            f"{name.ljust(width)}  {c['answers']:7}  {c['total_tokens']:7}  "
            f"{c['usd']:7.4f}  {c['eur']:7.4f}  {c['refused_without_generating']:6}"
        )
    total_usd: float = sum(c["usd"] for c in configs.values())
    print(f"\n  total {total_usd:.2f} USD, {total_usd * rate:.2f} EUR")
    if unpriced:
        print(f"  NO PRICE for {', '.join(sorted(unpriced))}, counted as zero")
    if payload["unverified_prices"]:
        print(f"  prices not verified: {', '.join(payload['unverified_prices'])}")
    print(f"\nwritten to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
