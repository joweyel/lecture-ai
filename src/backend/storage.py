"""Where uploaded documents live on disk, and how they get there."""

import hashlib
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile

from config import settings

UPLOAD_BLOCK_SIZE: int = (
    1 << 20
)  # 1 MiB (1048576 bytes) read buffer, the stdlib uses 64 KiB


def target_path(document_id: UUID, suffix: str) -> Path:
    """Where a new upload goes. The id names the file, the client's name is dropped.

    Parameters
    ----------
    document_id : UUID
        Primary key of the `documents` row the file belongs to.
    suffix : str
        File extension including the dot, already lowercased and validated.

    Returns
    -------
    Path
        The absolute path to write to. The directory is created if missing.
    """
    settings.DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
    return settings.DOCUMENTS_DIR / f"{document_id}{suffix}"


def document_path(file_path: str) -> Path:
    """Full path of a stored document, from the bare name kept in the database.

    Parameters
    ----------
    file_path : str
        The value of `documents.file_path`, a file name without a directory.

    Returns
    -------
    Path
        The absolute path inside `settings.DOCUMENTS_DIR`.
    """
    return settings.DOCUMENTS_DIR / file_path


def readable_document_path(file_path: str) -> Path | None:
    """The path of a stored document, if it is really inside the store.

    `POST /documents` takes `file_path` from the client, so a crafted row can
    name a file anywhere on disk. Anything resolving outside
    `settings.DOCUMENTS_DIR`, and anything that is not a file, comes back as
    None rather than as an error, so a caller cannot use the answer to learn
    what exists elsewhere on the filesystem.

    Parameters
    ----------
    file_path : str
        The value of `documents.file_path`.

    Returns
    -------
    Path | None
        The absolute path to read, or None when there is nothing to serve.
    """
    path = document_path(file_path).resolve()
    if not path.is_relative_to(settings.DOCUMENTS_DIR.resolve()) or not path.is_file():
        return None
    return path


async def save_upload(file: UploadFile, target: Path) -> tuple[str, int]:
    """Stream an upload to `target`, hashing and counting it on the way through.

    Parameters
    ----------
    file : UploadFile
        The uploaded file, read in blocks so a large book never sits in memory.
    target : Path
        Where to write, as returned by `target_path`.

    Returns
    -------
    tuple[str, int]
        The sha256 hex digest for `documents.content_hash`, and the size in
        bytes. A size of 0 means the client sent an empty file.
    """
    digest = hashlib.sha256()
    size = 0
    with target.open("wb") as out:
        while block := await file.read(UPLOAD_BLOCK_SIZE):
            digest.update(block)
            size += len(block)
            out.write(block)
    return digest.hexdigest(), size


def remove_document_files(document_id: UUID, file_path: str) -> int:
    """Delete a document's stored file and the extra files written beside it.

    `ingest` writes the extracted text next to the upload as
    `<uuid>.docling.json`. Matching on `<uuid>.*` therefore covers both the
    file and anything a later stage adds under the same name.

    Parameters
    ----------
    document_id : UUID
        Primary key of the document, which is what the extra files are
        named after.
    file_path : str
        The value of `documents.file_path`. Needed on its own because a row
        created through `POST /documents` may name a file the server never
        wrote, with no relation to the id.

    Returns
    -------
    int
        How many files were removed.

    Notes
    -----
    Anything outside `settings.DOCUMENTS_DIR` is skipped. The guard
    matters because `POST /documents` takes `file_path` from the client.
    """
    store = settings.DOCUMENTS_DIR.resolve()
    targets = {document_path(file_path).resolve()}
    targets.update(p.resolve() for p in settings.DOCUMENTS_DIR.glob(f"{document_id}.*"))

    removed = 0
    for target in targets:
        if not target.is_relative_to(store) or not target.is_file():
            continue
        target.unlink()
        removed += 1
    return removed
