import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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

# The JS frontend runs on its own origin, so the browser preflights every
# request and rejects the answer without these headers. The Streamlit
# frontends never needed this: they call the API from Python, not a browser.
# 5173 is the dev server run directly on the host, 8503 the one in compose
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:8503"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Nothing is readable cross-origin unless it is named here.
    # `Content-Disposition` carries the file name and `Content-Length` the
    # size. The two range headers are for a client that asks for a file in
    # pieces: the React viewer fetches each document whole, so it does not
    # need them today, but a viewer that streams would fail without them
    expose_headers=[
        "Content-Length",
        "Content-Range",
        "Accept-Ranges",
        "Content-Disposition",
    ],
    # Starlette defaults to 600 s. A preflight sent while this middleware was
    # misconfigured then keeps failing for ten minutes, which reads as "some
    # documents are broken". A minute still saves the repeat requests of one
    # page load
    max_age=60,
)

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
