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

from dataclasses import dataclass, field
from datetime import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, font as tkfont, ttk

from config_utils import (
    APP_TITLE_FULL,
    DIALOG_BOLD_FONT,
    MD_BULLET_RE,
    MD_HEADING_RE,
    MD_INLINE_RE,
    MD_QUOTE_RE,
    MONO_FONT,
    get_data_dir,
    get_documents_dir,
    is_flatpak,
    make_modal,
)

# A4 dimensions and margins in PDF points.
PAGE_W = 595.28
PAGE_H = 841.89

MARGIN_X = 32.0
MARGIN_TOP = 30.0
MARGIN_BOTTOM = 42.0
CONTENT_W = PAGE_W - (2.0 * MARGIN_X)

# RGB color tuples used across scene layout and PDF generation.
_COLOR_TEXT = (0.08, 0.10, 0.13)
_COLOR_MUTED = (0.36, 0.40, 0.46)
_COLOR_BORDER = (0.78, 0.81, 0.86)
_COLOR_HEADER_BG = (0.58, 0.14, 0.36)
_COLOR_HEADER_FG = (1.0, 1.0, 1.0)
_COLOR_HEADER_SUB = (0.99, 0.86, 0.92)
_COLOR_FOLDER_BG = (0.96, 0.91, 0.94)
_COLOR_CARD_BG = (1.0, 1.0, 1.0)
_COLOR_CODE_BG = (0.93, 0.94, 0.96)
_COLOR_QUOTE_BAR = (0.58, 0.14, 0.36)
_COLOR_STATUS_DONE = (0.11, 0.48, 0.27)
_COLOR_STATUS_OPEN = (0.58, 0.14, 0.36)

_PDF_NARROW_CHARS = frozenset("ilIjt.,;:'|!()[]{}/\\")
_PDF_WIDE_CHARS = frozenset("mwMW@#%&QGODH")
_PDF_ESCAPE_TRANS = str.maketrans({"\\": "\\\\", "(": "\\(", ")": "\\)"})
_FENCE_RE = re.compile(r"^\s*```")


@dataclass
class PdfTaskItem:
    description: str
    folder: str = "General"
    priority: str = "Medium"
    due_date: str = ""
    progress: int = 0
    completed: bool = False
    more_info: str = ""


@dataclass
class PdfFolderSection:
    folder: str
    tasks: list = field(default_factory=list)


@dataclass
class PdfScene:
    page_num: int
    total_pages: int = 1
    rects: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    badges: list = field(default_factory=list)
    checkboxes: list = field(default_factory=list)
    bars: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    header_texts: set = field(default_factory=set)


def _escape_pdf_text(value):
    return str(value or "").translate(_PDF_ESCAPE_TRANS)


def _scope_suffix(scope):
    return "all_tasks" if scope == "All" else scope.lower().replace(" ", "_")


def _priority_badge_colors(priority):
    p = (priority or "Medium").strip().lower()
    if p == "high":
        return ((0.68, 0.12, 0.14), (0.99, 0.92, 0.92))
    if p == "low":
        return ((0.16, 0.36, 0.62), (0.92, 0.96, 1.0))
    return ((0.58, 0.36, 0.05), (1.0, 0.96, 0.88))


def _split_inline_runs(text):
    runs = []
    pos = 0
    for match in MD_INLINE_RE.finditer(text):
        if match.start() > pos:
            runs.append(("normal", text[pos : match.start()]))
        token = match.group(0)
        if token.startswith("`"):
            runs.append(("mono", token[1:-1]))
        elif token.startswith("**"):
            runs.append(("bold", token[2:-2]))
        else:
            runs.append(("italic", token[1:-1]))
        pos = match.end()
    if pos < len(text):
        runs.append(("normal", text[pos:]))
    return runs


def _parse_markdown_lines(raw_text):
    parsed = []
    in_fence = False

    for raw_line in (raw_text or "").splitlines():
        stripped = raw_line.rstrip()
        if _FENCE_RE.match(stripped):
            in_fence = not in_fence
            continue

        if in_fence:
            parsed.append(("code_block", [("mono", stripped)]))
            continue

        if not stripped.strip():
            parsed.append(("blank", []))
            continue

        heading = MD_HEADING_RE.match(stripped.lstrip())
        if heading:
            parsed.append((f"h{len(heading.group(1))}", [("bold", heading.group(3).strip())]))
            continue

        quote = MD_QUOTE_RE.match(stripped.lstrip())
        if quote:
            parsed.append(("quote", _split_inline_runs(quote.group(2))))
            continue

        bullet = MD_BULLET_RE.match(stripped)
        if bullet:
            parsed.append(("bullet", [("bold", "• ")] + _split_inline_runs(bullet.group(2))))
            continue

        parsed.append(("normal", _split_inline_runs(stripped)))
    return parsed


def _estimate_pdf_text_width(font_key, size, text):
    if not text:
        return 0.0
    if font_key == "mono":
        return len(text) * size * 0.60
    scale = 1.06 if font_key == "bold" else 1.0
    total = sum(
        0.28 if (ch == " " or ch in _PDF_NARROW_CHARS) else (0.78 if ch in _PDF_WIDE_CHARS else 0.52)
        for ch in text
    )
    return total * size * scale


def _measure_text_width(font_key, size, text, measure_fn=None):
    if not text:
        return 0.0
    if callable(measure_fn):
        try:
            return float(measure_fn(font_key, size, text))
        except Exception:
            pass
    return _estimate_pdf_text_width(font_key, size, text)


def _truncate_text_to_width(text, font_key, size, max_width, measure_fn=None):
    text_str = str(text or "")
    if not text_str or max_width <= 0.0:
        return ""
    if _measure_text_width(font_key, size, text_str, measure_fn) <= max_width:
        return text_str
    trimmed = text_str
    while trimmed and _measure_text_width(font_key, size, trimmed + "…", measure_fn) > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + "…") if trimmed else ""


def _wrap_header_to_two_lines(text, font_key, size, max_width, measure_fn=None):
    raw = " ".join(str(text or "").split())
    if not raw or max_width <= 0.0:
        return [""]
    if _measure_text_width(font_key, size, raw, measure_fn) <= max_width:
        return [raw]

    words = raw.split(" ")
    lines = []
    cur = ""

    for word in words:
        candidate = f"{cur} {word}".strip() if cur else word
        if _measure_text_width(font_key, size, candidate, measure_fn) <= max_width:
            cur = candidate
            continue

        if cur:
            lines.append(cur)
            cur = word
        else:
            fitted = _truncate_text_to_width(word, font_key, size, max_width, measure_fn)
            base_word = fitted.rstrip("…")
            lines.append(fitted or word[:1])
            cur = word[len(base_word) :] if base_word else ""

        if len(lines) == 2:
            break

    if len(lines) < 2 and cur:
        lines.append(_truncate_text_to_width(cur, font_key, size, max_width, measure_fn))
    elif len(lines) == 2 and cur:
        lines[1] = _truncate_text_to_width(f"{lines[1]} {cur}".strip(), font_key, size, max_width, measure_fn)

    return lines[:2] or [""]


def _wrap_task_header_to_two_lines(text, font_key, size, first_line_w, second_line_w, measure_fn=None):
    raw = " ".join(str(text or "").split())
    if not raw:
        return [""]
    if _measure_text_width(font_key, size, raw, measure_fn) <= first_line_w:
        return [raw]

    words = raw.split(" ")
    line1 = ""
    rem_start = 0

    for idx, word in enumerate(words):
        candidate = f"{line1} {word}".strip() if line1 else word
        if _measure_text_width(font_key, size, candidate, measure_fn) <= first_line_w:
            line1 = candidate
            rem_start = idx + 1
        else:
            if not line1:
                fitted = _truncate_text_to_width(word, font_key, size, first_line_w, measure_fn)
                base_word = fitted.rstrip("…")
                line1 = fitted or word[:1]
                tail = word[len(base_word) :] if base_word else ""
                words = ([tail] if tail else []) + words[idx + 1 :]
                rem_start = 0
            break

    remaining = " ".join(words[rem_start:]).strip()
    if not remaining:
        return [line1 or ""]

    line2 = _wrap_header_to_two_lines(remaining, font_key, size, second_line_w, measure_fn)
    if len(line2) > 1:
        line2 = [_truncate_text_to_width(" ".join(line2), font_key, size, second_line_w, measure_fn)]
    return [line1, line2[0]]


def _add_scene_text(scene, x, y_top, value, font_key, size, color, is_header=False):
    idx = len(scene.texts)
    scene.texts.append((x, y_top, value, font_key, size, color))
    if is_header:
        scene.header_texts.add(idx)


def _wrap_runs(runs, max_width, base_size, measure_fn=None):
    lines = [[]]
    current_w = 0.0

    for font_key, text in runs:
        is_code = font_key == "mono"
        size = max(8.0, base_size - 0.5) if is_code else base_size
        pad = 3.0 if is_code else 0.0
        tokens = re.findall(r"\S+\s*|\s+", text)

        for tok in tokens:
            if not lines[-1] and tok.isspace():
                continue
            tok_w = _measure_text_width(font_key, size, tok, measure_fn) + pad
            if current_w > 0.0 and (current_w + tok_w) > max_width and tok.strip():
                lines.append([])
                current_w = 0.0
                tok = tok.lstrip()
                tok_w = _measure_text_width(font_key, size, tok, measure_fn) + pad

            if tok_w > max_width and len(tok) > 1:
                for ch in tok:
                    ch_w = _measure_text_width(font_key, size, ch, measure_fn) + pad
                    if lines[-1] and (current_w + ch_w) > max_width:
                        lines.append([])
                        current_w = 0.0
                    if lines[-1] and lines[-1][-1][0] == font_key and lines[-1][-1][3] == is_code:
                        prev_fk, prev_sz, prev_txt, prev_code, prev_w = lines[-1][-1]
                        merged = prev_txt + ch
                        merged_w = _measure_text_width(prev_fk, prev_sz, merged, measure_fn) + pad
                        lines[-1][-1] = (prev_fk, prev_sz, merged, prev_code, merged_w)
                        current_w = current_w - prev_w + merged_w
                    else:
                        lines[-1].append((font_key, size, ch, is_code, ch_w))
                        current_w += ch_w
            else:
                lines[-1].append((font_key, size, tok, is_code, tok_w))
                current_w += tok_w

    cleaned = []
    for line in lines:
        trimmed = list(line)
        while trimmed and not trimmed[-1][2].strip():
            trimmed.pop()
        if trimmed:
            cleaned.append(trimmed)
    return cleaned or [[]]


def _coalesce_line_runs(line_runs):
    merged = []
    for font_key, run_size, text, is_code, _run_w in line_runs:
        if merged and merged[-1][0] == font_key and merged[-1][1] == run_size and merged[-1][3] == is_code:
            merged[-1][2] += text
        else:
            merged.append([font_key, run_size, text, is_code])
    return merged


# (font_size, left_indent, top_padding, bottom_padding) for Markdown blocks.
_NOTE_KIND_SPECS = {
    "h1": (12.0, 0.0, 3.0, 2.5),
    "h2": (10.5, 0.0, 4.0, 2.0),
    "h3": (9.8, 0.0, 3.0, 2.0),
    "quote": (9.0, 14.0, 1.0, 1.0),
    "bullet": (9.0, 12.0, 1.0, 1.0),
    "code_block": (8.5, 8.0, 1.5, 1.5),
}
_DEFAULT_NOTE_SPEC = (9.0, 0.0, 1.0, 1.0)


def _layout_notes_block(more_info, width, scene=None, x=0.0, y_top=0.0, measure_fn=None):
    # Compute notes height when scene is None, or append drawing commands when scene is provided.
    if not (more_info or "").strip():
        return y_top

    cur_y = y_top + 4.0
    for kind, runs in _parse_markdown_lines(more_info):
        if kind == "blank":
            cur_y += 6.0
            continue

        size, indent, pad_top, pad_bot = _NOTE_KIND_SPECS.get(kind, _DEFAULT_NOTE_SPEC)
        cur_y += pad_top
        block_start_y = cur_y
        wrapped = _wrap_runs(runs, max(40.0, width - indent), size, measure_fn=measure_fn)
        line_h = size * 1.35

        if scene is not None:
            color = _COLOR_MUTED if kind == "quote" else _COLOR_TEXT
            if kind == "code_block":
                block_h = len(wrapped) * line_h + 2.0
                scene.rects.append((x + 4.0, block_start_y - 1.0, max(40.0, width - 8.0), block_h, _COLOR_CODE_BG, None, 0.0))
            for line_runs in wrapped:
                coalesced = _coalesce_line_runs(line_runs)
                run_x = x + indent
                if len(coalesced) == 1 and not coalesced[0][3]:
                    font_key, run_size, text, _is_code = coalesced[0]
                    _add_scene_text(scene, run_x, cur_y, text.lstrip(), font_key, run_size, color)
                else:
                    for font_key, run_size, text, is_code in coalesced:
                        text_clean = text.rstrip() if is_code else text
                        measured_w = _measure_text_width(font_key, run_size, text_clean, measure_fn)
                        if is_code and kind != "code_block":
                            scene.rects.append(
                                (run_x - 1.5, cur_y - 0.5, measured_w + 3.0, line_h - 1.0, _COLOR_CODE_BG, None, 0.0)
                            )
                        _add_scene_text(scene, run_x, cur_y, text_clean, font_key, run_size, color)
                        advance_w = measured_w if text_clean == text else _measure_text_width(font_key, run_size, text, measure_fn)
                        run_x += advance_w + (3.0 if is_code else 0.0)
                cur_y += line_h
            if kind == "quote":
                scene.lines.append((x + 4.0, block_start_y, x + 4.0, cur_y - 2.0, _COLOR_QUOTE_BAR, 2.0))
        else:
            cur_y += len(wrapped) * line_h

        cur_y += pad_bot

    return cur_y + 4.0


def _normalize_sections(sections):
    normalized = []
    for sec in sections or []:
        if isinstance(sec, PdfFolderSection):
            folder, raw_tasks = sec.folder, sec.tasks
        else:
            folder, raw_tasks = sec.get("folder", "General"), sec.get("tasks", [])

        tasks = []
        for item in raw_tasks or []:
            if isinstance(item, PdfTaskItem):
                tasks.append(item.__dict__.copy())
            elif isinstance(item, dict):
                tasks.append(item)
        normalized.append({"folder": folder, "tasks": tasks})
    return normalized


def build_a4_pdf_scenes(sections, scope_label="All Tasks", measure_fn=None, generated_at=None):
    # Build device-independent A4 page scenes shared by the preview canvas and PDF writer.
    scenes = []
    normalized_sections = _normalize_sections(sections)
    stamp = generated_at or datetime.now().strftime("%d-%m-%Y %H:%M")

    total_tasks = sum(len(sec.get("tasks", [])) for sec in normalized_sections)
    done_tasks = sum(1 for sec in normalized_sections for t in sec.get("tasks", []) if bool(t.get("completed")))
    summary_text = f"{total_tasks} tasks  {done_tasks} done"

    def new_page():
        page_num = len(scenes) + 1
        page = PdfScene(page_num=page_num)
        scenes.append(page)

        title_size, scope_size, summary_size = 11.5, 8.2, 8.5
        summary_w = _measure_text_width("bold", summary_size, summary_text, measure_fn)
        summary_x = max(MARGIN_X + 12.0, PAGE_W - MARGIN_X - 12.0 - summary_w)
        left_avail_w = max(40.0, (summary_x - 14.0) - (MARGIN_X + 12.0))

        scope_raw = f"Scope: {scope_label}" + (" (continued)" if page_num > 1 else "")
        title_lines = _wrap_header_to_two_lines(APP_TITLE_FULL, "bold", title_size, left_avail_w, measure_fn)
        scope_lines = _wrap_header_to_two_lines(scope_raw, "normal", scope_size, left_avail_w, measure_fn)

        title_line_h, scope_line_h = 13.5, 10.5
        banner_h = max(42.0, 14.0 + len(title_lines) * title_line_h + len(scope_lines) * scope_line_h + 10.0)

        y = MARGIN_TOP
        page.rects.append((MARGIN_X, y, CONTENT_W, banner_h, _COLOR_HEADER_BG, _COLOR_HEADER_BG, 0.0))

        cur_y = y + 7.0
        for line in title_lines:
            _add_scene_text(page, MARGIN_X + 12.0, cur_y, line, "bold", title_size, _COLOR_HEADER_FG, is_header=True)
            cur_y += title_line_h

        cur_y += 2.0
        for line in scope_lines:
            _add_scene_text(page, MARGIN_X + 12.0, cur_y, line, "normal", scope_size, _COLOR_HEADER_SUB, is_header=True)
            cur_y += scope_line_h

        summary_y = y + (banner_h - summary_size) * 0.5 - 1.0
        _add_scene_text(page, summary_x, summary_y, summary_text, "bold", summary_size, _COLOR_HEADER_FG, is_header=True)
        return y + banner_h + 10.0

    y = new_page()
    usable_bottom = PAGE_H - MARGIN_BOTTOM

    for section in normalized_sections:
        folder_name = section.get("folder", "General")
        tasks = section.get("tasks", [])
        continued = False

        if y + 58.0 > usable_bottom:
            y = new_page()

        def draw_folder_header(is_cont):
            nonlocal y
            sc = scenes[-1]
            count_text = f"{len(tasks)} tasks"
            count_size = 8.0
            count_w = _measure_text_width("normal", count_size, count_text, measure_fn)
            count_x = max(MARGIN_X + 10.0, PAGE_W - MARGIN_X - 10.0 - count_w)

            title_size = 9.0
            label_raw = f"{folder_name}{' (cont.)' if is_cont else ''}"
            avail_w = max(40.0, (count_x - 14.0) - (MARGIN_X + 10.0))
            label_lines = _wrap_header_to_two_lines(label_raw, "bold", title_size, avail_w, measure_fn)

            line_h = 11.5
            header_h = max(22.0, 8.0 + len(label_lines) * line_h + 4.0)
            sc.rects.append((MARGIN_X, y, CONTENT_W, header_h, _COLOR_FOLDER_BG, _COLOR_BORDER, 0.6))

            text_y = y + (header_h - len(label_lines) * line_h) * 0.5 - 1.0
            for idx, line in enumerate(label_lines):
                _add_scene_text(sc, MARGIN_X + 10.0, text_y + idx * line_h, line, "bold", title_size, _COLOR_TEXT, is_header=True)

            count_y = y + (header_h - count_size) * 0.5 - 1.0
            _add_scene_text(sc, count_x, count_y, count_text, "normal", count_size, _COLOR_MUTED, is_header=True)
            y += header_h + 6.0

        draw_folder_header(False)

        if not tasks:
            _add_scene_text(scenes[-1], MARGIN_X + 12, y + 2, "No tasks in this folder.", "normal", 9.0, _COLOR_MUTED)
            y += 22.0
            continue

        for task in tasks:
            desc = (task.get("description") or "").strip()
            priority = (task.get("priority") or "Medium").capitalize()
            due_date = task.get("due_date") or ""
            progress = max(0, min(100, int(task.get("progress") or 0)))
            completed = bool(task.get("completed"))
            more_info = task.get("more_info") or ""

            fg, bg = _priority_badge_colors(priority)
            badge_w = 56.0
            badge_x = PAGE_W - MARGIN_X - badge_w - 8.0
            status_label = "DONE" if completed else "OPEN"
            status_color = _COLOR_STATUS_DONE if completed else _COLOR_STATUS_OPEN
            status_x = badge_x - 48.0

            first_line_w = max(50.0, status_x - (MARGIN_X + 26.0) - 8.0)
            second_line_w = max(50.0, CONTENT_W - 36.0)
            desc_lines = _wrap_task_header_to_two_lines(
                desc, "bold", 9.5, first_line_w, second_line_w, measure_fn=measure_fn
            )

            line_h = 13.0
            header_h = 26.0 + (len(desc_lines) * line_h)
            notes_w = CONTENT_W - 24.0
            notes_end_y = _layout_notes_block(more_info, notes_w, measure_fn=measure_fn)
            notes_h = max(0.0, notes_end_y - 0.0)
            card_h = header_h + notes_h + (6.0 if notes_h > 0 else 2.0)

            if y + card_h > usable_bottom and card_h < (usable_bottom - MARGIN_TOP - 82.0):
                y = new_page()
                continued = True
                draw_folder_header(True)

            scene = scenes[-1]
            card_top = y
            scene.rects.append((MARGIN_X, card_top, CONTENT_W, card_h, _COLOR_CARD_BG, _COLOR_BORDER, 0.55))
            scene.checkboxes.append((MARGIN_X + 9, card_top + 8.5, completed))

            text_y = card_top + 6.5
            for idx, line in enumerate(desc_lines):
                _add_scene_text(scene, MARGIN_X + 26, text_y + (idx * line_h), line, "bold", 9.5, _COLOR_TEXT, is_header=True)

            scene.badges.append((badge_x, card_top + 6.5, priority.upper(), fg, bg, badge_w, 14.5))
            _add_scene_text(scene, status_x, card_top + 8.0, status_label, "bold", 8.2, status_color, is_header=True)

            meta_y = card_top + header_h - 15.0
            meta_parts = [p for p in (f"Due: {due_date}" if due_date else "", f"{progress}%") if p]
            if meta_parts:
                _add_scene_text(scene, MARGIN_X + 26, meta_y, "  -  ".join(meta_parts), "normal", 8.3, _COLOR_MUTED)
            scene.bars.append((PAGE_W - MARGIN_X - 96.0, meta_y + 1.5, progress, 88.0, 6.5))

            if notes_h > 0:
                notes_top = card_top + header_h
                scene.lines.append((MARGIN_X + 9, notes_top, PAGE_W - MARGIN_X - 9, notes_top, _COLOR_BORDER, 0.45))
                _layout_notes_block(more_info, notes_w, scene=scene, x=MARGIN_X + 12, y_top=notes_top, measure_fn=measure_fn)

            y += card_h + 6.0
            if continued and y > usable_bottom:
                y = new_page()

        scenes[-1].lines.append((MARGIN_X, y - 2.0, PAGE_W - MARGIN_X, y - 2.0, _COLOR_BORDER, 0.6))
        y += 6.0

    total = len(scenes)
    for page in scenes:
        page.total_pages = total
        footer_y = PAGE_H - 26.0
        page_label = f"Page {page.page_num} of {total}"
        page_label_w = _measure_text_width("normal", 8.3, page_label, measure_fn)
        page_label_x = max(MARGIN_X, PAGE_W - MARGIN_X - page_label_w)
        page.lines.append((MARGIN_X, footer_y - 4.0, PAGE_W - MARGIN_X, footer_y - 4.0, _COLOR_BORDER, 0.6))
        _add_scene_text(page, MARGIN_X, footer_y, f"Generated: {stamp}", "normal", 8.3, _COLOR_MUTED, is_header=True)
        _add_scene_text(page, page_label_x, footer_y, page_label, "normal", 8.3, _COLOR_MUTED, is_header=True)

    return scenes


def _pdf_bullet_ops(x, y_top, size, color):
    # Approximate a filled circle bullet with four cubic Bezier curves.
    r = max(1.6, size * 0.20)
    cx = x + r + 1.0
    cy = PAGE_H - (y_top + size * 0.54)
    k = r * 0.55228475
    rgb = f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg"
    return (
        f"{rgb} "
        f"{cx + r:.2f} {cy:.2f} m "
        f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
        f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
        f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
        f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c f"
    )


def write_scenes_to_pdf(scenes, output_path):
    # Serialize scene lists into a standalone PDF 1.4 document with standard Type1 fonts.
    objects = []

    def add_obj(content_bytes):
        obj_id = len(objects) + 1
        objects.append((obj_id, content_bytes))
        return obj_id

    font_reg_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    font_bold_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    font_mono_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    font_italic_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique >>")

    page_ids = []
    stream_entries = []
    font_refs = {"bold": "/F2", "mono": "/F3", "italic": "/F4"}

    for scene in scenes or []:
        ops = []
        for x, y_top, w, h, fill, stroke, lw in scene.rects:
            y_bot = PAGE_H - (y_top + h)
            if fill:
                ops.append(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
            if stroke:
                ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG {lw:.2f} w")
            mode = "B" if (fill and stroke) else ("f" if fill else "S")
            ops.append(f"{x:.2f} {y_bot:.2f} {w:.2f} {h:.2f} re {mode}")

        for x, y_top, label, fg, bg, width, height in scene.badges:
            y_bot = PAGE_H - (y_top + height)
            escaped = _escape_pdf_text(label)
            tx = x + 6.0
            ty = PAGE_H - y_top - 10.5
            ops.append(
                f"{bg[0]:.3f} {bg[1]:.3f} {bg[2]:.3f} rg {fg[0]:.3f} {fg[1]:.3f} {fg[2]:.3f} RG 0.60 w "
                f"{x:.2f} {y_bot:.2f} {width:.2f} {height:.2f} re B "
                f"BT /F2 7.5 Tf {fg[0]:.3f} {fg[1]:.3f} {fg[2]:.3f} rg {tx:.2f} {ty:.2f} Td ({escaped}) Tj ET"
            )

        for x, y_top, checked in scene.checkboxes:
            size = 9.5
            y_bot = PAGE_H - (y_top + size)
            if checked:
                ops.append(
                    f"0.110 0.480 0.270 rg 0.110 0.480 0.270 RG 0.70 w {x:.2f} {y_bot:.2f} {size:.2f} {size:.2f} re B "
                    f"1.000 1.000 1.000 RG 1.30 w "
                    f"{x + 2.0:.2f} {PAGE_H - (y_top + 5.2):.2f} m "
                    f"{x + 4.0:.2f} {PAGE_H - (y_top + 7.3):.2f} l "
                    f"{x + 7.5:.2f} {PAGE_H - (y_top + 2.4):.2f} l S"
                )
            else:
                ops.append(f"1.000 1.000 1.000 rg 0.550 0.600 0.660 RG 0.70 w {x:.2f} {y_bot:.2f} {size:.2f} {size:.2f} re B")

        for x, y_top, pct, width, height in scene.bars:
            y_bot = PAGE_H - (y_top + height)
            ops.append(f"0.910 0.930 0.960 rg 0.760 0.800 0.850 RG 0.50 w {x:.2f} {y_bot:.2f} {width:.2f} {height:.2f} re B")
            if pct > 0:
                fill_w = max(2.0, width * (pct / 100.0))
                bar_rgb = (0.110, 0.480, 0.270) if pct >= 100 else (0.580, 0.140, 0.360)
                ops.append(f"{bar_rgb[0]:.3f} {bar_rgb[1]:.3f} {bar_rgb[2]:.3f} rg {x:.2f} {y_bot:.2f} {fill_w:.2f} {height:.2f} re f")

        for x1, y1_top, x2, y2_top, color, lw in scene.lines:
            ops.append(
                f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {lw:.2f} w "
                f"{x1:.2f} {PAGE_H - y1_top:.2f} m {x2:.2f} {PAGE_H - y2_top:.2f} l S"
            )

        for x, y_top, value, font_key, size, color in scene.texts:
            text_str = str(value or "")
            font_ref = font_refs.get(font_key, "/F1")
            y_base = PAGE_H - y_top - (size * 0.82)
            text_x = x

            if text_str.startswith("• "):
                ops.append(_pdf_bullet_ops(x, y_top, size, color))
                text_str = text_str[2:]
                text_x = x + (size * 0.40) + 6.0
            elif text_str == "•":
                ops.append(_pdf_bullet_ops(x, y_top, size, color))
                continue

            escaped = _escape_pdf_text(text_str)
            if escaped:
                ops.append(
                    f"BT {font_ref} {size:.2f} Tf "
                    f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg "
                    f"{text_x:.2f} {y_base:.2f} Td ({escaped}) Tj ET"
                )

        stream_data = ("\n".join(ops) + "\n").encode("latin-1", errors="replace")
        stream_id = add_obj(f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii") + stream_data + b"endstream")
        stream_entries.append(stream_id)

    pages_id = len(objects) + len(stream_entries) + 1
    font_res = (
        f"/F1 {font_reg_id} 0 R /F2 {font_bold_id} 0 R "
        f"/F3 {font_mono_id} 0 R /F4 {font_italic_id} 0 R"
    )
    for stream_id in stream_entries:
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
            f"/Resources << /Font << {font_res} >> >> "
            f"/Contents {stream_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    actual_pages_id = add_obj(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii"))
    assert actual_pages_id == pages_id
    catalog_id = add_obj(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii"))

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_id, body in objects:
        offsets.append(len(buf))
        buf.extend(f"{obj_id} 0 obj\n".encode("ascii") + body + b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )

    with open(output_path, "wb") as f:
        f.write(buf)


def _write_a4_pdf_sections(sections, output_path, scope_label="All Tasks", generated_at=None):
    scenes = build_a4_pdf_scenes(sections, scope_label=scope_label, generated_at=generated_at)
    write_scenes_to_pdf(scenes, output_path)
    return scenes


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
    # Paginated A4 canvas preview for generated print scenes.
    SCALE = 0.95

    def __init__(self, parent, sections=None, scope_label="All Tasks", on_print=None, on_save_pdf=None):
        super().__init__(parent)
        self.withdraw()
        self.title("Print Preview")
        self.resizable(False, True)
        self.on_print = on_print
        self.on_save_pdf = on_save_pdf
        self._font_cache = {}
        self._generated_at = datetime.now().strftime("%d-%m-%Y %H:%M")

        self._sans_family = _resolve_tk_family(
            self, ("DejaVu Sans", "Liberation Sans", "Noto Sans", "Helvetica", "Arial"), "TkDefaultFont"
        )
        self._mono_family = _resolve_tk_family(
            self, ("DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", MONO_FONT[0], "Courier"), "TkFixedFont"
        )

        if sections is not None:
            self.scenes = build_a4_pdf_scenes(
                sections,
                scope_label=scope_label,
                measure_fn=lambda fk, sz, txt: self._get_tk_font(fk, sz).measure(txt) / self.SCALE,
                generated_at=self._generated_at,
            )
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
            nav_row, text="Print", command=self._on_print, width=12,
            state=tk.NORMAL if callable(self.on_print) else tk.DISABLED,
        )
        self.print_btn.pack(side=tk.RIGHT)
        self.save_pdf_btn = ttk.Button(
            nav_row, text="Save as PDF", command=self._on_save_pdf, width=14,
            state=tk.NORMAL if callable(self.on_save_pdf) else tk.DISABLED,
        )
        self.save_pdf_btn.pack(side=tk.RIGHT, padx=(0, 6))

        canvas_w = max(200, int(round(PAGE_W * self.SCALE)))
        canvas_h = max(200, int(round(PAGE_H * self.SCALE)))
        max_canvas_h = max(320, min(canvas_h, self.winfo_screenheight() - 170))

        canvas_frame = ttk.Frame(frame)
        canvas_frame.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(
            canvas_frame, width=canvas_w, height=max_canvas_h,
            background="#d0d5dd", highlightthickness=1, highlightbackground="#9aa4b2",
            scrollregion=(0, 0, canvas_w, canvas_h),
        )
        scroll = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        if canvas_h > max_canvas_h:
            scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self._render_page()

        ttk.Button(frame, text="Close", command=self.destroy, width=10).pack(anchor=tk.E, pady=(10, 0))
        for seq, cb in (
            ("<Left>", self._prev_page),
            ("<Prior>", self._prev_page),
            ("<Right>", self._next_page),
            ("<Next>", self._next_page),
            ("<Escape>", self.destroy),
        ):
            self.bind(seq, lambda _e, fn=cb: fn())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self.update_idletasks()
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

    def _get_tk_font(self, font_key, pt_size):
        key = (font_key, pt_size, self.SCALE)
        if key not in self._font_cache:
            px = max(8, int(round(pt_size * self.SCALE)))
            if font_key == "bold":
                spec = (self._sans_family, -px, "bold")
            elif font_key == "italic":
                spec = (self._sans_family, -px, "italic")
            elif font_key == "mono":
                spec = (self._mono_family, -px)
            else:
                spec = (self._sans_family, -px)
            self._font_cache[key] = tkfont.Font(root=self, font=spec)
        return self._font_cache[key]

    def _render_page(self):
        s = self.SCALE
        page_w, page_h = PAGE_W * s, PAGE_H * s
        self.canvas.delete("all")
        self.canvas.configure(scrollregion=(0, 0, page_w, page_h))
        self.canvas.create_rectangle(0, 0, page_w, page_h, fill="#ffffff", outline="")

        if not self.scenes:
            self.canvas.create_text(
                page_w * 0.5, page_h * 0.5, anchor=tk.CENTER,
                text="No pages to preview.", font=DIALOG_BOLD_FONT, fill="#4a5568",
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
            self.canvas.create_rectangle(
                x * s, y_top * s, (x + w) * s, (y_top + h) * s,
                fill=_rgb_to_hex(fill) if fill else "",
                outline=_rgb_to_hex(stroke) if stroke else "",
                width=max(1.0, lw * s) if stroke else 0,
            )

        for x1, y1_top, x2, y2_top, color, lw in scene.lines:
            self.canvas.create_line(
                x1 * s, y1_top * s, x2 * s, y2_top * s,
                fill=_rgb_to_hex(color), width=max(1.0, lw * s),
            )

        badge_font = self._get_tk_font("bold", 7.5)
        for x, y_top, label, fg, bg, width, height in scene.badges:
            bx1, by1, bx2, by2 = x * s, y_top * s, (x + width) * s, (y_top + height) * s
            self.canvas.create_rectangle(bx1, by1, bx2, by2, fill=_rgb_to_hex(bg), outline=_rgb_to_hex(fg), width=1)
            self.canvas.create_text((bx1 + bx2) * 0.5, (by1 + by2) * 0.5, anchor=tk.CENTER, text=str(label or ""), font=badge_font, fill=_rgb_to_hex(fg))

        for x, y_top, checked in scene.checkboxes:
            size = 9.5
            if checked:
                self.canvas.create_rectangle(x * s, y_top * s, (x + size) * s, (y_top + size) * s, fill="#1c7a45", outline="#1c7a45")
                self.canvas.create_line(
                    (x + 2.0) * s, (y_top + 5.2) * s, (x + 4.0) * s, (y_top + 7.3) * s, (x + 7.5) * s, (y_top + 2.4) * s,
                    fill="#ffffff", width=max(1.5, 1.4 * s),
                )
            else:
                self.canvas.create_rectangle(x * s, y_top * s, (x + size) * s, (y_top + size) * s, fill="#ffffff", outline="#8c99a8")

        for x, y_top, pct, width, height in scene.bars:
            self.canvas.create_rectangle(x * s, y_top * s, (x + width) * s, (y_top + height) * s, fill="#e8edf5", outline="#c2ccd9")
            if pct > 0:
                fill_w = max(2.0, width * (pct / 100.0))
                bar_hex = "#1c7a45" if pct >= 100 else "#94245c"
                self.canvas.create_rectangle(x * s, y_top * s, (x + fill_w) * s, (y_top + height) * s, fill=bar_hex, outline="")

        card_bounds = [
            (y_top * s, (y_top + h) * s, (x + w - 8.0) * s)
            for x, y_top, w, h, fill, _stroke, _lw in scene.rects
            if w > (CONTENT_W * 0.8) and fill == _COLOR_CARD_BG and h >= 28.0
        ]

        for idx, (x, y_top, value, font_key, size, color) in enumerate(scene.texts):
            text_str = str(value or "")
            tk_f = self._get_tk_font(font_key, size)
            draw_x, draw_y = x * s, y_top * s
            if idx not in scene.header_texts:
                max_x = next((right for top, bot, right in card_bounds if top <= draw_y <= bot), (PAGE_W - MARGIN_X) * s)
                if draw_x >= max_x:
                    continue
                avail_w = max_x - draw_x
                if tk_f.measure(text_str) > avail_w:
                    trimmed = text_str
                    while trimmed and tk_f.measure(trimmed + "…") > avail_w:
                        trimmed = trimmed[:-1]
                    text_str = (trimmed + "…") if trimmed else ""
                    if not text_str:
                        continue

            self.canvas.create_text(draw_x, draw_y, anchor=tk.NW, text=text_str, font=tk_f, fill=_rgb_to_hex(color))

        self.canvas.yview_moveto(0.0)


class PrintController:
    # Coordinates task queries, PDF export, preview dialogs, and system printing.
    def __init__(self, app):
        self.app = app

    def fetch_grouped_tasks_for_scope(self, scope="All"):
        is_all = scope == "All"
        folders_to_include = list(self.app.folders) if is_all else [scope]
        sql = "SELECT id, description, progress, priority, due_date, completed, folder, sort_order, more_info FROM tasks"
        if is_all:
            self.app.cursor.execute(f"{sql} ORDER BY sort_order ASC, id ASC")
        else:
            self.app.cursor.execute(f"{sql} WHERE folder = ? ORDER BY sort_order ASC, id ASC", (scope,))
        task_rows = self.app.cursor.fetchall()

        grouped = {f: [] for f in folders_to_include}
        for r in task_rows:
            fname = r[6] or "General"
            grouped.setdefault(fname, []).append(r)
            if fname not in folders_to_include:
                folders_to_include.append(fname)
        return is_all, folders_to_include, task_rows, grouped

    def build_pdf_sections_for_scope(self, scope="All"):
        is_all, folders_to_include, _rows, grouped = self.fetch_grouped_tasks_for_scope(scope)
        sections = [
            PdfFolderSection(
                folder=fname,
                tasks=[
                    PdfTaskItem(
                        description=str(t[1]), folder=fname, progress=int(t[2] or 0),
                        priority=str(t[3] or "Medium").capitalize(), due_date=str(t[4] or ""),
                        completed=bool(t[5]), more_info=str(t[8] or ""),
                    )
                    for t in grouped.get(fname, [])
                ],
            )
            for fname in folders_to_include
        ]
        return sections, ("All Tasks" if is_all else f"Folder: {scope}")

    def open_print_preview(self, scope):
        sections, scope_label = self.build_pdf_sections_for_scope(scope)
        preview = PrintPreviewDialog(
            self.app.root,
            sections=sections,
            scope_label=scope_label,
            on_print=lambda dlg, sc=scope: self.print_to_printer(sc, parent_win=dlg, scenes=dlg.scenes),
            on_save_pdf=lambda dlg, sc=scope: self.export_print_to_pdf(sc, parent_win=dlg, scenes=dlg.scenes),
        )
        return preview

    @staticmethod
    def _run_with_scope(dlg, callback):
        scope = dlg.get_scope()
        if scope:
            callback(scope, dlg)

    def open_print_dialog(self):
        from dialogs import ScopeSelectionDialog

        self.app._sync_folder_states()
        ScopeSelectionDialog(
            self.app.root,
            title=f"Print - {APP_TITLE_FULL}",
            heading=APP_TITLE_FULL,
            all_label="All Tasks",
            folder_label="Folder:",
            folders=self.app.folders,
            action_buttons=[
                ("Print Preview", 14, lambda dlg: self._run_with_scope(dlg, lambda sc, _d: self.open_print_preview(sc)), tk.LEFT),
                ("Save as PDF", 14, lambda dlg: self._run_with_scope(dlg, self.export_print_to_pdf), tk.LEFT),
                ("Print to Printer", 15, lambda dlg: self._run_with_scope(dlg, self.print_to_printer), tk.LEFT),
                ("Close", 9, lambda dlg: dlg.destroy(), tk.RIGHT),
            ],
        )

    def _resolve_scenes(self, scope, scenes=None):
        if scenes is not None:
            return scenes
        sections, scope_label = self.build_pdf_sections_for_scope(scope)
        return build_a4_pdf_scenes(sections, scope_label=scope_label)

    def export_print_to_pdf(self, scope="All", parent_win=None, scenes=None):
        from dialogs import StatusDialog

        target = parent_win or self.app.root
        path = filedialog.asksaveasfilename(
            parent=target,
            initialdir=get_documents_dir(),
            initialfile=f"todo_print_{_scope_suffix(scope)}.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            title="Save Print Output as PDF",
        )
        if not path:
            return
        abs_path = os.path.abspath(path)
        try:
            resolved_scenes = self._resolve_scenes(scope, scenes=scenes)
            write_scenes_to_pdf(resolved_scenes, abs_path)
            StatusDialog(target, "Print to PDF", "PDF has been created correctly.", f"Saved A4 PDF to: {abs_path}", False)
        except Exception as e:
            StatusDialog(target, "Print to PDF", "PDF could not be created.", f"Target: {abs_path}\nReason: {e}", True)

    def print_to_printer(self, scope="All", parent_win=None, scenes=None):
        from dialogs import StatusDialog

        target = parent_win or self.app.root
        suffix = _scope_suffix(scope)
        target_label = "All Tasks" if scope == "All" else scope
        if is_flatpak() and not (shutil.which("lp") or shutil.which("lpr")):
            StatusDialog(
                target, "Print to Printer", "Direct printing is unavailable in Flatpak.",
                "Use 'Save as PDF' and print the PDF from your system viewer.", True,
            )
            return
        temp_dir = None
        if is_flatpak():
            temp_dir = os.path.join(get_data_dir(), "tmp_prints")
            os.makedirs(temp_dir, exist_ok=True)
        tmp_fd, pdf_path = tempfile.mkstemp(suffix=".pdf", prefix=f"todo_print_{suffix}_", dir=temp_dir)
        os.close(tmp_fd)
        if not is_flatpak() and hasattr(self.app, "_register_temp_file"):
            self.app._register_temp_file(pdf_path)
        try:
            resolved_scenes = self._resolve_scenes(scope, scenes=scenes)
            write_scenes_to_pdf(resolved_scenes, pdf_path)
            if sys.platform.startswith("win"):
                os.startfile(pdf_path, "print")
            else:
                cmd = shutil.which("lp") or shutil.which("lpr")
                if not cmd:
                    raise RuntimeError("No system print command ('lp' or 'lpr') found.")
                args = [cmd, "-o", "media=A4", pdf_path] if os.path.basename(cmd) == "lp" else [cmd, pdf_path]
                subprocess.run(args, check=True, timeout=30)
            StatusDialog(target, "Print to Printer", f"Sent {target_label} to printer successfully", "", False)
        except Exception as e:
            StatusDialog(target, "Print to Printer", "Could not print directly to printer.", f"Reason: {e}", True)