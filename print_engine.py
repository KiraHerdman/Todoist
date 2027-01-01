# The Todoist — Copyright (C) 2026 Kira Herdman — GPLv3

import html
import os
import shutil
import subprocess
import sys
import tempfile
from tkinter import filedialog
from urllib.parse import quote

from config_utils import (
    APP_TITLE_FULL,
    DATE_FORMAT,
    format_bytes_human,
    get_data_dir,
    get_documents_dir,
    normalize_date_str,
    open_file_externally,
    parse_display_or_iso_date,
)
from dialogs import ProgressDialog, StatusDialog

try:
    from dialogs import PrintOptionsDialog as _PrintOptionsDialog
except ImportError:
    _PrintOptionsDialog = None


class PrintController:
    # Handles task filtering, HTML/PDF report rendering, and printing.
    def __init__(self, app):
        self.app = app

    def _get_cursor(self):
        db = getattr(self.app, "db", None)
        if db is not None and getattr(db, "cursor", None) is not None:
            return db.cursor
        return getattr(self.app, "cursor", None)

    def _get_folders(self):
        folders = getattr(self.app, "folders", None)
        if folders is not None:
            return list(folders)
        folder_order = getattr(self.app, "_folder_order", None)
        if folder_order is not None:
            return list(folder_order)
        db = getattr(self.app, "db", None)
        if db is not None:
            if hasattr(db, "get_folders"):
                return list(db.get_folders())
            if hasattr(db, "load_folders"):
                return list(db.load_folders())
        return ["General", "Complete"]

    def _get_current_folder(self):
        val = getattr(self.app, "current_folder_filter", None)
        if val is not None:
            return val
        return getattr(self.app, "current_folder", "All")

    def _sync_folder_states(self):
        sync_fn = getattr(self.app, "_sync_folder_states", None)
        if callable(sync_fn):
            sync_fn()

    def _register_temp_file(self, path):
        track_fn = getattr(self.app, "_track_temp_file", None)
        if callable(track_fn):
            track_fn(path)
            return
        reg_fn = getattr(self.app, "_register_temp_file", None)
        if callable(reg_fn):
            reg_fn(path)

    def _get_print_temp_dir(self):
        temp_dir = os.path.join(get_data_dir(), "tmp_prints")
        os.makedirs(temp_dir, exist_ok=True)
        return temp_dir

    def _safe_date_sort_key(self, date_str):
        if not date_str:
            return (1, 9999, 12, 31)
        try:
            dt = parse_display_or_iso_date(date_str)
            return (0, dt.year, dt.month, dt.day)
        except Exception:
            return (1, 9999, 12, 31)

    def _priority_sort_key(self, prio):
        order = {"High": 0, "Medium": 1, "Low": 2}
        return order.get((prio or "").strip(), 3)

    def _task_matches_filters(self, task, opts):
        # task tuple: (id, desc, progress, priority, due_date, completed, folder, [sort_order], [more_info], [att_count])
        completed = int(task[5] or 0)
        progress = int(task[2] or 0)
        priority = (task[3] or "Medium").strip()
        due_date = (task[4] or "").strip()

        status_mode = opts.get("status_filter", "all")
        is_done = bool(completed or progress >= 100)
        if status_mode == "incomplete" and is_done:
            return False
        if status_mode == "completed" and not is_done:
            return False

        prio_filter = opts.get("priority_filter", "All")
        if prio_filter != "All" and priority != prio_filter:
            return False

        if opts.get("overdue_only"):
            key = self._safe_date_sort_key(due_date)
            if key[0] != 0 or is_done:
                return False
            from datetime import date
            dt = date(key[1], key[2], key[3])
            if dt >= date.today():
                return False

        from_str = (opts.get("date_from") or "").strip()
        to_str = (opts.get("date_to") or "").strip()
        if from_str or to_str:
            key = self._safe_date_sort_key(due_date)
            if key[0] != 0:
                return False
            from datetime import date
            task_dt = date(key[1], key[2], key[3])
            if from_str:
                try:
                    from_dt = parse_display_or_iso_date(from_str)
                    if task_dt < from_dt:
                        return False
                except Exception:
                    pass
            if to_str:
                try:
                    to_dt = parse_display_or_iso_date(to_str)
                    if task_dt > to_dt:
                        return False
                except Exception:
                    pass

        return True

    def _sort_tasks(self, tasks, sort_by):
        if sort_by == "due_date":
            return sorted(tasks, key=lambda t: (self._safe_date_sort_key(t[4]), self._priority_sort_key(t[3]), (t[1] or "").lower()))
        if sort_by == "priority":
            return sorted(tasks, key=lambda t: (self._priority_sort_key(t[3]), self._safe_date_sort_key(t[4]), (t[1] or "").lower()))
        if sort_by == "progress":
            return sorted(tasks, key=lambda t: (-(int(t[2] or 0)), (t[1] or "").lower()))
        if sort_by == "status":
            return sorted(tasks, key=lambda t: (0 if (t[5] or int(t[2] or 0) >= 100) else 1, (t[1] or "").lower()))
        if sort_by == "name":
            return sorted(tasks, key=lambda t: (t[1] or "").lower())
        return list(tasks)

    def _fetch_attachments_map(self, task_ids):
        cursor = self._get_cursor()
        if not task_ids or cursor is None:
            return {}
        placeholders = ",".join("?" for _ in task_ids)
        try:
            cursor.execute(
                f"SELECT task_id, id, filename, file_size "
                f"FROM task_attachments WHERE task_id IN ({placeholders}) ORDER BY id ASC",
                list(task_ids),
            )
            rows = cursor.fetchall()
        except Exception:
            return {}
        result = {}
        for tid, aid, filename, file_size in rows:
            result.setdefault(tid, []).append({
                "id": aid,
                "display_name": filename,
                "stored_name": filename,
                "mime_type": "",
                "size_bytes": file_size,
            })
        return result

    def fetch_grouped_tasks_for_scope(self, opts):
        cursor = self._get_cursor()
        if cursor is None:
            return [], {}, {}
        self._sync_folder_states()
        scope = opts.get("scope", "current_folder")
        selected_folders = list(opts.get("selected_folders") or [])
        current_folder = self._get_current_folder()
        all_folders = self._get_folders()

        if scope == "current_folder":
            if current_folder == "All":
                folders_to_include = [f for f in all_folders if f != "Complete"] + (["Complete"] if "Complete" in all_folders else [])
            else:
                folders_to_include = [current_folder]
        elif scope == "selected_folders":
            folders_to_include = [f for f in all_folders if f in selected_folders]
            for f in selected_folders:
                if f not in folders_to_include:
                    folders_to_include.append(f)
        else:
            folders_to_include = [f for f in all_folders if f != "Complete"] + (["Complete"] if "Complete" in all_folders else [])

        if not folders_to_include:
            folders_to_include = [current_folder] if current_folder != "All" else ["General"]

        grouped = {f: [] for f in folders_to_include}
        all_task_ids = []

        for folder in folders_to_include:
            try:
                cursor.execute(
                    "SELECT id, description, progress, priority, due_date, completed, folder, sort_order, more_info "
                    "FROM tasks WHERE folder=? ORDER BY sort_order ASC, id ASC",
                    (folder,),
                )
                rows = cursor.fetchall()
            except Exception:
                rows = []
            filtered = [r for r in rows if self._task_matches_filters(r, opts)]
            filtered = self._sort_tasks(filtered, opts.get("sort_by", "manual"))
            grouped[folder] = filtered
            for r in filtered:
                all_task_ids.append(r[0])

        attachments_map = self._fetch_attachments_map(all_task_ids) if opts.get("include_attachments") else {}
        return folders_to_include, grouped, attachments_map

    def _format_due_display(self, due_str):
        raw = (due_str or "").strip()
        if not raw:
            return "-"
        try:
            return normalize_date_str(raw)
        except Exception:
            return raw

    def _is_overdue(self, task):
        completed = int(task[5] or 0)
        progress = int(task[2] or 0)
        if completed or progress >= 100:
            return False
        key = self._safe_date_sort_key(task[4])
        if key[0] != 0:
            return False
        from datetime import date
        return date(key[1], key[2], key[3]) < date.today()

    def build_plain_text_report(self, folders_to_include, grouped, attachments_map, opts):
        lines = []
        title = (opts.get("title") or f"{APP_TITLE_FULL} — Task Report").strip()
        lines.append(title)
        lines.append("=" * len(title))
        from datetime import datetime
        lines.append(f"Generated: {datetime.now().strftime('%d-%m-%Y %H:%M')}")
        db_name = os.path.basename(getattr(self.app, "db_path", "") or "todo.db")
        lines.append(f"Database: {db_name}")
        lines.append("")

        total_tasks = sum(len(grouped.get(f, [])) for f in folders_to_include)
        done_tasks = sum(
            1 for f in folders_to_include for t in grouped.get(f, [])
            if (t[5] or int(t[2] or 0) >= 100)
        )
        lines.append(f"Summary: {total_tasks} task(s) | {done_tasks} completed | {total_tasks - done_tasks} open")
        lines.append("")

        for folder in folders_to_include:
            tasks = grouped.get(folder, [])
            if not tasks and not opts.get("include_empty_folders", False):
                continue
            lines.append(f"[{folder}] ({len(tasks)} task(s))")
            lines.append("-" * 60)
            if not tasks:
                lines.append("  (No matching tasks)")
                lines.append("")
                continue
            for idx, t in enumerate(tasks, 1):
                tid, desc, prog, prio, due, comp, _folder = t[:7]
                more_info = t[8] if len(t) > 8 else ""
                is_done = bool(comp or int(prog or 0) >= 100)
                mark = "[x]" if is_done else "[ ]"
                due_txt = self._format_due_display(due)
                over_txt = " OVERDUE" if self._is_overdue(t) else ""
                lines.append(f"  {idx}. {mark} {desc}  (Priority: {prio}, Progress: {prog}%, Due: {due_txt}{over_txt})")
                if opts.get("include_notes") and (more_info or "").strip():
                    for nline in (more_info or "").strip().splitlines():
                        lines.append(f"       Notes: {nline}")
                if opts.get("include_attachments"):
                    atts = attachments_map.get(tid, [])
                    if atts:
                        att_names = ", ".join(
                            f"{a['display_name']} ({format_bytes_human(a['size_bytes'])})" for a in atts
                        )
                        lines.append(f"       Attachments: {att_names}")
            lines.append("")

        return "\n".join(lines).strip() + "\n"

    def build_html_report(self, folders_to_include, grouped, attachments_map, opts):
        title = html.escape((opts.get("title") or f"{APP_TITLE_FULL} — Task Report").strip())
        from datetime import datetime
        gen_ts = html.escape(datetime.now().strftime("%d-%m-%Y %H:%M"))
        db_name = html.escape(os.path.basename(getattr(self.app, "db_path", "") or "todo.db"))
        landscape = bool(opts.get("landscape", False))
        compact = bool(opts.get("compact", False))
        page_size = "A4 landscape" if landscape else "A4 portrait"

        total_tasks = sum(len(grouped.get(f, [])) for f in folders_to_include)
        done_tasks = sum(
            1 for f in folders_to_include for t in grouped.get(f, [])
            if (t[5] or int(t[2] or 0) >= 100)
        )
        open_tasks = total_tasks - done_tasks

        pad_y = "4px" if compact else "8px"
        font_size = "11px" if compact else "13px"

        sections_html = []
        for folder in folders_to_include:
            tasks = grouped.get(folder, [])
            if not tasks and not opts.get("include_empty_folders", False):
                continue
            f_esc = html.escape(folder)
            rows_html = []
            if not tasks:
                rows_html.append(
                    '<tr><td colspan="5" class="empty">No matching tasks in this folder.</td></tr>'
                )
            else:
                for t in tasks:
                    tid, desc, prog, prio, due, comp, _folder = t[:7]
                    more_info = t[8] if len(t) > 8 else ""
                    is_done = bool(comp or int(prog or 0) >= 100)
                    overdue = self._is_overdue(t)
                    row_cls = "done" if is_done else ("overdue" if overdue else "")
                    check = "&#9745;" if is_done else "&#9744;"
                    prio_cls = f"prio-{(prio or 'Medium').lower()}"
                    due_txt = html.escape(self._format_due_display(due))
                    if overdue:
                        due_txt += ' <span class="badge-over">OVERDUE</span>'
                    prog_val = max(0, min(100, int(prog or 0)))

                    detail_parts = []
                    if opts.get("include_notes") and (more_info or "").strip():
                        notes_esc = html.escape((more_info or "").strip()).replace("\n", "<br>")
                        detail_parts.append(f'<div class="notes"><strong>Notes:</strong> {notes_esc}</div>')
                    if opts.get("include_attachments"):
                        atts = attachments_map.get(tid, [])
                        if atts:
                            att_items = ", ".join(
                                f"{html.escape(a['display_name'])} <em>({html.escape(format_bytes_human(a['size_bytes']))})</em>"
                                for a in atts
                            )
                            detail_parts.append(f'<div class="atts"><strong>Attachments:</strong> {att_items}</div>')

                    detail_html = "".join(detail_parts)
                    desc_html = f'<div class="desc">{html.escape(desc or "")}</div>{detail_html}'

                    rows_html.append(
                        f'<tr class="{row_cls}">'
                        f'<td class="chk">{check}</td>'
                        f'<td>{desc_html}</td>'
                        f'<td class="nowrap {prio_cls}">{html.escape(prio or "Medium")}</td>'
                        f'<td class="nowrap"><div class="bar-wrap"><div class="bar" style="width:{prog_val}%"></div></div><span>{prog_val}%</span></td>'
                        f'<td class="nowrap">{due_txt}</td>'
                        f'</tr>'
                    )

            sections_html.append(
                f'<section class="folder-sec">'
                f'<h2>{f_esc} <span class="count">({len(tasks)})</span></h2>'
                f'<table><thead><tr>'
                f'<th style="width:36px;">Done</th>'
                f'<th>Task</th>'
                f'<th style="width:95px;">Priority</th>'
                f'<th style="width:125px;">Progress</th>'
                f'<th style="width:135px;">Due Date</th>'
                f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table>'
                f'</section>'
            )

        body_sections = "\n".join(sections_html) if sections_html else '<p class="empty">No tasks matched the selected filters.</p>'

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  @page {{ size: {page_size}; margin: 14mm; }}
  body {{ font-family: Arial, Helvetica, sans-serif; font-size: {font_size}; color: #1f2937; margin: 24px; }}
  header {{ border-bottom: 2px solid #2563eb; padding-bottom: 10px; margin-bottom: 16px; }}
  h1 {{ margin: 0 0 6px 0; font-size: 20px; color: #111827; }}
  .meta {{ font-size: 12px; color: #4b5563; }}
  .summary {{ display: flex; gap: 16px; margin-bottom: 18px; }}
  .stat {{ background: #f3f4f6; border-radius: 6px; padding: 8px 14px; font-weight: bold; }}
  .folder-sec {{ margin-bottom: 22px; page-break-inside: avoid; }}
  h2 {{ font-size: 15px; margin: 0 0 8px 0; color: #1d4ed8; border-bottom: 1px solid #e5e7eb; padding-bottom: 4px; }}
  .count {{ color: #6b7280; font-weight: normal; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #e5e7eb; padding: {pad_y} 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f9fafb; font-weight: bold; color: #374151; }}
  tr.done td {{ color: #6b7280; }}
  tr.done .desc {{ text-decoration: line-through; }}
  tr.overdue {{ background: #fef2f2; }}
  .chk {{ text-align: center; font-size: 15px; }}
  .nowrap {{ white-space: nowrap; }}
  .prio-high {{ color: #b91c1c; font-weight: bold; }}
  .prio-medium {{ color: #b45309; font-weight: bold; }}
  .prio-low {{ color: #047857; }}
  .badge-over {{ background: #dc2626; color: #fff; font-size: 10px; padding: 1px 5px; border-radius: 4px; margin-left: 4px; }}
  .bar-wrap {{ display: inline-block; width: 64px; height: 8px; background: #e5e7eb; border-radius: 4px; overflow: hidden; vertical-align: middle; margin-right: 6px; }}
  .bar {{ height: 100%; background: #2563eb; }}
  .notes, .atts {{ margin-top: 4px; font-size: 11px; color: #374151; background: #f9fafb; padding: 4px 6px; border-left: 3px solid #93c5fd; }}
  .empty {{ color: #6b7280; font-style: italic; }}
  @media print {{ body {{ margin: 0; }} .no-print {{ display: none; }} }}
</style>
</head>
<body>
  <header>
    <h1>{title}</h1>
    <div class="meta">Generated: {gen_ts} &nbsp;|&nbsp; Database: {db_name}</div>
  </header>
  <div class="summary">
    <div class="stat">Total: {total_tasks}</div>
    <div class="stat">Open: {open_tasks}</div>
    <div class="stat">Completed: {done_tasks}</div>
  </div>
  {body_sections}
</body>
</html>
"""

    def write_html_report_to_temp(self, html_content):
        temp_dir = self._get_print_temp_dir()
        fd, path = tempfile.mkstemp(prefix="todoist_print_", suffix=".html", dir=temp_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(html_content)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        self._register_temp_file(path)
        return path

    def _ask_save_path(self, title, suggested_name, ext, file_label):
        initial_dir = get_documents_dir()
        path = filedialog.asksaveasfilename(
            parent=self.app.root,
            title=title,
            initialdir=initial_dir,
            initialfile=suggested_name,
            defaultextension=ext,
            filetypes=[(file_label, f"*{ext}"), ("All Files", "*.*")],
        )
        if not path:
            return None
        if not path.lower().endswith(ext):
            path += ext
        return path

    def export_html_report(self, html_content, suggested_name="todoist_report.html"):
        path = self._ask_save_path(
            title="Save HTML Report",
            suggested_name=suggested_name,
            ext=".html",
            file_label="HTML Files",
        )
        if not path:
            return None
        with open(path, "w", encoding="utf-8") as f:
            f.write(html_content)
        return path

    def _find_pdf_command(self, html_path, out_path, opts):
        weasyprint_bin = shutil.which("weasyprint")
        if weasyprint_bin:
            return [weasyprint_bin, html_path, out_path]

        wkhtml_bin = shutil.which("wkhtmltopdf")
        if wkhtml_bin:
            orientation = "Landscape" if opts.get("landscape") else "Portrait"
            return [wkhtml_bin, "--orientation", orientation, html_path, out_path]

        for browser_cmd in (
            "google-chrome",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
        ):
            found = shutil.which(browser_cmd)
            if found:
                file_url = "file://" + quote(os.path.abspath(html_path), safe="/:")
                return [
                    found,
                    "--headless",
                    "--disable-gpu",
                    f"--print-to-pdf={out_path}",
                    file_url,
                ]

        pandoc_bin = shutil.which("pandoc")
        if pandoc_bin:
            for engine in ("weasyprint", "tectonic", "xelatex", "pdflatex"):
                if shutil.which(engine):
                    cmd = [pandoc_bin, html_path, f"--pdf-engine={engine}", "-o", out_path]
                    if opts.get("landscape"):
                        cmd.extend(["-V", "classoption=landscape"])
                    return cmd
        return None

    def export_pdf_report(self, html_path, opts, suggested_name="todoist_report.pdf", title="Save PDF Report"):
        out_path = self._ask_save_path(
            title=title,
            suggested_name=suggested_name,
            ext=".pdf",
            file_label="PDF Files",
        )
        if not out_path:
            return None

        cmd = self._find_pdf_command(html_path, out_path, opts)
        if not cmd:
            open_file_externally(html_path)
            StatusDialog(
                self.app.root,
                "PDF Tool Not Found",
                "No automatic PDF generator found.",
                "Opened the printable report in your browser instead.\n"
                "Use Ctrl+P / Cmd+P and choose 'Save as PDF'.",
                is_error=True,
            )
            return None

        progress = ProgressDialog(self.app.root, "Printing to PDF", "Generating PDF report...", maximum=1)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            progress.close()
            if proc.returncode == 0 and os.path.isfile(out_path):
                StatusDialog(self.app.root, "Exported", "PDF report saved.", f"Saved to:\n{out_path}")
                return out_path
            err = (proc.stderr or proc.stdout or "PDF conversion failed.").strip()
            StatusDialog(self.app.root, "PDF Export Error", "Could not generate PDF.", err, is_error=True)
            return None
        except Exception as exc:
            progress.close()
            StatusDialog(self.app.root, "PDF Export Error", "Could not generate PDF.", str(exc), is_error=True)
            return None

    def _find_print_command(self):
        if sys.platform.startswith("linux"):
            for cmd in ("lp", "lpr"):
                found = shutil.which(cmd)
                if found:
                    return [found]
        elif sys.platform == "darwin":
            found = shutil.which("lp")
            if found:
                return [found]
        return None

    def send_to_printer_or_browser(self, html_content, plain_text, opts):
        html_path = self.write_html_report_to_temp(html_content)
        action = opts.get("action", "preview_browser")

        if action == "export_html":
            saved = self.export_html_report(html_content)
            if saved:
                StatusDialog(self.app.root, "Exported", "HTML report exported.", f"Saved to:\n{saved}")
            return

        if action in ("export_pdf", "print_pdf"):
            self.export_pdf_report(html_path, opts, title="Print to PDF")
            return

        if action == "direct_print":
            cmd = self._find_print_command()
            if cmd:
                pdf_path = self.export_pdf_report(
                    html_path,
                    opts,
                    suggested_name="todoist_print.pdf",
                    title="Save Report File Before Printing",
                )
                if not pdf_path:
                    return
                progress = ProgressDialog(self.app.root, "Printing", "Sending report to printer...", maximum=1)
                try:
                    proc = subprocess.run(cmd + [pdf_path], capture_output=True, text=True, timeout=20)
                    progress.close()
                    if proc.returncode == 0:
                        StatusDialog(
                            self.app.root,
                            "Print Sent",
                            "Report submitted.",
                            f"Submitted to the system printer.\nSaved copy:\n{pdf_path}",
                        )
                        return
                    err = (proc.stderr or proc.stdout or "").strip()
                    StatusDialog(
                        self.app.root,
                        "Print Warning",
                        "Direct print returned an error.",
                        f"Opening in browser instead.\n{err}",
                        is_error=True,
                    )
                except Exception as exc:
                    progress.close()
                    StatusDialog(
                        self.app.root,
                        "Print Warning",
                        "Direct print failed.",
                        f"Opening in browser instead.\n{exc}",
                        is_error=True,
                    )

        try:
            open_file_externally(html_path)
            StatusDialog(
                self.app.root,
                "Opened in Browser",
                "Printable report opened in your browser.",
                f"Use Ctrl+P / Cmd+P to print or save as PDF.\n\n{html_path}",
            )
        except Exception as exc:
            StatusDialog(
                self.app.root,
                "Browser Open Failed",
                "Could not open browser.",
                str(exc),
                is_error=True,
            )

    def open_print_dialog(self):
        if _PrintOptionsDialog is None:
            StatusDialog(
                self.app.root,
                "Print Options Unavailable",
                "Print options dialog unavailable.",
                "Print options dialog is not available in this build.",
                is_error=True,
            )
            return
        self._sync_folder_states()
        folders = self._get_folders()
        current_folder = self._get_current_folder()
        dlg = _PrintOptionsDialog(
            self.app.root,
            folders=folders,
            current_folder=current_folder,
            theme=self.app.theme,
        )
        self.app.root.wait_window(dlg.top)
        if not dlg.result:
            return
        opts = dlg.result
        folders_to_include, grouped, attachments_map = self.fetch_grouped_tasks_for_scope(opts)
        plain_text = self.build_plain_text_report(folders_to_include, grouped, attachments_map, opts)
        html_content = self.build_html_report(folders_to_include, grouped, attachments_map, opts)
        self.send_to_printer_or_browser(html_content, plain_text, opts)