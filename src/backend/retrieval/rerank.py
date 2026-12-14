"""
Second stage of retrieval: a cross encoder rescores what the first stage found.
"""

import asyncio
import logging
from dataclasses import replace
from functools import lru_cache

from sentence_transformers import CrossEncoder

from config import settings
from retrieval.rag import RetrievedChunk

logger = logging.getLogger(__name__)


@lru_cache
def get_reranker(model: str | None = None) -> CrossEncoder:
    """Build a cross encoder, cached per argument.

    The device is fixed by `RERANK_DEVICE`, for the same reason temperature is
    fixed in `get_chat_model`: the cache keys on the arguments only.

    Parameters
    ----------
    model : str | None
        Which model to build. None falls back to `RERANK_MODEL`.

    Returns
    -------
    CrossEncoder
        The requested cross encoder. The first call loads it.
    """
    name: str = model or settings.RERANK_MODEL
    logger.info(f"get_reranker: building {name}")
    return CrossEncoder(name, device=settings.RERANK_DEVICE)


async def rerank(
    query: str,
    chunks: list[RetrievedChunk],
    model: str | None = None,
) -> list[RetrievedChunk]:
    """Reorder chunks by how well a cross encoder matches them to the query.

    Scores each question and chunk pair with one forward pass.

    Parameters
    ----------
    query : str
        The question, as the search used it.
    chunks : list[RetrievedChunk]
        The candidates, in first stage order.
    model : str | None
        Which cross encoder scores them. None falls back to `RERANK_MODEL`.

    Returns
    -------
    list[RetrievedChunk]
        The same chunks, best first, each carrying its `rerank_score`. `score`
        is left as the first stage set it.
    """
    if not chunks:
        return []

    pairs: list[tuple[str, str]] = [(query, chunk.content) for chunk in chunks]
    # `predict` is synchronous, so a direct call would block the event loop
    scores = await asyncio.to_thread(get_reranker(model).predict, pairs)

    rescored_chunks: list[RetrievedChunk] = [
        replace(chunk, rerank_score=float(score))
        for chunk, score in zip(chunks, scores, strict=True)
    ]
    # Every score was just set, so the fallback is unreachable
    rescored_chunks.sort(key=lambda chunk: chunk.rerank_score or 0.0, reverse=True)

    logger.info(f"rerank: rescored {len(rescored_chunks)} chunks for {query!r}")
    return rescored_chunks
