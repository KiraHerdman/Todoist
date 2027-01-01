# Todoist SQLite database layer (GPLv3, Kira Herdman).

from datetime import datetime
import os
import sqlite3

from config_utils import (
    MAX_ATTACHMENTS_PER_TASK,
    MAX_ATTACHMENT_BYTES,
    MENU_MODE_RIBBON,
    SYSTEM_FOLDERS,
    TaskRecord,
    VALID_MENU_MODES,
    VALID_VIEW_MODES,
    VIEW_TREE,
    get_default_icon_for_folder,
    normalize_db_path,
    parse_display_or_iso_date,
)
from theme import normalize_theme_mode

# Current SQLite schema version recorded in PRAGMA user_version.
SCHEMA_VERSION = 1

# Default application preferences applied when keys are unset.
DEFAULT_PREFERENCES = {
    "startup_folder_state": "open",
    "default_folder_view": "All",
    "default_view_mode": VIEW_TREE,
    "default_sort_by": "date",
    "default_db_dir": "",
    "theme_mode": "kde",
    "menu_mode": MENU_MODE_RIBBON,
    "show_startup_alert": True,
    "hide_general_in_kanban": False,
    "hide_detail_pane": False,
}


class TodoDatabase:
    # SQLite persistence layer for tasks, folders, attachments, and preferences.

    def __init__(self, db_path):
        # Normalize and store the target database path; connection is opened lazily.
        self.db_path = normalize_db_path(db_path)
        self.conn = None
        self.cursor = None
        self._date_cache = {}

    def _require_cursor(self):
        if not self.conn or not self.cursor:
            raise RuntimeError("Database connection is not open.")
        return self.cursor

    def _parse_due_date_cached(self, date_str):
        # Cache parsed due dates to avoid repeated strptime calls during sorting and counts.
        key = date_str or ""
        if key in self._date_cache:
            return self._date_cache[key]
        try:
            parsed = parse_display_or_iso_date(key)
        except ValueError:
            parsed = None
        if len(self._date_cache) > 4096:
            self._date_cache.clear()
        self._date_cache[key] = parsed
        return parsed

    def connect(self):
        # Open SQLite connection with foreign keys and WAL pragmas enabled.
        parent_dir = os.path.dirname(self.db_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.cursor = self.conn.cursor()

    def close(self):
        # Close the database connection and clear connection handles.
        if self.conn:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None
            self.cursor = None
        self._date_cache.clear()

    def checkpoint(self):
        # Flush pending changes and truncate the WAL file.
        if not self.conn:
            return
        try:
            self.conn.commit()
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass

    def get_schema_version(self):
        # Return the SQLite PRAGMA user_version integer for this database.
        if not self.conn:
            return 0
        row = self.conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else 0

    def get_auto_vacuum_mode(self):
        # Return 0 (NONE), 1 (FULL), or 2 (INCREMENTAL).
        if not self.conn:
            return 0
        row = self.conn.execute("PRAGMA auto_vacuum").fetchone()
        return int(row[0]) if row else 0

    def configure_auto_vacuum(self, mode="INCREMENTAL", vacuum_if_changed=False):
        # Set auto_vacuum mode (NONE, FULL, or INCREMENTAL).
        if not self.conn:
            return False
        norm = (mode or "INCREMENTAL").strip().upper()
        if norm not in ("NONE", "FULL", "INCREMENTAL"):
            raise ValueError(f"Unsupported auto_vacuum mode: {mode}")
        target_code = {"NONE": 0, "FULL": 1, "INCREMENTAL": 2}[norm]
        if self.get_auto_vacuum_mode() == target_code:
            return False
        self.conn.commit()
        self.conn.execute(f"PRAGMA auto_vacuum = {norm}")
        if vacuum_if_changed:
            self.vacuum()
        return True

    def incremental_vacuum(self, pages=None):
        # Reclaim free pages when auto_vacuum is INCREMENTAL.
        if not self.conn:
            return
        if self.get_auto_vacuum_mode() != 2:
            return
        self.conn.commit()
        if pages is None:
            self.conn.execute("PRAGMA incremental_vacuum")
        else:
            self.conn.execute(f"PRAGMA incremental_vacuum({max(1, int(pages))})")

    def vacuum(self):
        # Commit any pending work, rebuild the DB to purge deleted pages, and checkpoint WAL.
        if not self.conn:
            return
        self.conn.commit()
        prev_isolation = self.conn.isolation_level
        try:
            self.conn.isolation_level = None
            self.conn.execute("VACUUM")
        finally:
            self.conn.isolation_level = prev_isolation
        self.checkpoint()

    def cleanup_and_close(self):
        # Checkpoint the WAL before closing the connection.
        self.checkpoint()
        self.close()

    def save_to(self, dest_path):
        # Back up the live database to a destination file after checkpointing.
        if not self.conn:
            raise RuntimeError("Database connection is not open.")
        abs_dest = normalize_db_path(dest_path)
        if os.path.abspath(abs_dest) == os.path.abspath(self.db_path):
            raise ValueError("Destination database path must differ from the active database.")
        parent_dir = os.path.dirname(abs_dest)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        self.checkpoint()
        dest_conn = sqlite3.connect(abs_dest)
        try:
            self.conn.backup(dest_conn)
            dest_conn.commit()
        finally:
            dest_conn.close()
        return abs_dest

    def initialize(self):
        # Ensure schema, migrations, and default seed data are in place.
        if not self.conn:
            self.connect()
        self._create_tables()
        self._migrate_schema()
        self._seed_defaults()
        self.conn.commit()

    def _create_tables(self):
        # Create core tables and indexes if they do not already exist.
        cur = self._require_cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                description TEXT NOT NULL,
                progress INTEGER DEFAULT 0,
                priority TEXT DEFAULT 'Medium',
                due_date TEXT NOT NULL,
                completed INTEGER DEFAULT 0,
                folder TEXT DEFAULT 'General',
                sort_order INTEGER DEFAULT 0,
                more_info TEXT DEFAULT ''
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS folders (
                name TEXT PRIMARY KEY
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS folder_states (
                folder_name TEXT PRIMARY KEY,
                is_open INTEGER DEFAULT 1
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS folder_icons (
                folder_name TEXT PRIMARY KEY,
                icon TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS folder_order (
                folder_name TEXT PRIMARY KEY,
                sort_order INTEGER NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS task_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                file_data BLOB NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_folder ON tasks(folder)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_attachments_task_id ON task_attachments(task_id)")

    def _migrate_schema(self):
        # Add columns introduced after the initial tasks table schema and stamp user_version.
        cur = self._require_cursor()
        version = self.get_schema_version()

        cur.execute("PRAGMA table_info(tasks)")
        cols = {row[1] for row in cur.fetchall()}
        if "sort_order" not in cols:
            cur.execute("ALTER TABLE tasks ADD COLUMN sort_order INTEGER DEFAULT 0")
            cur.execute("UPDATE tasks SET sort_order = id WHERE sort_order = 0 OR sort_order IS NULL")
        if "more_info" not in cols:
            cur.execute("ALTER TABLE tasks ADD COLUMN more_info TEXT DEFAULT ''")

        if version < SCHEMA_VERSION:
            cur.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _seed_defaults(self):
        # Seed built-in folders, collapse states, icons, and ordering.
        cur = self._require_cursor()
        for fname in ("General", "Complete"):
            cur.execute("INSERT OR IGNORE INTO folders (name) VALUES (?)", (fname,))
            default_open = 0 if fname == "Complete" else 1
            cur.execute(
                "INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
                (fname, default_open),
            )
            cur.execute(
                "INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
                (f"tree::{fname}", default_open),
            )
            icon = get_default_icon_for_folder(fname)
            cur.execute("INSERT OR IGNORE INTO folder_icons (folder_name, icon) VALUES (?, ?)", (fname, icon))
        for key, default_open in (
            ("agenda::overdue", 1),
            ("agenda::due_soon", 1),
            ("agenda::normal", 1),
            ("agenda::completed", 0),
        ):
            cur.execute(
                "INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
                (key, default_open),
            )
        for idx, fname in enumerate(("General", "Complete"), start=1):
            cur.execute("INSERT OR IGNORE INTO folder_order (folder_name, sort_order) VALUES (?, ?)", (fname, idx))

    def load_folders(self):
        # Return folder names with General first, Complete last, and custom folders sorted.
        cur = self._require_cursor()
        cur.execute("SELECT name FROM folders")
        names = {row[0] for row in cur.fetchall() if row[0]}
        cur.execute("SELECT DISTINCT folder FROM tasks WHERE folder IS NOT NULL AND folder != ''")
        names.update(row[0] for row in cur.fetchall() if row[0])
        names.update(("General", "Complete"))
        ordered = ["General"]
        ordered.extend(sorted(n for n in names if n not in SYSTEM_FOLDERS))
        ordered.append("Complete")
        return ordered

    def load_folder_icons(self):
        # Load folder icon mappings, falling back to defaults for system folders.
        cur = self._require_cursor()
        cur.execute("SELECT folder_name, icon FROM folder_icons")
        icons = {row[0]: row[1] for row in cur.fetchall() if row[0] and row[1]}
        for fname in ("General", "Complete"):
            icons.setdefault(fname, get_default_icon_for_folder(fname))
        return icons

    def set_folder_icon(self, folder_name, icon):
        # Persist a custom icon for a folder and return the resolved icon value.
        cur = self._require_cursor()
        resolved = (icon or "").strip() or get_default_icon_for_folder(folder_name)
        cur.execute(
            "INSERT OR REPLACE INTO folder_icons (folder_name, icon) VALUES (?, ?)",
            (folder_name, resolved),
        )
        return resolved

    def ensure_folder(self, folder_name, icon=None):
        # Create metadata entries for a folder if missing and return its normalized name.
        cur = self._require_cursor()
        name = (folder_name or "General").strip() or "General"
        cur.execute("INSERT OR IGNORE INTO folders (name) VALUES (?)", (name,))
        default_open = 0 if name == "Complete" else 1
        cur.execute(
            "INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
            (name, default_open),
        )
        cur.execute(
            "INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
            (f"tree::{name}", default_open),
        )
        resolved_icon = icon or get_default_icon_for_folder(name)
        cur.execute("INSERT OR IGNORE INTO folder_icons (folder_name, icon) VALUES (?, ?)", (name, resolved_icon))
        return name

    def load_folder_states(self):
        # Return a mapping of folder/view group keys to their expanded/collapsed boolean state.
        cur = self._require_cursor()
        cur.execute("SELECT folder_name, is_open FROM folder_states")
        return {row[0]: bool(row[1]) for row in cur.fetchall()}

    def upsert_folder_state(self, folder_name, is_open):
        # Save whether a folder or view group is expanded or collapsed.
        cur = self._require_cursor()
        cur.execute(
            "INSERT OR REPLACE INTO folder_states (folder_name, is_open) VALUES (?, ?)",
            (folder_name, 1 if is_open else 0),
        )

    def load_folder_order(self):
        # Return persisted folder names in display order, keeping Complete last.
        cur = self._require_cursor()
        cur.execute("SELECT folder_name FROM folder_order ORDER BY sort_order ASC, folder_name ASC")
        rows = [row[0] for row in cur.fetchall() if row[0]]
        if "Complete" in rows:
            rows = [n for n in rows if n != "Complete"] + ["Complete"]
        return rows

    def save_folder_order(self, ordered_names):
        # Replace stored folder order with the given sequence, keeping Complete last.
        cur = self._require_cursor()
        filtered = [n for n in ordered_names if n != "Complete"]
        if "Complete" in ordered_names:
            filtered.append("Complete")
        cur.execute("DELETE FROM folder_order")
        rows = [(name, idx) for idx, name in enumerate(filtered, start=1)]
        if rows:
            cur.executemany("INSERT INTO folder_order (folder_name, sort_order) VALUES (?, ?)", rows)
        self.conn.commit()

    def load_preferences(self):
        # Load validated preferences merged onto DEFAULT_PREFERENCES.
        cur = self._require_cursor()
        prefs = dict(DEFAULT_PREFERENCES)
        cur.execute("SELECT key, value FROM preferences")
        for key, val in cur.fetchall():
            if key == "startup_folder_state" and val in ("open", "closed", "remember"):
                prefs[key] = val
            elif key == "default_folder_view":
                prefs[key] = val or "All"
            elif key == "default_view_mode" and val in VALID_VIEW_MODES:
                prefs[key] = val
            elif key == "default_sort_by" and val in ("date", "progress", "priority", "none"):
                prefs[key] = val
            elif key == "default_db_dir":
                prefs[key] = (val or "").strip()
            elif key == "theme_mode" and val:
                prefs[key] = normalize_theme_mode(val)
            elif key == "menu_mode" and val in VALID_MENU_MODES:
                prefs[key] = val
            elif key == "show_startup_alert":
                prefs[key] = str(val).lower() in ("1", "true", "yes")
            elif key == "hide_general_in_kanban":
                prefs[key] = str(val).lower() in ("1", "true", "yes")
            elif key == "hide_detail_pane":
                prefs[key] = str(val).lower() in ("1", "true", "yes")
        return prefs

    def save_preferences(self, prefs):
        # Persist preference values, normalizing invalid view/menu modes to defaults.
        cur = self._require_cursor()
        view_mode = prefs.get("default_view_mode", VIEW_TREE)
        if view_mode not in VALID_VIEW_MODES:
            view_mode = VIEW_TREE
        menu_mode = prefs.get("menu_mode", MENU_MODE_RIBBON)
        if menu_mode not in VALID_MENU_MODES:
            menu_mode = MENU_MODE_RIBBON
        theme_mode = normalize_theme_mode(prefs.get("theme_mode", "kde"))
        entries = [
            ("startup_folder_state", prefs.get("startup_folder_state", "open")),
            ("default_folder_view", prefs.get("default_folder_view", "All")),
            ("default_view_mode", view_mode),
            ("default_sort_by", prefs.get("default_sort_by", "date")),
            ("default_db_dir", (prefs.get("default_db_dir") or "").strip()),
            ("theme_mode", theme_mode),
            ("menu_mode", menu_mode),
            ("show_startup_alert", "1" if prefs.get("show_startup_alert", True) else "0"),
            ("hide_general_in_kanban", "1" if prefs.get("hide_general_in_kanban", False) else "0"),
            ("hide_detail_pane", "1" if prefs.get("hide_detail_pane", False) else "0"),
        ]
        cur.executemany("INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)", entries)
        self.conn.commit()

    def load_tasks(self, active_folder="All", active_search=None, sort_by="date"):
        # Query tasks with optional folder/search filters and apply requested sorting.
        cur = self._require_cursor()
        query = (
            "SELECT id, description, progress, priority, due_date, completed, folder, sort_order, more_info "
            "FROM tasks WHERE 1=1"
        )
        params = []
        if active_folder and active_folder != "All":
            query += " AND folder = ?"
            params.append(active_folder)
        if active_search:
            like = f"%{active_search}%"
            query += " AND (description LIKE ? OR folder LIKE ? OR priority LIKE ? OR more_info LIKE ?)"
            params.extend((like, like, like, like))

        if sort_by == "none":
            query += " ORDER BY sort_order ASC, id ASC"
        cur.execute(query, params)
        rows = cur.fetchall()

        if sort_by == "progress":
            return sorted(rows, key=lambda r: (int(r[2] or 0), int(r[7] or 0), int(r[0] or 0)))
        if sort_by == "priority":
            prio_rank = {"high": 0, "medium": 1, "low": 2}
            return sorted(rows, key=lambda r: (prio_rank.get(str(r[3] or "medium").lower(), 1), int(r[7] or 0), int(r[0] or 0)))
        if sort_by == "date":
            # Place unparseable dates after valid due dates while preserving sort_order.
            max_date = datetime.max.date()

            def _date_key(r):
                parsed = self._parse_due_date_cached(r[4])
                if parsed is not None:
                    return (0, parsed, int(r[7] or 0), int(r[0] or 0))
                return (1, max_date, int(r[7] or 0), int(r[0] or 0))

            return sorted(rows, key=_date_key)
        return rows

    def get_attachment_counts(self):
        # Return a mapping of task IDs to their attachment counts.
        cur = self._require_cursor()
        cur.execute("SELECT task_id, COUNT(*) FROM task_attachments GROUP BY task_id")
        return {row[0]: row[1] for row in cur.fetchall()}

    def load_attachment_meta(self, task_id):
        # Load attachment metadata (id, filename, file_size) without materializing BLOB payloads.
        cur = self._require_cursor()
        cur.execute(
            "SELECT id, filename, file_size FROM task_attachments WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        )
        return [
            {"id": row[0], "filename": row[1], "file_size": row[2]}
            for row in cur.fetchall()
        ]

    def load_attachment_data(self, attachment_id):
        # Lazily fetch binary payload bytes for a single stored attachment.
        cur = self._require_cursor()
        cur.execute("SELECT file_data FROM task_attachments WHERE id = ?", (attachment_id,))
        row = cur.fetchone()
        return bytes(row[0]) if row and row[0] is not None else b""

    def load_attachments(self, task_id):
        # Load all attachments for a task with binary payloads materialized as bytes.
        cur = self._require_cursor()
        cur.execute(
            "SELECT id, filename, file_size, file_data FROM task_attachments WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        )
        return [
            {"id": row[0], "filename": row[1], "file_size": row[2], "file_data": bytes(row[3])}
            for row in cur.fetchall()
        ]

    def sync_attachments(self, task_id, attachments):
        # Incrementally sync task attachments: delete removed rows, insert new ones, keep existing BLOBs untouched.
        cur = self._require_cursor()
        items = list(attachments or [])[:MAX_ATTACHMENTS_PER_TASK]
        kept_ids = []
        for att in items:
            raw_id = att.get("id")
            if raw_id is None:
                continue
            try:
                kept_ids.append(int(raw_id))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Invalid attachment id: {raw_id!r}") from exc

        if kept_ids:
            placeholders = ",".join("?" for _ in kept_ids)
            cur.execute(
                f"DELETE FROM task_attachments WHERE task_id = ? AND id NOT IN ({placeholders})",
                [task_id, *kept_ids],
            )
        else:
            cur.execute("DELETE FROM task_attachments WHERE task_id = ?", (task_id,))

        rows = []
        for att in items:
            if att.get("id") is not None:
                continue
            filename = att.get("filename")
            if not filename:
                raise ValueError("Attachment is missing a filename.")
            raw_data = att.get("file_data")
            if raw_data is None:
                raise ValueError(f"Attachment '{filename}' is missing file data.")
            data = bytes(raw_data)
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise ValueError(f"Attachment '{filename}' exceeds maximum allowed size.")
            rows.append((task_id, filename, len(data), sqlite3.Binary(data)))
        if rows:
            cur.executemany(
                "INSERT INTO task_attachments (task_id, filename, file_size, file_data) VALUES (?, ?, ?, ?)",
                rows,
            )

    def save_attachments(self, task_id, attachments):
        # Replace a task's attachments after enforcing count and byte-size limits.
        cur = self._require_cursor()
        items = list(attachments or [])[:MAX_ATTACHMENTS_PER_TASK]
        cur.execute("DELETE FROM task_attachments WHERE task_id = ?", (task_id,))
        rows = []
        for att in items:
            filename = att.get("filename")
            if not filename:
                raise ValueError("Attachment is missing a filename.")
            raw_data = att.get("file_data")
            if raw_data is None:
                raise ValueError(f"Attachment '{filename}' is missing file data.")
            data = bytes(raw_data)
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise ValueError(f"Attachment '{filename}' exceeds maximum allowed size.")
            rows.append((task_id, filename, len(data), sqlite3.Binary(data)))
        if rows:
            cur.executemany(
                "INSERT INTO task_attachments (task_id, filename, file_size, file_data) VALUES (?, ?, ?, ?)",
                rows,
            )

    def get_status_counts(self, cached_tasks=None):
        # Compute total, due-soon (<=7 days), and overdue counts for incomplete tasks.
        if cached_tasks is not None:
            rows = [
                (r.due_date, r.completed) if isinstance(r, TaskRecord) else (r[4], r[5])
                for r in cached_tasks
            ]
        else:
            cur = self._require_cursor()
            cur.execute("SELECT due_date, completed FROM tasks")
            rows = cur.fetchall()

        today = datetime.now().date()
        total = len(rows)
        due_soon = 0
        overdue = 0
        for due_str, completed in rows:
            if completed == 1:
                continue
            due_dt = self._parse_due_date_cached(due_str)
            if due_dt is None:
                continue
            days_left = (due_dt - today).days
            if days_left < 0:
                overdue += 1
            elif days_left <= 7:
                due_soon += 1
        return total, due_soon, overdue