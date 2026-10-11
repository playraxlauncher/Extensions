"""Settings → Minecraft (defaults for every instance)."""

from __future__ import annotations

import shutil

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from playrax.api.run import dir_size, format_size
from playrax.api.ui import Card, EnvTable, FormRow, ToggleRow, button, confirm, label, section_label

from . import java as J, tasks, versions as V
from .ui_common import T
from .ui_editor import _total_ram_mib
from .ui_content import _open


class SettingsPage(QWidget):
    def __init__(self, ctl, parent=None, *, embedded: bool = False):
        """``embedded``: inside the game's Properties window, which already names the game."""
        super().__init__(parent)
        self.ctl = ctl
        s = ctl.settings
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(26, 8, 26, 26)
        self.lay.setSpacing(12)
        if not embedded:
            self.lay.addWidget(label("Minecraft: Java Edition", "title"))
        self.lay.addWidget(label(T("mc_settings_global_sub", "Defaults for every instance. An instance can "
                                   "override most of these in its own Settings page."), "muted", wrap=True))

        card = self._section(T("mc_account", "Account"))
        from .ui_accounts import AccountPicker
        card.add(FormRow(T("mc_play_as", "Play as"),
                         AccountPicker(ctl, s.get("account") or "offline",
                                       lambda v: ctl.set_setting("account", v or "offline")),
                         control_stretch=1))
        name = QLineEdit(s.get("username", "Player"))
        name.setMaxLength(16)
        name.editingFinished.connect(lambda: ctl.set_setting("username", name.text().strip() or "Player"))
        card.add(FormRow(T("mc_player_name", "Offline name"), name, control_stretch=1))
        card.add(label(T("mc_play_as_hint", "A Microsoft account that owns Minecraft plays online servers and "
                         "Realms with its own name and skin. Offline works for singleplayer, LAN and "
                         "offline-mode servers. Each instance can choose for itself."), "muted", wrap=True, size=8.5))

        card = self._section(T("mc_memory", "Memory"))
        total = _total_ram_mib()
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        for key, text, lo, step in (("minMemory", T("mc_min", "Minimum"), 256, 256),
                                    ("maxMemory", T("mc_max", "Maximum"), 512, 512)):
            spin = QSpinBox()
            spin.setRange(lo, max(1024, total))
            spin.setSingleStep(step)
            spin.setSuffix(" MiB")
            spin.setValue(int(s.get(key)))
            spin.setMinimumWidth(130)
            spin.valueChanged.connect(lambda v, k=key: ctl.set_setting(k, v))
            rl.addWidget(label(text))
            rl.addWidget(spin)
            rl.addSpacing(12)
        rl.addStretch()
        card.add(row)
        card.add(label(T("mc_memory_hint_short", "Your PC has {ram} GiB of RAM.", ram=round(total / 1024)),
                       "muted", size=8.5))

        card = self._section("Java")
        self._toggle(card, "autoDownloadJava", T("mc_auto_java", "Download the right Java automatically"),
                     T("mc_auto_java_hint", "Each Minecraft version needs a specific Java (8 for 1.16 and older, "
                       "17, 21, 25 for newer ones). When it isn't installed, Mojang's official runtime is "
                       "downloaded into the Minecraft folder."))
        self.java_list = label(T("mc_loading", "Loading…"), "muted", wrap=True, size=8.5)
        card.add(self.java_list)
        buttons = QHBoxLayout()
        buttons.addWidget(button(T("mc_rescan", "Scan again"), icon_name="refresh", on_click=self._scan_java))
        buttons.addStretch()
        card.body.addLayout(buttons)
        jvm = QLineEdit(s.get("jvmArgs", ""))
        jvm.setPlaceholderText("-XX:+UseZGC -XX:+ZGenerational")
        jvm.editingFinished.connect(lambda: ctl.set_setting("jvmArgs", jvm.text().strip()))
        card.add(FormRow(T("mc_jvm_args", "Extra JVM arguments"), jvm, control_stretch=1))

        card = self._section(T("mc_game", "Game"))
        display = QComboBox()
        for value, text in (("auto", T("mc_display_auto", "Automatic")),
                            ("wayland", T("mc_display_wayland", "Native Wayland")),
                            ("x11", T("mc_display_x11", "XWayland / X11"))):
            display.addItem(text, value)
        display.setCurrentIndex(max(0, display.findData(s.get("displayServer") or "auto")))
        display.currentIndexChanged.connect(lambda _i: ctl.set_setting("displayServer", display.currentData()))
        card.add(FormRow(T("mc_display", "Display server"), display,
                         T("mc_display_hint", "Automatic runs Minecraft 26.1 and newer natively on Wayland – "
                           "through XWayland their mouse look breaks – and older versions through XWayland, "
                           "where they have fewer window and cursor problems."), control_stretch=1))
        size_row = QWidget()
        sl = QHBoxLayout(size_row)
        sl.setContentsMargins(0, 0, 0, 0)
        for key, text in (("windowWidth", T("mc_width", "Width")), ("windowHeight", T("mc_height", "Height"))):
            spin = QSpinBox()
            spin.setRange(0, 7680)
            spin.setSingleStep(10)
            spin.setSuffix(" px")
            spin.setSpecialValueText(T("mc_default", "Default"))
            spin.setValue(int(s.get(key) or 0))
            spin.setMinimumWidth(120)
            spin.valueChanged.connect(lambda v, k=key: ctl.set_setting(k, v))
            sl.addWidget(label(text))
            sl.addWidget(spin)
            sl.addSpacing(12)
        sl.addStretch()
        card.add(FormRow(T("mc_window_size", "Window size"), size_row, control_stretch=1))
        self._toggle(card, "launchMaximised", T("mc_fullscreen", "Start in fullscreen"))
        self._toggle(card, "enableGameMode", T("mc_gamemode", "Feral GameMode"),
                     "" if shutil.which("gamemoderun") else T("mc_not_installed", "Not installed on this system."))
        self._toggle(card, "enableMangoHud", T("mc_mangohud", "MangoHud overlay"),
                     "" if shutil.which("mangohud") else T("mc_not_installed", "Not installed on this system."))
        self._toggle(card, "libraryEntries", T("mc_library_entries", "Show every instance in the library"),
                     T("mc_library_entries_hint", "Adds an entry per instance next to “Minecraft: Java Edition”, "
                       "with its own play time – and lets several instances run at once."))

        card = self._section(T("mc_updates_section", "Modpack updates"))
        self._toggle(card, "checkModpackUpdates", T("mc_updates_auto", "Check modpacks for updates automatically"),
                     T("mc_updates_auto_hint", "Instances made from a Modrinth modpack are checked every few "
                       "hours; the ones with a new version show up under Instances → Updates. An instance can "
                       "say otherwise in its own Settings."))
        row = QHBoxLayout()
        row.addWidget(button(T("mc_check_now", "Check now"), icon_name="refresh",
                             on_click=lambda: ctl.check_updates(manual=True)))
        row.addStretch()
        card.body.addLayout(row)

        card = self._section(T("mc_env", "Environment variables"))
        card.add(label(T("mc_env_global_hint", "Set for every instance; an instance's own variables win."),
                       "muted", wrap=True, size=8.5))
        env = EnvTable(s.get("envVars") or {})
        env.table.itemChanged.connect(lambda _: ctl.set_setting("envVars", env.value() or {}))
        env.table.model().rowsRemoved.connect(lambda *_: ctl.set_setting("envVars", env.value() or {}))
        card.add(env)

        card = self._section(T("mc_downloads", "Downloads & storage"))
        workers = QSpinBox()
        workers.setRange(1, 32)
        workers.setValue(int(s.get("downloadWorkers") or 8))
        workers.valueChanged.connect(lambda v: ctl.set_setting("downloadWorkers", v))
        card.add(FormRow(T("mc_workers", "Parallel downloads"), workers))
        self.storage = label(T("mc_measuring", "Measuring…"), "muted", wrap=True, size=8.5)
        card.add(self.storage)
        row = QHBoxLayout()
        row.addWidget(button(T("mc_action_open_root", "Open Minecraft folder"), icon_name="folder",
                             on_click=lambda: _open(V.ROOT)))
        row.addWidget(button(T("mc_cleanup", "Clean up leftovers"), icon_name="trash", on_click=self._cleanup))
        row.addStretch()
        card.body.addLayout(row)
        self.lay.addStretch()
        self._scan_java()
        self._measure()

    def _section(self, title: str) -> Card:
        self.lay.addSpacing(4)
        self.lay.addWidget(section_label(title))
        card = Card()
        self.lay.addWidget(card)
        return card

    def _toggle(self, card: Card, key: str, text: str, hint: str = "") -> None:
        row = ToggleRow(text, hint, bool(self.ctl.settings.get(key)))
        row.toggled.connect(lambda v: self.ctl.set_setting(key, bool(v)))
        card.add(row)

    def _scan_java(self) -> None:
        def done(found):
            if not found:
                self.java_list.setText(T("mc_no_java", "No Java found."))
                return
            lines = [f"Java {j.major} · {j.version} · {j.path}" + ("  (Mojang)" if j.source == "mojang" else "")
                     for j in found]
            self.java_list.setText(T("mc_found_java", "Found:") + "\n" + "\n".join(lines))

        tasks.run(self, J.detect, True, on_done=done)

    def _measure(self) -> None:
        def done(parts):
            total = sum(parts.values())
            detail = ", ".join(f"{k} {format_size(v)}" for k, v in parts.items() if v)
            self.storage.setText(T("mc_storage", "{path} uses {total} ({detail})", path=str(V.ROOT),
                                   total=format_size(total), detail=detail))

        tasks.run(self, _measure, on_done=done)

    def _cleanup(self) -> None:
        if not confirm(self, T("mc_cleanup", "Clean up leftovers"),
                       T("mc_cleanup_text", "Removes downloaded loader installers, extracted native libraries "
                         "(re-created at the next launch) and the icon cache. Instances, worlds and game files "
                         "are not touched.")):
            return
        for sub in (V.TMP_DIR, V.NATIVES_DIR, V.CACHE_DIR / "icons"):
            shutil.rmtree(sub, ignore_errors=True)
        V.ensure_dirs()
        self._measure()


def _measure() -> dict:
    parts = {}
    for name in ("instances", "versions", "libraries", "assets", "runtime", "tmp", "natives", "cache"):
        p = V.ROOT / name
        parts[name] = dir_size(p) if p.exists() else 0
    return parts
