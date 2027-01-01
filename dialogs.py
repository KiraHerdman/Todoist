# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3

import calendar
from datetime import datetime, timedelta
from functools import lru_cache
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    APP_VERSION,
    DATE_FORMAT,
    DIALOG_BOLD_FONT,
    DIALOG_FONT,
    DIALOG_HEADING_FONT,
    FOLDER_ICON_CHOICES,
    MAX_ATTACHMENTS_PER_TASK,
    MAX_ATTACHMENT_BYTES,
    MAX_DESCRIPTION_LEN,
    MAX_MORE_INFO_LEN,
    MENU_MODE_CLASSIC,
    MENU_MODE_RIBBON,
    MONO_FONT,
    SMALL_FONT,
    SYSTEM_FOLDERS,
    TaskRecord,
    VALID_MENU_MODES,
    VALID_VIEW_MODES,
    VIEW_TREE,
    coerce_task_record,
    format_bytes_human,
    format_bytes_large,
    get_data_dir,
    get_database_display_name,
    get_default_db_dir,
    get_default_icon_for_folder,
    get_documents_dir,
    get_linux_install_guide,
    get_optional_print_dependencies_status,
    get_system_info_summary,
    is_flatpak,
    make_modal,
    normalize_date_str,
    validate_folder_name,
)
from theme import (
    apply_note_markdown_tags,
    apply_theme_to_widget,
    configure_note_markdown_tags,
    configure_treeview_tags,
    get_theme_palette,
    normalize_theme_mode,
)

# Theme selector labels paired with internal palette identifiers.
THEME_DISPLAY_OPTIONS = (
    ("KDE Breeze (Light)", "kde"),
    ("KDE Breeze (Dark)", "kde-dark"),
    ("GNOME Adwaita (Light)", "gnome"),
    ("GNOME Adwaita (Dark)", "gnome-dark"),
    ("XFCE Greybird (Light)", "xfce"),
    ("XFCE Greybird (Dark)", "xfce-dark"),
    ("Linux Mint Cinnamon (Light)", "cinnamon"),
    ("Linux Mint Cinnamon (Dark)", "cinnamon-dark"),
)
_LABEL_TO_THEME = {label: mode for label, mode in THEME_DISPLAY_OPTIONS}
_THEME_TO_LABEL = {mode: label for label, mode in THEME_DISPLAY_OPTIONS}

# Thread-safe in-memory cache for calendar month grids (optionally warmed on a background thread).
_MONTH_GRID_CACHE = {}
_MONTH_GRID_LOCK = threading.Lock()
_MONTH_PREWARM_STARTED = False
_CACHED_DATE_PICKER = None
_CACHED_DATE_PICKER_THEME_SIG = None
_DATE_PICKER_WARM_STARTED = False


def _order_folders_complete_last(folders):
    # Return folders in their existing relative order with 'Complete' always last.
    ordered = [f for f in folders if f != "Complete"]
    if "Complete" in folders:
        ordered.append("Complete")
    return ordered


def is_linux_mint() -> bool:
    if os.path.isfile("/etc/os-release"):
        try:
            with open("/etc/os-release", encoding="utf-8") as f:
                data = f.read().lower()
            if "id=linuxmint" in data or "linux mint" in data:
                return True
        except OSError:
            pass
    try:
        info = platform.freedesktop_os_release()
        distro_id = str(info.get("ID", "")).lower()
        name = str(info.get("PRETTY_NAME", "")).lower()
        return distro_id == "linuxmint" or "linux mint" in name
    except (AttributeError, OSError):
        return False


def is_x11_session() -> bool:
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return False
    session_type = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session_type:
        return session_type == "x11"
    return bool((os.environ.get("DISPLAY") or "").strip())


def get_cached_month_dates(year, month, firstweekday=0):
    key = (firstweekday, int(year), int(month))
    with _MONTH_GRID_LOCK:
        grid = _MONTH_GRID_CACHE.get(key)
    if grid is None:
        grid = calendar.Calendar(firstweekday=firstweekday).monthdatescalendar(int(year), int(month))
        with _MONTH_GRID_LOCK:
            if len(_MONTH_GRID_CACHE) > 256:
                _MONTH_GRID_CACHE.clear()
            _MONTH_GRID_CACHE[key] = grid
    return grid


def _prewarm_month_grids_background(center_year=None, center_month=None, radius_months=6):
    global _MONTH_PREWARM_STARTED
    with _MONTH_GRID_LOCK:
        if _MONTH_PREWARM_STARTED:
            return
        _MONTH_PREWARM_STARTED = True

    now = datetime.now().date()
    base_y = center_year or now.year
    base_m = center_month or now.month

    def _worker():
        targets = []
        for offset in range(-radius_months, radius_months + 1):
            total = (base_y * 12 + (base_m - 1)) + offset
            y, m = divmod(total, 12)
            targets.append((y, m + 1))
        for y, m in targets:
            get_cached_month_dates(y, m, firstweekday=0)

    threading.Thread(target=_worker, name="DatePickerGridPrewarm", daemon=True).start()


def _theme_picker_sig(theme):
    t = theme or {}
    return (
        t.get("mode"),
        t.get("dialog_bg"),
        t.get("dialog_fg"),
        t.get("select_bg"),
        t.get("tree_selected_fg"),
        t.get("card_bg"),
        t.get("card_selected_bg"),
        t.get("button_hover_bg"),
        t.get("tree_fg"),
        t.get("disabled_fg"),
    )


def warm_date_picker_once_after_startup(root, delay_ms=400):
    if is_x11_session():
        return
    global _DATE_PICKER_WARM_STARTED
    if root is None:
        return
    with _MONTH_GRID_LOCK:
        if _DATE_PICKER_WARM_STARTED:
            return
        _DATE_PICKER_WARM_STARTED = True

    def _run_warm():
        try:
            if not root.winfo_exists():
                return
            now = datetime.now().date()
            _prewarm_month_grids_background(now.year, now.month)
            _get_or_warm_date_picker(root, now.strftime(DATE_FORMAT), None, show=False)
        except tk.TclError:
            pass

    try:
        root.after(delay_ms, _run_warm)
    except tk.TclError:
        pass


def _close_modal(win):
    # Release grab and destroy a modal dialog if still present.
    if win is None:
        return
    try:
        win.grab_release()
    except tk.TclError:
        pass
    try:
        win.destroy()
    except tk.TclError:
        pass


@lru_cache(maxsize=1)
def _find_system_opener():
    # Cache the OS file opener lookup so attachment refreshes/tooltips do not re-scan PATH.
    if sys.platform.startswith("win"):
        return "startfile"
    if sys.platform == "darwin":
        opener = shutil.which("open")
        return opener or None
    return shutil.which("xdg-open") or shutil.which("gio")


def _check_program_for_file(filename):
    # Return basic OS handler availability info for an attachment filename.
    ext = os.path.splitext(filename or "")[1].lower()
    opener = _find_system_opener()
    if sys.platform.startswith("win"):
        return {"installed": True, "summary": "Windows default handler", "detail": f"Extension: {ext or 'none'}"}
    if sys.platform == "darwin":
        if opener:
            return {"installed": True, "summary": "macOS open", "detail": "Uses default application"}
        return {"installed": False, "summary": "No opener found", "detail": "Uses default application"}
    if opener:
        name = os.path.basename(opener)
        return {"installed": True, "summary": name, "detail": f"Opens via {opener}"}
    return {"installed": False, "summary": "No opener found", "detail": "Install xdg-open or download the file to open it."}


def _open_file_with_system_program(path):
    # Launch a local file using the OS's default application.
    opener = _find_system_opener()
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
        return
    if sys.platform == "darwin":
        if not opener:
            raise RuntimeError("No system file opener ('open') found.")
        subprocess.Popen([opener, path], start_new_session=True)
        return
    if not opener:
        raise RuntimeError("No system file opener ('xdg-open' or 'gio') found.")
    cmd = [opener, "open", path] if os.path.basename(opener) == "gio" else [opener, path]
    subprocess.Popen(cmd, start_new_session=True)


def _apply_dialog_theme(win, parent):
    # Apply the parent/ancestor theme palette to a dialog window.
    theme = get_theme_palette(parent)
    try:
        win.configure(background=theme["dialog_bg"])
    except tk.TclError:
        pass
    apply_theme_to_widget(win, theme)
    return theme


def _add_dialog_header(parent, title, subtitle=None):
    # Insert a consistent heading, optional subtitle, and divider into a dialog.
    header = ttk.Frame(parent)
    header.pack(fill=tk.X, pady=(0, 10))
    ttk.Label(header, text=title, style="DialogHeading.TLabel", anchor=tk.W).pack(anchor=tk.W)
    if subtitle:
        ttk.Label(header, text=subtitle, style="Muted.TLabel", anchor=tk.W, wraplength=520).pack(anchor=tk.W, pady=(2, 0))
    ttk.Separator(parent, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
    return header


def _priority_accent_color(priority_str, theme):
    # Map a priority string to its corresponding palette color.
    p = (priority_str or "").strip().lower()
    if p == "high":
        return theme.get("priority_high_fg") or theme.get("tree_overdue_fg") or "#d9534f"
    if p == "medium":
        return theme.get("priority_med_fg") or theme.get("tree_due_soon_fg") or "#d9822b"
    return theme.get("priority_low_fg") or theme.get("disabled_fg") or "#6c757d"


def _apply_treeview_accent_fieldbackground(widget, theme):
    # Sync ttk Treeview background/fieldbackground with the active accent palette.
    tree_bg = (
        theme.get("tree_base_bg")
        or theme.get("accent_surface_bg")
        or theme.get("tree_bg")
        or theme.get("surface_bg")
        or theme["window_bg"]
    )
    style = ttk.Style(widget.winfo_toplevel())
    try:
        style.configure(
            "Treeview",
            background=tree_bg,
            fieldbackground=tree_bg,
            foreground=theme.get("tree_fg") or theme["dialog_fg"],
        )
    except tk.TclError:
        pass


class ClassicMenuBar(tk.Frame):
    # Custom themeable classic menubar with Toplevel dropdown menus.
    def __init__(self, parent, theme, menu_specs, on_switch_to_ribbon=None):
        super().__init__(parent, highlightthickness=0, bd=0)
        self.theme = dict(theme)
        self.menu_specs = menu_specs
        self._menu_items_by_title = {}
        for title, items in self.menu_specs:
            if title is not None:
                self._menu_items_by_title[title] = items
        self.on_switch_to_ribbon = on_switch_to_ribbon
        self._buttons = {}
        self._popup = None
        self._active_menu = None
        self._outside_click_bind_id = None

        self.bar_row = tk.Frame(self, highlightthickness=0, bd=0)
        self.bar_row.pack(fill=tk.X, side=tk.TOP)

        self.bottom_border = tk.Frame(self, height=1, highlightthickness=0, bd=0)
        self.bottom_border.pack(fill=tk.X, side=tk.BOTTOM)

        for title, _items in self.menu_specs:
            if title is None:
                continue
            btn = tk.Button(
                self.bar_row,
                text=title,
                font=DIALOG_FONT,
                relief=tk.FLAT,
                bd=0,
                padx=12,
                pady=5,
                cursor="hand2",
                command=lambda t=title: self.toggle_menu(t),
            )
            btn.pack(side=tk.LEFT)
            btn.bind("<Enter>", lambda _e, t=title: self._on_btn_enter(t))
            self._buttons[title] = btn

        self.ribbon_btn = None
        if callable(self.on_switch_to_ribbon):
            self.ribbon_btn = tk.Button(
                self.bar_row,
                text="Ribbon Menu ▾",
                font=SMALL_FONT,
                relief=tk.FLAT,
                bd=0,
                padx=10,
                pady=5,
                cursor="hand2",
                command=self._switch_to_ribbon,
            )
            self.ribbon_btn.pack(side=tk.RIGHT, padx=(0, 8))

        self.apply_theme(self.theme)

    def _switch_to_ribbon(self):
        # Close any open dropdown before switching to the ribbon bar after event unwind.
        self.close_menu()
        cb = self.on_switch_to_ribbon
        if callable(cb):
            try:
                self.after_idle(cb)
            except tk.TclError:
                cb()

    def _on_btn_enter(self, title):
        # Switch open dropdown when hovering across top-level menu buttons.
        if self._active_menu is not None and self._active_menu != title:
            self.open_menu(title)

    def toggle_menu(self, title):
        # Open or close the dropdown menu for title.
        if self._active_menu == title:
            self.close_menu()
        else:
            self.open_menu(title)

    def _unbind_outside_click(self):
        binding_id = self._outside_click_bind_id
        self._outside_click_bind_id = None
        if not binding_id:
            return
        try:
            self.winfo_toplevel().unbind("<ButtonPress-1>", binding_id)
        except tk.TclError:
            pass

    def close_menu(self):
        # Dismiss the active popup menu and restore button states.
        self._unbind_outside_click()
        popup, self._popup = self._popup, None
        self._active_menu = None
        if popup is not None:
            try:
                popup.grab_release()
            except tk.TclError:
                pass
            try:
                popup.destroy()
            except tk.TclError:
                pass
        if self.winfo_exists():
            self.apply_theme(self.theme)

    def open_menu(self, title):
        # Build and display a borderless dropdown popup under title's button.
        items = self._menu_items_by_title.get(title)
        if not items or title not in self._buttons:
            return
        self.close_menu()
        self._active_menu = title
        self.apply_theme(self.theme)

        btn = self._buttons[title]
        self.update_idletasks()
        x = btn.winfo_rootx()
        y = btn.winfo_rooty() + btn.winfo_height()

        popup = tk.Toplevel(self)
        popup.wm_overrideredirect(True)
        try:
            popup.wm_transient(self.winfo_toplevel())
        except tk.TclError:
            pass

        bg = self.theme.get("toolbar_bg") or self.theme["dialog_bg"]
        fg = self.theme["dialog_fg"]
        border = self.theme["border"]
        muted = self.theme["disabled_fg"]
        sel_bg = self.theme["select_bg"]
        sel_fg = self.theme["tree_selected_fg"]

        outer = tk.Frame(popup, background=border, padx=1, pady=1)
        outer.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(outer, background=bg, padx=2, pady=4)
        inner.pack(fill=tk.BOTH, expand=True)

        for entry in items:
            if entry is None:
                tk.Frame(inner, background=border, height=1).pack(fill=tk.X, padx=6, pady=4)
                continue

            label, accel, callback = entry

            def _invoke(cb=callback):
                # Close popup and run the selected menu command.
                self.close_menu()
                if callable(cb):
                    cb()

            row = tk.Frame(inner, background=bg, cursor="hand2")
            row.pack(fill=tk.X)

            lbl = tk.Label(
                row,
                text=label,
                font=DIALOG_FONT,
                background=bg,
                foreground=fg,
                anchor="w",
                padx=14,
                pady=5,
            )
            lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

            acc_lbl = None
            if accel:
                acc_lbl = tk.Label(
                    row,
                    text=accel,
                    font=SMALL_FONT,
                    background=bg,
                    foreground=muted,
                    anchor="e",
                    padx=14,
                    pady=5,
                )
                acc_lbl.pack(side=tk.RIGHT)

            widgets = (row, lbl) if acc_lbl is None else (row, lbl, acc_lbl)

            def _enter(_e, ws=widgets):
                # Highlight hovered menu row.
                ws[0].configure(background=sel_bg)
                for w in ws[1:]:
                    w.configure(background=sel_bg, foreground=sel_fg)

            def _leave(_e, ws=widgets):
                # Restore normal colors when pointer leaves a menu row.
                ws[0].configure(background=bg)
                ws[1].configure(background=bg, foreground=fg)
                if len(ws) > 2:
                    ws[2].configure(background=bg, foreground=muted)

            for w in widgets:
                w.bind("<Enter>", _enter)
                w.bind("<Leave>", _leave)
                w.bind("<ButtonRelease-1>", lambda _e, fn=_invoke: fn())

        popup.wm_geometry(f"+{x}+{y}")
        popup.bind("<Escape>", lambda _e: self.close_menu())
        popup.bind("<FocusOut>", lambda _e: self.after(15, self._check_focus_close))
        self._popup = popup
        self._outside_click_bind_id = self.winfo_toplevel().bind(
            "<ButtonPress-1>", self._on_toplevel_click, add="+"
        )
        popup.focus_force()

    def _on_toplevel_click(self, event):
        # Close popup if the user clicks outside both the popup and top-level menu buttons.
        popup = self._popup
        if popup is None:
            return
        try:
            px, py = popup.winfo_rootx(), popup.winfo_rooty()
            pw, ph = popup.winfo_width(), popup.winfo_height()
            if px <= event.x_root <= px + pw and py <= event.y_root <= py + ph:
                return
        except tk.TclError:
            self.close_menu()
            return

        for btn in self._buttons.values():
            try:
                bx, by = btn.winfo_rootx(), btn.winfo_rooty()
                if bx <= event.x_root <= bx + btn.winfo_width() and by <= event.y_root <= by + btn.winfo_height():
                    return
            except tk.TclError:
                continue

        self.close_menu()

    def _check_focus_close(self):
        # Close popup when focus moves to another top-level window.
        if self._popup is None:
            return
        try:
            focus_w = self.focus_get()
        except tk.TclError:
            focus_w = None
        if focus_w is None:
            self.close_menu()
            return
        try:
            top = focus_w.winfo_toplevel()
        except tk.TclError:
            top = None
        if top is not self._popup:
            self.close_menu()

    def apply_theme(self, theme):
        # Update menubar and switch-button colors from theme.
        self.theme = dict(theme)
        bar_bg = self.theme.get("toolbar_bg") or self.theme["dialog_bg"]
        fg = self.theme["dialog_fg"]
        border = self.theme["border"]
        accent = self.theme.get("accent_bg") or self.theme["select_bg"]
        sel_bg = self.theme["select_bg"]
        sel_fg = self.theme["tree_selected_fg"]

        self.configure(background=bar_bg)
        self.bar_row.configure(background=bar_bg)
        self.bottom_border.configure(background=border)

        for title, btn in self._buttons.items():
            active = (title == self._active_menu)
            btn.configure(
                background=sel_bg if active else bar_bg,
                foreground=sel_fg if active else fg,
                activebackground=accent,
                activeforeground=sel_fg,
            )

        if self.ribbon_btn is not None:
            self.ribbon_btn.configure(
                background=bar_bg,
                foreground=fg,
                activebackground=sel_bg,
                activeforeground=sel_fg,
            )


class RibbonMenuBar(ttk.Frame):
    # Office-style tabbed ribbon bar with grouped actions and a Classic Menu toggle.
    RIBBON_HEIGHT = 104

    def __init__(self, parent, theme, actions, on_switch_to_classic):
        super().__init__(parent)
        self.theme = dict(theme)
        self.actions = actions
        self.on_switch_to_classic = on_switch_to_classic
        self._tabs = {}
        self._tab_buttons = {}
        self._tab_indicators = {}
        self._groups = []
        self._active_tab = "Home"

        self.configure(height=self.RIBBON_HEIGHT)
        self.pack_propagate(False)

        self.tab_bar = tk.Frame(self, highlightthickness=0)
        self.tab_bar.pack(fill=tk.X, side=tk.TOP)

        self.panel_host = tk.Frame(self, highlightthickness=1, bd=0)
        self.panel_host.pack(fill=tk.BOTH, expand=True, side=tk.TOP)

        self._build_tabs()
        self.select_tab("Home")
        self.apply_theme(self.theme)

    def _switch_to_classic(self):
        cb = self.on_switch_to_classic
        if callable(cb):
            try:
                self.after_idle(cb)
            except tk.TclError:
                cb()

    def _make_group(self, parent, title):
        # Create a labeled action group frame with a trailing separator.
        outer = tk.Frame(parent, highlightthickness=0)
        outer.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8), pady=5)

        grp = tk.Frame(outer, highlightthickness=1, bd=0, padx=8, pady=4)
        grp.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        body = tk.Frame(grp)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        lbl = tk.Label(outer, text=title.upper(), font=SMALL_FONT)
        lbl.pack(side=tk.BOTTOM, pady=(2, 0))

        sep = tk.Frame(parent, width=1)
        sep.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8), pady=8)

        self._groups.append((outer, grp, body, lbl, sep))
        return body

    def _add_ribbon_btn(self, parent, text, callback, primary=False):
        # Add a standard or accent-styled button to a ribbon group.
        style = "Accent.TButton" if primary else "TButton"
        btn = ttk.Button(parent, text=text, style=style, command=callback)
        btn.pack(side=tk.LEFT, padx=2, pady=2)
        return btn

    def _build_tabs(self):
        # Construct all ribbon tabs, groups, buttons, and the classic-mode toggle.
        specs = {
            "Home": [
                ("Tasks", [
                    ("+ New Task", self.actions["new_task"], True),
                    ("Edit", self.actions["edit_task"], False),
                    ("Delete", self.actions["delete_selected"], False),
                    ("Move", self.actions["move_task"], False),
                ]),
                ("Folders", [
                    ("+ Folder", self.actions["create_folder"], False),
                    ("Rename", self.actions["rename_folder"], False),
                    ("Delete Folder", self.actions["delete_folder"], False),
                ]),
                ("Cleanup", [
                    ("Clear Done", self.actions["clear_completed"], False),
                ]),
                ("Settings", [
                    ("Preferences", self.actions["preferences"], False),
                ]),
            ],
            "View": [
                ("Layout", [
                    ("Tree", self.actions["view_tree"], False),
                    ("Kanban", self.actions["view_kanban"], False),
                    ("Agenda", self.actions["view_agenda"], False),
                ]),
                ("Filter & Search", [
                    ("Folder...", self.actions["change_folder"], False),
                    ("Search", self.actions["search_tasks"], False),
                    ("All Tasks", self.actions["reset_view"], False),
                ]),
                ("Sort", [
                    ("Due Date", self.actions["sort_date"], False),
                    ("Progress", self.actions["sort_progress"], False),
                    ("Priority", self.actions["sort_priority"], False),
                    ("Manual", self.actions["sort_manual"], False),
                ]),
            ],
            "Database": [
                ("File", [
                    ("Open...", self.actions["open_db"], False),
                    ("New...", self.actions["new_db"], False),
                    ("Save As...", self.actions["save_db_as"], False),
                ]),
                ("Backup & CSV", [
                    ("Backup", self.actions["backup_db"], False),
                    ("Restore", self.actions["import_db"], False),
                    ("Compact", self.actions["compact_db"], False),
                    ("Export CSV", self.actions["export_csv"], False),
                    ("Import CSV", self.actions["import_csv"], False),
                ]),
                ("Output", [
                    ("Print...", self.actions["print_dialog"], False),
                ]),
            ],
            "Help": [
                ("Documentation", [
                    ("Help (F1)", self.actions["help"], False),
                    ("About", self.actions["about"], False),
                ]),
            ],
        }

        for tab_name, groups in specs.items():
            tab_slot = tk.Frame(self.tab_bar, highlightthickness=0)
            tab_slot.pack(side=tk.LEFT)

            tab_btn = tk.Button(
                tab_slot,
                text=tab_name,
                font=DIALOG_BOLD_FONT,
                relief=tk.FLAT,
                bd=0,
                padx=14,
                pady=5,
                cursor="hand2",
                command=lambda t=tab_name: self.select_tab(t),
            )
            tab_btn.pack(side=tk.TOP)

            indicator = tk.Frame(tab_slot, height=2, highlightthickness=0)
            indicator.pack(fill=tk.X, side=tk.BOTTOM)

            self._tab_buttons[tab_name] = tab_btn
            self._tab_indicators[tab_name] = indicator

            panel = tk.Frame(self.panel_host, padx=8)
            for grp_title, buttons in groups:
                body = self._make_group(panel, grp_title)
                for label, cb, is_primary in buttons:
                    self._add_ribbon_btn(body, label, cb, primary=is_primary)
            self._tabs[tab_name] = panel

        classic_btn = tk.Button(
            self.tab_bar,
            text="Classic Menu ▾",
            font=SMALL_FONT,
            relief=tk.FLAT,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._switch_to_classic,
        )
        classic_btn.pack(side=tk.RIGHT, padx=(0, 8), pady=2)
        self._classic_switch_btn = classic_btn

    def select_tab(self, tab_name):
        # Show the requested ribbon tab panel and refresh active styling.
        if tab_name not in self._tabs:
            return
        self._active_tab = tab_name
        for name, panel in self._tabs.items():
            if name == tab_name:
                panel.pack(fill=tk.BOTH, expand=True)
            else:
                panel.pack_forget()
        self.apply_theme(self.theme)

    def apply_theme(self, theme):
        # Apply palette colors across ribbon tabs, panels, and action groups.
        self.theme = dict(theme)
        bar_bg = self.theme.get("toolbar_bg") or self.theme["dialog_bg"]
        fg = self.theme["dialog_fg"]
        border = self.theme["border"]
        accent = self.theme.get("accent_bg") or self.theme["select_bg"]
        sel_bg = self.theme["select_bg"]
        sel_fg = self.theme["tree_selected_fg"]
        surface = self.theme.get("accent_surface_bg") or self.theme.get("surface_bg") or bar_bg
        card_bg = self.theme.get("card_bg") or surface

        self.tab_bar.configure(bg=bar_bg)
        self.panel_host.configure(bg=surface, highlightbackground=border)
        self._classic_switch_btn.configure(
            bg=bar_bg,
            fg=fg,
            activebackground=sel_bg,
            activeforeground=sel_fg,
        )

        for name, btn in self._tab_buttons.items():
            active = (name == self._active_tab)
            indicator = self._tab_indicators[name]
            btn.configure(
                bg=surface if active else bar_bg,
                fg=accent if active else fg,
                activebackground=sel_bg,
                activeforeground=sel_fg,
            )
            indicator.configure(bg=accent if active else bar_bg)

        for panel in self._tabs.values():
            apply_theme_to_widget(panel, self.theme)
            panel.configure(bg=surface)

        for outer, grp, body, lbl, sep in self._groups:
            outer.configure(bg=surface)
            grp.configure(bg=card_bg, highlightbackground=border)
            body.configure(bg=card_bg)
            lbl.configure(bg=surface, fg=self.theme["disabled_fg"])
            sep.configure(bg=border)


class KanbanBoardView(ttk.Frame):
    # High-speed folder-grouped Kanban board using Canvas-drawn cards.
    COL_WIDTH = 320
    CARD_PAD_X = 6
    CARD_GAP_Y = 8

    def __init__(self, parent, theme, callbacks):
        super().__init__(parent)
        self.theme = theme
        self.callbacks = callbacks
        self.selected_task_id = None
        self.selected_folder = None
        self._hovered_task_id = None
        self._drag_task_id = None
        self._drag_source_folder = None
        self._card_drop_target = None
        self._drag_col_name = None
        self._drag_col_moved = False
        self._col_hover_target = None
        self._drop_insert_after = False
        self._drag_col_ghost = None
        self._column_frames = {}
        self._column_canvases = {}
        self._column_header_labels = {}
        self._column_count_labels = {}
        self._column_widgets = {}
        self._column_tasks = {}
        self._column_render_keys = {}
        self._ordered_folders = []
        self._column_bounds = []
        self._card_rects = {}
        self._attachment_counts = {}
        self._classify_due_fn = None
        self._last_board_sig = None
        self._last_render_key = None
        self._last_render_args = None

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        board_bg = self._board_bg(theme)
        self.canvas = tk.Canvas(
            self,
            background=board_bg,
            highlightthickness=0,
        )
        h_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=h_scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        h_scroll.grid(row=1, column=0, sticky="ew")

        self.board_inner = tk.Frame(self.canvas, background=board_bg)
        self._canvas_win = self.canvas.create_window((0, 0), window=self.board_inner, anchor="nw")
        self._drop_indicator = tk.Frame(self.board_inner, background=theme["select_bg"], width=3)
        self.board_inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    @staticmethod
    def _board_bg(theme):
        # Resolve the background color for the Kanban board canvas.
        return (
            theme.get("accent_bg")
            or theme.get("accent_board_bg")
            or theme.get("board_bg")
            or theme["window_bg"]
        )

    @staticmethod
    def _column_bg(theme):
        # Resolve the background color for Kanban columns.
        return theme.get("accent_column_bg") or theme.get("column_bg") or theme["surface_bg"]

    @staticmethod
    def _header_bg(theme):
        # Resolve the background color for Kanban column headers.
        return theme.get("accent_header_bg") or theme.get("accent_column_bg") or theme.get("column_bg") or theme["surface_bg"]

    def _board_theme_sig(self):
        return (
            self.theme.get("mode"),
            self._board_bg(self.theme),
            self._column_bg(self.theme),
            self._header_bg(self.theme),
            self.theme.get("card_bg"),
            self.theme.get("card_hover_bg"),
            self.theme.get("card_selected_bg"),
            self.theme.get("border"),
            self.theme.get("select_bg"),
            self.theme.get("select_hover_bg"),
            self.theme.get("tree_fg"),
            self.theme.get("tree_overdue_fg"),
            self.theme.get("tree_due_soon_fg"),
            self.theme.get("success_fg"),
            self.theme.get("disabled_fg"),
            self.theme.get("priority_high_fg"),
            self.theme.get("priority_med_fg"),
            self.theme.get("priority_low_fg"),
        )

    def _column_render_key(self, fname, icon, ftasks, attachment_counts, classify_due_fn, today_date=None):
        today = today_date or datetime.now().date()
        task_items = []
        for raw_task in ftasks:
            task = coerce_task_record(raw_task)
            att_count = int(attachment_counts.get(task.id, task.attachment_count))
            try:
                due_str = normalize_date_str(task.due_date)
            except ValueError:
                due_str = task.due_date
            due_tag = classify_due_fn(due_str, task.completed)
            task_items.append((task, att_count, due_tag))
        return (
            self._board_theme_sig(),
            today,
            fname,
            icon,
            tuple(task_items),
        )

    def apply_theme(self, theme, render_cached=True):
        # Re-theme the board and optionally re-render the last cached task snapshot.
        self.theme = dict(theme)
        self._destroy_col_ghost()
        self._hide_drop_indicator()
        self._drop_indicator.configure(background=self.theme["select_bg"])
        board_bg = self._board_bg(self.theme)
        self.canvas.configure(background=board_bg)
        self.board_inner.configure(background=board_bg)
        self._last_board_sig = None
        self._last_render_key = None
        self._column_render_keys.clear()

        if render_cached and self._last_render_args is not None:
            folders, folder_icons, tasks, attachment_counts, classify_due_fn = self._last_render_args
            self.render(
                folders=folders,
                folder_icons=folder_icons,
                tasks=tasks,
                attachment_counts=attachment_counts,
                classify_due_fn=classify_due_fn,
                selected_task_id=self.selected_task_id,
                selected_folder=self.selected_folder,
            )

    def _on_inner_configure(self, _event=None):
        # Keep scrollregion and column hit-bounds synced to board_inner size.
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)
        self._refresh_column_bounds()

    def _on_canvas_configure(self, event):
        # Match inner frame and column heights to the visible canvas height.
        target_h = max(200, event.height)
        self.canvas.itemconfigure(self._canvas_win, height=target_h)
        col_h = max(200, target_h - 16)
        for col in self._column_frames.values():
            try:
                col.configure(height=col_h)
            except tk.TclError:
                pass
        self._refresh_column_bounds()
        if self._col_hover_target:
            self._update_drop_indicator(self._col_hover_target, self._drop_insert_after)

    def _refresh_column_bounds(self):
        # Cache screen-space X bounds for drag-and-drop hit testing.
        bounds = []
        for fname, col in self._column_frames.items():
            try:
                x0 = col.winfo_rootx()
                w = col.winfo_width()
                if w > 0:
                    bounds.append((fname, x0, x0 + w))
            except tk.TclError:
                continue
        self._column_bounds = bounds

    def update_selection_visuals(self, selected_task_id=None, selected_folder=None):
        # Highlight selected, hovered, and drag-target columns and cards.
        self.selected_task_id = selected_task_id
        self.selected_folder = selected_folder

        for fname, col in self._column_frames.items():
            is_dragged = (fname == self._drag_col_name)
            is_card_drop = (fname == self._card_drop_target and fname != self._drag_source_folder)
            is_col_hover = (fname == self._col_hover_target and not is_dragged)
            is_sel_col = (fname == selected_folder and selected_task_id is None)
            try:
                if is_dragged or is_card_drop:
                    col.configure(highlightthickness=2, highlightbackground=self.theme["select_bg"])
                elif is_col_hover:
                    col.configure(highlightthickness=2, highlightbackground=self.theme["select_hover_bg"])
                else:
                    col.configure(
                        highlightthickness=2 if is_sel_col else 1,
                        highlightbackground=self.theme["select_bg"] if is_sel_col else self.theme["border"],
                    )
            except tk.TclError:
                pass

        for tid, (col_canvas, rect_id) in list(self._card_rects.items()):
            is_sel = (tid == selected_task_id)
            is_hover = (tid == self._hovered_task_id and not is_sel)
            try:
                if is_sel:
                    fill = self.theme["card_selected_bg"]
                    outline = self.theme["select_bg"]
                    width = 2
                elif is_hover:
                    fill = self.theme.get("card_hover_bg") or self.theme["card_bg"]
                    outline = self.theme["select_hover_bg"]
                    width = 1
                else:
                    fill = self.theme["card_bg"]
                    outline = self.theme["border"]
                    width = 1
                col_canvas.itemconfigure(rect_id, fill=fill, outline=outline, width=width)
            except tk.TclError:
                pass

    def _rebuild_column_canvas(self, fname, icon=None):
        # Redraw a single column's header metadata, count label, and task cards.
        col_canvas = self._column_canvases.get(fname)
        if col_canvas is None:
            return
        ftasks = self._column_tasks.get(fname, [])
        if icon is not None:
            lbl = self._column_header_labels.get(fname)
            if lbl is not None:
                try:
                    lbl.configure(text=f"{icon}  {fname}")
                except tk.TclError:
                    pass
        count_lbl = self._column_count_labels.get(fname)
        if count_lbl is not None:
            try:
                count_lbl.configure(text=str(len(ftasks)))
            except tk.TclError:
                pass
        for tid, (canvas_ref, _rect_id) in list(self._card_rects.items()):
            if canvas_ref is col_canvas:
                self._card_rects.pop(tid, None)
        col_canvas.delete("all")
        classify_fn = self._classify_due_fn or (lambda _d, _c: "normal")
        self._draw_column_cards(col_canvas, fname, ftasks, self._attachment_counts, classify_fn)

    def refresh_columns(
        self,
        folders,
        folder_icons,
        tasks,
        attachment_counts,
        classify_due_fn,
        selected_task_id=None,
        selected_folder=None,
    ):
        # Refresh only the specified visible Kanban columns whose contents actually changed.
        if not self._column_frames:
            return
        records = [
            coerce_task_record(t, attachment_count=int(attachment_counts.get(t.id if isinstance(t, TaskRecord) else t[0], 0)))
            for t in tasks
        ]
        self._attachment_counts = dict(attachment_counts)
        self._classify_due_fn = classify_due_fn
        self.selected_task_id = selected_task_id
        self.selected_folder = selected_folder

        grouped = {}
        for rec in records:
            grouped.setdefault(rec.folder or "General", []).append(rec)

        today = datetime.now().date()
        any_rebuilt = False
        for fname in folders:
            if fname not in self._column_canvases:
                continue
            ftasks = grouped.get(fname, [])
            self._column_tasks[fname] = list(ftasks)
            icon = folder_icons.get(fname) or get_default_icon_for_folder(fname)
            col_key = self._column_render_key(fname, icon, ftasks, attachment_counts, classify_due_fn, today_date=today)
            if self._column_render_keys.get(fname) != col_key:
                self._rebuild_column_canvas(fname, icon=icon)
                self._column_render_keys[fname] = col_key
                any_rebuilt = True

        self.update_selection_visuals(selected_task_id, selected_folder)
        if any_rebuilt:
            self.board_inner.update_idletasks()
            bbox = self.canvas.bbox("all")
            if bbox:
                self.canvas.configure(scrollregion=bbox)
            self._refresh_column_bounds()

    def move_task_card(
        self,
        task_id,
        source_folder,
        target_folder,
        updated_task=None,
        attachment_count=None,
        classify_due_fn=None,
        selected_task_id=None,
        selected_folder=None,
    ):
        # Incrementally move a task card between two visible columns without full board teardown.
        if source_folder not in self._column_canvases or target_folder not in self._column_canvases:
            return False
        if classify_due_fn is not None:
            self._classify_due_fn = classify_due_fn
        if attachment_count is not None:
            self._attachment_counts[int(task_id)] = int(attachment_count)

        src_tasks = list(self._column_tasks.get(source_folder, []))
        moved_task = None
        remaining = []
        for t in src_tasks:
            rec = coerce_task_record(t)
            if rec.id == int(task_id) and moved_task is None:
                moved_task = rec
            else:
                remaining.append(rec)
        if moved_task is None:
            return False

        if updated_task is not None:
            moved_task = coerce_task_record(
                updated_task,
                attachment_count=int(self._attachment_counts.get(int(task_id), moved_task.attachment_count)),
            )

        dst_tasks = [coerce_task_record(t) for t in self._column_tasks.get(target_folder, [])]
        if source_folder != target_folder:
            dst_tasks.append(moved_task)
            self._column_tasks[source_folder] = remaining
            self._column_tasks[target_folder] = dst_tasks
            self._rebuild_column_canvas(source_folder)
            self._rebuild_column_canvas(target_folder)
        else:
            self._column_tasks[target_folder] = remaining + [moved_task]
            self._rebuild_column_canvas(target_folder)

        classify_fn = self._classify_due_fn or (lambda _d, _c: "normal")
        today = datetime.now().date()
        folder_icons_map = self._last_render_args[1] if self._last_render_args is not None else {}
        for affected_folder in (source_folder, target_folder):
            icon = folder_icons_map.get(affected_folder) or get_default_icon_for_folder(affected_folder)
            self._column_render_keys[affected_folder] = self._column_render_key(
                affected_folder,
                icon,
                self._column_tasks.get(affected_folder, []),
                self._attachment_counts,
                classify_fn,
                today_date=today,
            )

        if self._last_render_args is not None:
            folders, folder_icons, prev_tasks, prev_att, prev_classify = self._last_render_args
            patched_tasks = []
            for t in prev_tasks:
                rec = coerce_task_record(t)
                patched_tasks.append(moved_task if rec.id == int(task_id) else rec)
            merged_att = dict(prev_att)
            merged_att[int(task_id)] = int(self._attachment_counts.get(int(task_id), moved_task.attachment_count))
            self._last_render_args = (folders, folder_icons, patched_tasks, merged_att, self._classify_due_fn or prev_classify)
            self._last_render_key = (
                self._board_theme_sig(),
                tuple(folders),
                tuple((f, folder_icons.get(f)) for f in folders),
                tuple(patched_tasks),
            )

        self.update_selection_visuals(
            self.selected_task_id if selected_task_id is None else selected_task_id,
            self.selected_folder if selected_folder is None else selected_folder,
        )
        return True

    def render(self, folders, folder_icons, tasks, attachment_counts, classify_due_fn, selected_task_id=None, selected_folder=None):
        # Rebuild Kanban columns only when structure/theme changes; skip unchanged columns.
        records = [
            coerce_task_record(t, attachment_count=int(attachment_counts.get(t.id if isinstance(t, TaskRecord) else t[0], 0)))
            for t in tasks
        ]
        self._attachment_counts = dict(attachment_counts)
        self._classify_due_fn = classify_due_fn

        grouped = {f: [] for f in folders}
        ordered_folders = list(folders)
        for task in records:
            fname = task.folder or "General"
            if fname not in grouped:
                grouped[fname] = []
                ordered_folders.append(fname)
            grouped[fname].append(task)
        ordered_folders = _order_folders_complete_last(ordered_folders)

        board_sig = self._board_theme_sig()
        render_key = (
            board_sig,
            tuple(ordered_folders),
            tuple((f, folder_icons.get(f)) for f in ordered_folders),
            tuple(records),
        )
        self._last_render_args = (
            list(folders),
            dict(folder_icons),
            records,
            dict(attachment_counts),
            classify_due_fn,
        )

        structure_changed = (
            not self._column_frames
            or self._last_board_sig != board_sig
            or list(ordered_folders) != list(self._ordered_folders)
        )
        self._last_board_sig = board_sig

        if not structure_changed:
            if self._last_render_key == render_key:
                self.update_selection_visuals(selected_task_id, selected_folder)
                return
            self._last_render_key = render_key
            self.selected_task_id = selected_task_id
            self.selected_folder = selected_folder
            today = datetime.now().date()
            any_rebuilt = False
            for fname in ordered_folders:
                ftasks = grouped.get(fname, [])
                self._column_tasks[fname] = list(ftasks)
                icon = folder_icons.get(fname) or get_default_icon_for_folder(fname)
                col_key = self._column_render_key(
                    fname, icon, ftasks, attachment_counts, classify_due_fn, today_date=today
                )
                if self._column_render_keys.get(fname) != col_key:
                    self._rebuild_column_canvas(fname, icon=icon)
                    self._column_render_keys[fname] = col_key
                    any_rebuilt = True
            self.update_selection_visuals(selected_task_id, selected_folder)
            if any_rebuilt:
                self.board_inner.update_idletasks()
                bbox = self.canvas.bbox("all")
                if bbox:
                    self.canvas.configure(scrollregion=bbox)
                self._refresh_column_bounds()
            return

        self._last_render_key = render_key
        self.selected_task_id = selected_task_id
        self.selected_folder = selected_folder
        self._hovered_task_id = None
        self._drag_col_name = None
        self._drag_col_moved = False
        self._col_hover_target = None
        self._card_drop_target = None
        self._drop_insert_after = False
        self._destroy_col_ghost()
        self._hide_drop_indicator()
        self._column_frames.clear()
        self._column_canvases.clear()
        self._column_header_labels.clear()
        self._column_count_labels.clear()
        self._column_widgets.clear()
        self._column_tasks.clear()
        self._column_render_keys.clear()
        self._ordered_folders = list(ordered_folders)
        self._column_bounds.clear()
        self._card_rects.clear()

        for child in self.board_inner.winfo_children():
            if child is not self._drop_indicator:
                child.destroy()

        self.canvas.update_idletasks()
        canvas_h = self.canvas.winfo_height()
        col_h = max(360, canvas_h - 16) if canvas_h > 1 else 480

        board_bg = self._board_bg(self.theme)
        col_bg = self._column_bg(self.theme)
        header_bg = self._header_bg(self.theme)
        self.canvas.configure(background=board_bg)
        self.board_inner.configure(background=board_bg)

        today = datetime.now().date()
        for col_idx, fname in enumerate(ordered_folders):
            ftasks = grouped.get(fname, [])
            self._column_tasks[fname] = list(ftasks)
            icon = folder_icons.get(fname) or get_default_icon_for_folder(fname)
            is_selected_col = (fname == self.selected_folder and self.selected_task_id is None)

            col = tk.Frame(
                self.board_inner,
                background=col_bg,
                highlightthickness=2 if is_selected_col else 1,
                highlightbackground=self.theme["select_bg"] if is_selected_col else self.theme["border"],
                width=self.COL_WIDTH,
                height=col_h,
            )
            col.grid(row=0, column=col_idx, sticky="ns", padx=(0 if col_idx == 0 else 10, 0), pady=8)
            col.grid_propagate(False)
            col.columnconfigure(0, weight=1)
            col.rowconfigure(1, weight=1)
            self._column_frames[fname] = col

            header = tk.Frame(col, background=header_bg, padx=10, pady=8)
            header.grid(row=0, column=0, columnspan=2, sticky="ew")
            header.columnconfigure(0, weight=1)

            lbl = tk.Label(
                header,
                text=f"{icon}  {fname}",
                font=DIALOG_BOLD_FONT,
                background=header_bg,
                foreground=self.theme["tree_fg"],
                anchor="w",
            )
            lbl.grid(row=0, column=0, sticky="ew")
            self._column_header_labels[fname] = lbl

            count_lbl = tk.Label(
                header,
                text=str(len(ftasks)),
                font=SMALL_FONT,
                background=self.theme.get("card_bg") or self.theme["surface_bg"],
                foreground=self.theme["disabled_fg"],
                padx=6,
                pady=1,
            )
            count_lbl.grid(row=0, column=1, padx=(6, 4))
            self._column_count_labels[fname] = count_lbl

            add_btn = ttk.Button(header, text="+", width=3, command=lambda fn=fname: self.callbacks["new_task"](fn))
            add_btn.grid(row=0, column=2)

            if fname not in SYSTEM_FOLDERS:
                for w in (header, lbl, count_lbl):
                    w.configure(cursor="hand2")
                    w.bind("<ButtonPress-1>", lambda e, fn=fname: self._on_col_press(e, fn))
                    w.bind("<B1-Motion>", lambda e, fn=fname: self._on_col_motion(e, fn))
                    w.bind("<ButtonRelease-1>", lambda e, fn=fname: self._on_col_release(e, fn))
            else:
                for w in (header, lbl, count_lbl):
                    w.bind("<Button-1>", lambda _e, fn=fname: self._select_folder(fn))

            for w in (header, lbl, count_lbl):
                w.bind("<Double-1>", lambda _e, fn=fname: self.callbacks["new_task"](fn))
                w.bind("<Button-3>", lambda e, fn=fname: self.callbacks["folder_context"](e, fn))

            col_canvas = tk.Canvas(col, background=col_bg, highlightthickness=0)
            col_scroll = ttk.Scrollbar(col, orient=tk.VERTICAL, command=col_canvas.yview)
            col_canvas.configure(yscrollcommand=col_scroll.set)
            col_canvas.grid(row=1, column=0, sticky="nsew", padx=(4, 0), pady=(0, 6))
            col_scroll.grid(row=1, column=1, sticky="ns", pady=(0, 6))
            self._column_canvases[fname] = col_canvas
            self._column_widgets[fname] = (header, lbl, count_lbl, col_canvas)

            self._draw_column_cards(col_canvas, fname, ftasks, attachment_counts, classify_due_fn)
            self._column_render_keys[fname] = self._column_render_key(
                fname, icon, ftasks, attachment_counts, classify_due_fn, today_date=today
            )

        self.board_inner.update_idletasks()
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)
        self._refresh_column_bounds()
        self.canvas.xview_moveto(0)

    def _draw_column_cards(self, col_canvas, fname, ftasks, attachment_counts, classify_due_fn):
        # Draw all task cards inside a single column canvas and bind interactions.
        inner_w = self.COL_WIDTH - 28
        y = 4
        col_bg = self._column_bg(self.theme)

        if not ftasks:
            empty_id = col_canvas.create_text(
                inner_w // 2,
                28,
                text="No tasks yet — drop here or click +",
                font=SMALL_FONT,
                fill=self.theme["disabled_fg"],
            )
            col_canvas.tag_bind(empty_id, "<Button-1>", lambda _e, fn=fname: self._select_folder(fn))
            col_canvas.tag_bind(empty_id, "<Button-3>", lambda e, fn=fname: self.callbacks["folder_context"](e, fn))
            col_canvas.configure(scrollregion=(0, 0, inner_w, 60))
            return

        for raw_task in ftasks:
            task = coerce_task_record(raw_task)
            tid = task.id
            desc = task.description
            progress = max(0, min(100, int(task.progress or 0)))
            priority = str(task.priority or "Medium").capitalize()
            try:
                due_str = normalize_date_str(task.due_date)
            except ValueError:
                due_str = task.due_date
            completed_flag = task.completed
            notes_flag = "Notes" if task.has_notes else ""
            att_count = int(attachment_counts.get(tid, task.attachment_count))
            due_tag = classify_due_fn(due_str, completed_flag)
            is_selected = (tid == self.selected_task_id)

            fg_color = (
                self.theme["tree_overdue_fg"]
                if due_tag == "overdue"
                else (self.theme["tree_due_soon_fg"] if due_tag == "due_soon" else self.theme["tree_fg"])
            )
            accent = _priority_accent_color(priority, self.theme)

            card_tag = f"card::{tid}"
            status_tag = f"status::{tid}"

            rect_id = col_canvas.create_rectangle(
                self.CARD_PAD_X,
                y,
                inner_w - self.CARD_PAD_X,
                y + 68,
                fill=self.theme["card_selected_bg"] if is_selected else self.theme["card_bg"],
                outline=self.theme["select_bg"] if is_selected else self.theme["border"],
                width=2 if is_selected else 1,
                tags=(card_tag,),
            )

            stripe_id = col_canvas.create_rectangle(
                self.CARD_PAD_X,
                y + 1,
                self.CARD_PAD_X + 4,
                y + 67,
                fill=accent,
                outline="",
                tags=(card_tag,),
            )

            col_canvas.create_text(
                self.CARD_PAD_X + 14,
                y + 11,
                text="✓" if completed_flag == 1 else "○",
                font=DIALOG_BOLD_FONT,
                fill=self.theme["success_fg"] if completed_flag == 1 else self.theme["disabled_fg"],
                anchor="nw",
                tags=(card_tag, status_tag),
            )

            desc_id = col_canvas.create_text(
                self.CARD_PAD_X + 32,
                y + 10,
                text=desc,
                font=DIALOG_BOLD_FONT,
                fill=fg_color,
                width=inner_w - 54,
                anchor="nw",
                tags=(card_tag,),
            )
            desc_bbox = col_canvas.bbox(desc_id)
            desc_bottom = desc_bbox[3] if desc_bbox else (y + 28)

            bar_x0 = self.CARD_PAD_X + 14
            bar_x1 = inner_w - self.CARD_PAD_X - 54
            bar_y = desc_bottom + 7
            if bar_x1 > bar_x0 + 16:
                col_canvas.create_rectangle(
                    bar_x0,
                    bar_y,
                    bar_x1,
                    bar_y + 5,
                    fill=col_bg,
                    outline="",
                    tags=(card_tag,),
                )
                fill_w = (bar_x1 - bar_x0) * (progress / 100.0)
                if fill_w > 0:
                    col_canvas.create_rectangle(
                        bar_x0,
                        bar_y,
                        bar_x0 + fill_w,
                        bar_y + 5,
                        fill=self.theme["success_fg"] if completed_flag == 1 else self.theme["select_bg"],
                        outline="",
                        tags=(card_tag,),
                    )
            col_canvas.create_text(
                inner_w - self.CARD_PAD_X - 10,
                bar_y - 3,
                text=f"{progress}%",
                font=SMALL_FONT,
                fill=self.theme["disabled_fg"],
                anchor="ne",
                tags=(card_tag,),
            )

            meta_parts = [priority, f"Due {due_str}"]
            if due_tag == "overdue":
                meta_parts.append("Overdue")
            elif due_tag == "due_soon":
                meta_parts.append("Soon")
            if notes_flag:
                meta_parts.append(notes_flag)
            if att_count:
                meta_parts.append(f"{att_count} file{'s' if att_count != 1 else ''}")

            meta_y = bar_y + 11
            col_canvas.create_text(
                self.CARD_PAD_X + 14,
                meta_y,
                text=" · ".join(meta_parts),
                font=SMALL_FONT,
                fill=self.theme["disabled_fg"],
                anchor="nw",
                tags=(card_tag,),
            )

            card_bottom = meta_y + 22
            col_canvas.coords(rect_id, self.CARD_PAD_X, y, inner_w - self.CARD_PAD_X, card_bottom)
            col_canvas.coords(stripe_id, self.CARD_PAD_X, y + 1, self.CARD_PAD_X + 4, card_bottom - 1)
            self._card_rects[tid] = (col_canvas, rect_id)

            col_canvas.tag_bind(status_tag, "<Button-1>", lambda _e, t=tid: self.callbacks["toggle_complete"](t))
            col_canvas.tag_bind(card_tag, "<Enter>", lambda _e, t=tid: self._on_card_enter(t))
            col_canvas.tag_bind(card_tag, "<Leave>", lambda _e, t=tid: self._on_card_leave(t))
            col_canvas.tag_bind(card_tag, "<ButtonPress-1>", lambda e, t=tid, fn=fname: self._on_card_press(e, t, fn))
            col_canvas.tag_bind(card_tag, "<B1-Motion>", lambda e, t=tid, fn=fname: self._on_card_motion(e, t, fn))
            col_canvas.tag_bind(card_tag, "<ButtonRelease-1>", lambda e, t=tid, fn=fname: self._on_card_release(e, t, fn))
            col_canvas.tag_bind(card_tag, "<Double-1>", lambda _e, t=tid: self.callbacks["edit_task"](t))
            col_canvas.tag_bind(card_tag, "<Button-3>", lambda e, t=tid: self.callbacks["task_context"](e, t))

            y = card_bottom + self.CARD_GAP_Y

        col_canvas.configure(scrollregion=(0, 0, inner_w, y + 8))
        col_canvas.bind(
            "<MouseWheel>",
            lambda e, c=col_canvas: c.yview_scroll(int(-1 * (e.delta / 120)), "units"),
        )
        col_canvas.bind("<Button-4>", lambda _e, c=col_canvas: c.yview_scroll(-1, "units"))
        col_canvas.bind("<Button-5>", lambda _e, c=col_canvas: c.yview_scroll(1, "units"))

    def _on_card_enter(self, task_id):
        # Update hover state when the pointer enters a card.
        if self._hovered_task_id != task_id:
            self._hovered_task_id = task_id
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _on_card_leave(self, task_id):
        # Clear hover state when the pointer leaves a card.
        if self._hovered_task_id == task_id:
            self._hovered_task_id = None
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _select_folder(self, fname):
        # Notify controller that a column folder was selected.
        self.callbacks["select_folder"](fname)

    def _on_col_press(self, event, fname):
        # Start dragging a custom Kanban column header.
        if fname in SYSTEM_FOLDERS:
            return
        self._refresh_column_bounds()
        self._drag_col_name = fname
        self._drag_col_moved = False
        self._col_hover_target = None
        self._drop_insert_after = False
        self._select_folder(fname)
        self._show_col_ghost(fname, event.x_root, event.y_root)

    def _on_col_motion(self, event, fname):
        # Move the column drag ghost and update the insertion indicator.
        if self._drag_col_name != fname:
            return
        self._move_col_ghost(event.x_root, event.y_root)
        target, insert_after = self._movable_drop_slot(event.x_root)
        next_hover = target if (target and target != fname) else None
        if next_hover is not None:
            self._drag_col_moved = True
        if next_hover != self._col_hover_target or insert_after != self._drop_insert_after:
            self._col_hover_target = next_hover
            self._drop_insert_after = insert_after
            self._update_drop_indicator(next_hover, insert_after)
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _on_col_release(self, event, fname):
        # Commit column reordering if dragged to a new slot, then clean up.
        dragged = self._drag_col_name
        moved = self._drag_col_moved
        target = self._col_hover_target
        insert_after = self._drop_insert_after

        self._drag_col_name = None
        self._drag_col_moved = False
        self._col_hover_target = None
        self._drop_insert_after = False
        self._destroy_col_ghost()
        self._hide_drop_indicator()

        if not dragged or dragged != fname or dragged in SYSTEM_FOLDERS:
            return
        if not target:
            target, insert_after = self._movable_drop_slot(event.x_root)
        if moved and target and target != dragged and "move_column" in self.callbacks:
            self._last_render_key = None
            try:
                self.callbacks["move_column"](dragged, target, insert_after=insert_after)
            except TypeError:
                self.callbacks["move_column"](dragged, target)
        else:
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _movable_drop_slot(self, x_root):
        # Find the nearest movable column slot and before/after side for x_root.
        movable = [(fn, x0, x1) for fn, x0, x1 in self._column_bounds if fn not in SYSTEM_FOLDERS]
        if not movable:
            return None, False
        for fname, x0, x1 in movable:
            if x0 <= x_root <= x1:
                return fname, (x_root > (x0 + x1) * 0.5)
        if x_root < movable[0][1]:
            return movable[0][0], False
        if x_root > movable[-1][2]:
            return movable[-1][0], True
        return None, False

    def _movable_column_at_root_x(self, x_root):
        # Return the movable column containing x_root, if any.
        for fname, x0, x1 in self._column_bounds:
            if fname in SYSTEM_FOLDERS:
                continue
            if x0 <= x_root <= x1:
                return fname
        return None

    def _show_col_ghost(self, fname, x_root, y_root):
        # Create a floating preview label while dragging a column.
        self._destroy_col_ghost()
        win = tk.Toplevel(self)
        win.wm_overrideredirect(True)
        try:
            win.wm_attributes("-alpha", 0.92)
        except tk.TclError:
            pass
        lbl = tk.Label(
            win,
            text=f"  {fname}  ",
            font=DIALOG_BOLD_FONT,
            background=self.theme["select_bg"],
            foreground=self.theme["tree_selected_fg"],
            relief=tk.SOLID,
            borderwidth=1,
            padx=10,
            pady=6,
        )
        lbl.pack()
        self._drag_col_ghost = win
        self._move_col_ghost(x_root, y_root)

    def _move_col_ghost(self, x_root, y_root):
        # Reposition the floating column drag ghost.
        if self._drag_col_ghost is None:
            return
        try:
            self._drag_col_ghost.wm_geometry(f"+{int(x_root + 14)}+{int(y_root + 14)}")
        except tk.TclError:
            pass

    def _destroy_col_ghost(self):
        # Destroy the floating column drag ghost if present.
        win, self._drag_col_ghost = self._drag_col_ghost, None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _update_drop_indicator(self, target_fname, insert_after):
        # Position the vertical insertion bar beside target_fname.
        if not target_fname or target_fname not in self._column_frames:
            self._hide_drop_indicator()
            return
        col = self._column_frames[target_fname]
        try:
            col_x = col.winfo_x()
            col_w = col.winfo_width()
            col_h = col.winfo_height()
            if col_w <= 0 or col_h <= 0:
                self._hide_drop_indicator()
                return
            x = (col_x + col_w + 3) if insert_after else (col_x - 6)
            self._drop_indicator.configure(background=self.theme["select_bg"])
            self._drop_indicator.place(x=max(0, x), y=8, width=3, height=col_h)
            self._drop_indicator.lift()
        except tk.TclError:
            self._hide_drop_indicator()

    def _hide_drop_indicator(self):
        # Hide the column drop insertion indicator.
        try:
            self._drop_indicator.place_forget()
        except tk.TclError:
            pass

    def _on_card_press(self, _event, task_id, folder_name):
        # Begin dragging a task card and select it.
        self._refresh_column_bounds()
        self._drag_task_id = task_id
        self._drag_source_folder = folder_name
        self._card_drop_target = None
        self.callbacks["select_task"](task_id, folder_name)
        self.update_selection_visuals(task_id, folder_name)

    def _on_card_motion(self, event, task_id, _folder_name):
        # Highlight the destination column while dragging a card.
        if self._drag_task_id != task_id:
            return
        target = self._folder_at_root_x(event.x_root)
        if target != self._card_drop_target:
            self._card_drop_target = target
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _on_card_release(self, event, task_id, _folder_name):
        # Move the dragged card to target_folder if dropped on another column.
        dragged = self._drag_task_id
        source_folder = self._drag_source_folder
        self._drag_task_id = None
        self._drag_source_folder = None
        self._card_drop_target = None
        if dragged is None or dragged != task_id:
            return
        target_folder = self._folder_at_root_x(event.x_root)
        if target_folder and target_folder != source_folder:
            self.callbacks["move_task"](task_id, target_folder)
        else:
            self.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _folder_at_root_x(self, x_root):
        # Return the column folder name under x_root.
        for fname, x0, x1 in self._column_bounds:
            if x0 <= x_root <= x1:
                return fname
        return self._movable_column_at_root_x(x_root)


class AgendaListView(ttk.Frame):
    # Due-date grouped agenda view with inline status toggle, relative dates, and context menus.
    def __init__(self, parent, theme, callbacks):
        super().__init__(parent)
        self.theme = theme
        self.callbacks = callbacks
        self._last_treeview_theme_sig = None
        self._rendering = False
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        columns = ("folder", "meta", "progress", "priority", "due_date", "relative", "completed")
        self.tree = ttk.Treeview(self, columns=columns, show="tree headings", selectmode="browse")
        v_scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        h_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")

        for col_id, heading, width, minwidth, anchor in (
            ("#0", "Task", 520, 340, tk.W),
            ("folder", "Folder", 145, 110, tk.W),
            ("meta", "Notes / Files", 110, 90, tk.CENTER),
            ("progress", "Progress", 90, 75, tk.E),
            ("priority", "Priority", 95, 80, tk.CENTER),
            ("due_date", "Due Date", 115, 100, tk.CENTER),
            ("relative", "Timing", 115, 95, tk.CENTER),
            ("completed", "Done", 65, 60, tk.CENTER),
        ):
            self.tree.column(col_id, width=width, minwidth=minwidth, anchor=anchor)
            self.tree.heading(col_id, text=heading, anchor=anchor)

        self.apply_theme(theme)

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<<TreeviewOpen>>", self._on_group_toggle)
        self.tree.bind("<<TreeviewClose>>", self._on_group_toggle)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<ButtonPress-1>", self._on_press)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Return>", self._on_key_edit)
        self.tree.bind("<space>", self._on_key_toggle)

    def _on_group_toggle(self, _event=None):
        if self._rendering:
            return
        focus_iid = self.tree.focus()
        if focus_iid and focus_iid.startswith("group::"):
            key = focus_iid.split("group::", 1)[1]
            is_open = bool(self.tree.item(focus_iid, "open"))
            cb = self.callbacks.get("set_group_open")
            if callable(cb):
                cb(f"agenda::{key}", is_open)

    def apply_theme(self, theme):
        # Apply theme palette and treeview tags to the agenda view.
        self.theme = dict(theme)
        accent_bg = (
            theme.get("accent_bg")
            or theme.get("accent_board_bg")
            or theme.get("surface_bg")
            or theme["window_bg"]
        )
        try:
            style = ttk.Style(self)
            style.configure("AgendaAccent.TFrame", background=accent_bg)
            self.configure(style="AgendaAccent.TFrame")
        except tk.TclError:
            pass
        sig = (
            theme.get("mode"),
            theme.get("tree_base_bg"),
            theme.get("tree_alt_base_bg"),
            theme.get("tree_fg"),
            theme.get("tree_due_soon_fg"),
            theme.get("tree_overdue_fg"),
            theme.get("tree_completed_fg"),
            theme.get("disabled_fg"),
            theme.get("accent_header_bg"),
        )
        if sig != self._last_treeview_theme_sig:
            configure_treeview_tags(self.tree, theme)
            _apply_treeview_accent_fieldbackground(self.tree, theme)
            self._last_treeview_theme_sig = sig

    @staticmethod
    def _relative_due_label(due_str, completed_flag, parse_date_fn, today_date):
        # Format a human-readable relative timing label for a due date.
        if completed_flag == 1:
            return "Completed"
        try:
            due_dt = parse_date_fn(due_str)
        except Exception:
            return ""
        delta_days = (due_dt - today_date).days
        if delta_days < 0:
            n = abs(delta_days)
            return f"{n}d overdue"
        if delta_days == 0:
            return "Today"
        if delta_days == 1:
            return "Tomorrow"
        return f"In {delta_days}d"

    def render(
        self,
        tasks,
        attachment_counts,
        classify_due_fn,
        parse_date_fn,
        today_date,
        selected_task_id=None,
        group_states=None,
    ):
        # Group tasks by urgency/completion bucket and populate the agenda tree.
        self._rendering = True
        try:
            self.tree.delete(*self.tree.get_children())
            states = group_states or {}
            groups = {
                "overdue": ("Overdue", []),
                "due_soon": ("Due Within 7 Days", []),
                "normal": ("Upcoming / Later", []),
                "completed": ("Completed", []),
            }
            seen_folders = []
            for raw_task in tasks:
                task = coerce_task_record(raw_task)
                fname = task.folder or "General"
                if fname not in seen_folders:
                    seen_folders.append(fname)
                completed_flag = task.completed
                try:
                    due_str = normalize_date_str(task.due_date)
                except ValueError:
                    due_str = task.due_date
                if completed_flag == 1:
                    groups["completed"][1].append((task, due_str, "normal"))
                else:
                    tag = classify_due_fn(due_str, completed_flag)
                    groups[tag][1].append((task, due_str, tag))

            folder_rank = {name: idx for idx, name in enumerate(_order_folders_complete_last(seen_folders))}
            for key in groups:
                groups[key][1].sort(key=lambda entry: folder_rank.get(entry[0].folder or "General", len(folder_rank)))

            for key in ("overdue", "due_soon", "normal", "completed"):
                title, items = groups[key]
                g_iid = f"group::{key}"
                state_key = f"agenda::{key}"
                if state_key in states:
                    is_open = bool(states[state_key])
                elif key == "completed":
                    is_open = False
                else:
                    is_open = bool(items) or key in ("overdue", "due_soon")
                self.tree.insert("", tk.END, iid=g_iid, text=f"{title} ({len(items)})", open=is_open, tags=("folder_node",))
                if not items:
                    self.tree.insert(
                        g_iid,
                        tk.END,
                        iid=f"empty::{key}",
                        text="No tasks in this group",
                        values=("", "", "", "", "", "", ""),
                        tags=("muted_row",),
                    )
                    continue
                for idx, (task, due_str, tag) in enumerate(items):
                    tid = task.id
                    parity_tag = "even_row" if (idx % 2 == 0) else "odd_row"
                    prio_key = str(task.priority or "medium").strip().lower()
                    prio_tag = f"prio_{prio_key}" if prio_key in ("high", "medium", "low") else "prio_medium"
                    row_tags = [parity_tag]
                    if task.completed == 1:
                        row_tags.append("completed")
                    else:
                        row_tags.append(prio_tag)
                        if tag in ("due_soon", "overdue"):
                            row_tags.append(tag)

                    has_notes = task.has_notes
                    att_count = int(attachment_counts.get(tid, task.attachment_count))
                    meta_parts = []
                    if has_notes:
                        meta_parts.append("Notes")
                    if att_count:
                        meta_parts.append(f"{att_count} file{'s' if att_count != 1 else ''}")
                    meta_str = " · ".join(meta_parts) if meta_parts else "—"

                    rel_str = self._relative_due_label(due_str, task.completed, parse_date_fn, today_date)
                    values = (
                        task.folder or "General",
                        meta_str,
                        f"{task.progress}%",
                        str(task.priority or "Medium").capitalize(),
                        due_str,
                        rel_str,
                        "✓" if task.completed == 1 else "○",
                    )
                    self.tree.insert(g_iid, tk.END, iid=f"task::{tid}", text=task.description, values=values, tags=tuple(row_tags))

            if selected_task_id is not None:
                target = f"task::{selected_task_id}"
                if self.tree.exists(target):
                    parent_iid = self.tree.parent(target)
                    self.tree.selection_set(target)
                    if not parent_iid or self.tree.item(parent_iid, "open"):
                        self.tree.see(target)
        finally:
            self._rendering = False

    def _on_select(self, _event=None):
        # Forward task selection changes to the controller.
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self.callbacks["select_task"](int(sel[0].split("task::", 1)[1]), None)

    def _on_press(self, event):
        # Select clicked row and toggle completion when clicking the Done column.
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#8":
                self.callbacks["toggle_complete"](int(row_id.split("task::", 1)[1]))
                return "break"

    def _on_double_click(self, event):
        # Open edit for a task row, or new task for a group row.
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        if row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            self.callbacks["edit_task"](int(row_id.split("task::", 1)[1]))
            return "break"
        if row_id.startswith("group::") and "new_task" in self.callbacks:
            active_folder = self.callbacks.get("active_folder")
            if callable(active_folder):
                active_folder = active_folder()
            folder = active_folder if (active_folder and active_folder != "All") else "General"
            self.callbacks["new_task"](folder)
            return "break"

    def _on_right_click(self, event):
        # Show the task context menu on right-clicking a task row.
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            self.callbacks["task_context"](event, int(row_id.split("task::", 1)[1]))
            return "break"

    def _on_key_edit(self, _event=None):
        # Edit the currently selected task on Enter.
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self.callbacks["edit_task"](int(sel[0].split("task::", 1)[1]))
            return "break"

    def _on_key_toggle(self, _event=None):
        # Toggle completion for the currently selected task on Space.
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self.callbacks["toggle_complete"](int(sel[0].split("task::", 1)[1]))
            return "break"


class AttachmentTooltip:
    # Hover tooltip controller for attachment listboxes.
    def __init__(self, widget):
        self.widget = widget
        self.tip_win = None
        self._after_id = None
        self._last_index = None
        self.widget.bind("<Motion>", self._on_motion, add="+")
        for seq in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            self.widget.bind(seq, self._on_leave, add="+")

    def _on_motion(self, event):
        # Show or update the tooltip for the listbox item under the cursor.
        if not hasattr(self.widget, "nearest"):
            return
        idx = self.widget.nearest(event.y)
        bbox = self.widget.bbox(idx) if idx >= 0 else None
        if bbox is None or not (bbox[1] <= event.y <= bbox[1] + bbox[3]):
            if self._after_id is None:
                self._after_id = self.widget.after(50, self.hide)
            return
        if idx != self._last_index or self.tip_win is None:
            self._last_index = idx
            self.hide()
            provider = getattr(self.widget, "tooltip_text_provider", None)
            text = provider(idx) if callable(provider) else ""
            if text:
                theme = get_theme_palette(self.widget)
                win = tk.Toplevel(self.widget)
                win.wm_overrideredirect(True)
                win.wm_geometry(f"+{max(0, event.x_root + 14)}+{max(0, event.y_root + 14)}")
                tk.Label(
                    win,
                    text=text,
                    font=SMALL_FONT,
                    justify=tk.LEFT,
                    anchor=tk.W,
                    background=theme["tooltip_bg"],
                    foreground=theme["tooltip_fg"],
                    relief=tk.SOLID,
                    borderwidth=1,
                    padx=10,
                    pady=6,
                ).pack()
                self.tip_win = win

    def _on_leave(self, _event=None):
        # Hide the tooltip when leaving the widget or pressing a button.
        self._last_index = None
        self.hide()

    def hide(self):
        # Cancel any pending timer and destroy the tooltip window.
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        win, self.tip_win = self.tip_win, None
        if win is not None:
            try:
                win.withdraw()
                win.destroy()
            except tk.TclError:
                pass


class FirstBootSetupDialog(tk.Toplevel):
    # Prompts the user on first run to create a new DB or pick an existing one.
    def __init__(self, parent):
        super().__init__(parent)
        self.title(f"Welcome to {APP_NAME}")
        self.resizable(False, False)
        self.choice = "new"

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(
            frame,
            f"Welcome to {APP_TITLE_FULL}",
            "Choose how you would like to initialize your task database.",
        )

        card = ttk.LabelFrame(frame, text="Database Setup", padding=(14, 10))
        card.pack(fill=tk.X, pady=(0, 14))

        self.mode_var = tk.StringVar(value="new")
        ttk.Radiobutton(card, text="Start a new database", variable=self.mode_var, value="new").pack(anchor=tk.W, pady=(0, 6))
        ttk.Radiobutton(card, text="Select an existing database file...", variable=self.mode_var, value="existing").pack(anchor=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        ttk.Button(frame, text="Continue", style="Accent.TButton", command=self._on_continue, width=14).pack(anchor=tk.E)

        _apply_dialog_theme(self, parent)
        self.bind("<Return>", lambda _e: self._on_continue())
        self.bind("<Escape>", lambda _e: self._on_continue())
        self.protocol("WM_DELETE_WINDOW", self._on_continue)
        make_modal(self, parent)
        self.wait_window()

    def _on_continue(self):
        # Record the selected startup choice and close the dialog.
        self.choice = self.mode_var.get()
        _close_modal(self)


class ProgressDialog(tk.Toplevel):
    # Displays a modal determinate progress bar for long-running tasks like CSV I/O.
    def __init__(self, parent, title, heading, maximum=100):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text=heading, style="DialogHeading.TLabel", anchor=tk.W).pack(anchor=tk.W, pady=(0, 8))
        self.status_var = tk.StringVar(value="Preparing...")
        ttk.Label(frame, textvariable=self.status_var, style="Muted.TLabel", anchor=tk.W, wraplength=420).pack(
            anchor=tk.W, pady=(0, 10)
        )

        safe_max = max(1, int(maximum or 1))
        self.progressbar = ttk.Progressbar(frame, orient=tk.HORIZONTAL, length=420, mode="determinate", maximum=safe_max)
        self.progressbar.pack(fill=tk.X)

        _apply_dialog_theme(self, parent)
        self.protocol("WM_DELETE_WINDOW", lambda: None)
        make_modal(self, parent)
        self.update_idletasks()

    def update_progress(self, value, maximum=None, status_text=None):
        if not self.winfo_exists():
            return
        if maximum is not None:
            self.progressbar.configure(maximum=max(1, int(maximum)))
        self.progressbar["value"] = max(0, min(float(self.progressbar["maximum"]), float(value)))
        if status_text is not None:
            self.status_var.set(status_text)
        self.update_idletasks()
        self.update()

    def close(self):
        _close_modal(self)


class PrintOptionsDialog(tk.Toplevel):
    # Options modal for configuring task print/export scope, filters, layout, and output action.
    def __init__(self, parent, folders, current_folder="All", theme=None):
        super().__init__(parent)
        self.top = self
        self.title("Print / Export Report")
        self.resizable(False, False)
        self.result = None

        folder_list = list(folders) if folders else ["General"]
        default_scope = "all" if current_folder == "All" else "current_folder"

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(frame, "Print / Export Report", "Choose task scope, filters, layout, and output destination.")

        scope_box = ttk.LabelFrame(frame, text="Scope & Folders", padding=(14, 10))
        scope_box.pack(fill=tk.X, pady=(0, 10))

        self.scope_var = tk.StringVar(value=default_scope)
        scope_row = ttk.Frame(scope_box)
        scope_row.pack(fill=tk.X, pady=(0, 6))
        for label, val in (
            ("Current view", "current_folder"),
            ("All folders", "all"),
            ("Selected folders", "selected_folders"),
        ):
            ttk.Radiobutton(scope_row, text=label, variable=self.scope_var, value=val, command=self._sync_folder_list).pack(
                side=tk.LEFT, padx=(0, 14)
            )

        self.folder_listbox = tk.Listbox(
            scope_box,
            font=DIALOG_FONT,
            height=min(5, max(3, len(folder_list))),
            selectmode=tk.MULTIPLE,
            exportselection=False,
        )
        for idx, fname in enumerate(folder_list):
            self.folder_listbox.insert(tk.END, fname)
            if fname == current_folder:
                self.folder_listbox.selection_set(idx)
        self.folder_listbox.pack(fill=tk.X)
        self._folder_names = folder_list
        self._sync_folder_list()

        filter_box = ttk.LabelFrame(frame, text="Filters & Sorting", padding=(14, 10))
        filter_box.pack(fill=tk.X, pady=(0, 10))
        filter_box.columnconfigure(1, weight=1)

        ttk.Label(filter_box, text="Title:", font=DIALOG_BOLD_FONT).grid(row=0, column=0, sticky=tk.W, padx=(0, 10), pady=(0, 6))
        self.title_var = tk.StringVar(value=f"{APP_TITLE_FULL} — Task Report")
        ttk.Entry(filter_box, textvariable=self.title_var, font=DIALOG_FONT, width=42).grid(row=0, column=1, sticky="ew", pady=(0, 6))

        ttk.Label(filter_box, text="Status:", font=DIALOG_BOLD_FONT).grid(row=1, column=0, sticky=tk.W, padx=(0, 10), pady=(0, 6))
        status_row = ttk.Frame(filter_box)
        status_row.grid(row=1, column=1, sticky=tk.W, pady=(0, 6))
        self.status_var = tk.StringVar(value="all")
        for label, val in (("All", "all"), ("Open only", "incomplete"), ("Completed only", "completed")):
            ttk.Radiobutton(status_row, text=label, variable=self.status_var, value=val).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(filter_box, text="Priority:", font=DIALOG_BOLD_FONT).grid(row=2, column=0, sticky=tk.W, padx=(0, 10), pady=(0, 6))
        prio_sort_row = ttk.Frame(filter_box)
        prio_sort_row.grid(row=2, column=1, sticky=tk.W, pady=(0, 6))
        self.priority_var = tk.StringVar(value="All")
        ttk.Combobox(prio_sort_row, textvariable=self.priority_var, values=["All", "High", "Medium", "Low"], state="readonly", width=12).pack(
            side=tk.LEFT, padx=(0, 16)
        )
        ttk.Label(prio_sort_row, text="Sort by:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        self.sort_var = tk.StringVar(value="manual")
        ttk.Combobox(
            prio_sort_row,
            textvariable=self.sort_var,
            values=["manual", "due_date", "priority", "progress", "status", "name"],
            state="readonly",
            width=14,
        ).pack(side=tk.LEFT)

        ttk.Label(filter_box, text="Due range:", font=DIALOG_BOLD_FONT).grid(row=3, column=0, sticky=tk.W, padx=(0, 10))
        date_row = ttk.Frame(filter_box)
        date_row.grid(row=3, column=1, sticky=tk.W)
        ttk.Label(date_row, text="From:").pack(side=tk.LEFT, padx=(0, 4))
        self.date_from_var = tk.StringVar(value="")
        ttk.Entry(date_row, textvariable=self.date_from_var, width=12).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(date_row, text="To:").pack(side=tk.LEFT, padx=(0, 4))
        self.date_to_var = tk.StringVar(value="")
        ttk.Entry(date_row, textvariable=self.date_to_var, width=12).pack(side=tk.LEFT, padx=(0, 12))
        self.overdue_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(date_row, text="Overdue only", variable=self.overdue_var).pack(side=tk.LEFT)

        out_box = ttk.LabelFrame(frame, text="Content, Layout & Output", padding=(14, 10))
        out_box.pack(fill=tk.X, pady=(0, 14))

        checks_row = ttk.Frame(out_box)
        checks_row.pack(fill=tk.X, pady=(0, 6))
        self.notes_var = tk.BooleanVar(value=True)
        self.attachments_var = tk.BooleanVar(value=True)
        self.empty_folders_var = tk.BooleanVar(value=False)
        self.landscape_var = tk.BooleanVar(value=False)
        self.compact_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(checks_row, text="Notes", variable=self.notes_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(checks_row, text="Attachments", variable=self.attachments_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(checks_row, text="Empty folders", variable=self.empty_folders_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(checks_row, text="Landscape", variable=self.landscape_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(checks_row, text="Compact", variable=self.compact_var).pack(side=tk.LEFT)

        action_row = ttk.Frame(out_box)
        action_row.pack(fill=tk.X)
        ttk.Label(action_row, text="Action:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 8))
        self.action_var = tk.StringVar(value="preview_browser")
        for label, val in (
            ("Browser Preview", "preview_browser"),
            ("Print to PDF", "export_pdf"),
            ("Export HTML", "export_html"),
            ("Direct Print", "direct_print"),
        ):
            ttk.Radiobutton(action_row, text=label, variable=self.action_var, value=val).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Cancel", command=lambda: _close_modal(self), width=11).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Run", style="Accent.TButton", command=self._on_run, width=12).pack(side=tk.RIGHT, padx=(0, 8))

        _apply_dialog_theme(self, parent)
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)

    def _sync_folder_list(self):
        enabled = self.scope_var.get() == "selected_folders"
        self.folder_listbox.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    def _on_run(self):
        selected = [self._folder_names[i] for i in self.folder_listbox.curselection()]
        self.result = {
            "title": (self.title_var.get() or "").strip(),
            "scope": self.scope_var.get(),
            "selected_folders": selected,
            "status_filter": self.status_var.get(),
            "priority_filter": self.priority_var.get(),
            "overdue_only": bool(self.overdue_var.get()),
            "date_from": (self.date_from_var.get() or "").strip(),
            "date_to": (self.date_to_var.get() or "").strip(),
            "sort_by": self.sort_var.get(),
            "include_notes": bool(self.notes_var.get()),
            "include_attachments": bool(self.attachments_var.get()),
            "include_empty_folders": bool(self.empty_folders_var.get()),
            "landscape": bool(self.landscape_var.get()),
            "compact": bool(self.compact_var.get()),
            "action": self.action_var.get(),
        }
        _close_modal(self)


class ConfirmDialog(tk.Toplevel):
    # Themed yes/no confirmation modal matching StatusDialog/DuplicateImportDialog.
    def __init__(self, parent, title, heading, body, confirm_text="Yes", cancel_text="No", is_danger=False):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.confirmed = False
        theme = get_theme_palette(parent)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)

        badge = "!" if is_danger else "?"
        badge_color = theme["error_fg"] if is_danger else theme["tree_due_soon_fg"]

        top = ttk.Frame(frame)
        top.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            top,
            text=badge,
            font=("TkDefaultFont", 14, "bold"),
            foreground=badge_color,
            background=theme["dialog_bg"],
            width=2,
        ).pack(side=tk.LEFT, padx=(0, 8))

        title_col = ttk.Frame(top)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            title_col,
            text=heading,
            font=DIALOG_HEADING_FONT,
            foreground=badge_color,
            background=theme["dialog_bg"],
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=440,
        ).pack(anchor=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))
        ttk.Label(frame, text=body, font=DIALOG_FONT, justify=tk.LEFT, wraplength=460).pack(anchor=tk.W, pady=(0, 14))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text=cancel_text, command=self._on_cancel, width=12).pack(side=tk.RIGHT)
        confirm_style = "Danger.TButton" if is_danger else "Accent.TButton"
        ttk.Button(btns, text=confirm_text, style=confirm_style, command=self._on_confirm, width=14).pack(
            side=tk.RIGHT, padx=(0, 8)
        )

        _apply_dialog_theme(self, parent)
        self.bind("<Return>", lambda _e: self._on_confirm())
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        make_modal(self, parent)
        self.wait_window()

    def _on_confirm(self):
        self.confirmed = True
        _close_modal(self)

    def _on_cancel(self):
        self.confirmed = False
        _close_modal(self)


class DuplicateImportDialog(tk.Toplevel):
    # Themed confirmation dialog prompting whether to import duplicate CSV tasks.
    def __init__(self, parent, duplicate_count):
        super().__init__(parent)
        self.title("Duplicate Tasks Found")
        self.resizable(False, False)
        self.import_duplicates = False
        theme = get_theme_palette(parent)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)

        top = ttk.Frame(frame)
        top.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            top,
            text="!",
            font=("TkDefaultFont", 14, "bold"),
            foreground=theme["tree_due_soon_fg"],
            background=theme["dialog_bg"],
            width=2,
        ).pack(side=tk.LEFT, padx=(0, 8))

        title_col = ttk.Frame(top)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            title_col,
            text="Duplicate Tasks Found",
            font=DIALOG_HEADING_FONT,
            foreground=theme["dialog_fg"],
            background=theme["dialog_bg"],
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=440,
        ).pack(anchor=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))

        body = (
            f"Found {duplicate_count} duplicate task(s) in the CSV.\n\n"
            "Do you still want to import them?"
        )
        ttk.Label(frame, text=body, font=DIALOG_FONT, justify=tk.LEFT, wraplength=460).pack(anchor=tk.W, pady=(0, 14))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Skip Duplicates", command=self._on_skip, width=16).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Import Duplicates", style="Accent.TButton", command=self._on_import, width=18).pack(
            side=tk.RIGHT, padx=(0, 8)
        )

        _apply_dialog_theme(self, parent)
        self.bind("<Escape>", lambda _e: self._on_skip())
        self.protocol("WM_DELETE_WINDOW", self._on_skip)
        make_modal(self, parent)
        self.wait_window()

    def _on_import(self):
        self.import_duplicates = True
        _close_modal(self)

    def _on_skip(self):
        self.import_duplicates = False
        _close_modal(self)


class StatusDialog(tk.Toplevel):
    # Displays a single-button status or error summary modal with selectable, scrollable body text.
    def __init__(self, parent, title, heading, body, is_error=False, use_mono=False):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        theme = get_theme_palette(parent)
        body_font = MONO_FONT if use_mono else DIALOG_FONT

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)

        badge = "!" if is_error else "✓"
        badge_color = theme["error_fg"] if is_error else theme["success_fg"]

        top = ttk.Frame(frame)
        top.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            top,
            text=badge,
            font=("TkDefaultFont", 14, "bold"),
            foreground=badge_color,
            background=theme["dialog_bg"],
            width=2,
        ).pack(side=tk.LEFT, padx=(0, 8))

        title_col = ttk.Frame(top)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            title_col,
            text=heading,
            font=DIALOG_HEADING_FONT,
            foreground=badge_color,
            background=theme["dialog_bg"],
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=460,
        ).pack(anchor=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))

        body_lines = (body or "").splitlines()
        max_visible_lines = 14
        is_scrollable = len(body_lines) > max_visible_lines
        visible_lines = max(2, min(max_visible_lines, len(body_lines) + 1))

        body_row = ttk.Frame(frame)
        body_row.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        body_row.columnconfigure(0, weight=1)
        body_row.rowconfigure(0, weight=1)

        body_text = tk.Text(
            body_row,
            font=body_font,
            foreground=theme["dialog_fg"],
            background=theme["dialog_bg"],
            wrap=tk.WORD,
            width=62,
            height=visible_lines,
            relief=tk.SOLID if is_scrollable else tk.FLAT,
            borderwidth=1 if is_scrollable else 0,
            highlightthickness=0,
            cursor="xterm",
        )
        body_text._flush_dialog_bg = not is_scrollable
        body_text.insert("1.0", body or "")
        body_text.configure(state=tk.DISABLED)
        body_text.grid(row=0, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(body_row, orient=tk.VERTICAL, command=body_text.yview)
        body_text.configure(yscrollcommand=scrollbar.set)
        if is_scrollable:
            scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 0))

        def _copy_body(_event=None):
            # Copy selected or full dialog body text to the clipboard.
            try:
                sel = body_text.get(tk.SEL_FIRST, tk.SEL_LAST)
            except tk.TclError:
                sel = body_text.get("1.0", "end-1c")
            if sel:
                self.clipboard_clear()
                self.clipboard_append(sel)
            return "break"

        def _scroll_units(delta):
            # Scroll the read-only body text by unit deltas.
            body_text.yview_scroll(delta, "units")
            return "break"

        body_text.bind("<Control-c>", _copy_body)
        body_text.bind("<Control-C>", _copy_body)
        body_text.bind("<Command-c>", _copy_body)
        body_text.bind("<Button-1>", lambda _e: body_text.focus_set(), add="+")
        if is_scrollable:
            body_text.bind("<MouseWheel>", lambda e: _scroll_units(int(-1 * (e.delta / 120))))
            body_text.bind("<Button-4>", lambda _e: _scroll_units(-3))
            body_text.bind("<Button-5>", lambda _e: _scroll_units(3))
            body_text.bind("<Up>", lambda _e: _scroll_units(-1))
            body_text.bind("<Down>", lambda _e: _scroll_units(1))
            body_text.bind("<Prior>", lambda _e: (body_text.yview_scroll(-1, "pages"), "break")[1])
            body_text.bind("<Next>", lambda _e: (body_text.yview_scroll(1, "pages"), "break")[1])

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(6, 12))
        footer = ttk.Frame(frame)
        footer.pack(fill=tk.X)
        if is_scrollable:
            ttk.Label(
                footer,
                text="Scroll for more ↕ (wheel / arrows)",
                style="Muted.TLabel",
            ).pack(side=tk.LEFT)
        btn_style = "Danger.TButton" if is_error else "Accent.TButton"
        ttk.Button(footer, text="OK", style=btn_style, command=lambda: _close_modal(self), width=12).pack(side=tk.RIGHT)

        _apply_dialog_theme(self, parent)
        body_text.configure(
            font=body_font,
            background=theme["surface_bg"] if is_scrollable else theme["dialog_bg"],
            highlightthickness=0,
        )
        self.bind("<Return>", lambda _e: _close_modal(self))
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()


class StartupAttentionDialog(tk.Toplevel):
    # Summarizes tasks due within 7 days or overdue grouped by folder.
    def __init__(self, parent, due_soon_entries, overdue_entries):
        super().__init__(parent)
        self.title("Tasks that need attention")
        self.resizable(False, False)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(frame, "Tasks that need attention", "Summary of upcoming and overdue items by folder.")

        for label, entries in (("Due within 7 days", due_soon_entries), ("Overdue", overdue_entries)):
            box = ttk.LabelFrame(frame, text=label, padding=(14, 10))
            box.pack(fill=tk.X, pady=(0, 10))
            box.columnconfigure(0, weight=1)
            if entries:
                for folder_name, count in entries:
                    row = ttk.Frame(box)
                    row.pack(fill=tk.X, pady=2)
                    ttk.Label(row, text=folder_name, font=DIALOG_FONT).pack(side=tk.LEFT)
                    ttk.Label(row, text=str(count), font=DIALOG_BOLD_FONT).pack(side=tk.RIGHT)
            else:
                ttk.Label(box, text="None", style="Muted.TLabel").pack(anchor=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(4, 12))
        ttk.Button(frame, text="OK", style="Accent.TButton", command=lambda: _close_modal(self), width=12).pack(anchor=tk.E)

        _apply_dialog_theme(self, parent)
        self.bind("<Return>", lambda _e: _close_modal(self))
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()


class ScopeSelectionDialog(tk.Toplevel):
    # Lets the user choose between all tasks or a single folder for export/printing.
    def __init__(self, parent, title, heading, all_label, folder_label, folders, action_buttons):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.selected_scope = None
        folder_list = list(folders) if folders else ["General"]

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(frame, heading, "Export or print either the full database or a single folder.")

        box = ttk.LabelFrame(frame, text="Scope", padding=(14, 10))
        box.pack(fill=tk.X, pady=(0, 14))

        self.mode_var = tk.StringVar(value="all")
        ttk.Radiobutton(box, text=all_label, variable=self.mode_var, value="all", command=self._sync_combo).pack(anchor=tk.W, pady=(0, 6))

        row = ttk.Frame(box)
        row.pack(anchor=tk.W, fill=tk.X)
        ttk.Radiobutton(row, text=folder_label, variable=self.mode_var, value="folder", command=self._sync_combo).pack(side=tk.LEFT, padx=(0, 8))
        self.folder_var = tk.StringVar(value=folder_list[0])
        self.folder_combo = ttk.Combobox(row, textvariable=self.folder_var, values=folder_list, state="disabled", font=DIALOG_FONT, width=26)
        self.folder_combo.pack(side=tk.LEFT)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        for idx, (text, width, callback, side) in enumerate(action_buttons):
            btn_style = "Accent.TButton" if (idx == 0 and side == tk.LEFT) else "TButton"
            ttk.Button(btns, text=text, style=btn_style, width=width, command=lambda cb=callback: cb(self)).pack(
                side=side, padx=(0, 8) if side == tk.LEFT else 0
            )

        _apply_dialog_theme(self, parent)
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()

    def _sync_combo(self):
        # Enable the folder combobox only when single-folder scope is selected.
        self.folder_combo.configure(state="readonly" if self.mode_var.get() == "folder" else "disabled")

    def get_scope(self):
        # Return "All" or the validated folder name, or None if invalid.
        if self.mode_var.get() == "folder":
            chosen = self.folder_var.get().strip()
            if not chosen:
                StatusDialog(self, "No Folder Selected", "No folder selected.", "Please select a folder.", is_error=True)
                return None
            return chosen
        return "All"


class PreferencesDialog(tk.Toplevel):
    # Configures startup behavior, view mode, sorting, theme, menu style, and reminders.
    def __init__(self, parent, folders, current_prefs, on_change_prefs=None):
        super().__init__(parent)
        self.title("Preferences")
        self.resizable(False, False)
        self.on_change_prefs = on_change_prefs

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(frame, "Preferences", "Changes save automatically and apply immediately.")

        startup_box = ttk.LabelFrame(frame, text="Startup & Views", padding=(14, 10))
        startup_box.pack(fill=tk.X, pady=(0, 12))
        startup_box.columnconfigure(1, weight=1)

        ttk.Label(startup_box, text="Folder state on open:", font=DIALOG_BOLD_FONT).grid(
            row=0, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        self.startup_folders_var = tk.StringVar(value=current_prefs.get("startup_folder_state", "open"))
        state_row = ttk.Frame(startup_box)
        state_row.grid(row=0, column=1, sticky=tk.W, pady=(0, 8))
        for label, val in (("Open all", "open"), ("Close all", "closed"), ("Remember last", "remember")):
            ttk.Radiobutton(
                state_row, text=label, variable=self.startup_folders_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 12))

        folder_options = ["All"] + list(folders)
        default_view = current_prefs.get("default_folder_view", "All")
        if default_view not in folder_options:
            default_view = "All"
        ttk.Label(startup_box, text="Default folder filter:", font=DIALOG_BOLD_FONT).grid(
            row=1, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        self.default_view_var = tk.StringVar(value=default_view)
        view_combo = ttk.Combobox(
            startup_box, textvariable=self.default_view_var, values=folder_options, state="readonly", font=DIALOG_FONT, width=28
        )
        view_combo.grid(row=1, column=1, sticky=tk.W, pady=(0, 8))
        view_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_live())

        ttk.Label(startup_box, text="Default layout view:", font=DIALOG_BOLD_FONT).grid(
            row=2, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        cur_mode = current_prefs.get("default_view_mode", VIEW_TREE)
        self.default_view_mode_var = tk.StringVar(value=cur_mode if cur_mode in VALID_VIEW_MODES else VIEW_TREE)
        mode_row = ttk.Frame(startup_box)
        mode_row.grid(row=2, column=1, sticky=tk.W, pady=(0, 8))
        for label, val in (("Tree View", "tree"), ("Kanban Board", "kanban"), ("Agenda View", "agenda")):
            ttk.Radiobutton(
                mode_row, text=label, variable=self.default_view_mode_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(startup_box, text="Default sort order:", font=DIALOG_BOLD_FONT).grid(
            row=3, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        self.default_sort_var = tk.StringVar(value=current_prefs.get("default_sort_by", "date"))
        sort_row = ttk.Frame(startup_box)
        sort_row.grid(row=3, column=1, sticky=tk.W, pady=(0, 8))
        for label, val in (("Due Date", "date"), ("Progress", "progress"), ("Priority", "priority"), ("Manual", "none")):
            ttk.Radiobutton(
                sort_row, text=label, variable=self.default_sort_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(startup_box, text="Default database directory:", font=DIALOG_BOLD_FONT).grid(
            row=4, column=0, sticky=tk.W, padx=(0, 12)
        )
        db_dir_row = ttk.Frame(startup_box)
        db_dir_row.grid(row=4, column=1, sticky="ew")
        db_dir_row.columnconfigure(0, weight=1)
        self.default_db_dir_var = tk.StringVar(value=(current_prefs.get("default_db_dir") or "").strip())
        db_dir_entry = ttk.Entry(db_dir_row, textvariable=self.default_db_dir_var, font=DIALOG_FONT, width=32)
        db_dir_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        db_dir_entry.bind("<FocusOut>", lambda _e: self._apply_live())
        db_dir_entry.bind("<Return>", lambda _e: (self._apply_live(), "break")[1])
        ttk.Button(db_dir_row, text="Browse...", command=self._browse_default_db_dir, width=9).grid(row=0, column=1, padx=(0, 4))
        ttk.Button(db_dir_row, text="Reset", command=self._reset_default_db_dir, width=7).grid(row=0, column=2)

        appear_box = ttk.LabelFrame(frame, text="Appearance & Reminders", padding=(14, 10))
        appear_box.pack(fill=tk.X, pady=(0, 14))
        appear_box.columnconfigure(1, weight=1)

        ttk.Label(appear_box, text="Desktop theme:", font=DIALOG_BOLD_FONT).grid(
            row=0, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        cur_theme = normalize_theme_mode(current_prefs.get("theme_mode", "kde"))
        self.theme_label_var = tk.StringVar(value=_THEME_TO_LABEL.get(cur_theme, THEME_DISPLAY_OPTIONS[0][0]))
        theme_combo = ttk.Combobox(
            appear_box,
            textvariable=self.theme_label_var,
            values=[lbl for lbl, _ in THEME_DISPLAY_OPTIONS],
            state="readonly",
            font=DIALOG_FONT,
            width=28,
        )
        theme_combo.grid(row=0, column=1, sticky=tk.W, pady=(0, 8))
        theme_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_live())

        ttk.Label(appear_box, text="Menu style:", font=DIALOG_BOLD_FONT).grid(
            row=1, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 8)
        )
        cur_menu_mode = current_prefs.get("menu_mode", MENU_MODE_RIBBON)
        self.menu_mode_var = tk.StringVar(value=cur_menu_mode if cur_menu_mode in VALID_MENU_MODES else MENU_MODE_RIBBON)
        menu_row = ttk.Frame(appear_box)
        menu_row.grid(row=1, column=1, sticky=tk.W, pady=(0, 8))
        for label, val in (("Ribbon Menu", MENU_MODE_RIBBON), ("Classic Menu", MENU_MODE_CLASSIC)):
            ttk.Radiobutton(
                menu_row, text=label, variable=self.menu_mode_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(appear_box, text="Startup reminders:", font=DIALOG_BOLD_FONT).grid(
            row=2, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 4)
        )
        self.show_alert_var = tk.BooleanVar(value=bool(current_prefs.get("show_startup_alert", True)))
        ttk.Checkbutton(
            appear_box,
            text="Show alert for tasks due within 7 days or overdue on startup",
            variable=self.show_alert_var,
            command=self._apply_live,
        ).grid(row=2, column=1, sticky=tk.W, pady=(0, 4))

        ttk.Label(appear_box, text="Kanban columns:", font=DIALOG_BOLD_FONT).grid(
            row=3, column=0, sticky=tk.W, padx=(0, 12), pady=(0, 4)
        )
        self.hide_general_kanban_var = tk.BooleanVar(value=bool(current_prefs.get("hide_general_in_kanban", False)))
        ttk.Checkbutton(
            appear_box,
            text="Hide 'General' column in Kanban view",
            variable=self.hide_general_kanban_var,
            command=self._apply_live,
        ).grid(row=3, column=1, sticky=tk.W, pady=(0, 4))

        ttk.Label(appear_box, text="Workspace panels:", font=DIALOG_BOLD_FONT).grid(
            row=4, column=0, sticky=tk.W, padx=(0, 12)
        )
        self.hide_detail_pane_var = tk.BooleanVar(value=bool(current_prefs.get("hide_detail_pane", False)))
        ttk.Checkbutton(
            appear_box,
            text="Hide 'Task Details & Markdown Notes' section",
            variable=self.hide_detail_pane_var,
            command=self._apply_live,
        ).grid(row=4, column=1, sticky=tk.W)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="OK", style="Accent.TButton", command=self._on_close, width=12).pack(side=tk.RIGHT)

        _apply_dialog_theme(self, parent)
        self.bind("<Return>", lambda _e: self._on_close())
        self.bind("<Escape>", lambda _e: self._on_close())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        make_modal(self, parent)
        self.wait_window()

    def _browse_default_db_dir(self):
        # Pick a default directory for storing SQLite database files.
        current = (self.default_db_dir_var.get() or "").strip()
        initial_dir = os.path.expanduser(current) if current else get_default_db_dir()
        if not os.path.isdir(initial_dir):
            initial_dir = get_data_dir()
        chosen = filedialog.askdirectory(
            parent=self,
            initialdir=initial_dir,
            title="Default Database Directory",
        )
        if chosen:
            self.default_db_dir_var.set(os.path.abspath(chosen))
            self._apply_live()

    def _reset_default_db_dir(self):
        # Clear custom default database directory to fall back to the app data directory.
        self.default_db_dir_var.set("")
        self._apply_live()

    def _collect_prefs(self):
        # Gather and validate current preference control values.
        sort_val = self.default_sort_var.get()
        mode_val = self.default_view_mode_var.get()
        menu_val = self.menu_mode_var.get()
        theme_val = _LABEL_TO_THEME.get(self.theme_label_var.get(), "kde")
        return {
            "startup_folder_state": self.startup_folders_var.get(),
            "default_folder_view": self.default_view_var.get() or "All",
            "default_view_mode": mode_val if mode_val in VALID_VIEW_MODES else VIEW_TREE,
            "default_sort_by": sort_val if sort_val in ("date", "progress", "priority", "none") else "date",
            "default_db_dir": (self.default_db_dir_var.get() or "").strip(),
            "theme_mode": theme_val,
            "menu_mode": menu_val if menu_val in VALID_MENU_MODES else MENU_MODE_RIBBON,
            "show_startup_alert": self.show_alert_var.get(),
            "hide_general_in_kanban": self.hide_general_kanban_var.get(),
            "hide_detail_pane": self.hide_detail_pane_var.get(),
        }

    def _apply_live(self):
        # Push preference changes to the callback and re-theme this dialog without extra flicker.
        prefs = self._collect_prefs()
        if self.on_change_prefs:
            self.on_change_prefs(prefs)
        if self.winfo_exists():
            _apply_dialog_theme(self, self.master)

    def _on_close(self):
        # Flush final preference changes and close the dialog.
        self._apply_live()
        _close_modal(self)


class LinuxInstallGuideDialog(tk.Toplevel):
    # Displays Linux package install commands only for missing system components.
    def __init__(self, parent, missing_commands):
        super().__init__(parent)
        self.title("Linux Install Guide")
        self.resizable(False, False)
        self.missing_commands = list(missing_commands or [])
        theme = get_theme_palette(parent)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(
            frame,
            "Linux Install Guide",
            "Commands for missing optional system components on common Linux distributions.",
        )

        missing_label = ", ".join(self.missing_commands) if self.missing_commands else "None"
        ttk.Label(frame, text=f"Missing detected: {missing_label}", font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 8))

        guide_text = get_linux_install_guide(self.missing_commands)
        txt = tk.Text(
            frame,
            font=MONO_FONT,
            width=72,
            height=14,
            wrap=tk.WORD,
            relief=tk.SOLID,
            borderwidth=1,
            background=theme["surface_bg"],
            foreground=theme["dialog_fg"],
        )
        txt.insert("1.0", guide_text)
        txt.configure(state=tk.DISABLED)
        txt.pack(fill=tk.BOTH, expand=True, pady=(0, 12))

        def _copy_all():
            self.clipboard_clear()
            self.clipboard_append(guide_text)

        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Copy Guide", command=_copy_all, width=14).pack(side=tk.LEFT)
        ttk.Button(btns, text="Close", style="Accent.TButton", command=lambda: _close_modal(self), width=12).pack(side=tk.RIGHT)

        _apply_dialog_theme(self, parent)
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()


class AboutDialog(tk.Toplevel):
    # Shows version, licensing, active SQLite database metadata, system info, and optional print dependencies.
    def __init__(self, parent, db_full_path, db_size_kb, task_count, icon_path=None, system_info=None):
        super().__init__(parent)
        self.parent = parent
        self.title(f"About {APP_NAME}")
        self.resizable(False, False)
        self._icon_photo = None
        self._theme = get_theme_palette(parent)
        self.system_info = system_info or get_system_info_summary(db_full_path)
        self.print_deps = get_optional_print_dependencies_status()

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)

        header_row = ttk.Frame(frame)
        header_row.pack(fill=tk.X, pady=(0, 10))

        loaded = self._load_scaled_icon(icon_path, target_size=64)
        if loaded is not None:
            self._icon_photo = loaded
            ttk.Label(header_row, image=self._icon_photo).pack(side=tk.LEFT, padx=(0, 14))

        title_col = ttk.Frame(header_row)
        title_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(title_col, text=f"{APP_NAME} ({APP_VERSION})", style="DialogHeading.TLabel", anchor=tk.W).pack(anchor=tk.W)
        ttk.Label(title_col, text="© 2026/7 Kira Herdman", style="Muted.TLabel", anchor=tk.W).pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(title_col, text="Licensed under the GNU General Public License v3 (GPLv3).", style="Muted.TLabel", anchor=tk.W).pack(anchor=tk.W, pady=(2, 0))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        db_box = ttk.LabelFrame(frame, text="Database Information", padding=(14, 10))
        db_box.pack(fill=tk.X, pady=(0, 10))
        db_box.columnconfigure(1, weight=1)

        rows = (
            ("Database:", get_database_display_name(db_full_path) or "—"),
            ("Path:", db_full_path or "—"),
            ("Size:", f"{db_size_kb} KB"),
            ("Tasks:", str(task_count)),
        )
        for r_idx, (label, val) in enumerate(rows):
            ttk.Label(db_box, text=label, font=DIALOG_BOLD_FONT).grid(row=r_idx, column=0, sticky=tk.NW, padx=(0, 10), pady=2)
            ttk.Label(db_box, text=str(val), font=DIALOG_FONT, wraplength=460, justify=tk.LEFT).grid(row=r_idx, column=1, sticky=tk.W, pady=2)

        sys_box = ttk.LabelFrame(frame, text="System Information", padding=(14, 10))
        sys_box.pack(fill=tk.X, pady=(0, 10))
        sys_box.columnconfigure(1, weight=1)

        info = self.system_info
        cpu_txt = f"{info.get('cpu_model', 'Unavailable')} ({info.get('cpu_cores', 0)} cores)"
        ram_total = info.get("ram_total")
        ram_avail = info.get("ram_avail")
        if ram_total is not None and ram_avail is not None:
            ram_txt = f"{format_bytes_large(ram_avail)} available / {format_bytes_large(ram_total)} total"
        elif ram_total is not None:
            ram_txt = f"{format_bytes_large(ram_total)} total"
        else:
            ram_txt = "Unavailable"

        disk_total = info.get("disk_total")
        disk_free = info.get("disk_free")
        if disk_total is not None and disk_free is not None:
            disk_txt = f"{format_bytes_large(disk_free)} free / {format_bytes_large(disk_total)} total ({info.get('disk_path', '')})"
        else:
            disk_txt = "Unavailable"

        comp_parts = [
            f"{c['command']}: {'OK' if c['installed'] else 'Missing'}"
            for c in (info.get("components") or [])
        ]
        comp_txt = ", ".join(comp_parts) if comp_parts else "Unavailable"

        sys_rows = (
            ("OS:", info.get("os") or sys.platform),
            ("CPU:", cpu_txt),
            ("RAM:", ram_txt),
            ("Disk:", disk_txt),
            ("Components:", comp_txt),
        )
        for r_idx, (label, val) in enumerate(sys_rows):
            ttk.Label(sys_box, text=label, font=DIALOG_BOLD_FONT).grid(row=r_idx, column=0, sticky=tk.NW, padx=(0, 10), pady=2)
            ttk.Label(sys_box, text=str(val), font=DIALOG_FONT, wraplength=460, justify=tk.LEFT).grid(row=r_idx, column=1, sticky=tk.W, pady=2)

        deps_box = ttk.LabelFrame(frame, text="Optional Print & PDF Dependencies", padding=(14, 10))
        deps_box.pack(fill=tk.X, pady=(0, 14))
        deps_box.columnconfigure(1, weight=1)

        dep_rows = []
        for dep in self.print_deps:
            status = f"OK ({dep['path']})" if dep["installed"] else f"Missing ({dep['package_hint']})"
            dep_rows.append((f"{dep['command']}:", f"{status} — {dep['description']}"))
        for r_idx, (label, val) in enumerate(dep_rows):
            ttk.Label(deps_box, text=label, font=DIALOG_BOLD_FONT).grid(row=r_idx, column=0, sticky=tk.NW, padx=(0, 10), pady=1)
            ttk.Label(deps_box, text=val, font=SMALL_FONT, wraplength=460, justify=tk.LEFT).grid(row=r_idx, column=1, sticky=tk.W, pady=1)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        footer = ttk.Frame(frame)
        footer.pack(fill=tk.X)

        missing_cmds = list(info.get("missing_commands") or [])
        missing_print_cmds = [d["command"] for d in self.print_deps if not d["installed"]]
        all_missing_cmds = list(dict.fromkeys(missing_cmds + missing_print_cmds))
        if all_missing_cmds:
           ttk.Button(
               footer,
               text="Install Guide...",
            command=lambda cmds=all_missing_cmds: LinuxInstallGuideDialog(self, cmds),
            width=16,
          ).pack(side=tk.LEFT)

        ttk.Button(footer, text="OK", style="Accent.TButton", command=lambda: _close_modal(self), width=12).pack(side=tk.RIGHT)

        self.apply_theme(self._theme)
        self.bind("<Return>", lambda _e: _close_modal(self))
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.bind("<<ThemeChanged>>", lambda _e: self.apply_theme())
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()

    def apply_theme(self, theme=None):
        # Apply theme palette to the About dialog.
        if not self.winfo_exists():
            return
        self._theme = dict(theme) if theme is not None else get_theme_palette(self.parent)
        try:
            self.configure(background=self._theme["dialog_bg"])
        except tk.TclError:
            pass
        apply_theme_to_widget(self, self._theme)

    @staticmethod
    def _load_scaled_icon(icon_path, target_size=64):
        # Load an app icon image and subsample it to roughly target_size.
        if not icon_path or not os.path.isfile(icon_path):
            return None
        try:
            img = tk.PhotoImage(file=icon_path)
            w, h = img.width(), img.height()
            if w > 0 and h > 0:
                longest = max(w, h)
                if longest > target_size:
                    factor = max(1, longest // target_size)
                    if factor > 1:
                        img = img.subsample(factor, factor)
            return img
        except tk.TclError:
            return None


class FolderEditorDialog(tk.Toplevel):
    # Creates a new folder or edits an existing folder's name and icon.
    def __init__(self, parent, folders, get_icon_fn, preselected_folder=None, mode="edit"):
        super().__init__(parent)
        self.mode = mode if mode in ("edit", "create") else "edit"
        is_create = self.mode == "create"
        heading = "New Folder" if is_create else "Edit Folder"
        self.title(heading)
        self.resizable(False, False)
        self.result = None

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(
            frame,
            heading,
            "Create a folder for grouping tasks." if is_create else "Rename a folder or change its icon.",
        )

        self.folders = list(folders)
        start_idx = 0
        if not is_create:
            list_box = ttk.LabelFrame(frame, text="Folders", padding=(10, 8))
            list_box.pack(fill=tk.X, pady=(0, 12))
            self.listbox = tk.Listbox(list_box, font=DIALOG_FONT, width=42, height=min(7, max(3, len(self.folders))), exportselection=False)
            for f in self.folders:
                self.listbox.insert(tk.END, f"{get_icon_fn(f)}  {f}")
            start_idx = self.folders.index(preselected_folder) if preselected_folder in self.folders else 0
            self.listbox.selection_set(start_idx)
            self.listbox.pack(fill=tk.X)
        else:
            self.listbox = None

        form = ttk.LabelFrame(frame, text="Details", padding=(12, 10))
        form.pack(fill=tk.X, pady=(0, 14))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Name:", font=DIALOG_BOLD_FONT).grid(row=0, column=0, sticky=tk.W, padx=(0, 10), pady=(0, 8))
        initial_name = "" if is_create else self.folders[start_idx]
        self.name_var = tk.StringVar(value=initial_name)
        name_entry = ttk.Entry(form, textvariable=self.name_var, font=DIALOG_FONT, width=34)
        name_entry.grid(row=0, column=1, sticky="ew", pady=(0, 8))

        ttk.Label(form, text="Icon:", font=DIALOG_BOLD_FONT).grid(row=1, column=0, sticky=tk.W, padx=(0, 10))
        icon_row = ttk.Frame(form)
        icon_row.grid(row=1, column=1, sticky=tk.W)

        start_icon = get_icon_fn(None) if is_create else get_icon_fn(self.folders[start_idx])
        choices = list(FOLDER_ICON_CHOICES)
        if start_icon not in choices:
            choices.insert(0, start_icon)
        self.icon_var = tk.StringVar(value=start_icon)
        self.icon_combo = ttk.Combobox(icon_row, textvariable=self.icon_var, values=choices, state="readonly", font=("Arial", 12), width=7)
        self.icon_combo.pack(side=tk.LEFT, padx=(0, 10))

        self.preview_var = tk.StringVar(value=f"{self.icon_var.get()} {self.name_var.get().strip()}")
        ttk.Label(icon_row, textvariable=self.preview_var, font=DIALOG_BOLD_FONT).pack(side=tk.LEFT)

        self.name_var.trace_add("write", self._on_change)
        self.icon_var.trace_add("write", self._on_change)
        if self.listbox is not None:
            self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select(get_icon_fn))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="Cancel", command=lambda: _close_modal(self), width=10).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self._on_save, width=11).pack(side=tk.LEFT)

        _apply_dialog_theme(self, parent)
        if is_create:
            name_entry.focus_set()
        self.bind("<Return>", lambda _e: self._on_save())
        self.bind("<Control-s>", lambda _e: self._on_save())
        self.bind("<Escape>", lambda _e: _close_modal(self))
        self.protocol("WM_DELETE_WINDOW", lambda: _close_modal(self))
        make_modal(self, parent)
        self.wait_window()

    def _on_change(self, *_args):
        # Update the live icon + name preview label.
        self.preview_var.set(f"{self.icon_var.get()} {self.name_var.get().strip()}")

    def _on_select(self, get_icon_fn):
        # Populate name and icon fields from the selected folder row.
        if self.listbox is None:
            return
        sel = self.listbox.curselection()
        if not sel:
            return
        fname = self.folders[sel[0]]
        self.name_var.set(fname)
        ficon = get_icon_fn(fname)
        vals = list(self.icon_combo["values"])
        if ficon not in vals:
            vals.insert(0, ficon)
            self.icon_combo["values"] = vals
        self.icon_var.set(ficon)

    def _on_save(self):
        # Validate inputs, store self.result, and close the dialog.
        try:
            new_name = validate_folder_name(self.name_var.get())
        except ValueError as exc:
            StatusDialog(self, "Invalid Folder", "Invalid folder name.", str(exc), is_error=True)
            return
        if new_name in {"General", "Complete"}:
            StatusDialog(
                self,
                "Protected Name",
                "Protected folder name.",
                "'General' and 'Complete' are reserved system folders.",
                is_error=True,
            )
            return
        chosen_icon = self.icon_var.get().strip() or get_default_icon_for_folder(new_name)

        if self.mode == "create":
            self.result = (new_name, chosen_icon)
            _close_modal(self)
            return

        sel = self.listbox.curselection() if self.listbox is not None else ()
        if not sel:
            StatusDialog(self, "No Selection", "No folder selected.", "Please select a folder from the list.", is_error=True)
            return
        self.result = (self.folders[sel[0]], new_name, chosen_icon)
        _close_modal(self)


class DatePickerPopup(tk.Toplevel):
    # Fast calendar popup for selecting a due date in DD/MM/YYYY format (pooled on main thread).
    def __init__(self, parent, initial_date_str, on_select, pooled=False):
        super().__init__(parent)
        self.withdraw()
        self.title("Choose Due Date")
        self.resizable(False, False)
        self.on_select = on_select
        self.pooled = bool(pooled)
        self._day_cells = []
        self._cell_colors = {}
        self._header_labels = []

        try:
            current_dt = datetime.strptime((initial_date_str or "").strip(), DATE_FORMAT)
        except ValueError:
            current_dt = datetime.now()

        self.selected_date = current_dt.date()
        self.view_year = self.selected_date.year
        self.view_month = self.selected_date.month

        self.theme = get_theme_palette(parent)
        dialog_bg = self.theme.get("dialog_bg") or "#f0f0f0"
        self.configure(background=dialog_bg)

        self._dialog_fg = self.theme.get("dialog_fg") or "#000000"
        self._select_bg = self.theme.get("select_bg") or "#0078d7"
        self._select_fg = self.theme.get("tree_selected_fg") or "#ffffff"
        self._card_bg = self.theme.get("card_bg") or dialog_bg
        self._card_sel_bg = self.theme.get("card_selected_bg") or self._select_bg
        self._hover_bg = self.theme.get("button_hover_bg") or self._card_sel_bg
        self._tree_fg = self.theme.get("tree_fg") or self._dialog_fg
        self._disabled_fg = self.theme.get("disabled_fg") or "#888888"

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        nav = ttk.Frame(outer)
        nav.pack(fill=tk.X, pady=(0, 10))
        ttk.Button(nav, text="◀", width=3, command=self._prev_month).pack(side=tk.LEFT)
        self.month_lbl = ttk.Label(nav, text="", font=DIALOG_BOLD_FONT, anchor=tk.CENTER)
        self.month_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        ttk.Button(nav, text="▶", width=3, command=self._next_month).pack(side=tk.RIGHT)

        self.grid_frame = tk.Frame(outer, background=dialog_bg)
        self.grid_frame.pack(fill=tk.BOTH, expand=True)
        self._build_grid_cells(dialog_bg)

        ttk.Separator(outer, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(10, 8))
        quick = ttk.Frame(outer)
        quick.pack(fill=tk.X)
        ttk.Button(
            quick,
            text="Today",
            style="Accent.TButton",
            width=9,
            command=lambda: self._pick(datetime.now().date()),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            quick,
            text="+7 Days",
            width=9,
            command=lambda: self._pick(datetime.now().date() + timedelta(days=7)),
        ).pack(side=tk.LEFT)
        ttk.Button(quick, text="Cancel", width=9, command=self._dismiss).pack(side=tk.RIGHT)

        self._render_calendar(datetime.now().date())
        self.bind("<Control-Left>", lambda _e: self._prev_month())
        self.bind("<Control-Right>", lambda _e: self._next_month())
        self.bind("<Return>", lambda _e: self._pick(self.selected_date))
        self.bind("<Escape>", lambda _e: self._dismiss())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.protocol("WM_DELETE_WINDOW", self._dismiss)

        if not self.pooled:
            make_modal(self, parent)
            if self.state() == "withdrawn":
                self.deiconify()

    def _on_destroy(self, event):
        if event.widget is not self:
            return
        self.on_select = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        global _CACHED_DATE_PICKER, _CACHED_DATE_PICKER_THEME_SIG
        if _CACHED_DATE_PICKER is self:
            _CACHED_DATE_PICKER = None
            _CACHED_DATE_PICKER_THEME_SIG = None

    def _apply_palette(self, theme):
        self.theme = dict(theme)
        dialog_bg = self.theme.get("dialog_bg") or "#f0f0f0"
        self._dialog_fg = self.theme.get("dialog_fg") or "#000000"
        self._select_bg = self.theme.get("select_bg") or "#0078d7"
        self._select_fg = self.theme.get("tree_selected_fg") or "#ffffff"
        self._card_bg = self.theme.get("card_bg") or dialog_bg
        self._card_sel_bg = self.theme.get("card_selected_bg") or self._select_bg
        self._hover_bg = self.theme.get("button_hover_bg") or self._card_sel_bg
        self._tree_fg = self.theme.get("tree_fg") or self._dialog_fg
        self._disabled_fg = self.theme.get("disabled_fg") or "#888888"

        try:
            self.configure(background=dialog_bg)
            self.grid_frame.configure(background=dialog_bg)
        except tk.TclError:
            pass
        for lbl in self._header_labels:
            try:
                lbl.configure(background=dialog_bg, foreground=self._disabled_fg)
            except tk.TclError:
                pass
        for row_btns in self._day_cells:
            for btn in row_btns:
                try:
                    btn.configure(activebackground=self._select_bg, activeforeground=self._select_fg)
                except tk.TclError:
                    pass
        apply_theme_to_widget(self, self.theme)

    def reconfigure_for(self, parent, initial_date_str, on_select):
        if not self.winfo_exists():
            return
        self.on_select = on_select
        new_theme = get_theme_palette(parent)
        if _theme_picker_sig(new_theme) != _theme_picker_sig(self.theme):
            self._apply_palette(new_theme)

        try:
            current_dt = datetime.strptime((initial_date_str or "").strip(), DATE_FORMAT)
        except ValueError:
            current_dt = datetime.now()

        self.selected_date = current_dt.date()
        self.view_year = self.selected_date.year
        self.view_month = self.selected_date.month
        self._render_calendar(datetime.now().date())

        try:
            self.withdraw()
        except tk.TclError:
            pass
        try:
            if parent is not None and parent.winfo_exists():
                self.transient(parent)
        except tk.TclError:
            pass
        make_modal(self, parent)
        if self.state() == "withdrawn":
            self.deiconify()

    def _dismiss(self):
        self.on_select = None
        if self.pooled:
            try:
                self.grab_release()
            except tk.TclError:
                pass
            try:
                self.withdraw()
            except tk.TclError:
                pass
        else:
            _close_modal(self)

    def _build_grid_cells(self, dialog_bg):
        for col, day_name in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
            lbl = tk.Label(
                self.grid_frame,
                text=day_name,
                font=DIALOG_BOLD_FONT,
                anchor=tk.CENTER,
                width=4,
                background=dialog_bg,
                foreground=self._disabled_fg,
            )
            lbl.grid(row=0, column=col, padx=2, pady=(0, 4))
            self._header_labels.append(lbl)

        for row_idx in range(1, 7):
            row_btns = []
            for col_idx in range(7):
                btn = tk.Button(
                    self.grid_frame,
                    text="",
                    width=4,
                    relief=tk.FLAT,
                    bd=1,
                    activebackground=self._select_bg,
                    activeforeground=self._select_fg,
                )
                btn.grid(row=row_idx, column=col_idx, padx=2, pady=2, sticky="nsew")
                btn.bind("<Enter>", lambda _e, b=btn: self._on_cell_enter(b))
                btn.bind("<Leave>", lambda _e, b=btn: self._on_cell_leave(b))
                row_btns.append(btn)
            self._day_cells.append(row_btns)

    def _on_cell_enter(self, btn):
        info = self._cell_colors.get(btn)
        if info and not info["selected"]:
            btn.configure(background=info["hover_bg"])

    def _on_cell_leave(self, btn):
        info = self._cell_colors.get(btn)
        if info:
            btn.configure(background=info["bg"])

    def _prev_month(self):
        if self.view_month == 1:
            self.view_month = 12
            self.view_year -= 1
        else:
            self.view_month -= 1
        self._render_calendar()

    def _next_month(self):
        if self.view_month == 12:
            self.view_month = 1
            self.view_year += 1
        else:
            self.view_month += 1
        self._render_calendar()

    def _render_calendar(self, today=None):
        if today is None:
            today = datetime.now().date()
        self.month_lbl.configure(text=f"{calendar.month_name[self.view_month]} {self.view_year}")

        weeks = get_cached_month_dates(self.view_year, self.view_month, firstweekday=0)
        num_weeks = len(weeks)

        for r_idx in range(6):
            row_btns = self._day_cells[r_idx]
            if r_idx < num_weeks:
                week = weeks[r_idx]
                for c_idx, day_date in enumerate(week):
                    btn = row_btns[c_idx]
                    in_month = day_date.month == self.view_month
                    is_selected = day_date == self.selected_date
                    is_today = day_date == today

                    if is_selected:
                        bg, fg, font = self._select_bg, self._select_fg, DIALOG_BOLD_FONT
                    elif is_today:
                        bg, fg, font = self._card_sel_bg, self._tree_fg, DIALOG_BOLD_FONT
                    else:
                        bg = self._card_bg
                        fg = self._tree_fg if in_month else self._disabled_fg
                        font = SMALL_FONT

                    btn.configure(
                        text=str(day_date.day),
                        font=font,
                        background=bg,
                        foreground=fg,
                        command=lambda d=day_date: self._pick(d),
                    )
                    if not btn.winfo_ismapped():
                        btn.grid()
                    self._cell_colors[btn] = {"bg": bg, "hover_bg": self._hover_bg, "selected": is_selected}
            else:
                for btn in row_btns:
                    if btn.winfo_ismapped():
                        btn.grid_remove()

    def _pick(self, picked_date):
        callback = self.on_select
        self._dismiss()
        if callable(callback):
            callback(picked_date.strftime(DATE_FORMAT))


def _get_or_warm_date_picker(parent, initial_date_str=None, on_select=None, show=False):
    global _CACHED_DATE_PICKER, _CACHED_DATE_PICKER_THEME_SIG
    theme = get_theme_palette(parent)
    sig = _theme_picker_sig(theme)

    picker = _CACHED_DATE_PICKER
    if picker is not None:
        try:
            if not picker.winfo_exists():
                picker = None
        except tk.TclError:
            picker = None

    if picker is None:
        picker = DatePickerPopup(
            parent,
            initial_date_str or datetime.now().strftime(DATE_FORMAT),
            on_select,
            pooled=True,
        )
        _CACHED_DATE_PICKER = picker
        _CACHED_DATE_PICKER_THEME_SIG = sig

    if show:
        picker.reconfigure_for(parent, initial_date_str, on_select)
    return picker


class TaskDialog(tk.Toplevel):
    # Creates or edits a task, its Markdown notes, and its file attachments.
    def __init__(
        self,
        parent,
        title,
        folders,
        default_folder="General",
        initial_data=None,
        on_add_folder=None,
        initial_attachments=None,
        on_temp_file=None,
        load_attachment_data_fn=None,
    ):
        super().__init__(parent)
        self.withdraw()
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.title(title)
        self.resizable(False, False)
        self.result = None
        self.folder_added = False
        self.on_add_folder = on_add_folder
        self.on_temp_file = on_temp_file
        self.load_attachment_data_fn = load_attachment_data_fn
        self._updating_desc = False
        self._updating_more_info = False
        self._md_tag_after_id = None
        self._is_x11 = is_x11_session()
        folder_list = list(folders)
        self.attachments = [dict(a) for a in (initial_attachments or [])][:MAX_ATTACHMENTS_PER_TASK]

        today_str = datetime.now().strftime(DATE_FORMAT)
        desc_val = initial_data.get("description", "") if initial_data else ""
        more_info_val = initial_data.get("more_info", "") if initial_data else ""
        prog_val = str(initial_data.get("progress", 0)) if initial_data else "0"
        prio_val = initial_data.get("priority", "Medium").capitalize() if initial_data else "Medium"
        raw_due = initial_data.get("due_date", today_str) if initial_data else today_str
        try:
            due_val = normalize_date_str(raw_due)
        except ValueError:
            due_val = today_str
        folder_val = initial_data.get("folder", default_folder) if initial_data else default_folder
        if folder_val not in folder_list:
            folder_list.append(folder_val)
        comp_val = bool(initial_data.get("completed", 0)) if initial_data else False

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        _add_dialog_header(frame, title, "Configure task metadata, notes, and file attachments.")

        details_box = ttk.LabelFrame(frame, text="Task Details", padding=(14, 10))
        details_box.pack(fill=tk.X, pady=(0, 12))
        details_box.columnconfigure(1, weight=1)

        ttk.Label(details_box, text="Description:", font=DIALOG_BOLD_FONT).grid(row=0, column=0, sticky=tk.NW, pady=4, padx=(0, 12))
        desc_box = ttk.Frame(details_box)
        desc_box.grid(row=0, column=1, sticky="ew", pady=4)
        desc_box.columnconfigure(0, weight=1)
        self.desc_var = tk.StringVar(value=desc_val[:MAX_DESCRIPTION_LEN])
        self.desc_var.trace_add("write", self._on_desc_change)
        self.desc_entry = ttk.Entry(desc_box, textvariable=self.desc_var, font=DIALOG_FONT, width=64)
        self.desc_entry.grid(row=0, column=0, sticky="ew")
        self.desc_count_var = tk.StringVar(value=f"{len(self.desc_var.get())}/{MAX_DESCRIPTION_LEN}")
        ttk.Label(desc_box, textvariable=self.desc_count_var, style="Muted.TLabel").grid(row=1, column=0, sticky=tk.E, pady=(2, 0))

        ttk.Label(details_box, text="Folder:", font=DIALOG_BOLD_FONT).grid(row=1, column=0, sticky=tk.W, pady=4, padx=(0, 12))
        folder_row = ttk.Frame(details_box)
        folder_row.grid(row=1, column=1, sticky=tk.W, pady=4)
        self.folder_var = tk.StringVar(value=folder_val)
        self.folder_combo = ttk.Combobox(folder_row, textvariable=self.folder_var, values=folder_list, state="readonly", font=DIALOG_FONT, width=28)
        self.folder_combo.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(folder_row, text="+ New Folder", command=self._add_folder_inline, width=13).pack(side=tk.LEFT)

        meta_row = ttk.Frame(details_box)
        meta_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        ttk.Label(meta_row, text="Progress:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        prog_opts = sorted({str(i) for i in range(0, 101, 10)} | {prog_val}, key=int)
        self.prog_var = tk.StringVar(value=prog_val)
        ttk.Combobox(meta_row, textvariable=self.prog_var, values=prog_opts, state="readonly", font=DIALOG_FONT, width=8).pack(side=tk.LEFT, padx=(0, 18))

        ttk.Label(meta_row, text="Priority:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        self.prio_var = tk.StringVar(value=prio_val)
        for p in ("Low", "Medium", "High"):
            ttk.Radiobutton(meta_row, text=p, variable=self.prio_var, value=p).pack(side=tk.LEFT, padx=(0, 8))

        due_comp_row = ttk.Frame(details_box)
        due_comp_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 2))

        ttk.Label(due_comp_row, text="Due Date:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        self.due_var = tk.StringVar(value=due_val)
        ttk.Entry(due_comp_row, textvariable=self.due_var, font=DIALOG_FONT, width=14).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(due_comp_row, text="📅 Pick...", command=self._open_date_picker, width=10).pack(side=tk.LEFT, padx=(0, 24))

        self.comp_var = tk.BooleanVar(value=comp_val)
        ttk.Checkbutton(due_comp_row, text="Completed", variable=self.comp_var, command=self._on_completed_toggled).pack(side=tk.LEFT)

        content_tabs = ttk.Notebook(frame)
        content_tabs.pack(fill=tk.BOTH, expand=True, pady=(0, 12))

        notes_tab = ttk.Frame(content_tabs, padding=(12, 10))
        notes_tab.columnconfigure(0, weight=1)
        notes_tab.rowconfigure(0, weight=1)
        content_tabs.add(notes_tab, text="Notes")

        text_wrap = ttk.Frame(notes_tab)
        text_wrap.grid(row=0, column=0, sticky="nsew")
        text_wrap.columnconfigure(0, weight=1)
        text_wrap.rowconfigure(0, weight=1)
        self.more_info_text = tk.Text(
            text_wrap, font=DIALOG_FONT, width=70, height=7, wrap=tk.WORD, padx=8, pady=6, relief=tk.SOLID, borderwidth=1
        )
        more_scroll = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=self.more_info_text.yview)
        self.more_info_text.configure(yscrollcommand=more_scroll.set)
        self.more_info_text.grid(row=0, column=0, sticky="nsew")
        more_scroll.grid(row=0, column=1, sticky="ns")
        if more_info_val:
            self.more_info_text.insert("1.0", more_info_val[:MAX_MORE_INFO_LEN])
        self.more_info_text.edit_modified(False)

        notes_footer = ttk.Frame(notes_tab)
        notes_footer.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        notes_footer.columnconfigure(0, weight=1)
        ttk.Label(notes_footer, text="Supports # headings, **bold**, *italic*, `code`, and lists.", style="Muted.TLabel").grid(row=0, column=0, sticky=tk.W)
        self.more_count_var = tk.StringVar(value=f"{len(self._get_more_info())}/{MAX_MORE_INFO_LEN}")
        ttk.Label(notes_footer, textvariable=self.more_count_var, style="Muted.TLabel").grid(row=0, column=1, sticky=tk.E)
        self.more_info_text.bind("<<Modified>>", self._on_more_info_modified)

        att_tab = ttk.Frame(content_tabs, padding=(12, 10))
        att_tab.columnconfigure(0, weight=1)
        att_tab.rowconfigure(0, weight=1)
        att_label = f"Attachments ({len(self.attachments)}/{MAX_ATTACHMENTS_PER_TASK})"
        content_tabs.add(att_tab, text=att_label)

        list_wrap = ttk.Frame(att_tab)
        list_wrap.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        list_wrap.columnconfigure(0, weight=1)
        list_wrap.rowconfigure(0, weight=1)
        self.att_listbox = tk.Listbox(list_wrap, font=DIALOG_FONT, height=4, selectmode=tk.SINGLE, exportselection=False)
        att_scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.att_listbox.yview)
        self.att_listbox.configure(yscrollcommand=att_scroll.set)
        self.att_listbox.grid(row=0, column=0, sticky="nsew")
        att_scroll.grid(row=0, column=1, sticky="ns")
        self.att_listbox.bind("<<ListboxSelect>>", lambda _e: self._refresh_program_status())
        self.att_listbox.bind("<Double-1>", lambda _e: self._on_open_file())
        self.att_listbox.tooltip_text_provider = self._get_att_tooltip
        self._att_tooltip = AttachmentTooltip(self.att_listbox)

        att_bar = ttk.Frame(att_tab)
        att_bar.grid(row=1, column=0, sticky="ew")
        for label, width, cmd in (
            ("Attach File...", 13, self._on_attach_file),
            ("Download...", 12, self._on_download_file),
            ("Delete File", 11, self._on_delete_file),
            ("Open File", 10, self._on_open_file),
        ):
            ttk.Button(att_bar, text=label, width=width, command=cmd).pack(side=tk.LEFT, padx=(0, 6))

        self.program_status_var = tk.StringVar()
        ttk.Label(att_tab, textvariable=self.program_status_var, style="Muted.TLabel", anchor=tk.W).grid(
            row=2, column=0, sticky=tk.W, pady=(6, 0)
        )
        self._refresh_attachments()

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 12))
        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="Cancel", command=self._on_cancel, width=11).pack(side=tk.RIGHT)
        self.save_btn = ttk.Button(btn_row, text="Save Task", style="Accent.TButton", command=self._on_save, width=14)
        self.save_btn.pack(side=tk.RIGHT, padx=(0, 8))

        _apply_dialog_theme(self, parent)
        theme = get_theme_palette(self)
        configure_note_markdown_tags(self.more_info_text, theme)
        apply_note_markdown_tags(self.more_info_text, self._get_more_info())
        self.desc_entry.focus_set()
        self.desc_entry.bind("<Return>", lambda _e: (self._on_save(), "break")[1])
        self.bind("<Control-Return>", lambda _e: (self._on_save(), "break")[1])
        self.bind("<Control-s>", lambda _e: (self._on_save(), "break")[1])
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.update_idletasks()
        req_w = self.winfo_reqwidth()
        req_h = self.winfo_reqheight()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        pos_x = max(0, (screen_w - req_w) // 2) if screen_w > 0 else 0
        pos_y = max(0, (screen_h - req_h) // 2) if screen_h > 0 else 0
        self.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")
        make_modal(self, parent)
        if self.state() == "withdrawn":
            self.deiconify()
        self.update_idletasks()
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            pass

        # Precompute calendar grids on a background thread when editing a task with a due date.
        try:
            init_dt = datetime.strptime(due_val, DATE_FORMAT)
            _prewarm_month_grids_background(init_dt.year, init_dt.month)
        except ValueError:
            _prewarm_month_grids_background()

        self.wait_window()

    def _cancel_md_timer(self):
        if self._md_tag_after_id is not None:
            try:
                self.after_cancel(self._md_tag_after_id)
            except tk.TclError:
                pass
            self._md_tag_after_id = None

    def _on_cancel(self):
        self._cancel_md_timer()
        _close_modal(self)

    def _open_date_picker(self):
        if self._is_x11:
            StatusDialog(
                self,
                "Date Picker Unavailable",
                "Calendar popup disabled on X11.",
                "Enter the due date manually in DD/MM/YYYY format.",
                is_error=False,
            )
            return
        # Open the pooled Toplevel date picker window for this dialog.
        _get_or_warm_date_picker(
            self,
            initial_date_str=self.due_var.get(),
            on_select=self.due_var.set,
            show=True,
        )

    def _selected_attachment_index(self):
        # Return the index of the selected attachment, or None.
        sel = self.att_listbox.curselection()
        if not sel:
            return None
        idx = sel[0]
        return idx if 0 <= idx < len(self.attachments) else None

    def _selected_attachment(self):
        # Return the selected attachment dict, or None.
        idx = self._selected_attachment_index()
        return self.attachments[idx] if idx is not None else None

    def _get_attachment_bytes(self, att):
        # Return cached bytes or lazily fetch BLOB payload via callback.
        if att.get("file_data") is not None:
            return bytes(att["file_data"])
        att_id = att.get("id")
        if att_id is not None and callable(self.load_attachment_data_fn):
            data = bytes(self.load_attachment_data_fn(att_id))
            att["file_data"] = data
            return data
        raise RuntimeError(f"Attachment data unavailable for '{att.get('filename', 'file')}'.")

    def _get_att_tooltip(self, idx):
        # Build tooltip text describing the OS handler for attachment idx.
        if not (0 <= idx < len(self.attachments)):
            return ""
        info = _check_program_for_file(self.attachments[idx]["filename"])
        return f"Program: {info['summary']}\n{info['detail']}"

    def _refresh_attachments(self):
        # Reload the attachments listbox and preserve selection where possible.
        prev_idx = self._selected_attachment_index() or 0
        self.att_listbox.delete(0, tk.END)
        for att in self.attachments:
            info = _check_program_for_file(att["filename"])
            tag = "App: OK" if info["installed"] else "App: Missing"
            self.att_listbox.insert(tk.END, f"{att['filename']}  ({format_bytes_human(att['file_size'])})  [{tag}]")
        if self.attachments:
            self.att_listbox.selection_set(min(prev_idx, len(self.attachments) - 1))
        self._refresh_program_status()

    def _refresh_program_status(self):
        # Update the attachment usage and handler status label.
        count = len(self.attachments)
        att = self._selected_attachment()
        if not att:
            self.program_status_var.set(f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | Hover over a file for program details")
            return
        info = _check_program_for_file(att["filename"])
        self.program_status_var.set(f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | {info['summary']} (hover for details)")

    def _on_attach_file(self):
        # Prompt for a file, enforce size/count limits, and stage it on the task.
        if len(self.attachments) >= MAX_ATTACHMENTS_PER_TASK:
            StatusDialog(self, "Attachment Limit Reached", "Attachment limit reached.", f"Each task can have at most {MAX_ATTACHMENTS_PER_TASK} attached files.", is_error=True)
            return
        path = filedialog.askopenfilename(
            parent=self, initialdir=get_documents_dir(),
            title=f"Attach File (Max {format_bytes_human(MAX_ATTACHMENT_BYTES)})", filetypes=[("All files", "*.*")],
        )
        if not path:
            return
        abs_path = os.path.abspath(path)
        try:
            with open(abs_path, "rb") as f:
                data = f.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES:
                StatusDialog(self, "File Too Large", "File is too large.", f"'{os.path.basename(abs_path)}' exceeds {format_bytes_human(MAX_ATTACHMENT_BYTES)}.", is_error=True)
                return
            self.attachments.append({"id": None, "filename": os.path.basename(abs_path), "file_size": len(data), "file_data": data})
            self._refresh_attachments()
            self.att_listbox.selection_clear(0, tk.END)
            self.att_listbox.selection_set(len(self.attachments) - 1)
        except Exception as e:
            StatusDialog(self, "Attach Error", "Failed to attach file.", str(e), is_error=True)

    def _on_download_file(self):
        # Export the selected attachment's bytes to a user-chosen path.
        att = self._selected_attachment()
        if not att:
            StatusDialog(self, "No File Selected", "No file selected.", "Please select an attached file to download.", is_error=True)
            return
        out_path = filedialog.asksaveasfilename(parent=self, initialdir=get_documents_dir(), initialfile=att["filename"], filetypes=[("All files", "*.*")], title="Save Attached File")
        if not out_path:
            return
        abs_out = os.path.abspath(out_path)
        try:
            data = self._get_attachment_bytes(att)
            with open(abs_out, "wb") as f:
                f.write(data)
            StatusDialog(self, "Download Attachment", "File has been downloaded.", f"Saved '{att['filename']}' ({format_bytes_human(att['file_size'])}) to:\n{abs_out}", is_error=False)
        except Exception as e:
            StatusDialog(self, "Download Attachment", "Could not download file.", f"Target: {abs_out}\nReason: {e}", is_error=True)

    def _on_delete_file(self):
        # Remove the selected attachment from the staged task list.
        idx = self._selected_attachment_index()
        if idx is None:
            StatusDialog(self, "No File Selected", "No file selected.", "Please select an attached file to delete.", is_error=True)
            return
        att = self.attachments[idx]
        if ConfirmDialog(self, "Delete Attached File", "Remove attached file?", f"Remove '{att['filename']}' from this task?", confirm_text="Remove", cancel_text="Cancel", is_danger=True).confirmed:
            self.attachments.pop(idx)
            self._refresh_attachments()

    def _on_open_file(self):
        # Write the selected attachment to a temp file and open it externally.
        att = self._selected_attachment()
        if not att:
            StatusDialog(self, "No File Selected", "No file selected.", "Please select an attached file to open.", is_error=True)
            return
        info = _check_program_for_file(att["filename"])
        if not info["installed"]:
            StatusDialog(self, "Program Not Installed", "No program available.", f"No program found to open '{att['filename']}'.\n{info['detail']}", is_error=True)
            return
        try:
            data = self._get_attachment_bytes(att)
            suffix = os.path.splitext(att["filename"])[1]
            temp_dir = None
            if is_flatpak():
                temp_dir = os.path.join(get_data_dir(), "tmp_attachments")
                os.makedirs(temp_dir, exist_ok=True)
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, prefix="todo_att_", dir=temp_dir) as tmp:
                tmp.write(data)
                tmp_path = tmp.name
            if callable(self.on_temp_file) and not is_flatpak():
                self.on_temp_file(tmp_path)
            _open_file_with_system_program(tmp_path)
        except Exception as e:
            StatusDialog(self, "Open File Error", "Could not open file.", str(e), is_error=True)

    def _on_completed_toggled(self):
        # Move completed tasks to the Complete folder, or restore General if unchecking.
        if self.comp_var.get():
            vals = list(self.folder_combo["values"])
            if "Complete" not in vals:
                self.folder_combo["values"] = vals + ["Complete"]
            self.folder_var.set("Complete")
        elif self.folder_var.get() == "Complete":
            self.folder_var.set("General")

    def _get_more_info(self):
        # Read the current plain-text Markdown notes content.
        return self.more_info_text.get("1.0", "end-1c")

    def _on_desc_change(self, *_args):
        # Enforce MAX_DESCRIPTION_LEN and update the character counter.
        if self._updating_desc:
            return
        val = self.desc_var.get()
        if len(val) > MAX_DESCRIPTION_LEN:
            self._updating_desc = True
            try:
                val = val[:MAX_DESCRIPTION_LEN]
                self.desc_var.set(val)
            finally:
                self._updating_desc = False
        self.desc_count_var.set(f"{len(val)}/{MAX_DESCRIPTION_LEN}")

    def _flush_more_info_tags(self):
        self._md_tag_after_id = None
        if not self.winfo_exists() or not self.more_info_text.winfo_exists():
            return
        self._updating_more_info = True
        try:
            val = self._get_more_info()
            if len(val) > MAX_MORE_INFO_LEN:
                self.more_info_text.delete(f"1.0 + {MAX_MORE_INFO_LEN} chars", tk.END)
                val = self._get_more_info()
            self.more_count_var.set(f"{len(val)}/{MAX_MORE_INFO_LEN}")
            apply_note_markdown_tags(self.more_info_text, val)
        finally:
            self.more_info_text.edit_modified(False)
            self._updating_more_info = False

    def _on_more_info_modified(self, _event=None):
        # Enforce MAX_MORE_INFO_LEN, update counter, and debounce Markdown tag updates.
        if self._updating_more_info or not self.more_info_text.edit_modified():
            return
        self._updating_more_info = True
        try:
            val = self._get_more_info()
            if len(val) > MAX_MORE_INFO_LEN:
                self.more_info_text.delete(f"1.0 + {MAX_MORE_INFO_LEN} chars", tk.END)
                val = self._get_more_info()
            self.more_count_var.set(f"{len(val)}/{MAX_MORE_INFO_LEN}")
        finally:
            self.more_info_text.edit_modified(False)
            self._updating_more_info = False
        self._cancel_md_timer()
        self._md_tag_after_id = self.after(120, self._flush_more_info_tags)

    def _add_folder_inline(self):
        # Create a folder from inside TaskDialog and select it in the combobox.
        dlg = FolderEditorDialog(self, self.folder_combo["values"], lambda _f: get_default_icon_for_folder(None), mode="create")
        if not dlg.result:
            return
        name, icon = dlg.result
        if self.on_add_folder:
            try:
                self.on_add_folder(name, icon)
            except TypeError:
                self.on_add_folder(name)
        self.folder_added = True
        vals = list(self.folder_combo["values"])
        if name not in vals:
            self.folder_combo["values"] = vals + [name]
        self.folder_var.set(name)

    def _on_save(self):
        # Validate fields, populate self.result, and close the dialog.
        desc = self.desc_var.get().strip()
        if not desc:
            StatusDialog(self, "Invalid Input", "Description required.", "Description cannot be empty.", is_error=True)
            return
        more_info = self._get_more_info()
        if len(more_info) > MAX_MORE_INFO_LEN:
            StatusDialog(self, "Invalid Input", "Notes too long.", f"More Information must be {MAX_MORE_INFO_LEN} chars or fewer.", is_error=True)
            return
        try:
            due = normalize_date_str(self.due_var.get())
        except ValueError:
            StatusDialog(
                self,
                "Invalid Date",
                "Invalid date.",
                "Please enter a valid date in DD/MM/YYYY or DD-MM-YYYY format.",
                is_error=True,
            )
            return

        self._cancel_md_timer()
        completed_int = 1 if self.comp_var.get() else 0
        self.result = {
            "description": desc,
            "folder": "Complete" if completed_int == 1 else (self.folder_var.get() or "General"),
            "progress": int(self.prog_var.get()),
            "priority": self.prio_var.get().capitalize(),
            "due_date": due,
            "completed": completed_int,
            "more_info": more_info,
            "attachments": self.attachments,
        }
        _close_modal(self)