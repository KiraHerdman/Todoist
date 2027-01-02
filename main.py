# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3

import csv
from datetime import datetime
import os
import sqlite3
import sys
import time
import tkinter as tk
from tkinter import filedialog, ttk

from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    DATE_FORMAT,
    DIALOG_BOLD_FONT,
    DIALOG_FONT,
    MAX_IMPORT_BYTES,
    MENU_MODE_CLASSIC,
    MENU_MODE_RIBBON,
    SYSTEM_FOLDERS,
    VALID_MENU_MODES,
    VALID_VIEW_MODES,
    VIEW_AGENDA,
    VIEW_KANBAN,
    VIEW_TREE,
    cleanup_stale_temp_dirs,
    coerce_task_record,
    compute_db_size_kb,
    get_database_display_name,
    get_default_db_dir,
    get_default_db_path,
    get_default_icon_for_folder,
    get_documents_dir,
    get_icon_path,
    is_geometry_on_screen,
    load_local_config,
    normalize_date_str,
    parse_window_geometry,
    sanitize_csv_cell,
    save_local_config,
)
from database import TodoDatabase
from dialogs import (
    AboutDialog,
    AgendaListView,
    ClassicMenuBar,
    ConfirmDialog,
    DuplicateImportDialog,
    FirstBootSetupDialog,
    FolderEditorDialog,
    KanbanBoardView,
    PreferencesDialog,
    ProgressDialog,
    RibbonMenuBar,
    ScopeSelectionDialog,
    StartupAttentionDialog,
    StatusDialog,
    TaskDialog,
    _close_modal,
    warm_date_picker_once_after_startup,
)
from help import HelpDialog
from print_engine import PrintController
from theme import (
    apply_note_markdown_tags,
    apply_theme_to_widget,
    apply_ttk_theme,
    configure_note_markdown_tags,
    configure_treeview_tags,
    get_theme_palette,
    normalize_theme_mode,
)

PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _order_folders_complete_last(folders):
    # Return folders in their relative order with 'Complete' always last.
    ordered = [f for f in folders if f != "Complete"]
    if "Complete" in folders:
        ordered.append("Complete")
    return ordered


def _parse_csv_progress(raw_val):
    text = str(raw_val or "").strip().rstrip("%").strip()
    if not text:
        return 0
    try:
        val = int(float(text))
    except ValueError:
        return 0
    return max(0, min(100, val))


def _parse_csv_completed(raw_val):
    text = str(raw_val or "").strip().lower()
    if text in ("1", "true", "yes"):
        return 1
    return 0


class TodoApp:
    def __init__(self, root, db_path=None):
        self.root = root
        try:
            self.root.withdraw()
        except tk.TclError:
            pass
        self.root.title(APP_TITLE_FULL)
        self.root.geometry("1120x680")
        self.root.minsize(880, 520)

        self._temp_files = []
        self._closing = False
        self._rebuilding_menu = False
        self._rendering_tree = False
        self._detail_note_after_id = None
        self._detail_note_task_id = None
        self._last_treeview_theme_sig = None
        self._active_context_menu = None
        self._context_menu_opened_at = 0.0
        self._dismiss_bind_ids = []

        local_prefs = load_local_config()
        self.prefs = dict(local_prefs)
        has_local_theme = bool((local_prefs.get("theme_mode") or "").strip())
        local_theme_mode = normalize_theme_mode(local_prefs.get("theme_mode", "kde"))
        self.theme_mode = local_theme_mode
        self.menu_mode = self.prefs.get("menu_mode", MENU_MODE_RIBBON)
        if self.menu_mode not in VALID_MENU_MODES:
            self.menu_mode = MENU_MODE_RIBBON
        self.theme = get_theme_palette(self.theme_mode)
        self.print_controller = PrintController(self)

        cleanup_stale_temp_dirs()

        icon_path = get_icon_path()
        self._app_icon_photo = None
        if icon_path and os.path.isfile(icon_path):
            try:
                self._app_icon_photo = tk.PhotoImage(file=icon_path)
                self.root.iconphoto(True, self._app_icon_photo)
            except tk.TclError:
                pass

        self.db = None
        self.db_path = None
        self._init_database(db_path)

        db_prefs = self.db.load_preferences() if (self.db and self.db.conn) else {}
        self.prefs = {**local_prefs, **db_prefs}
        if self.db_path:
            self.prefs["last_db_path"] = self.db_path
        if has_local_theme:
            self.prefs["theme_mode"] = local_theme_mode
        elif "theme_mode" in db_prefs:
            self.prefs["theme_mode"] = normalize_theme_mode(db_prefs["theme_mode"])
            save_local_config(theme_mode=self.prefs["theme_mode"])
        if local_prefs.get("menu_mode") and "menu_mode" not in db_prefs:
            self.prefs["menu_mode"] = local_prefs["menu_mode"]

        self.theme_mode = normalize_theme_mode(self.prefs.get("theme_mode", self.theme_mode))
        menu_pref = self.prefs.get("menu_mode", self.menu_mode)
        if menu_pref in VALID_MENU_MODES:
            self.menu_mode = menu_pref

        self.current_folder_filter = self.prefs.get("default_folder_view", "All")
        self.search_query = ""
        self.sort_by = self.prefs.get("default_sort_by", "date")
        self.sort_reverse = False
        self.view_mode = self.prefs.get("default_view_mode", VIEW_TREE)
        if self.view_mode not in VALID_VIEW_MODES:
            self.view_mode = VIEW_TREE
        self.hide_general_in_kanban = bool(self.prefs.get("hide_general_in_kanban", False))
        self.hide_detail_pane = bool(self.prefs.get("hide_detail_pane", False))
        self.selected_task_id = None
        self.selected_folder = None
        self._folder_icons = {}
        self._folder_order = []
        self._folder_states = {}
        self._task_cache = {}
        self._attachment_counts = {}
        self._attachment_counts_dirty = True
        self._drag_task_id = None
        self._drag_source_folder = None
        self._drag_start_y = 0
        self._drag_active = False
        self._drag_target_folder = None

        self._build_ui()
        self._restore_window_geometry()
        self._apply_theme()
        self._reload_folder_metadata()
        self.refresh_view(force_attachments=True)

        try:
            self.root.update_idletasks()
            self.root.deiconify()
        except tk.TclError:
            pass

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<F1>", lambda _e: self._show_help())
        self.root.bind("<Control-n>", lambda _e: self._new_task_dialog())
        self.root.bind("<Control-f>", lambda _e: self._focus_search())
        self.root.bind("<Control-p>", lambda _e: self._print_dialog())
        self.root.bind("<Delete>", lambda _e: self._delete_selected_task())

        warm_date_picker_once_after_startup(self.root, delay_ms=400)

        if self.prefs.get("show_startup_alert", True):
            self.root.after(250, self._show_startup_attention_if_needed)

    def _restore_window_geometry(self):
        saved_geom = self.prefs.get("window_geometry")
        if saved_geom and is_geometry_on_screen(self.root, saved_geom, min_width=880, min_height=520):
            try:
                self.root.geometry(saved_geom)
            except tk.TclError:
                pass

    def _save_window_geometry(self):
        try:
            geom = self.root.geometry()
            if parse_window_geometry(geom):
                self.prefs["window_geometry"] = geom
                save_local_config(window_geometry=geom)
        except tk.TclError:
            pass

    def _open_db(self, path):
        db = TodoDatabase(path)
        db.initialize()
        return db

    def _init_database(self, requested_path):
        default_db = get_default_db_path()
        configured_dir = (self.prefs.get("default_db_dir") or "").strip()
        default_dir = os.path.abspath(configured_dir) if configured_dir else get_default_db_dir()
        candidates = []
        if requested_path:
            candidates.append(os.path.abspath(requested_path))
        else:
            last_db = (self.prefs.get("last_db_path") or "").strip()
            if last_db and os.path.isfile(last_db):
                candidates.append(os.path.abspath(last_db))
            if os.path.isfile(default_db):
                candidates.append(os.path.abspath(default_db))
            if not candidates and os.path.isdir(default_dir):
                existing_dbs = sorted(
                    os.path.join(default_dir, name)
                    for name in os.listdir(default_dir)
                    if name.lower().endswith((".db", ".sqlite", ".sqlite3"))
                    and os.path.isfile(os.path.join(default_dir, name))
                )
                if existing_dbs:
                    candidates.append(os.path.abspath(existing_dbs[0]))
            if not candidates:
                choice = FirstBootSetupDialog(self.root).choice
                if choice == "existing":
                    chosen = filedialog.askopenfilename(
                        parent=self.root,
                        initialdir=default_dir,
                        title="Select Existing Database",
                        filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
                    )
                    if chosen:
                        candidates.append(os.path.abspath(chosen))
                candidates.append(default_db)

        for idx, target in enumerate(candidates):
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                self.db = self._open_db(target)
                self.db_path = self.db.db_path
                self.prefs["last_db_path"] = self.db_path
                save_local_config(last_db_path=self.db_path)
                return
            except (sqlite3.Error, OSError, ValueError) as exc:
                if idx == len(candidates) - 1:
                    raise
                StatusDialog(
                    self.root,
                    "Database Error",
                    f"Could not open '{target}'.",
                    f"{exc}\nFalling back to the next available database.",
                    is_error=True,
                )

    def _build_ui(self):
        self.top_chrome = tk.Frame(self.root, highlightthickness=0, bd=0)
        self.top_chrome.pack(fill=tk.X, side=tk.TOP)

        self.badge_row = tk.Frame(self.top_chrome, highlightthickness=0, bd=0)
        self.badge_row.pack(fill=tk.X, side=tk.TOP)

        self.app_badge_box = tk.Frame(
            self.badge_row,
            highlightthickness=1,
            bd=0,
            padx=10,
            pady=4,
        )
        self.app_badge_box.pack(side=tk.LEFT, padx=(8, 6), pady=(4, 2))
        self.app_badge_label = tk.Label(
            self.app_badge_box,
            text=APP_NAME,
            font=DIALOG_BOLD_FONT,
        )
        self.app_badge_label.pack()

        self.quick_task_bar = tk.Frame(self.badge_row, highlightthickness=0, bd=0)
        self.quick_task_bar.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 8), pady=(4, 2))

        self._quick_task_buttons = []
        quick_actions = (
            ("+ Task", lambda: self._new_task_dialog()),
            ("Edit", self._edit_selected_task),
            ("Done", self._toggle_selected_complete),
            ("Delete", self._delete_selected_task),
            ("Find", self._focus_search),
        )
        for label, cmd in quick_actions:
            btn = tk.Button(
                self.quick_task_bar,
                text=label,
                font=DIALOG_FONT,
                command=cmd,
                relief=tk.FLAT,
                bd=0,
                padx=8,
                pady=3,
                cursor="hand2",
            )
            btn.pack(side=tk.LEFT, padx=(0, 4))
            self._quick_task_buttons.append(btn)

        self.menu_host = tk.Frame(self.top_chrome, highlightthickness=0, bd=0)
        self.menu_host.pack(fill=tk.X, expand=True, side=tk.TOP)

        self.classic_menubar = None
        self.ribbon_bar = None
        self._rebuild_menu_chrome()

        filter_bar = ttk.Frame(self.root, padding=(10, 6))
        filter_bar.pack(fill=tk.X, side=tk.TOP)

        ttk.Label(filter_bar, text="Folder:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        self.folder_filter_var = tk.StringVar(value=self.current_folder_filter)
        self.folder_filter_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.folder_filter_var,
            values=["All"],
            state="readonly",
            width=20,
            font=DIALOG_FONT,
        )
        self.folder_filter_combo.pack(side=tk.LEFT, padx=(0, 12))
        self.folder_filter_combo.bind("<<ComboboxSelected>>", self._on_folder_filter_changed)

        ttk.Label(filter_bar, text="Search:", font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(filter_bar, textvariable=self.search_var, width=28, font=DIALOG_FONT)
        self.search_entry.pack(side=tk.LEFT, padx=(0, 6))
        self.search_entry.bind("<Return>", lambda _e: self._apply_search())
        ttk.Button(filter_bar, text="Find", command=self._apply_search, width=7).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(filter_bar, text="Clear", command=self._reset_view, width=7).pack(side=tk.LEFT, padx=(0, 14))

        self.view_mode_var = tk.StringVar(value=self.view_mode)
        for label, mode in (("Tree", VIEW_TREE), ("Kanban", VIEW_KANBAN), ("Agenda", VIEW_AGENDA)):
            ttk.Radiobutton(
                filter_bar,
                text=label,
                variable=self.view_mode_var,
                value=mode,
                command=lambda m=mode: self._set_view_mode(m),
            ).pack(side=tk.LEFT, padx=(0, 8))

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(filter_bar, textvariable=self.status_var, style="Muted.TLabel").pack(side=tk.RIGHT)

        self.main_paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        self.main_paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        self.view_host = ttk.Frame(self.main_paned)
        self.main_paned.add(self.view_host, weight=3)
        self.view_host.rowconfigure(0, weight=1)
        self.view_host.columnconfigure(0, weight=1)

        self.tree_frame = ttk.Frame(self.view_host)
        self.tree_frame.rowconfigure(0, weight=1)
        self.tree_frame.columnconfigure(0, weight=1)
        cols = ("meta", "progress", "priority", "due_date", "completed")
        self.tree = ttk.Treeview(self.tree_frame, columns=cols, show="tree headings", selectmode="browse")
        tree_y = ttk.Scrollbar(self.tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        tree_x = ttk.Scrollbar(self.tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        tree_y.grid(row=0, column=1, sticky="ns")
        tree_x.grid(row=1, column=0, sticky="ew")

        for col_id, heading, width, minwidth, anchor in (
            ("#0", "Task / Folder", 540, 320, tk.W),
            ("meta", "Notes / Files", 125, 95, tk.CENTER),
            ("progress", "Progress", 95, 75, tk.E),
            ("priority", "Priority", 100, 80, tk.CENTER),
            ("due_date", "Due Date", 120, 100, tk.CENTER),
            ("completed", "Done", 70, 60, tk.CENTER),
        ):
            self.tree.column(col_id, width=width, minwidth=minwidth, anchor=anchor)
            self.tree.heading(col_id, text=heading, anchor=anchor)

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<<TreeviewOpen>>", self._on_tree_folder_toggle)
        self.tree.bind("<<TreeviewClose>>", self._on_tree_folder_toggle)
        self.tree.bind("<ButtonPress-1>", self._on_tree_press)
        self.tree.bind("<B1-Motion>", self._on_tree_motion)
        self.tree.bind("<ButtonRelease-1>", self._on_tree_release)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<Return>", self._on_tree_key_edit)
        self.tree.bind("<space>", self._on_tree_key_toggle)

        view_callbacks = {
            "new_task": lambda folder: self._new_task_dialog(default_folder=folder),
            "edit_task": self._edit_task_by_id,
            "delete_task": self._delete_task_by_id,
            "toggle_complete": self._toggle_complete_by_id,
            "move_task": self._move_task_to_folder,
            "move_column": self._move_kanban_column,
            "select_task": self._on_view_select_task,
            "select_folder": self._on_view_select_folder,
            "task_context": self._show_task_context_menu,
            "folder_context": self._show_folder_context_menu,
            "active_folder": lambda: self.current_folder_filter,
            "set_group_open": self._set_group_open_state,
        }

        self.kanban_view = KanbanBoardView(self.view_host, self.theme, view_callbacks)
        self.agenda_view = AgendaListView(self.view_host, self.theme, view_callbacks)

        self.detail_frame = ttk.LabelFrame(self.main_paned, text="Task Details & Markdown Notes", padding=(12, 8))
        self.detail_frame.columnconfigure(0, weight=1)
        self.detail_frame.rowconfigure(1, weight=1)

        meta_bar = ttk.Frame(self.detail_frame)
        meta_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.detail_title_var = tk.StringVar(value="No task selected")
        ttk.Label(meta_bar, textvariable=self.detail_title_var, font=DIALOG_BOLD_FONT).pack(side=tk.LEFT)
        self.detail_meta_var = tk.StringVar(value="")
        ttk.Label(meta_bar, textvariable=self.detail_meta_var, style="Muted.TLabel").pack(side=tk.RIGHT)

        note_wrap = ttk.Frame(self.detail_frame)
        note_wrap.grid(row=1, column=0, sticky="nsew")
        note_wrap.columnconfigure(0, weight=1)
        note_wrap.rowconfigure(0, weight=1)
        self.detail_text = tk.Text(
            note_wrap,
            font=DIALOG_FONT,
            height=7,
            wrap=tk.WORD,
            padx=8,
            pady=6,
            relief=tk.SOLID,
            borderwidth=1,
        )
        detail_scroll = ttk.Scrollbar(note_wrap, orient=tk.VERTICAL, command=self.detail_text.yview)
        self.detail_text.configure(yscrollcommand=detail_scroll.set)
        self.detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scroll.grid(row=0, column=1, sticky="ns")
        self.detail_text.bind("<<Modified>>", self._on_detail_text_modified)
        self.detail_text.configure(state=tk.DISABLED)

        if not self.hide_detail_pane:
            self.main_paned.add(self.detail_frame, weight=1)

        self._show_active_view_widget()

    def _toggle_selected_complete(self):
        if self.selected_task_id is None:
            StatusDialog(self.root, "No Selection", "No task selected.", "Please select a task to toggle.", is_error=True)
            return
        self._toggle_complete_by_id(self.selected_task_id)

    def _set_group_open_state(self, state_key, is_open):
        if not self.db or not self.db.conn:
            return
        is_open_bool = bool(is_open)
        self._folder_states[state_key] = is_open_bool
        self.db.upsert_folder_state(state_key, is_open_bool)
        if state_key.startswith("tree::"):
            fname = state_key.split("tree::", 1)[1]
            self._folder_states[fname] = is_open_bool
            self.db.upsert_folder_state(fname, is_open_bool)
        self.db.conn.commit()

    def _persist_folder_states_to_db(self):
        if not self.db or not self.db.conn:
            return
        try:
            if hasattr(self, "tree") and self.tree.winfo_exists():
                for iid in self.tree.get_children(""):
                    if iid.startswith("folder::"):
                        fname = iid.split("folder::", 1)[1]
                        is_open = bool(self.tree.item(iid, "open"))
                        self._folder_states[f"tree::{fname}"] = is_open
                        self._folder_states[fname] = is_open
        except tk.TclError:
            pass

        for state_key, is_open in list(self._folder_states.items()):
            try:
                self.db.upsert_folder_state(state_key, bool(is_open))
            except Exception:
                pass
        try:
            self.db.conn.commit()
        except Exception:
            pass

    def _sync_folder_states(self):
        self._persist_folder_states_to_db()

    def _track_temp_file(self, path):
        self._temp_files.append(path)

    def _on_tree_folder_toggle(self, _event=None):
        if self._rendering_tree:
            return
        target_iid = self.tree.focus()
        if not target_iid:
            sel = self.tree.selection()
            target_iid = sel[0] if sel else ""
        if target_iid and target_iid.startswith("folder::"):
            fname = target_iid.split("folder::", 1)[1]
            is_open = bool(self.tree.item(target_iid, "open"))
            self._set_group_open_state(f"tree::{fname}", is_open)

    def _menu_specs(self):
        return [
            ("File", [
                ("New Database...", "Ctrl+Shift+N", self._new_database),
                ("Open Database...", "Ctrl+O", self._open_database),
                ("Save As...", None, self._save_database_as),
                None,
                ("Backup Database", None, self._backup_database),
                ("Restore Database...", None, self._import_database),
                ("Compact Database", None, self._compact_database),
                None,
                ("Export CSV...", None, self._export_csv),
                ("Import CSV...", None, self._import_csv),
                ("Print...", "Ctrl+P", self._print_dialog),
                None,
                ("Exit", "Ctrl+Q", self._on_close),
            ]),
            ("Edit", [
                ("New Task...", "Ctrl+N", lambda: self._new_task_dialog()),
                ("Edit Task...", "Enter", self._edit_selected_task),
                ("Delete Task", "Del", self._delete_selected_task),
                ("Move Task...", None, self._move_selected_task_dialog),
                None,
                ("New Folder...", None, self._create_folder_dialog),
                ("Rename / Edit Folder...", None, self._rename_folder_dialog),
                ("Delete Folder...", None, self._delete_folder_dialog),
                None,
                ("Clear Completed Tasks", None, self._clear_completed_tasks),
                None,
                ("Preferences...", None, self._open_preferences),
            ]),
            ("View", [
                ("Tree View", None, lambda: self._set_view_mode(VIEW_TREE)),
                ("Kanban Board", None, lambda: self._set_view_mode(VIEW_KANBAN)),
                ("Agenda View", None, lambda: self._set_view_mode(VIEW_AGENDA)),
                None,
                ("Find Tasks...", "Ctrl+F", self._focus_search),
                ("Show All Tasks", None, self._reset_view),
                None,
                ("Sort by Due Date", None, lambda: self._set_sort("date")),
                ("Sort by Progress", None, lambda: self._set_sort("progress")),
                ("Sort by Priority", None, lambda: self._set_sort("priority")),
                ("Manual Order", None, lambda: self._set_sort("none")),
            ]),
            ("Help", [
                ("Documentation", "F1", self._show_help),
                ("About", None, self._show_about),
            ]),
        ]

    def _ribbon_actions(self):
        return {
            "new_task": lambda: self._new_task_dialog(),
            "edit_task": self._edit_selected_task,
            "delete_selected": self._delete_selected_task,
            "move_task": self._move_selected_task_dialog,
            "create_folder": self._create_folder_dialog,
            "rename_folder": self._rename_folder_dialog,
            "delete_folder": self._delete_folder_dialog,
            "clear_completed": self._clear_completed_tasks,
            "preferences": self._open_preferences,
            "view_tree": lambda: self._set_view_mode(VIEW_TREE),
            "view_kanban": lambda: self._set_view_mode(VIEW_KANBAN),
            "view_agenda": lambda: self._set_view_mode(VIEW_AGENDA),
            "change_folder": lambda: self.folder_filter_combo.focus_set(),
            "search_tasks": self._focus_search,
            "reset_view": self._reset_view,
            "sort_date": lambda: self._set_sort("date"),
            "sort_progress": lambda: self._set_sort("progress"),
            "sort_priority": lambda: self._set_sort("priority"),
            "sort_manual": lambda: self._set_sort("none"),
            "open_db": self._open_database,
            "new_db": self._new_database,
            "save_db_as": self._save_database_as,
            "backup_db": self._backup_database,
            "import_db": self._import_database,
            "compact_db": self._compact_database,
            "export_csv": self._export_csv,
            "import_csv": self._import_csv,
            "print_dialog": self._print_dialog,
            "help": self._show_help,
            "about": self._show_about,
        }

    def _prepare_bar_for_destroy(self, bar):
        if bar is None:
            return
        try:
            setattr(bar, "_destroyed", True)
        except Exception:
            pass
        for method_name in ("_cancel_timers", "_unbind_outside_click", "_destroy_popup_only"):
            fn = getattr(bar, method_name, None)
            if callable(fn):
                try:
                    fn()
                except tk.TclError:
                    pass

    def _rebuild_menu_chrome(self):
        if self._closing or self._rebuilding_menu:
            return
        if not hasattr(self, "menu_host"):
            return
        try:
            if not self.menu_host.winfo_exists():
                return
        except tk.TclError:
            return

        self._rebuilding_menu = True
        try:
            self._prepare_bar_for_destroy(self.classic_menubar)
            self._prepare_bar_for_destroy(self.ribbon_bar)

            for child in list(self.menu_host.winfo_children()):
                try:
                    if child.winfo_exists():
                        child.destroy()
                except tk.TclError:
                    pass

            self.classic_menubar = None
            self.ribbon_bar = None

            if self._closing:
                return

            if self.menu_mode == MENU_MODE_CLASSIC:
                self.classic_menubar = ClassicMenuBar(
                    self.menu_host,
                    self.theme,
                    self._menu_specs(),
                    on_switch_to_ribbon=lambda: self._set_menu_mode(MENU_MODE_RIBBON),
                )
                self.classic_menubar.pack(fill=tk.X)
            else:
                self.ribbon_bar = RibbonMenuBar(
                    self.menu_host,
                    self.theme,
                    self._ribbon_actions(),
                    on_switch_to_classic=lambda: self._set_menu_mode(MENU_MODE_CLASSIC),
                )
                self.ribbon_bar.pack(fill=tk.X)
        finally:
            self._rebuilding_menu = False

    def _set_menu_mode(self, mode):
        if self._closing or self._rebuilding_menu:
            return
        if mode not in VALID_MENU_MODES:
            mode = MENU_MODE_RIBBON
        if mode == self.menu_mode and (self.ribbon_bar or self.classic_menubar):
            return
        self.menu_mode = mode
        self.prefs["menu_mode"] = mode
        try:
            save_local_config(menu_mode=mode)
        except Exception:
            pass
        if self.db and self.db.conn and getattr(self.db, "cursor", None):
            try:
                db_prefs = self.db.load_preferences()
                db_prefs["menu_mode"] = mode
                self.db.save_preferences(db_prefs)
            except Exception:
                pass
        self._rebuild_menu_chrome()
        self._apply_theme()

    def _apply_theme(self):
        if self._closing:
            return
        self.theme = get_theme_palette(self.theme_mode)
        apply_ttk_theme(self.root, self.theme_mode)
        try:
            self.root.configure(background=self.theme["window_bg"])
        except tk.TclError:
            pass
        apply_theme_to_widget(self.root, self.theme)

        bar_bg = self.theme.get("toolbar_bg") or self.theme["dialog_bg"]
        accent_bg = self.theme.get("accent_bg") or self.theme["select_bg"]
        accent_fg = self.theme.get("accent_fg") or self.theme["tree_selected_fg"]
        btn_bg = self.theme.get("surface_bg") or self.theme["dialog_bg"]
        btn_fg = self.theme.get("tree_fg") or self.theme.get("dialog_fg") or "#232629"
        border = self.theme["border"]
        try:
            self.top_chrome.configure(background=bar_bg)
            self.badge_row.configure(background=bar_bg)
            self.quick_task_bar.configure(background=bar_bg)
            self.menu_host.configure(background=bar_bg)
            self.app_badge_box.configure(
                background=accent_bg,
                highlightbackground=border,
                highlightcolor=accent_bg,
            )
            self.app_badge_label.configure(
                background=accent_bg,
                foreground=accent_fg,
            )
            for btn in self._quick_task_buttons:
                btn.configure(
                    background=btn_bg,
                    foreground=btn_fg,
                    activebackground=accent_bg,
                    activeforeground=accent_fg,
                )
        except tk.TclError:
            pass

        if self.classic_menubar is not None and not getattr(self.classic_menubar, "_destroyed", False):
            try:
                if self.classic_menubar.winfo_exists():
                    self.classic_menubar.apply_theme(self.theme)
            except tk.TclError:
                pass
        if self.ribbon_bar is not None and not getattr(self.ribbon_bar, "_destroyed", False):
            try:
                if self.ribbon_bar.winfo_exists():
                    self.ribbon_bar.apply_theme(self.theme)
            except tk.TclError:
                pass

        sig = (
            self.theme.get("mode"),
            self.theme.get("tree_base_bg"),
            self.theme.get("tree_alt_base_bg"),
            self.theme.get("tree_fg"),
            self.theme.get("tree_due_soon_fg"),
            self.theme.get("tree_overdue_fg"),
            self.theme.get("tree_completed_fg"),
            self.theme.get("disabled_fg"),
            self.theme.get("accent_header_bg"),
        )
        if sig != self._last_treeview_theme_sig:
            configure_treeview_tags(self.tree, self.theme)
            self._last_treeview_theme_sig = sig

        configure_note_markdown_tags(self.detail_text, self.theme)
        self.detail_text.configure(
            background=self.theme["surface_bg"],
            foreground=self.theme["tree_fg"],
            insertbackground=self.theme["tree_fg"],
            highlightbackground=self.theme["border"],
            highlightcolor=self.theme["select_bg"],
        )
        self._refresh_detail_pane_note_tags()

        self.kanban_view.apply_theme(self.theme, render_cached=False)
        self.agenda_view.apply_theme(self.theme)

    def _refresh_detail_pane_note_tags(self):
        if self.selected_task_id is None:
            return
        task = self._task_cache.get(self.selected_task_id)
        if not task:
            return
        apply_note_markdown_tags(self.detail_text, task.more_info or "")

    def _show_active_view_widget(self):
        for w in (self.tree_frame, self.kanban_view, self.agenda_view):
            w.grid_remove()
        if self.view_mode == VIEW_KANBAN:
            self.kanban_view.grid(row=0, column=0, sticky="nsew")
        elif self.view_mode == VIEW_AGENDA:
            self.agenda_view.grid(row=0, column=0, sticky="nsew")
        else:
            self.tree_frame.grid(row=0, column=0, sticky="nsew")

    def _set_view_mode(self, mode):
        if mode not in VALID_VIEW_MODES:
            return
        self.view_mode = mode
        self.view_mode_var.set(mode)
        self._show_active_view_widget()
        self.refresh_view()

    def _set_sort(self, sort_by):
        self.sort_by = sort_by
        self.refresh_view()

    def _focus_search(self):
        self.search_entry.focus_set()
        self.search_entry.select_range(0, tk.END)

    def _apply_search(self):
        self.search_query = self.search_var.get().strip()
        self.refresh_view()

    def _reset_view(self):
        self.search_query = ""
        self.search_var.set("")
        self.current_folder_filter = "All"
        self.folder_filter_var.set("All")
        self.refresh_view()

    def _on_folder_filter_changed(self, _event=None):
        self.current_folder_filter = self.folder_filter_var.get() or "All"
        self.refresh_view()

    def _reload_folder_metadata(self):
        folders = self.db.load_folders()
        self._folder_icons = self.db.load_folder_icons()
        self._folder_states = self.db.load_folder_states()
        saved_order = self.db.load_folder_order()
        ordered = []
        for name in saved_order:
            if name in folders and name not in ordered:
                ordered.append(name)
        for name in folders:
            if name not in ordered:
                ordered.append(name)
        self._folder_order = _order_folders_complete_last(ordered)

        combo_vals = ["All"] + self._folder_order
        self.folder_filter_combo["values"] = combo_vals
        if self.current_folder_filter not in combo_vals:
            self.current_folder_filter = "All"
        self.folder_filter_var.set(self.current_folder_filter)

    @staticmethod
    def _parse_date(date_str):
        return datetime.strptime(normalize_date_str(date_str), DATE_FORMAT).date()

    def _classify_due(self, due_str, completed_flag):
        if completed_flag == 1:
            return "normal"
        try:
            due_dt = self._parse_date(due_str)
        except ValueError:
            return "normal"
        delta = (due_dt - datetime.now().date()).days
        if delta < 0:
            return "overdue"
        if delta <= 7:
            return "due_soon"
        return "normal"

    def refresh_view(self, force_attachments=False):
        if not self.db or not self.db.conn:
            return
        if force_attachments or self._attachment_counts_dirty:
            self._attachment_counts = self.db.get_attachment_counts()
            self._attachment_counts_dirty = False

        raw_tasks = self.db.load_tasks(
            active_folder=self.current_folder_filter,
            active_search=self.search_query or None,
            sort_by=self.sort_by,
        )
        records = [
            coerce_task_record(r, attachment_count=int(self._attachment_counts.get(r[0], 0)))
            for r in raw_tasks
        ]
        self._task_cache = {rec.id: rec for rec in records}

        if self.view_mode == VIEW_KANBAN:
            visible_folders = [
                f for f in self._folder_order
                if not (self.hide_general_in_kanban and f == "General")
            ]
            if self.current_folder_filter != "All" and self.current_folder_filter in self._folder_order:
                if not (self.hide_general_in_kanban and self.current_folder_filter == "General"):
                    visible_folders = [self.current_folder_filter]
            self.kanban_view.render(
                folders=visible_folders,
                folder_icons=self._folder_icons,
                tasks=records,
                attachment_counts=self._attachment_counts,
                classify_due_fn=self._classify_due,
                selected_task_id=self.selected_task_id,
                selected_folder=self.selected_folder,
            )
        elif self.view_mode == VIEW_AGENDA:
            agenda_states = self._resolve_group_states("agenda", ("overdue", "due_soon", "normal", "completed"))
            self.agenda_view.render(
                tasks=records,
                attachment_counts=self._attachment_counts,
                classify_due_fn=self._classify_due,
                parse_date_fn=self._parse_date,
                today_date=datetime.now().date(),
                selected_task_id=self.selected_task_id,
                group_states=agenda_states,
            )
        else:
            self._render_tree(records)

        total, due_soon, overdue = self.db.get_status_counts(cached_tasks=records)
        db_name = get_database_display_name(self.db_path)
        self.status_var.set(f"{db_name} — {total} tasks ({due_soon} soon, {overdue} overdue)")
        self._sync_detail_pane()

    def _resolve_group_states(self, prefix, keys):
        startup_state = self.prefs.get("startup_folder_state", "open")
        resolved = {}
        for key in keys:
            scoped = f"{prefix}::{key}"
            if scoped in self._folder_states:
                resolved[scoped] = bool(self._folder_states[scoped])
            elif prefix == "tree" and key in self._folder_states:
                resolved[scoped] = bool(self._folder_states[key])
            elif startup_state == "closed":
                resolved[scoped] = False
            elif startup_state == "open":
                resolved[scoped] = key != "completed"
        return resolved

    def _render_tree(self, records):
        self._rendering_tree = True
        try:
            self.tree.delete(*self.tree.get_children())
            grouped = {f: [] for f in self._folder_order}
            for rec in records:
                grouped.setdefault(rec.folder or "General", []).append(rec)

            startup_state = self.prefs.get("startup_folder_state", "open")
            for fname in self._folder_order:
                if self.current_folder_filter != "All" and fname != self.current_folder_filter:
                    continue
                ftasks = grouped.get(fname, [])
                icon = self._folder_icons.get(fname) or get_default_icon_for_folder(fname)
                f_iid = f"folder::{fname}"
                tree_key = f"tree::{fname}"
                if tree_key in self._folder_states:
                    is_open = bool(self._folder_states[tree_key])
                elif fname in self._folder_states:
                    is_open = bool(self._folder_states[fname])
                elif startup_state == "closed":
                    is_open = False
                else:
                    is_open = fname != "Complete"
                self.tree.insert("", tk.END, iid=f_iid, text=f"{icon}  {fname} ({len(ftasks)})", open=is_open, tags=("folder_node",))

                for idx, rec in enumerate(ftasks):
                    try:
                        due_str = normalize_date_str(rec.due_date)
                    except ValueError:
                        due_str = rec.due_date
                    due_tag = self._classify_due(due_str, rec.completed)
                    parity_tag = "even_row" if idx % 2 == 0 else "odd_row"
                    prio_key = str(rec.priority or "medium").strip().lower()
                    prio_tag = f"prio_{prio_key}" if prio_key in PRIORITY_ORDER else "prio_medium"
                    row_tags = [parity_tag]
                    if rec.completed == 1:
                        row_tags.append("completed")
                    else:
                        row_tags.append(prio_tag)
                        if due_tag in ("due_soon", "overdue"):
                            row_tags.append(due_tag)

                    att_count = int(self._attachment_counts.get(rec.id, rec.attachment_count))
                    meta_parts = []
                    if rec.has_notes:
                        meta_parts.append("Notes")
                    if att_count:
                        meta_parts.append(f"{att_count} file{'s' if att_count != 1 else ''}")
                    meta_str = " · ".join(meta_parts) if meta_parts else "—"
                    values = (
                        meta_str,
                        f"{rec.progress}%",
                        str(rec.priority or "Medium").capitalize(),
                        due_str,
                        "✓" if rec.completed == 1 else "○",
                    )
                    self.tree.insert(f_iid, tk.END, iid=f"task::{rec.id}", text=rec.description, values=values, tags=tuple(row_tags))

            if self.selected_task_id is not None:
                target = f"task::{self.selected_task_id}"
                if self.tree.exists(target):
                    self.tree.selection_set(target)
                    self.tree.see(target)
        finally:
            self._rendering_tree = False

    def _cancel_detail_note_timer(self):
        if self._detail_note_after_id is not None:
            try:
                self.root.after_cancel(self._detail_note_after_id)
            except tk.TclError:
                pass
            self._detail_note_after_id = None

    def _flush_detail_notes(self):
        pending_task_id = self._detail_note_task_id
        self._cancel_detail_note_timer()
        self._detail_note_task_id = None
        if pending_task_id is not None:
            self._save_detail_notes(task_id=pending_task_id, force=True)

    def _sync_detail_pane(self):
        self._flush_detail_notes()

        task = self._task_cache.get(self.selected_task_id) if self.selected_task_id is not None else None
        self.detail_text.configure(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        if not task:
            self.detail_title_var.set("No task selected")
            self.detail_meta_var.set("")
            self.detail_text.configure(state=tk.DISABLED)
            self.detail_text.edit_modified(False)
            return

        self.detail_title_var.set(task.description)
        att_count = int(self._attachment_counts.get(task.id, task.attachment_count))
        self.detail_meta_var.set(
            f"{task.folder} · {task.priority} · {task.progress}% · Due {task.due_date} · {att_count} file(s)"
        )
        notes = task.more_info or ""
        if notes:
            self.detail_text.insert("1.0", notes)
            apply_note_markdown_tags(self.detail_text, notes)
        self.detail_text.edit_modified(False)

    def _on_detail_text_modified(self, _event=None):
        if not self.detail_text.edit_modified():
            return
        self.detail_text.edit_modified(False)
        if self.selected_task_id is None:
            return
        self._cancel_detail_note_timer()
        task_id = self.selected_task_id
        self._detail_note_task_id = task_id
        self._detail_note_after_id = self.root.after(250, lambda tid=task_id: self._save_detail_notes(task_id=tid))

    def _save_detail_notes(self, task_id=None, force=False):
        self._detail_note_after_id = None
        target_id = task_id if task_id is not None else self._detail_note_task_id
        self._detail_note_task_id = None
        if target_id is None or not self.db or not self.db.conn or not self.db.cursor:
            return
        if not force and target_id != self.selected_task_id:
            return
        notes = self.detail_text.get("1.0", "end-1c")
        self.db.cursor.execute("UPDATE tasks SET more_info = ? WHERE id = ?", (notes, target_id))
        self.db.conn.commit()
        existing = self._task_cache.get(target_id)
        if existing:
            self._task_cache[target_id] = coerce_task_record(
                {
                    "id": existing.id,
                    "description": existing.description,
                    "progress": existing.progress,
                    "priority": existing.priority,
                    "due_date": existing.due_date,
                    "completed": existing.completed,
                    "folder": existing.folder,
                    "sort_order": existing.sort_order,
                    "more_info": notes,
                    "attachment_count": existing.attachment_count,
                }
            )
        if target_id == self.selected_task_id:
            apply_note_markdown_tags(self.detail_text, notes)

    def _on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        if iid.startswith("task::"):
            self._on_view_select_task(int(iid.split("task::", 1)[1]), None)
        elif iid.startswith("folder::"):
            self._on_view_select_folder(iid.split("folder::", 1)[1])

    def _on_view_select_task(self, task_id, folder_name):
        self.selected_task_id = int(task_id)
        if folder_name:
            self.selected_folder = folder_name
        self._sync_detail_pane()
        if self.view_mode == VIEW_KANBAN:
            self.kanban_view.update_selection_visuals(self.selected_task_id, self.selected_folder)

    def _on_view_select_folder(self, folder_name):
        self.selected_folder = folder_name
        self.selected_task_id = None
        self._sync_detail_pane()
        if self.view_mode == VIEW_KANBAN:
            self.kanban_view.update_selection_visuals(None, self.selected_folder)

    def _on_tree_press(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        if row_id.startswith("task::"):
            tid = int(row_id.split("task::", 1)[1])
            if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#6":
                self._toggle_complete_by_id(tid)
                return "break"
            self._drag_task_id = tid
            task = self._task_cache.get(tid)
            self._drag_source_folder = task.folder if task else None
            self._drag_start_y = event.y
            self._drag_active = False
            self._drag_target_folder = None

    def _on_tree_motion(self, event):
        if self._drag_task_id is None:
            return
        if abs(event.y - self._drag_start_y) > 6:
            self._drag_active = True
        if not self._drag_active:
            return
        row_id = self.tree.identify_row(event.y)
        target_folder = None
        if row_id and row_id.startswith("folder::"):
            target_folder = row_id.split("folder::", 1)[1]
        elif row_id and row_id.startswith("task::"):
            t = self._task_cache.get(int(row_id.split("task::", 1)[1]))
            target_folder = t.folder if t else None
        self._drag_target_folder = target_folder

    def _on_tree_release(self, _event):
        tid = self._drag_task_id
        src = self._drag_source_folder
        dst = self._drag_target_folder
        active = self._drag_active
        self._drag_task_id = None
        self._drag_source_folder = None
        self._drag_active = False
        self._drag_target_folder = None
        if active and tid is not None and dst and dst != src:
            self._move_task_to_folder(tid, dst)

    def _on_tree_double_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        if row_id.startswith("task::"):
            self._edit_task_by_id(int(row_id.split("task::", 1)[1]))
            return "break"
        if row_id.startswith("folder::"):
            fname = row_id.split("folder::", 1)[1]
            self._new_task_dialog(default_folder=fname)
            return "break"

    def _on_tree_right_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        self.tree.selection_set(row_id)
        if row_id.startswith("task::"):
            self._show_task_context_menu(event, int(row_id.split("task::", 1)[1]))
            return "break"
        if row_id.startswith("folder::"):
            self._show_folder_context_menu(event, row_id.split("folder::", 1)[1])
            return "break"

    def _on_tree_key_edit(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self._edit_task_by_id(int(sel[0].split("task::", 1)[1]))
            return "break"

    def _on_tree_key_toggle(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self._toggle_complete_by_id(int(sel[0].split("task::", 1)[1]))
            return "break"

    def _dismiss_context_menu(self):
        for seq, bid in self._dismiss_bind_ids:
            try:
                self.root.unbind(seq, bid)
            except tk.TclError:
                pass
        self._dismiss_bind_ids.clear()
        menu, self._active_context_menu = self._active_context_menu, None
        if menu is not None:
            try:
                menu.unpost()
                menu.destroy()
            except tk.TclError:
                pass

    def _popup_menu(self, menu, event):
        self._dismiss_context_menu()
        self._active_context_menu = menu
        self._context_menu_opened_at = time.monotonic()

        def _on_outside(e):
            if e.widget is menu:
                return
            if (time.monotonic() - self._context_menu_opened_at) < 0.15:
                return
            self._dismiss_context_menu()

        self._dismiss_bind_ids = [
            ("<ButtonPress-1>", self.root.bind("<ButtonPress-1>", _on_outside, add="+")),
            ("<Escape>", self.root.bind("<Escape>", lambda _e: self._dismiss_context_menu(), add="+")),
        ]
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _show_task_context_menu(self, event, task_id):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Edit Task...", command=lambda: self._edit_task_by_id(task_id))
        menu.add_command(label="Toggle Completed", command=lambda: self._toggle_complete_by_id(task_id))
        move_menu = tk.Menu(menu, tearoff=0)
        for fname in self._folder_order:
            move_menu.add_command(label=fname, command=lambda fn=fname: self._move_task_to_folder(task_id, fn))
        menu.add_cascade(label="Move to Folder", menu=move_menu)
        menu.add_separator()
        menu.add_command(label="Delete Task", command=lambda: self._delete_task_by_id(task_id))
        self._popup_menu(menu, event)

    def _show_folder_context_menu(self, event, folder_name):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="New Task in Folder...", command=lambda: self._new_task_dialog(default_folder=folder_name))
        if folder_name not in SYSTEM_FOLDERS:
            menu.add_command(label="Rename / Edit Folder...", command=lambda: self._rename_folder_dialog(folder_name))
            menu.add_command(label="Delete Folder...", command=lambda: self._delete_folder_dialog(folder_name))
        self._popup_menu(menu, event)

    def _new_task_dialog(self, default_folder=None):
        chosen_folder = default_folder
        if not chosen_folder:
            if self.current_folder_filter != "All":
                chosen_folder = self.current_folder_filter
            elif self.selected_folder:
                chosen_folder = self.selected_folder
            else:
                chosen_folder = "General"

        def _on_add_folder(name, icon=None):
            self.db.ensure_folder(name, icon=icon)
            self.db.conn.commit()
            self._reload_folder_metadata()

        dlg = TaskDialog(
            self.root,
            title="New Task",
            folders=self._folder_order,
            default_folder=chosen_folder,
            on_add_folder=_on_add_folder,
            on_temp_file=self._temp_files.append,
        )
        if not dlg.result:
            if dlg.folder_added:
                self.refresh_view()
            return
        res = dlg.result
        self.db.ensure_folder(res["folder"])
        cur = self.db.cursor
        cur.execute(
            """
            INSERT INTO tasks (description, progress, priority, due_date, completed, folder, sort_order, more_info)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                res["description"],
                res["progress"],
                res["priority"],
                res["due_date"],
                res["completed"],
                res["folder"],
                res["more_info"],
            ),
        )
        new_id = cur.lastrowid
        cur.execute("UPDATE tasks SET sort_order = ? WHERE id = ?", (new_id, new_id))
        if res["attachments"]:
            self.db.save_attachments(new_id, res["attachments"])
        self.db.conn.commit()
        self.selected_task_id = new_id
        self._attachment_counts_dirty = True
        self._reload_folder_metadata()
        self.refresh_view(force_attachments=True)

    def _edit_selected_task(self):
        if self.selected_task_id is None:
            StatusDialog(self.root, "No Selection", "No task selected.", "Please select a task to edit.", is_error=True)
            return
        self._edit_task_by_id(self.selected_task_id)

    def _edit_task_by_id(self, task_id):
        task = self._task_cache.get(int(task_id))
        if not task:
            return
        attachments = self.db.load_attachments(task.id)

        def _on_add_folder(name, icon=None):
            self.db.ensure_folder(name, icon=icon)
            self.db.conn.commit()
            self._reload_folder_metadata()

        dlg = TaskDialog(
            self.root,
            title="Edit Task",
            folders=self._folder_order,
            default_folder=task.folder,
            initial_data={
                "description": task.description,
                "progress": task.progress,
                "priority": task.priority,
                "due_date": task.due_date,
                "completed": task.completed,
                "folder": task.folder,
                "more_info": task.more_info,
            },
            on_add_folder=_on_add_folder,
            initial_attachments=attachments,
            on_temp_file=self._temp_files.append,
            load_attachment_data_fn=self.db.load_attachment_data,
        )
        if not dlg.result:
            if dlg.folder_added:
                self.refresh_view()
            return
        res = dlg.result
        self.db.ensure_folder(res["folder"])
        self.db.cursor.execute(
            """
            UPDATE tasks
            SET description = ?, progress = ?, priority = ?, due_date = ?, completed = ?, folder = ?, more_info = ?
            WHERE id = ?
            """,
            (
                res["description"],
                res["progress"],
                res["priority"],
                res["due_date"],
                res["completed"],
                res["folder"],
                res["more_info"],
                task.id,
            ),
        )
        self.db.sync_attachments(task.id, res["attachments"])
        self.db.conn.commit()
        self._attachment_counts_dirty = True
        self._reload_folder_metadata()
        self.refresh_view(force_attachments=True)

    def _delete_selected_task(self):
        if self.selected_task_id is None:
            return
        self._delete_task_by_id(self.selected_task_id)

    def _delete_task_by_id(self, task_id):
        task = self._task_cache.get(int(task_id))
        if not task:
            return
        confirm = ConfirmDialog(
            self.root,
            "Delete Task",
            "Delete task?",
            f"Delete '{task.description}'?",
            confirm_text="Delete",
            cancel_text="Cancel",
            is_danger=True,
        )
        if not confirm.confirmed:
            return
        self.db.cursor.execute("DELETE FROM tasks WHERE id = ?", (task.id,))
        self.db.conn.commit()
        if self.selected_task_id == task.id:
            self.selected_task_id = None
        self._attachment_counts_dirty = True
        self.refresh_view(force_attachments=True)

    def _toggle_complete_by_id(self, task_id):
        task = self._task_cache.get(int(task_id))
        if not task:
            return
        new_comp = 0 if task.completed == 1 else 1
        new_prog = 100 if new_comp == 1 else (90 if task.progress == 100 else task.progress)
        new_folder = "Complete" if new_comp == 1 else ("General" if task.folder == "Complete" else task.folder)
        self.db.ensure_folder(new_folder)
        self.db.cursor.execute(
            "UPDATE tasks SET completed = ?, progress = ?, folder = ? WHERE id = ?",
            (new_comp, new_prog, new_folder, task.id),
        )
        self.db.conn.commit()
        self._reload_folder_metadata()
        self.refresh_view()

    def _move_selected_task_dialog(self):
        if self.selected_task_id is None:
            StatusDialog(self.root, "No Selection", "No task selected.", "Please select a task to move.", is_error=True)
            return
        task = self._task_cache.get(self.selected_task_id)
        if not task:
            return
        targets = [f for f in self._folder_order if f != task.folder]
        if not targets:
            return
        self._move_task_to_folder(task.id, targets[0])

    def _move_task_to_folder(self, task_id, target_folder):
        task = self._task_cache.get(int(task_id))
        if not task or task.folder == target_folder:
            return
        src_folder = task.folder
        self.db.ensure_folder(target_folder)
        completed_flag = 1 if target_folder == "Complete" else (0 if src_folder == "Complete" else task.completed)
        progress_val = 100 if target_folder == "Complete" else task.progress
        self.db.cursor.execute(
            "UPDATE tasks SET folder = ?, completed = ?, progress = ? WHERE id = ?",
            (target_folder, completed_flag, progress_val, task.id),
        )
        self.db.conn.commit()
        updated = coerce_task_record(
            {
                "id": task.id,
                "description": task.description,
                "progress": progress_val,
                "priority": task.priority,
                "due_date": task.due_date,
                "completed": completed_flag,
                "folder": target_folder,
                "sort_order": task.sort_order,
                "more_info": task.more_info,
                "attachment_count": task.attachment_count,
            }
        )
        self._task_cache[task.id] = updated
        if self.view_mode == VIEW_KANBAN:
            moved = self.kanban_view.move_task_card(
                task_id=task.id,
                source_folder=src_folder,
                target_folder=target_folder,
                updated_task=updated,
                attachment_count=self._attachment_counts.get(task.id, updated.attachment_count),
                classify_due_fn=self._classify_due,
                selected_task_id=self.selected_task_id,
                selected_folder=self.selected_folder,
            )
            if moved:
                total, due_soon, overdue = self.db.get_status_counts(cached_tasks=list(self._task_cache.values()))
                self.status_var.set(f"{get_database_display_name(self.db_path)} — {total} tasks ({due_soon} soon, {overdue} overdue)")
                self._sync_detail_pane()
                return
        self.refresh_view()

    def _move_kanban_column(self, dragged_folder, target_folder, insert_after=False):
        movable = [f for f in self._folder_order if f not in SYSTEM_FOLDERS]
        if dragged_folder not in movable or target_folder not in movable or dragged_folder == target_folder:
            return
        movable.remove(dragged_folder)
        idx = movable.index(target_folder) + (1 if insert_after else 0)
        movable.insert(idx, dragged_folder)
        ordered = ["General"] + movable + ["Complete"]
        self.db.save_folder_order(ordered)
        self._reload_folder_metadata()
        self.refresh_view()

    def _create_folder_dialog(self):
        dlg = FolderEditorDialog(self.root, self._folder_order, lambda _f: get_default_icon_for_folder(None), mode="create")
        if not dlg.result:
            return
        name, icon = dlg.result
        self.db.ensure_folder(name, icon=icon)
        self.db.conn.commit()
        self._reload_folder_metadata()
        self.refresh_view()

    def _rename_folder_dialog(self, preselected=None):
        editable = [f for f in self._folder_order if f not in SYSTEM_FOLDERS]
        if not editable:
            StatusDialog(self.root, "No Custom Folders", "No custom folders.", "System folders cannot be renamed.", is_error=True)
            return
        dlg = FolderEditorDialog(
            self.root,
            editable,
            lambda f: self._folder_icons.get(f) or get_default_icon_for_folder(f),
            preselected_folder=preselected,
            mode="edit",
        )
        if not dlg.result:
            return
        old_name, new_name, icon = dlg.result
        self.db.ensure_folder(new_name, icon=icon)
        self.db.set_folder_icon(new_name, icon)
        if new_name != old_name:
            self.db.cursor.execute("UPDATE tasks SET folder = ? WHERE folder = ?", (new_name, old_name))
            self.db.cursor.execute("DELETE FROM folders WHERE name = ?", (old_name,))
            self.db.cursor.execute("DELETE FROM folder_states WHERE folder_name = ?", (old_name,))
            self.db.cursor.execute("DELETE FROM folder_states WHERE folder_name = ?", (f"tree::{old_name}",))
            self.db.cursor.execute("DELETE FROM folder_icons WHERE folder_name = ?", (old_name,))
            self.db.cursor.execute("DELETE FROM folder_order WHERE folder_name = ?", (old_name,))
        self.db.conn.commit()
        self._reload_folder_metadata()
        self.refresh_view()

    def _delete_folder_dialog(self, folder_name=None):
        target = folder_name or self.selected_folder
        if not target or target in SYSTEM_FOLDERS:
            StatusDialog(self.root, "Cannot Delete", "Cannot delete folder.", "Select a custom folder to delete.", is_error=True)
            return
        confirm = ConfirmDialog(
            self.root,
            "Delete Folder",
            "Delete folder?",
            f"Move tasks in '{target}' to 'General' and delete the folder?",
            confirm_text="Delete",
            cancel_text="Cancel",
            is_danger=True,
        )
        if not confirm.confirmed:
            return
        self.db.cursor.execute("UPDATE tasks SET folder = 'General' WHERE folder = ?", (target,))
        self.db.cursor.execute("DELETE FROM folders WHERE name = ?", (target,))
        self.db.cursor.execute("DELETE FROM folder_states WHERE folder_name = ?", (target,))
        self.db.cursor.execute("DELETE FROM folder_states WHERE folder_name = ?", (f"tree::{target}",))
        self.db.cursor.execute("DELETE FROM folder_icons WHERE folder_name = ?", (target,))
        self.db.cursor.execute("DELETE FROM folder_order WHERE folder_name = ?", (target,))
        self.db.conn.commit()
        if self.current_folder_filter == target:
            self.current_folder_filter = "All"
        self._reload_folder_metadata()
        self.refresh_view()

    def _clear_completed_tasks(self):
        confirm = ConfirmDialog(
            self.root,
            "Clear Completed Tasks",
            "Delete all completed tasks?",
            "This cannot be undone.",
            confirm_text="Clear Done",
            cancel_text="Cancel",
            is_danger=True,
        )
        if not confirm.confirmed:
            return
        self.db.cursor.execute("DELETE FROM tasks WHERE completed = 1")
        self.db.conn.commit()
        self._attachment_counts_dirty = True
        self.refresh_view(force_attachments=True)

    def _open_preferences(self):
        current = self.db.load_preferences()
        current["theme_mode"] = self.theme_mode
        current["menu_mode"] = self.menu_mode
        current["default_db_dir"] = (self.prefs.get("default_db_dir") or "").strip()

        def _apply_prefs(new_prefs):
            if self._closing:
                return
            merged = {**self.prefs, **new_prefs}
            merged["theme_mode"] = normalize_theme_mode(merged.get("theme_mode", self.theme_mode))
            self.prefs = merged
            default_db_dir = (merged.get("default_db_dir") or "").strip()
            save_local_config(
                theme_mode=merged["theme_mode"],
                menu_mode=merged["menu_mode"],
                default_db_dir=default_db_dir,
                default_folder_view=merged.get("default_folder_view", "All"),
                default_sort_by=merged.get("default_sort_by", "date"),
                default_view_mode=merged.get("default_view_mode", VIEW_TREE),
                hide_general_in_kanban=bool(merged.get("hide_general_in_kanban", False)),
                hide_detail_pane=bool(merged.get("hide_detail_pane", False)),
                startup_folder_state=merged.get("startup_folder_state", "open"),
                show_startup_alert=bool(merged.get("show_startup_alert", True)),
            )
            self.db.save_preferences(merged)

            self.theme_mode = merged["theme_mode"]
            self.hide_general_in_kanban = bool(merged.get("hide_general_in_kanban", False))

            new_sort = merged.get("default_sort_by", self.sort_by)
            if new_sort in ("date", "progress", "priority", "none"):
                self.sort_by = new_sort

            new_folder = merged.get("default_folder_view", self.current_folder_filter)
            if new_folder:
                self.current_folder_filter = new_folder

            new_view = merged.get("default_view_mode", self.view_mode)
            if new_view in VALID_VIEW_MODES and new_view != self.view_mode:
                self.view_mode = new_view
                self.view_mode_var.set(new_view)
                self._show_active_view_widget()

            hide_detail = bool(merged.get("hide_detail_pane", False))
            if hide_detail != self.hide_detail_pane:
                self.hide_detail_pane = hide_detail
                if hide_detail:
                    try:
                        self.main_paned.forget(self.detail_frame)
                    except tk.TclError:
                        pass
                else:
                    try:
                        self.main_paned.add(self.detail_frame, weight=1)
                    except tk.TclError:
                        pass

            if merged["menu_mode"] != self.menu_mode:
                self.menu_mode = merged["menu_mode"]
                self._rebuild_menu_chrome()

            self._apply_theme()
            self._reload_folder_metadata()
            self.refresh_view()

        PreferencesDialog(self.root, self._folder_order, current, on_change_prefs=_apply_prefs)

    def _switch_database(self, new_db_path):
        self._persist_folder_states_to_db()
        self.db.cleanup_and_close()
        self.db = self._open_db(new_db_path)
        self.db_path = self.db.db_path
        self.prefs["last_db_path"] = self.db_path
        save_local_config(last_db_path=self.db_path)
        local_prefs = load_local_config()
        if (local_prefs.get("theme_mode") or "").strip():
            self.theme_mode = normalize_theme_mode(local_prefs["theme_mode"])
            self.prefs["theme_mode"] = self.theme_mode
        else:
            db_prefs = self.db.load_preferences() if (self.db and self.db.conn) else {}
            if "theme_mode" in db_prefs:
                self.theme_mode = normalize_theme_mode(db_prefs["theme_mode"])
                self.prefs["theme_mode"] = self.theme_mode
                save_local_config(theme_mode=self.theme_mode)
        self._apply_theme()
        self.selected_task_id = None
        self.selected_folder = None
        self._attachment_counts_dirty = True
        self._reload_folder_metadata()
        self.refresh_view(force_attachments=True)

    def _flush_and_save_current_db(self):
        self._flush_detail_notes()
        self._persist_folder_states_to_db()

        if not self.db or not self.db.conn or not self.db_path:
            return None

        try:
            self.db.conn.commit()
            return self.db.save_to(self.db_path)
        except Exception:
            try:
                self.db.conn.commit()
                self.db.cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.db.conn.commit()
                return self.db_path
            except Exception as exc:
                StatusDialog(
                    self.root,
                    "Save Warning",
                    "Could not save the current database.",
                    str(exc),
                    is_error=True,
                )
                return None

    def _clear_database_contents(self):
        if not self.db or not self.db.conn:
            return
        cur = self.db.cursor
        for table in ("task_attachments", "tasks", "folder_states", "folder_icons", "folder_order", "folders"):
            try:
                cur.execute(f"DELETE FROM {table}")
            except sqlite3.Error:
                pass
        self.db.conn.commit()
        self.db.initialize()
        try:
            self.db.vacuum()
        except Exception:
            pass
        self.selected_task_id = None
        self.selected_folder = None
        self._attachment_counts_dirty = True
        self._reload_folder_metadata()
        self.refresh_view(force_attachments=True)

    def _new_database(self):
        default_dir = get_default_db_dir()
        path = filedialog.asksaveasfilename(
            parent=self.root,
            initialdir=default_dir,
            initialfile="todo.db",
            defaultextension=".db",
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="New Database",
        )
        if not path:
            return
        if os.path.exists(path):
            confirm = ConfirmDialog(
                self.root,
                "Overwrite Database",
                "Overwrite existing database?",
                f"'{os.path.basename(path)}' already exists. Replace its contents?",
                confirm_text="Overwrite",
                cancel_text="Cancel",
                is_danger=True,
            )
            if not confirm.confirmed:
                return
        saved_path = self._flush_and_save_current_db()
        self._switch_database(path)
        self._clear_database_contents()
        msg = f"Created and cleared:\n{self.db_path}"
        if saved_path:
            msg += f"\n\nPrevious database saved to:\n{saved_path}"
        StatusDialog(self.root, "New Database", "New database ready.", msg)

    def _open_database(self):
        default_dir = get_default_db_dir()
        path = filedialog.askopenfilename(
            parent=self.root,
            initialdir=default_dir,
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Open Database",
        )
        if not path:
            return
        saved_path = self._flush_and_save_current_db()
        self._switch_database(path)
        if saved_path:
            StatusDialog(
                self.root,
                "Database Opened",
                "Previous database saved.",
                f"Saved to:\n{saved_path}\n\nOpened:\n{self.db_path}",
            )

    def _save_database_as(self):
        default_dir = get_default_db_dir()
        path = filedialog.asksaveasfilename(
            parent=self.root,
            initialdir=default_dir,
            initialfile=get_database_display_name(self.db_path),
            defaultextension=".db",
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Save Database As",
        )
        if not path:
            return
        try:
            self._persist_folder_states_to_db()
            dest = self.db.save_to(path)
            self._switch_database(dest)
            StatusDialog(self.root, "Save Database As", "Database saved.", f"Saved copy to:\n{dest}")
        except Exception as exc:
            StatusDialog(self.root, "Save Error", "Could not save database.", str(exc), is_error=True)

    def _backup_database(self):
        from config_utils import get_backup_dir
        backup_dir = get_backup_dir()
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"todo_backup_{stamp}.db"
        dest = filedialog.asksaveasfilename(
            parent=self.root,
            initialdir=backup_dir,
            initialfile=default_name,
            defaultextension=".db",
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Backup Database",
        )
        if not dest:
            return
        try:
            self._persist_folder_states_to_db()
            saved = self.db.save_to(dest)
            StatusDialog(self.root, "Backup Complete", "Database backed up.", f"Saved backup to:\n{saved}")
        except Exception as exc:
            StatusDialog(self.root, "Backup Error", "Backup failed.", str(exc), is_error=True)

    def _import_database(self):
        default_dir = get_default_db_dir()
        path = filedialog.askopenfilename(
            parent=self.root,
            initialdir=default_dir,
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Restore Database",
        )
        if path:
            saved_path = self._flush_and_save_current_db()
            self._switch_database(path)
            if saved_path:
                StatusDialog(
                    self.root,
                    "Database Restored",
                    "Previous database saved.",
                    f"Saved to:\n{saved_path}\n\nRestored:\n{self.db_path}",
                )

    def _compact_database(self):
        try:
            self.db.vacuum()
            StatusDialog(self.root, "Compact Database", "Database compacted.", "Freed unused SQLite pages.")
        except Exception as exc:
            StatusDialog(self.root, "Compact Error", "Compact failed.", str(exc), is_error=True)

    def _export_csv(self):
        def _do_export(scope_dlg):
            scope = scope_dlg.get_scope()
            if scope is None:
                return
            out_path = filedialog.asksaveasfilename(
                parent=scope_dlg,
                initialdir=get_documents_dir(),
                initialfile="tasks.csv",
                defaultextension=".csv",
                filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            )
            if not out_path:
                return
            folder_arg = None if scope == "All" else scope
            rows = self.db.load_tasks(active_folder=folder_arg or "All", sort_by="none")
            progress = ProgressDialog(self.root, "Exporting CSV", "Exporting tasks...", maximum=len(rows))
            try:
                with open(out_path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(["id", "description", "progress", "priority", "due_date", "completed", "folder", "sort_order", "more_info"])
                    for idx, r in enumerate(rows, start=1):
                        writer.writerow([sanitize_csv_cell(v) for v in r])
                        if idx % 25 == 0 or idx == len(rows):
                            progress.update_progress(idx, status_text=f"Exported {idx}/{len(rows)} tasks")
            finally:
                progress.close()
            _close_modal(scope_dlg)
            StatusDialog(self.root, "Export Complete", "CSV exported.", f"Saved to:\n{out_path}")

        ScopeSelectionDialog(
            self.root,
            "Export CSV",
            "Export tasks to CSV",
            "All tasks",
            "Folder:",
            self._folder_order,
            [("Export", 12, _do_export, tk.LEFT), ("Cancel", 10, lambda d: _close_modal(d), tk.RIGHT)],
        )

    def _import_csv(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            initialdir=get_documents_dir(),
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            title="Import CSV",
        )
        if not path:
            return
        try:
            file_size = os.path.getsize(path)
        except OSError as exc:
            StatusDialog(self.root, "Import Error", "Could not read CSV.", str(exc), is_error=True)
            return
        if file_size > MAX_IMPORT_BYTES:
            StatusDialog(self.root, "File Too Large", "CSV too large.", "File exceeds the maximum import size.", is_error=True)
            return

        try:
            with open(path, "r", newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                entries = list(reader)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            StatusDialog(self.root, "Import Error", "Invalid CSV file.", str(exc), is_error=True)
            return

        existing_keys = set()
        for r in self._task_cache.values():
            try:
                norm_due = normalize_date_str(r.due_date)
            except ValueError:
                norm_due = r.due_date.strip()
            existing_keys.add((r.description.strip().lower(), r.folder.strip().lower(), norm_due))

        dup_count = 0
        for row in entries:
            raw_due = (row.get("due_date") or "").strip()
            try:
                norm_due = normalize_date_str(raw_due)
            except ValueError:
                norm_due = raw_due
            if (
                (row.get("description") or "").strip().lower(),
                (row.get("folder") or "General").strip().lower(),
                norm_due,
            ) in existing_keys:
                dup_count += 1

        import_dups = True
        if dup_count:
            import_dups = DuplicateImportDialog(self.root, dup_count).import_duplicates

        progress = ProgressDialog(self.root, "Importing CSV", "Importing tasks...", maximum=len(entries))
        imported = 0
        try:
            for idx, row in enumerate(entries, start=1):
                desc = (row.get("description") or "").strip()
                if not desc:
                    continue
                folder = (row.get("folder") or "General").strip() or "General"
                due = (row.get("due_date") or datetime.now().strftime(DATE_FORMAT)).strip()
                try:
                    due = normalize_date_str(due)
                except ValueError:
                    due = datetime.now().strftime(DATE_FORMAT)
                key = (desc.lower(), folder.lower(), due)
                if not import_dups and key in existing_keys:
                    continue
                self.db.ensure_folder(folder)
                self.db.cursor.execute(
                    """
                    INSERT INTO tasks (description, progress, priority, due_date, completed, folder, sort_order, more_info)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        desc,
                        _parse_csv_progress(row.get("progress")),
                        (row.get("priority") or "Medium").capitalize(),
                        due,
                        _parse_csv_completed(row.get("completed")),
                        folder,
                        row.get("more_info") or "",
                    ),
                )
                imported += 1
                if idx % 25 == 0 or idx == len(entries):
                    progress.update_progress(idx, status_text=f"Imported {imported} task(s)")
            self.db.conn.commit()
        finally:
            progress.close()
        self._reload_folder_metadata()
        self.refresh_view()
        StatusDialog(self.root, "Import Complete", "CSV imported.", f"Imported {imported} task(s).")

    def _print_dialog(self):
        self.print_controller.open_print_dialog()

    def _show_startup_attention_if_needed(self):
        if self._closing or not self.db or not self.db.conn:
            return
        rows = self.db.load_tasks(active_folder="All", sort_by="none")
        today = datetime.now().date()
        soon_counts = {}
        overdue_counts = {}
        for r in rows:
            rec = coerce_task_record(r)
            if rec.completed == 1:
                continue
            try:
                due_dt = self._parse_date(rec.due_date)
            except ValueError:
                continue
            delta = (due_dt - today).days
            fname = rec.folder or "General"
            if delta < 0:
                overdue_counts[fname] = overdue_counts.get(fname, 0) + 1
            elif delta <= 7:
                soon_counts[fname] = soon_counts.get(fname, 0) + 1
        if soon_counts or overdue_counts:
            StartupAttentionDialog(
                self.root,
                sorted(soon_counts.items()),
                sorted(overdue_counts.items()),
            )

    def _show_help(self):
        HelpDialog(self.root)

    def _show_about(self):
        task_count = len(self.db.load_tasks(active_folder="All", sort_by="none")) if (self.db and self.db.conn) else 0
        size_kb = compute_db_size_kb(self.db_path)
        AboutDialog(self.root, self.db_path, size_kb, task_count, icon_path=get_icon_path())

    def _on_close(self):
        self._closing = True
        self._prepare_bar_for_destroy(self.classic_menubar)
        self._prepare_bar_for_destroy(self.ribbon_bar)
        self._dismiss_context_menu()
        self._save_window_geometry()
        self._flush_detail_notes()
        self._persist_folder_states_to_db()
        last_db = getattr(self.db, "db_path", None) or self.db_path
        if last_db:
            try:
                self.prefs["last_db_path"] = last_db
                save_local_config(last_db_path=last_db, theme_mode=self.theme_mode)
            except Exception:
                pass
        if self.db:
            self.db.cleanup_and_close()
        for path in list(self._temp_files):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def main():
    arg_db = sys.argv[1] if len(sys.argv) > 1 else None
    root = tk.Tk()
    TodoApp(root, db_path=arg_db)
    root.mainloop()


if __name__ == "__main__":
    main()