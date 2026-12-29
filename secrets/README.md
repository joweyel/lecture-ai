# secrets

Two files, each holding one API key and nothing else. Compose mounts them into the backend at `/run/secrets`, where `config.py` reads them through pydantic's `secrets_dir`.

| File                | Holds                                       |
| ------------------- | ------------------------------------------- |
| `openai_api_key`    | the OpenAI key, used for chat and embedding |
| `anthropic_api_key` | the Anthropic key, used for Claude models   |

## Creating them

Write each value with an editor rather than the shell, so the key does not land in your shell history. The file holds the key alone: no `NAME=`, no quotes, no trailing text.

Then restrict them:

```bash
chmod 700 secrets
chmod 400 secrets/openai_api_key secrets/anthropic_api_key
```

The permissions matter. Compose ignores the `uid`, `gid` and `mode` options and warns that it does so, but the file inside the container inherits what it has here, so `chmod 400` is what makes it readable only by the backend's own user rather than by every process in the container.

## Why files rather than environment variables

Environment variables are visible to every process in the container and in `docker inspect`. OWASP's secrets management guidance advises against them for credentials, naming process listings, child processes, crash dumps and logs, and prefers access-restricted mounts.

Two keys are covered here, not all of them. `LANGSMITH_API_KEY` is read by the langsmith SDK directly from the environment rather than through `config.py`, so it stays in `.env` and still appears in `docker inspect`.

## Running outside Docker

`config.py` only sets `secrets_dir` when `/run/secrets` exists, so a local run falls back to environment variables and nothing here is needed.
