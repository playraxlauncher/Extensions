"""Minecraft Bedrock's own page, inside Playrax.

Everything BedrockOnLinux's launcher window would offer — the Microsoft
account, which build to install, the builds already downloaded, the prefix,
the diagnostics — laid out as a Playrax page, because a game in Playrax should
not open a second launcher to be played.

Nothing here blocks: every question runs in a throwaway interpreter off the
interface thread, and every piece of work is an ordinary Playrax job with its
progress on the game's own Play button.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.run import Step, format_size
from playrax.api.ui import (Card, ElidedLabel, FormRow, PlayraxDialog, Spinner, alert,
                            button, confirm, label, section_label)

from . import runtime


def T(key: str, fallback: str, **kwargs) -> str:
    """This extension's own strings, falling back to English it carries itself."""
    text = tr(key, **kwargs)
    return fallback.format(**kwargs) if text == key else text


class _Relay(QObject):
    """Carries news from the thread doing the asking to the thread drawing it.

    ``QTimer.singleShot`` posts to the calling thread's event loop, and a
    worker thread has none — so a code handed over that way never arrives,
    which is why this window used to sit empty while the sign-in waited.
    A queued signal is the one thing that does cross.
    """

    code = Signal(str, str)
    line = Signal(str)


class SignInDialog(PlayraxDialog):
    """Signing in to Microsoft, in whichever of the two ways is needed.

    **To play** is a device code: Microsoft issues a short code, you type it
    on their page on any device, and this waits to be told it worked.

    **To download** is Microsoft's own window, opened by the Store client.
    There is no code to show, and Playrax cannot see inside it.

    Either way the password is typed on Microsoft's own page. Playrax never
    sees it and has nowhere to put it if it did.
    """

    def __init__(self, controller, parent=None, *, store: bool = False):
        title = (T("bedrock_store_signin_title", "Sign in to download Minecraft") if store
                 else T("bedrock_signin_title", "Sign in to play online"))
        super().__init__(title, parent, size=(560, 320),
                         subtitle=T("bedrock_signin_sub",
                                    "On Microsoft's own page — Playrax never sees your password."))
        self.controller = controller
        self.store = store
        self.asking = None
        self.finished_well = False

        self.relay = _Relay()
        self.relay.code.connect(self._show_code)
        self.relay.line.connect(self._note)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.spinner = Spinner(16)
        row.addWidget(self.spinner)
        self.status = label("", "muted", wrap=True)
        row.addWidget(self.status, 1)
        self.body.addLayout(row)

        self.card = Card()
        if store:
            self.status.setText(T("bedrock_store_opening",
                                  "Opening Microsoft's sign-in window…"))
            self.card.add(label(
                T("bedrock_store_explain",
                  "Minecraft is downloaded from the Microsoft Store, and the Store client signs "
                  "in through a window of its own. Sign in there and this closes itself."),
                "muted", wrap=True))
            self.detail = label("", "faint", wrap=True, size=8.5)
            self.card.add(self.detail)
        else:
            self.status.setText(T("bedrock_signin_asking", "Asking Microsoft for a code…"))
            self.card.add(label(T("bedrock_signin_step1", "1. Open this page"), "muted", size=9))
            self.address = label("—", size=10)
            self.card.add(self.address)
            self.card.add(label(T("bedrock_signin_step2", "2. Type this code"), "muted", size=9))
            self.code = label("—", size=22, bold=True)
            self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.card.add(self.code)
            buttons = QHBoxLayout()
            buttons.setSpacing(6)
            self.open_btn = button(T("bedrock_signin_open", "Open the page"), "primary",
                                   icon_name="external", on_click=self._open)
            self.copy_btn = button(T("bedrock_signin_copy", "Copy the code"), on_click=self._copy)
            for widget in (self.open_btn, self.copy_btn):
                widget.setEnabled(False)
                buttons.addWidget(widget)
            buttons.addStretch()
            self.card.body.addLayout(buttons)
        self.body.addWidget(self.card)
        self.body.addStretch()
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        QTimer.singleShot(0, self._start)

    # ── the flow ──
    def _start(self) -> None:
        command = "store-login" if self.store else "login"
        relay = self.relay

        def event(kind: str, payload: dict) -> None:
            # On the reading thread. Signals are queued, so this is safe.
            if kind == "code":
                relay.code.emit(str(payload.get("url") or ""), str(payload.get("code") or ""))
            elif kind == "line":
                relay.line.emit(str(payload.get("text") or ""))

        def work():
            return runtime.probe(command, timeout=runtime.LOGIN_TIMEOUT, on_event=event,
                                 log=self.controller.log_line,
                                 started=lambda asking: setattr(self, "asking", asking))

        self.controller.api.jobs.run_async(work, on_done=self._finished, on_error=self._failed)

    def _show_code(self, url: str, code: str) -> None:
        self.status.setText(T("bedrock_signin_waiting",
                              "Waiting for Microsoft. This closes itself when you are done."))
        self.address.setText(url or "https://www.microsoft.com/link")
        self.code.setText(code)
        for widget in (self.open_btn, self.copy_btn):
            widget.setEnabled(True)

    def _note(self, text: str) -> None:
        if self.store and text.strip():
            self.detail.setText(text.strip()[-200:])

    def _finished(self, result) -> None:
        self.finished_well = True
        self.spinner.hide()
        self.status.setText(T("bedrock_signin_ok", "Signed in."))
        QTimer.singleShot(600, self.accept)

    def _failed(self, exc) -> None:
        self.spinner.hide()
        from playrax.api.run import Cancelled
        if isinstance(exc, Cancelled):
            return
        self.status.setProperty("role", "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(str(exc))

    # ── getting out ──
    def reject(self) -> None:
        """Closing has to actually stop the sign-in.

        Otherwise it carries on in the background, and the next attempt races
        a flow the person thought they had cancelled.
        """
        self._stop()
        super().reject()

    def _stop(self) -> None:
        asking, self.asking = self.asking, None
        if asking is not None and not self.finished_well:
            asking.stop()

    def closeEvent(self, event):
        self._stop()
        super().closeEvent(event)

    def _open(self) -> None:
        self.controller.api.ui.open_url(self.address.text())

    def _copy(self) -> None:
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.code.text())
        self.copy_btn.setText(T("bedrock_signin_copied", "Copied"))


class BedrockPage(QWidget):
    """The whole of Minecraft Bedrock, as one page in Playrax."""

    #: What this page needs to be read without everything being cramped.
    #: Properties opens at Playrax's own size otherwise, which suits Playrax's
    #: own pages and not a page with five cards in it.
    preferred_size = (860, 880)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.ctl = controller
        self.state: dict = {}
        self.versions: list[dict] = []

        # A scroll area hides the horizontal bar, so a page that insists on
        # being wide has its right-hand side quietly cut off instead.
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 24)
        lay.setSpacing(14)

        # ── the account ──
        lay.addWidget(section_label(T("bedrock_account", "Microsoft account")))
        self.account_card = Card()
        self.account_line = label("", wrap=True)
        self.account_card.add(self.account_line)
        self.account_hint = label(
            T("bedrock_account_hint",
              "Minecraft is downloaded from the Microsoft Store with your own account, which has "
              "to own the game, and the same account signs you in to play online. You sign in on "
              "Microsoft's own page; Playrax never sees your password."),
            "muted", wrap=True, size=8.5)
        self.account_card.add(self.account_hint)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.signin_btn = button(T("bedrock_signin", "Sign in to play"), "primary",
                                 on_click=self._sign_in)
        self.store_btn = button(T("bedrock_store_signin", "Sign in to download"),
                                on_click=self._store_sign_in)
        self.signout_btn = button(T("bedrock_signout", "Sign out"), on_click=self._sign_out)
        for widget in (self.signin_btn, self.store_btn, self.signout_btn):
            row.addWidget(widget)
        row.addStretch()
        self.account_card.body.addLayout(row)
        lay.addWidget(self.account_card)

        # ── which build ──
        lay.addWidget(section_label(T("bedrock_version", "Minecraft version")))
        self.version_card = Card()
        self.edition = QComboBox()
        self.edition.currentIndexChanged.connect(lambda _: self._load_versions())
        self.version_card.add(FormRow(T("bedrock_edition", "Edition"), self.edition,
                                      T("bedrock_edition_hint",
                                        "Preview is Mojang's beta channel."), control_stretch=1))
        self.version = QComboBox()
        self.version_card.add(FormRow(T("bedrock_build", "Build"), self.version,
                                      T("bedrock_build_hint",
                                        "Every build is kept in its own folder, so going back to "
                                        "one you already have costs nothing."), control_stretch=1))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.install_btn = button(T("bedrock_install_build", "Install this build"), "primary",
                                  on_click=self._install_build)
        row.addWidget(self.install_btn)
        self.refresh_btn = button(T("bedrock_refresh", "Look again"), icon_name="refresh",
                                  on_click=lambda: self._load_versions(refresh=True))
        row.addWidget(self.refresh_btn)
        row.addStretch()
        self.version_card.body.addLayout(row)
        self.version_note = label("", "faint", wrap=True, size=8.5)
        self.version_card.add(self.version_note)
        # Until the Store download is signed in there is nothing to pick from,
        # and a full list of builds that cannot be fetched only reads as a
        # download waiting to be started. Same card as the rest of the page
        # rather than a centred empty state: this is a step, not a dead end.
        self.version_locked = Card()
        self.version_locked.add(label(
            T("bedrock_locked_title", "Sign in to the Store to see the builds"),
            wrap=True, size=10))
        self.version_locked.add(label(
            T("bedrock_locked_text",
              "Minecraft is downloaded from the Microsoft Store with your own account, which has "
              "to own the game. Once the download is signed in, every build Microsoft offers is "
              "listed here."), "muted", wrap=True, size=8.5))
        locked_row = QHBoxLayout()
        locked_row.addWidget(button(T("bedrock_store_signin", "Sign in to download"), "primary",
                                    on_click=self._store_sign_in))
        locked_row.addStretch()
        self.version_locked.body.addLayout(locked_row)
        lay.addWidget(self.version_card)
        lay.addWidget(self.version_locked)

        # ── what is downloaded ──
        lay.addWidget(section_label(T("bedrock_builds", "Downloaded builds")))
        self.builds_card = Card()
        self.builds_body = QVBoxLayout()
        self.builds_body.setSpacing(4)
        self.builds_card.body.addLayout(self.builds_body)
        self.builds_note = label(
            T("bedrock_builds_note",
              "Worlds, settings, screenshots and packs are kept with your profile, not in these "
              "folders, so removing a build removes only the download."),
            "faint", wrap=True, size=8.5)
        self.builds_card.add(self.builds_note)
        lay.addWidget(self.builds_card)

        # ── the rest ──
        lay.addWidget(section_label(T("bedrock_maintenance", "Engine and prefix")))
        self.engine_card = Card()
        self.engine_line = label("", "muted", wrap=True, size=9)
        self.engine_card.add(self.engine_line)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button(T("bedrock_update_engine", "Update BedrockOnLinux"),
                             icon_name="refresh", on_click=self._update_engine))
        row.addWidget(button(T("bedrock_repair", "Repair the Windows environment"),
                             on_click=self._repair))
        row.addWidget(button(T("bedrock_check", "Check this system"), on_click=self._diagnose))
        row.addStretch()
        row.addWidget(button(T("bedrock_open_folder", "Open folder"), "ghost",
                             icon_name="folder",
                             on_click=lambda: self.ctl.api.ui.open_path(runtime.BASE)))
        self.engine_card.body.addLayout(row)
        lay.addWidget(self.engine_card)
        lay.addStretch()

        self.refresh()

    # ── reading the state ──
    def refresh(self) -> None:
        self.account_line.setText(T("bedrock_checking", "Checking…"))
        self.ctl.api.jobs.run_async(runtime.status, on_done=self._got_state,
                                    on_error=lambda exc: self.account_line.setText(str(exc)))

    def _got_state(self, state: dict) -> None:
        self.state = state or {}
        signed_in = bool(self.state.get("signed_in"))
        store = bool(self.state.get("store_signed_in"))
        gamertag = self.state.get("gamertag") or ""
        bits = []
        bits.append(T("bedrock_signed_in_as", "Signed in as {who}", who=gamertag) if signed_in
                    else T("bedrock_not_signed_in", "Not signed in to play"))
        bits.append(T("bedrock_store_ready", "the Store download is signed in") if store
                    else T("bedrock_store_not_ready", "the Store download is not signed in yet"))
        self.account_line.setText(" · ".join(bits))
        self.signin_btn.setVisible(not signed_in)
        self.store_btn.setVisible(not store)
        self.signout_btn.setVisible(signed_in)
        self.version_card.setVisible(store)
        self.version_locked.setVisible(not store)

        self.engine_line.setText(T(
            "bedrock_engine_line",
            "BedrockOnLinux {version} · everything it installs lives in {path}",
            version=self.state.get("bol_version") or "—", path=str(runtime.BASE)))
        current = self.state.get("mc_version") or ""
        self.version_note.setText(
            T("bedrock_current_build", "Playing build {version}.", version=current) if current
            else T("bedrock_no_build", "No build is installed yet."))
        if store:
            self._load_editions()
        self._load_builds()

    def _load_editions(self) -> None:
        def work():
            return runtime.quiet_probe("editions", "--beta", default={}) or {}

        def done(result):
            editions = result.get("editions") or []
            self.edition.blockSignals(True)
            self.edition.clear()
            for item in editions:
                self.edition.addItem(item["name"], item["id"])
            wanted = self.state.get("edition") or "release"
            index = self.edition.findData(wanted)
            if index >= 0:
                self.edition.setCurrentIndex(index)
            self.edition.blockSignals(False)
            self._load_versions()
        self.ctl.api.jobs.run_async(work, on_done=done, on_error=lambda exc: None)

    def _load_versions(self, *, refresh: bool = False) -> None:
        edition = self.edition.currentData()
        if not edition:
            return
        self.version.clear()
        self.version.addItem(T("bedrock_looking", "Looking…"))
        self.version.setEnabled(False)
        args = [edition] + (["--refresh"] if refresh else [])

        def work():
            return runtime.quiet_probe("versions", *args, default={}) or {}

        def done(result):
            self.versions = result.get("versions") or []
            self.version.clear()
            for item in self.versions:
                mark = T("bedrock_have_it", " (downloaded)") if item.get("installed") else ""
                self.version.addItem(f"{item['version']}{mark}", item["version"])
            self.version.setEnabled(bool(self.versions))
            if not self.versions:
                self.version.addItem(T("bedrock_none_listed", "Nothing listed"))
        self.ctl.api.jobs.run_async(work, on_done=done, on_error=lambda exc: None)

    def _load_builds(self) -> None:
        while self.builds_body.count():
            item = self.builds_body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        def work():
            return runtime.quiet_probe("builds", default={}) or {}

        def done(result):
            builds = result.get("builds") or []
            if not builds:
                self.builds_body.addWidget(label(
                    T("bedrock_builds_empty", "Nothing downloaded yet."), "muted", size=9))
                self.builds_note.hide()
                return
            self.builds_note.show()
            for build in builds:
                self.builds_body.addWidget(self._build_row(build))
        self.ctl.api.jobs.run_async(work, on_done=done, on_error=lambda exc: None)

    def _build_row(self, build: dict) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 2, 0, 2)
        line.setSpacing(8)
        notes = []
        if build.get("in_use"):
            notes.append(T("bedrock_in_use", "in use"))
        if not build.get("playable"):
            notes.append(T("bedrock_incomplete", "incomplete"))
        text = f"{build.get('version', '?')}  ·  {format_size(build.get('size') or 0)}"
        if notes:
            text += "  ·  " + ", ".join(notes)
        line.addWidget(ElidedLabel(text, size=9.5), 1)
        remove = button(T("bedrock_remove_build", "Remove"), "danger",
                        on_click=lambda _=False, b=build: self._remove_build(b))
        remove.setEnabled(bool(build.get("managed")) and not build.get("in_use"))
        line.addWidget(remove)
        return row

    # ── doing things ──
    def _sign_in(self) -> None:
        if SignInDialog(self.ctl, self).exec():
            self.refresh()

    def _store_sign_in(self) -> None:
        if SignInDialog(self.ctl, self, store=True).exec():
            self.refresh()

    def _sign_out(self) -> None:
        if not confirm(self, T("bedrock_signout", "Sign out"),
                       T("bedrock_signout_text",
                         "Playrax will forget the linked Microsoft account. Your worlds and "
                         "downloaded builds are kept."), danger=True):
            return
        self.ctl.api.jobs.run_async(lambda: runtime.probe("logout"),
                                    on_done=lambda _: self.refresh(),
                                    on_error=lambda exc: alert(self, "Minecraft: Bedrock",
                                                               str(exc), kind="error"))

    def _install_build(self) -> None:
        edition = self.edition.currentData()
        build = self.version.currentData()
        if not edition or not build:
            return
        if not self.state.get("store_signed_in"):
            alert(self, T("bedrock_need_store", "Sign in to download first"),
                  T("bedrock_need_store_text",
                    "Minecraft comes from the Microsoft Store with your own account, so the "
                    "download has to be signed in before a build can be fetched."),
                  kind="warning")
            return
        if self.ctl.install_build(edition, build):
            self.close_dialog()

    def _remove_build(self, build: dict) -> None:
        if not confirm(self, T("bedrock_remove_build", "Remove"),
                       T("bedrock_remove_build_text",
                         "Remove the {version} download? Worlds and settings are kept.",
                         version=build.get("version", "")), danger=True):
            return
        self.ctl.api.jobs.run_async(
            lambda: runtime.probe("remove-build", str(build.get("path", ""))),
            on_done=lambda _: self._load_builds(),
            on_error=lambda exc: alert(self, "Minecraft: Bedrock", str(exc), kind="error"))

    def _update_engine(self) -> None:
        if self.ctl.update_engine():
            self.close_dialog()

    def _repair(self) -> None:
        if not confirm(self, T("bedrock_repair", "Repair the Windows environment"),
                       T("bedrock_repair_text",
                         "The Wine prefix is rebuilt from scratch. Your worlds, settings and "
                         "downloaded builds are kept.")):
            return
        if self.ctl.repair():
            self.close_dialog()

    def _diagnose(self) -> None:
        def work():
            return runtime.quiet_probe("diagnose", default={}) or {}

        def done(result):
            findings = result.get("findings") or []
            alert(self, T("bedrock_check", "Check this system"),
                  T("bedrock_check_ok", "Nothing looks wrong.") if not findings
                  else T("bedrock_check_found", "{n} thing(s) worth knowing about:",
                         n=len(findings)),
                  kind="info" if not findings else "warning",
                  details="\n".join(f"• {line}" for line in findings))
        self.ctl.api.jobs.run_async(work, on_done=done,
                                    on_error=lambda exc: alert(self, "Minecraft: Bedrock",
                                                               str(exc), kind="error"))

    def close_dialog(self) -> None:
        """Get out of the way so the work can be watched where it is shown."""
        from PySide6.QtWidgets import QDialog
        parent = self.parent()
        while parent is not None and not isinstance(parent, QDialog):
            parent = parent.parent()
        if parent is not None:
            parent.accept()
