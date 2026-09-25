"""Settings → Minecraft (defaults for every instance)."""

from __future__ import annotations

import shutil

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from playrax.api import run_async
from playrax.api.run import dir_size, format_size
from playrax.api.ui import Card, FormRow, ToggleRow, button, confirm, label, section_label

from . import java as J, versions as V
from .ui_common import T
from .ui_editor import _total_ram_mib
from .ui_content import _open


class SettingsPage(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        s = ctl.settings
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(26, 8, 26, 26)
        self.lay.setSpacing(12)
        self.lay.addWidget(label("Minecraft: Java Edition", "title"))
        self.lay.addWidget(label(T("mc_settings_global_sub", "Defaults for every instance. An instance can "
                                   "override most of these in its own Settings page."), "muted", wrap=True))

        card = self._section(T("mc_account", "Account"))
        name = QLineEdit(s.get("username", "Player"))
        name.setMaxLength(16)
        name.editingFinished.connect(lambda: ctl.set_setting("username", name.text().strip() or "Player"))
        card.add(FormRow(T("mc_player_name", "Player name"), name,
                         T("mc_offline_hint", "Offline account: singleplayer, LAN and offline-mode servers. "
                           "Online servers and Realms need a Microsoft login, which isn't supported yet."),
                         control_stretch=1))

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
        self._toggle(card, "waylandX11Compat", T("mc_x11", "Run through XWayland"),
                     T("mc_x11_hint", "Recommended on Wayland: Minecraft's native Wayland support still has "
                       "cursor and window glitches."))
        self._toggle(card, "enableGameMode", T("mc_gamemode", "Feral GameMode"),
                     "" if shutil.which("gamemoderun") else T("mc_not_installed", "Not installed on this system."))
        self._toggle(card, "enableMangoHud", T("mc_mangohud", "MangoHud overlay"),
                     "" if shutil.which("mangohud") else T("mc_not_installed", "Not installed on this system."))
        self._toggle(card, "libraryEntries", T("mc_library_entries", "Show every instance in the library"),
                     T("mc_library_entries_hint", "Adds an entry per instance next to “Minecraft: Java Edition”, "
                       "with its own play time – and lets several instances run at once."))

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

        run_async(J.detect, True, on_done=done)

    def _measure(self) -> None:
        def measure():
            parts = {}
            for name in ("instances", "versions", "libraries", "assets", "runtime", "tmp", "natives"):
                p = V.ROOT / name
                parts[name] = dir_size(p) if p.exists() else 0
            return parts

        def done(parts):
            total = sum(parts.values())
            detail = ", ".join(f"{k} {format_size(v)}" for k, v in parts.items() if v)
            self.storage.setText(T("mc_storage", "{path} uses {total} ({detail})", path=str(V.ROOT),
                                   total=format_size(total), detail=detail))

        run_async(measure, on_done=done)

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
