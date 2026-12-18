# The Todoist - Modal dialogs and attachment tooltip
# Copyright (C) 2026 Kira Herdman
# SPDX-License-Identifier: GPL-3.0-or-later

from datetime import datetime
import os
import tempfile
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    APP_VERSION,
    DATE_FORMAT,
    DIALOG_BOLD_FONT,
    DIALOG_FONT,
    DIALOG_HEADING_FONT,
    FOLDER_ICON_CHOICES,
    LIGHT_THEME,
    MAX_ATTACHMENTS_PER_TASK,
    MAX_ATTACHMENT_BYTES,
    MAX_DESCRIPTION_LEN,
    MAX_FOLDER_NAME_LEN,
    MAX_MORE_INFO_LEN,
    MONO_FONT,
    SMALL_FONT,
    apply_theme_to_widget,
    check_program_for_file,
    format_file_size,
    get_data_dir,
    get_default_db_path,
    get_default_icon_for_folder,
    get_documents_dir,
    get_theme_palette,
    is_flatpak,
    is_linux_mint_cinnamon,
    make_modal,
    normalize_date_str,
    open_file_with_system_program,
    validate_folder_name,
)
from pdf_export import PAGE_H, PAGE_W, build_a4_pdf_scenes


class AttachmentTooltip:
    def __init__(self, widget):
        self.widget = widget
        self.tip_win = None
        self._after_id = None
        self._last_index = None
        self.widget.bind("<Motion>", self._on_motion, add="+")
        self.widget.bind("<Leave>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress>", self._on_leave, add="+")
        self.widget.bind("<Destroy>", self._on_destroy, add="+")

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
                    win,
                    text=text,
                    font=SMALL_FONT,
                    justify=tk.LEFT,
                    anchor=tk.W,
                    background=theme["tooltip_bg"],
                    foreground=theme["tooltip_fg"],
                    relief=tk.SOLID,
                    borderwidth=1,
                    padx=8,
                    pady=5,
                ).pack()
                self.tip_win = win

    def _on_leave(self, _event=None):
        self._last_index = None
        self.hide()

    def _on_destroy(self, _event=None):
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
    def __init__(self, parent):
        super().__init__(parent)
        self.title(f"Welcome to {APP_NAME}")
        self.resizable(False, False)
        self.choice = "new"

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"Welcome to {APP_TITLE_FULL}", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(0, 6)
        )
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            frame,
            text="Would you like to select an existing database or start a new database?",
            font=DIALOG_BOLD_FONT,
            wraplength=440,
            justify=tk.LEFT,
            anchor=tk.W,
        ).pack(anchor=tk.W, pady=(0, 10))

        self.mode_var = tk.StringVar(value="new")
        ttk.Radiobutton(frame, text="Start a new database", variable=self.mode_var, value="new").pack(
            anchor=tk.W, pady=(0, 4)
        )
        ttk.Radiobutton(
            frame, text="Select an existing database file...", variable=self.mode_var, value="existing"
        ).pack(anchor=tk.W, pady=(0, 14))

        ttk.Button(frame, text="Continue", command=self._on_continue, width=11).pack(anchor=tk.E)
        self.bind("<Return>", lambda _e: self._on_continue())
        self.protocol("WM_DELETE_WINDOW", self._on_continue)
        make_modal(self, parent)
        self.wait_window()

    def _on_continue(self):
        self.choice = self.mode_var.get()
        self.destroy()


class StatusDialog(tk.Toplevel):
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

        tk.Label(
            frame,
            text=heading,
            font=DIALOG_HEADING_FONT,
            fg=theme["error_fg"] if is_error else theme["success_fg"],
            anchor=tk.W,
            justify=tk.LEFT,
            **heading_kwargs,
        ).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            frame,
            text=body,
            font=DIALOG_FONT,
            wraplength=480,
            justify=tk.LEFT,
            **body_kwargs,
        ).pack(anchor=tk.W, pady=(0, 12))
        ttk.Button(frame, text="OK", command=self.destroy, width=10).pack(anchor=tk.E)

        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
        apply_theme_to_widget(self, theme)
        make_modal(self, parent)
        self.wait_window()


class StartupAttentionDialog(tk.Toplevel):
    def __init__(self, parent, due_soon_entries, overdue_entries):
        super().__init__(parent)
        self.title("Tasks that need attention")
        self.resizable(False, False)

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Tasks that need attention", font=DIALOG_HEADING_FONT).pack(anchor=tk.W, pady=(0, 8))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 10))

        for label, entries in (("Due within 7 days:", due_soon_entries), ("Overdue:", overdue_entries)):
            ttk.Label(frame, text=label, font=DIALOG_BOLD_FONT).pack(
                anchor=tk.W, pady=(4 if label == "Overdue:" else 0, 4)
            )
            if entries:
                for folder_name, count in entries:
                    ttk.Label(
                        frame, text=f"  {folder_name}: {count}", font=DIALOG_FONT, wraplength=540, justify=tk.LEFT
                    ).pack(anchor=tk.W, pady=(0, 2))
            else:
                ttk.Label(frame, text="  None", font=DIALOG_FONT).pack(anchor=tk.W, pady=(0, 2))

        ttk.Button(frame, text="OK", command=self.destroy, width=10).pack(anchor=tk.E, pady=(14, 0))
        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()


class CompactInputDialog(tk.Toplevel):
    def __init__(self, parent, title, prompt, initial_value="", max_length=None):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.result = None
        self.max_length = max_length
        self._updating_text = False

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=title, font=DIALOG_HEADING_FONT).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text=prompt, font=DIALOG_BOLD_FONT).pack(anchor=tk.W, pady=(0, 6))

        start_val = initial_value[:max_length] if max_length else initial_value
        self.var = tk.StringVar(value=start_val)
        if max_length:
            self.var.trace_add("write", self._enforce_max_length)

        entry = ttk.Entry(frame, textvariable=self.var, font=DIALOG_FONT, width=42)
        entry.pack(fill=tk.X, pady=(0, 4))
        entry.focus_set()

        if max_length:
            self.count_var = tk.StringVar(value=f"{len(start_val)}/{max_length}")
            ttk.Label(frame, textvariable=self.count_var, font=SMALL_FONT).pack(anchor=tk.E, pady=(0, 8))
        else:
            ttk.Frame(frame, height=6).pack()

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="OK", command=self._on_ok, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=self.destroy, width=9).pack(side=tk.LEFT)

        self.bind("<Return>", lambda _e: self._on_ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()

    def _enforce_max_length(self, *_args):
        if self._updating_text:
            return
        val = self.var.get()
        if len(val) > self.max_length:
            self._updating_text = True
            try:
                val = val[: self.max_length]
                self.var.set(val)
            finally:
                self._updating_text = False
        if hasattr(self, "count_var"):
            self.count_var.set(f"{len(val)}/{self.max_length}")

    def _on_ok(self):
        self.result = self.var.get()
        self.destroy()


class ScopeSelectionDialog(tk.Toplevel):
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
        ttk.Radiobutton(frame, text=all_label, variable=self.mode_var, value="all", command=self._sync_combo).pack(
            anchor=tk.W, pady=3
        )

        row = ttk.Frame(frame)
        row.pack(anchor=tk.W, pady=(4, 10))
        ttk.Radiobutton(row, text=folder_label, variable=self.mode_var, value="folder", command=self._sync_combo).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        self.folder_var = tk.StringVar(value=folder_list[0])
        self.folder_combo = ttk.Combobox(
            row, textvariable=self.folder_var, values=folder_list, state="disabled", font=DIALOG_FONT, width=26
        )
        self.folder_combo.pack(side=tk.LEFT)

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(2, 10))
        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)

        for text, width, callback, side in action_buttons:
            ttk.Button(btns, text=text, width=width, command=lambda cb=callback: cb(self)).pack(
                side=side, padx=(0, 6) if side == tk.LEFT else 0
            )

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


def _rgb_to_hex(rgb):
    r, g, b = (max(0, min(255, int(round(c * 255.0)))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _resolve_tk_family(root, candidates, fallback):
    try:
        available = {f.lower(): f for f in tkfont.families(root)}
    except tk.TclError:
        return fallback
    for name in candidates:
        matched = available.get(name.lower())
        if matched:
            return matched
    return fallback


class PrintPreviewDialog(tk.Toplevel):
    SCALE = 0.95

    def __init__(
        self,
        parent,
        sections=None,
        scope_label="All Tasks",
        report_text=None,
        on_print=None,
        on_save_pdf=None,
    ):
        super().__init__(parent)
        self.withdraw()
        self.title("Print Preview")
        self.resizable(False, True)
        self.on_print = on_print
        self.on_save_pdf = on_save_pdf
        self._report_text = report_text

        self._sans_family = _resolve_tk_family(
            self, ("DejaVu Sans", "Liberation Sans", "Noto Sans", "Helvetica", "Arial"), "TkDefaultFont"
        )
        self._mono_family = _resolve_tk_family(
            self, ("DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", MONO_FONT[0], "Courier"), "TkFixedFont"
        )

        if sections is not None:
            self.scenes = build_a4_pdf_scenes(sections, scope_label=scope_label)
        else:
            self.scenes = []
        self.page_index = 0

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        nav_row = ttk.Frame(frame)
        nav_row.pack(fill=tk.X, pady=(0, 8))
        self.prev_btn = ttk.Button(nav_row, text="< Previous", command=self._prev_page, width=12)
        self.prev_btn.pack(side=tk.LEFT)
        self.page_label_var = tk.StringVar()
        ttk.Label(nav_row, textvariable=self.page_label_var, font=DIALOG_BOLD_FONT).pack(side=tk.LEFT, padx=12)
        self.next_btn = ttk.Button(nav_row, text="Next >", command=self._next_page, width=12)
        self.next_btn.pack(side=tk.LEFT)
        self.print_btn = ttk.Button(
            nav_row,
            text="Print",
            command=self._on_print,
            width=12,
            state=tk.NORMAL if callable(self.on_print) else tk.DISABLED,
        )
        self.print_btn.pack(side=tk.RIGHT)
        self.save_pdf_btn = ttk.Button(
            nav_row,
            text="Save as PDF",
            command=self._on_save_pdf,
            width=14,
            state=tk.NORMAL if callable(self.on_save_pdf) else tk.DISABLED,
        )
        self.save_pdf_btn.pack(side=tk.RIGHT, padx=(0, 6))

        canvas_w = max(200, int(round(PAGE_W * self.SCALE)))
        canvas_h = max(200, int(round(PAGE_H * self.SCALE)))

        screen_h = self.winfo_screenheight()
        max_canvas_h = max(320, min(canvas_h, screen_h - 170))

        canvas_frame = ttk.Frame(frame)
        canvas_frame.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(
            canvas_frame,
            width=canvas_w,
            height=max_canvas_h,
            background="#d0d5dd",
            highlightthickness=1,
            highlightbackground="#9aa4b2",
            scrollregion=(0, 0, canvas_w, canvas_h),
        )
        scroll = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        if canvas_h > max_canvas_h:
            scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self._render_page()

        ttk.Button(frame, text="Close", command=self.destroy, width=10).pack(anchor=tk.E, pady=(10, 0))
        self.bind("<Left>", lambda _e: self._prev_page())
        self.bind("<Prior>", lambda _e: self._prev_page())
        self.bind("<Right>", lambda _e: self._next_page())
        self.bind("<Next>", lambda _e: self._next_page())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self.update_idletasks()
        self.deiconify()
        self.lift()
        make_modal(self, parent)
        self.wait_window()

    def _on_print(self):
        if callable(self.on_print):
            self.on_print(self)

    def _on_save_pdf(self):
        if callable(self.on_save_pdf):
            self.on_save_pdf(self)

    def _prev_page(self):
        if self.page_index > 0:
            self.page_index -= 1
            self._render_page()

    def _next_page(self):
        if self.page_index + 1 < len(self.scenes):
            self.page_index += 1
            self._render_page()

    def _make_canvas_font(self, font_key, pt_size):
        px = max(8, int(round(pt_size * self.SCALE)))
        if font_key == "bold":
            return (self._sans_family, -px, "bold")
        if font_key == "mono":
            return (self._mono_family, -px)
        return (self._sans_family, -px)

    def _render_page(self):
        s = self.SCALE
        page_w = PAGE_W * s
        page_h = PAGE_H * s
        self.canvas.delete("all")
        self.canvas.configure(scrollregion=(0, 0, page_w, page_h))

        self.canvas.create_rectangle(0, 0, page_w, page_h, fill="#ffffff", outline="")

        if self._report_text is not None and not self.scenes:
            self.canvas.create_text(
                16,
                16,
                anchor=tk.NW,
                text=self._report_text,
                font=(self._mono_family, -11),
                width=max(60, int(page_w - 32)),
                fill="#111111",
            )
            self.prev_btn.configure(state=tk.DISABLED)
            self.next_btn.configure(state=tk.DISABLED)
            self.page_label_var.set("Text Preview")
            self.canvas.yview_moveto(0.0)
            return

        if not self.scenes:
            self.canvas.create_text(
                page_w * 0.5,
                page_h * 0.5,
                anchor=tk.CENTER,
                text="No pages to preview.",
                font=DIALOG_BOLD_FONT,
                fill="#4a5568",
            )
            self.page_label_var.set("Page 0 of 0")
            self.prev_btn.configure(state=tk.DISABLED)
            self.next_btn.configure(state=tk.DISABLED)
            self.canvas.yview_moveto(0.0)
            return

        self.page_index = max(0, min(self.page_index, len(self.scenes) - 1))
        scene = self.scenes[self.page_index]
        self.page_label_var.set(f"Page {scene.page_num} of {scene.total_pages}")
        self.prev_btn.configure(state=tk.NORMAL if self.page_index > 0 else tk.DISABLED)
        self.next_btn.configure(state=tk.NORMAL if self.page_index + 1 < len(self.scenes) else tk.DISABLED)

        for x, y_top, w, h, fill, stroke, lw in scene.rects:
            fill_hex = _rgb_to_hex(fill) if fill else ""
            outline_hex = _rgb_to_hex(stroke) if stroke else ""
            self.canvas.create_rectangle(
                x * s,
                y_top * s,
                (x + w) * s,
                (y_top + h) * s,
                fill=fill_hex,
                outline=outline_hex,
                width=max(1.0, lw * s) if stroke else 0,
            )

        for x1, y1_top, x2, y2_top, color, lw in scene.lines:
            self.canvas.create_line(
                x1 * s,
                y1_top * s,
                x2 * s,
                y2_top * s,
                fill=_rgb_to_hex(color),
                width=max(1.0, lw * s),
            )

        badge_font = self._make_canvas_font("bold", 7.8)
        for x, y_top, label, fg, bg, width, height in scene.badges:
            bx1 = x * s
            by1 = y_top * s
            bx2 = (x + width) * s
            by2 = (y_top + height) * s
            self.canvas.create_rectangle(
                bx1,
                by1,
                bx2,
                by2,
                fill=_rgb_to_hex(bg),
                outline=_rgb_to_hex(fg),
                width=1,
            )
            self.canvas.create_text(
                (bx1 + bx2) * 0.5,
                (by1 + by2) * 0.5,
                anchor=tk.CENTER,
                text=str(label or ""),
                font=badge_font,
                fill=_rgb_to_hex(fg),
            )

        for x, y_top, checked in scene.checkboxes:
            size = 9.5
            if checked:
                self.canvas.create_rectangle(
                    x * s,
                    y_top * s,
                    (x + size) * s,
                    (y_top + size) * s,
                    fill="#1c7a45",
                    outline="#1c7a45",
                )
                self.canvas.create_line(
                    (x + 2.0) * s,
                    (y_top + 5.2) * s,
                    (x + 4.0) * s,
                    (y_top + 7.3) * s,
                    (x + 7.5) * s,
                    (y_top + 2.4) * s,
                    fill="#ffffff",
                    width=max(1.5, 1.4 * s),
                )
            else:
                self.canvas.create_rectangle(
                    x * s,
                    y_top * s,
                    (x + size) * s,
                    (y_top + size) * s,
                    fill="#ffffff",
                    outline="#8c99a8",
                )

        for x, y_top, pct, width, height in scene.bars:
            self.canvas.create_rectangle(
                x * s,
                y_top * s,
                (x + width) * s,
                (y_top + height) * s,
                fill="#e8edf5",
                outline="#c2ccd9",
            )
            if pct > 0:
                fill_w = max(2.0, width * (pct / 100.0))
                bar_hex = "#1c7a45" if pct == 100 else "#2166b8"
                self.canvas.create_rectangle(
                    x * s,
                    y_top * s,
                    (x + fill_w) * s,
                    (y_top + height) * s,
                    fill=bar_hex,
                    outline="",
                )

        for x, y_top, value, font_key, size, color in scene.texts:
            self.canvas.create_text(
                x * s,
                y_top * s,
                anchor=tk.NW,
                text=value,
                font=self._make_canvas_font(font_key, size),
                fill=_rgb_to_hex(color),
            )

        self.canvas.yview_moveto(0.0)


class PreferencesDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        folders,
        current_prefs,
        current_db_path,
        on_backup_db,
        on_import_db,
        on_change_db_path,
        on_change_prefs,
    ):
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

        ttk.Label(frame, text="Folder state when program opens:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(0, 4)
        )
        self.startup_folders_var = tk.StringVar(value=current_prefs.get("startup_folder_state", "open"))
        state_row = ttk.Frame(frame)
        state_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))
        for label, val in (
            ("Open all folders", "open"),
            ("Close all folders", "closed"),
            ("Remember last state", "remember"),
        ):
            ttk.Radiobutton(
                state_row, text=label, variable=self.startup_folders_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 12))

        folder_options = ["All"] + list(folders)
        default_view = current_prefs.get("default_folder_view", "All")
        if default_view not in folder_options:
            default_view = "All"
        view_row = ttk.Frame(frame)
        view_row.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(view_row, text="Default folder view on startup:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(
            side=tk.LEFT, padx=(0, 10)
        )
        self.default_view_var = tk.StringVar(value=default_view)
        view_combo = ttk.Combobox(
            view_row,
            textvariable=self.default_view_var,
            values=folder_options,
            state="readonly",
            font=DIALOG_FONT,
            width=26,
        )
        view_combo.pack(side=tk.LEFT)
        view_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_live())

        ttk.Label(frame, text="Default sort order on startup:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(0, 4)
        )
        self.default_sort_var = tk.StringVar(value=current_prefs.get("default_sort_by", "date"))
        sort_row = ttk.Frame(frame)
        sort_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))
        for label, val in (("Sort by Due Date", "date"), ("Sort by Progress", "progress")):
            ttk.Radiobutton(
                sort_row, text=label, variable=self.default_sort_var, value=val, command=self._apply_live
            ).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Label(frame, text="Startup reminders:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        self.show_alert_var = tk.BooleanVar(value=bool(current_prefs.get("show_startup_alert", True)))
        ttk.Checkbutton(
            frame,
            text="Show alert box for <7 days and overdue tasks when program opens",
            variable=self.show_alert_var,
            command=self._apply_live,
        ).pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(2, 10))
        ttk.Label(frame, text="Database Backup and Restore:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(0, 6)
        )
        db_row = ttk.Frame(frame)
        db_row.pack(anchor=tk.W, padx=(10, 0), pady=(0, 12))
        ttk.Button(db_row, text="Backup Database...", command=lambda: self.on_backup_db(parent_win=self), width=18).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(db_row, text="Import Database...", command=lambda: self.on_import_db(parent_win=self), width=18).pack(
            side=tk.LEFT
        )

        ttk.Label(
            frame, text="Database Storage Location (e.g. Nextcloud folder):", font=DIALOG_BOLD_FONT, anchor=tk.W
        ).pack(anchor=tk.W, pady=(0, 4))
        loc_row = ttk.Frame(frame)
        loc_row.pack(fill=tk.X, padx=(10, 0), pady=(0, 4))
        ttk.Entry(loc_row, textvariable=self.db_path_var, font=DIALOG_FONT, state="readonly", width=48).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6)
        )
        ttk.Button(loc_row, text="Choose...", command=self._choose_db_location, width=10).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(
            loc_row, text="Reset Default", command=lambda: self._apply_db_location(get_default_db_path()), width=12
        ).pack(side=tk.LEFT)

        tip_text = (
            "Tip: In Flatpak, custom sync folders need filesystem permission granted."
            if is_flatpak()
            else "Tip: Close the app before syncing or opening the database on another computer."
        )
        ttk.Label(
            frame,
            text=tip_text,
            font=SMALL_FONT,
            anchor=tk.W,
        ).pack(anchor=tk.W, padx=(10, 0), pady=(0, 10))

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
        return {
            "startup_folder_state": self.startup_folders_var.get(),
            "default_folder_view": self.default_view_var.get() or "All",
            "default_sort_by": sort_val if sort_val in ("date", "progress") else "date",
            "show_startup_alert": self.show_alert_var.get(),
        }

    def _apply_live(self):
        if self.on_change_prefs:
            self.on_change_prefs(self._collect_prefs())

    def _on_close(self):
        self._apply_live()
        self.destroy()


class AboutDialog(tk.Toplevel):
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
        ttk.Label(title_col, text="Copyright © 2026 Kira Herdman", font=SMALL_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(4, 0)
        )
        ttk.Label(
            title_col, text="Licensed under the GNU General Public License v3 (GPLv3).", font=SMALL_FONT, anchor=tk.W
        ).pack(anchor=tk.W, pady=(2, 0))

        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)
        ttk.Label(frame, text="Database Information", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(
            anchor=tk.W, pady=(2, 4)
        )
        info = f"Database Path: {db_full_path}\nFile Size: {db_size_kb} KB\nTotal Tasks Stored: {task_count}"
        ttk.Label(frame, text=info, font=DIALOG_FONT, justify=tk.LEFT, anchor=tk.W, wraplength=480).pack(
            anchor=tk.W, pady=(0, 10)
        )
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
    def __init__(self, parent, folders, get_icon_fn, preselected_folder=None):
        super().__init__(parent)
        self.title("Edit Folder")
        self.resizable(False, False)
        self.result = None
        self._updating_name = False

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Edit Folder", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Select a folder:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))

        self.folders = list(folders)
        self.listbox = tk.Listbox(
            frame, font=DIALOG_FONT, width=40, height=min(8, max(3, len(self.folders))), exportselection=False
        )
        for f in self.folders:
            self.listbox.insert(tk.END, f"{get_icon_fn(f)}  {f}")

        start_idx = self.folders.index(preselected_folder) if preselected_folder in self.folders else 0
        self.listbox.selection_set(start_idx)
        self.listbox.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(
            frame, text=f"Folder name (max {MAX_FOLDER_NAME_LEN} chars):", font=DIALOG_BOLD_FONT, anchor=tk.W
        ).pack(anchor=tk.W, pady=(0, 4))
        self.name_var = tk.StringVar(value=self.folders[start_idx][:MAX_FOLDER_NAME_LEN])
        ttk.Entry(frame, textvariable=self.name_var, font=DIALOG_FONT, width=40).pack(fill=tk.X, pady=(0, 10))

        ttk.Label(frame, text="Folder icon:", font=DIALOG_BOLD_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 4))
        icon_row = ttk.Frame(frame)
        icon_row.pack(fill=tk.X, pady=(0, 10))

        start_icon = get_icon_fn(self.folders[start_idx])
        choices = list(FOLDER_ICON_CHOICES)
        if start_icon not in choices:
            choices.insert(0, start_icon)
        self.icon_var = tk.StringVar(value=start_icon)
        self.icon_combo = ttk.Combobox(
            icon_row, textvariable=self.icon_var, values=choices, state="readonly", font=("Arial", 12), width=8
        )
        self.icon_combo.pack(side=tk.LEFT, padx=(0, 10))

        self.preview_var = tk.StringVar(value=f"{self.icon_var.get()} {self.name_var.get()}")
        ttk.Label(icon_row, textvariable=self.preview_var, font=DIALOG_BOLD_FONT).pack(side=tk.LEFT)

        self.name_var.trace_add("write", self._on_change)
        self.icon_var.trace_add("write", self._on_change)
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select(get_icon_fn))

        btns = ttk.Frame(frame)
        btns.pack(anchor=tk.E)
        ttk.Button(btns, text="Save", command=self._on_save, width=9).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=self.destroy, width=9).pack(side=tk.LEFT)

        self.bind("<Return>", lambda _e: self._on_save())
        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self.wait_window()

    def _on_change(self, *_args):
        if self._updating_name:
            return
        val = self.name_var.get()
        if len(val) > MAX_FOLDER_NAME_LEN:
            self._updating_name = True
            try:
                val = val[: MAX_FOLDER_NAME_LEN]
                self.name_var.set(val)
            finally:
                self._updating_name = False
        self.preview_var.set(f"{self.icon_var.get()} {val.strip()}")

    def _on_select(self, get_icon_fn):
        sel = self.listbox.curselection()
        if not sel:
            return
        fname = self.folders[sel[0]]
        self.name_var.set(fname[:MAX_FOLDER_NAME_LEN])
        ficon = get_icon_fn(fname)
        vals = list(self.icon_combo["values"])
        if ficon not in vals:
            vals.insert(0, ficon)
            self.icon_combo["values"] = vals
        self.icon_var.set(ficon)

    def _on_save(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("No Selection", "Please select a folder from the list.", parent=self)
            return
        old_name = self.folders[sel[0]]
        new_name, err = validate_folder_name(self.name_var.get())
        if err:
            messagebox.showwarning("Invalid Folder", err, parent=self)
            return
        if new_name in {"General", "Complete"}:
            messagebox.showwarning(
                "Protected Name", "'General' and 'Complete' are reserved system folders.", parent=self
            )
            return
        self.result = (old_name, new_name, self.icon_var.get().strip() or get_default_icon_for_folder(new_name))
        self.destroy()


class TaskDialog(tk.Toplevel):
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
    ):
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

        ttk.Label(frame, text=title, font=DIALOG_HEADING_FONT, anchor=tk.W).grid(
            row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 4)
        )
        ttk.Separator(frame, orient=tk.HORIZONTAL).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        ttk.Label(frame, text="Description (max 150):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=2, column=0, sticky=tk.NW, pady=3, padx=(0, 10)
        )
        desc_box = ttk.Frame(frame)
        desc_box.grid(row=2, column=1, sticky="ew", pady=3)
        desc_box.columnconfigure(0, weight=1)
        self.desc_var = tk.StringVar(value=desc_val[:MAX_DESCRIPTION_LEN])
        self.desc_var.trace_add("write", self._on_desc_change)
        self.desc_entry = ttk.Entry(desc_box, textvariable=self.desc_var, font=DIALOG_FONT, width=74)
        self.desc_entry.grid(row=0, column=0, sticky="ew")
        self.desc_count_var = tk.StringVar(value=f"{len(self.desc_var.get())}/{MAX_DESCRIPTION_LEN}")
        ttk.Label(desc_box, textvariable=self.desc_count_var, font=SMALL_FONT).grid(row=1, column=0, sticky=tk.E)

        ttk.Label(frame, text="Folder:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=3, column=0, sticky=tk.W, pady=3, padx=(0, 10)
        )
        folder_row = ttk.Frame(frame)
        folder_row.grid(row=3, column=1, sticky=tk.W, pady=3)
        self.folder_var = tk.StringVar(value=folder_val)
        self.folder_combo = ttk.Combobox(
            folder_row, textvariable=self.folder_var, values=folder_list, state="readonly", font=DIALOG_FONT, width=30
        )
        self.folder_combo.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(folder_row, text="+ New Folder", command=self._add_folder_inline, width=12).pack(side=tk.LEFT)

        ttk.Label(frame, text="Progress (%):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=4, column=0, sticky=tk.W, pady=3, padx=(0, 10)
        )
        prog_opts = sorted({str(i) for i in range(0, 101, 10)} | {prog_val}, key=int)
        self.prog_var = tk.StringVar(value=prog_val)
        ttk.Combobox(
            frame, textvariable=self.prog_var, values=prog_opts, state="readonly", font=DIALOG_FONT, width=12
        ).grid(row=4, column=1, sticky=tk.W, pady=3)

        ttk.Label(frame, text="Priority:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=5, column=0, sticky=tk.W, pady=3, padx=(0, 10)
        )
        prio_row = ttk.Frame(frame)
        prio_row.grid(row=5, column=1, sticky=tk.W, pady=3)
        self.prio_var = tk.StringVar(value=prio_val)
        for p in ("Low", "Medium", "High"):
            ttk.Radiobutton(prio_row, text=p, variable=self.prio_var, value=p).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(frame, text="Due Date (DD-MM-YYYY):", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=6, column=0, sticky=tk.W, pady=3, padx=(0, 10)
        )
        self.due_var = tk.StringVar(value=due_val)
        ttk.Entry(frame, textvariable=self.due_var, font=DIALOG_FONT, width=18).grid(row=6, column=1, sticky=tk.W, pady=3)

        ttk.Label(frame, text="Completed:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=7, column=0, sticky=tk.W, pady=3, padx=(0, 10)
        )
        self.comp_var = tk.BooleanVar(value=comp_val)
        ttk.Checkbutton(frame, variable=self.comp_var, command=self._on_completed_toggled).grid(
            row=7, column=1, sticky=tk.W, pady=3
        )

        ttk.Label(frame, text="More Information:", font=DIALOG_BOLD_FONT, anchor=tk.W).grid(
            row=8, column=0, sticky=tk.NW, pady=3, padx=(0, 10)
        )
        more_box = ttk.Frame(frame)
        more_box.grid(row=8, column=1, sticky="ew", pady=3)
        more_box.columnconfigure(0, weight=1)
        self.more_info_text = tk.Text(
            more_box,
            font=DIALOG_FONT,
            width=74,
            height=11,
            wrap=tk.WORD,
            padx=6,
            pady=4,
            relief=tk.SOLID,
            borderwidth=1,
        )
        more_scroll = ttk.Scrollbar(more_box, orient=tk.VERTICAL, command=self.more_info_text.yview)
        self.more_info_text.configure(yscrollcommand=more_scroll.set)
        self.more_info_text.grid(row=0, column=0, sticky="ew")
        more_scroll.grid(row=0, column=1, sticky="ns")
        if more_info_val:
            self.more_info_text.insert("1.0", more_info_val[:MAX_MORE_INFO_LEN])
        self.more_info_text.edit_modified(False)
        self.more_count_var = tk.StringVar(value=f"{len(self._get_more_info())}/{MAX_MORE_INFO_LEN}")
        ttk.Label(more_box, textvariable=self.more_count_var, font=SMALL_FONT).grid(row=1, column=0, sticky=tk.E)
        self.more_info_text.bind("<<Modified>>", self._on_more_info_modified)

        ttk.Label(
            frame,
            text=f"Files (max {MAX_ATTACHMENTS_PER_TASK},\n2 MB each):",
            font=DIALOG_BOLD_FONT,
            anchor=tk.W,
            justify=tk.LEFT,
        ).grid(row=9, column=0, sticky=tk.NW, pady=4, padx=(0, 10))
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
        ttk.Label(att_box, textvariable=self.program_status_var, font=SMALL_FONT, anchor=tk.W).grid(
            row=2, column=0, sticky="w", pady=(3, 0)
        )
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
            self.program_status_var.set(
                f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | Hover over a file for program details"
            )
            return
        info = check_program_for_file(att["filename"])
        self.program_status_var.set(
            f"Attachments: {count}/{MAX_ATTACHMENTS_PER_TASK} used | {info['summary']} (hover for details)"
        )

    def _on_attach_file(self):
        if len(self.attachments) >= MAX_ATTACHMENTS_PER_TASK:
            messagebox.showwarning(
                "Attachment Limit Reached",
                f"Each task can have at most {MAX_ATTACHMENTS_PER_TASK} attached files.",
                parent=self,
            )
            return
        path = filedialog.askopenfilename(
            parent=self,
            initialdir=get_documents_dir(),
            title=f"Attach File (Max {format_file_size(MAX_ATTACHMENT_BYTES)})",
            filetypes=[("All files", "*.*")],
        )
        if not path:
            return
        abs_path = os.path.abspath(path)
        try:
            file_size = os.stat(abs_path).st_size
            if file_size > MAX_ATTACHMENT_BYTES:
                messagebox.showerror(
                    "File Too Large",
                    f"'{os.path.basename(abs_path)}' exceeds {format_file_size(MAX_ATTACHMENT_BYTES)}.",
                    parent=self,
                )
                return
            with open(abs_path, "rb") as f:
                data = f.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES:
                messagebox.showerror(
                    "File Too Large",
                    f"'{os.path.basename(abs_path)}' exceeds {format_file_size(MAX_ATTACHMENT_BYTES)}.",
                    parent=self,
                )
                return
            self.attachments.append(
                {"id": None, "filename": os.path.basename(abs_path), "file_size": len(data), "file_data": data}
            )
            self._refresh_attachments()
            self.att_listbox.selection_clear(0, tk.END)
            self.att_listbox.selection_set(len(self.attachments) - 1)
            self._refresh_program_status()
        except Exception as e:
            messagebox.showerror("Attach Error", f"Failed to attach file:\n{e}", parent=self)

    def _on_download_file(self):
        att = self._selected_attachment()
        if not att:
            messagebox.showwarning("No File Selected", "Please select an attached file to download.", parent=self)
            return
        out_path = filedialog.asksaveasfilename(
            parent=self,
            initialdir=get_documents_dir(),
            initialfile=att["filename"],
            filetypes=[("All files", "*.*")],
            title="Save Attached File",
        )
        if not out_path:
            return
        abs_out = os.path.abspath(out_path)
        try:
            with open(abs_out, "wb") as f:
                f.write(att["file_data"])
            StatusDialog(
                self,
                "Download Attachment",
                "File has been downloaded.",
                f"Saved '{att['filename']}' ({format_file_size(att['file_size'])}) to:\n{abs_out}",
                is_error=False,
            )
        except Exception as e:
            StatusDialog(
                self, "Download Attachment", "Could not download file.", f"Target: {abs_out}\nReason: {e}", is_error=True
            )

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
            messagebox.showwarning(
                "Program Not Installed",
                f"No program found to open '{att['filename']}'.\n{info['detail']}",
                parent=self,
            )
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
                val = val[: MAX_DESCRIPTION_LEN]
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
        finally:
            self.more_info_text.edit_modified(False)
            self._updating_more_info = False

    def _add_folder_inline(self):
        dlg = CompactInputDialog(
            self, "New Folder", f"Enter new folder name (max {MAX_FOLDER_NAME_LEN} chars):", max_length=MAX_FOLDER_NAME_LEN
        )
        if dlg.result is None:
            return
        name, err = validate_folder_name(dlg.result)
        if err:
            messagebox.showwarning("Invalid Folder", err, parent=self)
            return
        if self.on_add_folder:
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
            messagebox.showerror(
                "Invalid Input", f"More Information must be {MAX_MORE_INFO_LEN} chars or fewer.", parent=self
            )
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