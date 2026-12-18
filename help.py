# The Todoist - Help system content loader and dialog
# Copyright (C) 2026 Kira Herdman
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import re
import tkinter as tk
from tkinter import ttk
import webbrowser

from config_utils import (
    APP_NAME,
    APP_TITLE_FULL,
    APP_VERSION,
    DIALOG_HEADING_FONT,
    LIGHT_THEME,
    MONO_FONT,
    apply_theme_to_widget,
    get_theme_palette,
    is_linux_mint_cinnamon,
    make_modal,
)

_SECTION_RE = re.compile(r"^\[([^\[\]\r\n]+)\]\s*$")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_MARKUP_RE = re.compile(r"(\*\*|__|\*|_)")

_HELP_TOPICS_CACHE = None


def _find_help_md_path():
    script_dir = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    candidates = [
        os.path.join(script_dir, "help_content.md"),
        os.path.join(os.getcwd(), "help_content.md"),
    ]
    for data_dir in (os.environ.get("XDG_DATA_DIRS") or "").split(":"):
        data_dir = data_dir.strip()
        if data_dir:
            candidates.append(os.path.join(data_dir, "todoist", "help_content.md"))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError("Could not find help_content.md")


def _render_placeholders(text):
    return (
        text.replace("{APP_TITLE_FULL}", APP_TITLE_FULL)
        .replace("{APP_NAME}", APP_NAME)
        .replace("{APP_VERSION}", APP_VERSION)
    )


def _parse_help_markdown(raw_text):
    topics = {}
    current_topic = None
    current_lines = []

    for line in raw_text.splitlines():
        match = _SECTION_RE.match(line)
        if match:
            if current_topic is not None:
                topics[current_topic] = _render_placeholders("\n".join(current_lines).strip("\n"))
            current_topic = match.group(1).strip()
            current_lines = []
        elif current_topic is not None:
            current_lines.append(line)

    if current_topic is not None:
        topics[current_topic] = _render_placeholders("\n".join(current_lines).strip("\n"))

    return {k: v for k, v in topics.items() if k}


def strip_markdown_for_sizing(md_text):
    """Approximate plain-text lines for dialog sizing without raw Markdown syntax."""
    out = []
    in_fence = False
    for line in md_text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            out.append(line)
            continue
        heading_match = re.match(r"^#{1,6}\s+(.*)$", stripped)
        if heading_match:
            line = heading_match.group(1)
        line = _LINK_RE.sub(r"\1", line)
        line = _INLINE_MARKUP_RE.sub("", line)
        out.append(line)
    return "\n".join(out)


def load_help_topics():
    """Load help topics from help_content.md."""
    md_path = _find_help_md_path()
    with open(md_path, "r", encoding="utf-8") as f:
        return _parse_help_markdown(f.read())


def get_help_topics():
    """Lazily load and cache help topics from help_content.md."""
    global _HELP_TOPICS_CACHE
    if _HELP_TOPICS_CACHE is None:
        _HELP_TOPICS_CACHE = load_help_topics()
    return _HELP_TOPICS_CACHE


class _HelpTopicsProxy(dict):
    """Compatibility dict proxy that loads topics only on first access."""

    _loaded = False

    def _ensure_loaded(self):
        if not self._loaded:
            super().update(get_help_topics())
            self._loaded = True

    def __getitem__(self, key):
        self._ensure_loaded()
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._ensure_loaded()
        return super().get(key, default)

    def keys(self):
        self._ensure_loaded()
        return super().keys()

    def values(self):
        self._ensure_loaded()
        return super().values()

    def items(self):
        self._ensure_loaded()
        return super().items()

    def __iter__(self):
        self._ensure_loaded()
        return super().__iter__()

    def __len__(self):
        self._ensure_loaded()
        return super().__len__()

    def __contains__(self, key):
        self._ensure_loaded()
        return super().__contains__(key)


HELP_TOPICS = _HelpTopicsProxy()


class HelpDialog(tk.Toplevel):
    _INLINE_TOKEN_RE = re.compile(
        r"(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\n]+\*|_[^_\n]+_|\[[^\]]+\]\([^)]+\))"
    )
    _HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")
    _BULLET_RE = re.compile(r"^\s*(?:[-*•])\s+(.*)$")
    _HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")

    def __init__(self, parent, initial_topic="Getting Started"):
        super().__init__(parent)
        self.title(f"{APP_NAME} - Help")
        self.resizable(False, False)
        self._link_urls = {}
        self._topics = get_help_topics()

        sized_topics = [strip_markdown_for_sizing(t) for t in self._topics.values()]
        all_lines = [line for t in sized_topics for line in t.splitlines()]
        max_cols = min(84, max([len(line) for line in all_lines] + [56]))
        max_rows = min(34, max([len(t.splitlines()) for t in sized_topics] + [18]))

        container = ttk.Frame(self, padding=12)
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(container, text="Help System", font=DIALOG_HEADING_FONT, anchor=tk.W).pack(anchor=tk.W, pady=(0, 6))
        ttk.Separator(container, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 8))

        body = ttk.Frame(container)
        body.pack(fill=tk.BOTH, expand=True)

        self.topic_list = tk.Listbox(
            body, font=MONO_FONT, width=28, height=max_rows, exportselection=False, activestyle="none"
        )
        self.topic_list.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        topics = list(self._topics.keys())
        for t in topics:
            self.topic_list.insert(tk.END, t)

        text_frame = ttk.Frame(body)
        text_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.content_text = tk.Text(
            text_frame, font=MONO_FONT, width=max_cols + 1, height=max_rows, wrap=tk.WORD, padx=12, pady=10
        )
        scroll = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.content_text.yview)
        self.content_text.configure(yscrollcommand=scroll.set)
        self.content_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Button(container, text="Close", command=self.destroy, width=10).pack(anchor=tk.E, pady=(10, 0))
        self.topic_list.bind("<<ListboxSelect>>", self._on_select)

        idx = topics.index(initial_topic) if initial_topic in topics else 0
        self.topic_list.selection_set(idx)

        self.bind("<Escape>", lambda _e: self.destroy())
        make_modal(self, parent)
        self._configure_markdown_tags()
        self._show_topic(topics[idx])
        self.wait_window()

    def _configure_markdown_tags(self):
        cinnamon = is_linux_mint_cinnamon()
        theme = LIGHT_THEME if cinnamon else get_theme_palette(self)
        code_bg = "#f0f2f5" if not theme["is_dark"] else theme["disabled_bg"]
        link_fg = "#58a6ff" if theme["is_dark"] else "#005a9e"

        mono_family = MONO_FONT[0]
        mono_size = MONO_FONT[1] if len(MONO_FONT) > 1 else 10

        self.content_text.tag_configure("h1", font=(mono_family, mono_size + 4, "bold"), spacing1=6, spacing3=6)
        self.content_text.tag_configure("h2", font=(mono_family, mono_size + 2, "bold"), spacing1=10, spacing3=4)
        self.content_text.tag_configure("h3", font=(mono_family, mono_size + 1, "bold"), spacing1=8, spacing3=2)
        self.content_text.tag_configure("bold", font=(mono_family, mono_size, "bold"))
        self.content_text.tag_configure("italic", font=(mono_family, mono_size, "italic"))
        self.content_text.tag_configure(
            "code_inline", font=MONO_FONT, background=code_bg, foreground=theme["dialog_fg"]
        )
        self.content_text.tag_configure(
            "code_block",
            font=MONO_FONT,
            background=code_bg,
            foreground=theme["dialog_fg"],
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
            spacing1=4,
            spacing3=6,
        )
        self.content_text.tag_configure(
            "quote",
            font=MONO_FONT,
            foreground=theme["disabled_fg"],
            lmargin1=16,
            lmargin2=16,
            borderwidth=0,
            spacing1=2,
            spacing3=4,
        )
        self.content_text.tag_configure("bullet", font=MONO_FONT, lmargin1=16, lmargin2=30, spacing1=1, spacing3=2)
        self.content_text.tag_configure("hr", font=MONO_FONT, foreground=theme["disabled_fg"], spacing1=4, spacing3=6)
        self.content_text.tag_configure("link", font=MONO_FONT, foreground=link_fg, underline=True)
        self.content_text.tag_bind("link", "<Enter>", lambda _e: self.content_text.configure(cursor="hand2"))
        self.content_text.tag_bind("link", "<Leave>", lambda _e: self.content_text.configure(cursor=""))

    def _on_select(self, _event=None):
        sel = self.topic_list.curselection()
        if sel:
            self._show_topic(self.topic_list.get(sel[0]))

    def _insert_inline(self, text, base_tags=()):
        pos = 0
        for m in self._INLINE_TOKEN_RE.finditer(text):
            if m.start() > pos:
                self.content_text.insert(tk.END, text[pos : m.start()], base_tags)
            tok = m.group(0)
            if tok.startswith("`") and tok.endswith("`"):
                self.content_text.insert(tk.END, tok[1:-1], base_tags + ("code_inline",))
            elif tok.startswith(("**", "__")) and tok.endswith(("**", "__")):
                self.content_text.insert(tk.END, tok[2:-2], base_tags + ("bold",))
            elif tok.startswith(("*", "_")) and tok.endswith(("*", "_")):
                self.content_text.insert(tk.END, tok[1:-1], base_tags + ("italic",))
            else:
                label, url = tok[1:].split("](", 1)
                url = url[:-1]
                tag = f"link_{len(self._link_urls)}"
                self._link_urls[tag] = url
                self.content_text.insert(tk.END, label, base_tags + ("link", tag))
                if url.startswith(("http://", "https://")):
                    self.content_text.tag_bind(tag, "<Button-1>", lambda _e, u=url: webbrowser.open(u))
            pos = m.end()
        if pos < len(text):
            self.content_text.insert(tk.END, text[pos:], base_tags)

    def _show_topic(self, topic):
        raw = self._topics.get(topic, "")
        self._link_urls.clear()

        self.content_text.configure(state=tk.NORMAL)
        self.content_text.delete("1.0", tk.END)

        in_fence = False
        fence_lines = []

        for line in raw.splitlines():
            stripped = line.lstrip()
            if stripped.startswith("```"):
                if not in_fence:
                    in_fence = True
                    fence_lines = []
                else:
                    self.content_text.insert(tk.END, "\n".join(fence_lines) + "\n\n", ("code_block",))
                    in_fence = False
                    fence_lines = []
                continue

            if in_fence:
                fence_lines.append(line)
                continue

            if not line.strip():
                self.content_text.insert(tk.END, "\n")
                continue

            if self._HR_RE.match(line):
                self.content_text.insert(tk.END, "─" * 56 + "\n", ("hr",))
                continue

            h_match = self._HEADING_RE.match(stripped)
            if h_match:
                level = len(h_match.group(1))
                tag = {1: "h1", 2: "h2", 3: "h3"}[level]
                self._insert_inline(h_match.group(2).strip(), (tag,))
                self.content_text.insert(tk.END, "\n")
                continue

            if stripped.startswith(">"):
                q_text = stripped[1:].lstrip()
                self.content_text.insert(tk.END, "│ ", ("quote",))
                self._insert_inline(q_text, ("quote",))
                self.content_text.insert(tk.END, "\n")
                continue

            b_match = self._BULLET_RE.match(line)
            if b_match:
                self.content_text.insert(tk.END, "• ", ("bullet",))
                self._insert_inline(b_match.group(1).strip(), ("bullet",))
                self.content_text.insert(tk.END, "\n")
                continue

            self._insert_inline(line)
            self.content_text.insert(tk.END, "\n")

        if in_fence and fence_lines:
            self.content_text.insert(tk.END, "\n".join(fence_lines) + "\n", ("code_block",))

        self.content_text.configure(state=tk.DISABLED)