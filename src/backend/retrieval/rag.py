"""
Retrieval over the ingested chunks: dense, full text, and the two fused.

Parts of this file are adapted from hareshnarola101/rag-document-qa (MIT),
https://github.com/hareshnarola101/rag-document-qa. The functions concerned
name the exact source in their own docstrings.
"""

import argparse
import asyncio
import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from uuid import UUID

from langsmith import traceable
from rank_bm25 import BM25Okapi
from snowballstemmer import stemmer
from snowballstemmer.basestemmer import BaseStemmer
from sqlalchemy import ColumnElement, Row, Select, Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.session import SessionLocal
from ingestion.ingest import embed
from ingestion.language import detect_language
from models.chunk import Chunks, Embedding
from models.document import Documents
from models.enums import Lang, SourceType
from models.lectures import LectureDocuments, LectureEditions

logger = logging.getLogger(__name__)

type ChunkSelect = Select[UUID, UUID, str, int, str, dict]
type ChunkRow = Row[UUID, UUID, str, int, str, dict]
# the same row with the ranking expression appended by a search
type RankedChunkRow = Row[UUID, UUID, str, int, str, dict, float]

# Map language codes to PostgreSQL text search configurations
TS_CONFIG: dict[Lang, str] = {Lang.DE: "german", Lang.EN: "english"}
# One per language, built once. `search_terms` picks one by language
STEMMERS: dict[Lang, BaseStemmer] = {
    Lang.DE: stemmer("german"),
    Lang.EN: stemmer("english"),
}


class RetrievalMode(StrEnum):
    NONE = "none"
    DENSE = "dense"
    KEYWORD = "keyword"
    HYBRID = "hybrid"
    AGENTIC = "agentic"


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
        From `chunks.meta_data["pages"]`. A list because a chunk can span
        pages. Empty when the key is missing.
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


def _cosine_distance(query_vector: Embedding) -> ColumnElement[float]:
    """The ranking expression: 0.0 identical, 2.0 opposite."""
    return Chunks.embedding.cosine_distance(query_vector)


def _or_tsquery(query: str) -> ColumnElement[str]:
    """Parse a question into a tsquery whose terms are ORed.

    TODO: Deprecated -> to remove later

    `plainto_tsquery` stems and drops stop words but ANDs every term, which is
    too strict for a question: one unusual word and nothing matches. Parsing
    once, swapping `&` for `|`, then re-parsing with the `simple` config gives
    OR semantics without stemming the lexemes twice. `ts_rank_cd` still rewards
    chunks matching more of the terms.

    The first parse uses the configuration matching the query's language,
    because `chunks.tsv` was generated per chunk with the German or English
    configuration. A German question parsed as English yields lexemes that
    cannot match German ones. The original is English only.

    Adapted from `_or_tsquery` in hareshnarola101/rag-document-qa (MIT),
    https://github.com/hareshnarola101/rag-document-qa/blob/0dcc7be/app/retrieval/hybrid.py#L18

    Parameters
    ----------
    query : str
        The question.

    Returns
    -------
    ColumnElement[str]
        A tsquery expression, for `@@` and `ts_rank_cd`.
    """
    config: str = TS_CONFIG.get(detect_language(query), "english")
    plain = cast(func.plainto_tsquery(config, query), Text)
    return func.to_tsquery("simple", func.replace(plain, " & ", " | "))


def search_terms(text: str, lang: Lang | None = None) -> list[str]:
    """Split text into the stemmed terms BM25 matches on.

    `rank_bm25` compares terms with `==` and preprocesses nothing, so the
    corpus and the question must pass through this same function. NFKC also
    folds the ligatures PDF
    extraction leaves behind, so `eﬃcient` matches `efficient`.

    Parameters
    ----------
    text : str
        A question, or a chunk's content.
    lang : Lang | None
        Which stemmer to use. None detects it from the text.

    Returns
    -------
    list[str]
        Casefolded, NFKC normalized, stemmed terms, in order, with repeats.
    """
    language: Lang = lang or detect_language(text)
    composed: str = unicodedata.normalize("NFKC", text).casefold()
    snowball: BaseStemmer = STEMMERS.get(language, STEMMERS[Lang.EN])
    words: list[str] = re.findall(r"\w+", composed)
    return snowball.stemWords(words)


def _scoped_query(
    user_id: UUID,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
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
    return stmt


async def keyword_search(
    session: AsyncSession,
    user_id: UUID,
    query: str,
    cfg: SearchConfig,
    document_ids: list[UUID] | None = None,
    source_types: list[SourceType] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
) -> list[RetrievedChunk]:
    """Chunks matching the question's terms, ranked by BM25.

    Matches terms exactly, so it retrieves rare identifiers that dense search
    ranks poorly. Scoring is done in Python over the chunks in scope, because
    Postgres has no BM25 function and `ts_rank_cd` does not weight a term by
    how rare it is.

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

    Returns
    -------
    list[RetrievedChunk]
        Best first, at most `cfg.candidates` long. `score` is a BM25 value,
        not comparable with a cosine similarity, so fusion uses positions.
    """
    stmt = _scoped_query(user_id, document_ids, source_types, edition_id, course_id)
    chunk_rows: Sequence[ChunkRow] = (await session.execute(stmt)).all()
    if not chunk_rows:
        return []

    # One stemmer for both sides, taken from the question: a chunk stemmed
    # differently from the query can never match, BM25 compares terms with ==
    lang: Lang | None = detect_language(query)
    index = BM25Okapi([search_terms(row.content, lang) for row in chunk_rows])
    scores = index.get_scores(search_terms(query, lang))
    # Drop the chunks sharing no term with the question, which is most of them
    scored = (
        (row, float(score))
        for row, score in zip(chunk_rows, scores, strict=True)
        if score > 0.0
    )
    # best first, cut to the candidate budget
    ranked_chunk_rows: list[tuple[ChunkRow, float]] = sorted(
        scored, key=lambda pair: pair[1], reverse=True
    )[: cfg.candidates]

    retrieved_chunks: list[RetrievedChunk] = []
    for position, (row, score) in enumerate(ranked_chunk_rows, start=1):
        retrieved_chunks.append(
            RetrievedChunk(
                chunk_id=row.id,
                document_id=row.document_id,
                document_title=row.title,
                chunk_index=row.chunk_index,
                content=row.content,
                pages=list(row.meta_data.get("pages", [])),
                score=score,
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

    Returns
    -------
    list[RetrievedChunk]
        Ordered by similarity, best first, at most `cfg.candidates` long.
    """
    distance: ColumnElement[float] = _cosine_distance(query_vector)
    stmt = (
        _scoped_query(user_id, document_ids, source_types, edition_id, course_id)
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
    NotImplementedError
        For a mode that has no implementation yet, so a typo in a request is
        never mistaken for a retrieval quality problem.
    """
    cfg = cfg or SearchConfig()
    if cfg.candidates < cfg.top_k:
        raise ValueError(
            f"candidates ({cfg.candidates}) must be >= top_k ({cfg.top_k})"
        )
    if cfg.mode is RetrievalMode.NONE:
        return []
    if cfg.mode is RetrievalMode.AGENTIC:
        raise NotImplementedError(f"retrieval mode {cfg.mode} is not built yet")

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
