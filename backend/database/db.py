import json
import logging
import os
import sqlite3
from werkzeug.security import generate_password_hash

from database import claude_client
from database import pg
from database import vector_store

logger = logging.getLogger(__name__)

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "my.db")
IMPORT_DIR = os.path.join(os.path.dirname(__file__), "import")


# Raised when a row breaks a UNIQUE or foreign-key rule, by either database.
IntegrityError = (sqlite3.IntegrityError, pg.IntegrityError)


def database_url():
    """The PostgreSQL connection string, or "" to use the SQLite file DB_PATH.
    Read on every call, because .env is loaded after this module is imported."""
    return (os.environ.get("DATABASE_URL") or "").strip()


def is_postgres():
    return bool(database_url())


def get_db():
    """A new connection: PostgreSQL when DATABASE_URL is set (Render), else the
    local SQLite file. The queries below are written for SQLite; database/pg.py
    adapts them for PostgreSQL."""
    url = database_url()
    if url:
        return pg.connect(url)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _add_column(conn, table, definition):
    """Migration step: adds a column to a table created before the column
    existed. Returns True if SQLite added it now."""
    if is_postgres():
        conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {definition}")
        conn.commit()
        return False
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
        conn.commit()
        return True
    except sqlite3.OperationalError:
        return False  # column already exists


def _sync_id_sequence(conn, table):
    """After rows were inserted with explicit ids: makes PostgreSQL's id
    counter continue after the highest id. SQLite does this by itself."""
    if is_postgres():
        conn.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM {table}), 1))"
        )


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            google_id TEXT UNIQUE,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    # Migration: add google_id to databases created before this column existed
    if _add_column(conn, "users", "google_id TEXT"):
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_id "
            "ON users (google_id) WHERE google_id IS NOT NULL"
        )
        conn.commit()
    # Migration: email_verified. Accounts that existed before email
    # verification was introduced (the default) count as verified; accounts
    # registered from now on are inserted with 0 until they confirm.
    _add_column(conn, "users", "email_verified INTEGER NOT NULL DEFAULT 1")
    # A workspace is created by its owner at sign-up, together with the list
    # of its members (name and email). A member row has no user until the
    # person with that email creates an account (user_id is filled in then).
    conn.execute("""
        CREATE TABLE IF NOT EXISTS workspaces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            owner_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS workspace_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            user_id INTEGER REFERENCES users(id),
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    conn.close()

    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parent_id INTEGER REFERENCES groups(id),
            user_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            description TEXT,
            has_child_groups INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE (parent_id, name)
        )
    """)
    conn.commit()
    # Migration: add num_of_questions to databases created before this column existed
    _add_column(conn, "groups", "num_of_questions INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_groups_parent_name ON groups (parent_id, name)"
    )
    conn.commit()
    conn.close()

    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            group_id INTEGER NOT NULL REFERENCES groups(id),
            text TEXT NOT NULL UNIQUE,
            description TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            modified_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    # Migration: add num_of_assigned_answers to databases created before this column existed
    _add_column(conn, "questions", "num_of_assigned_answers INTEGER NOT NULL DEFAULT 0")
    # Migration: add modified_at to databases created before this column existed
    _add_column(conn, "questions", "modified_at TEXT")
    conn.execute("UPDATE questions SET modified_at = created_at WHERE modified_at IS NULL")
    conn.commit()
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_questions_text ON questions (text)")
    conn.commit()
    # Migration: the language a question is written in ("sr", "en", "es"), so
    # the search sidebar lists the questions of the selected language. NULL:
    # not known, listed in every language.
    _add_column(conn, "questions", "lang TEXT")
    for row in conn.execute("SELECT id, text FROM questions WHERE lang IS NULL").fetchall():
        guessed = guess_language(row["text"])
        if guessed:
            conn.execute("UPDATE questions SET lang = ? WHERE id = ?", (guessed, row["id"]))
    conn.commit()
    conn.close()

    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            short_desc TEXT NOT NULL UNIQUE,
            description TEXT,
            link TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_answers_short_desc ON answers (short_desc)")
    conn.commit()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS question_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id INTEGER NOT NULL REFERENCES questions(id),
            answer_id INTEGER NOT NULL REFERENCES answers(id),
            clicks_to_Fixed INTEGER DEFAULT 0,
            user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id INTEGER NOT NULL REFERENCES questions(id),
            answer_id INTEGER NOT NULL REFERENCES answers(id),
            user_id INTEGER NOT NULL REFERENCES users(id),
            action TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    # One row each time a user asks a question in the search sidebar: who and when.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS question_hits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id INTEGER NOT NULL REFERENCES questions(id),
            user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_question_hits_question ON question_hits (question_id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            group_id INTEGER REFERENCES groups(id),
            description TEXT NOT NULL,
            content TEXT NOT NULL,
            link TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    # Migration: add pdf_filename/pdf_data to databases created before the
    # original PDF upload was also stored (not just its extracted text)
    _add_column(conn, "documents", "pdf_filename TEXT")
    _add_column(conn, "documents", "pdf_data BLOB")
    # Migration: add group_id to databases created before documents were
    # grouped. Left nullable here (existing rows have none yet) — see
    # backfill_document_groups(), which files them under "Uncategorized".
    _add_column(conn, "documents", "group_id INTEGER REFERENCES groups(id)")
    # Migration: add claude_file_id — caches the Anthropic Files API file_id
    # for a document's PDF (uploaded at import/creation time) so callers like
    # /api/chat can reference it without re-uploading the same bytes.
    _add_column(conn, "documents", "claude_file_id TEXT")
    # Counts stored before a group's count included its child groups.
    _recompute_all_num_of_questions(conn)
    conn.commit()
    conn.close()


def seed_db():
    conn = get_db()
    row = conn.execute("SELECT id FROM users LIMIT 1").fetchone()
    if row:
        conn.close()
        return
    conn.execute(
        "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
        ("Demo User", "demo@my.com", generate_password_hash("demo123")),
    )
    conn.commit()
    conn.close()


def _check_groups_tree(nodes, enclosing_id, seen_ids, problems, path=""):
    """Collects every problem in a groups.json tree into `problems`."""
    for node in nodes:
        name = (node.get("name") or "").strip()
        label = f"{path}/{name or '?'}"
        if not name:
            problems.append(f"{label}: a group has no name")
        group_id = node.get("id")
        if group_id is not None:
            if group_id in seen_ids:
                problems.append(f"{label}: id {group_id} is already used by {seen_ids[group_id]}")
            else:
                seen_ids[group_id] = label
        if path and node.get("parent_id") not in (None, enclosing_id):
            problems.append(
                f"{label}: parent_id {node['parent_id']} contradicts the group it is nested under"
            )
        _check_groups_tree(node.get("children") or [], group_id, seen_ids, problems, label)


def _insert_group_tree(conn, node, parent_id):
    """Inserts one groups.json node and, recursively, its "children"."""
    columns, params = ["parent_id", "user_id", "name", "description"], [
        parent_id, 1, node["name"].strip(), node.get("description"),
    ]
    for column in ("id", "created_at"):  # optional: the database fills them in when absent
        if node.get(column) is not None:
            columns.append(column)
            params.append(node[column])
    cursor = conn.execute(
        f"INSERT INTO groups ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})", params
    )
    if node.get("id") is not None:
        _sync_id_sequence(conn, "groups")  # so ids assigned to later groups do not collide
    for child in node.get("children") or []:
        _insert_group_tree(conn, child, cursor.lastrowid)


def seed_groups():
    """Loads database/import/groups.json once (no-op if any group exists).

    The file is a list of groups. A group's child groups can be given either
    nested in its "children" list (to any depth) or as separate entries whose
    "parent_id" is the parent's "id"; both styles can be mixed. "id" and
    "created_at" are optional. Raises ValueError listing every problem if the
    file is inconsistent, without inserting anything."""
    conn = get_db()
    try:
        if conn.execute("SELECT id FROM groups LIMIT 1").fetchone():
            return
        groups = read_groups_file()

        # Top-level entries may point at each other through parent_id in any
        # order, so insert in passes: each pass adds those whose parent exists.
        inserted_ids = set()
        pending = list(groups)
        try:
            while pending:
                ready = [g for g in pending if g.get("parent_id") is None or g["parent_id"] in inserted_ids]
                if not ready:
                    names = ", ".join(g["name"] for g in pending)
                    raise ValueError(f"groups.json is inconsistent: parent_id values form a loop ({names})")
                for g in ready:
                    _insert_group_tree(conn, g, g.get("parent_id"))
                inserted_ids = {row["id"] for row in conn.execute("SELECT id FROM groups")}
                pending = [g for g in pending if g not in ready]
        except IntegrityError as e:
            # e.g. two groups with the same name under one parent
            raise ValueError(f"groups.json is inconsistent: {e}") from e

        conn.execute("""
            UPDATE groups SET has_child_groups = 1
            WHERE id IN (SELECT DISTINCT parent_id FROM groups WHERE parent_id IS NOT NULL)
        """)
        conn.commit()
    finally:
        conn.close()  # closing without commit discards a partly inserted tree


def read_groups_file():
    """Returns the parsed groups.json. Raises ValueError listing every problem
    found (duplicate ids, a parent_id that matches no group, ...)."""
    with open(os.path.join(IMPORT_DIR, "groups.json"), encoding="utf-8") as f:
        groups = json.load(f)
    seen_ids, problems = {}, []
    _check_groups_tree(groups, None, seen_ids, problems)
    for g in groups:
        if g.get("parent_id") is not None and g["parent_id"] not in seen_ids:
            problems.append(f"/{g.get('name') or '?'}: parent_id {g['parent_id']} does not match any group id")
    if problems:
        raise ValueError("groups.json is inconsistent:\n  " + "\n  ".join(problems))
    return groups


def seed_questions():
    conn = get_db()
    row = conn.execute("SELECT id FROM questions LIMIT 1").fetchone()
    if row:
        conn.close()
        return
    with open(os.path.join(IMPORT_DIR, "questions.json"), encoding="utf-8") as f:
        questions = json.load(f)
    for q in questions:
        conn.execute(
            "INSERT INTO questions (id, user_id, group_id, text, description, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (q["id"], 1, q["group_id"], q["text"], q["description"], q["created_at"]),
        )
    _sync_id_sequence(conn, "questions")
    _recompute_all_num_of_questions(conn)
    conn.commit()
    conn.close()


def seed_answers():
    conn = get_db()
    row = conn.execute("SELECT id FROM answers LIMIT 1").fetchone()
    if row:
        conn.close()
        return
    with open(os.path.join(IMPORT_DIR, "answers.json"), encoding="utf-8") as f:
        answers = json.load(f)
    for a in answers:
        conn.execute(
            "INSERT INTO answers (id, user_id, short_desc, description, link, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (a["id"], 1, a["short_desc"], a["description"], a["link"], a["created_at"]),
        )
    _sync_id_sequence(conn, "answers")
    conn.commit()
    conn.close()


def seed_question_answers():
    conn = get_db()
    row = conn.execute("SELECT id FROM question_answers LIMIT 1").fetchone()
    if row:
        conn.close()
        return
    with open(os.path.join(IMPORT_DIR, "question_answers.json"), encoding="utf-8") as f:
        question_answers = json.load(f)
    for qa in question_answers:
        conn.execute(
            "INSERT INTO question_answers (id, question_id, answer_id, user_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (qa["id"], qa["question_id"], qa["answer_id"], 1, qa["created_at"]),
        )
    _sync_id_sequence(conn, "question_answers")
    conn.execute("""
        UPDATE questions SET num_of_assigned_answers =
            (SELECT COUNT(*) FROM question_answers qa WHERE qa.question_id = questions.id)
    """)
    conn.commit()
    conn.close()


def get_user_by_email(email):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE lower(email) = lower(?)", (email,)).fetchone()
    conn.close()
    return dict(user) if user else None


def get_user(user_id):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return dict(user) if user else None


def create_user(name, email, password_hash, email_verified=False):
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO users (name, email, password_hash, email_verified) VALUES (?, ?, ?, ?)",
        (name, email, password_hash, int(email_verified)),
    )
    conn.commit()
    user_id = cursor.lastrowid
    conn.close()
    return user_id


def delete_user(user_id):
    """Removes an account that never got as far as signing in (its
    confirmation email could not be sent), with the workspace it created. A
    member's place in someone else's workspace stays, without the account."""
    conn = get_db()
    try:
        workspace = conn.execute("SELECT id FROM workspaces WHERE owner_id = ?", (user_id,)).fetchone()
        if workspace:
            conn.execute("DELETE FROM workspace_members WHERE workspace_id = ?", (workspace["id"],))
            conn.execute("DELETE FROM workspaces WHERE id = ?", (workspace["id"],))
        conn.execute("UPDATE workspace_members SET user_id = NULL WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def list_users():
    """Every account with its workspace, for the admin's Users page."""
    conn = get_db()
    rows = conn.execute(
        "SELECT u.id, u.name, u.email, u.email_verified, u.created_at, "
        "ow.name AS owned_workspace, mw.name AS member_workspace "
        "FROM users u "
        "LEFT JOIN workspaces ow ON ow.owner_id = u.id "
        "LEFT JOIN workspace_members m ON m.user_id = u.id "
        "LEFT JOIN workspaces mw ON mw.id = m.workspace_id "
        "ORDER BY u.id"
    ).fetchall()
    conn.close()
    users = []
    for r in rows:
        workspace = None
        if r["owned_workspace"]:
            workspace = {"name": r["owned_workspace"], "role": "owner"}
        elif r["member_workspace"]:
            workspace = {"name": r["member_workspace"], "role": "member"}
        users.append({
            "id": r["id"], "name": r["name"], "email": r["email"],
            "email_verified": bool(r["email_verified"]), "created_at": r["created_at"],
            "workspace": workspace,
        })
    return users


# ── Workspaces ────────────────────────────────────────────────────────────────
# Emails are stored lower-cased (app.py normalizes them), so "=" compares them.

def create_workspace(owner_id, name, members):
    """members: [{"name", "email"}, ...]. A member who already has an account
    is linked to it at once. Returns the workspace id."""
    conn = get_db()
    try:
        workspace_id = conn.execute(
            "INSERT INTO workspaces (name, owner_id) VALUES (?, ?)", (name, owner_id)
        ).lastrowid
        for member in members:
            user = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (member["email"],)).fetchone()
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, name, email, user_id) VALUES (?, ?, ?, ?)",
                (workspace_id, member["name"], member["email"], user["id"] if user else None),
            )
        conn.commit()
    finally:
        conn.close()
    return workspace_id


def set_workspace_members(workspace_id, members):
    """Makes the workspace's members exactly `members` ([{"name", "email"}, ...]):
    removes the others, adds the new ones (linked at once to an existing
    account), updates the names. Returns the emails that were added."""
    conn = get_db()
    try:
        present = {
            row["email"]: row["id"]
            for row in conn.execute("SELECT id, email FROM workspace_members WHERE workspace_id = ?", (workspace_id,))
        }
        wanted = {member["email"] for member in members}
        for email, member_id in present.items():
            if email not in wanted:
                conn.execute("DELETE FROM workspace_members WHERE id = ?", (member_id,))
        added = []
        for member in members:
            if member["email"] in present:
                conn.execute("UPDATE workspace_members SET name = ? WHERE id = ?",
                             (member["name"], present[member["email"]]))
                continue
            user = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (member["email"],)).fetchone()
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, name, email, user_id) VALUES (?, ?, ?, ?)",
                (workspace_id, member["name"], member["email"], user["id"] if user else None),
            )
            added.append(member["email"])
        conn.commit()
    finally:
        conn.close()
    return added


def get_workspace_member_by_email(email):
    conn = get_db()
    row = conn.execute("SELECT * FROM workspace_members WHERE email = ?", (email,)).fetchone()
    conn.close()
    return dict(row) if row else None


def link_workspace_member(email, user_id):
    """The person listed as a member now has an account."""
    conn = get_db()
    conn.execute("UPDATE workspace_members SET user_id = ? WHERE email = ?", (user_id, email))
    conn.commit()
    conn.close()


def get_user_workspace(user_id):
    """{"id", "name", "role": "owner" | "member"} of the user's workspace, or None."""
    conn = get_db()
    row = conn.execute("SELECT id, name FROM workspaces WHERE owner_id = ?", (user_id,)).fetchone()
    role = "owner"
    if not row:
        row = conn.execute(
            "SELECT w.id, w.name FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id "
            "WHERE m.user_id = ?",
            (user_id,),
        ).fetchone()
        role = "member"
    conn.close()
    return {"id": row["id"], "name": row["name"], "role": role} if row else None


def get_workspace_members(workspace_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT id, name, email, user_id FROM workspace_members WHERE workspace_id = ? ORDER BY id",
        (workspace_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_workspace_owner(workspace_id):
    conn = get_db()
    row = conn.execute(
        "SELECT u.id, u.name, u.email FROM users u JOIN workspaces w ON w.owner_id = u.id WHERE w.id = ?",
        (workspace_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def email_in_a_workspace(email):
    """True if the address is a member of a workspace, or its owner's."""
    conn = get_db()
    row = conn.execute("SELECT id FROM workspace_members WHERE email = ?", (email,)).fetchone()
    if not row:
        row = conn.execute(
            "SELECT w.id FROM workspaces w JOIN users u ON u.id = w.owner_id WHERE lower(u.email) = ?",
            (email,),
        ).fetchone()
    conn.close()
    return bool(row)


def set_email_verified(user_id):
    conn = get_db()
    conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()


def set_password(user_id, password_hash):
    """Also marks the email verified: a password is only reset through a link
    that was sent to that address."""
    conn = get_db()
    conn.execute(
        "UPDATE users SET password_hash = ?, email_verified = 1 WHERE id = ?",
        (password_hash, user_id),
    )
    conn.commit()
    conn.close()


def get_or_create_google_user(name, email, google_id):
    conn = get_db()
    # Look up by google_id first (fastest path)
    user = conn.execute(
        "SELECT * FROM users WHERE google_id = ?", (google_id,)
    ).fetchone()
    if user:
        conn.close()
        return dict(user)
    # Link to an existing email account
    user = conn.execute(
        "SELECT * FROM users WHERE email = ?", (email,)
    ).fetchone()
    if user:
        conn.execute(
            "UPDATE users SET google_id = ? WHERE id = ?",
            (google_id, user["id"]),
        )
        conn.commit()
        conn.close()
        return dict(user)
    # Create a new Google-only account ('google' is an invalid werkzeug hash →
    # check_password_hash will always return False for these users)
    cursor = conn.execute(
        "INSERT INTO users (name, email, password_hash, google_id) VALUES (?, ?, ?, ?)",
        (name, email, "google", google_id),
    )
    conn.commit()
    user_id = cursor.lastrowid
    conn.close()
    return {"id": user_id, "name": name, "email": email, "google_id": google_id}


# ── Groups ──────────────────────────────────────────────────────────────────

def get_groups(parent_id=None, name=None):
    conn = get_db()
    columns = "id, name, description, has_child_groups, num_of_questions"
    if name:
        sql = f"SELECT {columns} FROM groups WHERE name LIKE ? COLLATE NOCASE"
        params = [f"%{name}%"]
        if parent_id is not None:
            sql += " AND parent_id = ?"
            params.append(parent_id)
    else:
        sql = f"SELECT {columns} FROM groups WHERE parent_id IS ?"
        params = [parent_id]
    sql += " ORDER BY name"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_group_options():
    conn = get_db()
    rows = conn.execute(
        "SELECT id, name, parent_id FROM groups ORDER BY name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_group(group_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def _recompute_has_child_groups(conn, group_id):
    if group_id is None:
        return
    conn.execute(
        "UPDATE groups SET has_child_groups = "
        "CASE WHEN EXISTS(SELECT 1 FROM groups c WHERE c.parent_id = groups.id) THEN 1 ELSE 0 END "
        "WHERE id = ?",
        (group_id,),
    )


def create_group(user_id, name, parent_id, description):
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT INTO groups (parent_id, user_id, name, description) VALUES (?, ?, ?, ?)",
            (parent_id, user_id, name, description),
        )
        group_id = cursor.lastrowid
        _recompute_has_child_groups(conn, parent_id)
        conn.commit()
    finally:
        conn.close()
    logger.info("groups/create user_id=%s name=%r parent_id=%s -> id=%s", user_id, name, parent_id, group_id)
    return group_id


def update_group(group_id, name, parent_id, description):
    conn = get_db()
    try:
        old = conn.execute(
            "SELECT parent_id FROM groups WHERE id = ?", (group_id,)
        ).fetchone()
        old_parent_id = old["parent_id"] if old else None
        conn.execute(
            "UPDATE groups SET name = ?, parent_id = ?, description = ? WHERE id = ?",
            (name, parent_id, description, group_id),
        )
        _recompute_has_child_groups(conn, old_parent_id)
        if parent_id != old_parent_id:
            _recompute_has_child_groups(conn, parent_id)
            _recompute_num_of_questions(conn, old_parent_id)
            _recompute_num_of_questions(conn, parent_id)
        conn.commit()
    finally:
        conn.close()
    logger.info("groups/update id=%s name=%r parent_id=%s", group_id, name, parent_id)


def delete_group(group_id):
    conn = get_db()
    old = conn.execute(
        "SELECT parent_id FROM groups WHERE id = ?", (group_id,)
    ).fetchone()
    old_parent_id = old["parent_id"] if old else None
    try:
        conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        _recompute_has_child_groups(conn, old_parent_id)
        _recompute_num_of_questions(conn, old_parent_id)
        conn.commit()
    finally:
        conn.close()
    logger.info("groups/delete id=%s", group_id)


# ── Questions ─────────────────────────────────────────────────────────────────

def get_questions(group_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT id, group_id, text, description, num_of_assigned_answers, created_at, "
        "(SELECT COUNT(*) FROM question_hits h WHERE h.question_id = questions.id) AS num_of_hits "
        "FROM questions WHERE group_id = ? ORDER BY id",
        (group_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_question(question_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def add_question_hit(question_id, user_id):
    """Records that the user asked the question now."""
    conn = get_db()
    try:
        conn.execute("INSERT INTO question_hits (question_id, user_id) VALUES (?, ?)", (question_id, user_id))
        conn.commit()
    finally:
        conn.close()
    logger.info("questions/hit id=%s user_id=%s", question_id, user_id)


def get_question_hits(question_id):
    """Who asked the question and when (UTC), the latest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT h.id, h.user_id, u.name AS user_name, h.created_at FROM question_hits h "
        "JOIN users u ON u.id = h.user_id WHERE h.question_id = ? ORDER BY h.id DESC",
        (question_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _recompute_num_of_questions(conn, group_id):
    """Sets the question count of the group and of every group above it. A
    group's count is its own questions plus the counts of its child groups,
    so it covers the whole branch."""
    seen = set()
    while group_id is not None and group_id not in seen:
        seen.add(group_id)
        conn.execute(
            "UPDATE groups SET num_of_questions = "
            "(SELECT COUNT(*) FROM questions q WHERE q.group_id = groups.id) + "
            "(SELECT COALESCE(SUM(c.num_of_questions), 0) FROM groups c WHERE c.parent_id = groups.id) "
            "WHERE id = ?",
            (group_id,),
        )
        row = conn.execute("SELECT parent_id FROM groups WHERE id = ?", (group_id,)).fetchone()
        group_id = row["parent_id"] if row else None


def _recompute_all_num_of_questions(conn):
    """Sets the question count of every group: its own questions plus those
    of all the groups below it."""
    parents = {r["id"]: r["parent_id"] for r in conn.execute("SELECT id, parent_id FROM groups").fetchall()}
    totals = dict.fromkeys(parents, 0)
    own = conn.execute("SELECT group_id, COUNT(*) AS n FROM questions GROUP BY group_id").fetchall()
    for row in own:
        group_id, seen = row["group_id"], set()
        while group_id in parents and group_id not in seen:  # the group and each group above it
            seen.add(group_id)
            totals[group_id] += row["n"]
            group_id = parents[group_id]
    for group_id, total in totals.items():
        conn.execute("UPDATE groups SET num_of_questions = ? WHERE id = ?", (total, group_id))


def _question_embedding_text(text, description):
    return f"{text}\n\n{description}" if description else text


def backfill_question_embeddings():
    conn = get_db()
    rows = conn.execute("SELECT id, text, description FROM questions").fetchall()
    conn.close()
    vector_store.backfill_if_needed(
        "questions", ((r["id"], _question_embedding_text(r["text"], r["description"])) for r in rows)
    )


QUESTION_LANGUAGES = ("sr", "en", "es")

# Words and letters that tell the three languages apart in a short question.
_LANGUAGE_WORDS = {
    "sr": {"kako", "kada", "kad", "gde", "šta", "sta", "što", "koji", "koja", "koje", "je", "li", "da",
           "za", "na", "sa", "od", "ili", "zašto", "zasto", "koliko", "treba", "može", "moze", "su", "ne",
           "se", "i", "u", "čemu", "kojim", "najbolje", "vreme"},
    "en": {"the", "is", "are", "what", "when", "how", "to", "of", "and", "in", "for", "do", "does", "can",
           "which", "why", "should", "it", "on", "with", "best", "where", "my", "be", "time"},
    "es": {"el", "la", "los", "las", "qué", "que", "cómo", "como", "cuándo", "cuando", "es", "de", "y",
           "en", "para", "por", "un", "una", "del", "con", "dónde", "donde", "cuál", "cual", "puedo",
           "debo", "mejor", "se"},
}
_LANGUAGE_LETTERS = {"sr": "čćšžđ", "en": "", "es": "¿¡ñáéíóú"}


def guess_language(text):
    """The language ("sr", "en" or "es") a question is most likely written
    in, or None when the text does not say clearly."""
    lowered = (text or "").lower()
    words = "".join(ch if ch.isalpha() else " " for ch in lowered).split()
    scores = {
        lang: sum(w in _LANGUAGE_WORDS[lang] for w in words)
        + 2 * sum(letter in lowered for letter in _LANGUAGE_LETTERS[lang])
        for lang in QUESTION_LANGUAGES
    }
    best, second = sorted(scores.values(), reverse=True)[:2]
    if best == 0 or best == second:
        return None
    return max(scores, key=scores.get)


def create_question(user_id, group_id, text, description, lang=None):
    """lang: the language the question is written in, when the caller knows
    it (the language selected in the UI); otherwise it is guessed from the text."""
    if lang not in QUESTION_LANGUAGES:
        lang = guess_language(text)
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT INTO questions (user_id, group_id, text, description, lang, modified_at) "
            "VALUES (?, ?, ?, ?, ?, datetime('now'))",
            (user_id, group_id, text, description, lang),
        )
        question_id = cursor.lastrowid
        _recompute_num_of_questions(conn, group_id)
        conn.commit()
    finally:
        conn.close()
    vector_store.add_embedding("questions", question_id, _question_embedding_text(text, description))
    logger.info("questions/create user_id=%s group_id=%s text=%r -> id=%s", user_id, group_id, text, question_id)
    return question_id


UNCATEGORIZED_GROUP_NAME = "Uncategorized"


def get_or_create_uncategorized_group(user_id):
    """Root group that sidebar-searched filters (which matched a document but no
    existing question) get filed under when saved as a new question."""
    for g in get_groups(name=UNCATEGORIZED_GROUP_NAME):
        if g["name"] == UNCATEGORIZED_GROUP_NAME:
            return g["id"]
    return create_group(
        user_id, UNCATEGORIZED_GROUP_NAME, None,
        "Questions auto-saved from sidebar",
        
    )


def file_question_under_document_group(question_id, document_id):
    """A question asked in the sidebar starts in "Uncategorized". Once a
    document answers it, the question moves to that document's group. A
    question that is in any other group (put there by hand, or by an earlier
    answer) is left where it is. Returns the new group id, or None if the
    question was not moved."""
    conn = get_db()
    try:
        question = conn.execute(
            "SELECT q.group_id, g.name, g.parent_id FROM questions q JOIN groups g ON g.id = q.group_id "
            "WHERE q.id = ?",
            (question_id,),
        ).fetchone()
        document = conn.execute("SELECT group_id FROM documents WHERE id = ?", (document_id,)).fetchone()
        if not question or not document or document["group_id"] is None:
            return None
        in_uncategorized = question["name"] == UNCATEGORIZED_GROUP_NAME and question["parent_id"] is None
        if not in_uncategorized or document["group_id"] == question["group_id"]:
            return None
        conn.execute("UPDATE questions SET group_id = ? WHERE id = ?", (document["group_id"], question_id))
        _recompute_num_of_questions(conn, question["group_id"])
        _recompute_num_of_questions(conn, document["group_id"])
        conn.commit()
    finally:
        conn.close()
    logger.info(
        "questions/%s moved from Uncategorized to group %s (the group of document %s)",
        question_id, document["group_id"], document_id,
    )
    return document["group_id"]


def find_question_by_text(text):
    conn = get_db()
    row = conn.execute("SELECT * FROM questions WHERE text = ?", (text,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_question_from_filter(user_id, text, lang=None):
    """Called once a sidebar filter matches no question but does match a
    document: for every document that vector-matches the filter (oldest
    first), asks Claude to judge relevance and extract a question/answer pair
    in a single batched call (claude_client.extract_filter_matches). Per
    document, the extracted `sentence` is used to find-or-create a question
    by exact text — a brand-new question gets the extracted answer(s)
    assigned immediately, an existing one only when the document is newer
    than its modified_at. Returns the last document's question (or None if
    no matched document was judged relevant). Raises claude_client.ExtractionError
    unchanged if the Claude call itself fails — the caller decides how to
    surface that (vs. the "nothing relevant" case, which just returns None)."""
    documents = _documents_matching_filter(text)
    if not documents:
        return None

    extractions = claude_client.extract_filter_matches(
        text,
        [
            {
                "id": d["id"],
                "description": d["description"],
                "text": _document_full_text(d["content"]),
            }
            for d in documents
        ],
        lang,
    )
    extractions_by_id = {e.document_id: e for e in extractions}

    question = None
    for document in documents:
        extraction = extractions_by_id.get(document["id"])
        if extraction is None or not extraction.relevant:
            continue
        sentence = extraction.question_text
        paragraphs = [extraction.answer_detail] if extraction.answer_detail else []
        short_desc = extraction.answer_short
        if not paragraphs or not sentence:
            continue

        answer_ids = [
            _get_or_create_answer_from_paragraph(user_id, p, short_desc=short_desc) for p in paragraphs
        ]

        found = find_question_by_text(sentence)
        if not found:
            group_id = get_or_create_uncategorized_group(user_id)
            question_id = create_question(user_id, group_id, sentence, None, lang)  # Claude wrote it in lang
            found = get_question(question_id)
            for answer_id in answer_ids:
                if not _is_answer_assigned(found["id"], answer_id):
                    assign_answer(user_id, found["id"], answer_id)
        elif document["created_at"] > found["modified_at"]:
            for answer_id in answer_ids:
                if not _is_answer_assigned(found["id"], answer_id):
                    assign_answer(user_id, found["id"], answer_id)
        file_question_under_document_group(found["id"], document["id"])

        question = get_question(found["id"])

    return question


def update_question(question_id, text, description):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE questions SET text = ?, description = ?, modified_at = datetime('now') WHERE id = ?",
            (text, description, question_id),
        )
        conn.commit()
    finally:
        conn.close()
    vector_store.add_embedding("questions", question_id, _question_embedding_text(text, description))
    logger.info("questions/update id=%s text=%r", question_id, text)


def delete_question(question_id):
    conn = get_db()
    try:
        old = conn.execute(
            "SELECT group_id FROM questions WHERE id = ?", (question_id,)
        ).fetchone()
        group_id = old["group_id"] if old else None
        # history rows (fixed / not fixed clicks) reference the question too
        conn.execute("DELETE FROM history WHERE question_id = ?", (question_id,))
        conn.execute("DELETE FROM question_hits WHERE question_id = ?", (question_id,))
        conn.execute("DELETE FROM question_answers WHERE question_id = ?", (question_id,))
        conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        if group_id is not None:
            _recompute_num_of_questions(conn, group_id)
        conn.commit()
    finally:
        conn.close()
    vector_store.remove_embedding("questions", question_id)
    logger.info("questions/delete id=%s", question_id)


# ── Answers ───────────────────────────────────────────────────────────────────

def _answer_embedding_text(short_desc, description):
    return f"{short_desc}\n\n{description}" if description else short_desc


def backfill_answer_embeddings():
    conn = get_db()
    rows = conn.execute("SELECT id, short_desc, description FROM answers").fetchall()
    conn.close()
    vector_store.backfill_if_needed(
        "answers", ((r["id"], _answer_embedding_text(r["short_desc"], r["description"])) for r in rows)
    )


def get_answers(name=None):
    conn = get_db()
    columns = "id, user_id, short_desc, description, link, created_at"
    if name:
        sql = f"SELECT {columns} FROM answers WHERE short_desc LIKE ? COLLATE NOCASE ORDER BY short_desc"
        rows = conn.execute(sql, (f"%{name}%",)).fetchall()
    else:
        sql = f"SELECT {columns} FROM answers ORDER BY short_desc"
        rows = conn.execute(sql).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_answer(answer_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM answers WHERE id = ?", (answer_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_answer(user_id, short_desc, description, link):
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT INTO answers (user_id, short_desc, description, link) VALUES (?, ?, ?, ?)",
            (user_id, short_desc, description, link),
        )
        answer_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    vector_store.add_embedding("answers", answer_id, _answer_embedding_text(short_desc, description))
    logger.info("answers/create user_id=%s short_desc=%r -> id=%s", user_id, short_desc, answer_id)
    return answer_id


def update_answer(answer_id, short_desc, description, link):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE answers SET short_desc = ?, description = ?, link = ? WHERE id = ?",
            (short_desc, description, link, answer_id),
        )
        conn.commit()
    finally:
        conn.close()
    vector_store.add_embedding("answers", answer_id, _answer_embedding_text(short_desc, description))
    logger.info("answers/update id=%s short_desc=%r", answer_id, short_desc)


def delete_answer(answer_id):
    conn = get_db()
    try:
        # History of an answer goes with it. If the answer is still assigned to
        # a question, the next statement fails and nothing is deleted.
        conn.execute("DELETE FROM history WHERE answer_id = ?", (answer_id,))
        conn.execute("DELETE FROM answers WHERE id = ?", (answer_id,))
        conn.commit()
    finally:
        conn.close()
    vector_store.remove_embedding("answers", answer_id)
    logger.info("answers/delete id=%s", answer_id)


# ── Documents ─────────────────────────────────────────────────────────────────

# Without a cutoff FAISS always returns its k nearest vectors even when none is
# a real match, surfacing unrelated documents for queries the index has nothing
# relevant for. The distance is squared L2 between normalized vectors (0 = same
# meaning, 2 = unrelated). Measured with paraphrase-multilingual-MiniLM-L12-v2:
# a document on the query's subject is at 0.5-1.05 (the far end across
# languages), an unrelated one at 1.6 or more. Measure again after changing
# the embedding model.
DOCUMENT_MATCH_MAX_DISTANCE = 1.1
ANSWER_MATCH_MAX_DISTANCE = 1.1  # a saved answer offered for a question it is not assigned to


def _document_embedding_text(description, content):
    """What is embedded for a document: its description and its text. The
    text, not the stored content: for an uploaded file that is JSON (file
    name, page list), and embedding it as such put some documents too far
    from any question to be found."""
    return f"{description}\n\n{_document_full_text(content)}"


# Words shorter than this are too generic to safely match a filename against a
# group name (e.g. "TV") and are skipped to avoid false-positive categorization.
MIN_MATCH_WORD_LEN = 3


def find_group_id_by_filename(groups, filename):
    """Best-effort: file a document under the group whose name shares a
    keyword with its filename (e.g. "Remote Controller.pdf" matches a group
    renamed to "Rem ctrls"). groups: [{"id", "name"}, ...]. Returns None if
    nothing matches, so the caller can fall back to "Uncategorized"."""
    stem_words = [w for w in os.path.splitext(filename)[0].lower().split() if len(w) >= MIN_MATCH_WORD_LEN]
    for g in groups:
        name_words = [w for w in g["name"].lower().split() if len(w) >= MIN_MATCH_WORD_LEN]
        if any(nw in sw or sw in nw for nw in name_words for sw in stem_words):
            return g["id"]
    return None


# Files in database/import/ loaded as documents the first time the app starts
# with an empty documents table.
SEED_DOCUMENT_FILES = ["Apples prune.txt", "Apples spray.txt", "Jabuke Orezivanje.txt", "Jabuke Prskanje.txt"]


def seed_documents(filenames=SEED_DOCUMENT_FILES):
    """Loads the given files from database/import/ as documents of the demo
    user. A file is skipped when a document with that file name already
    exists, so a file added to the list later is loaded at the next start
    even though the table is no longer empty (and a seed document deleted in
    the app comes back at the next start). Each goes into the group whose
    name matches its file name, else "Uncategorized". A missing or unreadable
    file is logged and skipped.

    Deliberately cheap, since it runs at startup: no Claude calls, and no
    embeddings either - those are added on the first search (see
    _ensure_embeddings), so starting the server does not load the
    embedding model. Returns the ids of the documents created."""
    conn = get_db()
    existing = {
        (row["pdf_filename"] or "").lower()
        for row in conn.execute("SELECT pdf_filename FROM documents").fetchall()
    }
    groups = [dict(row) for row in conn.execute("SELECT id, name FROM groups ORDER BY id")]
    conn.close()
    filenames = [f for f in filenames if f.lower() not in existing]
    if not filenames:
        return []

    rows = []
    for filename in filenames:
        try:
            with open(os.path.join(IMPORT_DIR, filename), "rb") as f:
                data = f.read()
            pages = claude_client.extract_pages(filename, data)
        except (OSError, ValueError) as e:
            logger.warning("seed_documents: skipping %r: %s", filename, e)
            continue
        group_id = find_group_id_by_filename(groups, filename) or get_or_create_uncategorized_group(1)
        description = os.path.splitext(filename)[0].replace("_", " ").strip()
        content = json.dumps({"filename": filename, "pages": pages}, ensure_ascii=False)
        rows.append((1, group_id, description, content, None, filename, data, None))

    conn = get_db()
    try:
        document_ids = [
            conn.execute(
                "INSERT INTO documents (user_id, group_id, description, content, link, pdf_filename, pdf_data, "
                "claude_file_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            ).lastrowid
            for row in rows
        ]
        conn.commit()
    finally:
        conn.close()
    logger.info("seed_documents: created %d document(s): %s", len(document_ids), [r[5] for r in rows])
    return document_ids


_embeddings_checked = set()


def _ensure_embeddings(namespace):
    """Once per process, before the first search of an index ("documents",
    "questions" or "answers"): embeds every row that has no vector in it yet.
    That is the seeded documents, and, when the rows live in PostgreSQL,
    everything after a deploy or restart on Render, where the index files are
    lost but the rows are kept. When nothing is missing the embedding model is
    not loaded."""
    if namespace in _embeddings_checked:
        return
    conn = get_db()
    if namespace == "documents":
        rows = conn.execute("SELECT id, description, content FROM documents").fetchall()
        texts = {r["id"]: _document_embedding_text(r["description"], r["content"]) for r in rows}
    elif namespace == "questions":
        rows = conn.execute("SELECT id, text, description FROM questions").fetchall()
        texts = {r["id"]: _question_embedding_text(r["text"], r["description"]) for r in rows}
    else:
        rows = conn.execute("SELECT id, short_desc, description FROM answers").fetchall()
        texts = {r["id"]: _answer_embedding_text(r["short_desc"], r["description"]) for r in rows}
    conn.close()
    missing = vector_store.missing_ids(namespace, list(texts))
    for item_id in missing:
        vector_store.add_embedding(namespace, item_id, texts[item_id])
    if missing:
        logger.info("%s: embedded %d row(s) that had no vector yet", namespace, len(missing))
    _embeddings_checked.add(namespace)


def backfill_document_embeddings():
    conn = get_db()
    rows = conn.execute("SELECT id, description, content FROM documents").fetchall()
    conn.close()
    vector_store.backfill_if_needed(
        "documents", ((r["id"], _document_embedding_text(r["description"], r["content"])) for r in rows)
    )


def _document_snippet(content, length=300):
    content = content.strip()
    return content[:length] + ("…" if len(content) > length else "")


def search_documents(query, k=5):
    """Semantic search over document embeddings. Returns documents ranked by
    FAISS L2 distance (ascending, so most relevant first)."""
    _ensure_embeddings("documents")
    matches = vector_store.search("documents", query, k=k, max_distance=DOCUMENT_MATCH_MAX_DISTANCE)
    if not matches:
        return []
    distance_by_id = {m["id"]: m["distance"] for m in matches}

    conn = get_db()
    placeholders = ",".join("?" for _ in matches)
    rows = conn.execute(
        f"SELECT id, description, content, link, created_at FROM documents WHERE id IN ({placeholders})",
        list(distance_by_id.keys()),
    ).fetchall()
    conn.close()

    results = [dict(r) for r in rows]
    for r in results:
        r["snippet"] = _document_snippet(_document_full_text(r.pop("content")))
        r["distance"] = distance_by_id[r["id"]]
    results.sort(key=lambda r: r["distance"])
    logger.info("documents/search query=%r -> %d match(es)", query, len(results))
    return results


def _document_full_text(content):
    """PDF-derived documents store `content` as JSON `{"filename", "pages":
    [...]}`; documents created directly hold plain text. Returns the text to
    run filter/paragraph matching against either way."""
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
        return content
    if isinstance(parsed, dict) and "pages" in parsed:
        return "\n\n".join(parsed["pages"])
    return content


def _documents_matching_filter(filter_text, k=5):
    """Same FAISS document search as search_documents, but returns full rows
    (content + created_at) needed to extract filter-matched answers, ordered
    by created_at ascending per the vector-search spec's assignment rule."""
    _ensure_embeddings("documents")
    matches = vector_store.search("documents", filter_text, k=k)
    if not matches:
        return []
    conn = get_db()
    placeholders = ",".join("?" for _ in matches)
    rows = conn.execute(
        f"SELECT id, description, content, created_at FROM documents WHERE id IN ({placeholders})",
        [m["id"] for m in matches],
    ).fetchall()
    conn.close()
    results = [dict(r) for r in rows]
    results.sort(key=lambda r: r["created_at"])
    logger.info("documents/matching-filter filter=%r -> %d match(es)", filter_text, len(results))
    return results


def documents_for_question(text, k=3):
    """The documents closest to a question, nearest first, with their full
    text: what Claude reads to answer it (see answer_question_with_claude).
    Several, because the nearest one is not always the one with the answer."""
    _ensure_embeddings("documents")
    matches = vector_store.search("documents", text, k=k, max_distance=DOCUMENT_MATCH_MAX_DISTANCE)
    if not matches:
        return []
    conn = get_db()
    placeholders = ",".join("?" for _ in matches)
    rows = conn.execute(
        f"SELECT id, description, content FROM documents WHERE id IN ({placeholders})",
        [m["id"] for m in matches],
    ).fetchall()
    conn.close()
    by_id = {r["id"]: r for r in rows}
    return [
        {"id": m["id"], "description": by_id[m["id"]]["description"],
         "text": _document_full_text(by_id[m["id"]]["content"])}
        for m in matches if m["id"] in by_id
    ]


def answer_question_with_claude(user_id, question_id, lang=None):
    """For a question with no saved answer: Claude answers it from the
    closest documents. An answer found in a document is saved and assigned to
    the question, so the next time it is a normal candidate answer and costs
    nothing. An answer from Claude's general knowledge (no document has it)
    is returned but not saved. A question still in "Uncategorized" moves to
    the group of the document that answered it. Returns {"reply", "saved",
    "answer_id", "document_id", "group_id"} (group_id: the question's group
    after the call), or None if the question does not exist. Raises
    claude_client.ExtractionError if the Claude call fails."""
    question = get_question(question_id)
    if not question:
        return None
    documents = documents_for_question(question["text"])
    result = claude_client.answer_from_documents(question["text"], documents, lang)
    reply = (result.answer or "").strip()
    document_ids = {d["id"] for d in documents}
    answer_id = None
    if result.found and reply and result.document_id in document_ids:
        answer_id = _get_or_create_answer_from_paragraph(user_id, reply, short_desc=result.answer_short)
        if answer_id and not _is_answer_assigned(question_id, answer_id):
            assign_answer(user_id, question_id, answer_id)
        if answer_id:
            file_question_under_document_group(question_id, result.document_id)
    logger.info(
        "questions/%s/claude-answer documents=%s found=%s -> answer_id=%s",
        question_id, sorted(document_ids), result.found, answer_id,
    )
    return {
        "reply": reply, "saved": answer_id is not None, "answer_id": answer_id,
        "document_id": result.document_id if answer_id else None,
        "group_id": get_question(question_id)["group_id"],
    }


def _find_answer_by_description(description):
    conn = get_db()
    row = conn.execute("SELECT id FROM answers WHERE description = ?", (description,)).fetchone()
    conn.close()
    return row["id"] if row else None


def _find_answer_by_short_desc(short_desc):
    conn = get_db()
    row = conn.execute("SELECT id FROM answers WHERE short_desc = ?", (short_desc,)).fetchone()
    conn.close()
    return row["id"] if row else None


def _get_or_create_answer_from_paragraph(user_id, paragraph, short_desc=None):
    existing_id = _find_answer_by_description(paragraph)
    if existing_id:
        return existing_id
    if not short_desc:
        short_desc = paragraph if len(paragraph) <= 80 else paragraph[:77] + "…"
    try:
        return create_answer(user_id, short_desc, paragraph, None)
    except IntegrityError:
        # Two distinct paragraphs can truncate to the same short_desc (now UNIQUE)
        # even though their full descriptions differ — reuse the existing answer.
        return _find_answer_by_short_desc(short_desc)


def _is_answer_assigned(question_id, answer_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM question_answers WHERE question_id = ? AND answer_id = ?",
        (question_id, answer_id),
    ).fetchone()
    conn.close()
    return row is not None


def backfill_document_groups():
    """Files any pre-existing document without a group_id (created before
    documents were grouped) under its creator's "Uncategorized" group."""
    conn = get_db()
    rows = conn.execute("SELECT id, user_id FROM documents WHERE group_id IS NULL").fetchall()
    conn.close()
    for r in rows:
        group_id = get_or_create_uncategorized_group(r["user_id"])
        conn = get_db()
        conn.execute("UPDATE documents SET group_id = ? WHERE id = ?", (group_id, r["id"]))
        conn.commit()
        conn.close()


def get_documents(name=None, group_id=None):
    conn = get_db()
    columns = (
        "d.id, d.user_id, d.group_id, g.name AS group_name, d.description, d.link, d.created_at, d.pdf_filename, "
        "(d.pdf_data IS NOT NULL) AS has_pdf"
    )
    sql = f"SELECT {columns} FROM documents d LEFT JOIN groups g ON g.id = d.group_id WHERE 1=1"
    params = []
    if name:
        sql += " AND d.description LIKE ? COLLATE NOCASE"
        params.append(f"%{name}%")
    if group_id is not None:
        sql += " AND d.group_id = ?"
        params.append(group_id)
    sql += " ORDER BY g.name, d.description"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    results = [dict(r) for r in rows]
    for r in results:
        r["has_pdf"] = bool(r["has_pdf"])
    return results


def get_document(document_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id, user_id, group_id, description, content, link, created_at, pdf_filename, "
        "claude_file_id, (pdf_data IS NOT NULL) AS has_pdf FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    document = dict(row)
    document["has_pdf"] = bool(document["has_pdf"])
    return document


def set_document_claude_file_id(document_id, claude_file_id):
    """Caches an Anthropic Files API file_id for a document's PDF after an
    on-demand upload, so later callers can reuse it instead of re-uploading."""
    conn = get_db()
    conn.execute("UPDATE documents SET claude_file_id = ? WHERE id = ?", (claude_file_id, document_id))
    conn.commit()
    conn.close()


def get_document_pdf(document_id):
    conn = get_db()
    row = conn.execute(
        "SELECT pdf_filename, pdf_data FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    conn.close()
    if not row or row["pdf_data"] is None:
        return None
    return dict(row)


def create_document(
    user_id, group_id, description, content, link, pdf_filename=None, pdf_data=None, claude_file_id=None
):
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO documents (user_id, group_id, description, content, link, pdf_filename, pdf_data, "
        "claude_file_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, group_id, description, content, link, pdf_filename, pdf_data, claude_file_id),
    )
    document_id = cursor.lastrowid
    conn.commit()
    conn.close()
    vector_store.add_embedding("documents", document_id, _document_embedding_text(description, content))
    logger.info(
        "documents/create user_id=%s group_id=%s description=%r -> id=%s",
        user_id, group_id, description, document_id,
    )
    return document_id


def update_document(
    document_id, group_id, description, content, link, pdf_filename=None, pdf_data=None, claude_file_id=None
):
    conn = get_db()
    if pdf_data is not None:
        # A new PDF invalidates any cached claude_file_id for the old one —
        # clears it (unless the caller already re-uploaded and passed the new id).
        conn.execute(
            "UPDATE documents SET group_id = ?, description = ?, content = ?, link = ?, "
            "pdf_filename = ?, pdf_data = ?, claude_file_id = ? WHERE id = ?",
            (group_id, description, content, link, pdf_filename, pdf_data, claude_file_id, document_id),
        )
    else:
        conn.execute(
            "UPDATE documents SET group_id = ?, description = ?, content = ?, link = ? WHERE id = ?",
            (group_id, description, content, link, document_id),
        )
    conn.commit()
    conn.close()
    vector_store.add_embedding("documents", document_id, _document_embedding_text(description, content))
    logger.info("documents/update id=%s description=%r", document_id, description)


def delete_document(document_id):
    conn = get_db()
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    conn.commit()
    conn.close()
    vector_store.remove_embedding("documents", document_id)
    logger.info("documents/delete id=%s", document_id)


# ── Question <-> Answer assignment ───────────────────────────────────────────

def _recompute_num_of_assigned_answers(conn, question_id):
    conn.execute(
        "UPDATE questions SET num_of_assigned_answers = "
        "(SELECT COUNT(*) FROM question_answers qa WHERE qa.question_id = questions.id) WHERE id = ?",
        (question_id,),
    )


def get_assigned_answers(question_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT a.id, a.short_desc, a.description, a.link, a.created_at "
        "FROM answers a JOIN question_answers qa ON qa.answer_id = a.id "
        "WHERE qa.question_id = ? ORDER BY a.short_desc",
        (question_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_unassigned_answers(question_id, name=None):
    conn = get_db()
    sql = (
        "SELECT id, short_desc, description, link, created_at FROM answers "
        "WHERE id NOT IN (SELECT answer_id FROM question_answers WHERE question_id = ?)"
    )
    params = [question_id]
    if name:
        sql += " AND short_desc LIKE ? COLLATE NOCASE"
        params.append(f"%{name}%")
    sql += " ORDER BY short_desc"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def assign_answer(user_id, question_id, answer_id):
    conn = get_db()
    conn.execute(
        "INSERT INTO question_answers (question_id, answer_id, user_id) VALUES (?, ?, ?)",
        (question_id, answer_id, user_id),
    )
    _recompute_num_of_assigned_answers(conn, question_id)
    conn.commit()
    conn.close()
    logger.info("question_answers/assign question_id=%s answer_id=%s user_id=%s", question_id, answer_id, user_id)


def unassign_answer(question_id, answer_id):
    conn = get_db()
    conn.execute(
        "DELETE FROM question_answers WHERE question_id = ? AND answer_id = ?",
        (question_id, answer_id),
    )
    _recompute_num_of_assigned_answers(conn, question_id)
    conn.commit()
    conn.close()
    logger.info("question_answers/unassign question_id=%s answer_id=%s", question_id, answer_id)


# ── Sidebar: question search, candidate answers, fixed/not-fixed ────────────

# Above this distance a match is considered unrelated rather than found, so an
# irrelevant filter reports zero matches — the Sidebar relies on that "not
# found" signal to fall back to searching documents instead.
# Measured the same way: another wording of a saved question is at 0.05-0.45,
# an unrelated question at 1.1 or more. Note that this model puts questions
# that differ in one word ("prskati" / "orezivati" jabuke) only about 0.1
# apart, so a close match is offered to the user, never taken automatically.
QUESTION_MATCH_MAX_DISTANCE = 1.0


def search_questions(query, limit=20, lang=None):
    """The saved questions closest in meaning to the query, the closest first.
    lang ("sr", "en", "es"): only the questions written in that language, and
    those whose language is not known. The match is by meaning, so without
    lang a query finds questions in every language."""
    _ensure_embeddings("questions")
    if lang not in QUESTION_LANGUAGES:
        lang = None
    # More than `limit` when filtering: the closest matches may be in other languages.
    k = limit * 4 if lang else limit
    matches = vector_store.search("questions", query, k=k, max_distance=QUESTION_MATCH_MAX_DISTANCE)
    if not matches:
        return []
    conn = get_db()
    placeholders = ",".join("?" for _ in matches)
    rows = conn.execute(
        f"SELECT id, group_id, text, lang FROM questions WHERE id IN ({placeholders})",
        [m["id"] for m in matches],
    ).fetchall()
    conn.close()
    by_id = {r["id"]: dict(r) for r in rows if not lang or r["lang"] in (lang, None)}
    return [by_id[m["id"]] for m in matches if m["id"] in by_id][:limit]


def get_candidate_answers(question_id, k=10):
    """Answers assigned to the question (real clicks_to_Fixed), plus answers not
    yet assigned whose embedding is a FAISS vector-search match for the question
    text (treated as clicks_to_Fixed = 0). Ordered by clicks_to_Fixed desc. Each
    candidate carries its own `related_documents` — the single document (if any)
    the candidate's own answer text vector-matches against `documents` — as extra
    context specific to that answer, not the question."""
    question = get_question(question_id)
    if not question:
        return []

    _ensure_embeddings("answers")
    conn = get_db()
    assigned = [dict(r) for r in conn.execute(
        "SELECT a.id, a.short_desc, a.description, a.link, qa.clicks_to_Fixed "
        "FROM answers a JOIN question_answers qa ON qa.answer_id = a.id "
        "WHERE qa.question_id = ?",
        (question_id,),
    ).fetchall()]
    assigned_ids = {a["id"] for a in assigned}

    matched_ids = [
        m["id"]
        for m in vector_store.search("answers", question["text"], k=k, max_distance=ANSWER_MATCH_MAX_DISTANCE)
        if m["id"] not in assigned_ids
    ]
    matched = []
    if matched_ids:
        placeholders = ",".join("?" for _ in matched_ids)
        rows = conn.execute(
            f"SELECT id, short_desc, description, link FROM answers WHERE id IN ({placeholders})",
            matched_ids,
        ).fetchall()
        by_id = {r["id"]: dict(r) for r in rows}
        # rebuild in FAISS relevance order — SQL's `IN (...)` doesn't preserve list order
        matched = [by_id[i] for i in matched_ids if i in by_id]
        for answer in matched:
            answer["clicks_to_Fixed"] = 0
    conn.close()

    candidates = assigned + matched
    candidates.sort(key=lambda a: a["clicks_to_Fixed"], reverse=True)
    for candidate in candidates:
        answer_text = _answer_embedding_text(candidate["short_desc"], candidate["description"])
        candidate["related_documents"] = search_documents(answer_text, k=1)
    return candidates


def mark_answer_fixed(user_id, question_id, answer_id):
    conn = get_db()
    existing = conn.execute(
        "SELECT id FROM question_answers WHERE question_id = ? AND answer_id = ?",
        (question_id, answer_id),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE question_answers SET clicks_to_Fixed = clicks_to_Fixed + 1 WHERE id = ?",
            (existing["id"],),
        )
    else:
        conn.execute(
            "INSERT INTO question_answers (question_id, answer_id, user_id, clicks_to_Fixed) "
            "VALUES (?, ?, ?, 1)",
            (question_id, answer_id, user_id),
        )
    _recompute_num_of_assigned_answers(conn, question_id)
    conn.execute(
        "INSERT INTO history (question_id, answer_id, user_id, action) VALUES (?, ?, ?, 'fixed')",
        (question_id, answer_id, user_id),
    )
    conn.commit()
    conn.close()
    logger.info("history/fixed question_id=%s answer_id=%s user_id=%s", question_id, answer_id, user_id)


def mark_answer_not_fixed(user_id, question_id, answer_id):
    conn = get_db()
    conn.execute(
        "INSERT INTO history (question_id, answer_id, user_id, action) VALUES (?, ?, ?, 'not_fixed')",
        (question_id, answer_id, user_id),
    )
    conn.commit()
    conn.close()
    logger.info("history/not_fixed question_id=%s answer_id=%s user_id=%s", question_id, answer_id, user_id)
