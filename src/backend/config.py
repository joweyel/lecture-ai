from pathlib import Path
from uuid import UUID

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Where compose mounts the secrets. Absent outside Docker, and passing a
# missing directory warns, so it is only set when it is there
SECRETS_DIR = Path("/run/secrets")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        secrets_dir=str(SECRETS_DIR) if SECRETS_DIR.is_dir() else None
    )

    # General settings
    PROJECT_NAME: str = "lecture-ai"

    # Database settings
    DATABASE_URL: str

    # Authentication settings
    DEV_USER_ID: UUID | None = None
    SECRET_KEY: SecretStr | None = None
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Where ingested documents are stored
    DOCUMENTS_DIR: Path = Path("/data/documents")

    # AI settings
    OPENAI_API_KEY: SecretStr | None = None
    ANTHROPIC_API_KEY: SecretStr | None = None
    EMBEDDING_PROVIDER: str = "openai"  # or "local" / "hf"
    EMBEDDING_MODEL: str = "text-embedding-3-large"  # local:"BAAI/bge-m3"
    EMBEDDING_DIMENSIONS: int = 1024
    EMBEDDING_BATCH_SIZE: int = 256

    CHAT_MODEL: str = "gpt-4o-mini"
    CHAT_TEMPERATURE: float = 0.0

    # How many earlier turns hand their cited chunks to the next question
    HISTORY_TOOL_TURNS: int = 2

    # Rescores the candidates before `top_k`
    RERANK_MODEL: str = "BAAI/bge-reranker-v2-m3"  # base: half the size
    RERANK_DEVICE: str | None = None  # None picks cuda if available
    # Load the models at startup rather than on the first question. Off by
    # default: under `--reload` every code change would pay the load again
    WARM_MODELS: bool = False

    # Prompts. Relative paths resolve against the backend root. Point this at
    # another file to run the eval against different wording.
    PROMPTS_FILE: Path = Path("prompts/default.yaml")


settings = Settings()
