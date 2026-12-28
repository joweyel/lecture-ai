# Learning Material Assistant

Ingests lecture material and answers questions about it with citations that
point back at the slide or page.

## What you need

- Docker with compose
- An `.env` in the repository root, copied from `.env.example` and filled in.
  Compose refuses to start without `POSTGRES_USER`, `POSTGRES_PASSWORD`,
  `POSTGRES_DB`, `PGADMIN_EMAIL` and `PGADMIN_PASSWORD`, the backend needs
  `DATABASE_URL`, and nothing answers a question without `OPENAI_API_KEY`.
- An nvidia gpu, optional. Without one everything still runs; extraction and
  reranking are an order of magnitude slower.

## Run it

Commands are run from the repository root.

```bash
cp .env.example .env           # then fill in OPENAI_API_KEY
./start_docker.sh gpu          # or cpu, without an nvidia gpu
db/seed/seed.sh                # the dev user, add --sample for sample rows
```

| URL                                              | What it is                    |
| ------------------------------------------------ | ----------------------------- |
| <http://localhost:8502>                          | the mentor: upload, ask, read |
| <http://localhost:5000/docs>                     | the API, every endpoint       |
| <http://localhost:8501>                          | a SQL console, for debugging  |
| <http://localhost:5050>                          | pgAdmin                       |

`cpu` and `gpu` are not interchangeable mid-flight: the gpu variant is a
second compose file layered on the first, so a stack started one way has to be
brought down before it is started the other.

### An existing database

`db/init/` runs only when the volume is created. A database from before
keyword search moved into Postgres has neither the extension nor the index,
and `keyword` and `hybrid` searches fail there until both exist:

```bash
docker compose exec -T db psql -U postgres -d app -c "CREATE EXTENSION IF NOT EXISTS pg_search;"
docker compose exec -T db psql -U postgres -d app -c 'CREATE INDEX IF NOT EXISTS "chunks_bm25_idx" ON "chunks" USING bm25 ("id", "content");'
```

A fresh volume needs neither.

## Add material

Upload a PDF in the mentor's sidebar, assign it to an edition, then press
Ingest. The pipeline extracts with docling, chunks, detects the language and
embeds; progress is polled until it finishes.

A 744 page book ends at 917 chunks and 191356 tokens, about 33 s to extract
on a gpu and 40 s to embed. Only extraction uses the gpu: embedding is an API
call, so it takes the same time either way.

## Ask a question

Type in the mentor's chat window. Every answer carries numbered sources, and
each source names its document and page.

| Mode      | What it does                                              |
| --------- | --------------------------------------------------------- |
| `none`    | no retrieval, the model answers from its own knowledge    |
| `dense`   | vector search over the embedded chunks                    |
| `keyword` | BM25 through `pg_search`                                  |
| `hybrid`  | both, fused with reciprocal rank fusion                   |
| `agentic` | the model decides whether and how often to search         |

`rerank` applies to all but `none`: a cross encoder rescores the candidates
before the top `k` are kept. It costs about three seconds on a gpu and thirty
on a cpu.

`none` is kept deliberately. It is the control: the same question answered
without the material, next to the same question answered with it, is what
shows the retrieval is doing the work.

## Where things are

| Path                     | What it holds                                  |
| ------------------------ | ---------------------------------------------- |
| `src/backend/`           | FastAPI, SQLAlchemy 2.0 async                  |
| `src/backend/ingestion/` | extraction, chunking, embedding                |
| `src/backend/retrieval/` | search, reranking, generation, the agent       |
| `src/frontend-st/`       | Streamlit, the mentor and the SQL console      |
| `db/init/`               | the schema, applied when the volume is created |
| `db/seed/`               | dev user and sample rows                       |
| `docs/`                  | the API contract and the comparison table      |

## Before committing

Linting and formatting run as a git hook. Once per machine:

```bash
uv tool install pre-commit
pre-commit install            # once per clone, writes .git/hooks/pre-commit
```

The hooks are `ruff check` and `ruff format --check`, which reject a commit
instead of rewriting your code, plus merge conflict markers, yaml and toml
syntax, large files, private keys, trailing whitespace and the final newline.
They live in `.pre-commit-config.yaml` and run in their own environments, so
neither the backend venv nor `pyproject.toml` is involved.

```bash
pre-commit run --all-files    # check the whole repo without committing
pre-commit autoupdate         # pin the hooks to their current releases
```
