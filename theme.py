# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3

import re
import tkinter as tk
from tkinter import ttk
import weakref

from config_utils import DIALOG_BOLD_FONT, DIALOG_FONT, MD_BULLET_RE, MONO_FONT, SMALL_FONT

# Default light color palette (KDE Breeze).
_BASE_LIGHT_PALETTE = {
    "name": "KDE Breeze (Light)",
    "is_dark": False,
    "ttk_theme": "clam",
    "window_bg": "#eff0f1",
    "surface_bg": "#ffffff",
    "dialog_bg": "#eff0f1",
    "dialog_fg": "#232629",
    "toolbar_bg": "#eff0f1",
    "status_bg": "#e3e5e7",
    "border": "#c8cdd2",
    "tree_bg": "#ffffff",
    "tree_fg": "#232629",
    "tree_alt_bg": "#f6f7f8",
    "tree_header_bg": "#e8eaed",
    "tree_header_fg": "#232629",
    "tree_selected_bg": "#3daee9",
    "tree_selected_fg": "#ffffff",
    "tree_overdue_fg": "#c0392b",
    "tree_due_soon_fg": "#b85d00",
    "tree_completed_fg": "#6c757d",
    "board_bg": "#e6e9ec",
    "column_bg": "#f4f6f8",
    "card_bg": "#ffffff",
    "card_hover_bg": "#f8fbff",
    "card_selected_bg": "#dceefb",
    "select_bg": "#3daee9",
    "select_hover_bg": "#2980b9",
    "button_bg": "#fcfcfc",
    "button_fg": "#232629",
    "button_hover_bg": "#e3f2fd",
    "button_pressed_bg": "#cce4f7",
    "disabled_fg": "#7f8c8d",
    "accent_bg": "#3daee9",
    "accent_hover_bg": "#2980b9",
    "accent_fg": "#ffffff",
    "danger_bg": "#da4453",
    "danger_hover_bg": "#c0392b",
    "danger_fg": "#ffffff",
    "success_fg": "#27ae60",
    "error_fg": "#da4453",
    "priority_high_fg": "#c0392b",
    "priority_med_fg": "#b85d00",
    "priority_low_fg": "#5c6770",
    "tooltip_bg": "#232629",
    "tooltip_fg": "#eff0f1",
    "md_heading_fg": "#1d6fa5",
    "md_code_bg": "#eef1f4",
    "md_code_fg": "#232629",
    "md_quote_bg": "#f4f6f8",
    "md_quote_fg": "#5c6770",
    "md_link_fg": "#1d6fa5",
}

# Default dark color palette (KDE Breeze Dark).
_BASE_DARK_PALETTE = {
    "name": "KDE Breeze (Dark)",
    "is_dark": True,
    "ttk_theme": "clam",
    "window_bg": "#232629",
    "surface_bg": "#1b1e20",
    "dialog_bg": "#232629",
    "dialog_fg": "#eff0f1",
    "toolbar_bg": "#2a2e32",
    "status_bg": "#1d2023",
    "border": "#3f4448",
    "tree_bg": "#1b1e20",
    "tree_fg": "#eff0f1",
    "tree_alt_bg": "#222629",
    "tree_header_bg": "#2c3034",
    "tree_header_fg": "#eff0f1",
    "tree_selected_bg": "#2980b9",
    "tree_selected_fg": "#ffffff",
    "tree_overdue_fg": "#ff6b6b",
    "tree_due_soon_fg": "#f0ad4e",
    "tree_completed_fg": "#8e969e",
    "board_bg": "#191c1f",
    "column_bg": "#23272b",
    "card_bg": "#2c3136",
    "card_hover_bg": "#343a40",
    "card_selected_bg": "#244761",
    "select_bg": "#3daee9",
    "select_hover_bg": "#4db8f0",
    "button_bg": "#31363b",
    "button_fg": "#eff0f1",
    "button_hover_bg": "#3d444b",
    "button_pressed_bg": "#244761",
    "disabled_fg": "#8e969e",
    "accent_bg": "#2980b9",
    "accent_hover_bg": "#3daee9",
    "accent_fg": "#ffffff",
    "danger_bg": "#c0392b",
    "danger_hover_bg": "#e74c3c",
    "danger_fg": "#ffffff",
    "success_fg": "#2ecc71",
    "error_fg": "#ff6b6b",
    "priority_high_fg": "#ff6b6b",
    "priority_med_fg": "#f0ad4e",
    "priority_low_fg": "#9aa4ad",
    "tooltip_bg": "#141618",
    "tooltip_fg": "#eff0f1",
    "md_heading_fg": "#6ec1f5",
    "md_code_bg": "#2c3238",
    "md_code_fg": "#e2e8f0",
    "md_quote_bg": "#24292e",
    "md_quote_fg": "#a5b1bd",
    "md_link_fg": "#6ec1f5",
}

# Per-desktop theme overrides layered on top of light/dark bases.
_THEME_OVERRIDES = {
    "system": {"name": "System Default"},
    "kde": {},
    "kde-dark": {},
    "gnome": {
        "name": "GNOME Adwaita (Light)",
        "window_bg": "#f6f5f4",
        "dialog_bg": "#f6f5f4",
        "toolbar_bg": "#ebebed",
        "status_bg": "#e4e3e6",
        "border": "#d0cfcf",
        "tree_selected_bg": "#3584e4",
        "select_bg": "#3584e4",
        "select_hover_bg": "#1c71d8",
        "accent_bg": "#3584e4",
        "accent_hover_bg": "#1c71d8",
        "card_selected_bg": "#d8e8fa",
        "button_hover_bg": "#e4eefb",
    },
    "gnome-dark": {
        "name": "GNOME Adwaita (Dark)",
        "window_bg": "#242424",
        "dialog_bg": "#242424",
        "surface_bg": "#1e1e1e",
        "tree_bg": "#1e1e1e",
        "toolbar_bg": "#303030",
        "status_bg": "#1b1b1b",
        "border": "#424242",
        "tree_selected_bg": "#3584e4",
        "select_bg": "#3584e4",
        "select_hover_bg": "#62a0ea",
        "accent_bg": "#3584e4",
        "accent_hover_bg": "#62a0ea",
        "card_selected_bg": "#253e5c",
    },
    "xfce": {
        "name": "XFCE Greybird (Light)",
        "window_bg": "#ececec",
        "dialog_bg": "#ececec",
        "toolbar_bg": "#e2e2e2",
        "status_bg": "#d8d8d8",
        "border": "#c2c2c2",
        "tree_selected_bg": "#4a90d9",
        "select_bg": "#4a90d9",
        "select_hover_bg": "#357abd",
        "accent_bg": "#4a90d9",
        "accent_hover_bg": "#357abd",
        "card_selected_bg": "#dce9f7",
    },
    "xfce-dark": {
        "name": "XFCE Greybird (Dark)",
        "window_bg": "#2b2b2b",
        "dialog_bg": "#2b2b2b",
        "surface_bg": "#212121",
        "tree_bg": "#212121",
        "toolbar_bg": "#333333",
        "status_bg": "#202020",
        "border": "#464646",
        "tree_selected_bg": "#4a90d9",
        "select_bg": "#4a90d9",
        "select_hover_bg": "#6aa6e6",
        "accent_bg": "#4a90d9",
        "accent_hover_bg": "#6aa6e6",
        "card_selected_bg": "#2c4561",
    },
    "cinnamon": {
        "name": "Linux Mint Cinnamon (Light)",
        "window_bg": "#f2f3f2",
        "dialog_bg": "#f2f3f2",
        "toolbar_bg": "#e7eae7",
        "status_bg": "#dde2dd",
        "border": "#c5ccc5",
        "tree_selected_bg": "#5b8f3e",
        "select_bg": "#5b8f3e",
        "select_hover_bg": "#4b7832",
        "accent_bg": "#5b8f3e",
        "accent_hover_bg": "#4b7832",
        "card_selected_bg": "#e0eed9",
        "button_hover_bg": "#e6f2e1",
        "md_heading_fg": "#3f6e27",
        "md_link_fg": "#3f6e27",
    },
    "cinnamon-dark": {
        "name": "Linux Mint Cinnamon (Dark)",
        "window_bg": "#222522",
        "dialog_bg": "#222522",
        "surface_bg": "#1a1d1a",
        "tree_bg": "#1a1d1a",
        "toolbar_bg": "#2a2e2a",
        "status_bg": "#1b1e1b",
        "border": "#3c443c",
        "tree_selected_bg": "#6fa54d",
        "select_bg": "#6fa54d",
        "select_hover_bg": "#84ba61",
        "accent_bg": "#5b8f3e",
        "accent_hover_bg": "#6fa54d",
        "card_selected_bg": "#2e4226",
        "md_heading_fg": "#8ed167",
        "md_link_fg": "#8ed167",
    },
}

# Backwards-compatible theme name aliases.
_THEME_ALIASES = {
    "system": "kde",
    "light": "kde",
    "dark": "kde-dark",
    "mint": "cinnamon",
    "mint-dark": "cinnamon-dark",
}

_MD_TAGS = (
    "md_h1",
    "md_h2",
    "md_h3",
    "md_bold",
    "md_italic",
    "md_code",
    "md_quote",
    "md_bullet",
    "md_link",
)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_INLINE_BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*")
_INLINE_ITALIC_RE = re.compile(r"(?<!\*)\*[^*\n]+\*(?!\*)")
_INLINE_LINK_RE = re.compile(r"https?://[^\s)>\]]+")

# Weak-keyed per-widget caches to avoid redundant tag work.
_MD_TAG_CACHE = weakref.WeakKeyDictionary()


def _hex_to_rgb(hex_color):
    # Parse a #RRGGBB hex color into an RGB tuple, or None if invalid.
    value = (hex_color or "").strip().lstrip("#")
    if len(value) != 6:
        return None
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def _blend_hex(base_hex, accent_hex, ratio):
    # Linearly interpolate two #RRGGBB hex colors.
    base_rgb = _hex_to_rgb(base_hex)
    accent_rgb = _hex_to_rgb(accent_hex)
    if not base_rgb or not accent_rgb:
        return base_hex
    t = max(0.0, min(1.0, float(ratio)))
    mixed = tuple(int(round(b + (a - b) * t)) for b, a in zip(base_rgb, accent_rgb))
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def _relative_luminance(hex_color):
    # Compute relative luminance for WCAG-style brightness comparisons.
    rgb = _hex_to_rgb(hex_color)
    if not rgb:
        return 1.0
    r, g, b = (c / 255.0 for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _darker_hex(first_hex, second_hex):
    # Return whichever hex color has lower relative luminance.
    return first_hex if _relative_luminance(first_hex) <= _relative_luminance(second_hex) else second_hex


def normalize_theme_mode(mode):
    # Normalize and validate a theme mode identifier.
    if isinstance(mode, dict):
        mode = mode.get("mode") or mode.get("theme_mode") or "kde"
    key = (str(mode) if mode is not None else "kde").strip().lower()
    key = _THEME_ALIASES.get(key, key)
    return key if key in _THEME_OVERRIDES else "kde"


def _finalize_palette(base, norm):
    # Compute derived accent surfaces on top of a base palette dict.
    palette = dict(base)
    palette["mode"] = norm

    accent = palette.get("accent_bg", "#3daee9")
    is_dark = bool(palette.get("is_dark", False))
    surface_bg = palette.get("surface_bg", "#1b1e20" if is_dark else "#ffffff")
    window_bg = palette.get("window_bg", surface_bg)

    palette["accent_surface_bg"] = _blend_hex(
        surface_bg,
        accent,
        0.16 if is_dark else 0.10,
    )
    palette["accent_alt_bg"] = _blend_hex(
        palette["accent_surface_bg"],
        accent,
        0.12 if is_dark else 0.08,
    )
    darkest_base = _darker_hex(surface_bg, window_bg)
    palette["tree_base_bg"] = _darker_hex(darkest_base, palette["accent_surface_bg"])
    palette["tree_alt_base_bg"] = _darker_hex(palette["tree_base_bg"], palette["accent_alt_bg"])
    palette["row_alt_bg"] = palette["tree_alt_base_bg"]
    palette["accent_header_bg"] = _blend_hex(
        palette.get("tree_header_bg", palette["accent_surface_bg"]),
        accent,
        0.22 if is_dark else 0.16,
    )
    palette["accent_board_bg"] = _blend_hex(
        palette.get("board_bg", palette["window_bg"]),
        accent,
        0.16 if is_dark else 0.10,
    )
    palette["accent_column_bg"] = _blend_hex(
        palette.get("column_bg", surface_bg),
        accent,
        0.14 if is_dark else 0.08,
    )
    return palette


def build_theme_palette(mode):
    # Build a complete palette dictionary including derived accent surfaces.
    if isinstance(mode, dict):
        norm = normalize_theme_mode(mode.get("mode") or mode.get("theme_mode") or "kde")
        base = dict(_BASE_DARK_PALETTE if norm.endswith("-dark") else _BASE_LIGHT_PALETTE)
        base.update(_THEME_OVERRIDES.get(norm, {}))
        base.update(mode)
        return _finalize_palette(base, norm)

    norm = normalize_theme_mode(mode)
    base = dict(_BASE_DARK_PALETTE if norm.endswith("-dark") else _BASE_LIGHT_PALETTE)
    base.update(_THEME_OVERRIDES.get(norm, {}))
    return _finalize_palette(base, norm)


def get_theme_palette(widget=None):
    # Resolve a palette from a theme mode string, a palette dict, or a Tk widget hierarchy.
    if isinstance(widget, str):
        return build_theme_palette(widget)
    if isinstance(widget, dict):
        return build_theme_palette(widget)

    cur = widget
    while cur is not None:
        palette = getattr(cur, "_theme_palette", None)
        if isinstance(palette, dict):
            return palette
        mode = getattr(cur, "theme_mode", None)
        if isinstance(mode, str) and mode:
            return build_theme_palette(mode)
        try:
            cur = cur.master
        except Exception:
            break
    return build_theme_palette("kde")


def apply_ttk_theme(root, mode):
    # Apply the chosen ttk theme and configure widget styles from the palette.
    palette = build_theme_palette(mode)
    root.theme_mode = palette["mode"]
    root._theme_palette = palette

    style = ttk.Style(root)
    preferred = palette.get("ttk_theme", "clam")
    if preferred in style.theme_names():
        try:
            style.theme_use(preferred)
        except tk.TclError:
            pass

    bg = palette["window_bg"]
    fg = palette["dialog_fg"]
    border = palette["border"]
    select_bg = palette["tree_selected_bg"]
    select_fg = palette["tree_selected_fg"]
    tree_bg = palette.get("tree_base_bg", palette.get("accent_surface_bg", palette["tree_bg"]))

    try:
        root.configure(background=bg)
    except tk.TclError:
        pass

    style.configure(".", background=bg, foreground=fg, bordercolor=border, darkcolor=bg, lightcolor=bg, troughcolor=palette["surface_bg"], selectbackground=select_bg, selectforeground=select_fg, font=DIALOG_FONT)
    style.configure("TFrame", background=bg)
    style.configure("Toolbar.TFrame", background=palette["toolbar_bg"])
    style.configure("Status.TFrame", background=palette["status_bg"])
    style.configure("TLabel", background=bg, foreground=fg, font=DIALOG_FONT)
    style.configure("Toolbar.TLabel", background=palette["toolbar_bg"], foreground=fg, font=DIALOG_FONT)
    style.configure("Status.TLabel", background=palette["status_bg"], foreground=fg, font=SMALL_FONT)
    style.configure("Muted.TLabel", background=bg, foreground=palette["disabled_fg"], font=SMALL_FONT)
    style.configure("DialogHeading.TLabel", background=bg, foreground=fg, font=DIALOG_BOLD_FONT)
    style.configure("TLabelframe", background=bg, foreground=fg, bordercolor=border, relief=tk.SOLID)
    style.configure("TLabelframe.Label", background=bg, foreground=fg, font=DIALOG_BOLD_FONT)

    style.configure("TButton", background=palette["button_bg"], foreground=palette["button_fg"], bordercolor=border, focusthickness=1, focuscolor=select_bg, padding=(10, 4), font=DIALOG_FONT)
    style.map("TButton", background=[("disabled", bg), ("pressed", palette["button_pressed_bg"]), ("active", palette["button_hover_bg"])], foreground=[("disabled", palette["disabled_fg"])])

    style.configure("Accent.TButton", background=palette["accent_bg"], foreground=palette["accent_fg"], bordercolor=palette["accent_bg"], padding=(10, 4), font=DIALOG_BOLD_FONT)
    style.map("Accent.TButton", background=[("pressed", palette["accent_hover_bg"]), ("active", palette["accent_hover_bg"])], foreground=[("disabled", palette["disabled_fg"])])

    style.configure("Danger.TButton", background=palette["danger_bg"], foreground=palette["danger_fg"], bordercolor=palette["danger_bg"], padding=(10, 4), font=DIALOG_BOLD_FONT)
    style.map("Danger.TButton", background=[("pressed", palette["danger_hover_bg"]), ("active", palette["danger_hover_bg"])], foreground=[("disabled", palette["disabled_fg"])])

    style.configure("TCheckbutton", background=bg, foreground=fg, font=DIALOG_FONT)
    style.map("TCheckbutton", background=[("active", bg)], foreground=[("disabled", palette["disabled_fg"])])
    style.configure("TRadiobutton", background=bg, foreground=fg, font=DIALOG_FONT)
    style.map("TRadiobutton", background=[("active", bg)], foreground=[("disabled", palette["disabled_fg"])])

    style.configure("TEntry", fieldbackground=palette["surface_bg"], foreground=fg, bordercolor=border, insertcolor=fg, font=DIALOG_FONT)
    style.map("TEntry", fieldbackground=[("disabled", bg)], foreground=[("disabled", palette["disabled_fg"])])

    style.configure("TCombobox", fieldbackground=palette["surface_bg"], foreground=fg, background=palette["button_bg"], bordercolor=border, arrowcolor=fg, font=DIALOG_FONT)
    style.map("TCombobox", fieldbackground=[("readonly", palette["surface_bg"]), ("disabled", bg)], foreground=[("readonly", fg), ("disabled", palette["disabled_fg"])], selectbackground=[("readonly", select_bg)], selectforeground=[("readonly", select_fg)])

    style.configure("Treeview", background=tree_bg, foreground=palette["tree_fg"], fieldbackground=tree_bg, bordercolor=border, rowheight=26, font=DIALOG_FONT)
    style.map("Treeview", background=[("selected", select_bg)], foreground=[("selected", select_fg)])
    style.configure("Treeview.Heading", background=palette.get("accent_header_bg", palette["tree_header_bg"]), foreground=palette["tree_header_fg"], bordercolor=border, relief=tk.FLAT, font=DIALOG_BOLD_FONT)
    style.map("Treeview.Heading", background=[("active", palette["button_hover_bg"])])

    style.configure("TPanedwindow", background=bg)
    style.configure("TSeparator", background=border)
    style.configure("Vertical.TScrollbar", background=palette["button_bg"], troughcolor=palette["surface_bg"], bordercolor=border, arrowcolor=fg)
    style.configure("Horizontal.TScrollbar", background=palette["button_bg"], troughcolor=palette["surface_bg"], bordercolor=border, arrowcolor=fg)
    return palette


def configure_treeview_tags(tree, palette):
    # Configure row and status tags for a ttk.Treeview.
    tree_bg = palette.get("tree_base_bg", palette.get("accent_surface_bg", palette["tree_bg"]))
    tree_alt_bg = palette.get("tree_alt_base_bg", palette.get("accent_alt_bg", palette["tree_alt_bg"]))
    accent_header_bg = palette.get("accent_header_bg", palette["tree_header_bg"])
    tree.tag_configure("folder_node", font=DIALOG_BOLD_FONT, foreground=palette["tree_fg"], background=accent_header_bg)
    tree.tag_configure("even_row", background=tree_bg)
    tree.tag_configure("odd_row", background=tree_alt_bg)
    tree.tag_configure("muted_row", foreground=palette["disabled_fg"], background=tree_bg)
    tree.tag_configure("prio_high")
    tree.tag_configure("prio_medium")
    tree.tag_configure("prio_low")
    tree.tag_configure("due_soon", foreground=palette["tree_due_soon_fg"])
    tree.tag_configure("overdue", foreground=palette["tree_overdue_fg"])
    tree.tag_configure("completed", foreground=palette["tree_completed_fg"])


def _palette_md_sig(palette):
    return (
        palette.get("md_heading_fg"),
        palette.get("md_code_bg"),
        palette.get("md_code_fg"),
        palette.get("md_quote_bg"),
        palette.get("md_quote_fg"),
        palette.get("md_link_fg"),
    )


def configure_note_markdown_tags(widget, palette):
    # Configure Markdown formatting tags on a tk.Text notes widget when palette changes.
    sig = _palette_md_sig(palette)
    if getattr(widget, "_md_tag_palette_sig", None) == sig:
        return
    widget.tag_configure("md_h1", font=("TkDefaultFont", 13, "bold"), foreground=palette["md_heading_fg"], spacing1=6, spacing3=4)
    widget.tag_configure("md_h2", font=("TkDefaultFont", 11, "bold"), foreground=palette["md_heading_fg"], spacing1=5, spacing3=3)
    widget.tag_configure("md_h3", font=DIALOG_BOLD_FONT, foreground=palette["md_heading_fg"], spacing1=4, spacing3=2)
    widget.tag_configure("md_bold", font=DIALOG_BOLD_FONT)
    widget.tag_configure("md_italic", font=("TkDefaultFont", 9, "italic"))
    widget.tag_configure("md_code", font=MONO_FONT, background=palette["md_code_bg"], foreground=palette["md_code_fg"])
    widget.tag_configure("md_quote", font=("TkDefaultFont", 9, "italic"), background=palette["md_quote_bg"], foreground=palette["md_quote_fg"], lmargin1=14, lmargin2=14, rmargin=8)
    widget.tag_configure("md_bullet", lmargin1=14, lmargin2=24)
    widget.tag_configure("md_link", foreground=palette["md_link_fg"], underline=True)
    widget._md_tag_palette_sig = sig


def apply_note_markdown_tags(widget, text):
    # Apply lightweight Markdown highlighting tags across a notes Text widget.
    palette_sig = getattr(widget, "_md_tag_palette_sig", None)
    cached = _MD_TAG_CACHE.get(widget)
    if cached is not None and cached[0] == text and cached[2] == palette_sig:
        return

    ranges_by_tag = {tag: [] for tag in _MD_TAGS}
    if text:
        line_start_idx = 1
        for line in text.splitlines():
            line_start = f"{line_start_idx}.0"
            line_end = f"{line_start_idx}.{len(line)}"
            if line.startswith("### "):
                ranges_by_tag["md_h3"].append((line_start, line_end))
            elif line.startswith("## "):
                ranges_by_tag["md_h2"].append((line_start, line_end))
            elif line.startswith("# "):
                ranges_by_tag["md_h1"].append((line_start, line_end))
            elif line.startswith("> "):
                ranges_by_tag["md_quote"].append((line_start, line_end))
            elif MD_BULLET_RE.match(line):
                ranges_by_tag["md_bullet"].append((line_start, line_end))

            for match in _INLINE_CODE_RE.finditer(line):
                ranges_by_tag["md_code"].append((f"{line_start_idx}.{match.start()}", f"{line_start_idx}.{match.end()}"))
            for match in _INLINE_BOLD_RE.finditer(line):
                ranges_by_tag["md_bold"].append((f"{line_start_idx}.{match.start()}", f"{line_start_idx}.{match.end()}"))
            for match in _INLINE_ITALIC_RE.finditer(line):
                ranges_by_tag["md_italic"].append((f"{line_start_idx}.{match.start()}", f"{line_start_idx}.{match.end()}"))
            for match in _INLINE_LINK_RE.finditer(line):
                ranges_by_tag["md_link"].append((f"{line_start_idx}.{match.start()}", f"{line_start_idx}.{match.end()}"))

            line_start_idx += 1

    prev_ranges = cached[1] if cached is not None else None
    try:
        for tag in _MD_TAGS:
            cur_spans = ranges_by_tag[tag]
            if prev_ranges is not None and cached[2] == palette_sig and prev_ranges.get(tag) == cur_spans:
                continue
            widget.tag_remove(tag, "1.0", tk.END)
            if cur_spans:
                args = []
                for start, end in cur_spans:
                    args.extend((start, end))
                widget.tag_add(tag, *args)
    except tk.TclError:
        return

    if len(_MD_TAG_CACHE) > 256:
        _MD_TAG_CACHE.clear()
    _MD_TAG_CACHE[widget] = (text, ranges_by_tag, palette_sig)


def apply_theme_to_widget(widget, palette):
    # Recursively apply palette colors to classic tk widgets and descendants.
    palette = build_theme_palette(palette) if isinstance(palette, (str, dict)) else palette
    widget._theme_palette = palette
    cls = widget.winfo_class()
    try:
        if cls in ("Toplevel", "Tk"):
            widget.configure(background=palette["dialog_bg"])
        elif cls == "Frame":
            widget.configure(background=palette["dialog_bg"])
        elif cls == "Canvas":
            widget.configure(
                background=palette.get("accent_board_bg", palette.get("board_bg", palette["window_bg"])),
                highlightbackground=palette["border"],
                highlightcolor=palette["select_bg"],
            )
        elif cls == "Label":
            cur_bg = widget.cget("background")
            if cur_bg not in (palette["error_fg"], palette["success_fg"]):
                widget.configure(background=palette["dialog_bg"], foreground=palette["dialog_fg"])
        elif cls == "Listbox":
            widget.configure(background=palette["surface_bg"], foreground=palette["dialog_fg"], selectbackground=palette["tree_selected_bg"], selectforeground=palette["tree_selected_fg"], highlightbackground=palette["border"])
        elif cls == "Text":
            flush = bool(getattr(widget, "_flush_dialog_bg", False))
            widget.configure(
                background=palette["dialog_bg"] if flush else palette["surface_bg"],
                foreground=palette["dialog_fg"],
                insertbackground=palette["dialog_fg"],
                selectbackground=palette["tree_selected_bg"],
                selectforeground=palette["tree_selected_fg"],
                highlightbackground=palette["dialog_bg"] if flush else palette["border"],
            )
            configure_note_markdown_tags(widget, palette)
        elif cls == "Button":
            widget.configure(background=palette["button_bg"], foreground=palette["button_fg"], activebackground=palette["button_hover_bg"], activeforeground=palette["button_fg"])
    except tk.TclError:
        pass

    for child in widget.winfo_children():
        apply_theme_to_widget(child, palette)