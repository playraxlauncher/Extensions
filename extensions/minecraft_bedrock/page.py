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

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.run import format_size, version_key
from playrax.api.ui import (Card, ElidedLabel, EnvTable, FormRow, Segmented, ToggleRow, alert,
                            button, confirm, label, section_label)

from . import runtime, signin


def T(key: str, fallback: str, **kwargs) -> str:
    """This extension's own strings, falling back to English it carries itself."""
    text = tr(key, **kwargs)
    return fallback.format(**kwargs) if text == key else text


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
        self._quiet = False             # the page is filling itself in

        # A scroll area hides the horizontal bar, so a page that insists on
        # being wide has its right-hand side quietly cut off instead.
        self.setMinimumWidth(420)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 12, 10, 12)
        outer.setSpacing(14)

        # ── before anything else is of any use ──
        self.setup_card = Card()
        self.setup_card.add(label(tr("gameext_not_installed_title", name=controller.spec.name),
                                  size=12.5, bold=True))
        self.setup_card.add(label(controller.install_note, "muted", wrap=True, size=9))
        setup_row = QHBoxLayout()
        self.setup_btn = button(controller.install_label, "primary", on_click=self._set_up)
        setup_row.addWidget(self.setup_btn)
        setup_row.addStretch()
        self.setup_card.body.addLayout(setup_row)
        outer.addWidget(self.setup_card)
        self.rest = QWidget()
        lay = QVBoxLayout(self.rest)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        outer.addWidget(self.rest)
        outer.addStretch()

        # ── why it will not start, when it will not ──
        # Above the account, because it outranks everything else on the page:
        # while it is up, nothing below it can lead to a game that runs.
        self.gpu_card = Card()
        self.gpu_title = label(T("bedrock_gpu_title", "Minecraft will not start"), "subtitle")
        self.gpu_card.add(self.gpu_title)
        self.gpu_line = label("", "muted", wrap=True, size=9)
        self.gpu_card.add(self.gpu_line)
        self.gpu_how = label("", "faint", wrap=True, size=8.5)
        self.gpu_card.add(self.gpu_how)
        self.gpu_copy = button(T("bedrock_gpu_copy", "Copy the command"), icon_name="copy",
                               on_click=self._copy_gpu_command)
        copy_row = QHBoxLayout()
        copy_row.addWidget(self.gpu_copy)
        copy_row.addStretch()
        self.gpu_card.body.addLayout(copy_row)
        self.gpu_card.setVisible(False)
        lay.addWidget(self.gpu_card)

        # ── the account ──
        lay.addWidget(section_label(T("bedrock_account", "Microsoft account")))
        self.account_card = Card()
        self.account_line = label("", wrap=True)
        self.account_card.add(self.account_line)
        self.account_hint = label(
            T("bedrock_account_hint",
              "Minecraft is downloaded from the Microsoft Store with your own account, which has "
              "to own the game, and the same account signs you in to play online. You sign in "
              "once, on Microsoft's own page; Playrax never sees your password."),
            "muted", wrap=True, size=8.5)
        self.account_card.add(self.account_hint)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.signin_btn = button(T("bedrock_signin", "Sign in"), "primary",
                                 on_click=self._sign_in)
        self.signout_btn = button(T("bedrock_signout", "Sign out"), on_click=self._sign_out)
        for widget in (self.signin_btn, self.signout_btn):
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
        self.version.currentIndexChanged.connect(lambda _: self._say_what_install_does())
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
        self.locked_title = label("", wrap=True, size=10)
        self.version_locked.add(self.locked_title)
        self.locked_text = label("", "muted", wrap=True, size=8.5)
        self.version_locked.add(self.locked_text)
        locked_row = QHBoxLayout()
        self.store_btn = button(T("bedrock_store_signin", "Sign in to download"), "primary",
                                on_click=self._store_sign_in)
        locked_row.addWidget(self.store_btn)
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

        # ── how it runs ──
        # BedrockOnLinux's own settings, which Playrax had never offered: with
        # no launcher window of its own there was nowhere to change them, so a
        # person who needed OpenGL or an uncapped frame rate had to edit
        # settings.json by hand. Written through BedrockOnLinux's own writer,
        # and read with its own defaults, so this page and its command line
        # cannot disagree about what "unset" means.
        lay.addWidget(section_label(T("bedrock_graphics", "Graphics and input")))
        self.settings_card = Card()
        self.renderer = Segmented([("auto", T("bedrock_renderer_auto", "Automatic")),
                                   ("opengl", T("bedrock_renderer_gl", "OpenGL"))])
        self.settings_card.add(FormRow(
            T("bedrock_renderer", "Renderer"), self.renderer,
            T("bedrock_renderer_hint",
              "Minecraft renders with Direct3D 12 through vkd3d-proton. OpenGL is the "
              "fallback for a driver that cannot manage that.")))
        self.input_backend = Segmented([("auto", T("bedrock_input_auto", "Automatic")),
                                        ("wayland", T("bedrock_input_wayland", "Wayland")),
                                        ("x11", T("bedrock_input_x11", "X11"))])
        self.settings_card.add(FormRow(
            T("bedrock_input", "Input"), self.input_backend,
            T("bedrock_input_hint",
              "Which backend Wine takes keyboard and mouse through. Automatic picks "
              "Wayland where the session offers it.")))
        self.toggles: dict[str, ToggleRow] = {}
        for name, title, note in (
            ("limit_frame_rate",
             T("bedrock_limit_fps", "Limit the frame rate"),
             T("bedrock_limit_fps_hint",
               "Caps the frame rate to the display. Off lets it run free, which is "
               "hotter and, on a compositing desktop, usually no smoother.")),
            ("ray_tracing",
             T("bedrock_rt", "Offer ray tracing"),
             T("bedrock_rt_hint",
               "Only has an effect where the Vulkan driver exposes ray tracing to begin "
               "with; Check this system says whether yours does.")),
            ("confine_cursor",
             T("bedrock_confine", "Keep the pointer in the window"),
             T("bedrock_confine_hint",
               "Stops the mouse leaving the game onto another monitor while you look "
               "around.")),
            ("gamescope",
             T("bedrock_gamescope", "Run inside gamescope"),
             T("bedrock_gamescope_hint",
               "A nested compositor. Helps with scaling and a stubborn fullscreen, and "
               "is ignored when gamescope is not installed.")),
            ("xbl_presence",
             T("bedrock_presence", "Xbox Live presence"),
             T("bedrock_presence_hint",
               "Shows you online to Xbox friends while you play.")),
            ("warn_offline_play",
             T("bedrock_warn_offline", "Warn before playing signed out"),
             T("bedrock_warn_offline_hint",
               "Signed out, worlds are single-player and LAN only — no Realms, servers "
               "or Marketplace.")),
            ("diagnostics",
             T("bedrock_diag", "Advanced diagnostics"),
             T("bedrock_diag_hint",
               "Verbose logging from BedrockOnLinux and Wine, in this game's log. For "
               "working out why something failed; slower.")),
        ):
            row = ToggleRow(title, note, False)
            row.toggled.connect(lambda on, key=name: self._save_setting(key, on))
            self.toggles[name] = row
            self.settings_card.add(row)
        self.renderer.changed.connect(lambda key: self._save_setting("renderer", key))
        self.input_backend.changed.connect(
            lambda key: self._save_setting("input_backend", key))
        # Off until BedrockOnLinux has said how they stand: drawn before that,
        # every one of them would claim to be switched off.
        self.settings_card.setEnabled(False)
        lay.addWidget(self.settings_card)

        lay.addWidget(section_label(T("bedrock_env", "Extra environment variables")))
        self.env_card = Card()
        self.env_table = EnvTable({})
        self.env_card.add(self.env_table)
        self.env_card.add(label(
            T("bedrock_env_hint",
              "Passed to Minecraft and to Wine. BedrockOnLinux sets some of these itself "
              "and will say so in the log if one of yours replaces one of its own."),
            "faint", wrap=True, size=8.5))
        env_row = QHBoxLayout()
        env_row.addStretch()
        env_row.addWidget(button(T("bedrock_env_save", "Save variables"),
                                 on_click=self._save_env))
        self.env_card.body.addLayout(env_row)
        lay.addWidget(self.env_card)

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
        self.check_btn = button(T("bedrock_check", "Check this system"), on_click=self._diagnose)
        row.addWidget(self.check_btn)
        row.addStretch()
        row.addWidget(button(T("bedrock_open_folder", "Open folder"), "ghost",
                             icon_name="folder",
                             on_click=lambda: self.ctl.api.ui.open_path(runtime.BASE)))
        self.engine_card.body.addLayout(row)
        lay.addWidget(self.engine_card)

        # Something may be going on when this is opened, and what is on the page is another thing once it is over.
        self._waiting = QTimer(self)
        self._waiting.setInterval(1000)
        self._waiting.timeout.connect(self._still_busy)
        self.refresh()

    def _still_busy(self) -> None:
        if not self.ctl.busy():
            self._waiting.stop()
            self.refresh()

    # ── reading the state ──
    def refresh(self) -> None:
        """Draw what is known now, then let BedrockOnLinux correct it.

        Everything on this page comes out of four small files, so the first
        draw needs no thread and no waiting – the page is never "Checking…".
        The probe still gets the last word, in the background, because it is
        the authority on where BedrockOnLinux keeps things.
        """
        there = runtime.installed()
        self.setup_card.setVisible(not there)
        self.setup_btn.setEnabled(not self.ctl.busy())
        self.rest.setVisible(there)
        if self.ctl.busy():
            self._waiting.start()
        if not there:
            return
        self._got_state(runtime.status())
        self._load_settings()
        self._ask(runtime.confirm, self._confirmed)

    def _set_up(self) -> None:
        if self.ctl.install():
            self.close_dialog()
        self.refresh()

    def _ask(self, work, done, failed=None) -> None:
        """Ask BedrockOnLinux something, and forget the answer if the page has gone."""
        self.ctl.api.jobs.run_async(work, on_done=done, until=self,
                                    on_error=failed or (lambda exc: None))

    def _complain(self, exc: Exception) -> None:
        alert(self, "Minecraft: Bedrock", str(exc), kind="error")

    def _confirmed(self, state: dict) -> None:
        """The probe's answer. Redraw only if it says something different."""
        if (state or {}) != self.state:
            self._got_state(state)

    def _got_state(self, state: dict) -> None:
        before, self.state = self.state, state or {}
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
        self.signout_btn.setVisible(signed_in)
        self.version_card.setVisible(store)
        self.version_locked.setVisible(not store)
        # One sign-in does for both. This is for the rare time it did not reach the download.
        self.store_btn.setVisible(signed_in)
        self.locked_title.setText(T("bedrock_locked_title", "Sign in to the Store to see the builds") if signed_in
                                  else T("bedrock_locked_first", "Sign in to see the builds"))
        self.locked_text.setText(
            T("bedrock_locked_text", "The download has a sign-in of its own, with the same account. Every build "
                                     "Microsoft offers is listed here afterwards.") if signed_in
            else T("bedrock_locked_first_text", "Every build Microsoft offers is listed here once you have signed in above."))

        self.engine_line.setText(T(
            "bedrock_engine_line",
            "BedrockOnLinux {version} · everything it installs lives in {path}",
            version=self.state.get("bol_version") or "—", path=str(runtime.BASE)))
        self._show_gpu_block()
        # Each of these is a question of its own, so only when what it is about
        # is not what it was.
        def differs(*keys) -> bool:
            return not before or any(before.get(k) != self.state.get(k) for k in keys)

        if store and differs("store_signed_in", "edition"):
            self._load_editions()
        if differs("game_dir", "mc_version", "playable"):
            self._load_builds()
            if before and self.versions:
                self._load_versions()
        self._say_what_install_does()

    # ── why it will not start ──
    def _show_gpu_block(self) -> None:
        """Say what BedrockOnLinux is refusing, and what clears it.

        Playrax does not clear it. The refusal is what stands between a known
        driver fault and a machine that locks up rendering Minecraft a second
        time, so acknowledging it is somebody saying they have looked — not a
        thing a launcher should do on the way past. What this page owes the
        person is the reason, which is otherwise printed nowhere they looked.
        """
        blocked = bool(self.state.get("gpu_blocked"))
        self.gpu_card.setVisible(blocked)
        if not blocked:
            return
        detail = str(self.state.get("gpu_detail") or self.state.get("gpu_message") or "")
        self.gpu_line.setText(T(
            "bedrock_gpu_text",
            "BedrockOnLinux stopped before starting Wine, Vulkan or Minecraft, because the "
            "last graphics session did not come back cleanly. Nothing is missing and nothing "
            "is broken in this installation.") + (f"\n\n{detail}" if detail else ""))
        self.gpu_copy.setVisible(bool(self.state.get("gpu_can_acknowledge")))
        if self.state.get("gpu_can_acknowledge"):
            self.gpu_how.setText(T(
                "bedrock_gpu_clear",
                "It was a previous boot, so it can be cleared once you are satisfied the "
                "graphics driver is in order, with this command in a terminal:\n\n{command}",
                command=runtime.terminal_command("doctor", "--acknowledge-gpu-crash")))
        else:
            self.gpu_how.setText(T(
                "bedrock_gpu_reboot_text",
                "It happened during this boot, so it cannot be cleared yet — look at the "
                "graphics driver and reboot first."))

    def _copy_gpu_command(self) -> None:
        QApplication.clipboard().setText(
            runtime.terminal_command("doctor", "--acknowledge-gpu-crash"))
        self.gpu_copy.setText(T("bedrock_code_copied", "Copied"))

    # ── how it runs ──
    def _load_settings(self) -> None:
        """Read BedrockOnLinux's settings off the interface thread."""
        def done(result):
            values = (result or {}).get("settings") or {}
            if not values:
                return
            # Set without reporting: assigning a value fires the signal, and a
            # signal here would write the value straight back.
            self._quiet = True
            try:
                self.renderer.set_value(str(values.get("renderer") or "auto"))
                self.input_backend.set_value(str(values.get("input_backend") or "auto"))
                for name, row in self.toggles.items():
                    row.toggle.setChecked(bool(values.get(name)))
                # EnvTable fills itself from its constructor and has no setter,
                # so the rows are replaced rather than the widget.
                self.env_table.table.setRowCount(0)
                for key, value in runtime.env_pairs(
                        str(values.get("custom_env") or "")).items():
                    self.env_table.add_row(key, value)
            finally:
                self._quiet = False
            self.settings_card.setEnabled(True)

        self._ask(runtime.game_settings, done)

    def _save_setting(self, name: str, value) -> None:
        if not self._quiet:
            self._save({name: value})

    def _save_env(self) -> None:
        self._save({"custom_env": runtime.env_text(self.env_table.value())})

    def _save(self, values: dict) -> None:
        self._ask(lambda: runtime.set_game_settings(values), lambda _: None,
                  lambda exc: alert(self, T("bedrock_setting_failed", "That setting was not saved"),
                                    str(exc), kind="error"))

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
        self._ask(work, done)

    def _load_versions(self, *, refresh: bool = False) -> None:
        edition = self.edition.currentData()
        if not edition:
            return
        self.versions = []
        self.version.clear()
        self.version.addItem(T("bedrock_looking", "Looking…"))
        self.version.setEnabled(False)
        self._say_what_install_does()
        args = [edition] + (["--refresh"] if refresh else [])

        def work():
            return runtime.quiet_probe("versions", *args, default={}) or {}

        def done(result):
            if self.edition.currentData() != edition:
                return                  # looking at the other one by now
            self.versions = result.get("versions") or []
            self.version.clear()
            for item in self.versions:
                mark = T("bedrock_have_it", " (downloaded)") if item.get("installed") else ""
                self.version.addItem(f"{item['version']}{mark}", item["version"])
            self.version.setEnabled(bool(self.versions))
            if not self.versions:
                self.version.addItem(T("bedrock_none_listed", "Nothing listed"))
            self.version.setCurrentIndex(max(0, self.version.findData(self._playing())))
            self._say_what_install_does()
        self._ask(work, done)

    def _playing(self) -> str:
        """The build that Play starts, if it is one of the edition that is looked at."""
        there = self.state.get("playable") and (self.state.get("edition") or "release") == self.edition.currentData()
        return str(self.state.get("mc_version") or "") if there else ""

    def _say_what_install_does(self) -> None:
        """The button under the list says what it would do with the build that is chosen, and is not there for nothing."""
        chosen, playing = str(self.version.currentData() or ""), self._playing()
        item = next((v for v in self.versions if v["version"] == chosen), None)
        newest = self.versions[0]["version"] if self.versions else ""
        busy = self.ctl.busy()
        self.install_btn.setVisible(item is not None and (busy or chosen != playing))
        self.install_btn.setEnabled(item is not None and not busy)
        if busy:
            words = T("bedrock_working", "Working on it…")
        elif item is not None and item.get("installed"):
            words = T("bedrock_use_build", "Play this one")
        elif playing and chosen and version_key(chosen) > version_key(playing):
            words = T("bedrock_update_to_build", "Update to this build")
        else:
            words = T("bedrock_install_build", "Install this build")
        self.install_btn.setText(words)
        note = T("bedrock_current_build", "Playing build {version}.", version=playing) if playing else T("bedrock_no_build", "No build is installed yet.") \
            if not self.state.get("mc_version") else T("bedrock_current_build", "Playing build {version}.", version=self.state["mc_version"])
        if playing and newest and version_key(newest) > version_key(playing):
            note += " " + T("bedrock_newer_build", "{version} is newer.", version=newest)
        self.version_note.setText(note)

    def _load_builds(self) -> None:
        def work():
            return runtime.quiet_probe("builds", default={}) or {}

        def done(result):
            builds = result.get("builds") or []
            while self.builds_body.count():
                item = self.builds_body.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            if not builds:
                self.builds_body.addWidget(label(
                    T("bedrock_builds_empty", "Nothing downloaded yet."), "muted", size=9))
                self.builds_note.hide()
                return
            self.builds_note.show()
            for build in builds:
                self.builds_body.addWidget(self._build_row(build))
        self._ask(work, done)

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
        if signin.sign_in(self.ctl, self):
            self._account_changed()

    def _store_sign_in(self) -> None:
        if signin.store_sign_in(self.ctl, self):
            self._account_changed()

    def _account_changed(self) -> None:
        """A sign-in or a sign-out changes what the Play button should offer."""
        runtime.forget_confirmation()
        self.refresh()
        self.ctl.refresh()

    def _sign_out(self) -> None:
        if not confirm(self, T("bedrock_signout", "Sign out"),
                       T("bedrock_signout_text",
                         "Playrax will forget the linked Microsoft account. Your worlds and "
                         "downloaded builds are kept."), danger=True):
            return
        self._ask(lambda: runtime.probe("logout"), lambda _: self._account_changed(),
                  self._complain)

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
        self._ask(lambda: runtime.probe("remove-build", str(build.get("path", ""))),
                  lambda _: (self._load_builds(), self._load_versions()), self._complain)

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
        self.check_btn.setEnabled(False)
        self.check_btn.setText(T("bedrock_checking", "Checking…"))

        def over() -> None:
            self.check_btn.setEnabled(True)
            self.check_btn.setText(T("bedrock_check", "Check this system"))

        def done(result):
            over()
            findings = result.get("findings") or []
            alert(self, T("bedrock_check", "Check this system"),
                  T("bedrock_check_ok", "Nothing looks wrong.") if not findings
                  else T("bedrock_check_found", "{n} thing(s) worth knowing about:",
                         n=len(findings)),
                  kind="info" if not findings else "warning",
                  details="\n".join(f"• {line}" for line in findings))
        def failed(exc):
            over()
            self._complain(exc)
        self._ask(lambda: runtime.probe("diagnose"), done, failed)

    def close_dialog(self) -> None:
        """Get out of the way so the work can be watched where it is shown."""
        window = self.window()
        if isinstance(window, QDialog):
            window.accept()
