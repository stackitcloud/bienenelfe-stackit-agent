"""Migrate WebUI model selections, preserving message text and a SQLite backup.

Stop WebUI before invoking this operator-only migration. Run once with the
absolute webui.db path; an existing backup prevents accidental replacement.
"""

import argparse
import json
from pathlib import Path
import sqlite3

OLD_IDS = {"Kolibri-1.1", "kolibri-1.1"}
NEW_ID = "Bienenelfe-1.1"


def migrate_selection(value):
    if not isinstance(value, dict):
        return
    for key in ("model", "modelId", "model_id"):
        if isinstance(value.get(key), str) and value[key] in OLD_IDS:
            value[key] = NEW_ID
    if isinstance(value.get("models"), list):
        value["models"] = [
            NEW_ID if isinstance(v, str) and v in OLD_IDS else v for v in value["models"]
        ]


def migrate_chat(chat):
    migrate_selection(chat)
    for message in chat.get("messages", []):
        migrate_selection(message)
    for message in chat.get("history", {}).get("messages", {}).values():
        migrate_selection(message)
    return chat


def migrate(path):
    backup = path.with_name(path.name + ".before-bienenelfe")
    if backup.exists():
        raise RuntimeError("Migration backup already exists; inspect it before rerunning")
    db = sqlite3.connect(path)
    backup.touch(mode=0o600, exist_ok=False)
    target = sqlite3.connect(backup)
    db.backup(target)
    target.close()
    backup.chmod(0o600)
    changed = 0
    with db:
        for ident, raw in db.execute("SELECT id, chat FROM chat").fetchall():
            original = json.loads(raw)
            updated = migrate_chat(json.loads(raw))
            if updated != original:
                db.execute("UPDATE chat SET chat=? WHERE id=?", (json.dumps(updated), ident))
                changed += 1
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "chat_message" in tables:
            for old in OLD_IDS:
                db.execute("UPDATE chat_message SET model_id=? WHERE model_id=?", (NEW_ID, old))
        for ident, raw in db.execute(
            "SELECT id, settings FROM user WHERE settings IS NOT NULL"
        ).fetchall():
            original = json.loads(raw)
            updated = json.loads(raw)
            if isinstance(updated, dict):
                migrate_selection(updated)
                if isinstance(updated.get("ui"), dict):
                    migrate_selection(updated["ui"])
                if updated != original:
                    db.execute(
                        "UPDATE user SET settings=? WHERE id=?", (json.dumps(updated), ident)
                    )
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    db.close()
    print(f"Migrated model selections in {changed} chats; original database retained at {backup}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    if not args.database.is_file():
        raise SystemExit("Database not found")
    migrate(args.database)
