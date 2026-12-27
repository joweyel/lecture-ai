"""
Second stage of retrieval: a cross encoder rescores what the first stage found.
"""

import asyncio
import logging
from dataclasses import replace
from functools import lru_cache

import torch
from langsmith import traceable
from sentence_transformers import CrossEncoder

from config import settings
from retrieval.rag import RetrievedChunk

logger = logging.getLogger(__name__)


def resolve_device(wanted: str | None = None) -> str:
    """Pick a torch device, falling back to the cpu when there is no gpu.

    Parameters
    ----------
    wanted : str | None
        The requested device. None picks what is available, anything other
        than `cuda` is passed through as given.

    Returns
    -------
    str
        `cuda` or `cpu`, or `wanted` when it is neither.
    """
    available: str = "cuda" if torch.cuda.is_available() else "cpu"
    if wanted is None:
        return available
    if wanted.startswith("cuda") and available == "cpu":
        logger.warning("resolve_device: cuda requested but unavailable, using cpu")
        return "cpu"
    return wanted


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
    device: str = resolve_device(settings.RERANK_DEVICE)
    # Half precision on a GPU: half the weights to load and faster scoring, for
    # a relevance score whose lost digits do not change the order
    dtype: str = "float16" if device.startswith("cuda") else "float32"
    logger.info(f"get_reranker: building {name} on {device} in {dtype}")
    return CrossEncoder(name, device=device, model_kwargs={"torch_dtype": dtype})


@traceable(run_type="retriever")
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
