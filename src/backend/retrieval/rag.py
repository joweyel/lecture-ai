"""
Retrieval over the ingested chunks: dense, full text, and the two fused.

Parts of this file are adapted from hareshnarola101/rag-document-qa (MIT),
https://github.com/hareshnarola101/rag-document-qa. The functions concerned
name the exact source in their own docstrings.
"""

import argparse
import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal
from uuid import UUID

from langsmith import traceable
from sqlalchemy import REAL, ColumnElement, Row, Select, cast, func, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.session import SessionLocal
from ingestion.ingest import embed
from models.chunk import Chunks, Embedding
from models.document import Documents
from models.enums import SourceType
from models.lectures import LectureDocuments, LectureEditions

logger = logging.getLogger(__name__)

type ChunkSelect = Select[UUID, UUID, str, int, str, dict]
# what `ChunkSelect` returns when nothing ranked it
type ChunkRow = Row[UUID, UUID, str, int, str, dict]
# the same row with the ranking expression appended by a search
type RankedChunkRow = Row[UUID, UUID, str, int, str, dict, float]


class RetrievalMode(StrEnum):
    """How one search ranks. Whether the model drives it is `agentic`, apart."""

    NONE = "none"
    DENSE = "dense"
    KEYWORD = "keyword"
    HYBRID = "hybrid"


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """One chunk returned by a search.

    `score` and the ranks describe this query, not the chunk, so they live
    here rather than on `Chunks`.

    Attributes
    ----------
    chunk_id : UUID
        `chunks.id`. What a citation points at.
    document_id : UUID
        `chunks.document_id`.
    document_title : str
        `documents.title`, from the join.
    chunk_index : int
        Position in the document. Used to pull neighbouring chunks.
    pages : list[int]
        From `chunks.meta_data["pages"]`. What `locator` says it is: the
        pages a chunk spans, or the first and last line of one. Empty when
        the key is missing.
    content : str
        The chunk text, contextualized at ingestion.
    score : float
        Cosine similarity, `1 - distance`, from dense search. A raw BM25
        value from keyword search. An RRF score from hybrid. Comparable within
        one search, never across two.
    vector_rank : int | None
        1-based position in the dense ranking, None if that ranker missed it.
    text_rank : int | None
        1-based position in the keyword ranking, None if that ranker missed it.
        Both are kept so a fused result can still be explained once the order
        has changed.
    rerank_score : float | None
        Cross encoder score, None when no rerank ran. `score` keeps what the
        first stage gave, so the two together show what the rerank moved.
    carried : bool
        True when an earlier turn of the conversation cited this chunk and it
        was handed to this one unsearched.
    locator : Literal["page", "line"]
        What the numbers in `pages` count. `page` for anything docling read,
        `line` for markdown, which has no pages. Decided at ingestion and
        read back from `chunks.meta_data["chunker"]["name"]`.
    """

    chunk_id: UUID
    document_id: UUID
    document_title: str
    chunk_index: int
    pages: list[int]
    content: str
    score: float
    vector_rank: int | None = None
    text_rank: int | None = None
    rerank_score: float | None = None
    carried: bool = False
    locator: Literal["page", "line"] = "page"


@dataclass(frozen=True, slots=True)
class SearchConfig:
    """How one search runs.

    Attributes
    ----------
    top_k : int
        How many chunks the caller gets back.
    candidates : int
        How many rows each ranker fetches before `top_k` is applied. Smaller
        than `top_k` would cap the result without saying so.
    mode : RetrievalMode
        Which strategy answers.
    rrf_k : int
        The fusion damping constant, read only in `hybrid` mode.
    rerank : bool
        Whether a cross encoder rescores the candidates before `top_k`.
    """

    top_k: int = 10
    candidates: int = 20
    mode: RetrievalMode = RetrievalMode.DENSE
    rrf_k: int = 60
    rerank: bool = False


def config_for(
    top_k: int | None,
    candidates: int | None,
    mode: str,
    rerank: bool,
) -> SearchConfig:
    """Build a `SearchConfig` from what a request sent, filling in the rest.

    `/search` and `/chat` both call this, so the same request values produce
    the same search in either. Takes the values rather than the request
    model, because `retrieval` does not import `schemas`.

    Parameters
    ----------
    top_k : int | None
        How many chunks to return. None uses the `SearchConfig` default.
    candidates : int | None
        How many rows to rank first. None uses twice `top_k`, at least 20.
    mode : str
        A `RetrievalMode` value.
    rerank : bool
        Whether a cross encoder rescores the candidates.

    Returns
    -------
    SearchConfig
        With `candidates` at least `top_k`, which `search` requires.
    """
    # SearchConfig has slots, so the default lives on an instance, not the class
    resolved_top_k: int = top_k or SearchConfig().top_k
    resolved_candidates: int = candidates or max(2 * resolved_top_k, 20)
    return SearchConfig(
        top_k=resolved_top_k,
        # `search` rejects candidates below top_k, so clamp rather than raise
        candidates=max(resolved_candidates, resolved_top_k),
        mode=RetrievalMode(mode),
        rerank=rerank,
    )


def _cosine_distance(query_vector: Embedding) -> ColumnElement[float]:
    """The ranking expression: 0.0 identical, 2.0 opposite."""
    return Chunks.embedding.cosine_distance(query_vector)


def locator_of(meta_data: dict) -> Literal["page", "line"]:
    """Read back which unit a chunk's `pages` numbers are counted in.

    The chunker records its own name, so the unit follows from which one ran
    rather than from a second column that could disagree with it.

    Parameters
    ----------
    meta_data : dict
        `chunks.meta_data`, as stored at ingestion.

    Returns
    -------
    Literal["page", "line"]
        `line` for markdown, `page` for everything docling read.
    """
    return "line" if meta_data.get("chunker", {}).get("name") == "markdown" else "page"


def cite_position(pages: Sequence[int], locator: Literal["page", "line"]) -> str:
    """Write a chunk's position the way its unit reads.

    Pages are a list of the pages a chunk appears on. Lines are the first and
    last of a span, so they read as a range rather than as two numbers.

    Parameters
    ----------
    pages : Sequence[int]
        `RetrievedChunk.pages`.
    locator : Literal["page", "line"]
        `RetrievedChunk.locator`.

    Returns
    -------
    str
        `p. 12, 13`, `lines 120-156`, or `p. ?` when nothing was recorded.
    """
    if not pages:
        return "p. ?"
    if locator == "line":
        first, last = pages[0], pages[-1]
        return f"line {first}" if first == last else f"lines {first}-{last}"
    return f"p. {', '.join(str(page) for page in pages)}"


def _scoped_query(
    user_id: UUID,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
) -> ChunkSelect:
    """The chunks this user may see, before any ranking.

    `chunks` has no `user_id` column, so ownership comes from the join to
    `documents`. Every ranking strategy builds on this, so that filter is
    written once.

    Parameters
    ----------
    user_id : UUID
        The ID of the current user.
    document_ids : list[UUID] | None
        Restrict the search to these documents. None searches all of them.
    source_types : list[SourceType] | None
        Restrict the search to these kinds of material.
    edition_id : UUID | None
        Restrict the search to the material assigned to one lecture edition.
        None searches every edition.
    course_id : UUID | None
        Restrict the search to the material assigned to any edition of one
        course. Material assigned to no edition is never in scope here.
    weeks : list[int] | None
        Restrict the search to the material assigned to these weeks. A week
        number only means something within an edition, so on its own this
        matches that week of every edition, of every course. `course_id` or
        `edition_id` narrows it.

    Returns
    -------
    Select
        A select ready for a `where` and an `order_by`.
    """
    # Build the base query joining chunks with documents
    stmt = (
        select(
            Chunks.id,
            Chunks.document_id,
            Documents.title,
            Chunks.chunk_index,
            Chunks.content,
            Chunks.meta_data,
        )
        .join(Documents, Chunks.document_id == Documents.id)
        .where(Documents.user_id == user_id)
    )
    # Apply document id and source type filters if provided
    if document_ids:
        stmt = stmt.where(Chunks.document_id.in_(document_ids))
    if source_types:
        stmt = stmt.where(Documents.source_type.in_(source_types))
    # A subquery, not a join: a document can belong to several editions, and a
    # join would then return the same chunk once per edition
    if edition_id:
        stmt = stmt.where(
            Chunks.document_id.in_(
                select(LectureDocuments.document_id).where(
                    LectureDocuments.edition_id == edition_id
                )
            )
        )
    # One hop further out: every edition of the course. Passing both narrows to
    # the edition, since the two conditions stack
    if course_id:
        stmt = stmt.where(
            Chunks.document_id.in_(
                select(LectureDocuments.document_id)
                .join(
                    LectureEditions,
                    LectureEditions.id == LectureDocuments.edition_id,
                )
                .where(LectureEditions.course_id == course_id)
            )
        )
    # A week number belongs to an edition, so without one this matches a
    # document that sits in that week of any edition it was assigned to
    if weeks:
        stmt = stmt.where(
            Chunks.document_id.in_(
                select(LectureDocuments.document_id).where(
                    LectureDocuments.week.in_(weeks)
                )
            )
        )
    return stmt


@traceable(run_type="retriever")
async def chunks_by_id(
    session: AsyncSession,
    user_id: UUID,
    chunk_ids: Sequence[UUID],
) -> list[RetrievedChunk]:
    """Fetch named chunks, scoped to the user, in the order given.

    A lookup by primary key, not a search: the caller already knows which
    chunks it wants. `score` is 0.0 because no query ranked these.

    Parameters
    ----------
    session : AsyncSession
        The request's database session.
    user_id : UUID
        Ownership, through the join to `documents`.
    chunk_ids : Sequence[UUID]
        Which chunks, in the order the result should keep.

    Returns
    -------
    list[RetrievedChunk]
        Marked `carried`. An id the user does not own is left out.
    """
    if not chunk_ids:
        return []

    stmt = _scoped_query(user_id).where(Chunks.id.in_(chunk_ids))
    rows: Sequence[ChunkRow] = (await session.execute(stmt)).all()

    found: dict[UUID, RetrievedChunk] = {
        row.id: RetrievedChunk(
            chunk_id=row.id,
            document_id=row.document_id,
            document_title=row.title,
            chunk_index=row.chunk_index,
            content=row.content,
            pages=list(row.meta_data.get("pages", [])),
            locator=locator_of(row.meta_data),
            score=0.0,
            carried=True,
        )
        for row in rows
    }
    # The `IN` comes back in whatever order Postgres chose, so reorder here
    return [found[cid] for cid in chunk_ids if cid in found]


async def keyword_search(
    session: AsyncSession,
    user_id: UUID,
    query: str,
    cfg: SearchConfig,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
) -> list[RetrievedChunk]:
    """Chunks matching the question's terms, ranked by BM25.

    Matches terms, so it retrieves rare identifiers that dense search ranks
    poorly. BM25 weights a term by how rare it is, which is what makes
    "reciprocal" count for more than "rank". The index holds the text twice,
    unstemmed and stemmed, and a match on the unstemmed field ranks higher.

    Postgres does the matching and the ranking, through `pg_search`'s
    `chunks_bm25_idx`. The index holds the term statistics BM25 needs and
    maintains them on every write, so nothing is computed per request.

    Parameters
    ----------
    session : AsyncSession
        The database session.
    user_id : UUID
        The ID of the current user.
    query : str
        The question, in the language of the material.
    cfg : SearchConfig
        Only `candidates` is used here, as the cutoff after ranking.
    document_ids : list[UUID] | None
        Restrict the search to these documents. None searches all of them.
    source_types : list[SourceType] | None
        Restrict the search to these kinds of material.
    edition_id : UUID | None
        Restrict the search to the material assigned to one lecture edition.
        None searches every edition.
    course_id : UUID | None
        Restrict the search to any edition of one course.
    weeks : list[int] | None
        Restrict the search to these weeks. Pass `edition_id` too unless the
        same week of every edition should match.

    Returns
    -------
    list[RetrievedChunk]
        Best first, at most `cfg.candidates` long. `score` is a BM25 value,
        not comparable with a cosine similarity, so fusion uses positions.
    """
    # `paradedb.match`, not the bare `@@@` string form: that one parses Tantivy
    # syntax, so a question containing a colon is read as `field:term` and errors
    #
    # Both views of the text, scored as one query. `disjunction_max` takes the
    # better of the two rather than adding them, so a term found in both does
    # not count twice. The unstemmed field is boosted, so a literal hit still
    # outranks one that only matches after stemming
    match: ColumnElement[bool] = func.paradedb.disjunction_max(
        array(
            [
                # cast: `boost` takes a `real`, a Python float binds as double
                func.paradedb.boost(
                    cast(2.0, REAL), func.paradedb.match("content", query)
                ),
                func.paradedb.match("content_en", query),
            ]
        )
    )
    relevance: ColumnElement[float] = func.paradedb.score(Chunks.id)
    stmt = (
        _scoped_query(user_id, document_ids, source_types, edition_id, course_id, weeks)
        # labelled, otherwise the column has no key and `row.relevance` fails
        .add_columns(relevance.label("relevance"))
        .where(Chunks.id.op("@@@")(match))
        .order_by(relevance.desc())
        .limit(cfg.candidates)
    )
    chunk_rows: Sequence[RankedChunkRow] = (await session.execute(stmt)).all()

    retrieved_chunks: list[RetrievedChunk] = []
    for position, chunk_row in enumerate(chunk_rows, start=1):
        retrieved_chunks.append(
            RetrievedChunk(
                chunk_id=chunk_row.id,
                document_id=chunk_row.document_id,
                document_title=chunk_row.title,
                chunk_index=chunk_row.chunk_index,
                content=chunk_row.content,
                pages=list(chunk_row.meta_data.get("pages", [])),
                locator=locator_of(chunk_row.meta_data),
                score=float(chunk_row.relevance),
                text_rank=position,
            )
        )

    return retrieved_chunks


async def dense_search(
    session: AsyncSession,
    user_id: UUID,
    query_vector: Embedding,
    cfg: SearchConfig,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
) -> list[RetrievedChunk]:
    """Nearest chunks by cosine distance.

    Parameters
    ----------
    session : AsyncSession
        The database session.
    user_id : UUID
        The owner whose chunks may be searched.
    query_vector : Embedding
        The embedded question. Must come from the same model and dimensions as
        the stored vectors, otherwise the distances are meaningless.
    cfg : SearchConfig
        `candidates` decides how many rows come back.
    document_ids : list[UUID] | None
        Restrict the search to these documents. None searches all of them.
    source_types : list[SourceType] | None
        Restrict the search to these kinds of material.
    edition_id : UUID | None
        Restrict the search to the material assigned to one lecture edition.
        None searches every edition.
    course_id : UUID | None
        Restrict the search to any edition of one course.
    weeks : list[int] | None
        Restrict the search to these weeks. Pass `edition_id` too unless the
        same week of every edition should match.

    Returns
    -------
    list[RetrievedChunk]
        Ordered by similarity, best first, at most `cfg.candidates` long.
    """
    distance: ColumnElement[float] = _cosine_distance(query_vector)
    stmt = (
        _scoped_query(user_id, document_ids, source_types, edition_id, course_id, weeks)
        # labelled, otherwise the column has no key and `row.distance` fails
        .add_columns(distance.label("distance"))
        .where(Chunks.embedding.is_not(None))
        .order_by(distance)
        .limit(cfg.candidates)
    )
    chunk_rows: Sequence[RankedChunkRow] = (await session.execute(stmt)).all()

    retrieved_chunks: list[RetrievedChunk] = []
    for rank, chunk_row in enumerate(chunk_rows, start=1):
        retrieved_chunks.append(
            RetrievedChunk(
                chunk_id=chunk_row.id,
                document_id=chunk_row.document_id,
                document_title=chunk_row.title,
                chunk_index=chunk_row.chunk_index,
                content=chunk_row.content,
                pages=list(chunk_row.meta_data.get("pages", [])),
                locator=locator_of(chunk_row.meta_data),
                score=1.0 - float(chunk_row.distance),
                vector_rank=rank,
            )
        )
    return retrieved_chunks


@traceable(run_type="retriever")
async def search(
    session: AsyncSession,
    user_id: UUID,
    query: str,
    cfg: SearchConfig | None = None,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
) -> list[RetrievedChunk]:
    """Find the chunks most likely to answer a question.

    Parameters
    ----------
    session : AsyncSession
        The database session.
    user_id : UUID
        The owner whose material may be searched.
    query : str
        The question, in the language of the material.
    cfg : SearchConfig | None
        Defaults to: Dense search, 10 results out of 20 candidates.
    document_ids : list[UUID] | None
        Restrict to these documents.
    source_types : list[SourceType] | None
        Restrict the search to these kinds of material.
    edition_id : UUID | None
        Restrict the search to the material assigned to one lecture edition.
        None searches every edition.
    course_id : UUID | None
        Restrict the search to any edition of one course.
    weeks : list[int] | None
        Restrict the search to these weeks. Pass `edition_id` too unless the
        same week of every edition should match.

    Returns
    -------
    list[RetrievedChunk]
        At most `cfg.top_k` chunks, best first. With `cfg.rerank` that order is
        the cross encoder's. Empty for `RetrievalMode.NONE`, which is the
        no-retrieval baseline rather than a failure.

    Raises
    ------
    ValueError
        If `cfg.candidates` is smaller than `cfg.top_k`, which would return
        fewer chunks than were asked for.
    """
    cfg = cfg or SearchConfig()
    if cfg.candidates < cfg.top_k:
        raise ValueError(
            f"candidates ({cfg.candidates}) must be >= top_k ({cfg.top_k})"
        )
    if cfg.mode is RetrievalMode.NONE:
        return []

    results: list[RetrievedChunk]
    match cfg.mode:
        case RetrievalMode.DENSE:
            # Embedded here rather than in `dense_search`, which takes a vector
            # so the agentic loop can reuse one embedding across calls
            query_vector: Embedding = (await embed([query]))[0]
            results = await dense_search(
                session=session,
                user_id=user_id,
                query_vector=query_vector,
                cfg=cfg,
                document_ids=document_ids,
                source_types=source_types,
                edition_id=edition_id,
                course_id=course_id,
                weeks=weeks,
            )
        case RetrievalMode.KEYWORD:
            results = await keyword_search(
                session=session,
                user_id=user_id,
                query=query,
                cfg=cfg,
                document_ids=document_ids,
                source_types=source_types,
                edition_id=edition_id,
                course_id=course_id,
                weeks=weeks,
            )
        case _:
            # Hybrid Search embeds internally (no vector is built before the call)
            results = await hybrid_search(
                session=session,
                user_id=user_id,
                query=query,
                cfg=cfg,
                document_ids=document_ids,
                source_types=source_types,
                edition_id=edition_id,
                course_id=course_id,
                weeks=weeks,
            )
    if cfg.rerank:
        # Local, so this module and `rerank` do not import each other
        from retrieval.rerank import rerank

        results = await rerank(query, results)

    logger.info(f"search: {len(results)} candidates for {query!r}, keeping {cfg.top_k}")

    return results[: cfg.top_k]


def reciprocal_rank_fusion(
    rankings: list[list[UUID]],
    k: int = 60,
) -> list[tuple[UUID, float]]:
    """Merge ranked lists into one, using positions rather than scores.

    Each chunk scores `sum(1 / (k + rank))` over the lists it appears in, so a
    cosine distance and a BM25 value never have to be compared. `k` is from
    Cormack et al. (2009).

    Adapted from hareshnarola101/rag-document-qa (MIT),
    https://github.com/hareshnarola101/rag-document-qa/blob/0dcc7be/app/retrieval/fusion.py

    Parameters
    ----------
    rankings : list[list[UUID]]
        One list of chunk IDs per ranker, each ordered best first.
    k : int, default 60
        The damping constant. Larger flattens the advantage of the top ranks.

    Returns
    -------
    list[tuple[UUID, float]]
        Chunk IDs with their fused score, best first.

    Raises
    ------
    ValueError
        If `k` is not positive, which would divide by zero at rank `-k`.
    """
    if k <= 0:
        raise ValueError("k must be positive")

    rrf_scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(dict.fromkeys(ranking), start=1):
            rrf_scores[chunk_id] = rrf_scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return sorted(rrf_scores.items(), key=lambda pair: pair[1], reverse=True)


async def hybrid_search(
    session: AsyncSession,
    user_id: UUID,
    query: str,
    cfg: SearchConfig,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
) -> list[RetrievedChunk]:
    """Dense and keyword search over the same scope, merged by RRF.

    Each ranker finds what the other misses: dense matches paraphrases, keyword
    matches rare identifiers. A cosine distance and a BM25 value are on
    different scales and cannot be compared, so the merge uses positions, not
    scores.


    Parameters
    ----------
    session : AsyncSession
        The database session.
    user_id : UUID
        The owner whose chunks may be searched.
    query : str
        The question, in the language of the material.
    cfg : SearchConfig
        `candidates` caps each ranker separately, `rrf_k` damps the merge.
    document_ids : list[UUID] | None
        Restrict the search to these documents. None searches all of them.
    source_types : list[SourceType] | None
        Restrict the search to these types of material.
    edition_id : UUID | None
        Restrict the search to the material assigned to one lecture edition.
        None searches every edition.
    course_id : UUID | None
        Restrict the search to any edition of one course.
    weeks : list[int] | None
        Restrict the search to these weeks. Pass `edition_id` too unless the
        same week of every edition should match.

    Returns
    -------
    list[RetrievedChunk]
        Best first. `score` is an RRF score, comparable only within this list.
        `vector_rank` and `text_rank` are kept so it is visible which ranker
        found a chunk, and None means that ranker missed it. Up to
        `2 * cfg.candidates` long, because the result is the union of both
        rankers: `search` applies `top_k`.
    """
    query_vector: Embedding = (await embed([query]))[0]
    semantic_search_results: list[RetrievedChunk] = await dense_search(
        session=session,
        user_id=user_id,
        query_vector=query_vector,
        cfg=cfg,
        document_ids=document_ids,
        source_types=source_types,
        edition_id=edition_id,
        course_id=course_id,
        weeks=weeks,
    )
    fulltext_search_results: list[RetrievedChunk] = await keyword_search(
        session=session,
        user_id=user_id,
        query=query,
        cfg=cfg,
        document_ids=document_ids,
        source_types=source_types,
        edition_id=edition_id,
        course_id=course_id,
        weeks=weeks,
    )
    # fusion returns bare IDs, so keep the chunk data reachable by ID
    chunk_by_id: dict[UUID, RetrievedChunk] = {
        chunk.chunk_id: chunk
        for chunk in (*semantic_search_results, *fulltext_search_results)
    }

    # Ranks of each rankers resulting chunks
    semantic_ranks: dict[UUID, int | None] = {
        chunk.chunk_id: chunk.vector_rank for chunk in semantic_search_results
    }
    fulltext_ranks: dict[UUID, int | None] = {
        chunk.chunk_id: chunk.text_rank for chunk in fulltext_search_results
    }

    # RRF
    rankings: list[list[UUID]] = [
        [chunk.chunk_id for chunk in semantic_search_results],
        [chunk.chunk_id for chunk in fulltext_search_results],
    ]
    fused_results: list[tuple[UUID, float]] = reciprocal_rank_fusion(
        rankings=rankings,
        k=cfg.rrf_k,
    )

    # Using rrf-ed chunk ids, create RetrievedChunk objects with fused scores and ranks
    fused_chunks: list[RetrievedChunk] = [
        replace(
            chunk_by_id[chunk_id],  # Chunks dataclass object to be updated
            score=score,
            vector_rank=semantic_ranks.get(chunk_id),
            text_rank=fulltext_ranks.get(chunk_id),
        )
        for chunk_id, score in fused_results
    ]

    return fused_chunks


async def main() -> None:
    """Run a search from the command line and print the hits."""
    parser = argparse.ArgumentParser(description="Search the ingested chunks.")
    parser.add_argument("query", help="the question to search for")
    parser.add_argument("-k", "--top-k", type=int, default=10)
    parser.add_argument("-c", "--candidates", type=int, default=20)
    parser.add_argument(
        "-m",
        "--mode",
        default=RetrievalMode.DENSE,
        type=RetrievalMode,
        choices=list(RetrievalMode),
        help="which retrieval strategy to use",
    )
    args = parser.parse_args()

    if settings.DEV_USER_ID is None:
        raise SystemExit("DEV_USER_ID is not set, so there is no user to search as.")

    cfg = SearchConfig(
        top_k=args.top_k,
        candidates=args.candidates,
        mode=args.mode,
    )
    async with SessionLocal() as session:
        chunks: list[RetrievedChunk] = await search(
            session=session,
            user_id=settings.DEV_USER_ID,
            query=args.query,
            cfg=cfg,
        )

    if not chunks:
        logger.info("No chunks found.")
        return

    for position, chunk in enumerate(chunks, start=1):
        pages: str = ", ".join(str(p) for p in chunk.pages) or "?"
        title: str = chunk.document_title[:38]
        preview: str = " ".join(chunk.content.split())[:90]
        print(f"{position:>2}. {chunk.score:.3f}  p.{pages:<10} {title}")
        print(f"    {preview}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main())
