import base64
import io
import logging
import os
import threading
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
    "es": "Spanish",
}


# ── What a request cost ───────────────────────────────────────────────────────
# Anthropic's list prices in USD per million tokens (input, output), as of
# November 2026: https://www.anthropic.com/pricing. Update them when the
# prices or MODEL change; a model missing here is reported without a cost.
PRICES_PER_MILLION_TOKENS = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

_meter = threading.local()  # tokens used by the Claude calls of the current request


def reset_usage() -> None:
    """Call at the start of a request whose cost is reported to the client."""
    _meter.input_tokens = 0
    _meter.output_tokens = 0


def _record_usage(usage) -> None:
    _meter.input_tokens = getattr(_meter, "input_tokens", 0) + (usage.input_tokens or 0)
    _meter.output_tokens = getattr(_meter, "output_tokens", 0) + (usage.output_tokens or 0)


def usage_summary() -> dict:
    """Tokens used by the Claude calls since reset_usage(), and their price.
    cost_usd is None when the model's price is not in the table above."""
    input_tokens = getattr(_meter, "input_tokens", 0)
    output_tokens = getattr(_meter, "output_tokens", 0)
    model = _model_name()
    price = PRICES_PER_MILLION_TOKENS.get(model)
    cost = None
    if price:
        cost = round((input_tokens * price[0] + output_tokens * price[1]) / 1_000_000, 6)
    return {"model": model, "input_tokens": input_tokens, "output_tokens": output_tokens, "cost_usd": cost}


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
    _record_usage(response.usage)

    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise ExtractionError(f"unusable response, stop_reason={response.stop_reason!r}")

    logger.info(
        "claude_client/extract_filter_matches filter=%r documents=%d -> %d extraction(s) "
        "input_tokens=%s output_tokens=%s",
        filter_text, len(documents), len(response.parsed_output.extractions),
        response.usage.input_tokens, response.usage.output_tokens,
    )
    return response.parsed_output.extractions


class DocumentAnswer(BaseModel):
    found: bool = Field(description="True only if one of the given documents "
        "contains the information that answers the question.")
    document_id: Optional[int] = Field(None, description="Id of the document "
        "the answer was taken from. Required when found is true, otherwise null.")
    answer_short: Optional[str] = Field(None, description="The answer in one "
        "line, 80 characters or fewer. Required when found is true, otherwise null.")
    answer: str = Field(description="The full answer to show the user, as "
        "plain text without Markdown.")


def answer_from_documents(
    question: str, documents: list[dict], lang: Optional[str] = None
) -> DocumentAnswer:
    """documents: [{"id", "description", "text"}, ...], possibly empty.
    Answers the question from them, or, when none has the answer, from
    general knowledge with found=false. Raises ExtractionError on any
    API/parsing failure."""
    doc_blocks = "\n\n".join(
        f"--- Document id={d['id']} ---\n"
        f"Description: {d['description'] or '(none)'}\n"
        f"Content:\n{d['text'][:MAX_DOCUMENT_CHARS]}"
        for d in documents
    ) or "(no documents)"
    prompt = (
        "A user of a company knowledge base asked this question:\n"
        f"  {question!r}\n\n"
        "Below are the company's documents that a vector search judged closest "
        "to it; some or all may be about something else.\n\n"
        "If one of them contains the answer, set found=true, give that "
        "document's id, and write the answer using only what the document "
        "says: complete enough to act on, and short. This answer is saved in "
        "the knowledge base and shown to later users who ask the same thing, "
        "so write it to stand on its own, without mentioning the document or "
        "this request.\n\n"
        "If none of them contains the answer, set found=false and "
        "document_id=null, say in the first sentence that the company's "
        "documents do not cover this, and then answer briefly from general "
        "knowledge if you can.\n\n"
        "Write plain text: no Markdown headings, tables or bold; short "
        "paragraphs, and lines starting with a dash for a list.\n\n"
        f"{doc_blocks}"
    )
    try:
        response = _get_client().messages.parse(
            model=_model_name(),
            max_tokens=4096,
            system=_language_instruction(lang),
            messages=[{"role": "user", "content": prompt}],
            output_format=DocumentAnswer,
        )
    except Exception as e:
        raise _wrap_anthropic_error(e) from e
    _record_usage(response.usage)
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise ExtractionError(f"unusable response, stop_reason={response.stop_reason!r}")
    logger.info(
        "claude_client/answer_from_documents question=%r documents=%d -> found=%s "
        "input_tokens=%s output_tokens=%s",
        question, len(documents), response.parsed_output.found,
        response.usage.input_tokens, response.usage.output_tokens,
    )
    return response.parsed_output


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
    _record_usage(response.usage)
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
    _record_usage(response.usage)
    return "".join(block.text for block in response.content if block.type == "text")
