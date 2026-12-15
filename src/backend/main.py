import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from api.routes import (
    chat,
    courses,
    documents,
    editions,
    language,
    search,
    universities,
)
from api.routes.documents import RUNNING_STATES
from config import settings
from db.session import SessionLocal
from exceptions import integrity_error_handler
from ingestion.ingest import get_embedder
from models.document import Documents
from models.enums import IngestionStatus
from retrieval.rerank import get_reranker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Release documents left mid-ingestion, then loads the reranker and embedder.

    A background task dies with the process that started it, so a restart
    leaves its document stuck in a running state with nobody working on it.
    Marking those failed lets the user retry.

    Loading is off by default: `--reload` would repeat it on every edit.
    """
    async with SessionLocal() as session:
        stmt = (
            update(Documents)
            .where(Documents.status.in_(RUNNING_STATES))
            .values(
                status=IngestionStatus.FAILED,
                error="Ingestion was interrupted by a restart",
            )
        )
        result = await session.execute(stmt)
        await session.commit()
        if result.rowcount:
            logger.warning(
                f"lifespan: released {result.rowcount} document(s) stuck mid-ingestion"
            )

    if settings.WARM_MODELS:
        # The embedder only loads weights when EMBEDDING_PROVIDER is local
        logger.info("lifespan: building the reranker and the embedder")
        get_reranker()
        get_embedder()

    yield


app = FastAPI(title=settings.PROJECT_NAME, lifespan=lifespan)

app.add_exception_handler(IntegrityError, integrity_error_handler)

app.include_router(courses.router)
app.include_router(documents.router)
app.include_router(universities.router)
app.include_router(editions.router)
app.include_router(language.router)
app.include_router(search.router)
app.include_router(chat.router)


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    """Send a browser opening the backend root to the API documentation.

    Returns
    -------
    RedirectResponse
        A redirect to `/docs`.
    """
    return RedirectResponse("/docs")


@app.get("/health")
def health_endpoint() -> dict[str, bool]:
    """Report that the process is up and serving.

    A liveness check only: it does not touch the database, so it stays true
    while the database is down.

    Returns
    -------
    dict[str, bool]
        Always `{"healthy": True}`.
    """
    return {"healthy": True}
