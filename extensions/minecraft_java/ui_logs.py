"""The Logs page: Minecraft's logs and crash reports, readable and searchable.

What a log viewer is expected to do: find text (with a count, next and
previous, case and regular expressions), show only the lines that match,
hide or show lines by level, jump between errors, follow a log while the
game is writing it, number the lines, wrap or not, zoom, copy, save, open
in an editor – and, when asked, upload it to mclo.gs to share.
"""

from __future__ import annotations

import gzip
import re
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QKeySequence, QPainter, QShortcut,
                           QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextDocument)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QPlainTextEdit,
                               QTextEdit, QVBoxLayout, QWidget)

from playrax.api import theme
from playrax.api.run import format_size
from playrax.api.ui import IconButton, SearchField, alert, button, confirm, label

from . import net, tasks
from .instances import Instance
from .ui_common import T
from playrax.api import clock as clocks

MAX_LINES = 60_000
LEVELS = ("ERROR", "WARN", "INFO", "DEBUG")
_LEVEL_RE = re.compile(r"[/\[ ](FATAL|ERROR|SEVERE|WARN(?:ING)?|INFO|DEBUG|TRACE)[\]: ]")
_STACK_RE = re.compile(r"^\s+(at |\.\.\. \d+ more|Caused by:|Suppressed:)|^Caused by:")
_EXCEPTION_RE = re.compile(r"^(?:[\w$]+\.)+[\w$]*(?:Exception|Error)\b")


def line_level(line: str) -> str:
    """``ERROR`` | ``WARN`` | ``INFO`` | ``DEBUG`` | ``""`` for one log line."""
    m = _LEVEL_RE.search(line[:160])
    if m:
        level = m.group(1)
        return {"FATAL": "ERROR", "SEVERE": "ERROR", "WARNING": "WARN", "TRACE": "DEBUG"}.get(level, level)
    if _STACK_RE.match(line) or _EXCEPTION_RE.match(line):
        return "ERROR"
    return ""


def read_log(path: Path) -> tuple[list[str], bool]:
    """``(lines, cut)`` – the last :data:`MAX_LINES` lines of a log, gzipped or not. Runs off the GUI thread."""
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    lines = raw.decode("utf-8", "replace").splitlines()
    cut = len(lines) > MAX_LINES
    return (lines[-MAX_LINES:] if cut else lines), cut


def log_files(game_dir: Path) -> list[tuple[Path, float, int]]:
    out = []
    for folder in (game_dir / "crash-reports", game_dir / "logs"):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file() and (p.suffix in (".txt", ".log", ".gz")):
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    out.append((p, st.st_mtime, st.st_size))
    for p in game_dir.glob("hs_err_pid*.log"):
        try:
            st = p.stat()
            out.append((p, st.st_mtime, st.st_size))
        except OSError:
            pass
    out.sort(key=lambda x: -x[1])
    return out[:300]


def _upload(text: str) -> str:
    data = net.session().post("https://api.mclo.gs/1/log", data={"content": text}, timeout=30).json()
    if not data.get("success"):
        raise net.DownloadError(data.get("error") or "mclo.gs refused the log")
    return data["url"]


class _Highlighter(QSyntaxHighlighter):
    def __init__(self, doc: QTextDocument):
        super().__init__(doc)
        self.take_colours()
        theme.on_change(self._recolour)
        self.destroyed.connect(lambda *_, said=self._recolour: theme.stop_watching(said))

    def _recolour(self, _theme) -> None:
        self.take_colours()
        self.rehighlight()

    def take_colours(self) -> None:
        t = theme.current()
        self.formats = {}
        for level, colour in (("ERROR", t.danger), ("WARN", t.warning)):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            self.formats[level] = fmt
        self.dim = QTextCharFormat()
        self.dim.setForeground(t.c("text_faint"))
        self.time = QTextCharFormat()
        self.time.setForeground(t.c("text_muted"))

    def highlightBlock(self, text: str) -> None:
        level = line_level(text)
        if _STACK_RE.match(text):
            self.setFormat(0, len(text), self.dim if text.lstrip().startswith(("at ", "...")) else
                           self.formats["ERROR"])
            return
        if level in self.formats:
            self.setFormat(0, len(text), self.formats[level])
            return
        m = re.match(r"^\[[^\]]{4,40}\]", text)
        if m:
            self.setFormat(0, m.end(), self.time)


class _LineNumbers(QWidget):
    def __init__(self, editor: "LogText"):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_numbers(event)


class LogText(QPlainTextEdit):
    """A read-only text view with line numbers that can be the original's or the filtered view's."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.numbers = _LineNumbers(self)
        self.original_numbers: list[int] | None = None       # when filtered: line number of each shown line
        self.blockCountChanged.connect(lambda _n: self._update_margins())
        self.updateRequest.connect(self._update_numbers)
        self._update_margins()

    def number_width(self) -> int:
        top = max(self.blockCount(), max(self.original_numbers or [1]))
        return 14 + self.fontMetrics().horizontalAdvance("9") * len(str(top))

    def _update_margins(self) -> None:
        self.setViewportMargins(self.number_width(), 0, 0, 0)

    def _update_numbers(self, rect, dy) -> None:
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cr = self.contentsRect()
        self.numbers.setGeometry(QRect(cr.left(), cr.top(), self.number_width(), cr.height()))

    def paint_numbers(self, event) -> None:
        t = theme.current()
        p = QPainter(self.numbers)
        p.fillRect(event.rect(), t.c("text", 0.03))
        p.setPen(t.c("text_faint"))
        p.setFont(self.font())
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        width = self.numbers.width() - 6
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                shown = self.original_numbers[number] if self.original_numbers and number < len(
                    self.original_numbers) else number + 1
                p.drawText(0, top, width, self.fontMetrics().height(), Qt.AlignmentFlag.AlignRight, str(shown))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1 if e.angleDelta().y() > 0 else -1)
            return
        super().wheelEvent(e)

    def zoom(self, step: int) -> None:
        f = self.font()
        f.setPointSizeF(max(6.0, min(22.0, f.pointSizeF() + step)))
        self.setFont(f)
        self._update_margins()


class LogsPage(QWidget):
    def __init__(self, inst: Instance, select: Path | None = None):
        super().__init__()
        self.inst = inst
        self._lines: list[str] = []
        self._levels: list[str] = []
        self._path: Path | None = None
        self._matches: list[QTextCursor] = []
        self._match_at = -1
        self._load_token = 0
        self._loaded_size = -1
        self._select = select
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 14, 22, 18)
        lay.setSpacing(8)
        lay.addWidget(label(T("mc_page_logs", "Logs"), "title"))

        files = QHBoxLayout()
        files.setSpacing(6)
        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(lambda _i: self._load())
        files.addWidget(self.combo, 1)
        self.follow = QCheckBox(T("mc_log_follow", "Follow"))
        self.follow.setToolTip(T("mc_log_follow_tip", "Keep reading the log while the game writes it, and stay at "
                                 "the end"))
        self.follow.setChecked(True)
        files.addWidget(self.follow)
        files.addWidget(button(T("mc_refresh", "Refresh"), icon_name="refresh", on_click=self._fill))
        self.more_btn = IconButton("more", T("mc_log_more", "More"), 34)
        self.more_btn.clicked.connect(self._more_menu)
        files.addWidget(self.more_btn)
        folder = IconButton("folder", T("mc_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(inst.game_dir / "logs"))))
        files.addWidget(folder)
        lay.addLayout(files)

        find = QHBoxLayout()
        find.setSpacing(6)
        self.search = SearchField(T("mc_log_search", "Find in log…  (Enter: next, Shift+Enter: previous)"))
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self.search.returnPressed.connect(lambda: self._step(-1 if QApplication.keyboardModifiers() &
                                                             Qt.KeyboardModifier.ShiftModifier else 1))
        find.addWidget(self.search, 1)
        self.match_label = label("", "muted", size=8.5)
        self.match_label.setMinimumWidth(80)
        find.addWidget(self.match_label)
        prev = button("↑", on_click=lambda: self._step(-1))
        prev.setToolTip(T("mc_log_prev", "Previous match (Shift+Enter)"))
        find.addWidget(prev)
        nxt = button("↓", on_click=lambda: self._step(1))
        nxt.setToolTip(T("mc_log_next", "Next match (Enter)"))
        find.addWidget(nxt)
        self.case = QCheckBox(T("mc_log_case", "Aa"))
        self.case.setToolTip(T("mc_log_case_tip", "Match case"))
        self.regex = QCheckBox(".*")
        self.regex.setToolTip(T("mc_log_regex_tip", "Regular expression"))
        self.only = QCheckBox(T("mc_log_only", "Only matching lines"))
        for cb in (self.case, self.regex):
            cb.toggled.connect(lambda _v: self._run_search())
            find.addWidget(cb)
        self.only.toggled.connect(lambda _v: self._render())
        find.addWidget(self.only)
        lay.addLayout(find)

        levels = QHBoxLayout()
        levels.setSpacing(10)
        levels.addWidget(label(T("mc_log_show", "Show"), "muted", size=8.5))
        self.level_boxes: dict[str, QCheckBox] = {}
        for level, text in (("ERROR", T("mc_log_errors", "Errors")), ("WARN", T("mc_log_warnings", "Warnings")),
                            ("INFO", T("mc_log_info", "Info")), ("DEBUG", T("mc_log_debug", "Debug")),
                            ("", T("mc_log_other", "Other lines"))):
            cb = QCheckBox(text)
            cb.setChecked(True)
            cb.toggled.connect(lambda _v: self._render())
            levels.addWidget(cb)
            self.level_boxes[level] = cb
        levels.addSpacing(12)
        self.error_btn = button(T("mc_log_next_error", "Next error"), icon_name="warning",
                                on_click=self._next_error)
        levels.addWidget(self.error_btn)
        levels.addStretch()
        self.wrap = QCheckBox(T("mc_log_wrap", "Wrap lines"))
        self.wrap.toggled.connect(lambda v: self.text.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth if v else QPlainTextEdit.LineWrapMode.NoWrap))
        levels.addWidget(self.wrap)
        lay.addLayout(levels)

        self.text = LogText()
        self.text.setFont(theme.font(9, mono=True))
        self._highlighter = _Highlighter(self.text.document())
        lay.addWidget(self.text, 1)
        self.footer = label("", "muted", size=8)
        lay.addWidget(self.footer)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self._search_changed)
        self._watch = QFileSystemWatcher(self)
        self._watch.fileChanged.connect(lambda _p: self._poll.start())
        self._poll = QTimer(self)
        self._poll.setSingleShot(True)
        self._poll.setInterval(400)
        self._poll.timeout.connect(self._reload_if_grown)
        self._tick = QTimer(self)
        self._tick.setInterval(1500)
        self._tick.timeout.connect(self._reload_if_grown)
        self._tick.start()
        for keys, fn in ((QKeySequence.StandardKey.Find, lambda: (self.search.setFocus(), self.search.selectAll())),
                         (QKeySequence.StandardKey.FindNext, lambda: self._step(1)),
                         (QKeySequence.StandardKey.FindPrevious, lambda: self._step(-1)),
                         (QKeySequence.StandardKey.ZoomIn, lambda: self.text.zoom(1)),
                         (QKeySequence.StandardKey.ZoomOut, lambda: self.text.zoom(-1))):
            QShortcut(QKeySequence(keys), self, activated=fn)
        self._fill()

    # ── files ──
    def show_file(self, path: Path | None) -> None:
        if path is None:
            return
        self._fill()
        idx = self.combo.findData(str(path))
        if idx >= 0:
            self.combo.setCurrentIndex(idx)

    def _fill(self) -> None:
        current = self.combo.currentData()
        files = log_files(self.inst.game_dir)
        self.combo.blockSignals(True)
        self.combo.clear()
        for p, mtime, size in files:
            kind = p.parent.name if p.parent != self.inst.game_dir else "JVM"
            prefix = "💥 " if p.parent.name == "crash-reports" or p.name.startswith("hs_err") else ""
            when = clocks.text(mtime, "%Y-%m-%d %H:%M")
            self.combo.addItem(f"{prefix}{kind}/{p.name}   ·   {when}   ·   {format_size(size)}", str(p))
        self.combo.blockSignals(False)
        if not files:
            self._path = None
            self._lines, self._levels = [], []
            self.text.setPlainText(T("mc_no_logs", "No logs yet – start the instance once."))
            self.footer.setText("")
            return
        wanted = str(self._select) if self._select else current
        self._select = None
        idx = self.combo.findData(wanted) if wanted else -1
        if idx < 0:
            idx = self.combo.findData(str(self.inst.game_dir / "logs" / "latest.log"))
            if idx < 0 or files[0][0].parent.name == "crash-reports":
                idx = 0
        self.combo.setCurrentIndex(idx)
        self._load()

    def _load(self) -> None:
        path = Path(self.combo.currentData() or "")
        if not path.is_file():
            return
        if self._path is not None and str(self._path) in self._watch.files():
            self._watch.removePath(str(self._path))
        self._path = path
        if path.suffix != ".gz":
            self._watch.addPath(str(path))
        self._loaded_size = -1
        self._read(scroll_to_end=True)

    def _read(self, scroll_to_end: bool) -> None:
        if self._path is None:
            return
        self._load_token += 1
        token = self._load_token
        path = self._path
        try:
            self._loaded_size = path.stat().st_size
        except OSError:
            self._loaded_size = -1
        tasks.run(self, read_log, path, on_done=lambda res: self._got(token, res, scroll_to_end),
                  on_error=lambda exc: self._failed(token, exc))

    def _got(self, token: int, result, scroll_to_end: bool) -> None:
        if token != self._load_token:
            return
        lines, cut = result
        self._lines = lines
        self._levels = [line_level(line) for line in lines]
        counts = {lvl: self._levels.count(lvl) for lvl in ("ERROR", "WARN")}
        footer = T("mc_log_footer", "{n} lines · {e} errors · {w} warnings", n=len(lines), e=counts["ERROR"],
                   w=counts["WARN"])
        if cut:
            footer += "  ·  " + T("mc_log_cut", "showing the last {n}", n=MAX_LINES)
        self.footer.setText(footer)
        self._render(scroll_to_end=scroll_to_end)

    def _failed(self, token: int, exc) -> None:
        if token == self._load_token:
            self.text.setPlainText(str(exc))

    def _reload_if_grown(self) -> None:
        if not self.follow.isChecked() or self._path is None or not self.isVisible():
            return
        try:
            size = self._path.stat().st_size
        except OSError:
            return
        if size != self._loaded_size:
            bar = self.text.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 4
            self._read(scroll_to_end=at_end)

    # ── showing ──
    def _pattern(self) -> re.Pattern | None:
        text = self.search.text()
        if not text:
            return None
        flags = 0 if self.case.isChecked() else re.IGNORECASE
        try:
            return re.compile(text if self.regex.isChecked() else re.escape(text), flags)
        except re.error:
            return None

    def _render(self, scroll_to_end: bool = False) -> None:
        shown_levels = {lvl for lvl, cb in self.level_boxes.items() if cb.isChecked()}
        pattern = self._pattern() if self.only.isChecked() else None
        everything = len(shown_levels) == len(self.level_boxes) and pattern is None
        bar = self.text.verticalScrollBar()
        keep = bar.value()
        if everything:
            self.text.original_numbers = None
            self.text.setPlainText("\n".join(self._lines))
        else:
            numbers, out = [], []
            last = ""
            for i, (line, lvl) in enumerate(zip(self._lines, self._levels)):
                # Stack trace lines belong to the line above them.
                effective = lvl or (last if _STACK_RE.match(line) else "")
                if lvl:
                    last = lvl
                if effective not in shown_levels:
                    continue
                if pattern is not None and not pattern.search(line):
                    continue
                numbers.append(i + 1)
                out.append(line)
            self.text.original_numbers = numbers
            self.text.setPlainText("\n".join(out) if out else "")
        self.text._update_margins()
        if scroll_to_end or (self.follow.isChecked() and keep >= bar.maximum() - 4):
            self.text.moveCursor(QTextCursor.MoveOperation.End)
            self.text.moveCursor(QTextCursor.MoveOperation.StartOfBlock)
            self.text.horizontalScrollBar().setValue(0)
        else:
            bar.setValue(keep)
        self._run_search(move=False)

    def _search_changed(self) -> None:
        if self.only.isChecked():
            self._render()
        else:
            self._run_search()

    def _run_search(self, move: bool = True) -> None:
        pattern = self._pattern()
        self._matches = []
        self._match_at = -1
        selections = []
        if pattern is not None:
            doc = self.text.document()
            fmt = QTextCharFormat()
            t = theme.current()
            fmt.setBackground(t.c("accent", 0.30))
            text = doc.toPlainText()
            for m in pattern.finditer(text):
                if m.end() == m.start():
                    continue
                cur = QTextCursor(doc)
                cur.setPosition(m.start())
                cur.setPosition(m.end(), QTextCursor.MoveMode.KeepAnchor)
                self._matches.append(cur)
                if len(selections) < 5000:
                    sel = QTextEdit.ExtraSelection()
                    sel.cursor = cur
                    sel.format = fmt
                    selections.append(sel)
                if len(self._matches) >= 50_000:
                    break
        self.text.setExtraSelections(selections)
        if self.search.text() and pattern is None:
            self.match_label.setText(T("mc_log_bad_regex", "invalid pattern"))
        elif not self.search.text():
            self.match_label.setText("")
        elif not self._matches:
            self.match_label.setText(T("mc_log_no_match", "no matches"))
        else:
            self.match_label.setText(T("mc_log_matches", "{n} matches", n=len(self._matches)))
            if move:
                self._step(1, from_cursor=True)

    def _step(self, direction: int, from_cursor: bool = False) -> None:
        if not self._matches:
            if self.search.text():
                self._run_search(move=False)
            if not self._matches:
                return
        if from_cursor or self._match_at < 0:
            pos = self.text.textCursor().position()
            after = [i for i, c in enumerate(self._matches) if c.selectionStart() >= pos]
            self._match_at = (after[0] if after else 0) if direction > 0 else \
                ((after[0] - 1) % len(self._matches) if after else len(self._matches) - 1)
        else:
            self._match_at = (self._match_at + direction) % len(self._matches)
        cur = self._matches[self._match_at]
        self.text.setTextCursor(cur)
        self.text.centerCursor()
        self.match_label.setText(T("mc_log_match_of", "{i} of {n}", i=self._match_at + 1, n=len(self._matches)))

    def _next_error(self) -> None:
        doc = self.text.document()
        start = self.text.textCursor().blockNumber() + 1
        count = doc.blockCount()
        for offset in range(count):
            block = doc.findBlockByNumber((start + offset) % count)
            if line_level(block.text()) == "ERROR" and not _STACK_RE.match(block.text()):
                cur = QTextCursor(block)
                cur.select(QTextCursor.SelectionType.LineUnderCursor)
                self.text.setTextCursor(cur)
                self.text.centerCursor()
                return
        self.match_label.setText(T("mc_log_no_errors", "no errors"))

    # ── actions ──
    def _more_menu(self) -> None:
        from playrax.api.ui import make_menu, popup_below
        from playrax.api import icons
        menu = make_menu(self)
        menu.addAction(icons.icon("copy", 14), T("mc_log_copy_sel", "Copy selection")).triggered.connect(
            self.text.copy)
        menu.addAction(icons.icon("copy", 14), T("mc_log_copy_all", "Copy everything shown")).triggered.connect(
            lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        menu.addAction(icons.icon("disk", 14), T("mc_log_save", "Save as…")).triggered.connect(self._save_as)
        menu.addAction(icons.icon("external", 14), T("mc_log_open", "Open in text editor")).triggered.connect(
            lambda: self._path and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._path))))
        menu.addSeparator()
        menu.addAction(icons.icon("upload", 14), T("mc_log_upload", "Upload to mclo.gs to share…")).triggered.connect(
            self._share)
        menu.addSeparator()
        menu.addAction(T("mc_log_zoom_in", "Larger text")).triggered.connect(lambda: self.text.zoom(1))
        menu.addAction(T("mc_log_zoom_out", "Smaller text")).triggered.connect(lambda: self.text.zoom(-1))
        menu.addAction(T("mc_log_top", "Go to the top")).triggered.connect(
            lambda: self.text.moveCursor(QTextCursor.MoveOperation.Start))
        menu.addAction(T("mc_log_bottom", "Go to the end")).triggered.connect(
            lambda: self.text.moveCursor(QTextCursor.MoveOperation.End))
        popup_below(menu, self.more_btn)

    def _save_as(self) -> None:
        if self._path is None:
            return
        target, _ = QFileDialog.getSaveFileName(self, T("mc_log_save", "Save as…"),
                                                str(Path.home() / self._path.name.replace(".gz", "")))
        if target:
            try:
                Path(target).write_text(self.text.toPlainText(), encoding="utf-8")
            except OSError as exc:
                alert(self, T("mc_failed_title", "Something went wrong"), str(exc), kind="error")

    def _share(self) -> None:
        if self._path is None or not self._lines:
            return
        if not confirm(self, T("mc_log_upload_title", "Upload this log?"),
                       T("mc_log_upload_text", "{name} will be uploaded to mclo.gs, where anybody with the link can "
                         "read it. mclo.gs removes IP addresses and access tokens, but read it first if you are "
                         "unsure what is in it.", name=self._path.name), ok_text=T("mc_log_upload_ok", "Upload")):
            return
        text = "\n".join(self._lines[-25_000:])
        tasks.run(self, _upload, text, on_done=self._shared,
                  on_error=lambda exc: alert(self, T("mc_failed_title", "Something went wrong"), str(exc),
                                             kind="error"))

    def _shared(self, url: str) -> None:
        QApplication.clipboard().setText(url)
        alert(self, T("mc_log_uploaded", "Uploaded"), T("mc_log_uploaded_text", "{url}\n\nThe link is on the "
                                                         "clipboard.", url=url))
