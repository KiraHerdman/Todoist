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
import os
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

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
    SMALL_FONT,
    VALID_VIEW_MODES,
    VIEW_TREE,
    apply_note_markdown_tags,
    check_program_for_file,
    configure_note_markdown_tags,
    format_file_size,
    get_data_dir,
    get_default_db_path,
    get_default_icon_for_folder,
    get_documents_dir,
    is_flatpak,
    is_linux_mint_cinnamon,
    make_modal,
    normalize_date_str,
    open_file_with_system_program,
    validate_folder_name,
)
from theme import LIGHT_THEME, get_theme_palette


class KanbanBoardView(ttk.Frame):
    # High-speed folder-grouped Kanban board using Canvas-drawn cards.
    COL_WIDTH = 310
    CARD_PAD_X = 6
    CARD_GAP_Y = 6

    def __init__(self, parent, theme, callbacks):
        super().__init__(parent)
        self.theme = theme
        self.callbacks = callbacks
        self.selected_task_id = None
        self.selected_folder = None
        self._drag_task_id = None
        self._drag_source_folder = None
        self._column_frames = {}
        self._column_canvases = {}
        self._card_rects = {}
        self._last_render_key = None

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            self,
            background=theme["board_bg"],
            highlightthickness=0,
        )
        h_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=h_scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        h_scroll.grid(row=1, column=0, sticky="ew")

        self.board_inner = tk.Frame(self.canvas, background=theme["board_bg"])
        self._canvas_win = self.canvas.create_window((0, 0), window=self.board_inner, anchor="nw")
        self.board_inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    def _on_inner_configure(self, _event=None):
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)

    def _on_canvas_configure(self, event):
        target_h = max(200, event.height)
        self.canvas.itemconfigure(self._canvas_win, height=target_h)
        col_h = max(200, target_h - 16)
        for col in self._column_frames.values():
            try:
                col.configure(height=col_h)
            except tk.TclError:
                pass

    def update_selection_visuals(self, selected_task_id=None, selected_folder=None):
        # Fast O(1) selection highlight without rebuilding columns or cards.
        self.selected_task_id = selected_task_id
        self.selected_folder = selected_folder

        for fname, col in self._column_frames.items():
            is_sel_col = (fname == selected_folder and selected_task_id is None)
            try:
                col.configure(
                    highlightthickness=2 if is_sel_col else 1,
                    highlightbackground=self.theme["select_bg"] if is_sel_col else self.theme["border"],
                )
            except tk.TclError:
                pass

        for tid, (col_canvas, rect_id) in list(self._card_rects.items()):
            is_sel = (tid == selected_task_id)
            try:
                col_canvas.itemconfigure(
                    rect_id,
                    fill=self.theme["card_selected_bg"] if is_sel else self.theme["card_bg"],
                    outline=self.theme["select_bg"] if is_sel else self.theme["border"],
                    width=2 if is_sel else 1,
                )
            except tk.TclError:
                pass

    def render(self, folders, folder_icons, tasks, attachment_counts, classify_due_fn, selected_task_id=None, selected_folder=None):
        render_key = (
            tuple(folders),
            tuple((f, folder_icons.get(f)) for f in folders),
            tuple(tasks),
            tuple(sorted(attachment_counts.items())),
        )
        if render_key == self._last_render_key and self._column_frames:
            self.update_selection_visuals(selected_task_id, selected_folder)
            return
        self._last_render_key = render_key

        self.selected_task_id = selected_task_id
        self.selected_folder = selected_folder
        self._column_frames.clear()
        self._column_canvases.clear()
        self._card_rects.clear()

        for child in self.board_inner.winfo_children():
            child.destroy()

        grouped = {f: [] for f in folders}
        ordered_folders = list(folders)
        for task in tasks:
            fname = task[6] or "General"
            if fname not in grouped:
                grouped[fname] = []
                ordered_folders.append(fname)
            grouped[fname].append(task)

        self.canvas.update_idletasks()
        canvas_h = self.canvas.winfo_height()
        col_h = max(360, canvas_h - 16) if canvas_h > 1 else 480

        for col_idx, fname in enumerate(ordered_folders):
            ftasks = grouped.get(fname, [])
            icon = folder_icons.get(fname) or get_default_icon_for_folder(fname)
            is_selected_col = (fname == self.selected_folder and self.selected_task_id is None)

            col = tk.Frame(
                self.board_inner,
                background=self.theme["column_bg"],
                highlightthickness=2 if is_selected_col else 1,
                highlightbackground=self.theme["select_bg"] if is_selected_col else self.theme["border"],
                width=self.COL_WIDTH,
                height=col_h,
            )
            col.grid(row=0, column=col_idx, sticky="ns", padx=(0 if col_idx == 0 else 8, 0), pady=8)
            col.grid_propagate(False)
            col.columnconfigure(0, weight=1)
            col.rowconfigure(1, weight=1)
            self._column_frames[fname] = col

            header = tk.Frame(col, background=self.theme["column_bg"], padx=10, pady=8)
            header.grid(row=0, column=0, columnspan=2, sticky="ew")
            header.columnconfigure(0, weight=1)

            lbl = tk.Label(
                header,
                text=f"{icon} {fname} ({len(ftasks)})",
                font=DIALOG_BOLD_FONT,
                background=self.theme["column_bg"],
                foreground=self.theme["tree_fg"],
                anchor="w",
            )
            lbl.grid(row=0, column=0, sticky="ew")

            add_btn = ttk.Button(header, text="+", width=3, command=lambda fn=fname: self.callbacks["new_task"](fn))
            add_btn.grid(row=0, column=1, padx=(6, 0))

            for w in (header, lbl):
                w.bind("<Button-1>", lambda _e, fn=fname: self._select_folder(fn))
                w.bind("<Double-1>", lambda _e, fn=fname: self.callbacks["new_task"](fn))
                w.bind("<Button-3>", lambda e, fn=fname: self.callbacks["folder_context"](e, fn))

            col_canvas = tk.Canvas(col, background=self.theme["column_bg"], highlightthickness=0)
            col_scroll = ttk.Scrollbar(col, orient=tk.VERTICAL, command=col_canvas.yview)
            col_canvas.configure(yscrollcommand=col_scroll.set)
            col_canvas.grid(row=1, column=0, sticky="nsew", padx=(4, 0), pady=(0, 6))
            col_scroll.grid(row=1, column=1, sticky="ns", pady=(0, 6))
            self._column_canvases[fname] = col_canvas

            self._draw_column_cards(col_canvas, fname, ftasks, attachment_counts, classify_due_fn)

        self.board_inner.update_idletasks()
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)
        self.canvas.xview_moveto(0)

    def _draw_column_cards(self, col_canvas, fname, ftasks, attachment_counts, classify_due_fn):
        inner_w = self.COL_WIDTH - 28
        y = 4

        if not ftasks:
            empty_id = col_canvas.create_text(
                inner_w // 2,
                22,
                text="Drop tasks here or click +",
                font=SMALL_FONT,
                fill=self.theme["disabled_fg"],
            )
            col_canvas.tag_bind(empty_id, "<Button-1>", lambda _e, fn=fname: self._select_folder(fn))
            col_canvas.tag_bind(empty_id, "<Button-3>", lambda e, fn=fname: self.callbacks["folder_context"](e, fn))
            col_canvas.configure(scrollregion=(0, 0, inner_w, 50))
            return

        for task in ftasks:
            tid = task[0]
            desc = task[1]
            progress = task[2]
            priority = str(task[3]).capitalize()
            try:
                due_str = normalize_date_str(task[4])
            except ValueError:
                due_str = task[4]
            completed_flag = task[5]
            notes_flag = "Notes" if (task[8] or "").strip() else ""
            att_count = int(attachment_counts.get(tid, 0))
            due_tag = classify_due_fn(due_str, completed_flag)
            is_selected = (tid == self.selected_task_id)

            fg_color = (
                self.theme["tree_overdue_fg"]
                if due_tag == "overdue"
                else (self.theme["tree_due_soon_fg"] if due_tag == "due_soon" else self.theme["tree_fg"])
            )

            card_tag = f"card::{tid}"
            status_tag = f"status::{tid}"

            rect_id = col_canvas.create_rectangle(
                self.CARD_PAD_X,
                y,
                inner_w - self.CARD_PAD_X,
                y + 52,
                fill=self.theme["card_selected_bg"] if is_selected else self.theme["card_bg"],
                outline=self.theme["select_bg"] if is_selected else self.theme["border"],
                width=2 if is_selected else 1,
                tags=(card_tag,),
            )

            col_canvas.create_text(
                self.CARD_PAD_X + 10,
                y + 10,
                text="✓" if completed_flag == 1 else "✗",
                font=DIALOG_BOLD_FONT,
                fill=self.theme["success_fg"] if completed_flag == 1 else self.theme["disabled_fg"],
                anchor="nw",
                tags=(card_tag, status_tag),
            )

            desc_id = col_canvas.create_text(
                self.CARD_PAD_X + 28,
                y + 9,
                text=desc,
                font=DIALOG_BOLD_FONT,
                fill=fg_color,
                width=inner_w - 48,
                anchor="nw",
                tags=(card_tag,),
            )
            desc_bbox = col_canvas.bbox(desc_id)
            desc_bottom = desc_bbox[3] if desc_bbox else (y + 26)

            meta_parts = [priority, f"Due: {due_str}", f"{progress}%"]
            if notes_flag:
                meta_parts.append(notes_flag)
            if att_count:
                meta_parts.append(f"Files: {att_count}")

            meta_y = desc_bottom + 5
            col_canvas.create_text(
                self.CARD_PAD_X + 10,
                meta_y,
                text="  •  ".join(meta_parts),
                font=SMALL_FONT,
                fill=self.theme["disabled_fg"],
                anchor="nw",
                tags=(card_tag,),
            )

            card_bottom = meta_y + 20
            col_canvas.coords(rect_id, self.CARD_PAD_X, y, inner_w - self.CARD_PAD_X, card_bottom)
            self._card_rects[tid] = (col_canvas, rect_id)

            col_canvas.tag_bind(status_tag, "<Button-1>", lambda _e, t=tid: self.callbacks["toggle_complete"](t))
            col_canvas.tag_bind(card_tag, "<ButtonPress-1>", lambda e, t=tid, fn=fname: self._on_card_press(e, t, fn))
            col_canvas.tag_bind(card_tag, "<ButtonRelease-1>", lambda e, t=tid, fn=fname: self._on_card_release(e, t, fn))
            col_canvas.tag_bind(card_tag, "<Double-1>", lambda _e, t=tid: self.callbacks["edit_task"](t))
            col_canvas.tag_bind(card_tag, "<Button-3>", lambda e, t=tid: self.callbacks["task_context"](e, t))

            y = card_bottom + self.CARD_GAP_Y

        col_canvas.configure(scrollregion=(0, 0, inner_w, y + 6))
        col_canvas.bind(
            "<MouseWheel>",
            lambda e, c=col_canvas: c.yview_scroll(int(-1 * (e.delta / 120)), "units"),
        )
        col_canvas.bind("<Button-4>", lambda _e, c=col_canvas: c.yview_scroll(-1, "units"))
        col_canvas.bind("<Button-5>", lambda _e, c=col_canvas: c.yview_scroll(1, "units"))

    def _select_folder(self, fname):
        self.callbacks["select_folder"](fname)

    def _on_card_press(self, _event, task_id, folder_name):
        self._drag_task_id = task_id
        self._drag_source_folder = folder_name
        self.callbacks["select_task"](task_id, folder_name)
        self.update_selection_visuals(task_id, folder_name)

    def _on_card_release(self, event, task_id, folder_name):
        dragged = self._drag_task_id
        source_folder = self._drag_source_folder
        self._drag_task_id = None
        self._drag_source_folder = None
        if dragged is None or dragged != task_id:
            return
        target_folder = self._folder_at_root_x(event.x_root)
        if target_folder and target_folder != source_folder:
            self._last_render_key = None
            self.callbacks["move_task"](task_id, target_folder)

    def _folder_at_root_x(self, x_root):
        for fname, col in self._column_frames.items():
            try:
                x0 = col.winfo_rootx()
                x1 = x0 + col.winfo_width()
                if x0 <= x_root <= x1:
                    return fname
            except tk.TclError:
                continue
        return None


class AgendaListView(ttk.Frame):
    # Due-date grouped agenda view with inline status toggle and context menus.
    def __init__(self, parent, theme, callbacks):
        super().__init__(parent)
        self.theme = theme
        self.callbacks = callbacks
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        columns = ("group", "folder", "notes", "attached_files", "progress", "priority", "due_date", "completed")
        self.tree = ttk.Treeview(self, columns=columns, show="tree headings", selectmode="browse")
        v_scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        h_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")

        for col_id, heading, width, minwidth, anchor in (
            ("#0", "Task", 560, 360, tk.W),
            ("group", "Agenda", 130, 110, tk.CENTER),
            ("folder", "Folder", 140, 110, tk.CENTER),
            ("notes", "Notes", 70, 65, tk.CENTER),
            ("attached_files", "Files", 75, 65, tk.CENTER),
            ("progress", "Progress", 85, 75, tk.CENTER),
            ("priority", "Priority", 90, 80, tk.CENTER),
            ("due_date", "Due Date", 110, 100, tk.CENTER),
            ("completed", "Status", 70, 65, tk.CENTER),
        ):
            self.tree.column(col_id, width=width, minwidth=minwidth, anchor=anchor)
            self.tree.heading(col_id, text=heading, anchor=anchor)

        from theme import configure_treeview_tags
        configure_treeview_tags(self.tree, theme)

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<ButtonPress-1>", self._on_press)
        self.tree.bind("<Button-3>", self._on_right_click)

    def render(self, tasks, attachment_counts, classify_due_fn, parse_date_fn, today_date, selected_task_id=None):
        self.tree.delete(*self.tree.get_children())
        groups = {
            "overdue": ("Overdue", []),
            "due_soon": ("Due Within 7 Days", []),
            "normal": ("Upcoming / Later", []),
            "completed": ("Completed", []),
        }
        for task in tasks:
            completed_flag = task[5]
            try:
                due_str = normalize_date_str(task[4])
            except ValueError:
                due_str = task[4]
            if completed_flag == 1:
                groups["completed"][1].append((task, due_str, "normal"))
            else:
                tag = classify_due_fn(due_str, completed_flag)
                groups[tag][1].append((task, due_str, tag))

        for key in ("overdue", "due_soon", "normal", "completed"):
            title, items = groups[key]
            g_iid = f"group::{key}"
            self.tree.insert("", tk.END, iid=g_iid, text=f"{title} ({len(items)})", open=True, tags=("folder_node",))
            for task, due_str, tag in items:
                tid = task[0]
                values = (
                    title,
                    task[6] or "General",
                    "✓" if (task[8] or "").strip() else "✗",
                    str(int(attachment_counts.get(tid, 0))),
                    f"{task[2]}%",
                    str(task[3]).capitalize(),
                    due_str,
                    "✓" if task[5] == 1 else "✗",
                )
                self.tree.insert(g_iid, tk.END, iid=f"task::{tid}", text=task[1], values=values, tags=(tag,))

        if selected_task_id is not None:
            target = f"task::{selected_task_id}"
            if self.tree.exists(target):
                self.tree.selection_set(target)

    def _on_select(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0].startswith("task::"):
            self.callbacks["select_task"](int(sel[0].split("task::", 1)[1]), None)

    def _on_press(self, event):
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#9":
                self.callbacks["toggle_complete"](int(row_id.split("task::", 1)[1]))
                return "break"

    def _on_double_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            self.callbacks["edit_task"](int(row_id.split("task::", 1)[1]))
            return "break"

    def _on_right_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id.startswith("task::"):
            self.tree.selection_set(row_id)
            self.callbacks["task_context"](event, int(row_id.split("task::", 1)[1]))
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
                    win, text=text, font=SMALL_FONT, justify=tk.LEFT, anchor=tk.W,
                    background=theme["tooltip_bg"], foreground=theme["tooltip_fg"],
                    relief=tk.SOLID, borderwidth=1, padx=8, pady=5,
                ).pack()
                self.tip_win = win

    def _on_leave(self, _event=None):
        self._last_index = None
        self.hide()

    def hide(self):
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

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"Welcome to {APP_TITLE_FULL}", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))
        ttk.Label(frame, text="Would you like to select an existing database or start a new database?", font=DIALOG_BOLD_FONT, wraplength=440, justify=tk.LEFT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 10))

        self.mode_var = tk.StringVar(value="new")
        ttk.Radiobutton(frame, text="Start a new database", variable=self.mode_var, value="new").pack(anchor=tk.W, pady=(0, 4))
        ttk.Radiobutton(frame, text="Select an existing database file...", variable=self.mode_var, value="existing").pack(anchor=tk.W, pady=(0, 14))

        ttk.Button(frame, text="Continue", command=self._on_continue, width=11).pack(anchor=tk.E)
        self.bind("<Return>", lambda _e: self._on_continue())
        self.protocol("WM_DELETE_WINDOW", self._on_continue)
        make_modal(self, parent)
        self.wait_window()

    def _on_continue(self):
        self.choice = self.mode_var.get()
        self.destroy()


class StatusDialog(tk.Toplevel):
    # Displays a single-button status or error summary modal.
    def __init__(self, parent, title, heading, body, is_error=False):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        cinnamon = is_linux_mint_cinnamon()
        theme = LIGHT_THEME if cinnamon else get_theme_palette(parent)

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        heading_kwargs = {} if cinnamon else {"bg": theme["dialog_bg"]}
        body_kwargs = {} if cinnamon else {"fg": theme["dialog_fg"], "bg": theme["dialog_bg"]}

        tk.Label(frame, text=heading, font=DIALOG_HEADING_FONT, fg=theme["error_fg"] if is_error else theme["success_fg"], anchor=tk.W, justify=tk.LEFT, **heading_kwargs).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
        tk.Label(frame, text=body, font=DIALOG_FONT, wraplength=480, justify=tk.LEFT, **body_kwargs).pack(anchor=tk.W, pady=(0, 12))
        ttk.Button(frame, text="OK", command=self.destroy, width=10).pack(anchor=tk.E)

        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()


class StartupAttentionDialog(tk.Toplevel):
    # Summarizes tasks due within 7 days or overdue grouped by folder.
    def __init__(self, parent, due_soon_entries, overdue_entries):
        super().__init__(parent)
        self.title("Tasks that need attention")
        self.resizable(False, False)

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Tasks that need attention", font=DIALOG_HEADING_FONT).pack(anchor=tk.W, pady=(0, 8))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))

        for label, entries in (("Due within 7 days:", due_soon_entries), ("Overdue:", overdue_entries)):
            ttk.Label(frame, text=label, font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(4 if label == "Overdue:" else 0, 4))
            if entries:
                for folder_name, count in entries:
                    ttk.Label(frame, text=f"  {folder_name}: {count}", font=DIALOG_FONT, wraplength=540, justify=tk.LEFT).pack(anchor=tk.W, pady=(0, 2))
            else:
                ttk.Label(frame, text="  None", font=DIALOG_FONT).pack(anchor=tk.W, pady=(0, 2))

        ttk.Button(frame, text="OK", command=self.destroy, width=10).pack(anchor=tk.E, pady=(14, 0))
        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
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

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=heading, font=DIALOG_HEADING_FONT).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Choose scope:", font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 6))

        self.mode_var = tk.StringVar(value="all")
        ttk.Radiobutton(frame, text=all_label, variable=self.mode_var, value="all", command=self._sync_combo).pack(anchor=tk.W, pady=3)

        row = ttk.Frame(frame)
        row.pack(anchor=tk.W, pady=(4, 10))
        ttk.Radiobutton(row, text=folder_label, variable=self.mode_var, value="folder", command=self._sync_combo).pack(side=tk.LEFT, padx=(0, 8))
        self.folder_var = tk.StringVar(value=folder_list[0])
        self.folder_combo = ttk.Combobox(row, textvariable=self.folder_var, values=folder_list, state="disabled", font=DIALOG_FONT, width=26)
        self.folder_combo.pack(side=tk.LEFT)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(2, 10))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        for text, width, callback, side in action_buttons:
            ttk.Button(btns, text=text, width=width, command=lambda cb=callback: cb(self)).pack(side=side, padx=(0, 6) if side == tk.LEFT else 0)

        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()

    def _sync_combo(self):
        self.folder_combo.configure(state="readonly" if self.mode_var.get() == "folder" else "disabled")

    def get_scope(self):
        if self.mode_var.get() == "folder":
            chosen = self.folder_var.get().strip()
            if not chosen:
                messagebox.showwarning("No Folder Selected", "Please select a folder.", parent=self)
                return None
            return chosen
        return "All"


class PreferencesDialog(tk.Toplevel):
    # Configures startup behavior, view mode, sorting, backup/import, and database path.
    def __init__(self, parent, folders, current_prefs, current_db_path, on_backup_db, on_import_db, on_change_db_path, on_change_prefs):
        super().__init__(parent)
        self.title("Preferences")
        self.resizable(False, False)
        self.on_backup_db = on_backup_db
        self.on_import_db = on_import_db
        self.on_change_db_path = on_change_db_path
        self.on_change_prefs = on_change_prefs
        self.db_path_var = tk.StringVar(value=os.path.abspath(current_db_path))

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Preferences", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))

        ttk.Label(frame, text="Folder state when program opens:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        self.startup_folders_var = tk.StringVar(value=current_prefs.get("startup_folder_state", "open"))
        state_row = ttk.Frame(frame)
        state_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))
        for label, val in (("Open all folders", "open"), ("Close all folders", "closed"), ("Remember last state", "remember")):
            ttk.Radiobutton(state_row, text=label, variable=self.startup_folders_var, value=val, command=self._apply_live).pack(side=tk.LEFT, padx=(0, 12))

        folder_options = ["All"] + list(folders)
        default_view = current_prefs.get("default_folder_view", "All")
        if default_view not in folder_options:
            default_view = "All"
        view_row = ttk.Frame(frame)
        view_row.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(view_row, text="Default folder view on startup:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 10))
        self.default_view_var = tk.StringVar(value=default_view)
        view_combo = ttk.Combobox(view_row, textvariable=self.default_view_var, values=folder_options, state="readonly", font=DIALOG_FONT, width=26)
        view_combo.pack(side=tk.LEFT)
        view_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_live())

        ttk.Label(frame, text="Default layout view on startup:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        cur_mode = current_prefs.get("default_view_mode", VIEW_TREE)
        self.default_view_mode_var = tk.StringVar(value=cur_mode if cur_mode in VALID_VIEW_MODES else VIEW_TREE)
        mode_row = ttk.Frame(frame)
        mode_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))
        for label, val in (("Tree View", "tree"), ("Kanban Board", "kanban"), ("Agenda View", "agenda")):
            ttk.Radiobutton(mode_row, text=label, variable=self.default_view_mode_var, value=val, command=self._apply_live).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Label(frame, text="Default sort order on startup:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        self.default_sort_var = tk.StringVar(value=current_prefs.get("default_sort_by", "date"))
        sort_row = ttk.Frame(frame)
        sort_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))
        for label, val in (("Sort by Due Date", "date"), ("Sort by Progress", "progress"), ("Sort Manually", "none")):
            ttk.Radiobutton(sort_row, text=label, variable=self.default_sort_var, value=val, command=self._apply_live).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Label(frame, text="Startup reminders:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        self.show_alert_var = tk.BooleanVar(value=bool(current_prefs.get("show_startup_alert", True)))
        ttk.Checkbutton(frame, text="Show alert box for <7 days and overdue tasks when program opens", variable=self.show_alert_var, command=self._apply_live).pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(2, 10))
        ttk.Label(frame, text="Database Backup and Restore:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        db_row = ttk.Frame(frame)
        db_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 12))
        ttk.Button(db_row, text="Backup Database...", command=lambda: self.on_backup_db(parent_win=self), width=18).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(db_row, text="Import Database...", command=lambda: self.on_import_db(parent_win=self), width=18).pack(side=tk.LEFT)

        ttk.Label(frame, text="Database Storage Location (e.g. Nextcloud folder):", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        loc_row = ttk.Frame(frame)
        loc_row.pack(fill=tk.X, padx=(10, 0), pady=(0, 4))
        ttk.Entry(loc_row, textvariable=self.db_path_var, font=DIALOG_FONT, state="readonly", width=48).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(loc_row, text="Choose...", command=self._choose_db_location, width=10).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(loc_row, text="Reset Default", command=lambda: self._apply_db_location(get_default_db_path()), width=12).pack(side=tk.LEFT)

        tip_text = (
            "Tip: In Flatpak, custom sync folders need filesystem permission granted."
            if is_flatpak()
            else "Tip: Close the app before syncing or opening the database on another computer."
        )
        ttk.Label(frame, text=tip_text, font=SMALL_FONT, anchor=tk.W).pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))
        ttk.Button(frame, text="Close", command=self._on_close, width=10).pack(anchor=tk.E)

        self.bind("<Escape>", lambda _e: self._on_close())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        make_modal(self, parent)
        self.wait_window()

    def _choose_db_location(self):
        chosen_dir = filedialog.askdirectory(
            parent=self,
            initialdir=os.path.dirname(self.db_path_var.get()) or get_documents_dir(),
            title="Choose Folder for Database (e.g. Nextcloud Sync Folder)",
        )
        if chosen_dir:
            self._apply_db_location(os.path.join(os.path.abspath(chosen_dir), "todo.db"))

    def _apply_db_location(self, target_db):
        abs_target = os.path.abspath(target_db)
        if abs_target == os.path.abspath(self.db_path_var.get()) or not self.on_change_db_path:
            return
        updated = self.on_change_db_path(abs_target, parent_win=self)
        if updated:
            self.db_path_var.set(os.path.abspath(updated))

    def _collect_prefs(self):
        sort_val = self.default_sort_var.get()
        mode_val = self.default_view_mode_var.get()
        return {
            "startup_folder_state": self.startup_folders_var.get(),
            "default_folder_view": self.default_view_var.get() or "All",
            "default_view_mode": mode_val if mode_val in VALID_VIEW_MODES else VIEW_TREE,
            "default_sort_by": sort_val if sort_val in ("date", "progress", "none") else "date",
            "show_startup_alert": self.show_alert_var.get(),
        }

    def _apply_live(self):
        if self.on_change_prefs:
            self.on_change_prefs(self._collect_prefs())

    def _on_close(self):
        self._apply_live()
        self.destroy()


class AboutDialog(tk.Toplevel):
    # Shows version, licensing, and active SQLite database metadata.
    def __init__(self, parent, db_full_path, db_size_kb, task_count, icon_path=None):
        super().__init__(parent)
        self.title(f"About {APP_NAME}")
        self.resizable(False, False)
        self._icon_photo = None

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)

        header_row = ttk.Frame(frame)
        header_row.pack(fill=tk.X, pady=(0, 6))

        loaded = self._load_scaled_icon(icon_path, target_size=64)
        if loaded is not None:
            self._icon_photo = loaded
            ttk.Label(header_row, image=self._icon_photo).pack(side=tk.LEFT, padx=(0, 12))

        title_col = ttk.Frame(header_row)
        title_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(title_col, text=f"{APP_NAME} ({APP_VERSION})", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W)
        ttk.Label(title_col, text="Copyright © 2026 Kira Herdman", font=SMALL_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(title_col, text="Licensed under the GNU General Public License v3 (GPLv3).", font=SMALL_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(2, 0))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)
        ttk.Label(frame, text="Database Information", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(2, 4))
        info = f"Database Path: {db_full_path}\nFile Size: {db_size_kb} KB\nTotal Tasks Stored: {task_count}"
        ttk.Label(frame, text=info, font=DIALOG_FONT, justify=tk.LEFT, anchor=tk.W, wraplength=480).pack(anchor=tk.W, pady=(0, 10))
        ttk.Button(frame, text="Close", command=self.destroy, width=10).pack(anchor=tk.E)

        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()

    @staticmethod
    def _load_scaled_icon(icon_path, target_size=64):
        if not icon_path or not os.path.isfile(icon_path):
            return None
        try:
            img = tk.PhotoImage(file=icon_path)
            w, h = img.width(), img.height()
            if w > 0 and h > 0:
                factor = max(1, round(max(w, h) / target_size))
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
        self._updating_name = False

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=heading, font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))

        self.folders = list(folders)
        start_idx = 0
        if not is_create:
            ttk.Label(frame, text="Select a folder:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
            self.listbox = tk.Listbox(frame, font=DIALOG_FONT, width=40, height=min(8, max(3, len(self.folders))), exportselection=False)
            for f in self.folders:
                self.listbox.insert(tk.END, f"{get_icon_fn(f)}  {f}")
            start_idx = self.folders.index(preselected_folder) if preselected_folder in self.folders else 0
            self.listbox.selection_set(start_idx)
            self.listbox.pack(fill=tk.X, pady=(0, 10))
        else:
            self.listbox = None

        ttk.Label(frame, text="Folder name:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        initial_name = "" if is_create else self.folders[start_idx]
        self.name_var = tk.StringVar(value=initial_name)
        name_entry = ttk.Entry(frame, textvariable=self.name_var, font=DIALOG_FONT, width=40)
        name_entry.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(frame, text="Folder icon:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        icon_row = ttk.Frame(frame)
        icon_row.pack(fill=tk.X, pady=(0, 10))

        start_icon = get_icon_fn(None) if is_create else get_icon_fn(self.folders[start_idx])
        choices = list(FOLDER_ICON_CHOICES)
        if start_icon not in choices:
            choices.insert(0, start_icon)
        self.icon_var = tk.StringVar(value=start_icon)
        self.icon_combo = ttk.Combobox(icon_row, textvariable=self.icon_var, values=choices, state="readonly", font=("Arial", 12), width=8)
        self.icon_combo.pack(side=tk.LEFT, padx=(0, 10))

        self.preview_var = tk.StringVar(value=f"{self.icon_var.get()} {self.name_var.get().strip()}")
        ttk.Label(icon_row, textvariable=self.preview_var, font=DIALOG_BOLD_FONT).pack(side=tk.LEFT)

        self.name_var.trace_add("write", self._on_change)
        self.icon_var.trace_add("write", self._on_change)
        if self.listbox is not None:
            self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select(get_icon_fn))

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="Save", command=self._on_save, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=self.destroy, width=9).pack(side=tk.LEFT)

        if is_create:
            name_entry.focus_set()
        self.bind("<Return>", lambda _e: self._on_save())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()

    def _on_change(self, *_args):
        if not self._updating_name:
            self.preview_var.set(f"{self.icon_var.get()} {self.name_var.get().strip()}")

    def _on_select(self, get_icon_fn):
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
        new_name, err = validate_folder_name(self.name_var.get())
        if err:
            messagebox.showwarning("Invalid Folder", err, parent=self)
            return
        if new_name in {"General", "Complete"}:
            messagebox.showwarning("Protected Name", "'General' and 'Complete' are reserved system folders.", parent=self)
            return
        chosen_icon = self.icon_var.get().strip() or get_default_icon_for_folder(new_name)

        if self.mode == "create":
            self.result = (new_name, chosen_icon)
            self.destroy()
            return

        sel = self.listbox.curselection() if self.listbox is not None else ()
        if not sel:
            messagebox.showwarning("No Selection", "Please select a folder from the list.", parent=self)
            return
        self.result = (self.folders[sel[0]], new_name, chosen_icon)
        self.destroy()


class TaskDialog(tk.Toplevel):
    # Creates or edits a task, its Markdown notes, and its file attachments.
    def __init__(self, parent, title, folders, default_folder="General", initial_data=None, on_add_folder=None, initial_attachments=None, on_temp_file=None):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.result = None
        self.on_add_folder = on_add_folder
        self.on_temp_file = on_temp_file
        self._updating_desc = False
        self._updating_more_info = False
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

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text=title, font=DIALOG_HEADING_FONT, anchor=tk.W).grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 4))
        ttk.Separator(frame, orient=tk.HORIZONTAL).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        ttk.Label(frame, text="Description (max 150):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=2, column=0, sticky=tk.NW, pady=3, padx=(0, 10))
        desc_box = ttk.Frame(frame)
        desc_box.grid(row=2, column=1, sticky="ew", pady=3)
        desc_box.columnconfigure(0, weight=1)
        self.desc_var = tk.StringVar(value=desc_val[:MAX_DESCRIPTION_LEN])
        self.desc_var.trace_add("write", self._on_desc_change)
        self.desc_entry = ttk.Entry(desc_box, textvariable=self.desc_var, font=DIALOG_FONT, width=74)
        self.desc_entry.grid(row=0, column=0, sticky="ew")
        self.desc_count_var = tk.StringVar(value=f"{len(self.desc_var.get())}/{MAX_DESCRIPTION_LEN}")
        ttk.Label(desc_box, textvariable=self.desc_count_var, font=SMALL_FONT).grid(row=1, column=0, sticky=tk.E)

        ttk.Label(frame, text="Folder:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=3, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        folder_row = ttk.Frame(frame)
        folder_row.grid(row=3, column=1, sticky=tk.W, pady=3)
        self.folder_var = tk.StringVar(value=folder_val)
        self.folder_combo = ttk.Combobox(folder_row, textvariable=self.folder_var, values=folder_list, state="readonly", font=DIALOG_FONT, width=30)
        self.folder_combo.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(folder_row, text="+ New Folder", command=self._add_folder_inline, width=12).pack(side=tk.LEFT)

        ttk.Label(frame, text="Progress (%):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=4, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        prog_opts = sorted({str(i) for i in range(0, 101, 10)} | {prog_val}, key=int)
        self.prog_var = tk.StringVar(value=prog_val)
        ttk.Combobox(frame, textvariable=self.prog_var, values=prog_opts, state="readonly", font=DIALOG_FONT, width=12).grid(row=4, column=1, sticky=tk.W, pady=3)

        ttk.Label(frame, text="Priority:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=5, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        prio_row = ttk.Frame(frame)
        prio_row.grid(row=5, column=1, sticky=tk.W, pady=3)
        self.prio_var = tk.StringVar(value=prio_val)
        for p in ("Low", "Medium", "High"):
            ttk.Radiobutton(prio_row, text=p, variable=self.prio_var, value=p).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(frame, text="Due Date (DD-MM-YYYY):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=6, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        self.due_var = tk.StringVar(value=due_val)
        ttk.Entry(frame, textvariable=self.due_var, font=DIALOG_FONT, width=18).grid(row=6, column=1, sticky=tk.W, pady=3)

        ttk.Label(frame, text="Completed:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=7, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        self.comp_var = tk.BooleanVar(value=comp_val)
        ttk.Checkbutton(frame, variable=self.comp_var, command=self._on_completed_toggled).grid(row=7, column=1, sticky=tk.W, pady=3)

        ttk.Label(frame, text="More Information:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(row=8, column=0, sticky=tk.NW, pady=3, padx=(0, 10))
        more_box = ttk.Frame(frame)
        more_box.grid(row=8, column=1, sticky="ew", pady=3)
        more_box.columnconfigure(0, weight=1)
        self.more_info_text = tk.Text(more_box, font=DIALOG_FONT, width=74, height=11, wrap=tk.WORD, padx=6, pady=4, relief=tk.SOLID, borderwidth=1, state=tk.NORMAL)
        more_scroll = ttk.Scrollbar(more_box, orient=tk.VERTICAL, command=self.more_info_text.yview)
        self.more_info_text.configure(yscrollcommand=more_scroll.set)
        self.more_info_text.grid(row=0, column=0, sticky="ew")
        more_scroll.grid(row=0, column=1, sticky="ns")
        if more_info_val:
            self.more_info_text.insert("1.0", more_info_val[:MAX_MORE_INFO_LEN])
        self.more_info_text.edit_modified(False)

        more_footer = ttk.Frame(more_box)
        more_footer.grid(row=1, column=0, columnspan=2, sticky="ew")
        more_footer.columnconfigure(0, weight=1)
        ttk.Label(more_footer, text="Supports Markdown formatting.", font=SMALL_FONT, anchor=tk.W).grid(row=0, column=0, sticky=tk.W)
        self.more_count_var = tk.StringVar(value=f"{len(self._get_more_info())}/{MAX_MORE_INFO_LEN}")
        ttk.Label(more_footer, textvariable=self.more_count_var, font=SMALL_FONT).grid(row=0, column=1, sticky=tk.E)
        self.more_info_text.bind("<<Modified>>", self._on_more_info_modified)

        ttk.Label(frame, text=f"Files (max {MAX_ATTACHMENTS_PER_TASK},\n2 MB each):", font=DIALOG_BOLD_FONT, anchor=tk.W, justify=tk.LEFT).grid(row=9, column=0, sticky=tk.NW, pady=4, padx=(0, 10))
        att_box = ttk.Frame(frame)
        att_box.grid(row=9, column=1, sticky="ew", pady=4)
        att_box.columnconfigure(0, weight=1)

        self.att_listbox = tk.Listbox(att_box, font=DIALOG_FONT, height=3, selectmode=tk.SINGLE, exportselection=False)
        self.att_listbox.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.att_listbox.bind("<<ListboxSelect>>", lambda _e: self._refresh_program_status())
        self.att_listbox.tooltip_text_provider = self._get_att_tooltip
        self._att_tooltip = AttachmentTooltip(self.att_listbox)

        att_btns = ttk.Frame(att_box)
        att_btns.grid(row=1, column=0, sticky="w")
        for label, width, cmd in (
            ("Attach File...", 13, self._on_attach_file),
            ("Download...", 12, self._on_download_file),
            ("Delete File", 11, self._on_delete_file),
            ("Open File", 10, self._on_open_file),
        ):
            ttk.Button(att_btns, text=label, width=width, command=cmd).pack(side=tk.LEFT, padx=(0, 6))

        self.program_status_var = tk.StringVar()
        ttk.Label(att_box, textvariable=self.program_status_var, font=SMALL_FONT, anchor=tk.W).grid(row=2, column=0, sticky="w", pady=(3, 0))
        self._refresh_attachments()

        ttk.Separator(frame, orient=tk.HORIZONTAL).grid(row=10, column=0, columnspan=2, sticky="ew", pady=(8, 8))
        btn_row = ttk.Frame(frame)
        btn_row.grid(row=11, column=0, columnspan=2, sticky=tk.E)
        ttk.Button(btn_row, text="Save", command=self._on_save, width=11).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_row, text="Cancel", command=self.destroy, width=11).pack(side=tk.LEFT)

        self.desc_entry.focus_set()
        self.bind("<Return>", lambda e: self._on_save() if e.widget is not self.more_info_text else None)
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        theme = LIGHT_THEME if is_linux_mint_cinnamon() else get_theme_palette(self)
        configure_note_markdown_tags(self.more_info_text, theme)
        apply_note_markdown_tags(self.more_info_text, self._get_more_info())
        self.wait_window()

    def _selected_attachment_index(self):
        sel = self.att_listbox.curselection()
        if not sel:
            return None
        idx = sel[0]
        return idx if 0 <= idx < len(self.attachments) else None

    def _selected_attachment(self):
        idx = self._selected_attachment_index()
        return self.attachments[idx] if idx is not None else None

    def _get_att_tooltip(self, idx):
        if not (0 <= idx < len(self.attachments)):
            return ""
        info = check_program_for_file(self.attachments[idx]["filename"])
        return f"Program: {info['summary']}\n{info['detail']}"

    def _refresh_attachments(self):
        prev_idx = self._selected_attachment_index() or 0
        self.att_listbox.delete(0, tk.END)
        for att in self.attachments:
            info = check_program_for_file(att["filename"])
            tag = "App: OK" if info["installed"] else "App: Missing"
            self.att_listbox.insert(tk.END, f"{att['filename']}  ({format_file_size(att['file_size'])})  [{tag}]")
        if self.attachments:
            self.att_listbox.selection_set(min(prev_idx, len(self.attachments) - 1))
        self._refresh_program_status()

    def _refresh_program_status(self):
        count = len(self.attachments)
        att = self._selected_attachment()
        if not att:
            self.program_status_var.set(f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | Hover over a file for program details")
            return
        info = check_program_for_file(att["filename"])
        self.program_status_var.set(f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | {info['summary']} (hover for details)")

    def _on_attach_file(self):
        if len(self.attachments) >= MAX_ATTACHMENTS_PER_TASK:
            messagebox.showwarning("Attachment Limit Reached", f"Each task can have at most {MAX_ATTACHMENTS_PER_TASK} attached files.", parent=self)
            return
        path = filedialog.askopenfilename(
            parent=self, initialdir=get_documents_dir(),
            title=f"Attach File (Max {format_file_size(MAX_ATTACHMENT_BYTES)})", filetypes=[("All files", "*.*")],
        )
        if not path:
            return
        abs_path = os.path.abspath(path)
        try:
            with open(abs_path, "rb") as f:
                data = f.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES:
                messagebox.showerror("File Too Large", f"'{os.path.basename(abs_path)}' exceeds {format_file_size(MAX_ATTACHMENT_BYTES)}.", parent=self)
                return
            self.attachments.append({"id": None, "filename": os.path.basename(abs_path), "file_size": len(data), "file_data": data})
            self._refresh_attachments()
            self.att_listbox.selection_clear(0, tk.END)
            self.att_listbox.selection_set(len(self.attachments) - 1)
        except Exception as e:
            messagebox.showerror("Attach Error", f"Failed to attach file:\n{e}", parent=self)

    def _on_download_file(self):
        att = self._selected_attachment()
        if not att:
            messagebox.showwarning("No File Selected", "Please select an attached file to download.", parent=self)
            return
        out_path = filedialog.asksaveasfilename(parent=self, initialdir=get_documents_dir(), initialfile=att["filename"], filetypes=[("All files", "*.*")], title="Save Attached File")
        if not out_path:
            return
        abs_out = os.path.abspath(out_path)
        try:
            with open(abs_out, "wb") as f:
                f.write(att["file_data"])
            StatusDialog(self, "Download Attachment", "File has been downloaded.", f"Saved '{att['filename']}' ({format_file_size(att['file_size'])}) to:\n{abs_out}", is_error=False)
        except Exception as e:
            StatusDialog(self, "Download Attachment", "Could not download file.", f"Target: {abs_out}\nReason: {e}", is_error=True)

    def _on_delete_file(self):
        idx = self._selected_attachment_index()
        if idx is None:
            messagebox.showwarning("No File Selected", "Please select an attached file to delete.", parent=self)
            return
        att = self.attachments[idx]
        if messagebox.askyesno("Delete Attached File", f"Remove '{att['filename']}' from this task?", parent=self):
            self.attachments.pop(idx)
            self._refresh_attachments()

    def _on_open_file(self):
        att = self._selected_attachment()
        if not att:
            messagebox.showwarning("No File Selected", "Please select an attached file to open.", parent=self)
            return
        info = check_program_for_file(att["filename"])
        if not info["installed"]:
            messagebox.showwarning("Program Not Installed", f"No program found to open '{att['filename']}'.\n{info['detail']}", parent=self)
            return
        try:
            suffix = os.path.splitext(att["filename"])[1]
            temp_dir = None
            if is_flatpak():
                temp_dir = os.path.join(get_data_dir(), "tmp_attachments")
                os.makedirs(temp_dir, exist_ok=True)
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, prefix="todo_att_", dir=temp_dir) as tmp:
                tmp.write(att["file_data"])
                tmp_path = tmp.name
            if callable(self.on_temp_file) and not is_flatpak():
                self.on_temp_file(tmp_path)
            open_file_with_system_program(tmp_path)
        except Exception as e:
            messagebox.showerror("Open File Error", f"Could not open file:\n{e}", parent=self)

    def _on_completed_toggled(self):
        if self.comp_var.get():
            vals = list(self.folder_combo["values"])
            if "Complete" not in vals:
                self.folder_combo["values"] = vals + ["Complete"]
            self.folder_var.set("Complete")
        elif self.folder_var.get() == "Complete":
            self.folder_var.set("General")

    def _get_more_info(self):
        return self.more_info_text.get("1.0", "end-1c")

    def _on_desc_change(self, *_args):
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

    def _on_more_info_modified(self, _event=None):
        if self._updating_more_info or not self.more_info_text.edit_modified():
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

    def _add_folder_inline(self):
        dlg = FolderEditorDialog(self, self.folder_combo["values"], lambda _f: get_default_icon_for_folder(None), mode="create")
        if not dlg.result:
            return
        name, icon = dlg.result
        if self.on_add_folder:
            try:
                self.on_add_folder(name, icon)
            except TypeError:
                self.on_add_folder(name)
        vals = list(self.folder_combo["values"])
        if name not in vals:
            self.folder_combo["values"] = vals + [name]
        self.folder_var.set(name)

    def _on_save(self):
        desc = self.desc_var.get().strip()
        if not desc:
            messagebox.showerror("Invalid Input", "Description cannot be empty.", parent=self)
            return
        more_info = self._get_more_info()
        if len(more_info) > MAX_MORE_INFO_LEN:
            messagebox.showerror("Invalid Input", f"More Information must be {MAX_MORE_INFO_LEN} chars or fewer.", parent=self)
            return
        try:
            due = datetime.strptime(self.due_var.get().strip(), DATE_FORMAT).strftime(DATE_FORMAT)
        except ValueError:
            messagebox.showerror("Invalid Date", "Please enter a valid date in DD-MM-YYYY format.", parent=self)
            return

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
        self.destroy()