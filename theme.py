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

from functools import lru_cache
import sys
import tkinter as tk
from tkinter import ttk

from config_utils import (
    DIALOG_BOLD_FONT,
    DIALOG_FONT,
    is_linux_mint_cinnamon,
)

# Color palette used across dialogs, menus, trees, boards, and editors.
LIGHT_THEME = {
    "is_dark": False,
    "tree_fg": "#1f2937",
    "tree_bg": "#ffffff",
    "tree_selected_bg": "#dbeafe",
    "tree_selected_fg": "#111827",
    "tree_overdue_fg": "#b91c1c",
    "tree_due_soon_fg": "#b45309",
    "dialog_bg": "#d9d9d9",
    "dialog_fg": "#1f2937",
    "surface_bg": "#ffffff",
    "board_bg": "#f1f5f9",
    "column_bg": "#e2e8f0",
    "card_bg": "#ffffff",
    "card_selected_bg": "#eff6ff",
    "border": "#cbd5e1",
    "input_bg": "#ffffff",
    "input_fg": "#1f2937",
    "disabled_bg": "#f1f5f9",
    "disabled_fg": "#64748b",
    "button_bg": "#ffffff",
    "button_active_bg": "#eef2f6",
    "select_bg": "#dbeafe",
    "canvas_bg": "#e5e7eb",
    "link_fg": "#1d4ed8",
    "code_bg": "#f1f5f9",
    "tooltip_bg": "#334155",
    "tooltip_fg": "#f8fafc",
    "success_fg": "#15803d",
    "error_fg": "#b91c1c",
    "warning_fg": "#b45309",
}

# Alias kept for callers expecting a DARK_THEME dictionary.
DARK_THEME = dict(LIGHT_THEME, is_dark=False)


@lru_cache(maxsize=1)
def is_debian_based_linux():
    # Detect Debian, Ubuntu, Mint, Zorin, or Pop!_OS from os-release metadata.
    if not sys.platform.startswith("linux"):
        return False
    tokens = (
        "id=debian", "id_like=debian", 'id_like="debian', "id_like='debian",
        "ubuntu", "zorin", "mint", "pop",
    )
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                data = f.read().lower()
            if any(token in data for token in tokens):
                return True
        except OSError:
            pass
    return False


def uses_mint_native_look():
    # Keep native widget backgrounds on Mint/Cinnamon and Debian-based desktops.
    return is_linux_mint_cinnamon() or is_debian_based_linux()


def detect_tk_scaling(widget):
    # Compute a clamped Tk scaling factor from the display DPI.
    try:
        dpi = float(widget.winfo_fpixels("1i"))
        if 72.0 <= dpi <= 300.0:
            return max(1.0, min(2.5, dpi / 96.0))
    except tk.TclError:
        pass
    return 1.0


def detect_system_dark_mode(_widget=None):
    # Dark mode detection is currently disabled in favor of LIGHT_THEME.
    return False


def get_theme_palette(_widget=None):
    # Return the active theme palette dictionary.
    return LIGHT_THEME


def apply_global_menu_palette(root, palette=None):
    # Register default Tk option database colors for menus and menu bars.
    if root is None:
        return
    theme = palette or LIGHT_THEME
    bg, fg = theme["dialog_bg"], theme["dialog_fg"]
    sel_bg, sel_fg = theme["select_bg"], theme["tree_selected_fg"]

    for pattern, value in (
        ("*Menu.background", bg),
        ("*Menu.foreground", fg),
        ("*Menu.activeBackground", sel_bg),
        ("*Menu.activeForeground", sel_fg),
        ("*Menu.selectColor", sel_fg),
        ("*Menu.disabledForeground", theme["disabled_fg"]),
        ("*Menu.borderWidth", 1),
        ("*Menu.relief", "flat"),
        ("*MenuBar.background", bg),
        ("*MenuBar.foreground", fg),
    ):
        try:
            root.option_add(pattern, value, priority="interactive")
        except tk.TclError:
            pass


def apply_menu_theme(menu, palette=None):
    # Configure colors directly on a Tk Menu instance.
    if menu is None:
        return
    theme = palette or LIGHT_THEME
    try:
        menu.configure(
            background=theme["dialog_bg"], foreground=theme["dialog_fg"],
            activebackground=theme["select_bg"], activeforeground=theme["tree_selected_fg"],
            disabledforeground=theme["disabled_fg"],
        )
    except tk.TclError:
        pass


def _apply_treeview_colors(style, palette):
    # Apply base and selected colors to the ttk Treeview style.
    style.configure(
        "Treeview",
        foreground=palette["tree_fg"],
        background=palette["tree_bg"],
        fieldbackground=palette["tree_bg"],
    )
    style.map(
        "Treeview",
        foreground=[("selected", palette["tree_selected_fg"])],
        background=[("selected", palette["tree_selected_bg"])],
    )


def apply_theme_to_widget(widget, palette=None):
    # Recursively apply theme colors to menus and text/listbox surfaces.
    if widget is None:
        return
    theme = palette or LIGHT_THEME
    root_win = widget.winfo_toplevel()

    def _style_menus_only(node):
        # Style only Menu widgets when native desktop look is preferred.
        try:
            if node.winfo_class() == "Menu":
                apply_menu_theme(node, theme)
        except tk.TclError:
            return
        for child in node.winfo_children():
            _style_menus_only(child)

    if uses_mint_native_look():
        _style_menus_only(widget)
        return

    try:
        _apply_treeview_colors(ttk.Style(root_win), theme)
    except tk.TclError:
        pass

    def _style_surfaces(node):
        # Style Menu, Text, and Listbox widgets while preserving Text modified state.
        try:
            wclass = node.winfo_class()
        except tk.TclError:
            return
        try:
            if wclass == "Menu":
                apply_menu_theme(node, theme)
            elif wclass == "Text":
                was_modified = node.edit_modified()
                node.configure(
                    background=theme["input_bg"], foreground=theme["input_fg"],
                    insertbackground=theme["input_fg"], selectbackground=theme["select_bg"],
                    selectforeground=theme["tree_selected_fg"],
                )
                node.edit_modified(was_modified)
            elif wclass == "Listbox":
                node.configure(
                    background=theme["input_bg"], foreground=theme["input_fg"],
                    selectbackground=theme["tree_selected_bg"], selectforeground=theme["tree_selected_fg"],
                )
        except tk.TclError:
            pass
        for child in node.winfo_children():
            _style_surfaces(child)

    _style_surfaces(widget)


def configure_treeview_theme(root, theme=None):
    # Configure scaled row heights and fonts for the task Treeview.
    palette = theme or LIGHT_THEME
    style = ttk.Style(root)
    rowheight = int(round(28 * detect_tk_scaling(root)))
    style.configure("Treeview", rowheight=rowheight, font=DIALOG_FONT)
    style.configure("Treeview.Heading", font=DIALOG_BOLD_FONT)
    if not uses_mint_native_look():
        _apply_treeview_colors(style, palette)


def configure_treeview_tags(tree, theme=None):
    # Configure folder and due-date highlight tags on the task Treeview.
    palette = theme or LIGHT_THEME
    if uses_mint_native_look():
        tree.tag_configure("folder_node", font=DIALOG_BOLD_FONT)
        tree.tag_configure("overdue", foreground=palette["tree_overdue_fg"])
        tree.tag_configure("due_soon", foreground=palette["tree_due_soon_fg"])
        tree.tag_configure("normal")
        return

    tree.tag_configure("folder_node", font=DIALOG_BOLD_FONT, foreground=palette["tree_fg"], background=palette["tree_bg"])
    tree.tag_configure("overdue", foreground=palette["tree_overdue_fg"], background=palette["tree_bg"])
    tree.tag_configure("due_soon", foreground=palette["tree_due_soon_fg"], background=palette["tree_bg"])
    tree.tag_configure("normal", foreground=palette["tree_fg"], background=palette["tree_bg"])