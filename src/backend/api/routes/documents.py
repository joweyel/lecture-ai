from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from api.dependencies import CurrentUserId
from db.session import SessionDep
from ingestion.extract import ALLOWED_FILE_SUFFIXES
from ingestion.ingest import ingest
from models.chunk import Chunks
from models.document import Documents
from models.enums import IngestionStatus, MaterialRole, SourceType
from models.lectures import Courses, LectureDocuments, LectureEditions
from schemas.chunk import ChunkRead
from schemas.document import (
    DocumentCreate,
    DocumentRead,
    DocumentStatus,
    DocumentUpdate,
)
from storage import (
    readable_document_path,
    remove_document_files,
    save_upload,
    target_path,
)

router = APIRouter(prefix="/documents", tags=["documents"])

RUNNING_STATES: set[IngestionStatus] = {
    IngestionStatus.EXTRACTING,
    IngestionStatus.CHUNKING,
    IngestionStatus.EMBEDDING,
}


@router.get("", response_model=list[DocumentRead])
async def list_documents(
    session: SessionDep,
    user_id: CurrentUserId,
    include_edition: Annotated[
        bool, Query(description="Fill `edition_label` with the editions it is in")
    ] = False,
) -> list[DocumentRead]:
    """List the current user's documents, newest first.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    include_edition: bool, default False
        Whether to name the course and term each document belongs to. Off by
        default, since it costs a three table join a caller may not need.

    Returns
    -------
    list[DocumentRead]
        The list of documents obtained from the database.
    """
    if not include_edition:
        stmt = (  # Get all documents for the current user
            select(Documents)
            .where(Documents.user_id == user_id)
            .order_by(Documents.created_at.desc())
        )
        return list(await session.scalars(stmt))

    stmt = (
        select(Documents, Courses.name, LectureEditions.year, LectureEditions.season)
        # Outer, so a document in no edition is still listed
        .outerjoin(LectureDocuments, LectureDocuments.document_id == Documents.id)
        .outerjoin(LectureEditions, LectureEditions.id == LectureDocuments.edition_id)
        .outerjoin(Courses, Courses.id == LectureEditions.course_id)
        .where(Documents.user_id == user_id)
        .order_by(Documents.created_at.desc(), LectureEditions.year.desc())
    )

    # One row per edition, so a document reused across two of them arrives
    # twice and both editions are kept, newest first
    found: dict[UUID, Documents] = {}
    editions: dict[UUID, list[str]] = {}
    for document, course, year, season in (await session.execute(stmt)).all():
        found.setdefault(document.id, document)
        if course is not None:
            editions.setdefault(document.id, []).append(f"{course}, {season} {year}")

    return [
        DocumentRead.model_validate(document).model_copy(
            update={"edition_label": "; ".join(editions.get(document_id, [])) or None}
        )
        for document_id, document in found.items()
    ]


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def create_document(
    session: SessionDep,
    user_id: CurrentUserId,
    document_create: DocumentCreate,
) -> DocumentRead:
    """Create a new document.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_create: DocumentCreate
        The document to create.

    Returns
    -------
    DocumentRead
        The document obtained from the database.
    """
    document = Documents(**document_create.model_dump(), user_id=user_id)
    session.add(document)
    await session.commit()
    await session.refresh(document)
    return document


@router.post(
    "/upload", response_model=DocumentRead, status_code=status.HTTP_201_CREATED
)
async def upload_document(
    session: SessionDep,
    user_id: CurrentUserId,
    file: Annotated[UploadFile, File(description="The document to upload")],
    title: Annotated[str, Form(description="The title of the document")],
    source_type: Annotated[SourceType, Form(description="The type of the document")],
    edition_id: Annotated[
        UUID | None, Form(description="Attach the document to this lecture edition")
    ] = None,
    role: Annotated[
        MaterialRole, Form(description="Role of the document in the edition")
    ] = MaterialRole.PRIMARY,
    week: Annotated[
        int | None, Form(ge=1, description="The week of the document")
    ] = None,
) -> DocumentRead:
    """Store an uploaded file and register it. Does not ingest.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    file: UploadFile
        The uploaded file, streamed to disk in blocks so a large book never
        sits in memory.
    title: str
        Display title, a multipart Form field.
    source_type: SourceType
        What kind of material this is, a multipart Form field.
    edition_id: UUID | None
        Attach the document to this lecture edition. Left out for a
        free-standing document.
    role: MaterialRole
        Role within the edition, only used together with `edition_id`.
    week: int | None
        Week within the edition, only used together with `edition_id`.

    Returns
    -------
    DocumentRead
        The new row, at status `pending`. Start the pipeline with
        `POST /documents/{document_id}/ingest`.

    Raises
    ------
    HTTPException
        400 for a missing filename, an unsupported file type or an empty file,
        404 if the edition does not exist or does not belong to the user.
    """
    # Check if filename is provided / not empty
    if file.filename is None or file.filename.strip() == "":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Missing filename"
        )

    # The client controls the filename, so only its suffix is used
    document_id = uuid4()
    suffix: str = Path(file.filename).suffix.lower()
    if suffix not in ALLOWED_FILE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {suffix or 'no extension'}",
        )

    target_file_path: Path = target_path(document_id, suffix)

    # If lecture edition was given
    if edition_id is not None:
        lecture_edition = await session.scalar(
            select(LectureEditions)
            .join(Courses)
            .where(LectureEditions.id == edition_id, Courses.user_id == user_id)
        )
        if lecture_edition is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lecture edition not found",
            )
        session.add(
            LectureDocuments(
                edition_id=edition_id,
                document_id=document_id,
                role=role,
                week=week,
            )
        )

    # Write the file, hashing it on the way through
    content_hash, size = await save_upload(file, target_file_path)
    if size == 0:
        target_file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Empty file"
        )

    document = Documents(
        id=document_id,
        user_id=user_id,
        title=title,
        source_type=source_type,
        # relative, DOCUMENTS_DIR differs per environment
        file_path=target_file_path.name,
        content_hash=content_hash,
    )
    session.add(document)

    try:
        await session.commit()
    except IntegrityError:
        # A duplicate content_hash becomes a 409 in the global handler, but the
        # file is already saved, so remove it before letting the error through
        target_file_path.unlink(missing_ok=True)
        raise

    await session.refresh(document)
    return document


@router.post(
    "/{document_id}/ingest",
    response_model=DocumentRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_document(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
    background_tasks: BackgroundTasks,
) -> DocumentRead:
    """Queue one of the current user's documents for ingestion.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document to ingest.
    background_tasks: BackgroundTasks
        FastAPI's task queue. The pipeline starts after the response is sent.

    Returns
    -------
    DocumentRead
        The document, reset to `pending`. Poll `GET /documents/{document_id}`
        to follow the status walk.

    Raises
    ------
    HTTPException
        404 if the document does not exist or belongs to somebody else,
        409 if the document is already being processed.
    """

    # Filtered on id AND user_id in the same statement
    stmt = select(Documents).where(
        Documents.id == document_id,
        Documents.user_id == user_id,
    )
    document = await session.scalar(stmt)

    # Missing and owned by somebody else get the same answer, so foreign ids
    # stay invisible
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    # done and failed are allowed, that is what makes this a reingest
    if document.status in RUNNING_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Document is already being processed (status: {document.status})",
        )

    # A retry after a failure should not keep the old message around
    document.status = IngestionStatus.PENDING
    document.error = None

    # Commit before queueing: the task opens its own session and reloads the
    # row, so it would otherwise read the old status
    await session.commit()

    # The id only, never the ORM object and never the session
    background_tasks.add_task(ingest, document_id)

    return document


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
) -> DocumentRead:
    """Get a document by its ID.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.

    Returns
    -------
    DocumentRead
        The document obtained from the database.
    """
    stmt = select(Documents).where(
        Documents.user_id == user_id, Documents.id == document_id
    )
    document = await session.scalar(stmt)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return document


@router.get("/{document_id}/file")
async def get_document_file(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
) -> FileResponse:
    """Serve a document's own file, so a citation can open the slide it names.

    The row is filtered by user, so one user cannot read another's material.
    `readable_document_path` resolves the bare name kept in the row and
    refuses anything outside the document store, which matters because
    `POST /documents` takes `file_path` from the client.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.

    Returns
    -------
    FileResponse
        The stored file, inline so a browser renders rather than downloads it.

    Raises
    ------
    HTTPException
        404 when no such document belongs to the user, or when the row
        outlived its file on disk.
    """
    stmt = select(Documents).where(
        Documents.user_id == user_id, Documents.id == document_id
    )
    document = await session.scalar(stmt)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )

    # None when the row outlived its file, or names one outside the store
    path = readable_document_path(document.file_path)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The file is missing on disk",
        )

    return FileResponse(path, filename=path.name, content_disposition_type="inline")


@router.get("/{document_id}/status", response_model=DocumentStatus)
async def get_document_status(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
) -> DocumentStatus:
    """Report where one document's ingestion stands, with its chunk count.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.

    Returns
    -------
    DocumentStatus
        Status, error, `ingested_at` and the number of stored chunks. A
        document at `done` with zero chunks means the run stored nothing,
        which no other endpoint reports.

    Raises
    ------
    HTTPException
        404 if the document does not exist or belongs to somebody else.
    """
    # Correlated subquery, so the count comes back in the same round trip as
    # the document. The chunks themselves stay in the database
    chunk_count = (
        select(func.count())
        .select_from(Chunks)
        .where(Chunks.document_id == Documents.id)
        .scalar_subquery()
    )
    stmt = select(
        Documents.id,
        Documents.status,
        Documents.error,
        Documents.ingested_at,
        chunk_count.label("chunk_count"),
    ).where(Documents.id == document_id, Documents.user_id == user_id)

    # A row, not an ORM object, since chunk_count belongs to no table
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return DocumentStatus.model_validate(row)


@router.get("/{document_id}/chunks", response_model=list[ChunkRead])
async def list_document_chunks(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
    limit: Annotated[
        int, Query(ge=1, le=500, description="How many chunks to return")
    ] = 50,
    offset: Annotated[int, Query(ge=0, description="How many chunks to skip")] = 0,
) -> list[ChunkRead]:
    """Read one document's chunks in order, to inspect what the chunker did.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.
    limit: int
        How many chunks to return, at most 500. A book runs to several hundred
        chunks, so the response is paged rather than whole.
    offset: int
        How many chunks to skip, counted in `chunk_index` order.

    Returns
    -------
    list[ChunkRead]
        The chunks, ordered by `chunk_index`, without their embeddings. Empty
        while a run is going, since the pipeline inserts them in one batch.

    Raises
    ------
    HTTPException
        404 if the document does not exist or belongs to somebody else.
    """
    # Chunks carry no user_id, so the document decides who may read them.
    # Asking separately also keeps "no such document" apart from "document
    # without chunks"
    owner_stmt = select(Documents.id).where(
        Documents.id == document_id, Documents.user_id == user_id
    )
    if await session.scalar(owner_stmt) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )

    # `ChunkRead` carries neither column, and a 1024 dimensional vector per
    # chunk is the biggest thing in the table. Deferring keeps both out of the
    # result instead of fetching them only to drop them.
    # https://docs.sqlalchemy.org/en/20/tutorial/data_select.html#scalar-and-correlated-subqueries
    stmt = (
        select(Chunks)
        .options(defer(Chunks.embedding))
        .where(Chunks.document_id == document_id)
        .order_by(Chunks.chunk_index)
        .limit(limit)
        .offset(offset)
    )
    return (await session.scalars(stmt)).all()


@router.patch("/{document_id}", response_model=DocumentRead)
async def update_document(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
    document_update: DocumentUpdate,
) -> DocumentRead:
    """Change metadata of one document of the current user.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.
    document_update: DocumentUpdate
        The document to update.

    Returns
    -------
    DocumentRead
        The document obtained from the database.
    """
    stmt = select(Documents).where(
        Documents.user_id == user_id, Documents.id == document_id
    )
    document = await session.scalar(stmt)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )

    for field, value in document_update.model_dump(exclude_unset=True).items():
        setattr(document, field, value)

    await session.commit()
    await session.refresh(document)
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    session: SessionDep,
    user_id: CurrentUserId,
    document_id: UUID,
) -> None:
    """Delete a document by its ID.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    document_id: UUID
        The ID of the document.

    Returns
    -------
    None
        The row goes, its chunks follow by `ON DELETE CASCADE`, and the
        uploaded file plus the extracted text beside it are unlinked.
    """
    stmt = select(Documents).where(
        Documents.user_id == user_id, Documents.id == document_id
    )
    document = await session.scalar(stmt)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )

    file_path = document.file_path
    await session.delete(document)
    await session.commit()

    # After the commit on purpose. A failed unlink then leaves an orphan file,
    # which is harmless, rather than a row pointing at a file that is gone
    remove_document_files(document_id, file_path)
