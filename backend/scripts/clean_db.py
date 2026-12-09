"""One-off script: wipe transactional tables, remove the user accounts (except
the demo user and the administrators) with their workspaces, re-seed groups,
rebuild the FAISS indexes, and re-import every PDF and text file in
database/import/ as a document."""
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.db import get_db, init_db, seed_groups, read_groups_file, find_group_id_by_filename, create_document, get_or_create_uncategorized_group, IMPORT_DIR
from database import claude_client, vector_store

logger = logging.getLogger(__name__)

TABLES = ["history", "question_hits", "question_answers", "documents", "questions", "answers", "groups"]

FAISS_NAMESPACES = ("questions", "answers", "documents")

# JSON files in database/import/ that hold seed rows, not documents to import.
SEED_FILES = {"groups.json", "questions.json", "answers.json", "question_answers.json"}

DEMO_EMAIL = "demo@my.com"  # owns the seeded groups and the imported documents


def admin_emails():
    """The addresses in the ADMIN_EMAILS setting, lower-cased."""
    return {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}


def delete_users(conn, keep_emails):
    """Removes every account except the demo user and keep_emails, with the
    workspaces those accounts own. In a workspace that stays, a removed
    account's member row stays too, without the account ("invited" again).
    Call after the content tables are emptied: their rows point at users.
    Returns the number of accounts removed."""
    keep = {DEMO_EMAIL} | set(keep_emails)
    # Account 1 stays whatever its address: the import files its documents under it.
    doomed = [row["id"] for row in conn.execute("SELECT id, email FROM users").fetchall()
              if row["id"] != 1 and row["email"].lower() not in keep]
    for user_id in doomed:
        workspace = conn.execute("SELECT id FROM workspaces WHERE owner_id = ?", (user_id,)).fetchone()
        if workspace:
            conn.execute("DELETE FROM workspace_members WHERE workspace_id = ?", (workspace["id"],))
            conn.execute("DELETE FROM workspaces WHERE id = ?", (workspace["id"],))
        conn.execute("UPDATE workspace_members SET user_id = NULL WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return len(doomed)


def counts(conn):
    """Row count per table. Read by column name: PostgreSQL rows are dicts."""
    return {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in TABLES}


def main(keep_emails=None):
    """Wipes and reseeds the database. keep_emails: the accounts to keep
    besides the demo user (default: the ADMIN_EMAILS setting). Returns
    {"before": {...}, "after": {...}, "deleted_users": n, "deleted_faiss_files": [...],
    "created_documents": [...]} so callers (CLI or an HTTP endpoint) can
    report what happened."""
    if keep_emails is None:
        keep_emails = admin_emails()
    init_db()  # apply any pending column migrations (e.g. documents.group_id) before wiping
    read_groups_file()  # raises ValueError on a broken groups.json, before anything is deleted

    conn = get_db()
    before = counts(conn)

    for table in TABLES:
        if table == "groups":
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM groups")
            conn.execute("PRAGMA foreign_keys = ON")
        else:
            conn.execute(f"DELETE FROM {table}")
    deleted_users = delete_users(conn, keep_emails)
    conn.commit()
    conn.close()

    seed_groups()

    deleted_faiss_files = []
    for namespace in FAISS_NAMESPACES:
        path = os.path.normpath(vector_store._index_path(namespace))  # named after the embedding model
        if os.path.exists(path):
            os.remove(path)
            deleted_faiss_files.append(path)
    vector_store._indexes.clear()  # the running server must not keep the old vectors in memory

    # The seeded rows, not groups.json itself: the file may nest groups under
    # "children" and leave ids for the database to assign.
    conn = get_db()
    groups = [dict(row) for row in conn.execute("SELECT id, name FROM groups ORDER BY id")]
    conn.close()

    created_documents = []
    skipped_files = []
    filenames = sorted(
        f for f in os.listdir(IMPORT_DIR)
        if claude_client.is_supported_file(f) and f.lower() not in SEED_FILES
    )
    for filename in filenames:
        with open(os.path.join(IMPORT_DIR, filename), "rb") as f:
            pdf_data = f.read()
        try:
            pages = claude_client.extract_pages(filename, pdf_data)
        except ValueError as e:
            logger.warning("clean_db: skipping %r: %s", filename, e)
            skipped_files.append({"filename": filename, "reason": str(e)})
            continue
        content = json.dumps({"filename": filename, "pages": pages}, ensure_ascii=False)

        group_id = find_group_id_by_filename(groups, filename)
        if group_id is not None:
            group_name = next(g["name"] for g in groups if g["id"] == group_id)
        else:
            group_id = get_or_create_uncategorized_group(1)
            group_name = "Uncategorized"

        description = os.path.splitext(filename)[0].replace("_", " ").strip()

        try:
            claude_file_id = claude_client.upload_file(filename, pdf_data)
        except Exception as e:
            logger.warning("clean_db: Anthropic upload failed for %r, continuing without it: %s", filename, e)
            claude_file_id = None

        document_id = create_document(
            user_id=1,
            group_id=group_id,
            description=description,
            content=content,
            link=None,
            pdf_filename=filename,
            pdf_data=pdf_data,
            claude_file_id=claude_file_id,
        )
        created_documents.append({
            "id": document_id, "filename": filename, "group_id": group_id, "group_name": group_name,
        })

    conn = get_db()
    after = counts(conn)
    conn.close()

    return {
        "before": before,
        "after": after,
        "deleted_users": deleted_users,
        "deleted_faiss_files": deleted_faiss_files,
        "created_documents": created_documents,
        "skipped_files": skipped_files,
    }


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()  # ADMIN_EMAILS: the accounts to keep
    result = main()
    print(f"Deleted {result['deleted_users']} user accounts")
    for path in result["deleted_faiss_files"]:
        print(f"Deleted {path}")
    for skipped in result["skipped_files"]:
        print(f"Skipped {skipped['filename']!r}: {skipped['reason']}")
    for doc in result["created_documents"]:
        print(f"Created document id={doc['id']} ({doc['filename']!r}) in group '{doc['group_name']}' (id={doc['group_id']})")
    print(f"\n{'table':<20}{'before':>10}{'after':>10}")
    for t in TABLES:
        print(f"{t:<20}{result['before'][t]:>10}{result['after'][t]:>10}")
