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

import atexit
import csv
from datetime import datetime, timedelta
import os
import shutil
import sqlite3
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback

from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    DIALOG_BOLD_FONT,
    DIALOG_FONT,
    MAX_DESCRIPTION_LEN,
    MAX_FOLDER_NAME_LEN,
    MAX_MORE_INFO_LEN,
    SMALL_FONT,
    VALID_VIEW_MODES,
    VIEW_AGENDA,
    VIEW_KANBAN,
    VIEW_TREE,
    find_app_icon,
    get_data_dir,
    get_default_db_path,
    get_default_icon_for_folder,
    get_documents_dir,
    install_messagebox_font_overrides,
    is_flatpak,
    load_local_config,
    make_modal,
    normalize_date_str,
    parse_display_or_iso_date,
    save_local_config,
    show_sized_message,
    validate_folder_name,
)
from database import TodoDatabase
from dialogs import (
    AboutDialog,
    AgendaListView,
    FirstBootSetupDialog,
    FolderEditorDialog,
    KanbanBoardView,
    PreferencesDialog,
    ScopeSelectionDialog,
    StartupAttentionDialog,
    StatusDialog,
    TaskDialog,
)
from help import HelpDialog
from print_engine import PrintController
from theme import (
    apply_global_menu_palette,
    apply_menu_theme,
    apply_theme_to_widget,
    configure_treeview_tags,
    configure_treeview_theme,
    detect_tk_scaling,
    get_theme_palette,
)


class TodoManagerApp:
    # Main application window managing folders, tasks, SQLite persistence, and UI actions.
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE_FULL)

        local_cfg = load_local_config()
        self.root.geometry(local_cfg["window_geometry"])

        icon_path = find_app_icon()
        if icon_path:
            try:
                self._app_icon_img = tk.PhotoImage(file=icon_path)
                self.root.iconphoto(True, self._app_icon_img)
            except tk.TclError:
                self._app_icon_img = None

        self.active_folder = "All"
        self.active_view_mode = VIEW_TREE
        self.selected_task_id = None
        self.selected_folder = None
        self.active_search = None
        self.session_sort_by = None
        self.dragged_iid = None
        self.folder_open_state = {}
        self.folder_icons = {}
        self.folders = ["General", "Complete"]
        self.tasks = []
        self.temp_files = []
        self.preferences = {
            "startup_folder_state": "open",
            "default_folder_view": "All",
            "default_view_mode": VIEW_TREE,
            "default_sort_by": "date",
            "show_startup_alert": True,
        }
        self.print_controller = PrintController(self)

        self._prune_stale_flatpak_temps()
        db_path = self._resolve_startup_db(local_cfg)
        self._configure_styles()
        self._build_ui()
        self._open_database(db_path)
        self._bind_events()

    @property
    def conn(self):
        return self.db.conn if hasattr(self, "db") else None

    @property
    def cursor(self):
        return self.db.cursor if hasattr(self, "db") else None

    def _safe_rollback(self):
        if self.conn:
            try:
                self.conn.rollback()
            except sqlite3.Error:
                pass

    def _register_temp_file(self, path):
        if path and path not in self.temp_files:
            self.temp_files.append(path)

    def _prune_stale_flatpak_temps(self):
        if not is_flatpak():
            return
        cutoff = time.time() - (24 * 3600)
        for sub in ("tmp_attachments", "tmp_prints"):
            folder = os.path.join(get_data_dir(), sub)
            if not os.path.isdir(folder):
                continue
            try:
                for name in os.listdir(folder):
                    fpath = os.path.join(folder, name)
                    try:
                        if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                            os.remove(fpath)
                    except OSError:
                        pass
            except OSError:
                pass

    def _resolve_startup_db(self, local_cfg):
        default_db = os.path.abspath(get_default_db_path())
        chosen = os.path.abspath(local_cfg.get("db_path") or default_db)
        if local_cfg.get("first_boot_completed", False):
            return chosen

        self.root.deiconify()
        self.root.update_idletasks()
        dlg = FirstBootSetupDialog(self.root)
        if dlg.choice == "existing":
            selected = filedialog.askopenfilename(
                parent=self.root,
                initialdir=get_documents_dir(),
                filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
                title="Select Existing Database",
            )
            chosen = os.path.abspath(selected) if selected else default_db
        else:
            chosen = default_db

        save_local_config(db_path=chosen, first_boot_completed=True)
        return chosen

    def _configure_styles(self):
        self.theme = get_theme_palette(self.root)
        apply_global_menu_palette(self.root, self.theme)
        apply_theme_to_widget(self.root, self.theme)
        configure_treeview_theme(self.root, self.theme)

    def _build_menu_bar(self):
        bg, fg = self.theme["dialog_bg"], self.theme["dialog_fg"]
        active_bg, active_fg = self.theme["select_bg"], self.theme["tree_selected_fg"]
        menu_colors = {
            "background": bg,
            "foreground": fg,
            "activebackground": active_bg,
            "activeforeground": active_fg,
            "disabledforeground": self.theme["disabled_fg"],
        }

        def make_menu():
            menu = tk.Menu(self.root, tearoff=0, font=DIALOG_FONT, **menu_colors)
            apply_menu_theme(menu, self.theme)
            return menu

        def populate_menu(menu, entries):
            for entry in entries:
                if entry is None:
                    menu.add_separator()
                else:
                    label, cmd, accel = entry
                    if accel:
                        menu.add_command(label=label, command=cmd, accelerator=accel)
                    else:
                        menu.add_command(label=label, command=cmd)

        file_menu = make_menu()
        populate_menu(
            file_menu,
            (
                ("New Task", self.new_task, "Ctrl+N"),
                ("New Folder", self.create_folder, "Ctrl+Shift+N"),
                None,
                ("Print...", self.open_print_dialog, "Ctrl+Shift+P"),
                None,
                ("Export to CSV", self.export_to_csv, "Ctrl+Shift+E"),
                ("Import from CSV", self.import_from_csv, "Ctrl+Shift+I"),
                None,
                ("Preferences...", self.open_preferences, "Ctrl+,"),
                None,
                ("Exit Program", self._close_app, "Ctrl+Q"),
            ),
        )

        edit_menu = make_menu()
        populate_menu(
            edit_menu,
            (
                ("Edit Task / Files", self.edit_task, "Ctrl+E"),
                ("Delete Selected", self.delete_selected, "Delete"),
                None,
                ("Move Task to Folder...", self.move_selected_task_to_folder, "Ctrl+M"),
                ("Rename Folder...", self.rename_folder, "Ctrl+R"),
                ("Delete Folder", self.delete_folder, "Ctrl+Shift+F"),
                None,
                ("Delete Completed Tasks", self.clear_completed_tasks, "Ctrl+Shift+C"),
            ),
        )

        view_menu = make_menu()
        populate_menu(
            view_menu,
            (
                ("Tree View", lambda: self.set_view_mode(VIEW_TREE), None),
                ("Kanban Board", lambda: self.set_view_mode(VIEW_KANBAN), None),
                ("Agenda View", lambda: self.set_view_mode(VIEW_AGENDA), None),
                None,
                ("Change Folder...", self.change_folder_view, "Ctrl+G"),
                None,
                ("Search Tasks", self.search_tasks, "Ctrl+F"),
                ("Show All Tasks", self.reset_view, "Ctrl+A"),
                None,
                ("Sort by Due Date", lambda: self._set_session_sort("date"), "Ctrl+D"),
                ("Sort by Progress", lambda: self._set_session_sort("progress"), None),
                ("Sort by Priority", lambda: self._set_session_sort("priority"), "Ctrl+P"),
                ("Sort Manually", lambda: self._set_session_sort("none"), None),
            ),
        )

        help_menu = make_menu()
        populate_menu(
            help_menu,
            (
                ("Help Contents", self.show_help, "F1"),
                ("Keyboard Shortcuts", lambda: self.show_help("Keyboard Shortcuts"), None),
                None,
                ("About", self.show_about, None),
            ),
        )

        menubar_frame = tk.Frame(self.root, bg=bg, highlightthickness=1, highlightbackground=self.theme["border"])
        menubar_frame.pack(fill=tk.X, side=tk.TOP)

        for label, menu in (("File", file_menu), ("Edit", edit_menu), ("View", view_menu), ("Help", help_menu)):
            btn = tk.Menubutton(
                menubar_frame,
                text=label,
                font=DIALOG_FONT,
                bg=bg,
                fg=fg,
                activebackground=active_bg,
                activeforeground=active_fg,
                relief=tk.FLAT,
                bd=0,
                padx=10,
                pady=4,
            )
            btn.pack(side=tk.LEFT)

            def _popup(_event, m=menu, b=btn):
                apply_menu_theme(m, self.theme)
                m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
                return "break"

            btn.bind("<Button-1>", _popup)

        return make_menu

    def _build_ui(self):
        make_menu = self._build_menu_bar()

        content_frame = ttk.Frame(self.root, padding=(10, 8))
        content_frame.pack(fill=tk.BOTH, expand=True)
        content_frame.rowconfigure(0, weight=1)
        content_frame.columnconfigure(0, weight=1)

        self.tree_frame = ttk.Frame(content_frame)
        self.tree_frame.grid(row=0, column=0, sticky="nsew")
        self.tree_frame.rowconfigure(0, weight=1)
        self.tree_frame.columnconfigure(0, weight=1)

        columns = ("notes", "attached_files", "progress", "priority", "due_date", "completed")
        self.tree = ttk.Treeview(self.tree_frame, columns=columns, show="tree headings", selectmode="browse")
        v_scroll = ttk.Scrollbar(self.tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        h_scroll = ttk.Scrollbar(self.tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")

        for col_id, heading, width, minwidth, anchor in (
            ("#0", "Folder / Task", 760, 580, tk.W),
            ("notes", "Notes", 75, 70, tk.CENTER),
            ("attached_files", "Attached Files", 115, 105, tk.CENTER),
            ("progress", "Progress", 90, 80, tk.CENTER),
            ("priority", "Priority", 95, 85, tk.CENTER),
            ("due_date", "Due Date", 115, 105, tk.CENTER),
            ("completed", "Status", 75, 70, tk.CENTER),
        ):
            self.tree.column(col_id, width=width, minwidth=minwidth, anchor=anchor)
            self.tree.heading(col_id, text=heading, anchor=anchor)

        configure_treeview_tags(self.tree, self.theme)

        view_callbacks = {
            "select_task": self._select_task,
            "select_folder": self._select_folder,
            "new_task": lambda fn: self.new_task(preselected_folder=fn),
            "edit_task": lambda tid: self.edit_task(task_id=tid),
            "toggle_complete": self.toggle_task_completed,
            "move_task": self._move_task_to_folder_direct,
            "task_context": self._popup_task_context_at_event,
            "folder_context": self._popup_folder_context_at_event,
        }

        self.kanban_view = KanbanBoardView(content_frame, self.theme, view_callbacks)
        self.kanban_view.grid(row=0, column=0, sticky="nsew")
        self.kanban_view.grid_remove()

        self.agenda_view = AgendaListView(content_frame, self.theme, view_callbacks)
        self.agenda_view.grid(row=0, column=0, sticky="nsew")
        self.agenda_view.grid_remove()

        status_frame = ttk.Frame(self.root, padding=(10, 4))
        status_frame.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(fill=tk.X, side=tk.BOTTOM)
        self.status_var = tk.StringVar(value="Total Number of Tasks: 0 | Due (<7 days): 0 | Overdue: 0")
        ttk.Label(status_frame, textvariable=self.status_var, font=SMALL_FONT, anchor=tk.W).pack(side=tk.LEFT)

        self.task_context_menu = make_menu()
        self.task_context_menu.add_command(label="Complete Task", command=self._context_toggle_complete)
        self.task_context_menu.add_command(label="Edit Task / Files", command=self.edit_task)
        self.task_context_menu.add_command(label="Delete Task", command=self._context_delete_task)

        self.folder_context_menu = make_menu()
        self.folder_context_menu.add_command(label="Edit Folder", command=self._context_rename_folder)
        self.folder_context_menu.add_command(label="Delete Folder", command=self._context_delete_folder)

    def set_view_mode(self, mode):
        if mode not in VALID_VIEW_MODES:
            mode = VIEW_TREE
        self.active_view_mode = mode
        self.tree_frame.grid_remove()
        self.kanban_view.grid_remove()
        self.agenda_view.grid_remove()

        if mode == VIEW_KANBAN:
            self.kanban_view.grid()
        elif mode == VIEW_AGENDA:
            self.agenda_view.grid()
        else:
            self.tree_frame.grid()
        self.refresh_active_view()

    def _select_task(self, task_id, folder_name=None):
        self.selected_task_id = task_id
        if folder_name:
            self.selected_folder = folder_name

    def _select_folder(self, folder_name):
        self.selected_task_id = None
        self.selected_folder = folder_name
        if self.active_view_mode == VIEW_KANBAN:
            self.kanban_view.update_selection_visuals(None, folder_name)

    def _get_selected_task_id(self):
        if self.active_view_mode == VIEW_KANBAN:
            return self.selected_task_id
        if self.active_view_mode == VIEW_AGENDA:
            sel = self.agenda_view.tree.selection()
            if sel and sel[0].startswith("task::"):
                return int(sel[0].split("task::", 1)[1])
            return self.selected_task_id
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            return int(sel[0].split("task::", 1)[1])
        return None

    def _get_selected_folder_name(self):
        if self.active_view_mode == VIEW_KANBAN:
            return self.selected_folder
        sel = self.tree.selection()
        if sel and sel[0].startswith("folder::"):
            return sel[0].split("folder::", 1)[1]
        return None

    def _open_database(self, db_path, reset_search=False):
        if reset_search:
            self.active_search = None
        if hasattr(self, "db") and self.db:
            self.db.close()
        self.db = TodoDatabase(db_path)
        self.db.initialize()
        self.preferences = self.db.load_preferences()
        self.session_sort_by = None
        self.selected_task_id = None
        self.selected_folder = None
        if hasattr(self, "kanban_view"):
            self.kanban_view._last_render_key = None
        self._reload_after_db_change()

    def _refresh_folders_and_icons(self):
        self.folders = self.db.load_folders()
        self.folder_icons = self.db.load_folder_icons()

    def _reload_after_db_change(self):
        self._refresh_folders_and_icons()
        saved_states = self.db.load_folder_states()
        mode = self.preferences.get("startup_folder_state", "open")
        self.folder_open_state = {}
        for f in self.folders:
            self.folder_icons.setdefault(f, get_default_icon_for_folder(f))
            if mode == "closed":
                self.folder_open_state[f] = False
            elif mode == "remember":
                self.folder_open_state[f] = saved_states.get(f, True)
            else:
                self.folder_open_state[f] = True

        default_view = self.preferences.get("default_folder_view", "All")
        self.active_folder = default_view if (default_view == "All" or default_view in self.folders) else "All"
        view_mode = self.preferences.get("default_view_mode", VIEW_TREE)
        self.set_view_mode(view_mode if view_mode in VALID_VIEW_MODES else VIEW_TREE)
        self._refresh_tasks_and_ui()

    def _effective_sort_mode(self):
        if self.session_sort_by in ("date", "progress", "priority", "none"):
            return self.session_sort_by
        pref = self.preferences.get("default_sort_by", "date")
        return pref if pref in ("date", "progress", "priority", "none") else "date"

    def _refresh_tasks_and_ui(self):
        self.tasks = self.db.load_tasks(self.active_folder, self.active_search, self._effective_sort_mode())
        self.refresh_active_view()
        self.update_status_bar()

    def refresh_active_view(self):
        if self.active_view_mode == VIEW_KANBAN:
            self.refresh_kanban()
        elif self.active_view_mode == VIEW_AGENDA:
            self.refresh_agenda()
        else:
            self.refresh_treeview()

    def _classify_due_date(self, due_date_str, completed):
        if completed == 1:
            return "normal"
        try:
            days_left = (parse_display_or_iso_date(due_date_str) - datetime.now().date()).days
            if days_left < 0:
                return "overdue"
            if days_left < 7:
                return "due_soon"
        except Exception:
            pass
        return "normal"

    def update_status_bar(self):
        try:
            if self.active_folder == "All" and not self.active_search:
                rows = [(t[4], t[5]) for t in self.tasks]
            else:
                self.cursor.execute("SELECT due_date, completed FROM tasks")
                rows = self.cursor.fetchall()
            due_soon = sum(1 for d, c in rows if self._classify_due_date(d, c) == "due_soon")
            overdue = sum(1 for d, c in rows if self._classify_due_date(d, c) == "overdue")
            view_label = self.active_view_mode.capitalize()
            self.status_var.set(f"View: {view_label} | Total Number of Tasks: {len(rows)} | Due (<7 days): {due_soon} | Overdue: {overdue}")
        except Exception as e:
            self.status_var.set(f"Status unavailable: {e}")

    def _sync_folder_states(self, commit=True):
        if not hasattr(self, "tree") or not self.conn:
            return False
        changed = False
        for iid in self.tree.get_children(""):
            if iid.startswith("folder::"):
                fname = iid.split("folder::", 1)[1]
                is_open = bool(self.tree.item(iid, "open"))
                if self.folder_open_state.get(fname) != is_open:
                    changed = True
                self.folder_open_state[fname] = is_open
                self.db.upsert_folder_state(fname, is_open)
        if changed and commit:
            self.conn.commit()
        return changed

    def _checkpoint_wal_if_possible(self):
        if not self.conn or not self.cursor:
            return
        self.conn.commit()
        try:
            self.cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.DatabaseError:
            pass

    def _backup_sqlite_conn(self, dest_path):
        with sqlite3.connect(dest_path) as dest:
            self.conn.backup(dest)

    def refresh_treeview(self):
        self._sync_folder_states(commit=False)
        selected = self.tree.selection()
        selected_iid = selected[0] if selected else None

        self.tree.delete(*self.tree.get_children())
        att_counts = self.db.get_attachment_counts()

        folders_to_show = [self.active_folder] if (self.active_folder and self.active_folder != "All") else list(self.folders)
        grouped = {f: [] for f in folders_to_show}
        for task in self.tasks:
            fname = task[6] or "General"
            if fname not in grouped:
                grouped[fname] = []
                folders_to_show.append(fname)
            grouped[fname].append(task)

        for fname in folders_to_show:
            f_iid = f"folder::{fname}"
            ftasks = grouped.get(fname, [])
            icon = self.folder_icons.get(fname) or get_default_icon_for_folder(fname)
            self.tree.insert(
                "",
                tk.END,
                iid=f_iid,
                text=f"{icon} {fname} ({len(ftasks)})",
                values=("", "", "", "", "", ""),
                open=self.folder_open_state.get(fname, True),
                tags=("folder_node",),
            )
            for task in ftasks:
                try:
                    due_str = normalize_date_str(task[4])
                except ValueError:
                    due_str = task[4]
                completed_flag = task[5]
                values = (
                    "✓" if (task[8] or "").strip() else "✗",
                    str(int(att_counts.get(task[0], 0))),
                    f"{task[2]}%",
                    str(task[3]).capitalize(),
                    due_str,
                    "✓" if completed_flag == 1 else "✗",
                )
                self.tree.insert(
                    f_iid,
                    tk.END,
                    iid=f"task::{task[0]}",
                    text=task[1],
                    values=values,
                    tags=(self._classify_due_date(due_str, completed_flag),),
                )

        if selected_iid and self.tree.exists(selected_iid):
            self.tree.selection_set(selected_iid)

    def refresh_kanban(self):
        folders_to_show = [self.active_folder] if (self.active_folder and self.active_folder != "All") else list(self.folders)
        att_counts = self.db.get_attachment_counts()
        self.kanban_view.render(
            folders=folders_to_show,
            folder_icons=self.folder_icons,
            tasks=self.tasks,
            attachment_counts=att_counts,
            classify_due_fn=self._classify_due_date,
            selected_task_id=self.selected_task_id,
            selected_folder=self.selected_folder,
        )

    def refresh_agenda(self):
        att_counts = self.db.get_attachment_counts()
        self.agenda_view.render(
            tasks=self.tasks,
            attachment_counts=att_counts,
            classify_due_fn=self._classify_due_date,
            parse_date_fn=parse_display_or_iso_date,
            today_date=datetime.now().date(),
            selected_task_id=self.selected_task_id,
        )

    def _bind_events(self):
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewOpen>>", lambda _e: self._sync_folder_states())
        self.tree.bind("<<TreeviewClose>>", lambda _e: self._sync_folder_states())
        self.tree.bind("<ButtonPress-1>", self._on_drag_start)
        self.tree.bind("<B1-Motion>", self._on_drag_motion)
        self.tree.bind("<ButtonRelease-1>", self._on_drag_release)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Control-Button-1>", self._on_right_click)

        for seq, fn in {
            "<Control-n>": self.new_task,
            "<Control-Shift-N>": self.create_folder,
            "<Control-e>": self.edit_task,
            "<Delete>": self.delete_selected,
            "<Control-m>": self.move_selected_task_to_folder,
            "<Control-r>": self.rename_folder,
            "<Control-Shift-F>": self.delete_folder,
            "<Control-g>": self.change_folder_view,
            "<Control-f>": self.search_tasks,
            "<Control-a>": self.reset_view,
            "<Control-p>": lambda: self._set_session_sort("priority"),
            "<Control-d>": lambda: self._set_session_sort("date"),
            "<Control-Shift-P>": self.open_print_dialog,
            "<Control-Shift-E>": self.export_to_csv,
            "<Control-Shift-I>": self.import_from_csv,
            "<Control-comma>": self.open_preferences,
            "<Control-Shift-C>": self.clear_completed_tasks,
            "<Control-q>": self._close_app,
            "<F1>": self.show_help,
        }.items():
            self.root.bind(seq, lambda _e, handler=fn: handler())

    def _is_status_column(self, event):
        return self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#6"

    def _popup_task_context_at_event(self, event, task_id):
        self.selected_task_id = task_id
        self.cursor.execute("SELECT completed FROM tasks WHERE id = ?", (task_id,))
        row = self.cursor.fetchone()
        is_done = bool(row and row[0] == 1)
        self.task_context_menu.entryconfigure(0, label="Mark Incomplete" if is_done else "Complete Task")
        apply_menu_theme(self.task_context_menu, self.theme)
        self.task_context_menu.tk_popup(event.x_root, event.y_root)

    def _popup_folder_context_at_event(self, event, fname):
        if fname in {"General", "Complete"}:
            messagebox.showinfo("Protected Folder", "This folder can not be edited.")
            return
        self.selected_folder = fname
        self._context_target_folder = fname
        apply_menu_theme(self.folder_context_menu, self.theme)
        self.folder_context_menu.tk_popup(event.x_root, event.y_root)

    def _on_right_click(self, event):
        self._sync_folder_states()
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        self.tree.selection_set(row_id)

        if row_id.startswith("task::"):
            task_id = int(row_id.split("task::", 1)[1])
            self._popup_task_context_at_event(event, task_id)
            return "break"

        if row_id.startswith("folder::"):
            fname = row_id.split("folder::", 1)[1]
            if fname in {"General", "Complete"}:
                messagebox.showinfo("Protected Folder", "This folder can not be edited.")
                return "break"
            self._popup_folder_context_at_event(event, fname)
            return "break"

    def _context_toggle_complete(self):
        tid = self._get_selected_task_id()
        if tid is not None:
            self.toggle_task_completed(tid)

    def _context_delete_task(self):
        tid = self._get_selected_task_id()
        if tid is not None:
            self.cursor.execute("SELECT description FROM tasks WHERE id = ?", (tid,))
            row = self.cursor.fetchone()
            desc = row[0] if row else ""
            self._delete_task_by_id(tid, desc)

    def _context_rename_folder(self):
        fname = getattr(self, "_context_target_folder", None)
        if fname and fname not in {"General", "Complete"}:
            self.rename_folder(preselected_folder=fname)

    def _context_delete_folder(self):
        fname = getattr(self, "_context_target_folder", None)
        if fname and fname not in {"General", "Complete"}:
            self.delete_folder(preselected_folder=fname)

    def _move_task_to_folder_direct(self, task_id, dest_folder):
        try:
            if dest_folder == "Complete":
                self.cursor.execute("UPDATE tasks SET folder = ?, completed = 1, progress = 100 WHERE id = ?", (dest_folder, task_id))
            else:
                self.cursor.execute("SELECT completed FROM tasks WHERE id = ?", (task_id,))
                cur = self.cursor.fetchone()
                if cur and cur[0] == 1:
                    self.cursor.execute("UPDATE tasks SET folder = ?, completed = 0 WHERE id = ?", (dest_folder, task_id))
                else:
                    self.cursor.execute("UPDATE tasks SET folder = ? WHERE id = ?", (dest_folder, task_id))
            self.conn.commit()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to move task:\n{e}")

    def toggle_task_completed(self, task_id):
        try:
            self.cursor.execute("SELECT completed, progress, folder FROM tasks WHERE id = ?", (task_id,))
            row = self.cursor.fetchone()
            if not row:
                return
            new_done = 0 if row[0] == 1 else 1
            new_prog = 100 if new_done == 1 else row[1]
            cur_folder = row[2] or "General"
            new_folder = "Complete" if new_done == 1 else ("General" if cur_folder == "Complete" else cur_folder)
            self.cursor.execute(
                "UPDATE tasks SET completed = ?, progress = ?, folder = ? WHERE id = ?",
                (new_done, new_prog, new_folder, task_id),
            )
            self.conn.commit()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to update task status:\n{e}")

    def _on_double_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        if row_id.startswith("folder::"):
            if self.tree.identify_element(event.x, event.y) == "indicator":
                return
            fname = row_id.split("folder::", 1)[1]
            self.root.after_idle(lambda fn=fname: self.new_task(preselected_folder=fn))
            return "break"
        if row_id.startswith("task::"):
            tid = int(row_id.split("task::", 1)[1])
            self.tree.selection_set(row_id)
            if not self._is_status_column(event):
                self.root.after_idle(lambda t=tid: self.edit_task(task_id=t))
            return "break"

    def _on_drag_start(self, event):
        self._sync_folder_states()
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            self.dragged_iid = None
            return
        self.tree.selection_set(row_id)
        if row_id.startswith("task::"):
            tid = int(row_id.split("task::", 1)[1])
            self.selected_task_id = tid
            if self._is_status_column(event):
                self.toggle_task_completed(tid)
                self.dragged_iid = None
                return "break"
            self.dragged_iid = row_id
        else:
            self.dragged_iid = None

    def _on_drag_motion(self, event):
        if not self.dragged_iid:
            return
        target = self.tree.identify_row(event.y)
        if not target or target == self.dragged_iid:
            return
        if target.startswith("folder::"):
            self.tree.item(target, open=True)
            fname = target.split("folder::", 1)[1]
            self.folder_open_state[fname] = True
            self.db.upsert_folder_state(fname, True)
            self.tree.move(self.dragged_iid, target, 0)
        elif target.startswith("task::"):
            parent = self.tree.parent(target)
            if parent:
                self.tree.move(self.dragged_iid, parent, self.tree.index(target))

    def _on_drag_release(self, _event):
        if not self.dragged_iid:
            return
        try:
            task_id = int(self.dragged_iid.split("task::", 1)[1])
            parent_iid = self.tree.parent(self.dragged_iid)
            new_folder = parent_iid.split("folder::", 1)[1] if parent_iid.startswith("folder::") else "General"

            if new_folder == "Complete":
                self.cursor.execute(
                    "UPDATE tasks SET folder = ?, completed = 1, progress = 100 WHERE id = ?",
                    (new_folder, task_id),
                )
            else:
                self.cursor.execute("SELECT completed FROM tasks WHERE id = ?", (task_id,))
                cur = self.cursor.fetchone()
                if cur and cur[0] == 1:
                    self.cursor.execute("UPDATE tasks SET folder = ?, completed = 0 WHERE id = ?", (new_folder, task_id))
                else:
                    self.cursor.execute("UPDATE tasks SET folder = ? WHERE id = ?", (new_folder, task_id))

            order_updates = [
                (order_num, int(t_iid.split("task::", 1)[1]))
                for order_num, (f_iid, t_iid) in enumerate(
                    ((f, t) for f in self.tree.get_children("") for t in self.tree.get_children(f) if t.startswith("task::")),
                    start=1,
                )
            ]
            if order_updates:
                self.cursor.executemany("UPDATE tasks SET sort_order = ? WHERE id = ?", order_updates)

            self.conn.commit()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to reorder task:\n{e}")
        finally:
            self.dragged_iid = None

    def open_print_dialog(self):
        self.print_controller.open_print_dialog()

    def _apply_preferences(self, new_prefs):
        self.db.save_preferences(new_prefs)
        self.preferences = dict(new_prefs)
        self._reload_after_db_change()

    def _change_database_location(self, new_db_path, parent_win=None):
        target = parent_win or self.root
        abs_new = os.path.abspath(new_db_path)
        abs_old = os.path.abspath(self.db.db_path)
        if abs_new == abs_old:
            return abs_old
        try:
            os.makedirs(os.path.dirname(abs_new), exist_ok=True)
            should_copy = os.path.exists(abs_old) and not os.path.exists(abs_new)
            if os.path.exists(abs_old) and os.path.exists(abs_new):
                should_copy = messagebox.askyesno(
                    "Database Exists at Destination",
                    f"A database already exists at:\n{abs_new}\n\nOverwrite it with your current database?",
                    parent=target,
                )
            if self.conn:
                self._sync_folder_states(commit=False)
                self._checkpoint_wal_if_possible()
                if should_copy:
                    self._backup_sqlite_conn(abs_new)
                self.db.close()
            elif should_copy and os.path.exists(abs_old):
                shutil.copy2(abs_old, abs_new)

            save_local_config(db_path=abs_new)
            self._open_database(abs_new, reset_search=True)
            StatusDialog(target, "Database Location", "Database location updated.", f"Active database:\n{abs_new}", False)
            return abs_new
        except Exception as e:
            if not self.conn:
                try:
                    self.db.connect()
                except Exception:
                    pass
            StatusDialog(target, "Database Location", "Could not change database location.", f"Target: {abs_new}\nReason: {e}", True)
            return None

    def open_preferences(self):
        self._sync_folder_states()
        PreferencesDialog(
            self.root,
            folders=self.folders,
            current_prefs=self.preferences,
            current_db_path=self.db.db_path,
            on_backup_db=self.backup_database,
            on_import_db=self.import_database,
            on_change_db_path=self._change_database_location,
            on_change_prefs=self._apply_preferences,
        )

    def change_folder_view(self):
        options = ["All"] + self.folders
        win = tk.Toplevel(self.root)
        win.title("Change Folder")
        win.resizable(False, False)

        frame = ttk.Frame(win, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Change Folder View", font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 6))
        choice_var = tk.StringVar(value=self.active_folder if self.active_folder in options else "All")
        ttk.Combobox(frame, textvariable=choice_var, values=options, state="readonly", font=DIALOG_FONT, width=28).pack(fill=tk.X, pady=(0, 12))

        def apply():
            self.active_folder = choice_var.get()
            win.destroy()
            self._refresh_tasks_and_ui()

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="Apply", command=apply, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy, width=9).pack(side=tk.LEFT)
        win.bind("<Return>", lambda _e: apply())
        win.bind("<Escape>", lambda _e: win.destroy())
        make_modal(win, self.root)
        win.wait_window()

    def create_folder(self):
        dlg = FolderEditorDialog(self.root, self.folders, lambda _f: get_default_icon_for_folder(None), mode="create")
        if not dlg.result:
            return
        name, icon = dlg.result
        try:
            self.db.ensure_folder(name, icon)
            self._refresh_folders_and_icons()
            self.folder_open_state.setdefault(name, True)
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to create folder:\n{e}")

    def rename_folder(self, preselected_folder=None):
        chosen_pre = preselected_folder or self._get_selected_folder_name()
        if chosen_pre in {"General", "Complete"}:
            messagebox.showinfo("Protected Folder", "This folder can not be edited.")
            return
        editable = [f for f in self.folders if f not in {"General", "Complete"}]
        if not editable:
            messagebox.showinfo("Info", "No custom folders available to edit.")
            return

        dlg = FolderEditorDialog(
            self.root,
            editable,
            lambda f: self.folder_icons.get(f) or get_default_icon_for_folder(f),
            chosen_pre,
        )
        if not dlg.result:
            return
        old_name, new_name, chosen_icon = dlg.result
        prev_open = self.folder_open_state.pop(old_name, True)
        self.folder_icons.pop(old_name, None)

        try:
            if new_name == old_name:
                self.folder_icons[old_name] = self.db.set_folder_icon(old_name, chosen_icon)
                target_open = prev_open
            elif new_name in self.folders:
                self.cursor.execute("UPDATE tasks SET folder = ? WHERE folder = ?", (new_name, old_name))
                for tbl, col in (("folders", "name"), ("folder_states", "folder_name"), ("folder_icons", "folder_name")):
                    self.cursor.execute(f"DELETE FROM {tbl} WHERE {col} = ?", (old_name,))
                self.folder_icons[new_name] = self.db.set_folder_icon(new_name, chosen_icon)
                target_open = self.folder_open_state.get(new_name, prev_open)
            else:
                self.cursor.execute("UPDATE folders SET name = ? WHERE name = ?", (new_name, old_name))
                self.cursor.execute("UPDATE tasks SET folder = ? WHERE folder = ?", (new_name, old_name))
                for tbl in ("folder_states", "folder_icons"):
                    self.cursor.execute(f"DELETE FROM {tbl} WHERE folder_name = ?", (old_name,))
                self.db.upsert_folder_state(new_name, prev_open)
                self.folder_icons[new_name] = self.db.set_folder_icon(new_name, chosen_icon)
                target_open = prev_open

            self.conn.commit()
            self.folder_open_state[new_name] = target_open
            if self.active_folder == old_name:
                self.active_folder = new_name
            self.folders = self.db.load_folders()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to rename folder:\n{e}")

    def delete_folder(self, preselected_folder=None):
        chosen_pre = preselected_folder or self._get_selected_folder_name()
        if chosen_pre in {"General", "Complete"}:
            messagebox.showinfo("Protected Folder", "This folder can not be edited.")
            return
        custom = [f for f in self.folders if f not in {"General", "Complete"}]
        if not custom:
            messagebox.showinfo("Info", "No custom folders available to delete.")
            return

        target = chosen_pre if chosen_pre in custom else custom[0]
        if not messagebox.askyesno("Delete Folder", f"Delete folder '{target}'? Tasks move to 'General'."):
            return

        try:
            self.cursor.execute("UPDATE tasks SET folder = 'General' WHERE folder = ?", (target,))
            for tbl, col in (("folders", "name"), ("folder_states", "folder_name"), ("folder_icons", "folder_name")):
                self.cursor.execute(f"DELETE FROM {tbl} WHERE {col} = ?", (target,))
            self.conn.commit()
            self.folder_open_state.pop(target, None)
            self.folder_icons.pop(target, None)
            if self.active_folder == target:
                self.active_folder = "All"
            self.folders = self.db.load_folders()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to delete folder:\n{e}")

    def move_selected_task_to_folder(self):
        task_id = self._get_selected_task_id()
        if task_id is None:
            messagebox.showwarning("No Selection", "Please select a task to move.")
            return

        win = tk.Toplevel(self.root)
        win.title("Move to Folder")
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Choose destination folder:", font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 6))
        choice_var = tk.StringVar(value=self.folders[0])
        ttk.Combobox(frame, textvariable=choice_var, values=self.folders, state="readonly", font=DIALOG_FONT, width=28).pack(fill=tk.X, pady=(0, 12))

        def apply():
            dest = choice_var.get()
            win.destroy()
            self._move_task_to_folder_direct(task_id, dest)

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="Move", command=apply, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy, width=9).pack(side=tk.LEFT)
        make_modal(win, self.root)
        win.wait_window()

    def _open_task_dialog(self, **kwargs):
        try:
            return TaskDialog(on_temp_file=self._register_temp_file, **kwargs)
        except TypeError:
            return TaskDialog(**kwargs)

    def _ensure_folder_with_icon(self, name, icon=None):
        result = self.db.ensure_folder(name, icon or get_default_icon_for_folder(name))
        self.folder_icons = self.db.load_folder_icons()
        return result

    def new_task(self, preselected_folder=None):
        default_folder = preselected_folder or (self.active_folder if self.active_folder != "All" else "General")
        dlg = self._open_task_dialog(
            parent=self.root,
            title="New Task",
            folders=self.folders,
            default_folder=default_folder,
            on_add_folder=self._ensure_folder_with_icon,
        )
        if not dlg.result:
            return
        try:
            done_flag = dlg.result["completed"]
            fname = "Complete" if done_flag == 1 else self.db.ensure_folder(dlg.result["folder"])
            self.cursor.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM tasks")
            order_row = self.cursor.fetchone()
            next_order = order_row[0] if order_row else 1
            self.cursor.execute(
                """
                INSERT INTO tasks (description, progress, priority, due_date, completed, folder, sort_order, more_info)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dlg.result["description"],
                    dlg.result["progress"],
                    dlg.result["priority"],
                    dlg.result["due_date"],
                    done_flag,
                    fname,
                    next_order,
                    dlg.result["more_info"],
                ),
            )
            self.selected_task_id = self.cursor.lastrowid
            self.db.save_attachments(self.selected_task_id, dlg.result.get("attachments"))
            self.conn.commit()
            self._refresh_folders_and_icons()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to create task:\n{e}")

    def edit_task(self, task_id=None):
        tid = task_id if task_id is not None else self._get_selected_task_id()
        if tid is None:
            messagebox.showwarning("No Selection", "Please select a task to edit")
            return
        self.cursor.execute(
            "SELECT description, progress, priority, due_date, folder, completed, more_info FROM tasks WHERE id = ?",
            (tid,),
        )
        row = self.cursor.fetchone()
        if not row:
            messagebox.showerror("Error", "Could not locate task in database.")
            return

        initial = {
            "description": row[0],
            "progress": row[1],
            "priority": row[2],
            "due_date": row[3],
            "folder": row[4] or "General",
            "completed": row[5],
            "more_info": row[6] or "",
        }
        dlg = self._open_task_dialog(
            parent=self.root,
            title="Edit Task",
            folders=self.folders,
            initial_data=initial,
            on_add_folder=self._ensure_folder_with_icon,
            initial_attachments=self.db.load_attachments(tid),
        )
        if not dlg.result:
            return
        try:
            done_flag = dlg.result["completed"]
            fname = "Complete" if done_flag == 1 else self.db.ensure_folder(dlg.result["folder"])
            self.cursor.execute(
                """
                UPDATE tasks
                SET description = ?, progress = ?, priority = ?, due_date = ?, folder = ?, completed = ?, more_info = ?
                WHERE id = ?
                """,
                (
                    dlg.result["description"],
                    dlg.result["progress"],
                    dlg.result["priority"],
                    dlg.result["due_date"],
                    fname,
                    done_flag,
                    dlg.result["more_info"],
                    tid,
                ),
            )
            self.db.save_attachments(tid, dlg.result.get("attachments"))
            self.conn.commit()
            self._refresh_folders_and_icons()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Edit Error", f"Failed to edit task:\n{e}")

    def _delete_task_by_id(self, task_id, desc):
        if not messagebox.askyesno("Confirm Delete", f"Are you sure you want to delete task:\n'{desc}'?"):
            return
        try:
            self.cursor.execute("DELETE FROM task_attachments WHERE task_id = ?", (task_id,))
            self.cursor.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            self.conn.commit()
            if self.selected_task_id == task_id:
                self.selected_task_id = None
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to delete task:\n{e}")

    def delete_selected(self):
        tid = self._get_selected_task_id()
        if tid is not None:
            self.cursor.execute("SELECT description FROM tasks WHERE id = ?", (tid,))
            row = self.cursor.fetchone()
            self._delete_task_by_id(tid, row[0] if row else "")
            return
        fname = self._get_selected_folder_name()
        if fname:
            self.delete_folder(preselected_folder=fname)
            return
        messagebox.showwarning("No Selection", "Please select a task or folder to delete")

    def search_tasks(self):
        win = tk.Toplevel(self.root)
        win.title("Search Tasks")
        win.resizable(False, False)
        result = {"value": None}

        frame = ttk.Frame(win, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Enter search term:", font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 6))
        var = tk.StringVar(value=self.active_search or "")
        entry = ttk.Entry(frame, textvariable=var, font=DIALOG_FONT, width=42)
        entry.pack(fill=tk.X, pady=(0, 12))
        entry.focus_set()

        def submit():
            result["value"] = var.get()
            win.destroy()

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="OK", command=submit, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy, width=9).pack(side=tk.LEFT)
        win.bind("<Return>", lambda _e: submit())
        win.bind("<Escape>", lambda _e: win.destroy())
        make_modal(win, self.root)
        win.wait_window()

        if result["value"] is None:
            return
        self.active_search = result["value"].strip() or None
        self._refresh_tasks_and_ui()

    def reset_view(self):
        self.active_folder = "All"
        self.active_search = None
        self.session_sort_by = None
        self._refresh_tasks_and_ui()

    def _set_session_sort(self, sort_key):
        self.session_sort_by = sort_key
        self._refresh_tasks_and_ui()

    def show_help(self, initial_topic="About The Todoist"):
        HelpDialog(self.root, initial_topic=initial_topic)

    def show_about(self):
        db_path = self.db.db_path
        size_kb = round(os.path.getsize(db_path) / 1024, 2) if os.path.exists(db_path) else 0.0
        self.cursor.execute("SELECT COUNT(*) FROM tasks")
        count_row = self.cursor.fetchone()
        total = count_row[0] if count_row else 0
        AboutDialog(self.root, db_path, size_kb, total, icon_path=find_app_icon())

    def backup_database(self, parent_win=None):
        target = parent_win or self.root
        default_name = f"todo_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        out_path = filedialog.asksaveasfilename(
            parent=target,
            initialdir=get_documents_dir(),
            initialfile=default_name,
            defaultextension=".db",
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Backup Database",
        )
        if not out_path:
            return
        try:
            self._checkpoint_wal_if_possible()
            self._backup_sqlite_conn(out_path)
            StatusDialog(target, "Backup Database", "Database has been backed up correctly.", f"Backed up to: {os.path.abspath(out_path)}", False)
        except Exception as e:
            StatusDialog(target, "Backup Database", "Database has NOT been backed up correctly.", f"Target: {out_path}\nReason: {e}", True)

    def import_database(self, parent_win=None):
        target = parent_win or self.root
        src_path = filedialog.askopenfilename(
            parent=target,
            initialdir=get_documents_dir(),
            filetypes=[("SQLite Database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")],
            title="Import Database",
        )
        if not src_path:
            return
        abs_src, abs_dst = os.path.abspath(src_path), self.db.db_path
        if abs_src == abs_dst:
            StatusDialog(target, "Import Database", "Database has NOT been imported.", "Source is already the active database.", True)
            return
        try:
            with sqlite3.connect(abs_src) as test_conn:
                if not test_conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
                    StatusDialog(target, "Import Database", "Database has NOT been imported correctly.", "Missing 'tasks' table.", True)
                    return
            if not messagebox.askyesno(
                "Import Database",
                "Importing replaces your current tasks and folders (a .bak copy is saved first). Continue?",
                parent=target,
            ):
                return
            self._checkpoint_wal_if_possible()
            self.db.close()
            if os.path.exists(abs_dst):
                shutil.copy2(abs_dst, f"{abs_dst}.bak")
            shutil.copy2(abs_src, abs_dst)
            self._open_database(abs_dst, reset_search=True)
            self.cursor.execute("SELECT COUNT(*) FROM tasks")
            imported_row = self.cursor.fetchone()
            imported_total = imported_row[0] if imported_row else 0
            StatusDialog(target, "Import Database", "Database has been imported correctly.", f"Tasks imported: {imported_total}\nFrom: {abs_src}", False)
        except Exception as e:
            if not self.conn:
                self.db.connect()
            StatusDialog(target, "Import Database", "Database has NOT been imported correctly.", f"Reason: {e}", True)

    def export_to_csv(self):
        scope_dlg = ScopeSelectionDialog(
            self.root,
            title="Export to CSV",
            heading="Export Tasks to CSV",
            all_label="Export Everything",
            folder_label="Export Selected Folder:",
            folders=self.folders,
            action_buttons=[
                ("Continue", 10, lambda dlg: setattr(dlg, "selected_scope", dlg.get_scope()) or (dlg.destroy() if dlg.selected_scope else None), tk.LEFT),
                ("Cancel", 10, lambda dlg: dlg.destroy(), tk.LEFT),
            ],
        )
        scope = scope_dlg.selected_scope
        if not scope:
            return

        suffix = "all_tasks" if scope == "All" else scope.lower().replace(" ", "_")
        out_path = filedialog.asksaveasfilename(
            initialdir=get_documents_dir(),
            initialfile=f"tasks_{suffix}.csv",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            title="Save Tasks as CSV",
        )
        if not out_path:
            return
        abs_path = os.path.abspath(out_path)
        try:
            sql = "SELECT description, progress, priority, due_date, completed, folder, sort_order, more_info FROM tasks"
            if scope == "All":
                self.cursor.execute(f"{sql} ORDER BY sort_order ASC, id ASC")
            else:
                self.cursor.execute(f"{sql} WHERE folder = ? ORDER BY sort_order ASC, id ASC", (scope,))
            rows = self.cursor.fetchall()

            fieldnames = ["description", "progress", "priority", "due_date", "completed", "folder", "sort_order", "more_info"]
            with open(abs_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                for r in rows:
                    try:
                        due_out = normalize_date_str(r[3])
                    except ValueError:
                        due_out = r[3]
                    writer.writerow(dict(zip(fieldnames, (r[0], r[1], r[2], due_out, r[4], r[5], r[6], r[7] or ""))))

            StatusDialog(self.root, "Export CSV", "CSV has been exported correctly.", f"Tasks exported: {len(rows)}\nFile: {abs_path}", False)
        except Exception as e:
            StatusDialog(self.root, "Export CSV", "CSV has NOT been exported correctly.", f"Target: {abs_path}\nReason: {e}", True)

    def import_from_csv(self):
        in_path = filedialog.askopenfilename(
            initialdir=get_documents_dir(),
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            title="Select CSV File",
        )
        if not in_path:
            return
        abs_path = os.path.abspath(in_path)
        try:
            with open(abs_path, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    raise ValueError("CSV file has no header row.")
                rows = list(reader)

            self.cursor.execute("SELECT COALESCE(MAX(sort_order), 0) FROM tasks")
            max_order_row = self.cursor.fetchone()
            base_sort_order = int(max_order_row[0] or 0) if max_order_row else 0

            prepared, folders_to_create, seen_folders = [], [], set()
            valid_priorities = {"low": "Low", "medium": "Medium", "high": "High"}

            for idx, row in enumerate(rows, start=1):
                desc = (row.get("description") or "").strip()
                if not desc or len(desc) > MAX_DESCRIPTION_LEN:
                    raise ValueError(f"Row {idx} description is empty or exceeds {MAX_DESCRIPTION_LEN} chars.")
                more_info = row.get("more_info") or ""
                if len(more_info) > MAX_MORE_INFO_LEN:
                    raise ValueError(f"Row {idx} more_info exceeds {MAX_MORE_INFO_LEN} chars.")
                raw_folder = (row.get("folder") or "General").strip() or "General"
                if len(raw_folder) > MAX_FOLDER_NAME_LEN:
                    raise ValueError(f"Row {idx} folder exceeds {MAX_FOLDER_NAME_LEN} chars.")
                if raw_folder.lower() in ("general", "complete"):
                    raw_folder = raw_folder.capitalize()
                else:
                    validated, err = validate_folder_name(raw_folder)
                    if err:
                        raise ValueError(f"Row {idx} folder '{raw_folder}' is invalid: {err}")
                    raw_folder = validated

                raw_completed = (row.get("completed") or "0").strip()
                if raw_completed not in ("0", "1"):
                    raise ValueError(f"Row {idx} completed must be 0 or 1.")
                done_val = int(raw_completed)

                try:
                    progress_val = int((row.get("progress") or "0").strip())
                except ValueError as exc:
                    raise ValueError(f"Row {idx} progress must be an integer between 0 and 100.") from exc
                if not (0 <= progress_val <= 100):
                    raise ValueError(f"Row {idx} progress must be between 0 and 100.")

                priority_val = valid_priorities.get((row.get("priority") or "Medium").strip().lower())
                if not priority_val:
                    raise ValueError(f"Row {idx} priority must be Low, Medium, or High.")

                raw_due = (row.get("due_date") or "").strip()
                if not raw_due:
                    raise ValueError(f"Row {idx} due_date is required.")
                due_val = normalize_date_str(raw_due)

                fname = "Complete" if done_val == 1 else raw_folder
                if fname not in {"General", "Complete"} and fname not in seen_folders:
                    seen_folders.add(fname)
                    folders_to_create.append(fname)

                raw_sort = (row.get("sort_order") or "").strip()
                if raw_sort:
                    try:
                        sort_val = int(raw_sort)
                    except ValueError as exc:
                        raise ValueError(f"Row {idx} sort_order must be an integer.") from exc
                else:
                    sort_val = base_sort_order + idx

                prepared.append((desc, progress_val, priority_val, due_val, done_val, fname, sort_val, more_info))

            for fname in folders_to_create:
                icon = get_default_icon_for_folder(fname)
                self.cursor.execute("INSERT OR IGNORE INTO folders (name) VALUES (?)", (fname,))
                self.cursor.execute("INSERT OR IGNORE INTO folder_states (folder_name, is_open) VALUES (?, 1)", (fname,))
                self.cursor.execute("INSERT OR IGNORE INTO folder_icons (folder_name, icon) VALUES (?, ?)", (fname, icon))

            self.cursor.executemany(
                """
                INSERT INTO tasks (description, progress, priority, due_date, completed, folder, sort_order, more_info)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                prepared,
            )
            self.conn.commit()
            self._reload_after_db_change()
            StatusDialog(self.root, "Import CSV", "CSV has been imported correctly.", f"Tasks added: {len(prepared)}\nFile: {abs_path}", False)
        except Exception as e:
            self._safe_rollback()
            StatusDialog(self.root, "Import CSV", "CSV has NOT been imported correctly.", f"Source: {abs_path}\nReason: {e}", True)

    def clear_completed_tasks(self):
        if not messagebox.askyesno("Confirm Delete", "Are you sure you want to delete all completed tasks?"):
            return
        try:
            self.cursor.execute("DELETE FROM task_attachments WHERE task_id IN (SELECT id FROM tasks WHERE completed = 1)")
            self.cursor.execute("DELETE FROM tasks WHERE completed = 1")
            self.conn.commit()
            self._refresh_tasks_and_ui()
        except Exception as e:
            self._safe_rollback()
            messagebox.showerror("Database Error", f"Failed to delete completed tasks:\n{e}")

    def _cleanup_temp_files(self):
        for path in getattr(self, "temp_files", []):
            try:
                if path and os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
        self.temp_files = []

    def _close_app(self):
        try:
            if self.root and self.root.winfo_exists():
                try:
                    save_local_config(window_geometry=self.root.geometry())
                except Exception:
                    pass
            self._cleanup_temp_files()
            if hasattr(self, "db") and self.db:
                try:
                    self.db.cleanup_and_close()
                except Exception:
                    self.db.close()
            if self.root and self.root.winfo_exists():
                self.root.destroy()
        except Exception as e:
            messagebox.showerror("Application Error", f"Failed to close application:\n{e}")

    def check_for_due_tasks(self):
        if not self.preferences.get("show_startup_alert", True):
            return
        try:
            today = datetime.now().date()
            future = today + timedelta(days=7)
            self.cursor.execute("SELECT due_date, folder FROM tasks WHERE completed = 0")
            due_soon, overdue = {}, {}

            for due_str, folder in self.cursor.fetchall():
                fname = folder or "General"
                try:
                    dt = parse_display_or_iso_date(due_str)
                except ValueError:
                    continue
                if dt < today:
                    overdue[fname] = overdue.get(fname, 0) + 1
                elif today <= dt < future:
                    due_soon[fname] = due_soon.get(fname, 0) + 1

            if not due_soon and not overdue:
                return

            ordered = list(self.folders)
            for fn in list(due_soon) + list(overdue):
                if fn not in ordered:
                    ordered.append(fn)

            StartupAttentionDialog(
                self.root,
                [(fn, due_soon[fn]) for fn in ordered if fn in due_soon],
                [(fn, overdue[fn]) for fn in ordered if fn in overdue],
            )
        except Exception as e:
            messagebox.showerror("Reminder Error", f"Failed to check upcoming tasks:\n{e}")


if __name__ == "__main__":
    flatpak_id = (os.environ.get("FLATPAK_ID") or "").strip()
    tk_kwargs = {"className": flatpak_id} if flatpak_id else {}
    root = tk.Tk(**tk_kwargs)
    try:
        root.tk.call("tk", "scaling", detect_tk_scaling(root))
    except tk.TclError:
        pass
    root.option_add("*Dialog.msg.font", DIALOG_FONT)
    install_messagebox_font_overrides()

    try:
        app = TodoManagerApp(root)
    except Exception as e:
        tb_text = traceback.format_exc()
        traceback.print_exc()
        show_sized_message(
            None,
            "Startup Error",
            f"Failed to start application:\n{e}\n\n{tb_text}",
            kind="error",
        )
        sys.exit(1)

    if not root.winfo_exists():
        sys.exit(1)

    atexit.register(app._cleanup_temp_files)

    def on_close():
        if messagebox.askokcancel("Quit", "Are you sure you want to quit?"):
            app._close_app()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(50, app.check_for_due_tasks)
    try:
        root.mainloop()
    finally:
        app._cleanup_temp_files()