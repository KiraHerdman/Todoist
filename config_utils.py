# The Todoist - Configuration, dates, formatting, theming, and OS file helpers
# Copyright (C) 2026 Kira Herdman
# SPDX-License-Identifier: GPL-3.0-or-later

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

APP_NAME = "The Todoist"
APP_VERSION = "v1.2.2"
APP_TITLE_FULL = f"{APP_NAME} {APP_VERSION}"
DEFAULT_GEOMETRY = "1420x660+100+50"

DIALOG_FONT = ("Arial", 9)
DIALOG_BOLD_FONT = ("Arial", 9, "bold")
DIALOG_HEADING_FONT = ("Arial", 11, "bold")
SMALL_FONT = ("Arial", 8)
MONO_FONT = ("Courier New", 10)

LIGHT_THEME = {
    "is_dark": False,
    "tree_fg": "#111111",
    "tree_bg": "#ffffff",
    "tree_selected_bg": "#005a9e",
    "tree_selected_fg": "#ffffff",
    "tree_overdue_fg": "#c62828",
    "tree_due_soon_fg": "#ef6c00",
    "dialog_bg": "#ffffff",
    "dialog_fg": "#111111",
    "input_bg": "#ffffff",
    "input_fg": "#111111",
    "disabled_bg": "#f2f2f2",
    "disabled_fg": "#555555",
    "button_bg": "#f5f5f5",
    "button_active_bg": "#e6e6e6",
    "select_bg": "#cce4ff",
    "tooltip_bg": "#fffde7",
    "tooltip_fg": "#111111",
    "success_fg": "#1b5e20",
    "error_fg": "#c62828",
    "warning_fg": "#e65100",
}

DARK_THEME = {
    "is_dark": True,
    "tree_fg": "#e6edf3",
    "tree_bg": "#161b22",
    "tree_selected_bg": "#1f6feb",
    "tree_selected_fg": "#ffffff",
    "tree_overdue_fg": "#ff7b72",
    "tree_due_soon_fg": "#ffa657",
    "dialog_bg": "#0d1117",
    "dialog_fg": "#e6edf3",
    "input_bg": "#161b22",
    "input_fg": "#e6edf3",
    "disabled_bg": "#21262d",
    "disabled_fg": "#8b949e",
    "button_bg": "#21262d",
    "button_active_bg": "#30363d",
    "select_bg": "#1f6feb",
    "tooltip_bg": "#2b2a1e",
    "tooltip_fg": "#f0e68c",
    "success_fg": "#3fb950",
    "error_fg": "#f85149",
    "warning_fg": "#d29922",
}

DATE_FORMAT = "%d-%m-%Y"
MAX_DESCRIPTION_LEN = 150
MAX_MORE_INFO_LEN = 5000
MAX_FOLDER_NAME_LEN = 50

MAX_ATTACHMENTS_PER_TASK = 3
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024  # 2 MB

A4_CHAR_WIDTH = 82
A4_LINES_PER_PAGE = 54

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
    return shutil.which(cmd)


@lru_cache(maxsize=1)
def is_flatpak():
    """Return True when running inside a Flatpak sandbox."""
    if not sys.platform.startswith("linux"):
        return False
    return os.path.isfile("/.flatpak-info") or bool(os.environ.get("FLATPAK_ID"))


@lru_cache(maxsize=1)
def is_linux_mint_cinnamon():
    """Return True when running inside a Linux Mint Cinnamon session."""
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
                info_text = f.read().lower()
            if "cinnamon" in info_text and _which_cached("cinnamon"):
                return True
    except OSError:
        pass
    return False


@lru_cache(maxsize=1)
def get_cinnamon_gtk_theme():
    """Return the active GTK theme name configured in Cinnamon, if available."""
    if not is_linux_mint_cinnamon() or is_flatpak() or not _which_cached("gsettings"):
        return ""
    for schema, key in (
        ("org.cinnamon.desktop.interface", "gtk-theme"),
        ("org.gnome.desktop.interface", "gtk-theme"),
    ):
        try:
            proc = subprocess.run(
                ["gsettings", "get", schema, key],
                capture_output=True,
                text=True,
                timeout=1,
            )
            if proc.returncode == 0:
                val = (proc.stdout or "").strip().strip("'\"")
                if val:
                    return val
        except Exception:
            pass
    return ""


def _detect_portal_dark_mode():
    if not _which_cached("gdbus"):
        return None
    try:
        proc = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.portal.Desktop",
                "--object-path",
                "/org/freedesktop/portal/desktop",
                "--method",
                "org.freedesktop.portal.Settings.Read",
                "org.freedesktop.appearance",
                "color-scheme",
            ],
            capture_output=True,
            text=True,
            timeout=1,
        )
        if proc.returncode == 0:
            out = proc.stdout or ""
            if "uint32 1" in out:
                return True
            if "uint32 0" in out or "uint32 2" in out:
                return False
    except Exception:
        pass
    return None


@lru_cache(maxsize=1)
def _detect_os_dark_mode():
    """Detect OS/session dark mode without querying per-widget background."""
    if sys.platform.startswith("win"):
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(val) == 0
        except OSError:
            pass

    gtk_theme = (os.environ.get("GTK_THEME") or "").lower()
    if "dark" in gtk_theme:
        return True
    if "light" in gtk_theme:
        return False

    if is_linux_mint_cinnamon():
        # Cinnamon UI styling is intentionally kept on LIGHT_THEME.
        return False

    portal_mode = _detect_portal_dark_mode()
    if portal_mode is not None:
        return portal_mode

    if not is_flatpak() and _which_cached("gsettings"):
        for schema in ("org.cinnamon.desktop.interface", "org.gnome.desktop.interface"):
            try:
                proc = subprocess.run(
                    ["gsettings", "get", schema, "color-scheme"],
                    capture_output=True,
                    text=True,
                    timeout=1,
                )
                if proc.returncode == 0:
                    out = (proc.stdout or "").lower()
                    if "dark" in out:
                        return True
                    if "light" in out or "default" in out:
                        return False
            except Exception:
                pass

    return None


def detect_system_dark_mode(widget=None):
    """Detect whether the host OS / desktop environment currently uses dark mode."""
    os_mode = _detect_os_dark_mode()
    if os_mode is not None:
        return os_mode

    if widget is not None:
        try:
            bg = widget.cget("background")
            r, g, b = widget.winfo_rgb(bg)
            luminance = (0.299 * (r / 65535.0)) + (0.587 * (g / 65535.0)) + (0.114 * (b / 65535.0))
            return luminance < 0.35
        except tk.TclError:
            pass

    return False


def get_theme_palette(widget=None):
    if is_linux_mint_cinnamon():
        return LIGHT_THEME
    return DARK_THEME if detect_system_dark_mode(widget) else LIGHT_THEME


def apply_theme_to_widget(widget, palette=None):
    """Apply light or dark palette to ttk styles and classic tk widgets under widget."""
    if widget is None or is_linux_mint_cinnamon():
        return
    theme = palette or get_theme_palette(widget)
    root_win = widget.winfo_toplevel()

    try:
        style = ttk.Style(root_win)
        if theme["is_dark"] and "clam" in style.theme_names():
            try:
                if style.theme_use() != "clam":
                    style.theme_use("clam")
            except tk.TclError:
                pass

        style.configure("TFrame", background=theme["dialog_bg"])
        style.configure("TLabel", background=theme["dialog_bg"], foreground=theme["dialog_fg"], font=DIALOG_FONT)
        style.configure(
            "TRadiobutton", background=theme["dialog_bg"], foreground=theme["dialog_fg"], font=DIALOG_FONT
        )
        style.map(
            "TRadiobutton",
            background=[("active", theme["dialog_bg"]), ("disabled", theme["dialog_bg"])],
            foreground=[("active", theme["dialog_fg"]), ("disabled", theme["disabled_fg"])],
        )
        style.configure(
            "TCheckbutton", background=theme["dialog_bg"], foreground=theme["dialog_fg"], font=DIALOG_FONT
        )
        style.map(
            "TCheckbutton",
            background=[("active", theme["dialog_bg"]), ("disabled", theme["dialog_bg"])],
            foreground=[("active", theme["dialog_fg"]), ("disabled", theme["disabled_fg"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=theme["input_bg"],
            background=theme["input_bg"],
            foreground=theme["input_fg"],
            insertcolor=theme["input_fg"],
            font=DIALOG_FONT,
        )
        style.map(
            "TEntry",
            fieldbackground=[("readonly", theme["dialog_bg"]), ("disabled", theme["disabled_bg"])],
            foreground=[("readonly", theme["input_fg"]), ("disabled", theme["disabled_fg"])],
        )
        style.configure(
            "TCombobox",
            fieldbackground=theme["input_bg"],
            background=theme["dialog_bg"],
            foreground=theme["input_fg"],
            arrowcolor=theme["input_fg"],
            font=DIALOG_FONT,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", theme["input_bg"]), ("disabled", theme["disabled_bg"])],
            foreground=[("readonly", theme["input_fg"]), ("disabled", theme["disabled_fg"])],
            selectbackground=[("readonly", theme["input_bg"])],
            selectforeground=[("readonly", theme["input_fg"])],
        )
        style.configure(
            "TButton",
            background=theme["button_bg"],
            foreground=theme["dialog_fg"],
            font=DIALOG_FONT,
        )
        style.map(
            "TButton",
            background=[("active", theme["button_active_bg"]), ("disabled", theme["disabled_bg"])],
            foreground=[("disabled", theme["disabled_fg"])],
        )
        style.configure("TSeparator", background=theme["disabled_bg"])
    except tk.TclError:
        pass

    def _style_recursive(node):
        try:
            wclass = node.winfo_class()
        except tk.TclError:
            return

        try:
            if wclass == "Toplevel":
                node.configure(background=theme["dialog_bg"])
            elif wclass in ("Frame", "Labelframe"):
                node.configure(background=theme["dialog_bg"])
            elif wclass == "Label":
                node.configure(background=theme["dialog_bg"], foreground=theme["dialog_fg"])
            elif wclass == "Entry":
                node.configure(
                    background=theme["input_bg"],
                    foreground=theme["input_fg"],
                    insertbackground=theme["input_fg"],
                    disabledbackground=theme["disabled_bg"],
                    disabledforeground=theme["disabled_fg"],
                    readonlybackground=theme["input_bg"],
                )
            elif wclass == "Text":
                was_modified = node.edit_modified()
                node.configure(
                    background=theme["input_bg"],
                    foreground=theme["input_fg"],
                    insertbackground=theme["input_fg"],
                    selectbackground=theme["select_bg"],
                    selectforeground=theme["tree_selected_fg"],
                )
                node.edit_modified(was_modified)
            elif wclass == "Listbox":
                node.configure(
                    background=theme["input_bg"],
                    foreground=theme["input_fg"],
                    selectbackground=theme["select_bg"],
                    selectforeground=theme["tree_selected_fg"],
                )
            elif wclass in ("Button", "Radiobutton", "Checkbutton"):
                node.configure(
                    background=theme["dialog_bg"],
                    foreground=theme["dialog_fg"],
                    activebackground=theme["button_active_bg"],
                    activeforeground=theme["dialog_fg"],
                )
            elif wclass == "Menu":
                node.configure(
                    background=theme["dialog_bg"],
                    foreground=theme["dialog_fg"],
                    activebackground=theme["select_bg"],
                    activeforeground=theme["tree_selected_fg"],
                )
        except tk.TclError:
            pass

        for child in node.winfo_children():
            _style_recursive(child)

    _style_recursive(widget)
    try:
        root_win.option_add("*TCombobox*Listbox.background", theme["input_bg"])
        root_win.option_add("*TCombobox*Listbox.foreground", theme["input_fg"])
        root_win.option_add("*TCombobox*Listbox.selectBackground", theme["select_bg"])
        root_win.option_add("*TCombobox*Listbox.selectForeground", theme["tree_selected_fg"])
    except tk.TclError:
        pass


def format_file_size(num_bytes):
    size = float(max(0, num_bytes or 0))
    for unit in ("B", "KB", "MB"):
        if size < 1024.0 or unit == "MB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


@lru_cache(maxsize=64)
def _windows_handler(ext):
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
    if is_flatpak():
        if _which_cached("xdg-open") or _which_cached("gio"):
            return "Portal opener", "Handled by desktop portal (host app detection unavailable in Flatpak)."
        return None
    if mime_type and _which_cached("xdg-mime"):
        try:
            proc = subprocess.run(
                ["xdg-mime", "query", "default", mime_type],
                capture_output=True,
                text=True,
                timeout=2,
            )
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
    meta = f"Extension: {ext or 'none'} | MIME: {mime_type or 'unknown'}"

    platform_hit = _windows_handler(ext)
    if platform_hit:
        return {"installed": True, "summary": platform_hit[0], "detail": f"{meta}\n{platform_hit[1]}"}

    found_tools = () if is_flatpak() else tuple(
        exe for exe in FALLBACK_APPS_BY_EXT.get(ext, ()) if _which_cached(exe)
    )
    if not sys.platform.startswith("win"):
        linux_hit = _linux_handler(mime_type, found_tools)
        if linux_hit:
            return {"installed": True, "summary": linux_hit[0], "detail": f"{meta}\n{linux_hit[1]}"}

    if found_tools:
        return {
            "installed": True,
            "summary": f"Installed ({found_tools[0]})",
            "detail": f"{meta}\nDetected tools: {', '.join(found_tools)}",
        }

    return {
        "installed": False,
        "summary": "No program found",
        "detail": f"{meta}\nNo associated program or viewer found for '{ext or filename_label}'.",
    }


def check_program_for_file(filename):
    ext = os.path.splitext(filename or "")[1].lower()
    mime_type, _ = mimetypes.guess_type(filename or "")
    return _check_ext_and_mime(ext, mime_type, filename or "")


def open_file_with_system_program(file_path):
    if sys.platform.startswith("win"):
        os.startfile(file_path)
    else:
        opener = _which_cached("xdg-open") or _which_cached("gio")
        if not opener:
            raise RuntimeError("No system file opener ('xdg-open' or 'gio') found.")
        subprocess.Popen([opener, file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_data_dir():
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "todoist")
    xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(xdg_data, "todoist")


def get_default_db_path():
    return os.path.join(get_data_dir(), "todo.db")


def get_local_config_path():
    return os.path.join(get_data_dir(), "app_config.json")


_GEOMETRY_RE = re.compile(r"^\d+x\d+[+-]\d+[+-]\d+$")


def is_valid_geometry(geom_str):
    return bool(geom_str and isinstance(geom_str, str) and _GEOMETRY_RE.match(geom_str.strip()))


def load_local_config():
    default_cfg = {
        "db_path": get_default_db_path(),
        "window_geometry": DEFAULT_GEOMETRY,
        "first_boot_completed": False,
    }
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
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def get_documents_dir():
    xdg_docs = (os.environ.get("XDG_DOCUMENTS_DIR") or "").strip()
    if xdg_docs:
        expanded = os.path.expandvars(os.path.expanduser(xdg_docs))
        if os.path.isdir(expanded):
            return expanded
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return docs if os.path.isdir(docs) else os.path.expanduser("~")


def get_default_icon_for_folder(folder_name):
    if folder_name == "General":
        return "📁"
    if folder_name == "Complete":
        return "✅"
    return DEFAULT_FOLDER_ICON


def parse_display_or_iso_date(date_str):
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
    return parse_display_or_iso_date(date_str).strftime(DATE_FORMAT)


def validate_folder_name(raw_name):
    name = (raw_name or "").strip()
    if not name:
        return None, "Folder name cannot be empty."
    if len(name) > MAX_FOLDER_NAME_LEN:
        return None, f"Folder name must be {MAX_FOLDER_NAME_LEN} characters or fewer."
    if name.lower() == "all":
        return None, "'All' is reserved for viewing all folders."
    if name.lower() == "general":
        return "General", None
    if name.lower() == "complete":
        return "Complete", None
    return name, None


def center_window(win, parent):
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
    try:
        if win.winfo_exists() and win.winfo_viewable():
            win.grab_set()
    except tk.TclError:
        pass


def show_sized_message(parent, title, message, kind="warning"):
    root_ref = parent if parent is not None else tk._default_root
    cinnamon = is_linux_mint_cinnamon()
    theme = get_theme_palette(root_ref)
    win = tk.Toplevel(root_ref)
    win.title(title)
    win.resizable(False, False)

    frame = ttk.Frame(win, padding=14)
    frame.pack(fill=tk.BOTH, expand=True)

    header_row = ttk.Frame(frame)
    header_row.pack(fill=tk.X, pady=(0, 8))

    badge_text = "ERROR" if kind == "error" else "WARNING"
    badge_fg = theme["error_fg"] if kind == "error" else theme["warning_fg"]
    badge_kwargs = {} if cinnamon else {"bg": theme["dialog_bg"]}
    label_kwargs = {} if cinnamon else {"fg": theme["dialog_fg"], "bg": theme["dialog_bg"]}

    tk.Label(header_row, text=badge_text, font=DIALOG_BOLD_FONT, fg=badge_fg, **badge_kwargs).pack(
        side=tk.LEFT, padx=(0, 8)
    )
    tk.Label(header_row, text=title, font=DIALOG_BOLD_FONT, **label_kwargs).pack(side=tk.LEFT)

    ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
    tk.Label(
        frame,
        text=message,
        font=DIALOG_FONT,
        wraplength=420,
        justify=tk.LEFT,
        anchor=tk.W,
        **label_kwargs,
    ).pack(anchor=tk.W, pady=(0, 12))
    ttk.Button(frame, text="OK", command=win.destroy, width=10).pack(anchor=tk.E)

    win.bind("<Return>", lambda _e: win.destroy())
    win.bind("<Escape>", lambda _e: win.destroy())
    apply_theme_to_widget(win, theme)
    if root_ref is not None:
        make_modal(win, root_ref)
    win.wait_window()


def install_messagebox_font_overrides():
    messagebox.showwarning = lambda title=None, message=None, **opts: show_sized_message(
        opts.get("parent"), title or "Warning", message or "", kind="warning"
    ) or "ok"
    messagebox.showerror = lambda title=None, message=None, **opts: show_sized_message(
        opts.get("parent"), title or "Error", message or "", kind="error"
    ) or "ok"