# Running the evaluation

How to run the question set and what comes out of it.

## What this measures

Seventeen configurations answer the same 50 questions, so every difference between them is the configuration rather than the question. The baseline is hybrid retrieval with reranking; each other configuration changes exactly one thing.

| Axis            | Variants                                          |
| --------------- | ------------------------------------------------- |
| prompt          | `strict`, `few_shot`, `chain_of_thought`          |
| temperature     | 0.3, 0.6, 0.9                                     |
| model           | `gpt-4o`, `claude-haiku-5-5`, `claude-sonnet-5-6` |
| ranking         | none, dense, keyword, hybrid without reranking    |
| query rewriting | off                                               |
| agentic         | with hybrid, with keyword                         |

## Before you start

The stack must be up, **on the gpu overlay**. Without it the cross encoder falls back to cpu at roughly twenty times slower, and nothing warns you.

```bash
./start_docker.sh gpu
curl -s -o /dev/null -w "%{http_code}\n" localhost:5000/docs   # expect 200
```

The corpus must not change while a run is in progress. Ingesting anything partway through makes the ranking rows incomparable, because later configurations would be searching a different corpus from earlier ones.

## Running the question set

The config says which configurations run. The run name is a separate argument and becomes the run directory and the `run_tag` prefix on every stored answer, so it is how the rows are found again later.

```bash
cp eval/configs/template.json eval/configs/myrun.json
# edit the configurations if you want different ones

python3 -I -u eval/run.py eval/configs/myrun.json
```

89 minutes and 3.06 USD for all 850 answers, at 6.3 seconds each. Measured, not estimated: the duration is the sum of `elapsed_s` in `answers.jsonl` and the cost comes from `costs.json`. Sequential on purpose: `latency_ms` is a reported column and concurrency would inflate it.

The run directory is named `run-{batch}-{YYYYMMDD-HHMM}` unless a name is given as a second argument. To try one configuration first:

```bash
python3 -I -u eval/run.py eval/configs/myrun.json --only baseline
```

Setting `"limit"` in the config caps the number of questions, which is how the smoke test was run.

### It resumes

Every answer is appended to `answers.jsonl` as it arrives. Naming a run that already exists skips whatever is already there and reports how many it skipped, so an interrupted run costs nothing to restart. Killing it mid-question loses only that question.

The name is what decides this, not the config: the same name continues a run, a different name starts one.

### What it writes

```text
eval/runs/<run>/config.json     frozen at the first run, never rewritten
eval/runs/<run>/answers.jsonl   one row per answer, appended live
```

`config.json` records the resolved configurations and the git commit, so a later edit to the template cannot rewrite what a finished run actually ran. A commit marked `-dirty` means there were uncommitted changes at the time.

The answers also land in the `chat_answers` table, tagged `<run>/<config>`. That row carries the token counts, which the JSONL does not, so it is what `costs.py` reads. Scoring reads the JSONL rather than the table.

## Afterwards

```bash
# Token cost per configuration, out of Postgres, into runs/<run>/costs.json
uv run python costs.py myrun

# Retrieval quality. Three positional arguments, no config file
uv run python report.py runs/myrun/answers.jsonl answer-key.json \
    runs/myrun/comparison.md
```

`report.py` scores retrieval only: precision, recall, recall@5, F1, MRR and two nDCG variants, plus a paired bootstrap against the baseline. It makes no model calls and queries no database. It picks up `runs/<run>/costs.json` if that file is there, which is the only reason to run `costs.py` first, and writes `comparison.md` and `comparison.json`.

Answer quality is scored separately by `eval/judge.py`, which runs RAGAS over the stored answers in its own uv environment, because RAGAS pins its own langchain tree.

```bash
# Faithfulness, answer relevancy, context relevance, response groundedness
uv run python judge.py myrun --model gpt-6-luna
```

It reads `answers.jsonl`, joins the chunk text back from the database, and writes `judge-<model>.jsonl` and `judge-<model>.json` beside the run. Each judge writes its own files, so the same run can be scored by two graders and compared. It is resumable the same way the runner is.

A configuration can come back with nulls. `rank_none` retrieves nothing, so faithfulness, context relevance and response groundedness have no context to score against and are written as `null` with their `_n` at 0. Only `answer_relevancy` is defined there, and it is 0.0, because without context there is nothing to answer from. Every other configuration scores all four.

Read the judge's output with the caveat the comparison table carries: of its four metrics, only `answer_relevancy` reproduced across two independent graders.

Everything here reads stored rows, so none of it has to run while the questions are still being answered.

## A sanity check worth doing first

Under the baseline, the eight `unanswerable` questions should be refused. If they are answered, the gate is not working and no other number in the run means much. That is a finding rather than a bug in the runner, but it is better known before 100 minutes than after.
