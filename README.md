# Learning Material Assistant

Ingests lecture material and answers questions about it with citations that
point back at the slide or page.

The retrieval pipeline was evaluated by ablation, sixteen variants against
one baseline. The results are written up as a single page:
[Comparison of retrieval and generation configurations](https://joweyel.github.io/lecture-ai/page/report/index.html).
A printable PDF can be downloaded from that page.

## What you need

- Docker with compose
- An `.env` in the repository root, copied from `.env.example` and filled in.
  Compose refuses to start without `POSTGRES_USER`, `POSTGRES_PASSWORD`,
  `POSTGRES_DB`, `PGADMIN_EMAIL` and `PGADMIN_PASSWORD`, and the backend
  needs `DATABASE_URL`.
- The two API key files under `secrets/`, which are mounted into the backend
  rather than passed as environment variables. **Compose fails to start the
  backend if they are missing**, with `bind source path does not exist`. See
  `secrets/README.md` for what goes in them and why.
- An nvidia gpu, optional. Without one everything still runs; extraction and
  reranking are an order of magnitude slower.

## Run it

Commands are run from the repository root.

```bash
cp .env.example .env           # then fill in the postgres and pgadmin values

# The API keys, one per file, no NAME= and no quotes. Write them with an
# editor rather than the shell, so they stay out of your shell history
chmod 700 secrets
chmod 400 secrets/openai_api_key secrets/anthropic_api_key

./start_docker.sh gpu          # or cpu, without an nvidia gpu
db/seed/seed.sh                # the dev user, add --sample for sample rows
```

| URL                          | What it is                                      |
| ---------------------------- | ----------------------------------------------- |
| <http://localhost:8503>      | the mentor, React: upload, ask, read, cite      |
| <http://localhost:8502>      | the mentor, Streamlit: the same, without citing |
| <http://localhost:5000/docs> | the API, every endpoint                         |
| <http://localhost:8501>      | a SQL console, for debugging                    |
| <http://localhost:5050>      | pgAdmin                                         |

`cpu` and `gpu` are not interchangeable mid-flight: the gpu variant is a
second compose file layered on the first, so a stack started one way has to be
brought down before it is started the other.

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

In the React frontend the citations are clickable. A `[S1]` in the answer, or
the Open button on a source, shows the document it came from: a PDF at the
cited page, a markdown file at the cited lines with the passage marked. PDFs
are located to the page only, because the page number is recorded at
ingestion while a position within the page is not.

| Mode      | What it does                                           |
| --------- | ------------------------------------------------------ |
| `none`    | no retrieval, the model answers from its own knowledge |
| `dense`   | vector search over the embedded chunks                 |
| `keyword` | BM25 through `pg_search`                               |
| `hybrid`  | both, fused with reciprocal rank fusion                |
| `agentic` | the model decides whether and how often to search      |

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
| `src/frontend-js/`       | the React client with the citation viewer      |
| `db/init/`               | the schema, applied when the volume is created |
| `db/seed/`               | dev user and sample rows                       |
| `eval/`                  | the question set, the runner and the scoring   |
| `page/report/`           | the ablation written up as one printable page  |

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
