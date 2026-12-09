import hashlib
import io
import json
import logging
import os
import re
import ssl
import urllib3
import warnings
from flask import Flask, request, jsonify, Response, stream_with_context, session, redirect, send_file
from flask_cors import CORS
from anthropic import Anthropic
from dotenv import load_dotenv
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from database.db import (
    get_db,
    list_users,
    answer_question_with_claude,
    create_workspace,
    email_in_a_workspace,
    get_user_workspace,
    get_workspace_member_by_email,
    get_workspace_members,
    get_workspace_owner,
    link_workspace_member,
    set_workspace_members,
    IntegrityError,
    init_db,
    seed_db,
    get_user_by_email,
    seed_groups,
    seed_documents,
    seed_questions,
    seed_answers,
    seed_question_answers,
    create_user,
    delete_user,
    get_user,
    set_email_verified,
    set_password,
    get_groups,
    get_group_options,
    get_or_create_uncategorized_group,
    get_group,
    create_group,
    update_group,
    delete_group,
    get_questions,
    add_question_hit,
    get_question_hits,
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
from scripts.clean_db import main as clean_db_main
from database import claude_client
import mailer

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

# Browsers allowed to call the API: the React app, plus any origins listed in
# MOBILE_APP_ORIGINS (comma separated) for a hybrid mobile app whose web view
# has its own origin, e.g. "capacitor://localhost,http://localhost". A native
# mobile app is not subject to CORS and needs no entry here.
# Admins are named by email address in the ADMIN_EMAILS setting (comma
# separated), not in the database: an account with one of these addresses,
# once the address is confirmed, may use the /api/admin/users route.
ADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}

CORS_ORIGINS = [FRONTEND_URL] + [
    o.strip() for o in os.environ.get("MOBILE_APP_ORIGINS", "").split(",") if o.strip()
]
CORS(app, resources={r"/api/*": {"origins": CORS_ORIGINS}}, supports_credentials=True)

# Login tokens for clients that cannot use the session cookie (a mobile app,
# another server). Signed with SECRET_KEY, so they need no database table;
# changing SECRET_KEY invalidates all of them.
TOKEN_MAX_AGE = 30 * 24 * 60 * 60  # seconds
_token_serializer = URLSafeTimedSerializer(app.secret_key, salt="api-token")
MIN_PASSWORD_LENGTH = 8
# Links sent by email (see mailer.py) carry tokens signed the same way.
VERIFY_MAX_AGE = 24 * 60 * 60
RESET_MAX_AGE = 60 * 60
_verify_serializer = URLSafeTimedSerializer(app.secret_key, salt="verify-email")
_reset_serializer = URLSafeTimedSerializer(app.secret_key, salt="reset-password")


with app.app_context():
    init_db()
    seed_db()
    try:
        seed_groups()  # loads database/import/groups.json; no-op once any group exists
    except ValueError as e:
        # A mistake in the seed file must not stop the server from starting.
        logger.error("groups were NOT loaded: %s", e)
    try:
        seed_documents()  # loads the SEED_DOCUMENT_FILES from database/import/ that are not documents yet
    except Exception as e:
        logger.error("seed documents were NOT loaded: %s", e)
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


# ── Auth API ──────────────────────────────────────────────────────────────────
# Two ways to stay signed in after login:
#   * the session cookie, used by the React app;
#   * the "token" returned by login/register, sent by other clients (a mobile
#     app) on every request as the header  Authorization: Bearer <token>

def _password_stamp(user):
    """Short fingerprint of the user's current password hash. Stored in login
    and reset tokens, so changing the password invalidates every token issued
    before it (and makes a reset link single-use)."""
    return hashlib.sha256(user["password_hash"].encode()).hexdigest()[:16]


def _issue_token(user):
    return _token_serializer.dumps({"user_id": user["id"], "pw": _password_stamp(user)})


def _current_user_id():
    """The signed-in user's id: from a Bearer token if one is sent, otherwise
    from the session cookie. None when not signed in."""
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        try:
            data = _token_serializer.loads(header[7:].strip(), max_age=TOKEN_MAX_AGE)
            user = get_user(data["user_id"])
        except (BadSignature, KeyError, TypeError):
            return None
        if not user or data.get("pw") != _password_stamp(user):
            return None
        return user["id"]
    return session.get("user_id")


def _is_admin(user):
    return bool(user) and user["email"].lower() in ADMIN_EMAILS and bool(user["email_verified"])


def _user_payload(user):
    """What clients get as "user"; "workspace" is None for a user without one."""
    return {
        "id": user["id"], "name": user["name"], "email": user["email"],
        "workspace": get_user_workspace(user["id"]),
        "is_admin": _is_admin(user),
    }


def _login_response(user, status=200):
    session["user_id"] = user["id"]
    return jsonify({
        "user": _user_payload(user),
        "token": _issue_token(user),
        "token_expires_in": TOKEN_MAX_AGE,
    }), status


def _valid_password(password):
    return isinstance(password, str) and len(password) >= MIN_PASSWORD_LENGTH


def _send_verification(user, lang):
    token = _verify_serializer.dumps({"user_id": user["id"]})
    mailer.send_template("verify", lang, user["email"], user["name"],
                         f"{FRONTEND_URL}/verify-email?token={token}")


EMAIL_PATTERN = r"[^@\s]+@[^@\s]+\.[^@\s]+"
MAX_WORKSPACE_MEMBERS = 20


def _checked_members(raw_members, owner_email, workspace_id=None):
    """A list of members from a request, checked. Returns (members, error);
    error is a Flask response or None. workspace_id is the workspace being
    edited (None at sign-up): its present members may stay on the list."""
    def fail(message, status=400, detail=None):
        body = {"error": message}
        if detail:
            body["detail"] = detail  # the member address the message is about
        return [], (jsonify(body), status)

    if not isinstance(raw_members, list):
        return fail("Members must be a list")
    if len(raw_members) > MAX_WORKSPACE_MEMBERS:
        return fail("Too many workspace members")
    members, seen = [], {owner_email}
    for raw in raw_members:
        raw = raw if isinstance(raw, dict) else {}
        member_name = (raw.get("name") or "").strip()
        member_email = (raw.get("email") or "").strip().lower()
        if not member_name:
            return fail("Member name is required", detail=member_email)
        if not re.fullmatch(EMAIL_PATTERN, member_email):
            return fail("Enter a valid email address for every member", detail=member_email or member_name)
        if member_email in seen:
            return fail("The same email address is entered twice", detail=member_email)
        present = get_workspace_member_by_email(member_email)
        already_here = bool(present) and present["workspace_id"] == workspace_id
        if not already_here and email_in_a_workspace(member_email):
            return fail("This member is already in another workspace", 409, member_email)
        seen.add(member_email)
        members.append({"name": member_name, "email": member_email})
    return members, None


def _workspace_from_request(data, email):
    """The workspace part of a sign-up request, checked.
    Returns (workspace_name, members, error); error is a Flask response or
    None. workspace_name is "" when the user is not creating a workspace."""
    workspace_name = (data.get("workspace_name") or "").strip()
    raw_members = data.get("members") or []
    if not workspace_name:
        if raw_members:
            return "", [], (jsonify({"error": "Workspace name is required"}), 400)
        return "", [], None
    # The rule "a member cannot create a workspace": an address that someone
    # listed as a member of their workspace joins that workspace at sign-up.
    if get_workspace_member_by_email(email):
        return "", [], (jsonify({"error": "A workspace member cannot create a workspace"}), 403)
    members, error = _checked_members(raw_members, email)
    if error:
        return "", [], error
    return workspace_name, members, None


def _send_workspace_invitations(owner, lang, only_emails=None):
    """Tells the members who have no account yet that they were added. Sent
    once the owner's own address is confirmed, and to the members added later
    (only_emails); a failed send is only logged."""
    workspace = get_user_workspace(owner["id"])
    if not workspace or workspace["role"] != "owner" or not mailer.is_configured():
        return
    for member in get_workspace_members(workspace["id"]):
        if member["user_id"] or (only_emails is not None and member["email"] not in only_emails):
            continue
        try:
            mailer.send_template("invite", lang, member["email"], member["name"], f"{FRONTEND_URL}/login",
                                 owner=owner["name"], workspace=workspace["name"])
        except mailer.MailError as e:
            logger.error("workspace invitation to member %s failed: %s", member["id"], e)


def _workspace_response(workspace):
    owner = get_workspace_owner(workspace["id"])
    members = [
        {"name": m["name"], "email": m["email"], "joined": m["user_id"] is not None}
        for m in get_workspace_members(workspace["id"])
    ]
    return jsonify({"workspace": {**workspace, "owner": {"name": owner["name"], "email": owner["email"]},
                                  "members": members}})


@app.route("/api/workspace")
def workspace_get():
    """The signed-in user's workspace with its owner and members."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    workspace = get_user_workspace(user_id)
    if not workspace:
        return jsonify({"workspace": None})
    return _workspace_response(workspace)


@app.route("/api/workspace", methods=["POST"])
def workspace_create():
    """A signed-in user without a workspace creates one:
    {"name", "members": [{"name", "email"}], "lang"}. The checks are those of
    sign-up, so someone listed as a member of a workspace cannot."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if get_user_workspace(user_id):
        return jsonify({"error": "You are already in a workspace"}), 409
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Workspace name is required"}), 400
    user = get_user(user_id)
    workspace_name, members, error = _workspace_from_request(
        {"workspace_name": name, "members": data.get("members")}, user["email"].lower()
    )
    if error:
        return error
    create_workspace(user_id, workspace_name, members)
    if user["email_verified"]:
        _send_workspace_invitations(user, data.get("lang"))
    return _workspace_response(get_user_workspace(user_id)), 201


@app.route("/api/workspace/members", methods=["PUT"])
def workspace_set_members():
    """The owner replaces the list of members: {"members": [{"name", "email"}], "lang"}.
    Members left off the list are removed, new ones are added (and invited by
    email when they have no account yet), names are updated."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    workspace = get_user_workspace(user_id)
    if not workspace or workspace["role"] != "owner":
        return jsonify({"error": "Only the workspace owner can change the members"}), 403
    data = request.get_json(silent=True) or {}
    owner = get_user(user_id)
    members, error = _checked_members(data.get("members") or [], owner["email"].lower(), workspace["id"])
    if error:
        return error
    added = set_workspace_members(workspace["id"], members)
    if added and owner["email_verified"]:
        _send_workspace_invitations(owner, data.get("lang"), only_emails=set(added))
    return _workspace_response(workspace)


@app.route("/api/auth/register", methods=["POST"])
def auth_register():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not name:
        return jsonify({"error": "Name is required"}), 400
    if not re.fullmatch(EMAIL_PATTERN, email):
        return jsonify({"error": "Enter a valid email address"}), 400
    if not _valid_password(password):
        return jsonify({"error": "Password must be at least 8 characters"}), 400
    if get_user_by_email(email):
        return jsonify({"error": "An account with this email already exists"}), 409
    workspace_name, members, error = _workspace_from_request(data, email)
    if error:
        return error
    verified = not mailer.is_configured()
    user = get_user(create_user(name, email, generate_password_hash(password), verified))
    if workspace_name:
        create_workspace(user["id"], workspace_name, members)
    else:
        link_workspace_member(email, user["id"])  # joins the workspace that lists this address, if any
    if verified:
        # No way to send the confirmation link: accept the address as it is.
        logger.warning("email sending is not configured: %s registered without verification", email)
        return _login_response(user, 201)
    try:
        _send_verification(user, data.get("lang"))
    except mailer.MailError as e:
        logger.error("verification email to user %s failed: %s", user["id"], e)
        delete_user(user["id"])  # so the same address can register again
        return jsonify({"error": "Could not send the email. Try again later"}), 502
    return jsonify({"verification_required": True, "email": email}), 201


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    user = get_user_by_email(email) if email else None
    # Same message for an unknown email and a wrong password, so the response
    # does not reveal which emails have an account.
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Wrong email or password"}), 401
    if not user["email_verified"]:
        return jsonify({"error": "Email address is not confirmed", "verification_required": True}), 403
    return _login_response(user)


@app.route("/api/auth/verify-email", methods=["POST"])
def auth_verify_email():
    """Completes registration from the emailed link, and signs the user in."""
    data = request.get_json(silent=True) or {}
    try:
        user = get_user(_verify_serializer.loads(data.get("token") or "", max_age=VERIFY_MAX_AGE)["user_id"])
    except (BadSignature, KeyError, TypeError):
        user = None
    if not user:
        return jsonify({"error": "This link is not valid or has expired"}), 400
    if not user["email_verified"]:
        set_email_verified(user["id"])
        _send_workspace_invitations(user, data.get("lang"))
        user = get_user(user["id"])  # now confirmed (an admin address counts from here on)
    return _login_response(user)


@app.route("/api/auth/resend-verification", methods=["POST"])
def auth_resend_verification():
    data = request.get_json(silent=True) or {}
    user = get_user_by_email((data.get("email") or "").strip().lower())
    # Always "ok": does not reveal whether the address has an account.
    if user and not user["email_verified"] and mailer.is_configured():
        try:
            _send_verification(user, data.get("lang"))
        except mailer.MailError as e:
            logger.error("verification email to user %s failed: %s", user["id"], e)
            return jsonify({"error": "Could not send the email. Try again later"}), 502
    return jsonify({"ok": True})


@app.route("/api/auth/forgot-password", methods=["POST"])
def auth_forgot_password():
    if not mailer.is_configured():
        return jsonify({"error": "Email sending is not set up on this server"}), 503
    data = request.get_json(silent=True) or {}
    user = get_user_by_email((data.get("email") or "").strip().lower())
    # Always "ok": does not reveal whether the address has an account.
    if user:
        token = _reset_serializer.dumps({"user_id": user["id"], "pw": _password_stamp(user)})
        try:
            mailer.send_template("reset", data.get("lang"), user["email"], user["name"],
                                 f"{FRONTEND_URL}/reset-password?token={token}")
        except mailer.MailError as e:
            logger.error("reset email to user %s failed: %s", user["id"], e)
            return jsonify({"error": "Could not send the email. Try again later"}), 502
    return jsonify({"ok": True})


@app.route("/api/auth/reset-password", methods=["POST"])
def auth_reset_password():
    """Sets a new password from the emailed link, and signs the user in."""
    data = request.get_json(silent=True) or {}
    password = data.get("password") or ""
    try:
        token = _reset_serializer.loads(data.get("token") or "", max_age=RESET_MAX_AGE)
        user = get_user(token["user_id"])
    except (BadSignature, KeyError, TypeError):
        user = None
    if not user or token.get("pw") != _password_stamp(user):
        return jsonify({"error": "This link is not valid or has expired"}), 400
    if not _valid_password(password):
        return jsonify({"error": "Password must be at least 8 characters"}), 400
    set_password(user["id"], generate_password_hash(password))
    return _login_response(get_user(user["id"]))


@app.route("/api/auth/demo-login", methods=["POST"])
def demo_login():
    user = get_user_by_email("demo@my.com")
    if not user or not check_password_hash(user["password_hash"], "demo123"):
        return jsonify({"error": "Demo user not available"}), 401
    return _login_response(user)


@app.route("/api/auth/me")
def auth_me():
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"user": None}), 401
    conn = get_db()
    row = conn.execute(
        "SELECT id, name, email, email_verified FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({"user": None}), 401
    return jsonify({"user": _user_payload(row)})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


# ── Groups ────────────────────────────────────────────────────────────────────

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
    except IntegrityError:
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
    except IntegrityError:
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
    except IntegrityError:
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
        question_id = create_question(user_id, int(group_id), values["text"], values["description"], data.get("lang"))
    except IntegrityError:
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
    except IntegrityError:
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
    except IntegrityError:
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
    except IntegrityError:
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
    except IntegrityError:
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
    return jsonify({"content": content})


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
    lang = request.args.get("lang")  # the language selected in the UI: only its questions
    results = search_questions(q, lang=lang)
    logger.info("questions/search q=%r lang=%s -> %d match(es)", q, lang, len(results))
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
        question = get_question(create_question(user_id, group_id, text, None, data.get("lang")))
    add_question_hit(question["id"], user_id)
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
    # "usage" in the answer: what the Claude call of this request cost.
    claude_client.reset_usage()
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
        return jsonify({"error": "Filter text was not found verbatim in any matched document",
                        "usage": claude_client.usage_summary()}), 404
    add_question_hit(question["id"], user_id)
    logger.info("questions/from-filter text=%r -> question id=%s %r", text, question["id"], question["text"])
    return jsonify({**question, "usage": claude_client.usage_summary()}), 201


@app.route("/api/questions/<int:question_id>/claude-answer", methods=["POST"])
def questions_claude_answer(question_id):
    """For a question without a saved answer: Claude answers it from the
    closest documents. An answer found in a document is saved and assigned to
    the question ("saved": true), so the same question is free the next time."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    claude_client.reset_usage()
    try:
        result = answer_question_with_claude(user_id, question_id, data.get("lang"))
    except claude_client.InsufficientCreditsError as e:
        logger.warning("questions/%s/claude-answer: Anthropic account out of credits: %s", question_id, e)
        return jsonify({"error": str(e)}), 402
    except claude_client.ExtractionError as e:
        logger.warning("questions/%s/claude-answer failed: %s", question_id, e)
        return jsonify({"error": str(e)}), 500
    if result is None:
        return jsonify({"error": "Question not found"}), 404
    return jsonify({**result, "usage": claude_client.usage_summary()})


@app.route("/api/questions/<int:question_id>/hits")
def questions_hits(question_id):
    """Who asked the question and when: [{"user_name", "created_at" (UTC)}], the latest first."""
    if not _current_user_id():
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    return jsonify(get_question_hits(question_id))


@app.route("/api/questions/<int:question_id>/hits", methods=["POST"])
def questions_add_hit(question_id):
    """The signed-in user picked this saved question in the search sidebar.
    (/ask and /from-filter record the hit themselves.)"""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not get_question(question_id):
        return jsonify({"error": "Question not found"}), 404
    add_question_hit(question_id, user_id)
    return jsonify({"num_of_hits": len(get_question_hits(question_id))}), 201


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

@app.route("/api/admin/users")
def admin_users():
    """All accounts, for the users named in ADMIN_EMAILS."""
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not _is_admin(get_user(user_id)):
        return jsonify({"error": "Only an administrator can see the users"}), 403
    return jsonify(list_users())


@app.route("/api/admin/clean_db", methods=["POST"])
def admin_clean_db():
    # Wipes history/questions/answers/documents/groups for every user (not just
    # the caller's own data), removes the accounts except the demo user and
    # the administrators, and re-seeds demo content, so only an administrator
    # (ADMIN_EMAILS) may run it.
    user_id = _current_user_id()
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if not _is_admin(get_user(user_id)):
        return jsonify({"error": "Only an administrator can do this"}), 403
    result = clean_db_main(keep_emails=ADMIN_EMAILS)
    logger.info(
        "admin/clean_db user_id=%s created=%d documents, deleted %d users",
        _current_user_id(), len(result["created_documents"]), result["deleted_users"],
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

    claude_client.reset_usage()
    try:
        reply = claude_client.chat_reply(messages, file_ids, data.get("lang"))
        return jsonify({"reply": reply, "usage": claude_client.usage_summary()})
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
