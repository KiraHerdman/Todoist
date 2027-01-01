# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3+ (https://www.gnu.org/licenses/)

# Standard library and Tkinter imports for help lookup, parsing, and rendering.
import os
import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# App metadata, fonts, and modal helper.
from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    APP_VERSION,
    DIALOG_FONT,
    MONO_FONT,
    make_modal,
)
# Theme palette and widget styling helpers.
from theme import apply_theme_to_widget, get_theme_palette

# Markdown documentation filename and compiled parsing patterns.
HELP_FILENAME = "help_content.md"

_SECTION_RE = re.compile(r"^\[([^\[\]\r\n]+)\]\s*$")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?$")
_BULLET_RE = re.compile(r"^\s*(?:•|-|\*)\s+")
_INLINE_MD_RE = re.compile(r"(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)")


# Return deduplicated candidate paths for help_content.md (local and system install dirs).
def _candidate_help_paths():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, HELP_FILENAME),
        os.path.join(os.getcwd(), HELP_FILENAME),
        "/app/share/todoist/" + HELP_FILENAME,
        "/usr/share/todoist/" + HELP_FILENAME,
        "/usr/local/share/todoist/" + HELP_FILENAME,
    ]
    seen = []
    for path in candidates:
        norm = os.path.abspath(path)
        if norm not in seen:
            seen.append(norm)
    return seen


# Locate the first existing help_content.md file, or None if missing.
def find_help_content_path():
    for path in _candidate_help_paths():
        if os.path.isfile(path):
            return path
    return None


# Substitute app title/name/version tokens in help markdown.
def _render_placeholders(text):
    return (
        text.replace("{APP_TITLE_FULL}", APP_TITLE_FULL)
        .replace("{APP_NAME}", APP_NAME)
        .replace("{APP_VERSION}", APP_VERSION)
    )


def parse_help_sections(markdown_text):
    # Parse [Section Title] blocks from help_content.md in file order.
    sections = []
    current_title = None
    current_lines = []

    for raw_line in (markdown_text or "").splitlines():
        match = _SECTION_RE.match(raw_line)
        if match:
            if current_title is not None:
                sections.append((current_title, "\n".join(current_lines).strip()))
            current_title = match.group(1).strip()
            current_lines = []
        elif current_title is not None:
            current_lines.append(raw_line)

    if current_title is not None:
        sections.append((current_title, "\n".join(current_lines).strip()))

    return sections


# Load and parse help topics, returning fallback Markdown tuples on error.
def load_help_topics():
    path = find_help_content_path()
    if not path:
        searched = "\n  ".join(_candidate_help_paths())
        return (
            (
                "Help Unavailable",
                (
                    f"# {HELP_FILENAME} Not Found\n\n"
                    f"Could not locate **{HELP_FILENAME}**.\n\n"
                    f"Searched paths:\n  {searched}"
                ),
            ),
        )

    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError as exc:
        return (
            (
                "Help Error",
                f"# Failed to Load Help\n\nCould not read `{path}`:\n\n{exc}",
            ),
        )

    rendered = _render_placeholders(raw)
    sections = parse_help_sections(rendered)
    if not sections:
        return (("About The Todoist", rendered.strip()),)
    return tuple(sections)


# Pick a monospaced font family available on the current Tk display.
def _resolve_mono_family(root):
    fallback = MONO_FONT[0] if MONO_FONT else "TkFixedFont"
    try:
        available = {f.lower(): f for f in tkfont.families(root)}
    except tk.TclError:
        return fallback
    for candidate in (
        fallback,
        "DejaVu Sans Mono",
        "Liberation Mono",
        "Noto Sans Mono",
        "Ubuntu Mono",
        "Consolas",
        "Courier New",
        "Courier",
    ):
        matched = available.get(candidate.lower())
        if matched:
            return matched
    return fallback


class HelpDialog(tk.Toplevel):
    # Scrollable documentation viewer backed by help_content.md with Markdown rendering.
    def __init__(self, parent, initial_topic="About The Todoist"):
        # Window setup and topic index state.
        super().__init__(parent)
        self.parent = parent
        self.title(f"{APP_NAME} Help")
        self.geometry("900x620")
        self.minsize(720, 460)

        self.topics = load_help_topics()
        self._topic_map = {title: body for title, body in self.topics}
        self._visible_titles = []
        self._current_title = None
        self._palette = get_theme_palette(parent)
        self._mono_family = _resolve_mono_family(self)
        self._mono_size = MONO_FONT[1] if len(MONO_FONT) > 1 else 9
        self._tag_fonts = {}
        self._md_tag_palette_sig = None

        # Outer layout grid.
        root_frame = ttk.Frame(self, padding=18)
        root_frame.pack(fill=tk.BOTH, expand=True)
        root_frame.columnconfigure(0, weight=1)
        root_frame.rowconfigure(2, weight=1)

        # Header
        header = ttk.Frame(root_frame)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(header, text=f"{APP_NAME} Help", style="DialogHeading.TLabel", anchor=tk.W).pack(anchor=tk.W)
        ttk.Label(
            header,
            text=f"Version {APP_VERSION}.",
            style="Muted.TLabel",
            anchor=tk.W,
        ).pack(anchor=tk.W, pady=(2, 0))
        ttk.Separator(root_frame, orient=tk.HORIZONTAL).grid(row=1, column=0, sticky="ew", pady=(0, 12))

        # Split body: Topics sidebar + Markdown guide card
        body = ttk.Frame(root_frame)
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # Sidebar topic filter and listbox.
        nav_box = ttk.LabelFrame(body, text="Topics", padding=(10, 8))
        nav_box.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
        nav_box.columnconfigure(0, weight=1)
        nav_box.rowconfigure(1, weight=1)

        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_args: self._populate_topics())
        filter_entry = ttk.Entry(nav_box, textvariable=self.filter_var, font=DIALOG_FONT, width=26)
        filter_entry.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        list_wrap = ttk.Frame(nav_box)
        list_wrap.grid(row=1, column=0, sticky="nsew")
        list_wrap.columnconfigure(0, weight=1)
        list_wrap.rowconfigure(0, weight=1)

        self.topic_list = tk.Listbox(
            list_wrap,
            font=DIALOG_FONT,
            width=28,
            exportselection=False,
            activestyle="none",
            relief=tk.SOLID,
            borderwidth=1,
        )
        list_scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.topic_list.yview)
        self.topic_list.configure(yscrollcommand=list_scroll.set)
        self.topic_list.grid(row=0, column=0, sticky="nsew")
        list_scroll.grid(row=0, column=1, sticky="ns")
        self.topic_list.bind("<<ListboxSelect>>", self._on_topic_select)

        # Guide viewer pane.
        content_box = ttk.LabelFrame(body, text="Guide", padding=(12, 10))
        content_box.grid(row=0, column=1, sticky="nsew")
        content_box.columnconfigure(0, weight=1)
        content_box.rowconfigure(0, weight=1)

        text_wrap = ttk.Frame(content_box)
        text_wrap.grid(row=0, column=0, sticky="nsew")
        text_wrap.columnconfigure(0, weight=1)
        text_wrap.rowconfigure(0, weight=1)

        self._body_font = tkfont.Font(root=self, family=self._mono_family, size=self._mono_size)
        self.text = tk.Text(
            text_wrap,
            font=self._body_font,
            wrap=tk.WORD,
            padx=14,
            pady=12,
            relief=tk.SOLID,
            borderwidth=1,
            cursor="arrow",
            state=tk.DISABLED,
        )
        scroll = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        # Footer
        ttk.Separator(root_frame, orient=tk.HORIZONTAL).grid(row=3, column=0, sticky="ew", pady=(12, 12))
        footer = ttk.Frame(root_frame)
        footer.grid(row=4, column=0, sticky="ew")
        self.status_var = tk.StringVar()
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side=tk.LEFT)
        ttk.Button(footer, text="Close", style="Accent.TButton", command=self.destroy, width=12).pack(side=tk.RIGHT)

        # Select initial topic, apply theme, bind shortcuts, and run modal loop.
        start_title = self.topics[0][0] if self.topics else None
        target_lower = (initial_topic or "").strip().lower()
        for title, _ in self.topics:
            if title.lower() == target_lower:
                start_title = title
                break

        self._populate_topics(select_title=start_title)
        self.apply_theme(self._palette)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Control-w>", lambda _e: self.destroy())
        self.bind("<<ThemeChanged>>", lambda _e: self.apply_theme())
        make_modal(self, parent)
        self.apply_theme(get_theme_palette(parent))
        self.wait_window()

    # Lazily create and cache derived Tk fonts for Markdown tags.
    def _get_tag_font(self, name, delta=0, weight="normal", slant="roman"):
        key = (name, delta, weight, slant)
        font_obj = self._tag_fonts.get(key)
        if font_obj is None:
            font_obj = tkfont.Font(
                root=self,
                family=self._mono_family,
                size=max(7, self._mono_size + delta),
                weight=weight,
                slant=slant,
            )
            self._tag_fonts[key] = font_obj
        return font_obj

    # Apply alternating row colors to the topics listbox.
    def _apply_listbox_alternating_rows(self):
        palette = self._palette
        even_bg = palette.get("accent_surface_bg") or palette.get("tree_bg") or palette["surface_bg"]
        odd_bg = (
            palette.get("row_alt_bg")
            or palette.get("accent_alt_bg")
            or palette.get("tree_alt_bg")
            or even_bg
        )
        fg = palette["tree_fg"]
        sel_bg = palette["select_bg"]
        sel_fg = palette["tree_selected_fg"]

        try:
            self.topic_list.configure(
                background=even_bg,
                foreground=fg,
                selectbackground=sel_bg,
                selectforeground=sel_fg,
                highlightbackground=palette["border"],
                highlightcolor=sel_bg,
                highlightthickness=1,
            )
            count = self.topic_list.size()
            for idx in range(count):
                row_bg = even_bg if (idx % 2 == 0) else odd_bg
                self.topic_list.itemconfigure(idx, background=row_bg, foreground=fg)
        except tk.TclError:
            pass

    # Apply theme palette to the dialog, listbox, and current Markdown document.
    def apply_theme(self, palette=None):
        if not self.winfo_exists():
            return
        self._palette = dict(palette) if palette is not None else get_theme_palette(self.parent)
        try:
            self.configure(background=self._palette["dialog_bg"])
        except tk.TclError:
            pass
        apply_theme_to_widget(self, self._palette)

        self._apply_listbox_alternating_rows()
        self._configure_markdown_tags()
        if self._current_title is not None:
            self._show_topic(self._current_title, preserve_scroll=True)
        else:
            self._show_empty_state()

    def _palette_tag_sig(self, palette):
        heading_fg = palette.get("md_heading_fg") or palette.get("md_heading") or palette["tree_fg"]
        odd_bg = (
            palette.get("row_alt_bg")
            or palette.get("accent_alt_bg")
            or palette.get("tree_alt_bg")
            or palette["surface_bg"]
        )
        header_bg = palette.get("column_bg") or palette.get("tree_header_bg") or palette["surface_bg"]
        return (
            heading_fg,
            odd_bg,
            header_bg,
            palette["tree_fg"],
            palette["surface_bg"],
            palette["select_bg"],
            palette["tree_selected_fg"],
            palette["border"],
            palette["md_code_bg"],
            palette["md_code_fg"],
        )

    # Configure text widget colors and typography tags for Markdown elements.
    def _configure_markdown_tags(self):
        palette = self._palette
        sig = self._palette_tag_sig(palette)
        if sig == self._md_tag_palette_sig:
            return
        self._md_tag_palette_sig = sig

        heading_fg, odd_bg, header_bg, fg, surface_bg, sel_bg, sel_fg, border, code_bg, code_fg = sig
        self.text.configure(
            font=self._body_font,
            foreground=fg,
            background=surface_bg,
            selectbackground=sel_bg,
            selectforeground=sel_fg,
            highlightbackground=border,
            highlightcolor=sel_bg,
            highlightthickness=1,
        )
        self.text.tag_configure("body", font=self._body_font, foreground=fg)
        self.text.tag_configure("h1", font=self._get_tag_font("h1", delta=6, weight="bold"), spacing3=8, foreground=heading_fg)
        self.text.tag_configure("h2", font=self._get_tag_font("h2", delta=3, weight="bold"), spacing1=10, spacing3=4, foreground=heading_fg)
        self.text.tag_configure("h3", font=self._get_tag_font("h3", delta=1, weight="bold"), spacing1=8, spacing3=3, foreground=heading_fg)
        self.text.tag_configure("bold", font=self._get_tag_font("bold", weight="bold"), foreground=fg)
        self.text.tag_configure("italic", font=self._get_tag_font("italic", slant="italic"), foreground=fg)
        self.text.tag_configure("code", font=self._body_font, background=code_bg, foreground=code_fg)
        self.text.tag_configure("bullet", font=self._body_font, lmargin1=18, lmargin2=32, spacing1=2, spacing2=1, foreground=fg)
        self.text.tag_configure(
            "table_hdr",
            font=self._get_tag_font("table_hdr", weight="bold"),
            background=header_bg,
            foreground=fg,
            lmargin1=8,
            lmargin2=8,
            spacing1=4,
            spacing3=2,
        )
        self.text.tag_configure(
            "table_row",
            font=self._body_font,
            background=odd_bg,
            foreground=fg,
            lmargin1=8,
            lmargin2=8,
            spacing1=1,
            spacing2=1,
        )

    # Filter topics by search query, populate listbox, and display selection.
    def _populate_topics(self, select_title=None):
        query = (self.filter_var.get() or "").strip().lower()
        self._visible_titles = []
        self.topic_list.delete(0, tk.END)

        for title, body in self.topics:
            if query and query not in title.lower() and query not in body.lower():
                continue
            self._visible_titles.append(title)
            self.topic_list.insert(tk.END, title)

        self._apply_listbox_alternating_rows()

        target = (
            select_title
            if select_title in self._visible_titles
            else (self._visible_titles[0] if self._visible_titles else None)
        )
        if target is not None:
            idx = self._visible_titles.index(target)
            self.topic_list.selection_set(idx)
            self.topic_list.see(idx)
            self._show_topic(target)
        else:
            self._show_empty_state()

    # Handle topic selection changes in the sidebar listbox.
    def _on_topic_select(self, _event=None):
        sel = self.topic_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self._visible_titles):
            self._show_topic(self._visible_titles[idx])

    # Render a placeholder message when no topics match the filter.
    def _show_empty_state(self):
        self._current_title = None
        self.status_var.set("No matching topics")
        self.text.configure(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)
        self.text.insert(tk.END, "No Matching Topics\n", ("h1",))
        self.text.insert(tk.END, "\nTry clearing or changing the topic filter.", ("body",))
        self.text.configure(state=tk.DISABLED)

    # Render a topic's Markdown (headings, tables, bullets, inline spans) into the text widget.
    def _show_topic(self, title, preserve_scroll=False):
        self._current_title = title
        self.status_var.set(f"Topic: {title}")
        md = self._topic_map.get(title, "")
        y_top = self.text.yview()[0] if preserve_scroll else 0.0

        self.text.configure(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)

        lines = md.splitlines()
        in_table = False
        for raw_line in lines:
            line = raw_line.rstrip()
            if not line:
                in_table = False
                self.text.insert(tk.END, "\n", ("body",))
                continue

            if line.startswith("### "):
                in_table = False
                self._insert_formatted(line[4:].strip() + "\n", ("h3",))
            elif line.startswith("## "):
                in_table = False
                self._insert_formatted(line[3:].strip() + "\n", ("h2",))
            elif line.startswith("# "):
                in_table = False
                self._insert_formatted(line[2:].strip() + "\n", ("h1",))
            elif _TABLE_SEP_RE.match(line):
                in_table = True
                continue
            elif "|" in line and (line.startswith("|") or in_table):
                cells = [c.strip() for c in line.strip("|").split("|")]
                row_text = "  |  ".join(cells) + "\n"
                tag = "table_row" if in_table else "table_hdr"
                self.text.insert(tk.END, row_text, (tag,))
                if not in_table:
                    in_table = True
            elif _BULLET_RE.match(line):
                in_table = False
                cleaned = _BULLET_RE.sub("", line)
                self._insert_formatted("• " + cleaned + "\n", ("bullet",))
            else:
                in_table = False
                self._insert_formatted(line + "\n", ("body",))

        self.text.configure(state=tk.DISABLED)
        self.text.yview_moveto(y_top)

    # Insert inline bold, italic, and code spans with their corresponding Tk tags.
    def _insert_formatted(self, text, base_tags):
        base = ("body",) if not base_tags else base_tags
        pos = 0
        for match in _INLINE_MD_RE.finditer(text):
            if match.start() > pos:
                self.text.insert(tk.END, text[pos:match.start()], base)
            tok = match.group(0)
            if tok.startswith("**") and tok.endswith("**"):
                self.text.insert(tk.END, tok[2:-2], base + ("bold",))
            elif tok.startswith("*") and tok.endswith("*"):
                self.text.insert(tk.END, tok[1:-1], base + ("italic",))
            elif tok.startswith("`") and tok.endswith("`"):
                self.text.insert(tk.END, tok[1:-1], base + ("code",))
            pos = match.end()
        if pos < len(text):
            self.text.insert(tk.END, text[pos:], base)