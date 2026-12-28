"""
https://github.com/docling-project/docling/blob/main/docs/examples/hybrid_chunking.ipynb
https://markdown-it-py.readthedocs.io/en/latest/
"""

import json
import logging
import re
from dataclasses import asdict, dataclass, replace
from logging import Logger
from pathlib import Path
from typing import Any

import pymupdf
import tiktoken
from docling.chunking import DocChunk, HybridChunker
from docling_core.transforms.chunker.tokenizer.openai import OpenAITokenizer
from docling_core.types.doc.document import DoclingDocument
from ftfy import fix_text
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from tqdm import tqdm

from config import settings
from ingestion.extract import extract

logger: Logger = logging.getLogger(__name__)

DOCLING_PLACEHOLDERS: tuple[str, ...] = (
    "<!-- formula-not-decoded -->",
    "<!-- image -->",
)

# A markdown image, whether it names a file or carries the whole picture as a
# data URI. Nothing reads images, so only the alt text is kept
MD_IMAGE: re.Pattern[str] = re.compile(r"!\[([^\]]*)\]\([^)]*\)")

# nbconvert writes some images as raw HTML instead, which the pattern above
# does not match. The tag sits on one line, so replacing it leaves the line
# numbering intact
HTML_IMAGE: re.Pattern[str] = re.compile(r"<img\b[^>]*>", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class MarkdownBlock:
    """One top level markdown block, with where in the file it came from.

    Attributes
    ----------
    text : str
        The block as it appears in the source.
    start_line, end_line : int
        The lines it spans, 1-based and inclusive.
    headings : list[str]
        The headings above it, outermost first.
    kind : str
        The parser's name for it, such as `paragraph` or `fence`.
    """

    text: str
    start_line: int
    end_line: int
    headings: list[str]
    kind: str


def get_toc(path: Path) -> list[tuple[int, str, int]]:
    """Obtaining table of contents if available."""
    try:
        with pymupdf.open(path) as doc:
            # (level, title, page), title is normalized
            toc: list[tuple[int, str, int]] = [
                (level, " ".join(title.split()), page)
                for level, title, page in doc.get_toc()
                if page > 0  # -1: pymupdf could not resolve the bookmark's page
            ]
            return toc
    except pymupdf.FileDataError:
        logger.warning("no readable outline in %s", path)
        return []


def section_paths(
    toc: list[tuple[int, str, int]],
    num_pages: int,
) -> dict[int, list[str]]:
    """
    Map every page to the section titles it sits inside, outermost first.

    Parameters
    ----------
    toc : list[tuple[int, str, int]]
        Table of contents entries as (level, title, start_page), in document order.
    num_pages : int
        Number of pages in the document.

    Returns
    -------
    dict[int, list[str]]
        Page number to its section titles. Empty dict if `toc` is empty. Pages
        before the first entry map to an empty list.
    """
    if not toc:
        return {}
    nr_section_map: dict[int, list[str]] = {}
    for page in range(1, num_pages + 1):
        open_sections: dict[int, str] = {}
        for level, title, start_page in toc:
            # Stop at the first section that starts after this page
            if start_page > page:
                break
            # A new section at this level ends the previous one and its subsections
            open_sections = {lvl: t for lvl, t in open_sections.items() if lvl < level}
            open_sections[level] = title
        nr_section_map[page] = list(open_sections.values())
    return nr_section_map


@dataclass
class Chunk:
    text: str
    index: int
    token_count: int
    pages: list[int]
    metadata: dict[str, Any]


def collapse_whitespace(text: str) -> str:
    """Collapses runs of spaces and tabs, and drops empty paragraphs."""
    paragraphs = []
    for paragraph in re.split(r"\n\s*\n", text):
        cleaned = re.sub(r"[ \t]+", " ", paragraph).strip()
        if cleaned:
            paragraphs.append(cleaned)

    return "\n\n".join(paragraphs)


def normalize(text: str) -> str:
    """Removes placeholders from text and normalizes whitespace."""
    for placeholder in DOCLING_PLACEHOLDERS:
        text = text.replace(placeholder, "")

    text = fix_text(text)  # control chars, odd quotes etc. removed
    # Remove unknown character
    text = text.replace("\ufffd", "")

    # Docling fences code, where collapsing whitespace would flatten the
    # indentation, so only the parts outside a fence are collapsed. An odd
    # number of fences means a block spans two chunks, and the tail is left
    # alone, which is the safe way to be wrong
    parts: list[str] = text.split("```")
    for position, part in enumerate(parts):
        if position % 2:  # Inside a fence
            continue
        collapsed: str = collapse_whitespace(part)
        if collapsed:
            # Collapsing drops the line breaks around the part, and a fence
            # only opens or closes when it starts its own line
            if position:
                collapsed = f"\n{collapsed}"
            if position < len(parts) - 1:
                collapsed = f"{collapsed}\n"
        parts[position] = collapsed

    return "```".join(parts)


def chunk_pages(chunk: DocChunk) -> list[int]:
    """Obtains page numbers from a chunk's metadata."""
    page_numbers = sorted(
        set(
            prov.page_no
            for item in chunk.meta.doc_items
            for prov in item.prov
            if hasattr(prov, "page_no")
        )
    )
    return page_numbers


class _LenientEncoding:
    """A tiktoken encoding that reads special token strings as ordinary text.

    `HybridChunker` passes the raw encoding to `semchunk`, which calls
    `encode` on it directly, so the leniency has to sit on the object rather
    than on the caller.
    """

    def __init__(self, encoding: tiktoken.Encoding) -> None:
        self._encoding = encoding

    def encode(self, text: str, **kwargs: Any) -> list[int]:
        kwargs.setdefault("disallowed_special", ())
        return self._encoding.encode(text, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._encoding, name)


class LenientTokenizer(OpenAITokenizer):
    """Counts tokens without rejecting text that contains a special token.

    A book about tokenizers prints `<|endoftext|>` as an example. tiktoken
    refuses to encode that by default, which fails the whole document.
    `chunk_markdown` does the same thing directly, at its own `count`.
    """

    def count_tokens(self, text: str) -> int:
        return len(self.tokenizer.encode(text, disallowed_special=()))

    def get_tokenizer(self) -> Any:
        return _LenientEncoding(self.tokenizer)


def chunk_document_hybrid(
    doc: DoclingDocument,
    max_tokens: int = 512,  # TODO: experiment with this value
    merge_peers: bool = True,  # TODO: experiment with this value
    toc: list[tuple[int, str, int]] = [],
    embedding_model: str = settings.EMBEDDING_MODEL,
) -> list[Chunk]:
    """
    Split a parsed document into embeddable chunks.

    Parameters
    ----------
    doc : DoclingDocument
        The parsed document, as returned by `extract()`.
    max_tokens : int, default 512
        Upper bound per chunk, counted with the embedding model's tokenizer.
    merge_peers : bool, default True
        Let the chunker merge neighbouring chunks that share their metadata.
    toc : list[tuple[int, str, int]], default []
        Outline entries from `get_toc`. Empty for files without an outline,
        the heading path then falls back to docling's own headings.
    embedding_model : str, default `settings.EMBEDDING_MODEL`
        Picks the tokenizer, so that `token_count` matches what the embedder
        will see.

    Returns
    -------
    list[Chunk]
        The chunks in document order, `index` counted from 0. Chunks on the
        document's own contents pages and empty chunks are left out, so the
        count is lower than what the chunker produced.
    """
    tokenizer = LenientTokenizer(
        tokenizer=tiktoken.encoding_for_model(embedding_model),
        max_tokens=max_tokens,
    )
    chunker = HybridChunker(
        tokenizer=tokenizer,
        merge_peers=merge_peers,
    )
    sections = section_paths(toc, len(doc.pages))

    chunk_index: int = 0
    chunks: list[Chunk] = []

    for chunk in tqdm(list(chunker.chunk(dl_doc=doc)), desc="chunking", unit="chunk"):
        labels = sorted({str(item.label) for item in chunk.meta.doc_items})
        if (
            "document_index" in labels
        ):  # skip the book's own toc pages (mostly very cluttered)
            continue
        pages = chunk_pages(chunk)

        section_path = sections.get(pages[0], []) if pages else []
        # With toc: keep the last 2 levels only, the upper ones are shared by many
        #           pages and just dilute the embedding
        # Without toc: fall back to the nearest docling heading, the slide title
        headings = [fix_text(h) for h in chunk.meta.headings or []]
        prefix: list[str] = section_path[-2:] or headings[-1:]
        # joining prefix list and chunk text with a newline
        text: str = normalize("\n".join([*prefix, chunk.text]))
        if not text:
            continue

        chunk_object = Chunk(
            text=text,
            index=chunk_index,
            token_count=tokenizer.count_tokens(text),
            pages=pages,
            metadata={
                "labels": labels,
                "headings": headings,
                "self_refs": [item.self_ref for item in chunk.meta.doc_items],
                "has_formula": "formula" in labels,
                "chunker": {
                    "name": "hybrid",
                    "max_tokens": max_tokens,
                    "merge_peers": merge_peers,
                },
                "section_path": section_path,
            },
        )

        chunks.append(chunk_object)
        chunk_index += 1

    return chunks


def chunk_markdown(
    path: Path,
    max_tokens: int = 512,
    embedding_model: str = settings.EMBEDDING_MODEL,
) -> list[Chunk]:
    """
    Split a markdown file into embeddable chunks, located by line.

    Docling is not used here. Its markdown backend records no provenance, so
    every chunk would come back without a locator. Markdown states its own
    structure, so a markdown parser reads it directly and reports the line
    range of each block.

    Parameters
    ----------
    path : Path
        The markdown file.
    max_tokens : int, default 512
        Upper bound per chunk, counted with the embedding model's tokenizer.
    embedding_model : str, default `settings.EMBEDDING_MODEL`
        Picks the tokenizer, so that `token_count` matches what the embedder
        will see.

    Returns
    -------
    list[Chunk]
        The chunks in document order, `index` counted from 0. `pages` holds
        the first and last source line, 1-based and inclusive. It is a line
        range, not a page list, which `locator_of` tells apart by reading
        back the chunker name written into `metadata`.
    """
    encoder = tiktoken.encoding_for_model(embedding_model)

    def count(text: str) -> int:
        """Count tokens, reading special token strings as ordinary text.

        Parameters
        ----------
        text : str
            The text to measure.

        Returns
        -------
        int
            The token count. `<|endoftext|>` is counted, not raised on.
        """
        return len(encoder.encode(text, disallowed_special=()))

    def split_line(line: str, limit: int) -> list[str]:
        """Cut one line into pieces of at most `limit` tokens.

        Parameters
        ----------
        line : str
            The line to divide. Only called when it exceeds the budget alone.
        limit : int
            The most tokens a piece may hold.

        Returns
        -------
        list[str]
            The pieces in order, cut on token boundaries.
        """
        ids = encoder.encode(line, disallowed_special=())
        return [encoder.decode(ids[i : i + limit]) for i in range(0, len(ids), limit)]

    def prefix_cost(block: MarkdownBlock) -> int:
        """Count the headings `emit` prepends to a chunk starting at a block.

        Parameters
        ----------
        block : MarkdownBlock
            The block that would be first in the chunk.

        Returns
        -------
        int
            The tokens its two innermost headings occupy, 0 when it has none.
        """
        return count("\n".join(block.headings[-2:]))

    # Substituted in place, so a stripped data URI does not shift the lines
    # after it. Notebooks pasted from Colab carry whole images inline
    text: str = MD_IMAGE.sub(r"<!-- \1 -->", path.read_text(encoding="utf-8"))
    # An HTML image carries no alt text in practice, so nothing is kept
    text = HTML_IMAGE.sub("<!-- image -->", text)
    lines: list[str] = text.splitlines(keepends=True)
    tree = SyntaxTreeNode(MarkdownIt("commonmark").enable("table").parse(text))

    blocks: list[MarkdownBlock] = []
    headings: list[str] = []
    for node in tree.children:
        if node.map is None:
            continue
        start, end = node.map  # 0-based, end exclusive
        body: str = "".join(lines[start:end])
        if node.type == "heading":
            # `tag` is h1 through h6, so its digit is the level. Deeper
            # entries are dropped, the new heading closes them
            del headings[int(node.tag[1:]) - 1 :]
            headings.append(body.lstrip("#").strip())
        blocks.append(MarkdownBlock(body, start + 1, end, list(headings), node.type))

    # A block over the budget on its own, usually a long code cell, is cut
    # into pieces that each name the lines they cover
    sized: list[MarkdownBlock] = []
    for block in blocks:
        if count(block.text) <= max_tokens:
            sized.append(block)
            continue
        # A line over the budget has no boundary to cut at, so it is divided
        # by tokens and every piece keeps the line it came from
        numbered: list[tuple[int, str]] = []
        for offset, line in enumerate(block.text.splitlines(keepends=True)):
            here: int = block.start_line + offset
            parts = split_line(line, max_tokens) if count(line) > max_tokens else [line]
            numbered += [(here, part) for part in parts]

        piece: list[str] = []
        first: int | None = None
        previous: int = block.start_line
        for line_no, text in numbered:
            # Closed before the line that would cross, so a piece never holds
            # more than the budget
            if piece and count("".join(piece) + text) > max_tokens:
                sized.append(
                    replace(
                        block,
                        text="".join(piece),
                        start_line=first or block.start_line,
                        end_line=previous,
                    )
                )
                piece, first = [], None
            first = line_no if first is None else first
            previous = line_no
            piece.append(text)
        if piece and first is not None:
            sized.append(replace(block, text="".join(piece), start_line=first))

    chunks: list[Chunk] = []
    group: list[MarkdownBlock] = []

    def emit() -> None:
        """Turn the blocks collected so far into one chunk."""
        if not group:
            return
        # The last two heading levels only, as the pdf path does: the upper
        # ones are shared by many chunks and dilute the embedding
        prefix: list[str] = group[0].headings[-2:]
        body: str = normalize("\n".join([*prefix, "".join(b.text for b in group)]))
        if not body:
            return
        chunks.append(
            Chunk(
                text=body,
                index=len(chunks),
                token_count=count(body),
                pages=[group[0].start_line, group[-1].end_line],
                metadata={
                    "labels": sorted({b.kind for b in group}),
                    "headings": group[0].headings,
                    "has_formula": "$" in body,
                    "chunker": {"name": "markdown", "max_tokens": max_tokens},
                },
            )
        )

    budget: int = 0
    for block in sized:
        size: int = count(block.text)
        if group and budget + size > max_tokens:
            emit()
            group, budget = [], 0
        # `emit` prepends this block's headings, which spend the same budget
        budget = budget or prefix_cost(block)
        group.append(block)
        budget += size
    emit()

    logger.info(f"chunk_markdown: {len(chunks)} chunks from {len(blocks)} blocks")
    return chunks


def save_chunks(chunks: list[Chunk], path: Path) -> None:
    """Saves chunks to a JSON file."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump([asdict(chunk) for chunk in chunks], f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    # only here: at module level this would reconfigure the app's root logger
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )
    logging.getLogger("docling").setLevel("WARNING")

    pdf = Path("./documents/lec_03_structure_from_motion.pdf")
    doc: DoclingDocument = extract(pdf)
    toc: list[tuple[int, str, int]] = get_toc(pdf)

    # the Markdown export, for eyeballing what the chunker was given
    with open(f"{pdf.stem}.docling.md", "w", encoding="utf-8") as f:
        f.write(doc.export_to_markdown())

    chunks = chunk_document_hybrid(doc, toc=toc)
    save_chunks(chunks, Path(f"{pdf.stem}.chunks.json"))
    print(f"Saved chunks to {Path(f'{pdf.stem}.chunks.json')}")
