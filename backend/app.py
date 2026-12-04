import io
import json
import logging
import os
import ssl
import urllib3
import sqlite3
import warnings
from flask import Flask, request, jsonify, Response, stream_with_context, session, redirect, send_file
from flask_cors import CORS
from anthropic import Anthropic
from dotenv import load_dotenv
from authlib.integrations.flask_client import OAuth
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash
from database.db import (
    get_db,
    init_db,
    seed_db,
    get_user_by_email,
    seed_groups,
    seed_questions,
    seed_answers,
    seed_question_answers,
    get_or_create_google_user,
    get_groups,
    get_group_options,
    get_or_create_uncategorized_group,
    UNCATEGORIZED_GROUP_NAME,
    get_group,
    create_group,
    update_group,
    delete_group,
    get_questions,
    get_question,
    create_question,
    create_question_from_filter,
    find_question_by_text,
    backfill_question_embeddings,
    update_question,
    delete_question,
    get_answers,
    get_answer,
    create_answer,
    update_answer,
    delete_answer,
    backfill_answer_embeddings,
    get_assigned_answers,
    get_unassigned_answers,
    assign_answer,
    unassign_answer,
    search_questions,
    get_candidate_answers,
    mark_answer_fixed,
    mark_answer_not_fixed,
    backfill_document_groups,
    backfill_document_embeddings,
    get_documents,
    get_document,
    get_document_pdf,
    set_document_claude_file_id,
    create_document,
    update_document,
    delete_document,
    search_documents,
)
from scripts.clean_db import main as clean_db_main, _find_group_id as find_group_id_by_filename
from database import claude_client

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()


ssl._create_default_https_context = ssl._create_unverified_context
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
# pip-system-certs reads the Windows cert store for TLS trust (needed behind Avast's
# HTTPS scanning); one unrelated malformed entry there triggers this harmless warning.
warnings.filterwarnings("ignore", message="Bad certificate in Windows certificate store")

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
VITE_SERVER_URL = os.environ.get("VITE_SERVER_URL", "http://localhost:5000")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")
# In production, frontend and backend live on different *.onrender.com subdomains —
# each counts as its own "site", so the session cookie needs SameSite=None to be sent
# on cross-site fetches. SameSite=None requires Secure, which in turn requires HTTPS,
# so both must flip together with FLASK_ENV (Secure cookies are dropped over local http).
IS_PRODUCTION = os.environ.get("FLASK_ENV") == "production"
app.config.update(
    SESSION_COOKIE_SAMESITE="None" if IS_PRODUCTION else "Lax",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
)

# CORS(app, supports_credentials=True, origins=[FRONTEND_URL])
# This explicitly allows your React application domain
CORS(app, resources={r"/api/*": {"origins": FRONTEND_URL}}, supports_credentials=True)


# client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
# MODEL = os.environ.get("MODEL", "claude-sonnet-5")

oauth = OAuth(app)
logger.info("GOOGLE_CLIENT_ID=%s", os.environ.get("GOOGLE_CLIENT_ID"))
logger.info("GOOGLE_CLIENT_SECRET set: %s", bool(os.environ.get("GOOGLE_CLIENT_SECRET")))
google = oauth.register(
    name="google",
    client_id=os.environ.get("GOOGLE_CLIENT_ID"),
    client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

# GOOGLE_REDIRECT_URI = f"{FRONTEND_URL}/auth/google/callback"
GOOGLE_REDIRECT_URI = f"{VITE_SERVER_URL}/auth/google/callback"


with app.app_context():
    init_db()
    seed_db()
    try:
        seed_groups()  # loads database/import/groups.json; no-op once any group exists
    except ValueError as e:
        # A mistake in the seed file must not stop the server from starting.
        logger.error("groups were NOT loaded: %s", e)
    # seed_questions()
    # seed_answers()
    # seed_question_answers()
    # backfill_document_groups()
    # backfill_document_embeddings()
    # backfill_answer_embeddings()
    # backfill_question_embeddings()


# ── Errors ────────────────────────────────────────────────────────────────────

@app.errorhandler(Exception)
def handle_error(e):
    """API errors are always JSON. Flask's default error pages are HTML, which
    the React app can't parse (`Unexpected token '<'`) and which hide the cause."""
    if isinstance(e, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": e.description or e.name}), e.code
        return e
    logger.exception("unhandled error on %s %s", request.method, request.path)
    return jsonify({"error": f"Server error: {type(e).__name__}: {e}"}), 500


# ── Google OAuth ──────────────────────────────────────────────────────────────

@app.route("/auth/google")
def google_login():
    return google.authorize_redirect(GOOGLE_REDIRECT_URI)


@app.route("/auth/google/callback")
def google_callback():
    token = google.authorize_access_token()
    user_info = token.get("userinfo")
    user = get_or_create_google_user(
        name=user_info["name"],
        email=user_info["email"],
        google_id=user_info["sub"],
    )
    session["user_id"] = user["id"]
    return redirect(FRONTEND_URL)


# ── Auth API ──────────────────────────────────────────────────────────────────

@app.route("/api/auth/demo-login", methods=["POST"])
def demo_login():
    user = get_user_by_email("demo@my.com")
    if not user or not check_password_hash(user["password_hash"], "demo123"):
        return jsonify({"error": "Demo user not available"}), 401
    session["user_id"] = user["id"]
    return jsonify({"user": {"id": user["id"], "name": user["name"], "email": user["email"]}})


@app.route("/api/auth/me")
def auth_me():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"user": None}), 401
    conn = get_db()
    row = conn.execute(
        "SELECT id, name, email FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({"user": None}), 401
    return jsonify({"user": dict(row)})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


# ── Groups ────────────────────────────────────────────────────────────────────

def _current_user_id():
    return session.get("user_id")


def _parse_group_payload(data):
    """Validate a group create/update payload. Returns (values, error) where
    error is a message string, or (values, None) on success."""
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip() or None
    raw_parent_id = data.get("parent_id")
    values = {"name": name, "description": description, "parent_id": raw_parent_id}

    if not name:
        return values, "Name is required"

    parent_id = None
    if raw_parent_id not in (None, "", "null"):
        try:
            parent_id = int(raw_parent_id)
        except (TypeError, ValueError):
            return values, "Invalid parent group"
        if not get_group(parent_id):
            return values, "Parent group does not exist"

    return {"name": name, "description": description, "parent_id": parent_id}, None


@app.route("/api/groups")
def groups_list():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    parent_id = request.args.get("parent_id")
    parent_id = int(parent_id) if parent_id not in (None, "", "null") else None
    name = request.args.get("name") or None
    return jsonify(get_groups(parent_id=parent_id, name=name))


@app.route("/api/groups/options")
def groups_options():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    get_or_create_uncategorized_group(user_id)  # guarantee it's selectable, e.g. as the document-form default
    return jsonify(get_group_options())


@app.route("/api/groups/<int:group_id>")
def groups_get(group_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    group = get_group(group_id)
    if not group:
        return jsonify({"error": "Group not found"}), 404
    return jsonify(group)


@app.route("/api/groups", methods=["POST"])
def groups_create():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    values, error = _parse_group_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        group_id = create_group(user_id, values["name"], values["parent_id"], values["description"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "A group with this name already exists under the same parent", "values": values}), 400
    return jsonify(get_group(group_id)), 201


@app.route("/api/groups/<int:group_id>", methods=["PUT"])
def groups_update(group_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_group(group_id):
        return jsonify({"error": "Group not found"}), 404
    data = request.get_json(force=True) or {}
    values, error = _parse_group_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        update_group(group_id, values["name"], values["parent_id"], values["description"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "A group with this name already exists under the same parent", "values": values}), 400
    return jsonify(get_group(group_id))


@app.route("/api/groups/<int:group_id>", methods=["DELETE"])
def groups_delete(group_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_group(group_id):
        return jsonify({"error": "Group not found"}), 404
    try:
        delete_group(group_id)
    except sqlite3.IntegrityError:
        return jsonify({"error": "Cannot delete a group that still has child groups or questions"}), 400
    return jsonify({"ok": True})


# ── Questions ─────────────────────────────────────────────────────────────────

def _parse_question_payload(data):
    """Validate a question create/update payload. Returns (values, error)."""
    text = (data.get("text") or "").strip()
    description = (data.get("description") or "").strip() or None
    values = {"text": text, "description": description}

    if not text:
        return values, "Text is required"

    return values, None


@app.route("/api/questions")
def questions_list():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    group_id = request.args.get("group_id")
    if not group_id:
        return jsonify({"error": "group_id is required"}), 400
    return jsonify(get_questions(int(group_id)))


@app.route("/api/questions", methods=["POST"])
def questions_create():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    group_id = data.get("group_id")
    if not group_id or not get_group(int(group_id)):
        return jsonify({"error": "Group does not exist"}), 400
    values, error = _parse_question_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        question_id = create_question(user_id, int(group_id), values["text"], values["description"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "A question with this text already exists", "values": values}), 400
    return jsonify(get_question(question_id)), 201


@app.route("/api/questions/<int:question_id>", methods=["PUT"])
def questions_update(question_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    data = request.get_json(force=True) or {}
    values, error = _parse_question_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        update_question(question_id, values["text"], values["description"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "A question with this text already exists", "values": values}), 400
    return jsonify(get_question(question_id))


@app.route("/api/questions/<int:question_id>", methods=["DELETE"])
def questions_delete(question_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    delete_question(question_id)
    return jsonify({"ok": True})


# ── Answers ───────────────────────────────────────────────────────────────────

def _parse_answer_payload(data):
    """Validate an answer create/update payload. Returns (values, error)."""
    short_desc = (data.get("short_desc") or "").strip()
    description = (data.get("description") or "").strip() or None
    link = (data.get("link") or "").strip() or None
    values = {"short_desc": short_desc, "description": description, "link": link}

    if not short_desc:
        return values, "Short description is required"

    return values, None


@app.route("/api/answers")
def answers_list():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    name = request.args.get("name") or None
    return jsonify(get_answers(name=name))


@app.route("/api/answers/<int:answer_id>")
def answers_get(answer_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    answer = get_answer(answer_id)
    if not answer:
        return jsonify({"error": "Answer not found"}), 404
    return jsonify(answer)


@app.route("/api/answers", methods=["POST"])
def answers_create():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    values, error = _parse_answer_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        answer_id = create_answer(user_id, values["short_desc"], values["description"], values["link"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "An answer with this short description already exists", "values": values}), 400
    return jsonify(get_answer(answer_id)), 201


@app.route("/api/answers/<int:answer_id>", methods=["PUT"])
def answers_update(answer_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_answer(answer_id):
        return jsonify({"error": "Answer not found"}), 404
    data = request.get_json(force=True) or {}
    values, error = _parse_answer_payload(data)
    if error:
        return jsonify({"error": error, "values": values}), 400
    try:
        update_answer(answer_id, values["short_desc"], values["description"], values["link"])
    except sqlite3.IntegrityError:
        return jsonify({"error": "An answer with this short description already exists", "values": values}), 400
    return jsonify(get_answer(answer_id))


@app.route("/api/answers/<int:answer_id>", methods=["DELETE"])
def answers_delete(answer_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_answer(answer_id):
        return jsonify({"error": "Answer not found"}), 404
    try:
        delete_answer(answer_id)
    except sqlite3.IntegrityError:
        return jsonify({"error": "Cannot delete an answer that is still assigned to questions"}), 400
    return jsonify({"ok": True})


# ── Documents ─────────────────────────────────────────────────────────────────

def _parse_document_payload(data):
    """Validate a document create/update payload. Returns (values, error)."""
    description = (data.get("description") or "").strip()
    content = (data.get("content") or "").strip()
    link = (data.get("link") or "").strip() or None
    raw_group_id = data.get("group_id")
    values = {"description": description, "content": content, "link": link, "group_id": raw_group_id}

    if not description:
        return values, "Description is required"
    if not content:
        return values, "Content is required"

    group_id = None
    if raw_group_id not in (None, "", "null"):
        try:
            group_id = int(raw_group_id)
        except (TypeError, ValueError):
            return values, "Invalid group"
    if not group_id or not get_group(group_id):
        return values, "Group is required"

    return {"description": description, "content": content, "link": link, "group_id": group_id}, None


@app.route("/api/documents")
def documents_list():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    name = request.args.get("name") or None
    group_id = request.args.get("group_id")
    group_id = int(group_id) if group_id not in (None, "", "null") else None
    return jsonify(get_documents(name=name, group_id=group_id))


@app.route("/api/documents/search")
def documents_search():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    q = request.args.get("q") or ""
    if not q:
        return jsonify([])
    return jsonify(search_documents(q))


@app.route("/api/documents/<int:document_id>")
def documents_get(document_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    document = get_document(document_id)
    if not document:
        return jsonify({"error": "Document not found"}), 404
    return jsonify(document)


UNSUPPORTED_FILE_ERROR = "A PDF or text file is required (" + ", ".join(claude_client.TEXT_EXTENSIONS) + ")"


def _read_pdf_upload():
    file = request.files.get("file")
    if not file or not file.filename:
        return None, None
    return file.filename, file.read()


def _document_form_and_upload():
    """Reads the document form plus its optional file. Returns
    (values, error, filename, data). If the form's content is empty but a file
    is attached, the content is extracted from the file here, so saving does
    not depend on the browser's earlier extract call having succeeded."""
    filename, data = _read_pdf_upload()
    form = request.form.to_dict()
    if filename and not claude_client.is_supported_file(filename):
        values, _ = _parse_document_payload(form)
        return values, UNSUPPORTED_FILE_ERROR, filename, data
    extract_error = None
    if filename and not (form.get("content") or "").strip():
        try:
            form["content"] = "\n\n".join(claude_client.extract_pages(filename, data))
        except ValueError as e:
            extract_error = str(e)
    values, error = _parse_document_payload(form)
    if error == "Content is required":
        if extract_error:
            error = extract_error
        elif filename:
            error = "No readable text was found in this file"
        else:
            error = "Content is required: upload a PDF or text file to fill it"
    return values, error, filename, data


def _upload_pdf_for_claude(pdf_filename, pdf_data):
    """Best-effort Anthropic Files API upload for a freshly-uploaded PDF —
    returns the file_id, or None if there's no PDF or the upload fails (an
    Anthropic outage shouldn't block creating/editing a document)."""
    if not pdf_data:
        return None
    try:
        return claude_client.upload_file(pdf_filename, pdf_data)
    except Exception as e:
        logger.warning("documents: Anthropic upload failed for %r, continuing without it: %s", pdf_filename, e)
        return None


@app.route("/api/documents", methods=["POST"])
def documents_create():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    values, error, pdf_filename, pdf_data = _document_form_and_upload()
    if error:
        return jsonify({"error": error, "values": values}), 400
    claude_file_id = _upload_pdf_for_claude(pdf_filename, pdf_data)
    document_id = create_document(
        user_id, values["group_id"], values["description"], values["content"], values["link"],
        pdf_filename, pdf_data, claude_file_id,
    )
    return jsonify(get_document(document_id)), 201


@app.route("/api/documents/<int:document_id>", methods=["PUT"])
def documents_update(document_id):
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    document = get_document(document_id)
    if not document:
        return jsonify({"error": "Document not found"}), 404
    if document["user_id"] != user_id:
        return jsonify({"error": "Only the creator can modify this document"}), 403
    values, error, pdf_filename, pdf_data = _document_form_and_upload()
    if error:
        return jsonify({"error": error, "values": values}), 400
    claude_file_id = _upload_pdf_for_claude(pdf_filename, pdf_data)
    update_document(
        document_id, values["group_id"], values["description"], values["content"], values["link"],
        pdf_filename, pdf_data, claude_file_id,
    )
    return jsonify(get_document(document_id))


@app.route("/api/documents/<int:document_id>", methods=["DELETE"])
def documents_delete(document_id):
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    document = get_document(document_id)
    if not document:
        return jsonify({"error": "Document not found"}), 404
    if document["user_id"] != user_id:
        return jsonify({"error": "Only the creator can delete this document"}), 403
    delete_document(document_id)
    return jsonify({"ok": True})


def _suggest_group_id(filename, text):
    """Best-effort guess of the group an uploaded document belongs in, so the
    form can preselect it: Claude judges by content, and if that call fails
    the file name is matched against group names instead. Returns None when
    nothing fits (the form then keeps its default)."""
    options = [g for g in get_group_options() if g["name"] != UNCATEGORIZED_GROUP_NAME]
    by_id = {g["id"]: g for g in options}

    def path(group):
        names = []
        while group and len(names) < 20:  # the cap guards against a parent loop
            names.append(group["name"])
            group = by_id.get(group["parent_id"])
        return " / ".join(reversed(names))

    try:
        return claude_client.suggest_group(filename, text, [{"id": g["id"], "path": path(g)} for g in options])
    except claude_client.ExtractionError as e:
        logger.warning("documents: group suggestion by Claude failed for %r, matching by file name: %s", filename, e)
        return find_group_id_by_filename(options, filename)


@app.route("/api/documents/extract-pdf", methods=["POST"])
def documents_extract_pdf():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    file = request.files.get("file")
    if not file or not claude_client.is_supported_file(file.filename):
        return jsonify({"error": UNSUPPORTED_FILE_ERROR}), 400
    try:
        pages = claude_client.extract_pages(file.filename, file.read())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    content = json.dumps({"filename": file.filename, "pages": pages}, ensure_ascii=False)
    return jsonify({"content": content, "group_id": _suggest_group_id(file.filename, "\n\n".join(pages))})


@app.route("/api/documents/<int:document_id>/pdf")
def documents_get_pdf(document_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_document(document_id):
        return jsonify({"error": "Document not found"}), 404
    pdf = get_document_pdf(document_id)
    if not pdf:
        return jsonify({"error": "No file stored for this document"}), 404
    filename = pdf["pdf_filename"] or "document.pdf"
    if claude_client.is_pdf(filename):
        return send_file(io.BytesIO(pdf["pdf_data"]), mimetype="application/pdf", download_name=filename)
    # Text uploads (which may be HTML) are always sent as a plain-text
    # attachment so the browser never renders them on this origin.
    return send_file(
        io.BytesIO(pdf["pdf_data"]),
        mimetype="text/plain",
        as_attachment=True,
        download_name=filename,
    )


# ── Question <-> Answer assignment ────────────────────────────────────────────

@app.route("/api/questions/<int:question_id>/answers")
def question_assigned_answers(question_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    return jsonify(get_assigned_answers(question_id))


@app.route("/api/questions/<int:question_id>/answers/unassigned")
def question_unassigned_answers(question_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    name = request.args.get("name") or None
    return jsonify(get_unassigned_answers(question_id, name=name))


@app.route("/api/questions/<int:question_id>/answers/assign", methods=["POST"])
def question_answers_assign(question_id):
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    data = request.get_json(force=True) or {}
    answer_id = data.get("answer_id")
    if not answer_id or not get_answer(int(answer_id)):
        return jsonify({"error": "Answer does not exist"}), 400
    assign_answer(user_id, question_id, int(answer_id))
    return jsonify(get_question(question_id)), 201


@app.route("/api/questions/<int:question_id>/answers/<int:answer_id>/unassign", methods=["POST"])
def question_answers_unassign(question_id, answer_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    unassign_answer(question_id, answer_id)
    return jsonify(get_question(question_id))


# ── Sidebar: question search, candidate answers, fixed/not-fixed ─────────────

@app.route("/api/questions/search")
def questions_search():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    q = request.args.get("q") or ""
    if not q:
        return jsonify([])
    results = search_questions(q)
    logger.info("questions/search q=%r -> %d match(es)", q, len(results))
    return jsonify(results)


@app.route("/api/questions/ask", methods=["POST"])
def questions_ask():
    """Saves a question exactly as the user typed it in the sidebar (under the
    'Uncategorized' group) and returns it, or returns the existing question
    with that same text. Unlike /from-filter this never depends on a document
    matching, so an asked question is always recorded."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    text = " ".join((data.get("text") or "").split())
    if not text:
        return jsonify({"error": "Type a question first"}), 400
    question = find_question_by_text(text)
    created = question is None
    if created:
        group_id = get_or_create_uncategorized_group(user_id)
        question = get_question(create_question(user_id, group_id, text, None))
    logger.info("questions/ask text=%r -> question id=%s (%s)", text, question["id"], "new" if created else "existing")
    return jsonify(question), 201 if created else 200


@app.route("/api/questions/from-filter", methods=["POST"])
def questions_create_from_filter():
    """Persist a sidebar search filter as a real question (under the
    'Uncategorized' group) once it's been matched to a document, so it — and
    its vector-searched candidate answers — can be found directly next time."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Text is required"}), 400
    try:
        question = create_question_from_filter(user_id, text, data.get("lang"))
    except claude_client.InsufficientCreditsError as e:
        logger.warning("questions/from-filter: Anthropic account out of credits: %s", e)
        return jsonify({"error": str(e)}), 402
    except claude_client.ExtractionError as e:
        logger.warning("questions/from-filter claude extraction failed: %s", e)
        return jsonify({"error": str(e)}), 500
    if not question:
        logger.info("questions/from-filter text=%r -> no matching document content", text)
        return jsonify({"error": "Filter text was not found verbatim in any matched document"}), 404
    logger.info("questions/from-filter text=%r -> question id=%s %r", text, question["id"], question["text"])
    return jsonify(question), 201


@app.route("/api/questions/<int:question_id>/candidate-answers")
def questions_candidate_answers(question_id):
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    candidates = get_candidate_answers(question_id)
    logger.info("questions/%s/candidate-answers -> %d candidate(s)", question_id, len(candidates))
    return jsonify(candidates)


@app.route("/api/questions/<int:question_id>/answers/<int:answer_id>/fixed", methods=["POST"])
def questions_answer_fixed(question_id, answer_id):
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    if not get_answer(answer_id):
        return jsonify({"error": "Answer not found"}), 404
    mark_answer_fixed(user_id, question_id, answer_id)
    return jsonify({"ok": True})


@app.route("/api/questions/<int:question_id>/answers/<int:answer_id>/not-fixed", methods=["POST"])
def questions_answer_not_fixed(question_id, answer_id):
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    if not get_answer(answer_id):
        return jsonify({"error": "Answer not found"}), 404
    mark_answer_not_fixed(user_id, question_id, answer_id)
    return jsonify({"ok": True})


# ── Admin ─────────────────────────────────────────────────────────────────────

@app.route("/api/admin/clean_db", methods=["POST"])
def admin_clean_db():
    # Wipes history/questions/answers/documents/groups for every user (not just
    # the caller's own data) and re-seeds demo content, so it's dev-only.
    # if IS_PRODUCTION:
    #     return jsonify({"error": "Not available in production"}), 403
    # if not _current_user_id():
    #     return jsonify({"error": "Not authenticated"}), 401
    result = clean_db_main()
    logger.info(
        "admin/clean_db user_id=%s created=%d documents", _current_user_id(), len(result["created_documents"])
    )
    return jsonify(result)


# ── Chat ──────────────────────────────────────────────────────────────────────

@app.route("/api/chat", methods=["POST"])
def chat():
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(force=True) or {}
    messages = data.get("messages", [])
    if not messages:
        return jsonify({"error": "messages is required"}), 400

    # Optional: attach one document's original PDF as native context via the
    # Anthropic Files API, so Claude answers from the actual file (layout,
    # tables, images) rather than its plain-text extraction. Documents
    # imported via clean_db.py already have a cached claude_file_id; anything
    # else uploads on first use and caches it for next time.
    file_ids = []
    document_id = data.get("document_id")
    if document_id is not None:
        document = get_document(document_id)
        if document and document.get("claude_file_id"):
            file_ids.append(document["claude_file_id"])
        else:
            pdf = get_document_pdf(document_id)
            if pdf:
                # Best-effort: if the upload fails, answer without the file.
                file_id = _upload_pdf_for_claude(pdf["pdf_filename"], pdf["pdf_data"])
                if file_id:
                    set_document_claude_file_id(document_id, file_id)
                    file_ids.append(file_id)

    try:
        reply = claude_client.chat_reply(messages, file_ids, data.get("lang"))
        return jsonify({"reply": reply})
    except claude_client.InsufficientCreditsError as e:
        logger.warning("chat: Anthropic account out of credits: %s", e)
        return jsonify({"error": str(e)}), 402
    except Exception as e:
        logger.warning("chat failed: %s", e)
        return jsonify({"error": str(e)}), 500


# @app.route("/api/chat/stream", methods=["POST"])
# def chat_stream():
#     data = request.get_json(force=True) or {}
#     messages = data.get("messages", [])
#     if not messages:
#         return jsonify({"error": "messages is required"}), 400

#     def generate():
#         with client.messages.stream(
#             model=MODEL,
#             max_tokens=1024,
#             messages=messages,
#         ) as stream:
#             for text in stream.text_stream:
#                 yield text

#     return Response(stream_with_context(generate()), mimetype="text/plain")


if __name__ == "__main__":
    app.run(debug=True, port=5000)
