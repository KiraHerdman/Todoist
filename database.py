# The Todoist
# Copyright (C) 2026 Kira Herdman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# Read the full GPL at https://www.gnu.org/licenses/.

import os
import sqlite3

from config_utils import (
    MAX_ATTACHMENTS_PER_TASK,
    MAX_ATTACHMENT_BYTES,
    VALID_VIEW_MODES,
    VIEW_TREE,
    get_default_icon_for_folder,
    is_flatpak,
    normalize_date_str,
    parse_display_or_iso_date,
)

# Supported sort modes and default application preferences.
VALID_SORT_MODES = ("date", "progress", "priority", "none")

DEFAULT_PREFERENCES = {
    "startup_folder_state": "open",
    "default_folder_view": "All",
    "default_view_mode": VIEW_TREE,
    "default_sort_by": "date",
    "show_startup_alert": True,
}


class TodoDatabase:
    # SQLite persistence layer for folders, tasks, preferences, and attachments.
    def __init__(self, db_path):
        # Initialize database connection metadata without opening the file yet.
        self.db_path = os.path.abspath(db_path)
        self.conn = None
        self.cursor = None
        self._journal_mode = "DELETE"

    def connect(self):
        # Open the SQLite database and configure foreign keys and journal mode.
        parent_dir = os.path.dirname(self.db_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.cursor = self.conn.cursor()
        self.cursor.execute("PRAGMA foreign_keys = ON")
        desired_mode = "DELETE" if is_flatpak() else "WAL"
        try:
            self.cursor.execute(f"PRAGMA journal_mode = {desired_mode}")
            row = self.cursor.fetchone()
            self._journal_mode = str(row[0]).upper() if row and row[0] else desired_mode
        except sqlite3.DatabaseError:
            self._journal_mode = "DELETE"
        self.cursor.execute("PRAGMA synchronous = NORMAL")

    def initialize(self):
        # Create tables, run schema/date migrations, and seed defaults.
        if not self.conn or not self.cursor:
            self.connect()

        self.cursor.executescript(
            """
            CREATE TABLE IF NOT EXISTS folders (name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS folder_states (folder_name TEXT PRIMARY KEY, is_open INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS folder_icons (folder_name TEXT PRIMARY KEY, icon TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                description TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                priority TEXT NOT NULL DEFAULT 'Medium',
                due_date TEXT NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0,
                folder TEXT NOT NULL DEFAULT 'General',
                sort_order INTEGER NOT NULL DEFAULT 0,
                more_info TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS task_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                file_data BLOB NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_tasks_folder_order ON tasks(folder, sort_order, id);
            CREATE INDEX IF NOT EXISTS idx_attachments_task_id ON task_attachments(task_id);
            """
        )
        self._ensure_task_columns()
        self._ensure_default_folders()
        self._ensure_default_preferences()
        self.migrate_dates_to_dd_mm_yyyy()
        self.conn.commit()

    def _upsert_kv(self, table, key_col, val_col, rows):
        # Insert or update key/value rows using SQLite ON CONFLICT.
        self.cursor.executemany(
            f"""
            INSERT INTO {table} ({key_col}, {val_col}) VALUES (?, ?)
            ON CONFLICT({key_col}) DO UPDATE SET {val_col} = excluded.{val_col}
            """,
            rows,
        )

    def _ensure_task_columns(self):
        # Add optional columns introduced after the initial tasks schema.
        self.cursor.execute("PRAGMA table_info(tasks)")
        cols = {row["name"] for row in self.cursor.fetchall()}
        if "more_info" not in cols:
            self.cursor.execute("ALTER TABLE tasks ADD COLUMN more_info TEXT NOT NULL DEFAULT ''")
        if "sort_order" not in cols:
            self.cursor.execute("ALTER TABLE tasks ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")

    def _ensure_default_folders(self):
        # Seed built-in General and Complete folders along with states and icons.
        for fname in ("General", "Complete"):
            self.cursor.execute("INSERT OR IGNORE INTO folders (name) VALUES (?)", (fname,))
            self.cursor.execute("INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, 1)", (fname,))
            self.cursor.execute(
                "INSERT OR IGNORE INTO folder_icons (folder_name, icon) VALUES (?, ?)",
                (fname, get_default_icon_for_folder(fname)),
            )

    def _ensure_default_preferences(self):
        # Seed default preference rows if absent.
        for key, val in DEFAULT_PREFERENCES.items():
            serialized = ("1" if val else "0") if isinstance(val, bool) else str(val)
            self.cursor.execute("INSERT OR IGNORE INTO preferences (key, value) VALUES (?, ?)", (key, serialized))

    def migrate_dates_to_dd_mm_yyyy(self):
        # Normalize stored task due dates to DD-MM-YYYY format.
        self.cursor.execute("SELECT id, due_date FROM tasks")
        updates = []
        for row in self.cursor.fetchall():
            raw = row["due_date"]
            if not raw:
                continue
            try:
                normalized = normalize_date_str(raw)
            except ValueError:
                continue
            if normalized != raw:
                updates.append((normalized, row["id"]))
        if updates:
            self.cursor.executemany("UPDATE tasks SET due_date = ? WHERE id = ?", updates)

    def load_preferences(self):
        # Load preferences from SQLite with validation and defaults.
        prefs = dict(DEFAULT_PREFERENCES)
        self.cursor.execute("SELECT key, value FROM preferences")
        for row in self.cursor.fetchall():
            key, val = row["key"], row["value"]
            if key == "show_startup_alert":
                prefs[key] = str(val).strip().lower() in ("1", "true", "yes", "on")
            elif key == "startup_folder_state":
                prefs[key] = val if val in ("open", "closed", "remember") else "open"
            elif key == "default_view_mode":
                prefs[key] = val if val in VALID_VIEW_MODES else VIEW_TREE
            elif key == "default_sort_by":
                prefs[key] = val if val in VALID_SORT_MODES else "date"
            elif key == "default_folder_view":
                prefs[key] = val or "All"
        return prefs

    def save_preferences(self, prefs):
        # Persist preference values to SQLite.
        merged = dict(DEFAULT_PREFERENCES)
        merged.update(prefs or {})
        view_mode = merged.get("default_view_mode")
        rows = [
            ("startup_folder_state", merged["startup_folder_state"] if merged["startup_folder_state"] in ("open", "closed", "remember") else "open"),
            ("default_folder_view", merged.get("default_folder_view") or "All"),
            ("default_view_mode", view_mode if view_mode in VALID_VIEW_MODES else VIEW_TREE),
            ("default_sort_by", merged["default_sort_by"] if merged["default_sort_by"] in VALID_SORT_MODES else "date"),
            ("show_startup_alert", "1" if merged.get("show_startup_alert", True) else "0"),
        ]
        self._upsert_kv("preferences", "key", "value", rows)
        self.conn.commit()

    def load_folders(self):
        # Return folder names ordered with General first, custom sorted, and Complete last.
        self.cursor.execute("SELECT name FROM folders")
        names = [row["name"] for row in self.cursor.fetchall() if row["name"]]
        ordered = ["General"] if "General" in names else []
        ordered.extend(sorted(n for n in names if n not in ("General", "Complete")))
        if "Complete" in names or not ordered:
            ordered.append("Complete")
        return ordered

    def ensure_folder(self, name, icon=None):
        # Create a folder and its default state/icon entries if missing.
        clean = (name or "").strip()
        if not clean:
            return "General"
        chosen_icon = icon or get_default_icon_for_folder(clean)
        self.cursor.execute("INSERT OR IGNORE INTO folders (name) VALUES (?)", (clean,))
        self.cursor.execute("INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, 1)", (clean,))
        self.cursor.execute("INSERT OR IGNORE INTO folder_icons (folder_name, icon) VALUES (?, ?)", (clean, chosen_icon))
        self.conn.commit()
        return clean

    def load_folder_icons(self):
        # Load mapping of folder names to icon strings.
        self.cursor.execute("SELECT folder_name, icon FROM folder_icons")
        return {row["folder_name"]: row["icon"] for row in self.cursor.fetchall() if row["folder_name"] and row["icon"]}

    def set_folder_icon(self, folder_name, icon):
        # Persist a folder's icon and return the stored value.
        chosen_icon = (icon or "").strip() or get_default_icon_for_folder(folder_name)
        self._upsert_kv("folder_icons", "folder_name", "icon", [(folder_name, chosen_icon)])
        self.conn.commit()
        return chosen_icon

    def load_folder_states(self):
        # Load expanded/collapsed folder states as booleans.
        self.cursor.execute("SELECT folder_name, is_open FROM folder_states")
        return {row["folder_name"]: bool(row["is_open"]) for row in self.cursor.fetchall()}

    def upsert_folder_state(self, folder_name, is_open):
        # Update a folder's open state in the current transaction.
        if self.cursor:
            self._upsert_kv("folder_states", "folder_name", "is_open", [(folder_name, 1 if is_open else 0)])

    def load_tasks(self, folder="All", search=None, sort_by="date"):
        # Query tasks with optional folder/search filters and sort them in Python.
        clauses, params = [], []
        if folder and folder != "All":
            clauses.append("folder = ?")
            params.append(folder)
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(description LIKE ? OR more_info LIKE ? OR folder LIKE ?)")
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        self.cursor.execute(
            f"SELECT id, description, progress, priority, due_date, completed, folder, sort_order, more_info FROM tasks {where_sql}",
            params,
        )
        rows = [tuple(r) for r in self.cursor.fetchall()]
        priority_rank = {"high": 0, "medium": 1, "low": 2}

        def date_key(r):
            # Sort valid dates by ordinal and push unparseable dates to the end.
            try:
                return (0, parse_display_or_iso_date(r[4]).toordinal())
            except Exception:
                return (1, 0)

        sort_keys = {
            "none": lambda r: (r[5], int(r[7] or 0), r[0]),
            "progress": lambda r: (r[5], -int(r[2] or 0), priority_rank.get(str(r[3]).lower(), 1), r[7], r[0]),
            "priority": lambda r: (r[5], priority_rank.get(str(r[3]).lower(), 1), r[7], r[0]),
            "date": lambda r: (r[5], date_key(r), priority_rank.get(str(r[3]).lower(), 1), r[0]),
        }
        rows.sort(key=sort_keys.get(sort_by, sort_keys["date"]))
        return rows

    def get_attachment_counts(self):
        # Return a mapping of task_id to attachment count.
        self.cursor.execute("SELECT task_id, COUNT(*) AS cnt FROM task_attachments GROUP BY task_id")
        return {int(row["task_id"]): int(row["cnt"]) for row in self.cursor.fetchall()}

    def load_attachments(self, task_id):
        # Load all binary attachments belonging to a task.
        self.cursor.execute(
            "SELECT id, filename, file_size, file_data FROM task_attachments WHERE task_id = ? ORDER BY id ASC",
            (int(task_id),),
        )
        return [
            {"id": row["id"], "filename": row["filename"], "file_size": int(row["file_size"]), "file_data": bytes(row["file_data"])}
            for row in self.cursor.fetchall()
        ]

    def save_attachments(self, task_id, attachments):
        # Replace a task's attachments after validating count and size limits.
        tid = int(task_id)
        self.cursor.execute("SELECT 1 FROM tasks WHERE id = ?", (tid,))
        if not self.cursor.fetchone():
            raise ValueError(f"Cannot save attachments: task {tid} does not exist.")

        trimmed = list(attachments or [])[:MAX_ATTACHMENTS_PER_TASK]
        self.cursor.execute("DELETE FROM task_attachments WHERE task_id = ?", (tid,))

        rows = []
        for att in trimmed:
            data = bytes(att.get("file_data") or b"")
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise ValueError(f"Attachment '{att.get('filename', 'file')}' exceeds maximum size.")
            filename = os.path.basename(str(att.get("filename") or "attachment.bin"))
            rows.append((tid, filename, len(data), sqlite3.Binary(data)))

        if rows:
            self.cursor.executemany(
                "INSERT INTO task_attachments (task_id, filename, file_size, file_data) VALUES (?, ?, ?, ?)",
                rows,
            )

    def close(self):
        # Close the SQLite connection and clear connection references.
        if self.conn:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            finally:
                self.conn = None
                self.cursor = None

    def cleanup_and_close(self):
        # Commit pending writes, truncate WAL if active, and close the database.
        if self.conn and self.cursor:
            try:
                self.conn.commit()
                if self._journal_mode == "WAL":
                    self.cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
        self.close()