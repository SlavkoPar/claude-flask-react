import base64
import io
import logging
import os
from typing import Optional

import anthropic
from anthropic import Anthropic
from pydantic import BaseModel, Field
from pypdf import PdfReader

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-fable-5-2"
MAX_DOCUMENT_CHARS = 8000  # per-document cost guard, not a feature

_client: Optional[Anthropic] = None


def _get_client() -> Anthropic:
    global _client
    if _client is None:
        kwargs = {}
        if not os.environ.get("RENDER"):
            # Local development only: skip certificate checks, the same
            # relaxation app.py/vector_store.py apply for this PC's intercepted
            # HTTPS. DefaultHttpxClient is the SDK's own client class, so it is
            # always the HTTP library the installed SDK expects (newer versions
            # use httpx2 and reject a client built from the httpx package).
            kwargs["http_client"] = anthropic.DefaultHttpxClient(verify=False)
        _client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"), **kwargs)
    return _client


def _model_name() -> str:
    return os.environ.get("MODEL", DEFAULT_MODEL)


DEFAULT_ANSWER_LANGUAGE = "Serbian, written in Latin script (latinica)"


# Languages the UI lets the user pick (frontend/src/context/LanguageContext.jsx).
ANSWER_LANGUAGES = {
    "sr": "Serbian, written in Latin script (latinica)",
    "en": "English",
}


def _language_instruction(lang: Optional[str] = None) -> str:
    """System prompt fixing the language Claude writes in: the language the
    user selected in the UI (`lang`, a key of ANSWER_LANGUAGES), or, when none
    was sent, the ANSWER_LANGUAGE env var, or Serbian."""
    language = ANSWER_LANGUAGES.get(lang) or os.environ.get("ANSWER_LANGUAGE", DEFAULT_ANSWER_LANGUAGE)
    return (
        f"Write all of your output in {language}, even when the source "
        "documents or the user's text are in another language. Use a "
        "different language only if the user explicitly asks for one. Keep "
        "product names, code and other proper names in their original form."
    )


class DocumentExtraction(BaseModel):
    document_id: int
    relevant: bool = Field(description="True only if this document actually "
        "contains information that answers or matches the filter phrase.")
    question_text: Optional[str] = Field(None, description="A short, "
        "question-like sentence based on the text surrounding the match. "
        "Required when relevant is true, otherwise null.")
    answer_short: Optional[str] = Field(None, description="Concise summary, "
        "80 chars or fewer. Required when relevant is true, otherwise null.")
    answer_detail: Optional[str] = Field(None, description="The fuller "
        "supporting context from the document. Required when relevant is "
        "true, otherwise null.")


class FilterExtractionResult(BaseModel):
    extractions: list[DocumentExtraction]


class ExtractionError(Exception):
    """Any failure to obtain/parse a Claude extraction. Caller must catch
    this and fall back to the existing regex-based extraction."""


class InsufficientCreditsError(ExtractionError):
    """The Anthropic account has no usable credit balance for this request.
    Subclasses ExtractionError so existing `except ExtractionError` catches
    still work unchanged; callers that want to react specifically (e.g. a
    distinct HTTP 402 instead of a generic 500) can catch this one first."""


def _wrap_anthropic_error(e: Exception) -> ExtractionError:
    if isinstance(e, anthropic.APIStatusError) and "credit balance is too low" in str(e).lower():
        return InsufficientCreditsError(str(e))
    return ExtractionError(str(e))


def extract_filter_matches(
    filter_text: str, documents: list[dict], lang: Optional[str] = None
) -> list[DocumentExtraction]:
    """documents: [{"id": int, "description": str|None, "text": str}, ...]
    (text = db._document_full_text output). Returns one DocumentExtraction
    per input document. Raises ExtractionError on any API/parsing failure."""
    if not documents:
        return []

    doc_blocks = "\n\n".join(
        f"--- Document id={d['id']} ---\n"
        f"Description: {d['description'] or '(none)'}\n"
        f"Content:\n{d['text'][:MAX_DOCUMENT_CHARS]}"
        for d in documents
    )
    prompt = (
        "A user typed this search filter while looking for a question/answer pair:\n"
        f"  {filter_text!r}\n\n"
        "Below are candidate documents a vector search judged loosely related. "
        "For EACH document, decide whether it actually contains information "
        "that answers or matches the filter phrase, and extract a question/"
        "answer pair from it if so. Return exactly one extraction entry per "
        "document listed (matched by document_id); for any document that "
        "is not actually relevant, set relevant=false and leave the other "
        "fields null.\n\n"
        f"{doc_blocks}"
    )

    try:
        response = _get_client().messages.parse(
            model=_model_name(),
            max_tokens=4096,
            system=_language_instruction(lang),
            messages=[{"role": "user", "content": prompt}],
            output_format=FilterExtractionResult,
        )
    except Exception as e:
        raise _wrap_anthropic_error(e) from e

    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise ExtractionError(f"unusable response, stop_reason={response.stop_reason!r}")

    logger.info(
        "claude_client/extract_filter_matches filter=%r documents=%d -> %d extraction(s) "
        "input_tokens=%s output_tokens=%s",
        filter_text, len(documents), len(response.parsed_output.extractions),
        response.usage.input_tokens, response.usage.output_tokens,
    )
    return response.parsed_output.extractions


FILES_API_BETA = "files-api-2025-04-14"


# Text formats accepted for upload alongside PDF. A `document` content block
# only takes PDF or plain text, so all of these are sent to Claude as
# text/plain (UTF-8) whatever their extension.
TEXT_EXTENSIONS = (
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".ini", ".log",
)


def is_pdf(filename: Optional[str]) -> bool:
    return bool(filename) and filename.lower().endswith(".pdf")


def is_text_file(filename: Optional[str]) -> bool:
    return bool(filename) and filename.lower().endswith(TEXT_EXTENSIONS)


def is_supported_file(filename: Optional[str]) -> bool:
    return is_pdf(filename) or is_text_file(filename)


def decode_text(data: bytes) -> str:
    """Decodes an uploaded text file. Raises ValueError if it looks binary."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if b"\x00" in data:
        # UTF-16 without a byte-order mark: for mostly-Latin text every other
        # byte is zero. Anything else containing zero bytes is binary.
        if len(data) % 2 == 0:
            for encoding, zero_bytes in (("utf-16-le", data[1::2]), ("utf-16-be", data[0::2])):
                if zero_bytes.count(0) > len(zero_bytes) * 0.6:
                    try:
                        return data.decode(encoding)
                    except UnicodeDecodeError:
                        break
        raise ValueError("file is not text")
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def upload_file(filename: str, data: bytes) -> str:
    """Uploads a PDF or text file via the Anthropic Files API. Returns the
    file_id, which can be referenced as a `document` content block in later
    messages instead of re-sending the raw bytes."""
    if is_pdf(filename):
        mime_type = "application/pdf"
    else:
        data = decode_text(data).encode("utf-8")
        mime_type = "text/plain"
    uploaded = _get_client().beta.files.upload(
        file=(filename, data, mime_type),
        betas=[FILES_API_BETA],
    )
    return uploaded.id


class GroupSuggestion(BaseModel):
    group_id: Optional[int] = Field(None, description="The id of the single "
        "best-fitting group from the list, or null if none of them fits.")


GROUP_SUGGESTION_CHARS = 4000  # how much of the document Claude sees; a cost guard


def suggest_group(filename: str, text: str, groups: list[dict]) -> Optional[int]:
    """Picks the group an uploaded document belongs in, judging by its file
    name and the start of its text. groups: [{"id": int, "path": str}, ...],
    where path is the full name, e.g. "VOĆE / JABUKE". Returns a group id from
    that list, or None if Claude finds no fitting group. Raises
    ExtractionError on any API failure."""
    if not groups:
        return None
    group_lines = "\n".join(f"- id={g['id']}: {g['path']}" for g in groups)
    prompt = (
        "A document was uploaded to a knowledge base whose documents are "
        "filed into groups. Choose the one group this document belongs in. "
        "Prefer the most specific group that fits (a sub-group over its "
        "parent). If no group is a reasonable fit, return null instead of "
        "guessing.\n\n"
        f"Groups:\n{group_lines}\n\n"
        f"File name: {filename}\n\n"
        f"Start of the document:\n{text[:GROUP_SUGGESTION_CHARS]}"
    )
    try:
        response = _get_client().messages.parse(
            model=_model_name(),
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
            output_format=GroupSuggestion,
        )
    except Exception as e:
        raise _wrap_anthropic_error(e) from e
    if response.parsed_output is None:
        raise ExtractionError(f"unusable response, stop_reason={response.stop_reason!r}")
    group_id = response.parsed_output.group_id
    logger.info(
        "claude_client/suggest_group file=%r groups=%d -> %s input_tokens=%s output_tokens=%s",
        filename, len(groups), group_id, response.usage.input_tokens, response.usage.output_tokens,
    )
    # Never trust an id that is not one of the choices offered.
    return group_id if any(g["id"] == group_id for g in groups) else None


PAGE_SEPARATOR = "=====PAGE====="


def transcribe_pdf(data: bytes) -> list[str]:
    """Reads the text of a PDF that has no text layer (a scan or photo) by
    letting Claude look at the pages. Returns one string per page, in the
    document's own language. Raises ExtractionError on any API failure."""
    prompt = (
        "Transcribe all text in this document exactly as written, in its "
        "original language. Do not translate, summarize or add commentary. "
        "Describe a figure or diagram in one short bracketed line only if it "
        f"carries information. Put a line containing only {PAGE_SEPARATOR} "
        "between pages. If the document contains no readable text at all, "
        "reply with nothing."
    )
    try:
        response = _get_client().messages.create(
            model=_model_name(),
            max_tokens=16000,
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.standard_b64encode(data).decode("ascii"),
                }},
                {"type": "text", "text": prompt},
            ]}],
        )
    except Exception as e:
        raise _wrap_anthropic_error(e) from e
    text = "".join(block.text for block in response.content if block.type == "text")
    logger.info(
        "claude_client/transcribe_pdf bytes=%d -> %d chars stop_reason=%s input_tokens=%s output_tokens=%s",
        len(data), len(text), response.stop_reason, response.usage.input_tokens, response.usage.output_tokens,
    )
    if not text.strip() and response.stop_reason != "end_turn":
        raise ExtractionError(f"Claude returned no text (stop reason: {response.stop_reason})")
    return [page.strip() for page in text.split(PAGE_SEPARATOR) if page.strip()]


def extract_pages(filename: str, data: bytes) -> list[str]:
    """Text of a document file as a list of pages (a text file is a single
    page). Used for uploads and for the clean_db import. Raises ValueError
    with a user-facing message if the file can't be read or holds no text."""
    if not data:
        raise ValueError(f"The file {filename!r} arrived empty (0 bytes). Save and close it, then select it again")
    if is_pdf(filename):
        try:
            pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
        except Exception as e:
            raise ValueError(f"Could not read PDF file ({type(e).__name__}: {e})")
        if any(page.strip() for page in pages):
            return pages
        # No text layer (a scanned or photographed document): let Claude read the pages.
        try:
            pages = transcribe_pdf(data)
        except ExtractionError as e:
            logger.warning("extract_pages: Claude transcription failed for %r: %s", filename, e)
            raise ValueError(f"This PDF has no text layer and Claude could not read it: {e}")
        if not pages:
            raise ValueError(
                "This PDF has no text layer, and Claude found no readable text in it"
            )
        return pages
    try:
        text = decode_text(data)
    except ValueError:
        raise ValueError("Could not read file as text")
    if not text.strip():
        raise ValueError(f"The file {filename!r} contains only blank space ({len(data)} bytes)")
    return [text]


def chat_reply(messages: list[dict], file_ids: Optional[list[str]] = None, lang: Optional[str] = None) -> str:
    """messages: [{"role": "user"|"assistant", "content": str}, ...] (the
    Chat.jsx contract). file_ids: Files-API ids (from upload_file) attached
    as native document context on the final (current) user turn only —
    earlier turns are sent as plain text history. Returns the reply text.
    Raises ExtractionError (or InsufficientCreditsError) on any API failure."""
    if not messages:
        return ""

    *history, last = messages
    content = [
        {"type": "document", "source": {"type": "file", "file_id": file_id}}
        for file_id in (file_ids or [])
    ]
    content.append({"type": "text", "text": last["content"]})

    try:
        response = _get_client().beta.messages.create(
            model=_model_name(),
            max_tokens=1024,
            system=_language_instruction(lang),
            messages=[*history, {"role": "user", "content": content}],
            betas=[FILES_API_BETA],
        )
    except Exception as e:
        raise _wrap_anthropic_error(e) from e
    return "".join(block.text for block in response.content if block.type == "text")
