# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3

from dataclasses import dataclass
from datetime import datetime
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tkinter as tk

# Application metadata and default paths.
APP_NAME = "The Todoist"
APP_VERSION = "3.0.4"
APP_TITLE_FULL = f"{APP_NAME} V{APP_VERSION}"
FLATPAK_APP_ID = "io.github.KiraHerdman.Todoist"
LEGACY_FLATPAK_APP_ID = "io.github.todoist.Todoist"

# Default storage directory paths and database filename.
LEGACY_APP_DIR_NAME = ".todo_manager"
APP_DIR_NAME = "todo_manager"
DEFAULT_DB_FILENAME = "todo.db"

# Date formatting, shared regexes, and validation limits.
DATE_FORMAT = "%d-%m-%Y"
ISO_DATE_FORMAT = "%Y-%m-%d"
MD_BULLET_RE = re.compile(r"^\s*[-*+]\s+")
GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)$")

MAX_DESCRIPTION_LEN = 150
MAX_MORE_INFO_LEN = 8000
MAX_FOLDER_NAME_LEN = 40
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_ATTACHMENTS_PER_TASK = 5
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
STALE_TEMP_TTL_SECONDS = 24 * 60 * 60

# Shared Tkinter font definitions.
DIALOG_FONT = ("Arial", 10)
DIALOG_BOLD_FONT = ("Arial", 10, "bold")
DIALOG_HEADING_FONT = ("Arial", 12, "bold")
SMALL_FONT = ("Arial", 9)
MONO_FONT = ("Courier", 10)

# View and menu layout mode identifiers.
VIEW_TREE = "tree"
VIEW_KANBAN = "kanban"
VIEW_AGENDA = "agenda"
VALID_VIEW_MODES = (VIEW_TREE, VIEW_KANBAN, VIEW_AGENDA)

MENU_MODE_RIBBON = "ribbon"
MENU_MODE_CLASSIC = "classic"
VALID_MENU_MODES = (MENU_MODE_RIBBON, MENU_MODE_CLASSIC)

# Treeview column identifiers for task rows.
TASK_COLUMNS = ("progress", "priority", "due_date", "completed", "notes", "attachments")

# Built-in system folders and selectable custom folder icons.
SYSTEM_FOLDERS = ("General", "Complete")
FOLDER_ICON_CHOICES = (
    "📁", "📥", "💼", "🏠", "🛒", "🎯", "📅", "✅",
    "📌", "💡", "📚", "💰", "🛠️", "🌱", "🎨", "❤️",
)

# Module-level caches for local settings migration and JSON reads.
_MIGRATED_CONFIG_PAIRS = set()
_LOCAL_CONFIG_CACHE = {}


@dataclass(frozen=True)
class TaskRecord:
    id: int
    description: str
    progress: int
    priority: str
    due_date: str
    completed: int
    folder: str
    sort_order: int = 0
    more_info: str = ""
    attachment_count: int = 0

    @property
    def has_notes(self) -> bool:
        return bool((self.more_info or "").strip())


def _safe_int(value, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def coerce_task_record(row, attachment_count: int = 0) -> TaskRecord:
    att_default = _safe_int(attachment_count, 0)

    if isinstance(row, TaskRecord):
        if att_default and row.attachment_count != att_default:
            return TaskRecord(
                id=row.id,
                description=row.description,
                progress=row.progress,
                priority=row.priority,
                due_date=row.due_date,
                completed=row.completed,
                folder=row.folder,
                sort_order=row.sort_order,
                more_info=row.more_info,
                attachment_count=att_default,
            )
        return row

    if isinstance(row, dict):
        raw_notes = row.get("more_info", "")
        notes = raw_notes if isinstance(raw_notes, str) else ""
        raw_prio = row.get("priority")
        prio = raw_prio.strip() if isinstance(raw_prio, str) and raw_prio.strip() else "Medium"
        raw_folder = row.get("folder")
        folder = raw_folder.strip() if isinstance(raw_folder, str) and raw_folder.strip() else "General"
        return TaskRecord(
            id=_safe_int(row.get("id"), 0),
            description=str(row.get("description") if row.get("description") is not None else ""),
            progress=_safe_int(row.get("progress"), 0),
            priority=prio,
            due_date=str(row.get("due_date") if row.get("due_date") is not None else ""),
            completed=_safe_int(row.get("completed"), 0),
            folder=folder,
            sort_order=_safe_int(row.get("sort_order"), 0),
            more_info=notes,
            attachment_count=_safe_int(row.get("attachment_count", att_default), att_default),
        )

    if row is None:
        seq = []
    elif isinstance(row, (list, tuple)):
        seq = list(row)
    else:
        try:
            seq = list(row)
        except TypeError:
            seq = []

    task_id = _safe_int(seq[0], 0) if len(seq) > 0 else 0
    desc = str(seq[1]) if len(seq) > 1 and seq[1] is not None else ""
    progress = _safe_int(seq[2], 0) if len(seq) > 2 else 0
    raw_prio = seq[3] if len(seq) > 3 else None
    priority = raw_prio.strip() if isinstance(raw_prio, str) and raw_prio.strip() else "Medium"
    due_date = str(seq[4]) if len(seq) > 4 and seq[4] is not None else ""
    completed = _safe_int(seq[5], 0) if len(seq) > 5 else 0
    raw_folder = seq[6] if len(seq) > 6 else None
    folder = raw_folder.strip() if isinstance(raw_folder, str) and raw_folder.strip() else "General"
    sort_order = _safe_int(seq[7], 0) if len(seq) > 7 and not isinstance(seq[7], str) else 0

    raw_more = seq[8] if len(seq) > 8 else ""
    if isinstance(raw_more, str):
        more_info = raw_more
        att_from_row = att_default
    elif isinstance(raw_more, int) and not isinstance(raw_more, bool):
        more_info = ""
        att_from_row = att_default or raw_more
    else:
        more_info = ""
        att_from_row = att_default

    return TaskRecord(
        id=task_id,
        description=desc,
        progress=progress,
        priority=priority,
        due_date=due_date,
        completed=completed,
        folder=folder,
        sort_order=sort_order,
        more_info=more_info,
        attachment_count=_safe_int(att_from_row, 0),
    )


def is_flatpak():
    # Return True when running inside a Flatpak sandbox.
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def get_flatpak_app_id():
    # Return the active Flatpak application ID (preferring the configured ID).
    env_id = (os.environ.get("FLATPAK_ID") or "").strip()
    return env_id or FLATPAK_APP_ID


def get_documents_dir():
    # Resolve the user's Documents directory across desktop platforms.
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "Personal")
                if val:
                    expanded = os.path.expandvars(val)
                    if os.path.isdir(expanded):
                        return expanded
        except Exception:
            pass
    xdg_docs = os.environ.get("XDG_DOCUMENTS_DIR")
    if xdg_docs and os.path.isdir(os.path.expanduser(xdg_docs)):
        return os.path.expanduser(xdg_docs)
    docs = os.path.join(home, "Documents")
    return docs if os.path.isdir(docs) else home


def _migrate_legacy_dir(legacy_dir, target_dir):
    # Migrate data from ~/.todo_manager to target_dir on first upgrade.
    if legacy_dir == target_dir or not os.path.isdir(legacy_dir):
        return
    try:
        os.makedirs(target_dir, exist_ok=True)
        for name in os.listdir(legacy_dir):
            src = os.path.join(legacy_dir, name)
            dst = os.path.join(target_dir, name)
            if not os.path.exists(dst):
                shutil.move(src, dst)
        if not os.listdir(legacy_dir):
            os.rmdir(legacy_dir)
    except OSError:
        pass


def get_data_dir():
    # Return the application data directory (Flatpak-aware) and ensure it exists.
    if is_flatpak():
        app_id = get_flatpak_app_id()
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".var", "app", app_id, "data")
        data_dir = os.path.join(base, APP_DIR_NAME)
        legacy_flatpak_dir = os.path.join(
            os.path.expanduser("~"), ".var", "app", LEGACY_FLATPAK_APP_ID, "data", APP_DIR_NAME
        )
        _migrate_legacy_dir(legacy_flatpak_dir, data_dir)
        os.makedirs(data_dir, exist_ok=True)
        return data_dir

    home = os.path.expanduser("~")
    legacy_dir = os.path.join(home, LEGACY_APP_DIR_NAME)

    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or home
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")

    data_dir = os.path.join(base, APP_DIR_NAME)
    _migrate_legacy_dir(legacy_dir, data_dir)
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


def get_config_dir():
    # Return the application configuration directory (Flatpak-aware) and ensure it exists.
    if is_flatpak():
        app_id = get_flatpak_app_id()
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".var", "app", app_id, "config")
        cfg_dir = os.path.join(base, APP_DIR_NAME)
        legacy_flatpak_dir = os.path.join(
            os.path.expanduser("~"), ".var", "app", LEGACY_FLATPAK_APP_ID, "config", APP_DIR_NAME
        )
        _migrate_legacy_dir(legacy_flatpak_dir, cfg_dir)
        os.makedirs(cfg_dir, exist_ok=True)
        return cfg_dir

    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or home
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")

    cfg_dir = os.path.join(base, APP_DIR_NAME)
    os.makedirs(cfg_dir, exist_ok=True)
    return cfg_dir


def get_default_db_dir():
    # Return the configured default database directory if set, else get_data_dir().
    cfg = load_local_config()
    raw = (cfg.get("default_db_dir") or "").strip()
    if raw:
        expanded = os.path.abspath(os.path.expanduser(raw))
        try:
            os.makedirs(expanded, exist_ok=True)
            return expanded
        except OSError:
            pass
    return get_data_dir()


def get_default_db_path():
    # Return the default SQLite database path inside get_default_db_dir().
    return os.path.join(get_default_db_dir(), DEFAULT_DB_FILENAME)


def get_backup_dir():
    # Return the default directory for timestamped database backups.
    backup_dir = os.path.join(get_data_dir(), "backups")
    os.makedirs(backup_dir, exist_ok=True)
    return backup_dir


def compute_db_size_kb(db_path):
    # Return the database file size (plus WAL/SHM sidecars if present) in KB.
    if not db_path:
        return 0
    total_bytes = 0
    for suffix in ("", "-wal", "-shm"):
        p = db_path + suffix
        try:
            if os.path.isfile(p):
                total_bytes += os.path.getsize(p)
        except OSError:
            pass
    return (total_bytes + 1023) // 1024


def get_local_config_path():
    # Return the path to the local JSON settings file (migrating from legacy location once).
    cfg_path = os.path.join(get_config_dir(), "settings.json")
    legacy_path = os.path.join(get_data_dir(), "settings.json")
    pair = (cfg_path, legacy_path)
    if cfg_path != legacy_path and pair not in _MIGRATED_CONFIG_PAIRS:
        _MIGRATED_CONFIG_PAIRS.add(pair)
        if not os.path.exists(cfg_path) and os.path.exists(legacy_path):
            try:
                shutil.copy2(legacy_path, cfg_path)
            except OSError:
                pass
    return cfg_path


def cleanup_stale_temp_dirs(max_age_seconds=STALE_TEMP_TTL_SECONDS):
    # Remove leftover attachment/print temp files older than max_age_seconds.
    cutoff = time.time() - max(60, int(max_age_seconds))
    data_dir = get_data_dir()
    for subdir, prefixes in (
        ("tmp_attachments", ("todo_att_",)),
        ("tmp_prints", ("todoist_print_", "todo_print_")),
    ):
        target_dir = os.path.join(data_dir, subdir)
        if not os.path.isdir(target_dir):
            continue
        try:
            entries = os.listdir(target_dir)
        except OSError:
            continue
        for name in entries:
            if not any(name.startswith(p) for p in prefixes):
                continue
            full_path = os.path.join(target_dir, name)
            try:
                st = os.stat(full_path)
                if stat.S_ISREG(st.st_mode) and st.st_mtime < cutoff:
                    os.remove(full_path)
            except OSError:
                pass


def find_app_icon():
    # Locate the application icon across source tree, .deb install, Flatpak, and system icon paths.
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(base_dir, "todoist.png"),
        os.path.join(base_dir, "icons", f"{FLATPAK_APP_ID}.png"),
        os.path.join(base_dir, "icons", f"{LEGACY_FLATPAK_APP_ID}.png"),
        os.path.join(base_dir, "icon.png"),
        "/opt/todoist/todoist.png",
        "/usr/share/icons/hicolor/256x256/apps/todoist.png",
        "/usr/share/icons/hicolor/128x128/apps/todoist.png",
        f"/app/share/icons/hicolor/256x256/apps/{FLATPAK_APP_ID}.png",
        f"/app/share/icons/hicolor/128x128/apps/{FLATPAK_APP_ID}.png",
        f"/app/share/icons/hicolor/64x64/apps/{FLATPAK_APP_ID}.png",
        f"/app/share/icons/hicolor/128x128/apps/{LEGACY_FLATPAK_APP_ID}.png",
        f"/app/share/icons/hicolor/64x64/apps/{LEGACY_FLATPAK_APP_ID}.png",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def get_icon_path():
    # Backwards-compatible alias for locating the application icon.
    return find_app_icon()


def get_default_icon_for_folder(folder_name):
    # Choose an appropriate default emoji icon for a folder name.
    name = (folder_name or "").strip().lower()
    if name == "general":
        return "📥"
    if name == "complete":
        return "✅"
    for keywords, icon in (
        (("work", "office", "job", "project", "client"), "💼"),
        (("home", "house", "chore", "family"), "🏠"),
        (("shop", "grocer", "buy", "errand"), "🛒"),
        (("study", "school", "learn", "read", "book", "course"), "📚"),
        (("finance", "bill", "tax", "money", "budget"), "💰"),
        (("health", "fitness", "gym", "medical", "doctor"), "❤️"),
        (("idea", "brainstorm", "note"), "💡"),
        (("dev", "code", "bug", "fix", "tech"), "🛠️"),
    ):
        if any(k in name for k in keywords):
            return icon
    return "📁"


def _stat_signature(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load_local_config():
    # Load local JSON UI/database settings, returning an empty dict on failure.
    cfg_path = get_local_config_path()
    sig = _stat_signature(cfg_path)
    if sig is None:
        _LOCAL_CONFIG_CACHE.pop(cfg_path, None)
        return {}
    cached = _LOCAL_CONFIG_CACHE.get(cfg_path)
    if cached is not None and cached[0] == sig:
        return dict(cached[1])
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            parsed = dict(data) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
    _LOCAL_CONFIG_CACHE[cfg_path] = (sig, dict(parsed))
    return parsed


def save_local_config(**updates):
    # Merge updates into the local JSON settings file atomically via a temp file.
    cfg_path = get_local_config_path()
    cfg = load_local_config()
    cfg.update(updates)
    tmp_path = None
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=os.path.dirname(cfg_path), prefix="settings_", suffix=".tmp", delete=False
        ) as tmp:
            json.dump(cfg, tmp, indent=2)
            tmp_path = tmp.name
        os.replace(tmp_path, cfg_path)
        sig = _stat_signature(cfg_path)
        if sig is not None:
            _LOCAL_CONFIG_CACHE[cfg_path] = (sig, dict(cfg))
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def parse_window_geometry(geometry_str):
    # Parse a Tk WxH+X+Y geometry string into (width, height, x, y), or None if invalid.
    if not isinstance(geometry_str, str):
        return None
    m = GEOMETRY_RE.match(geometry_str.strip())
    if not m:
        return None
    try:
        w = int(m.group(1))
        h = int(m.group(2))
        x = int(m.group(3))
        y = int(m.group(4))
    except ValueError:
        return None
    if w <= 0 or h <= 0:
        return None
    return (w, h, x, y)


def is_geometry_on_screen(win, geometry_str, min_width=1, min_height=1, margin=50):
    # Verify a saved Tk geometry string fits within the current virtual screen bounds.
    parsed = parse_window_geometry(geometry_str)
    if parsed is None:
        return False
    w, h, x, y = parsed
    if w < int(min_width) or h < int(min_height):
        return False
    try:
        win.update_idletasks()
        vx = int(win.winfo_vrootx())
        vy = int(win.winfo_vrooty())
        vw = int(win.winfo_vrootwidth())
        vh = int(win.winfo_vrootheight())
    except tk.TclError:
        return False
    if vw <= 0 or vh <= 0:
        return False
    max_x = vx + vw - margin
    max_y = vy + vh - margin
    min_x = vx - w + margin
    min_y = vy - h + margin
    return (min_x <= x <= max_x) and (min_y <= y <= max_y)


def normalize_db_path(path_str):
    # Resolve a database path string, defaulting to get_default_db_path() and adding .db if needed.
    raw = (path_str or "").strip()
    if not raw:
        return get_default_db_path()
    expanded = os.path.abspath(os.path.expanduser(raw))
    if not os.path.splitext(expanded)[1]:
        expanded += ".db"
    return expanded


def get_database_display_name(db_path):
    # Return the basename of a database path for display in UI labels.
    if not db_path:
        return DEFAULT_DB_FILENAME
    return os.path.basename(db_path) or DEFAULT_DB_FILENAME


def validate_folder_name(name):
    # Normalize and validate a custom folder name, raising ValueError if invalid.
    cleaned = re.sub(r"\s+", " ", (name or "").strip())
    if not cleaned:
        raise ValueError("Folder name cannot be empty.")
    if len(cleaned) > MAX_FOLDER_NAME_LEN:
        raise ValueError(f"Folder name must be {MAX_FOLDER_NAME_LEN} characters or fewer.")
    if any(ch in cleaned for ch in ("/", "\\", "\x00")) or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Folder name contains invalid characters.")
    if cleaned.lower() == "all":
        raise ValueError("'All' is reserved for viewing all tasks.")
    return cleaned


def parse_display_or_iso_date(date_str):
    # Parse a date string in DD-MM-YYYY, DD/MM/YYYY, or YYYY-MM-DD format into a date object.
    raw = (date_str or "").strip()
    for fmt in (DATE_FORMAT, "%d/%m/%Y", ISO_DATE_FORMAT):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Invalid date '{date_str}'. Expected DD-MM-YYYY.")


def normalize_date_str(date_str):
    # Normalize any accepted date format into canonical DD-MM-YYYY text.
    return parse_display_or_iso_date(date_str).strftime(DATE_FORMAT)


def sanitize_csv_cell(value):
    # Guard string CSV cells against spreadsheet formula injection (=, +, -, @, tab, CR).
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def format_bytes_human(num_bytes):
    # Format a byte count into human-readable B, KB, or MB units.
    size = max(0, int(num_bytes or 0))
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def format_bytes_large(num_bytes):
    # Format larger byte counts (RAM / disk) into MB, GB, or TB units.
    if num_bytes is None:
        return "Unavailable"
    size = max(0, int(num_bytes))
    gib = 1024 ** 3
    tib = 1024 ** 4
    mib = 1024 ** 2
    if size < gib:
        return f"{size / mib:.1f} MiB"
    if size < tib:
        return f"{size / gib:.2f} GiB"
    return f"{size / tib:.2f} TiB"


def get_system_components_status():
    # Check availability of system components referenced by the codebase.
    components = [
        ("xdg-open", "External file / browser opener", "xdg-utils"),
        ("gio", "GNOME/GIO file opener fallback", "glib2 / libglib2.0-bin"),
        ("lp", "CUPS direct print command", "cups-client"),
        ("lpr", "Line printer command", "cups-client"),
        ("flatpak", "Flatpak runtime", "flatpak"),
    ]
    items = []
    for cmd, desc, pkg_hint in components:
        found = shutil.which(cmd)
        items.append({
            "command": cmd,
            "description": desc,
            "package_hint": pkg_hint,
            "installed": bool(found),
            "path": found or "",
        })
    return items


def get_optional_print_dependencies_status():
    # Check optional PDF engines and document converters used by print_engine.py.
    deps = [
        ("weasyprint", "HTML-to-PDF renderer (primary)", "python3-weasyprint / pip"),
        ("wkhtmltopdf", "HTML-to-PDF renderer (fallback)", "wkhtmltopdf"),
        ("google-chrome", "Headless Chrome PDF fallback", "google-chrome"),
        ("chromium", "Headless Chromium PDF fallback", "chromium"),
        ("chromium-browser", "Headless Chromium PDF fallback", "chromium-browser"),
        ("pandoc", "Document converter (requires PDF engine)", "pandoc"),
    ]
    items = []
    for cmd, desc, pkg_hint in deps:
        found = shutil.which(cmd)
        items.append({
            "command": cmd,
            "description": desc,
            "package_hint": pkg_hint,
            "installed": bool(found),
            "path": found or "",
        })
    return items


def get_linux_install_guide(missing_commands=None):
    # Build distro install commands only for missing components (or all if empty).
    missing = set(missing_commands or [])
    check_all = len(missing) == 0

    apt_pkgs, dnf_pkgs, pac_pkgs, zyp_pkgs, apk_pkgs = [], [], [], [], []
    pip_pkgs = []

    def _add(cmd_match, apt, dnf, pac, zyp, apk, pip=None):
        if check_all or (cmd_match & missing):
            for lst, pkg in (
                (apt_pkgs, apt),
                (dnf_pkgs, dnf),
                (pac_pkgs, pac),
                (zyp_pkgs, zyp),
                (apk_pkgs, apk),
            ):
                if pkg and pkg not in lst:
                    lst.append(pkg)
            if pip and pip not in pip_pkgs:
                pip_pkgs.append(pip)

    _add({"xdg-open"}, "xdg-utils", "xdg-utils", "xdg-utils", "xdg-utils", "xdg-utils")
    _add({"gio"}, "libglib2.0-bin", "glib2", "glib2", "glib2-tools", "glib")
    _add({"lp", "lpr"}, "cups-client", "cups-client", "cups", "cups-client", "cups-client")
    _add({"flatpak"}, "flatpak", "flatpak", "flatpak", "flatpak", "flatpak")

    # Optional print/PDF dependencies from get_optional_print_dependencies_status().
    _add({"weasyprint"}, "python3-weasyprint", "python3-weasyprint", "python-weasyprint", "python3-WeasyPrint", None, pip="weasyprint")
    _add({"wkhtmltopdf"}, "wkhtmltopdf", "wkhtmltopdf", "wkhtmltopdf", "wkhtmltopdf", None)
    _add({"pandoc"}, "pandoc", "pandoc", "pandoc", "pandoc", "pandoc")
    _add({"chromium", "chromium-browser"}, "chromium", "chromium", "chromium", "chromium", "chromium")
    _add({"google-chrome"}, None, None, None, None, None)

    lines = []
    if apt_pkgs:
        lines.append(f"Debian / Ubuntu / Linux Mint (apt):\n  sudo apt update && sudo apt install -y {' '.join(apt_pkgs)}")
    if dnf_pkgs:
        lines.append(f"Fedora / RHEL / Rocky / Alma (dnf):\n  sudo dnf install -y {' '.join(dnf_pkgs)}")
    if pac_pkgs:
        lines.append(f"Arch / Manjaro / EndeavourOS (pacman):\n  sudo pacman -S --needed {' '.join(pac_pkgs)}")
    if zyp_pkgs:
        lines.append(f"openSUSE (zypper):\n  sudo zypper install -y {' '.join(zyp_pkgs)}")
    if apk_pkgs:
        lines.append(f"Alpine Linux (apk):\n  sudo apk add {' '.join(apk_pkgs)}")
    if pip_pkgs:
        lines.append(f"Python packages (pip / virtualenv):\n  pip install {' '.join(pip_pkgs)}")
    if check_all or ("google-chrome" in missing):
        lines.append("Google Chrome:\n  Install from https://www.google.com/chrome/ (or use chromium / weasyprint / wkhtmltopdf).")
    return "\n\n".join(lines)


def get_system_info_summary(db_path=None):
    # Collect CPU, RAM (from /proc/meminfo when present), and disk usage without guessing.
    cpu_model = ""
    cpu_cores = os.cpu_count() or 0
    if os.path.isfile("/proc/cpuinfo"):
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.lower().startswith(("model name", "hardware")):
                        parts = line.split(":", 1)
                        if len(parts) == 2 and parts[1].strip():
                            cpu_model = parts[1].strip()
                            break
        except OSError:
            pass
    if not cpu_model:
        proc = (platform.processor() or "").strip()
        cpu_model = proc or "Unavailable"

    ram_total = None
    ram_avail = None
    if os.path.isfile("/proc/meminfo"):
        mem = {}
        try:
            with open("/proc/meminfo", "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if ":" not in line:
                        continue
                    key, rest = line.split(":", 1)
                    tokens = rest.strip().split()
                    if tokens and tokens[0].isdigit():
                        mem[key.strip()] = int(tokens[0]) * 1024
            ram_total = mem.get("MemTotal")
            ram_avail = mem.get("MemAvailable")
        except OSError:
            pass

    disk_path = os.path.dirname(os.path.abspath(db_path)) if db_path else get_data_dir()
    disk_total = disk_used = disk_free = None
    try:
        usage = shutil.disk_usage(disk_path)
        disk_total = usage.total
        disk_used = usage.used
        disk_free = usage.free
    except OSError:
        pass

    components = get_system_components_status()
    missing_commands = [c["command"] for c in components if not c["installed"]]

    return {
        "os": sys.platform,
        "cpu_model": cpu_model,
        "cpu_cores": cpu_cores,
        "ram_total": ram_total,
        "ram_avail": ram_avail,
        "disk_path": disk_path,
        "disk_total": disk_total,
        "disk_used": disk_used,
        "disk_free": disk_free,
        "components": components,
        "missing_commands": missing_commands,
    }


def open_file_externally(file_path):
    # Open a file path with the operating system's default external viewer.
    abs_path = os.path.abspath(file_path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"File not found: {abs_path}")
    if sys.platform.startswith("linux"):
        opener = shutil.which("xdg-open")
        if not opener:
            raise RuntimeError("No default application opener (xdg-open) is available.")
        subprocess.Popen([opener, abs_path], start_new_session=True, close_fds=True)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", abs_path], start_new_session=True, close_fds=True)
    elif os.name == "nt":
        os.startfile(abs_path)  # type: ignore[attr-defined]
    else:
        raise RuntimeError(f"Unsupported platform for external file opening: {sys.platform}")


def center_window_on_parent(win, parent):
    # Center a Toplevel dialog over its parent window (or the screen), clamped to screen bounds.
    win.update_idletasks()
    w = max(win.winfo_reqwidth(), win.winfo_width(), 240)
    h = max(win.winfo_reqheight(), win.winfo_height(), 120)
    screen_w = win.winfo_screenwidth()
    screen_h = win.winfo_screenheight()
    try:
        if parent is not None and parent.winfo_exists() and parent.winfo_viewable():
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = max(parent.winfo_width(), parent.winfo_reqwidth())
            ph = max(parent.winfo_height(), parent.winfo_reqheight())
            x = px + (pw - w) // 2
            y = py + (ph - h) // 2
        else:
            x = (screen_w - w) // 2
            y = (screen_h - h) // 2
    except tk.TclError:
        x = (screen_w - w) // 2
        y = (screen_h - h) // 2
    x = max(12, min(x, max(12, screen_w - w - 12)))
    y = max(12, min(y, max(12, screen_h - h - 24)))
    win.geometry(f"{w}x{h}+{x}+{y}")


def make_modal(win, parent):
    # Configure a Toplevel as a centered, transient modal dialog with input grab.
    was_viewable = False
    try:
        was_viewable = bool(win.winfo_viewable())
    except tk.TclError:
        pass

    if not was_viewable:
        try:
            win.withdraw()
        except tk.TclError:
            pass

    try:
        if parent is not None and parent.winfo_exists():
            anchor = parent.winfo_toplevel()
            current_transient = ""
            try:
                current_transient = str(win.wm_transient())
            except tk.TclError:
                current_transient = ""
            if current_transient != str(anchor):
                win.transient(anchor)
    except tk.TclError:
        pass

    center_window_on_parent(win, parent)

    def _finish_grab():
        try:
            if not win.winfo_exists():
                return
            try:
                focused = win.focus_get()
            except (tk.TclError, KeyError):
                # Focus is on a transient internal Tk dialog (e.g. __tk_filedialog).
                win.after(25, _finish_grab)
                return
            if win.grab_current() is not win:
                win.grab_set()
            if focused is None or str(focused.winfo_toplevel()) != str(win):
                win.focus_force()
        except tk.TclError:
            pass

    try:
        if not was_viewable:
            win.deiconify()
            win.after_idle(_finish_grab)
        else:
            _finish_grab()
    except tk.TclError:
        pass