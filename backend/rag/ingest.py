import logging
from pathlib import Path
from typing import Any

from backend.core.config import settings
from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client
from backend.rag.embeddings import get_embeddings


logger = logging.getLogger(__name__)

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
LEGACY_DOC_ERROR_MESSAGE = "Legacy .doc format not supported. Please convert to .docx before uploading."

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
_INDEX_COLLECTION: Any | None = None  # FIXED: cache the Chroma collection used during ingestion.


def _normalize_text(text: str) -> str:
    return " ".join((text or "").split())


def _chunk_text(text: str) -> list[str]:
    text = _normalize_text(text)
    if not text:
        return []

    chunks: list[str] = []
    words = text.split()  # FIXED: chunk by words so boundaries never split a token.
    current_words: list[str] = []  # FIXED: keep the pending chunk as whole words.
    current_length = 0  # FIXED: track rendered chunk length including spaces.

    for word in words:  # FIXED: build chunks from complete words only.
        separator_length = 1 if current_words else 0  # FIXED: account for spaces between words.
        next_length = current_length + separator_length + len(word)  # FIXED: measure before appending.
        if current_words and next_length > CHUNK_SIZE:  # FIXED: split at the previous word boundary.
            chunks.append(" ".join(current_words))  # FIXED: emit a chunk made only of whole words.
            overlap_words: list[str] = []  # FIXED: rebuild overlap from whole trailing words.
            overlap_length = 0  # FIXED: track overlap length without slicing words.
            for overlap_word in reversed(current_words):  # FIXED: collect trailing words for overlap.
                overlap_separator = 1 if overlap_words else 0  # FIXED: include spaces in overlap length.
                candidate_length = overlap_length + overlap_separator + len(overlap_word)  # FIXED: measure whole-word overlap.
                if overlap_words and candidate_length > CHUNK_OVERLAP:  # FIXED: keep overlap under the configured size.
                    break  # FIXED: stop before exceeding the overlap budget.
                if not overlap_words and len(overlap_word) > CHUNK_OVERLAP:  # FIXED: avoid repeating a giant word forever.
                    break  # FIXED: skip overlap when the trailing word alone is too large.
                overlap_words.insert(0, overlap_word)  # FIXED: preserve original word order in overlap.
                overlap_length = candidate_length  # FIXED: update overlap length after accepting a word.
            current_words = overlap_words  # FIXED: start the next chunk at a word boundary.
            current_length = len(" ".join(current_words))  # FIXED: recompute rendered length after overlap.
            separator_length = 1 if current_words else 0  # FIXED: recalculate space before adding the current word.
            next_length = current_length + separator_length + len(word)  # FIXED: recalculate with overlap included.
        current_words.append(word)  # FIXED: append a complete word only.
        current_length = next_length  # FIXED: maintain accurate rendered length.

    if current_words:  # FIXED: emit the final whole-word chunk.
        chunks.append(" ".join(current_words))  # FIXED: final chunk preserves word boundaries.
    return chunks


def _normalize_visibility(visibility: str) -> str:
    normalized_visibility = str(visibility or "student").strip().lower()
    if normalized_visibility not in {"student", "faculty"}:
        return "student"
    return normalized_visibility


def _fallback_sections(path: Path, content: str | None = None) -> list[dict[str, Any]]:
    return [{"text": content or path.name, "page": 0}]


def _extract_pdf(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        sections: list[dict[str, Any]] = []
        for page_index, page in enumerate(reader.pages):
            page_text = _normalize_text(page.extract_text() or "")
            if page_text:
                sections.append({"text": page_text, "page": page_index + 1})
        if not sections:
            logger.warning("No readable text found in PDF %s; using filename as content", path.name)
            return _fallback_sections(path), len(reader.pages)
        return sections, len(reader.pages)
    except Exception as exc:
        logger.warning("PDF extraction failed for %s; using filename as content: %s", path.name, exc)
        return _fallback_sections(path), None


def _extract_plain_text(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            raw_text = handle.read()
        text = _normalize_text(raw_text)
        if not text:
            logger.warning("No readable text found in %s; using filename as content", path.name)
            return _fallback_sections(path), None
        return [{"text": text, "page": 0}], None
    except Exception as exc:
        logger.warning("Text extraction failed for %s; using filename as content: %s", path.name, exc)
        return _fallback_sections(path), None


def _extract_word(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    if path.suffix.lower() == ".doc":
        raise ValueError(LEGACY_DOC_ERROR_MESSAGE)

    try:
        if path.suffix.lower() != ".docx":
            logger.warning("Word extraction is unsupported for %s; using filename as content", path.name)
            return _fallback_sections(path), None

        from docx import Document

        document = Document(str(path))
        parts: list[str] = []
        parts.extend(paragraph.text for paragraph in document.paragraphs if paragraph.text)
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text for cell in row.cells if cell.text]
                if cells:
                    parts.append(" | ".join(cells))

        text = _normalize_text("\n".join(parts))
        if not text:
            logger.warning("No readable text found in Word document %s; using filename as content", path.name)
            return _fallback_sections(path), None
        return [{"text": text, "page": 0}], None
    except Exception as exc:
        logger.warning("Word extraction failed for %s; falling back to plain text: %s", path.name, exc)
        return _extract_plain_text(path)


def _extract_powerpoint(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    try:
        if path.suffix.lower() != ".pptx":
            logger.warning("PowerPoint extraction is unsupported for %s; using filename as content", path.name)
            return _fallback_sections(path), None

        from pptx import Presentation

        presentation = Presentation(str(path))
        sections: list[dict[str, Any]] = []
        for slide_index, slide in enumerate(presentation.slides):
            parts: list[str] = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text:
                    parts.append(shape.text)
            text = _normalize_text("\n".join(parts))
            if text:
                sections.append({"text": text, "page": slide_index + 1})

        if not sections:
            logger.warning("No readable text found in PowerPoint %s; using filename as content", path.name)
            return _fallback_sections(path), len(presentation.slides)
        return sections, len(presentation.slides)
    except Exception as exc:
        logger.warning("PowerPoint extraction failed for %s; using filename as content: %s", path.name, exc)
        return _fallback_sections(path), None


def _extract_excel(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    try:
        import openpyxl

        workbook = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        sections: list[dict[str, Any]] = []
        for sheet_index, sheet in enumerate(workbook.worksheets):
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                values = [str(value) for value in row if value is not None]
                if values:
                    rows.append(", ".join(values))
            text = _normalize_text("\n".join(rows))
            if text:
                sections.append({"text": f"{sheet.title}\n{text}", "page": sheet_index + 1})

        if not sections:
            logger.warning("No readable text found in spreadsheet %s; using filename as content", path.name)
            return _fallback_sections(path), len(workbook.worksheets)
        return sections, len(workbook.worksheets)
    except Exception as exc:
        logger.warning("Spreadsheet extraction failed for %s; using filename as content: %s", path.name, exc)
        return _fallback_sections(path), None


def _extract_image(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    import os
    try:
        import pytesseract
        from PIL import Image as PILImage

        tesseract_path = os.getenv("TESSERACT_CMD")  # FIXED: allow deployments to configure Tesseract via env var.
        if tesseract_path:  # FIXED: leave pytesseract PATH discovery untouched when unset.
            pytesseract.pytesseract.tesseract_cmd = tesseract_path  # FIXED: use explicit Tesseract command only when provided.

        img = PILImage.open(str(path))
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')

        text = pytesseract.image_to_string(img, lang='eng').strip()
        text = _normalize_text(text)

        if len(text) < 10:
            logger.warning(
                "OCR returned very little text for %s, using filename",
                path.name
            )
            return _fallback_sections(path, f"Image document: {path.name}"), None

        logger.info("OCR extracted %d characters from %s", len(text), path.name)
        return [{"text": text, "page": 1}], 1

    except ImportError:
        logger.warning(
            "pytesseract or Pillow not installed, using filename for %s",
            path.name
        )
        return _fallback_sections(path, f"Image document: {path.name}"), None
    except Exception as exc:
        logger.warning(
            "OCR failed for %s, using filename: %s", path.name, exc
        )
        return _fallback_sections(path, f"Image document: {path.name}"), None


def _extract_unsupported(path: Path) -> tuple[list[dict[str, Any]], int | None]:
    logger.warning("Unsupported document format %s; using filename as content", path.suffix.lower())  # FIXED: remove unreachable defensive wrapper around logging.
    return _fallback_sections(path), None  # FIXED: return the standard fallback directly.


def _index_sections(
    path: Path,
    sections: list[dict[str, Any]],
    visibility: str,
    pages: int | None,
) -> dict[str, Any]:
    global _INDEX_COLLECTION  # FIXED: reuse the ingestion collection after first lookup.
    settings.chroma_dir.mkdir(parents=True, exist_ok=True)
    normalized_visibility = _normalize_visibility(visibility)
    embeddings = get_embeddings()

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict[str, Any]] = []

    if not sections:
        sections = _fallback_sections(path)

    for section_index, section in enumerate(sections):
        section_text = str(section.get("text") or path.name)
        page = section.get("page", 0)
        chunks = _chunk_text(section_text) or [path.name]
        for chunk_index, chunk in enumerate(chunks):
            doc_id = f"{path.stem}-{path.suffix.lstrip('.')}-s{section_index + 1}-c{chunk_index + 1}"  # FIXED: include extension to avoid same-stem document ID collisions.
            ids.append(doc_id)
            documents.append(chunk)
            metadatas.append(
                {
                    "source": path.name,
                    "page": page,
                    "chunk_index": chunk_index + 1,
                    "visibility": normalized_visibility,
                }
            )

    vectors = embeddings.embed_documents(documents)
    if _INDEX_COLLECTION is None:  # FIXED: avoid repeated get_or_create_collection calls during ingest.
        client = get_chroma_client(required=True)  # FIXED: create the Chroma client only when the cached collection is missing.
        _INDEX_COLLECTION = client.get_or_create_collection(name=COLLECTION_NAME)  # FIXED: cache the collection object for future ingests.
    collection = _INDEX_COLLECTION  # FIXED: use the cached Chroma collection.

    try:
        collection.delete(where={"source": path.name})
    except Exception:
        pass

    collection.add(
        ids=ids,
        documents=documents,
        metadatas=metadatas,
        embeddings=vectors,
    )

    return {
        "status": "indexed",
        "file": path.name,
        "chunks": len(documents),
        "pages": pages,
        "visibility": normalized_visibility,
    }


def ingest_pdf(file_path: str | Path, visibility: str = "student") -> dict[str, Any]:
    """Ingest a PDF file into ChromaDB."""
    path = Path(file_path)
    sections, pages = _extract_pdf(path)
    return _index_sections(path, sections, visibility, pages)


def ingest_text(file_path: str | Path, visibility: str = "student") -> dict[str, Any]:
    """Ingest a plain-text or CSV file into ChromaDB."""
    path = Path(file_path)
    sections, pages = _extract_plain_text(path)
    return _index_sections(path, sections, visibility, pages)


def ingest_document(file_path: str | Path, visibility: str = "student") -> dict[str, Any]:
    """Dispatch ingestion based on file extension."""
    path = Path(file_path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return ingest_pdf(path, visibility=visibility)
    if ext in {".txt", ".csv"}:
        return ingest_text(path, visibility=visibility)
    if ext in {".doc", ".docx"}:
        try:
            sections, pages = _extract_word(path)
        except ValueError as exc:
            if ext == ".doc" and str(exc) == LEGACY_DOC_ERROR_MESSAGE:
                return {
                    "status": "error",
                    "file": path.name,
                    "error": "legacy_doc_not_supported",
                    "message": str(exc),
                }
            raise
        return _index_sections(path, sections, visibility, pages)
    if ext in {".ppt", ".pptx"}:
        sections, pages = _extract_powerpoint(path)
        return _index_sections(path, sections, visibility, pages)
    if ext in {".xls", ".xlsx"}:
        sections, pages = _extract_excel(path)
        return _index_sections(path, sections, visibility, pages)
    if ext in IMAGE_EXTENSIONS:
        sections, pages = _extract_image(path)
        return _index_sections(path, sections, visibility, pages)

    sections, pages = _extract_unsupported(path)
    return _index_sections(path, sections, visibility, pages)
