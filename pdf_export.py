# The Todoist - Styled A4 PDF exporter (zero external dependencies)
# Copyright (C) 2026 Kira Herdman
# SPDX-License-Identifier: GPL-3.0-or-later

from dataclasses import dataclass, field
from datetime import datetime
import textwrap

from config_utils import (
    A4_CHAR_WIDTH,
    A4_LINES_PER_PAGE,
    APP_TITLE_FULL,
    DATE_FORMAT,
    normalize_date_str,
)

# A4 in PDF points (595 x 842)
PAGE_W = 595.0
PAGE_H = 842.0
MARGIN_X = 40.0
TOP_MARGIN = 38.0
BOTTOM_MARGIN = 44.0
CONTENT_W = PAGE_W - (2 * MARGIN_X)

HEADER_HEIGHT = 48.0
HEADER_GAP = 14.0
BODY_TOP_Y = TOP_MARGIN + HEADER_HEIGHT + HEADER_GAP
MAX_BODY_Y = PAGE_H - BOTTOM_MARGIN - 20.0

DESC_LINE_H = 12.8
NOTE_LINE_H = 11.4
CARD_PAD_TOP = 8.0
CARD_PAD_BOTTOM = 8.0
CARD_GAP = 7.0
META_BLOCK_H = 22.0
NOTE_DIVIDER_H = 10.0  # space above divider + divider + gap before note text


@dataclass
class PdfTaskItem:
    description: str
    progress: int = 0
    priority: str = "Medium"
    due_date: str = ""
    completed: int = 0
    more_info: str = ""


@dataclass
class PdfFolderSection:
    name: str
    tasks: list


@dataclass
class PageScene:
    page_num: int
    total_pages: int
    generated_str: str
    rects: list = field(default_factory=list)       # (x, y_top, w, h, fill, stroke, lw)
    lines: list = field(default_factory=list)       # (x1, y1_top, x2, y2_top, color, lw)
    texts: list = field(default_factory=list)       # (x, y_top, value, font_key, size, color)
    badges: list = field(default_factory=list)      # (x, y_top, label, fg, bg, width, height)
    checkboxes: list = field(default_factory=list)  # (x, y_top, checked)
    bars: list = field(default_factory=list)        # (x, y_top, pct, width, height)


def _pdf_escape(text):
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u00a3": "GBP ",
        "\u20ac": "EUR ",
        "\u00a9": "(c)",
        "\t": "    ",
    }
    s = str(text)
    for k, v in replacements.items():
        s = s.replace(k, v)
    safe = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in s)
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _rgb(r, g, b):
    return f"{r:.3f} {g:.3f} {b:.3f}"


def _wrap_text(text, max_chars, initial_indent="", subsequent_indent=""):
    if not text:
        return []
    lines = []
    raw_lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for para in raw_lines:
        if para == "":
            lines.append("")
            continue
        wrapped = textwrap.wrap(
            para,
            width=max(12, max_chars),
            initial_indent=initial_indent,
            subsequent_indent=subsequent_indent,
            break_long_words=True,
            break_on_hyphens=True,
        )
        lines.extend(wrapped or [""])
    return lines


def wrap_line_to_a4(text, initial_indent="", subsequent_indent=""):
    """Keep compatibility with text report helpers."""
    if not text:
        return [initial_indent] if initial_indent else [""]
    return (
        textwrap.wrap(
            text,
            width=A4_CHAR_WIDTH,
            initial_indent=initial_indent,
            subsequent_indent=subsequent_indent,
            break_long_words=True,
            break_on_hyphens=True,
        )
        or [initial_indent]
    )


def _priority_colors(priority_str):
    p = (priority_str or "").strip().lower()
    if p == "high":
        return (0.76, 0.14, 0.16), (0.99, 0.93, 0.93)
    if p == "low":
        return (0.24, 0.42, 0.56), (0.92, 0.95, 0.98)
    return (0.72, 0.42, 0.04), (1.00, 0.96, 0.89)


class _SceneBuilder:
    """Builds top-down A4 page coordinates (y_top in [0, PAGE_H]) shared by PDF and Canvas."""

    def __init__(self, page_num, generated_str):
        self.scene = PageScene(page_num=page_num, total_pages=1, generated_str=generated_str)

    def rect(self, x, y_top, w, h, fill=None, stroke=None, lw=0.75):
        self.scene.rects.append((x, y_top, w, h, fill, stroke, lw))

    def line(self, x1, y1_top, x2, y2_top, color=(0.82, 0.85, 0.89), lw=0.6):
        self.scene.lines.append((x1, y1_top, x2, y2_top, color, lw))

    def text(self, x, y_top, value, font_key="regular", size=9.5, color=(0.12, 0.14, 0.18)):
        self.scene.texts.append((x, y_top, str(value), font_key, size, color))

    def badge(self, x, y_top, label, fg, bg, width, height=14):
        self.scene.badges.append((x, y_top, str(label), fg, bg, width, height))

    def checkbox(self, x, y_top, checked):
        self.scene.checkboxes.append((x, y_top, bool(checked)))

    def progress_bar(self, x, y_top, pct, width=64, height=6.5):
        self.scene.bars.append((x, y_top, max(0, min(100, int(pct or 0))), width, height))


def _draw_header(builder, title, subtitle, stats_text):
    banner_y = TOP_MARGIN
    builder.rect(MARGIN_X, banner_y, CONTENT_W, HEADER_HEIGHT, fill=(0.11, 0.20, 0.34), stroke=None)
    builder.rect(MARGIN_X, banner_y, 5.0, HEADER_HEIGHT, fill=(0.95, 0.68, 0.12), stroke=None)

    builder.text(MARGIN_X + 16, banner_y + 10.0, title, font_key="bold", size=14.0, color=(1, 1, 1))
    builder.text(MARGIN_X + 16, banner_y + 29.0, subtitle, font_key="regular", size=8.5, color=(0.82, 0.88, 0.95))

    if stats_text:
        right_x = PAGE_W - MARGIN_X - 12 - (len(stats_text) * 4.5)
        builder.text(max(MARGIN_X + 240, right_x), banner_y + 19.0, stats_text, font_key="bold", size=8.5, color=(0.98, 0.86, 0.50))
    return banner_y + HEADER_HEIGHT + HEADER_GAP


def _draw_footer(scene, page_num, total_pages, generated_str):
    scene.page_num = page_num
    scene.total_pages = total_pages
    footer_line_y = PAGE_H - BOTTOM_MARGIN + 2.0
    footer_text_y = PAGE_H - BOTTOM_MARGIN + 14.0
    scene.lines.append((MARGIN_X, footer_line_y, PAGE_W - MARGIN_X, footer_line_y, (0.82, 0.85, 0.89), 0.6))
    scene.texts.append((MARGIN_X, footer_text_y, f"Generated: {generated_str}", "regular", 8.0, (0.45, 0.49, 0.55)))
    footer_right = f"Page {page_num} of {total_pages}"
    scene.texts.append(
        (PAGE_W - MARGIN_X - (len(footer_right) * 4.4), footer_text_y, footer_right, "regular", 8.0, (0.45, 0.49, 0.55))
    )


def _draw_folder_banner(builder, y_top, folder_name, task_count):
    h = 22.0
    builder.rect(MARGIN_X, y_top, CONTENT_W, h, fill=(0.93, 0.95, 0.98), stroke=(0.76, 0.82, 0.90), lw=0.6)
    builder.rect(MARGIN_X, y_top, 4.0, h, fill=(0.13, 0.40, 0.72), stroke=None)
    builder.text(MARGIN_X + 12, y_top + 5.5, folder_name, font_key="bold", size=10.2, color=(0.11, 0.20, 0.34))
    count_label = f"{task_count} {'task' if task_count == 1 else 'tasks'}"
    builder.text(
        PAGE_W - MARGIN_X - 10 - (len(count_label) * 4.7),
        y_top + 6.5,
        count_label,
        font_key="regular",
        size=8.5,
        color=(0.36, 0.42, 0.50),
    )
    return y_top + h + 7.0


def _card_height(desc_lines, note_lines, include_meta=True):
    desc_h = len(desc_lines) * DESC_LINE_H
    meta_h = META_BLOCK_H if include_meta else 0.0
    note_h = (NOTE_DIVIDER_H + (len(note_lines) * NOTE_LINE_H)) if note_lines else 0.0
    return CARD_PAD_TOP + desc_h + meta_h + note_h + CARD_PAD_BOTTOM


def _draw_task_card(builder, y_top, task, desc_lines, note_lines, card_h, include_meta=True, is_continuation=False):
    is_done = int(task.completed or 0) == 1

    builder.rect(MARGIN_X, y_top, CONTENT_W, card_h, fill=(1, 1, 1), stroke=(0.84, 0.87, 0.91), lw=0.6)
    accent = (0.18, 0.60, 0.36) if is_done else _priority_colors(task.priority)[0]
    builder.rect(MARGIN_X, y_top, 3.5, card_h, fill=accent, stroke=None)

    left_x = MARGIN_X + 12.0
    cur_y = y_top + CARD_PAD_TOP

    if include_meta:
        builder.checkbox(left_x, cur_y + 1.0, is_done)
        desc_color = (0.42, 0.46, 0.52) if is_done else (0.11, 0.13, 0.17)
        for i, line in enumerate(desc_lines):
            builder.text(left_x + 16.0, cur_y + (i * DESC_LINE_H), line, font_key="bold", size=9.8, color=desc_color)

        meta_y = cur_y + (len(desc_lines) * DESC_LINE_H) + 4.0
        p_fg, p_bg = _priority_colors(task.priority)
        p_label = (task.priority or "Medium").upper()
        p_w = max(48.0, (len(p_label) * 5.6) + 10.0)
        builder.badge(left_x + 16.0, meta_y, p_label, p_fg, p_bg, width=p_w, height=13.5)

        bar_x = left_x + 16.0 + p_w + 10.0
        builder.progress_bar(bar_x, meta_y + 3.5, task.progress, width=64, height=6.5)
        builder.text(
            bar_x + 70.0,
            meta_y + 2.0,
            f"{int(task.progress or 0)}%",
            font_key="regular",
            size=8.3,
            color=(0.30, 0.34, 0.40),
        )

        try:
            due_fmt = normalize_date_str(task.due_date) if task.due_date else "-"
        except ValueError:
            due_fmt = task.due_date or "-"
        builder.text(
            bar_x + 106.0, meta_y + 2.0, f"Due: {due_fmt}", font_key="regular", size=8.5, color=(0.25, 0.29, 0.35)
        )

        status_label = "DONE" if is_done else "OPEN"
        s_fg = (0.11, 0.48, 0.27) if is_done else (0.34, 0.39, 0.46)
        s_bg = (0.90, 0.97, 0.93) if is_done else (0.94, 0.95, 0.97)
        builder.badge(PAGE_W - MARGIN_X - 58.0, meta_y, status_label, s_fg, s_bg, width=46, height=13.5)

        note_start_y = meta_y + 18.0
    else:
        for i, line in enumerate(desc_lines):
            builder.text(left_x, cur_y + (i * DESC_LINE_H), line, font_key="bold", size=9.2, color=(0.25, 0.30, 0.38))
        note_start_y = cur_y + (len(desc_lines) * DESC_LINE_H) + 2.0

    # Only draw the notes box divider & text when non-empty notes exist.
    if note_lines:
        div_y = note_start_y
        text_x = left_x + (16.0 if include_meta else 0.0)
        builder.line(text_x, div_y, PAGE_W - MARGIN_X - 12.0, div_y, color=(0.88, 0.90, 0.93), lw=0.5)
        note_y = div_y + 4.0
        for i, line in enumerate(note_lines):
            builder.text(text_x, note_y + (i * NOTE_LINE_H), line, font_key="mono", size=8.4, color=(0.28, 0.32, 0.38))

    return y_top + card_h + CARD_GAP


def _max_note_lines_for_height(available_h, desc_lines, include_meta=True):
    base_h = (
        CARD_PAD_TOP
        + (len(desc_lines) * DESC_LINE_H)
        + (META_BLOCK_H if include_meta else 0.0)
        + NOTE_DIVIDER_H
        + CARD_PAD_BOTTOM
    )
    rem = available_h - base_h
    return max(0, int(rem // NOTE_LINE_H))


def build_a4_pdf_scenes(sections, scope_label="All Tasks"):
    """Build identical A4 PageScene objects for both PDF export and Print Preview."""
    generated_str = datetime.now().strftime(f"{DATE_FORMAT} %H:%M")
    total_tasks = sum(len(sec.tasks) for sec in sections)
    done_tasks = sum(1 for sec in sections for t in sec.tasks if int(t.completed or 0) == 1)

    builders = []
    builder = _SceneBuilder(1, generated_str)
    y = _draw_header(builder, APP_TITLE_FULL, f"Scope: {scope_label}", f"{total_tasks} tasks  |  {done_tasks} done")

    def new_page(subtitle_suffix="(continued)", folder_name=None, folder_count=0):
        nonlocal builder, y
        builders.append(builder)
        builder = _SceneBuilder(len(builders) + 1, generated_str)
        y = _draw_header(builder, APP_TITLE_FULL, f"Scope: {scope_label} {subtitle_suffix}", None)
        if folder_name is not None:
            y = _draw_folder_banner(builder, y, folder_name, folder_count)

    for sec in sections:
        if y + 56.0 > MAX_BODY_Y:
            new_page()

        y = _draw_folder_banner(builder, y, sec.name, len(sec.tasks))

        if not sec.tasks:
            builder.text(MARGIN_X + 12.0, y + 2.0, "No tasks in this folder.", font_key="mono", size=9.0, color=(0.48, 0.52, 0.58))
            y += 26.0
            continue

        for task in sec.tasks:
            desc_lines = _wrap_text(task.description, max_chars=82) or [""]
            note_raw = (task.more_info or "").strip()
            note_lines = _wrap_text(note_raw, max_chars=92) if note_raw else []

            card_h = _card_height(desc_lines, note_lines, include_meta=True)

            # Move to a new page if the full card does not fit on the current page.
            if y + card_h > MAX_BODY_Y:
                full_page_body = MAX_BODY_Y - (BODY_TOP_Y + 29.0)
                if card_h <= full_page_body:
                    new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))
                elif y > BODY_TOP_Y + 40.0:
                    new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))

            # Render the card, splitting oversized notes cleanly across pages if needed.
            remaining_notes = list(note_lines)
            first_chunk = True
            while remaining_notes or first_chunk:
                avail_h = MAX_BODY_Y - y
                if first_chunk:
                    full_h = _card_height(desc_lines, remaining_notes, include_meta=True)
                    if full_h <= avail_h:
                        y = _draw_task_card(
                            builder, y, task, desc_lines, remaining_notes, full_h, include_meta=True
                        )
                        break

                    if not remaining_notes:
                        new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))
                        continue

                    take = _max_note_lines_for_height(avail_h, desc_lines, include_meta=True)
                    if take <= 0:
                        new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))
                        continue

                    chunk = remaining_notes[:take]
                    remaining_notes = remaining_notes[take:]
                    chunk_h = _card_height(desc_lines, chunk, include_meta=True)
                    y = _draw_task_card(builder, y, task, desc_lines, chunk, chunk_h, include_meta=True)
                    first_chunk = False
                    new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))
                else:
                    cont_header = _wrap_text(f"{task.description} (notes cont.)", max_chars=86) or ["Notes (cont.)"]
                    full_h = _card_height(cont_header, remaining_notes, include_meta=False)
                    if full_h <= avail_h:
                        y = _draw_task_card(
                            builder,
                            y,
                            task,
                            cont_header,
                            remaining_notes,
                            full_h,
                            include_meta=False,
                            is_continuation=True,
                        )
                        break

                    take = _max_note_lines_for_height(avail_h, cont_header, include_meta=False)
                    if take <= 0:
                        new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))
                        continue

                    chunk = remaining_notes[:take]
                    remaining_notes = remaining_notes[take:]
                    chunk_h = _card_height(cont_header, chunk, include_meta=False)
                    y = _draw_task_card(
                        builder,
                        y,
                        task,
                        cont_header,
                        chunk,
                        chunk_h,
                        include_meta=False,
                        is_continuation=True,
                    )
                    new_page(folder_name=f"{sec.name} (cont.)", folder_count=len(sec.tasks))

    builders.append(builder)
    scenes = [b.scene for b in builders]
    total_pages = len(scenes)
    for idx, scene in enumerate(scenes, start=1):
        _draw_footer(scene, idx, total_pages, generated_str)
    return scenes


def _scene_to_pdf_bytes(scene):
    font_map = {"regular": "/F1", "bold": "/F2", "mono": "/F3"}
    ops = []

    def to_pdf_y(y_top):
        return PAGE_H - y_top

    for x, y_top, w, h, fill, stroke, lw in scene.rects:
        y_bot = PAGE_H - (y_top + h)
        cmds = ["q"]
        if fill:
            cmds.append(f"{_rgb(*fill)} rg")
        if stroke:
            cmds.append(f"{lw:.2f} w")
            cmds.append(f"{_rgb(*stroke)} RG")
        cmds.append(f"{x:.2f} {y_bot:.2f} {w:.2f} {h:.2f} re")
        if fill and stroke:
            cmds.append("B")
        elif fill:
            cmds.append("f")
        elif stroke:
            cmds.append("S")
        cmds.append("Q")
        ops.append(" ".join(cmds))

    for x1, y1_top, x2, y2_top, color, lw in scene.lines:
        ops.append(
            f"q {lw:.2f} w {_rgb(*color)} RG "
            f"{x1:.2f} {to_pdf_y(y1_top):.2f} m {x2:.2f} {to_pdf_y(y2_top):.2f} l S Q"
        )

    for x, y_top, value, font_key, size, color in scene.texts:
        y_base = to_pdf_y(y_top + (size * 0.85))
        escaped = _pdf_escape(value)
        ops.append(
            f"BT {font_map.get(font_key, '/F1')} {size:.2f} Tf {_rgb(*color)} rg "
            f"1 0 0 1 {x:.2f} {y_base:.2f} Tm ({escaped}) Tj ET"
        )

    for x, y_top, label, fg, bg, width, height in scene.badges:
        y_bot = PAGE_H - (y_top + height)
        ops.append(
            f"q {_rgb(*bg)} rg {0.5:.2f} w {_rgb(*fg)} RG "
            f"{x:.2f} {y_bot:.2f} {width:.2f} {height:.2f} re B Q"
        )
        escaped = _pdf_escape(label)
        ops.append(
            f"BT /F2 7.50 Tf {_rgb(*fg)} rg "
            f"1 0 0 1 {x + 5.0:.2f} {y_bot + 3.8:.2f} Tm ({escaped}) Tj ET"
        )

    for x, y_top, checked in scene.checkboxes:
        size = 9.5
        y_bot = PAGE_H - (y_top + size)
        if checked:
            ops.append(
                f"q {0.11:.3f} {0.48:.3f} {0.27:.3f} rg {0.8:.2f} w {0.11:.3f} {0.48:.3f} {0.27:.3f} RG "
                f"{x:.2f} {y_bot:.2f} {size:.2f} {size:.2f} re B Q"
            )
            ops.append(
                f"q 1.4 w 1 1 1 RG "
                f"{x + 2.0:.2f} {y_bot + 4.4:.2f} m "
                f"{x + 4.0:.2f} {y_bot + 2.3:.2f} l "
                f"{x + 7.5:.2f} {y_bot + 7.2:.2f} l S Q"
            )
        else:
            ops.append(
                f"q 1 1 1 rg {0.8:.2f} w {0.55:.3f} {0.60:.3f} {0.66:.3f} RG "
                f"{x:.2f} {y_bot:.2f} {size:.2f} {size:.2f} re B Q"
            )

    for x, y_top, pct, width, height in scene.bars:
        y_bot = PAGE_H - (y_top + height)
        ops.append(
            f"q {0.91:.3f} {0.93:.3f} {0.96:.3f} rg {0.5:.2f} w {0.76:.3f} {0.80:.3f} {0.86:.3f} RG "
            f"{x:.2f} {y_bot:.2f} {width:.2f} {height:.2f} re B Q"
        )
        if pct > 0:
            fill_w = max(2.0, width * (pct / 100.0))
            bar_color = (0.11, 0.48, 0.27) if pct == 100 else (0.13, 0.40, 0.72)
            ops.append(f"q {_rgb(*bar_color)} rg {x:.2f} {y_bot:.2f} {fill_w:.2f} {height:.2f} re f Q")

    return ("\n".join(ops) + "\n").encode("latin-1", errors="replace")


def write_a4_pdf_sections(pdf_path, sections, scope_label="All Tasks"):
    """Render structured PdfFolderSection items into a styled A4 PDF."""
    scenes = build_a4_pdf_scenes(sections, scope_label=scope_label)
    page_streams = [_scene_to_pdf_bytes(scene) for scene in scenes]
    _write_pdf_document(pdf_path, page_streams)


def write_a4_pdf(pdf_path, lines):
    """Backwards-compatible plain-lines A4 PDF writer with styled header/footer."""
    generated_str = datetime.now().strftime(f"{DATE_FORMAT} %H:%M")
    line_pages = [lines[i : i + A4_LINES_PER_PAGE] for i in range(0, max(1, len(lines)), A4_LINES_PER_PAGE)]
    scenes = []

    for idx, page_lines in enumerate(line_pages, start=1):
        builder = _SceneBuilder(idx, generated_str)
        y = _draw_header(builder, APP_TITLE_FULL, "Print Export", None)
        for line in page_lines:
            if y > PAGE_H - BOTTOM_MARGIN - 12.0:
                break
            builder.text(MARGIN_X, y, line, font_key="mono", size=8.5, color=(0.15, 0.17, 0.21))
            y += 12.2
        _draw_footer(builder.scene, idx, len(line_pages), generated_str)
        scenes.append(builder.scene)

    _write_pdf_document(pdf_path, [_scene_to_pdf_bytes(s) for s in scenes])


def _write_pdf_document(pdf_path, page_streams):
    objects = [
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        "3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        "4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n",
        "5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>\nendobj\n",
    ]
    next_obj = 6
    remapped = []
    for stream_bytes in page_streams:
        p_num, c_num = next_obj, next_obj + 1
        next_obj += 2
        remapped.append((p_num, c_num, stream_bytes))

    kids = " ".join(f"{p} 0 R" for p, _, _ in remapped)
    objects.insert(1, f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(remapped)} >>\nendobj\n")

    for p_num, c_num, stream_bytes in remapped:
        objects.append(
            f"{p_num} 0 obj\n"
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {int(PAGE_W)} {int(PAGE_H)}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> "
            f"/Contents {c_num} 0 R >>\nendobj\n"
        )
        objects.append(f"{c_num} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n")
        objects.append(stream_bytes)
        objects.append(b"\nendstream\nendobj\n")

    pdf_parts = [b"%PDF-1.4\n"]
    offset = len(pdf_parts[0])
    obj_offsets = {}

    for item in objects:
        if isinstance(item, str) and " 0 obj\n" in item:
            obj_offsets[int(item.split(" 0 obj\n", 1)[0])] = offset
        chunk = item.encode("latin-1", errors="replace") if isinstance(item, str) else item
        pdf_parts.append(chunk)
        offset += len(chunk)

    total_objs = max(obj_offsets) + 1
    xref = [f"xref\n0 {total_objs}\n", "0000000000 65535 f \n"]
    xref.extend(f"{obj_offsets.get(i, 0):010d} 0000n \n" for i in range(1, total_objs))
    trailer = f"trailer\n<< /Size {total_objs} /Root 1 0 R >>\nstartxref\n{offset}\n%%EOF\n"

    with open(pdf_path, "wb") as f:
        for part in pdf_parts:
            f.write(part)
        for line in xref:
            f.write(line.encode("latin-1"))
        f.write(trailer.encode("latin-1"))