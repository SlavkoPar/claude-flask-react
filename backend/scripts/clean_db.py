"""One-off script: wipe transactional tables, re-seed groups, rebuild the
FAISS indexes, and re-import every PDF and text file in database/import/ as a
document."""
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.db import get_db, init_db, seed_groups, read_groups_file, find_group_id_by_filename, create_document, get_or_create_uncategorized_group, IMPORT_DIR
from database import claude_client, vector_store

logger = logging.getLogger(__name__)

TABLES = ["history", "question_answers", "documents", "questions", "answers", "groups"]

FAISS_NAMESPACES = ("questions", "answers", "documents")

# JSON files in database/import/ that hold seed rows, not documents to import.
SEED_FILES = {"groups.json", "questions.json", "answers.json", "question_answers.json"}


def counts(conn):
    """Row count per table. Read by column name: PostgreSQL rows are dicts."""
    return {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in TABLES}


def main():
    """Wipes and reseeds the database. Returns
    {"before": {...}, "after": {...}, "deleted_faiss_files": [...], "created_documents": [...]}
    so callers (CLI or an HTTP endpoint) can report what happened."""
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
        "deleted_faiss_files": deleted_faiss_files,
        "created_documents": created_documents,
        "skipped_files": skipped_files,
    }


if __name__ == "__main__":
    result = main()
    for path in result["deleted_faiss_files"]:
        print(f"Deleted {path}")
    for skipped in result["skipped_files"]:
        print(f"Skipped {skipped['filename']!r}: {skipped['reason']}")
    for doc in result["created_documents"]:
        print(f"Created document id={doc['id']} ({doc['filename']!r}) in group '{doc['group_name']}' (id={doc['group_id']})")
    print(f"\n{'table':<20}{'before':>10}{'after':>10}")
    for t in TABLES:
        print(f"{t:<20}{result['before'][t]:>10}{result['after'][t]:>10}")
