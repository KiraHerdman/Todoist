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

from datetime import datetime
from functools import lru_cache
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk

# Application identity and default window layout constants.
APP_NAME = "The Todoist"
APP_VERSION = "v2.5.0"
APP_TITLE_FULL = f"{APP_NAME} {APP_VERSION}"
DEFAULT_GEOMETRY = "1420x660+100+50"

# Supported view modes.
VIEW_TREE = "tree"
VIEW_KANBAN = "kanban"
VIEW_AGENDA = "agenda"
VALID_VIEW_MODES = (VIEW_TREE, VIEW_KANBAN, VIEW_AGENDA)

# Shared typography definitions for dialogs and editors.
DIALOG_FONT = ("Arial", 9)
DIALOG_BOLD_FONT = ("Arial", 9, "bold")
DIALOG_HEADING_FONT = ("Arial", 11, "bold")
SMALL_FONT = ("Arial", 8)
MONO_FONT = ("Courier New", 10)

# Input validation limits and attachment constraints.
DATE_FORMAT = "%d-%m-%Y"
MAX_DESCRIPTION_LEN = 150
MAX_MORE_INFO_LEN = 5000
MAX_FOLDER_NAME_LEN = 50

MAX_ATTACHMENTS_PER_TASK = 3
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024

# Regular expressions used to highlight Markdown syntax in task notes.
MD_HEADING_RE = re.compile(r"^(#{1,3})(\s+)(.*)$")
MD_BULLET_RE = re.compile(r"^(\s*[-*+]\s+)(.*)$")
MD_QUOTE_RE = re.compile(r"^(>\s*)(.*)$")
MD_INLINE_RE = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)")

# Default folder icon choices and fallback system viewers by file extension.
FOLDER_ICON_CHOICES = [
    "📁", "📂", "✅", "📌", "⭐", "🔥", "💼", "🏠",
    "🛒", "📚", "🎯", "🗓️", "💡", "🛠️", "📝", "🔔",
]
DEFAULT_FOLDER_ICON = "📂"

FALLBACK_APPS_BY_EXT = {
    ".pdf": ["evince", "okular", "zathura", "xpdf", "libreoffice", "soffice", "google-chrome", "firefox"],
    ".png": ["eog", "gwenview", "feh", "imv", "ristretto", "gimp"],
    ".jpg": ["eog", "gwenview", "feh", "imv", "ristretto", "gimp"],
    ".jpeg": ["eog", "gwenview", "feh", "imv", "ristretto", "gimp"],
    ".gif": ["eog", "gwenview", "feh", "imv", "firefox"],
    ".webp": ["eog", "gwenview", "feh", "imv", "firefox", "google-chrome"],
    ".txt": ["gedit", "mousepad", "xed", "kate", "nano", "vim", "code"],
    ".md": ["gedit", "mousepad", "xed", "kate", "code"],
    ".csv": ["libreoffice", "soffice", "gnumeric", "gedit", "mousepad"],
    ".doc": ["libreoffice", "soffice"],
    ".docx": ["libreoffice", "soffice"],
    ".xls": ["libreoffice", "soffice", "gnumeric"],
    ".xlsx": ["libreoffice", "soffice", "gnumeric"],
    ".ppt": ["libreoffice", "soffice"],
    ".pptx": ["libreoffice", "soffice"],
    ".mp3": ["vlc", "mpv", "rhythmbox", "totem"],
    ".mp4": ["vlc", "mpv", "totem"],
    ".mkv": ["vlc", "mpv", "totem"],
    ".zip": ["file-roller", "engrampa", "ark", "unzip"],
}


@lru_cache(maxsize=256)
def _which_cached(cmd):
    # Cache executable lookups to avoid repeated PATH scans.
    return shutil.which(cmd)


@lru_cache(maxsize=1)
def is_flatpak():
    # Detect whether the app is running inside a Flatpak sandbox.
    if not sys.platform.startswith("linux"):
        return False
    return os.path.isfile("/.flatpak-info") or bool(os.environ.get("FLATPAK_ID"))


@lru_cache(maxsize=1)
def is_linux_mint_cinnamon():
    # Detect Linux Mint running the Cinnamon desktop environment.
    if not sys.platform.startswith("linux"):
        return False
    desktop_vals = " ".join(
        part.strip().lower()
        for env_key in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "XDG_SESSION_DESKTOP")
        for part in (os.environ.get(env_key) or "").replace(":", " ").split()
    )
    if "cinnamon" in desktop_vals:
        return True
    try:
        if os.path.isfile("/etc/linuxmint/info"):
            with open("/etc/linuxmint/info", "r", encoding="utf-8", errors="replace") as f:
                if "cinnamon" in f.read().lower() and _which_cached("cinnamon"):
                    return True
    except OSError:
        pass
    return False


def format_file_size(num_bytes):
    # Format byte counts as human-readable B, KB, or MB strings.
    size = float(max(0, num_bytes or 0))
    for unit in ("B", "KB", "MB"):
        if size < 1024.0 or unit == "MB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


@lru_cache(maxsize=64)
def _windows_handler(ext):
    # Query the Windows registry for the open command registered for an extension.
    if not ext or not sys.platform.startswith("win"):
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as ext_key:
            prog_id, _ = winreg.QueryValueEx(ext_key, "")
        if prog_id:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{prog_id}\\shell\\open\\command") as cmd_key:
                raw_cmd, _ = winreg.QueryValueEx(cmd_key, "")
            if raw_cmd and raw_cmd.strip():
                return f"Installed ({prog_id})", f"Command: {raw_cmd.strip()}"
    except OSError:
        pass
    return None


@lru_cache(maxsize=64)
def _linux_handler(mime_type, found_tools):
    # Resolve the default desktop handler or opener on Linux.
    if is_flatpak():
        if _which_cached("xdg-open") or _which_cached("gio"):
            return "Portal opener", "Handled by desktop portal (host app detection unavailable in Flatpak)."
        return None
    if mime_type and _which_cached("xdg-mime"):
        try:
            proc = subprocess.run(["xdg-mime", "query", "default", mime_type], capture_output=True, text=True, timeout=2)
            desktop_entry = (proc.stdout or "").strip()
            if proc.returncode == 0 and desktop_entry:
                extra = f"\nDetected tools: {', '.join(found_tools)}" if found_tools else ""
                return f"Installed ({desktop_entry})", f"Default Desktop Handler: {desktop_entry}{extra}"
        except Exception:
            pass
    if mime_type and (_which_cached("xdg-open") or _which_cached("gio")):
        return "System opener available", "System opener (xdg-open/gio) is installed."
    return None


@lru_cache(maxsize=128)
def _check_ext_and_mime(ext, mime_type, filename_label):
    # Check platform associations and known fallback viewers for a file type.
    meta = f"Extension: {ext or 'none'} | MIME: {mime_type or 'unknown'}"
    platform_hit = _windows_handler(ext)
    if platform_hit:
        return {"installed": True, "summary": platform_hit[0], "detail": f"{meta}\n{platform_hit[1]}"}

    found_tools = () if is_flatpak() else tuple(exe for exe in FALLBACK_APPS_BY_EXT.get(ext, ()) if _which_cached(exe))
    if not sys.platform.startswith("win"):
        linux_hit = _linux_handler(mime_type, found_tools)
        if linux_hit:
            return {"installed": True, "summary": linux_hit[0], "detail": f"{meta}\n{linux_hit[1]}"}

    if found_tools:
        return {"installed": True, "summary": f"Installed ({found_tools[0]})", "detail": f"{meta}\nDetected tools: {', '.join(found_tools)}"}

    return {"installed": False, "summary": "No program found", "detail": f"{meta}\nNo associated program or viewer found for '{ext or filename_label}'."}


def check_program_for_file(filename):
    # Inspect extension and MIME type to report viewer availability.
    ext = os.path.splitext(filename or "")[1].lower()
    mime_type, _ = mimetypes.guess_type(filename or "")
    return _check_ext_and_mime(ext, mime_type, filename or "")


def open_file_with_system_program(file_path):
    # Launch a file using the operating system's default handler.
    if sys.platform.startswith("win"):
        os.startfile(file_path)
    else:
        opener = _which_cached("xdg-open") or _which_cached("gio")
        if not opener:
            raise RuntimeError("No system file opener ('xdg-open' or 'gio') found.")
        subprocess.Popen([opener, file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_data_dir():
    # Return the per-user application data directory.
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "todoist")
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(xdg_data, "todoist")


def get_default_db_path():
    # Return the default SQLite database path.
    return os.path.join(get_data_dir(), "todo.db")


def get_local_config_path():
    # Return the path to the local JSON configuration file.
    return os.path.join(get_data_dir(), "app_config.json")


_GEOMETRY_RE = re.compile(r"^\d+x\d+[+-]\d+[+-]\d+$")


def is_valid_geometry(geom_str):
    # Validate a Tk geometry string such as '1420x660+100+50'.
    return bool(geom_str and isinstance(geom_str, str) and _GEOMETRY_RE.match(geom_str.strip()))


def load_local_config():
    # Load local settings with safe defaults on missing or corrupt files.
    default_cfg = {"db_path": get_default_db_path(), "window_geometry": DEFAULT_GEOMETRY, "first_boot_completed": False}
    cfg_path = get_local_config_path()
    if not os.path.isfile(cfg_path):
        return default_cfg
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return default_cfg
        db_path = data.get("db_path")
        geom = data.get("window_geometry")
        return {
            "db_path": os.path.abspath(db_path) if isinstance(db_path, str) and db_path else default_cfg["db_path"],
            "window_geometry": geom.strip() if is_valid_geometry(geom) else DEFAULT_GEOMETRY,
            "first_boot_completed": bool(data.get("first_boot_completed", False)),
        }
    except Exception:
        return default_cfg


def save_local_config(db_path=None, window_geometry=None, first_boot_completed=None):
    # Atomically write updated local configuration values to disk.
    os.makedirs(get_data_dir(), exist_ok=True)
    cfg = load_local_config()
    if db_path:
        cfg["db_path"] = os.path.abspath(db_path)
    if is_valid_geometry(window_geometry):
        cfg["window_geometry"] = window_geometry.strip()
    if first_boot_completed is not None:
        cfg["first_boot_completed"] = bool(first_boot_completed)

    cfg_path = get_local_config_path()
    tmp_path = f"{cfg_path}.tmp.{os.getpid()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp_path, cfg_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def find_app_icon():
    # Search module, bundle, Flatpak, and working directories for the app icon.
    candidates = []
    if "__file__" in globals():
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "todoist.png"))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "todoist.png"))
    app_id = os.environ.get("FLATPAK_ID")
    if app_id:
        for data_dir in (os.environ.get("XDG_DATA_DIRS") or "/app/share").split(":"):
            data_dir = data_dir.strip()
            if data_dir:
                candidates.append(os.path.join(data_dir, "icons", "hicolor", "256x256", "apps", f"{app_id}.png"))
    candidates.append(os.path.join(os.getcwd(), "todoist.png"))
    return next((p for p in candidates if os.path.isfile(p)), None)


def get_documents_dir():
    # Resolve the user's Documents directory with fallback to home.
    xdg_docs = (os.environ.get("XDG_DOCUMENTS_DIR") or "").strip()
    if xdg_docs:
        expanded = os.path.expandvars(os.path.expanduser(xdg_docs))
        if os.path.isdir(expanded):
            return expanded
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return docs if os.path.isdir(docs) else os.path.expanduser("~")


def get_default_icon_for_folder(folder_name):
    # Return the built-in icon for system folders or the default folder icon.
    if folder_name == "General":
        return "📁"
    if folder_name == "Complete":
        return "✅"
    return DEFAULT_FOLDER_ICON


def parse_display_or_iso_date(date_str):
    # Parse either DD-MM-YYYY or ISO YYYY-MM-DD into a date object.
    if not date_str:
        raise ValueError("Empty date")
    cleaned = date_str.strip()
    for fmt in (DATE_FORMAT, "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Invalid date format: {date_str}")


def normalize_date_str(date_str):
    # Normalize a date string to the display format DD-MM-YYYY.
    return parse_display_or_iso_date(date_str).strftime(DATE_FORMAT)


def validate_folder_name(raw_name):
    # Validate and normalize a user-supplied folder name.
    name = (raw_name or "").strip()
    if not name:
        return None, "Folder name cannot be empty."
    if len(name) > MAX_FOLDER_NAME_LEN:
        return None, f"Folder name must be {MAX_FOLDER_NAME_LEN} characters or fewer."
    if name.lower() == "all":
        return None, "'All' is reserved for viewing all folders."
    if name.lower() in ("general", "complete"):
        return name.capitalize(), None
    return name, None


def center_window(win, parent):
    # Center a toplevel window over its parent or screen.
    try:
        win.update_idletasks()
        if parent is not None and parent.winfo_exists():
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        else:
            px, py = 0, 0
            pw, ph = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, px + (pw // 2) - (win.winfo_width() // 2))
        y = max(0, py + (ph // 2) - (win.winfo_height() // 2))
        win.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass


def make_modal(win, parent):
    # Apply theming, center, make transient, and grab input for a dialog.
    from theme import apply_theme_to_widget

    apply_theme_to_widget(win)
    if parent is not None:
        try:
            if parent.winfo_exists():
                win.transient(parent)
        except tk.TclError:
            pass
    center_window(win, parent)
    try:
        win.deiconify()
        win.wait_visibility()
        win.grab_set()
    except tk.TclError:
        try:
            win.after_idle(lambda: _safe_grab(win))
        except tk.TclError:
            pass


def _safe_grab(win):
    # Retry grab_set once the window is viewable.
    try:
        if win.winfo_exists() and win.winfo_viewable():
            win.grab_set()
    except tk.TclError:
        pass


def configure_note_markdown_tags(text_widget, theme):
    # Configure text tags for Markdown rendering inside task notes.
    family = DIALOG_FONT[0]
    size = DIALOG_FONT[1] if len(DIALOG_FONT) > 1 else 9
    text_widget.tag_configure("md_h1", font=(family, size + 4, "bold"), spacing3=3)
    text_widget.tag_configure("md_h2", font=(family, size + 2, "bold"), spacing1=4, spacing3=2)
    text_widget.tag_configure("md_h3", font=(family, size + 1, "bold"), spacing1=3, spacing3=2)
    text_widget.tag_configure("md_bold", font=(family, size, "bold"))
    text_widget.tag_configure("md_italic", font=(family, size, "italic"))
    text_widget.tag_configure("md_code", font=MONO_FONT, background=theme["code_bg"])
    text_widget.tag_configure("md_quote", foreground=theme["disabled_fg"], lmargin1=14, lmargin2=14)
    text_widget.tag_configure("md_marker", foreground=theme["disabled_fg"])


def apply_note_markdown_tags(text_widget, raw_text):
    # Apply heading, quote, bullet, and inline Markdown tags to a text widget.
    tags = ("md_h1", "md_h2", "md_h3", "md_bold", "md_italic", "md_code", "md_quote", "md_marker")
    for tag in tags:
        text_widget.tag_remove(tag, "1.0", tk.END)

    for line_no, line in enumerate((raw_text or "").splitlines(), start=1):
        h = MD_HEADING_RE.match(line)
        if h:
            tag = {1: "md_h1", 2: "md_h2", 3: "md_h3"}[len(h.group(1))]
            text_widget.tag_add("md_marker", f"{line_no}.0", f"{line_no}.{len(h.group(1))}")
            text_widget.tag_add(tag, f"{line_no}.{len(h.group(1)) + len(h.group(2))}", f"{line_no}.end")
            continue

        q = MD_QUOTE_RE.match(line)
        if q:
            text_widget.tag_add("md_marker", f"{line_no}.0", f"{line_no}.{len(q.group(1))}")
            text_widget.tag_add("md_quote", f"{line_no}.{len(q.group(1))}", f"{line_no}.end")

        b = MD_BULLET_RE.match(line)
        if b:
            text_widget.tag_add("md_marker", f"{line_no}.0", f"{line_no}.{len(b.group(1))}")

        for m in MD_INLINE_RE.finditer(line):
            tok = m.group(0)
            start_col, end_col = m.start(), m.end()
            marker_len = 2 if tok.startswith("**") else 1
            body_tag = "md_code" if tok.startswith("`") else ("md_bold" if tok.startswith("**") else "md_italic")
            text_widget.tag_add("md_marker", f"{line_no}.{start_col}", f"{line_no}.{start_col + marker_len}")
            text_widget.tag_add(body_tag, f"{line_no}.{start_col + marker_len}", f"{line_no}.{end_col - marker_len}")
            text_widget.tag_add("md_marker", f"{line_no}.{end_col - marker_len}", f"{line_no}.{end_col}")


def show_sized_message(parent, title, message, kind="warning"):
    # Display a scrollable, copyable warning or error dialog.
    from theme import get_theme_palette

    root_ref = parent if parent is not None else tk._default_root
    cinnamon = is_linux_mint_cinnamon()
    theme = get_theme_palette(root_ref)
    win = tk.Toplevel(root_ref)
    win.title(title)
    win.resizable(True, True)
    win.minsize(460, 180)

    frame = ttk.Frame(win, padding=14)
    frame.pack(fill=tk.BOTH, expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(2, weight=1)

    header_row = ttk.Frame(frame)
    header_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))

    badge_text = "ERROR" if kind == "error" else "WARNING"
    badge_fg = theme["error_fg"] if kind == "error" else theme["warning_fg"]
    badge_kwargs = {} if cinnamon else {"bg": theme["dialog_bg"]}
    label_kwargs = {} if cinnamon else {"fg": theme["dialog_fg"], "bg": theme["dialog_bg"]}

    tk.Label(header_row, text=badge_text, font=DIALOG_BOLD_FONT, fg=badge_fg, **badge_kwargs).pack(side=tk.LEFT, padx=(0, 8))
    tk.Label(header_row, text=title, font=DIALOG_BOLD_FONT, **label_kwargs).pack(side=tk.LEFT)

    ttk.Separator(frame, orient=tk.HORIZONTAL).grid(row=1, column=0, sticky="ew", pady=(0, 8))

    text_container = ttk.Frame(frame)
    text_container.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
    text_container.columnconfigure(0, weight=1)
    text_container.rowconfigure(0, weight=1)

    msg_text = tk.Text(
        text_container,
        font=MONO_FONT if "Traceback" in (message or "") else DIALOG_FONT,
        wrap=tk.NONE if "Traceback" in (message or "") else tk.WORD,
        height=min(18, max(4, len((message or "").splitlines()) + 1)),
        width=76,
        relief=tk.SOLID,
        borderwidth=1,
        padx=8,
        pady=6,
    )
    msg_text.insert("1.0", message or "")
    msg_text.configure(state=tk.DISABLED)

    v_scroll = ttk.Scrollbar(text_container, orient=tk.VERTICAL, command=msg_text.yview)
    h_scroll = ttk.Scrollbar(text_container, orient=tk.HORIZONTAL, command=msg_text.xview)
    msg_text.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
    msg_text.grid(row=0, column=0, sticky="nsew")
    v_scroll.grid(row=0, column=1, sticky="ns")
    h_scroll.grid(row=1, column=0, sticky="ew")

    def copy_to_clipboard():
        # Copy the dialog message text to the system clipboard.
        try:
            win.clipboard_clear()
            win.clipboard_append(message or "")
        except tk.TclError:
            pass

    btn_row = ttk.Frame(frame)
    btn_row.grid(row=3, column=0, sticky="e")
    ttk.Button(btn_row, text="Copy", command=copy_to_clipboard, width=10).pack(side=tk.LEFT, padx=(0, 8))
    ttk.Button(btn_row, text="OK", command=win.destroy, width=10).pack(side=tk.LEFT)

    msg_text.bind("<Control-c>", lambda _e: (copy_to_clipboard(), "break")[1])
    msg_text.bind("<Control-a>", lambda _e: (msg_text.tag_add(tk.SEL, "1.0", tk.END), "break")[1])
    win.bind("<Escape>", lambda _e: win.destroy())
    if root_ref is not None:
        make_modal(win, root_ref)
    win.wait_window()


def install_messagebox_font_overrides():
    # Route warning and error messageboxes through show_sized_message.
    messagebox.showwarning = lambda title=None, message=None, **opts: (
        show_sized_message(opts.get("parent"), title or "Warning", message or "", kind="warning") or "ok"
    )
    messagebox.showerror = lambda title=None, message=None, **opts: (
        show_sized_message(opts.get("parent"), title or "Error", message or "", kind="error") or "ok"
    )