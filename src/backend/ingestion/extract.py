"""
https://github.com/docling-project/docling/blob/main/docs/examples/custom_convert.py
"""

import logging
import time
from functools import lru_cache
from pathlib import Path

import pymupdf
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.document import ConversionResult
from docling.datamodel.pipeline_options import (
    HeadingHierarchyOptions,
    PdfPipelineOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import DocItemLabel
from docling_core.types.doc.document import DoclingDocument

ALLOWED_FILE_SUFFIXES: tuple[str, ...] = (".pdf", ".md", ".txt")

# Docling joins a code item's lines with spaces, and honours an `/ActualText`
# that some typesetters set to the indentation alone, which drops the line.
# Both are avoided by reading code straight from the page.
TEXT_FLAGS: int = (
    pymupdf.TEXT_PRESERVE_WHITESPACE
    | pymupdf.TEXT_PRESERVE_LIGATURES
    | pymupdf.TEXT_MEDIABOX_CLIP
    | pymupdf.TEXT_IGNORE_ACTUALTEXT
)

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_converter(**options) -> DocumentConverter:
    """
    Build a docling converter, cached so the layout model loads only once.

    Parameters
    ----------
    **options : Any
        Pipeline overrides. The defaults below are the project's, and all
        three differ from docling's own.

        do_ocr : bool, default False
            Run OCR over the page images. Lecture material is born digital,
            and OCR is relatively slow without a GPU.
        do_table_structure : bool, default False
            Detect table cells. Off, because tables are not cited.
        heading_hierarchy_options : HeadingHierarchyOptions, default enabled
            Assign a level to every section header. The chunker turns those
            into the heading path.

    Returns
    -------
    DocumentConverter
        A converter configured for PDF input.

    Notes
    -----
    The cache holds a single converter, so a call with different options
    replaces it. Every value has to be hashable, since `lru_cache` keys on
    the arguments, which rules out passing a pydantic options object.
    """
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = options.get("do_ocr", False)
    heading_options = HeadingHierarchyOptions(enabled=True)
    pipeline_options.heading_hierarchy_options = options.get(
        "heading_hierarchy_options", heading_options
    )
    pipeline_options.do_table_structure = options.get("do_table_structure", False)
    # Configure format options for PDF conversion
    doc_converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_options=pipeline_options,
            )
        }
    )
    return doc_converter


def page_lines(page: pymupdf.Page) -> list[tuple[float, float, str]]:
    """Read one page as lines, each with the centre of its bounding box.

    Parameters
    ----------
    page : pymupdf.Page
        The page to read.

    Returns
    -------
    list[tuple[float, float, str]]
        One entry per line: horizontal centre, vertical centre, and the text.
        Centres rather than edges, because a long line can overhang the box
        docling drew around it.
    """
    lines: list[tuple[float, float, str]] = []
    for block in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            x0, y0, x1, y1 = line["bbox"]
            text: str = "".join(span["text"] for span in line["spans"])
            lines.append(((x0 + x1) / 2, (y0 + y1) / 2, text))
    return lines


def repair_code_items(doc: DoclingDocument, path: Path) -> int:
    """Replace the text of every code item with the lines on the page.

    Docling labels code correctly but joins its lines with spaces, so the
    indentation that gives Python its meaning is lost. Reading the lines from
    the page keeps docling's layout, labels, pages and reading order, and only
    changes what the code items say.

    Parameters
    ----------
    doc : DoclingDocument
        The converted document, modified in place.
    path : Path
        The PDF it was converted from.

    Returns
    -------
    int
        How many code items were replaced. Items whose box matched no line are
        left as docling returned them.
    """
    repaired: int = 0
    with pymupdf.open(path) as pdf:
        lines_by_page: dict[int, list[tuple[float, float, str]]] = {}

        for item, _level in doc.iterate_items():
            if getattr(item, "label", None) is not DocItemLabel.CODE:
                continue
            if not item.prov:
                continue

            page_no: int = item.prov[0].page_no
            page: pymupdf.Page = pdf[page_no - 1]
            if page_no not in lines_by_page:
                lines_by_page[page_no] = page_lines(page)

            box = item.prov[0].bbox.to_top_left_origin(page.rect.height)
            inside: list[tuple[float, float, str]] = [
                line
                for line in lines_by_page[page_no]
                if box.l <= line[0] <= box.r and box.t <= line[1] <= box.b
            ]
            if not inside:
                continue

            item.text = "\n".join(text for _x, _y, text in sorted(inside, key=_reading))
            repaired += 1

    logger.info(f"repair_code_items: replaced {repaired} code items in {path.name}")
    return repaired


def _reading(line: tuple[float, float, str]) -> tuple[float, float]:
    """Sort key putting lines in reading order, top to bottom then left."""
    return line[1], line[0]


def extract(path: Path, **options) -> DoclingDocument:
    """
    Parse a file on disk into a typed docling document.

    Parameters
    ----------
    path : Path
        The file to parse. Its suffix must be in `ALLOWED_FILE_SUFFIXES`.
    **options : Any
        Docling pipeline options, passed through to `get_converter`.

    Returns
    -------
    DoclingDocument
        The parsed document: text items carrying page number and bounding
        box, arranged in the document tree.

    Raises
    ------
    ValueError
        If the suffix is not supported, or if docling could only parse the
        document partially.
    """
    if path.suffix.lower() not in ALLOWED_FILE_SUFFIXES:
        raise ValueError(f"File type {path.suffix} is not supported")
    converter = get_converter(**options)

    start_time = time.perf_counter()
    conv_result: ConversionResult = converter.convert(path)

    # a partial parse would leave silent gaps in a system built on page citations
    if conv_result.status is ConversionStatus.PARTIAL_SUCCESS:
        raise ValueError(f"{path.name} only partially converted: {conv_result.errors}")

    logger.info(
        f"extract: {path.name} converted in {time.perf_counter() - start_time:.2f} s"
    )

    document: DoclingDocument = conv_result.document
    if path.suffix.lower() == ".pdf":
        repair_code_items(document, path)

    return document


if __name__ == "__main__":
    # Only configured if extract.py is ran directly. Otherwise, the app's logger used.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )
    doc_path = Path("./documents/lec_03_structure_from_motion.pdf")
    print(extract(path=doc_path).export_to_markdown())
