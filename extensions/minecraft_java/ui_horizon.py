"""Horizon in the windows: making an instance of it, its build, and its mods and packs."""

from __future__ import annotations

import functools
import shutil
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from playrax.api.browser import BrowserDialog, review
from playrax.api.ui import Card, ToggleRow, alert, button, confirm, label, section_label

from . import content as C, horizon as H, horizon_mods as HM, icons as mc_icons, instances as IM, tasks
from .instances import Instance
from .ui_common import T, run_with_progress
from .ui_content import ContentPage, PageBase, ROLE


# ── jobs (worker side – no widgets) ──────────────────────────────────────────
def create_job(name: str, progress) -> Instance:
    """An instance of the newest Horizon. The rest is seen to when it is first played, by whoever plays it."""
    build = H.install_build(progress, H.newest(fresh=True))
    inst = IM.create(name, H.minecraft_of(build), {"type": "horizon", "horizon": {"follow": True}})
    H.adopt(inst, build)
    return inst


def _newest_job(inst: Instance, progress) -> tuple[str, list[str]]:
    before = H.about(inst.config).get("build")
    build = H.settle(inst, progress, look=True)
    return ("" if build == before else build), HM.turn_off_what_was_taken_down(inst)


def _again_job(inst: Instance, progress) -> str:
    """Fetch the build again and have it make its resources again."""
    build = str(H.about(inst.config).get("build") or "")
    shutil.rmtree(H.prepared_dir(build), ignore_errors=True)
    if H.newest(fresh=True)["build"] == build:       # an older one is not there to be fetched any more
        shutil.rmtree(H.build_dir(build), ignore_errors=True)
    return H.settle(inst, progress, look=True)


def _describe_job(inst: Instance, kind: C.Kind) -> list[C.ContentFile]:
    listed = {}
    try:
        listed = HM.projects()
    except Exception:                        # noqa: BLE001 – what is there is there, list or no list
        pass
    out = []
    for t in HM.there(inst, kind):
        project = listed.get(t.id) or {}
        icon = H.root() / "icons" / f"{t.id}-{t.version}.png"
        if t.id and t.path.is_file() and not icon.is_file():
            C.extract_icon(t.path, "icon.png", icon)
        out.append(C.ContentFile(t.path, t.on, t.name, t.version, str(project.get("summary") or ""),
                                 ", ".join(project.get("authors") or ()), t.id,
                                 icon=icon if t.id and icon.is_file() else None))
    return out


def _updates_job(inst: Instance, kind: C.Kind, progress) -> list:
    progress.stage(T("mc_hz_checking", "Reading Horizon's list"))
    return HM.updates(inst, kind)


# ── making one ───────────────────────────────────────────────────────────────
class NewHorizon(QWidget):
    """The page for it in the new instance window."""

    def __init__(self, changed, parent=None):
        super().__init__(parent)
        self.found: dict | None = None
        self._changed = changed
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(mc_icons.pixmap("horizon", 48))
        head.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label("Horizon", size=12, bold=True))
        self.build = label(T("mc_hz_looking", "Looking for the newest build…"), "muted", size=8.5)
        col.addWidget(self.build)
        head.addLayout(col, 1)
        head.addWidget(button(T("mc_hz_site", "Website"), icon_name="external",
                              on_click=lambda: QDesktopServices.openUrl(QUrl(H.SITE))))
        lay.addLayout(head)
        for title, text in (
                (T("mc_hz_what", "What it is"),
                 T("mc_hz_what_text", "Minecraft: Java Edition written again from scratch in Rust. It opens the same "
                   "worlds and joins the same servers, starts quicker and runs faster. It is young, and changes "
                   "several times a day.")),
                (T("mc_hz_mods", "Mods"),
                 T("mc_hz_mods_text", "It has mods, shaders and packs of its own, all of them reviewed. Nothing made "
                   "for Fabric, Forge or any other Java loader runs in it. The ones that have to be compiled together "
                   "with the game need Horizon's own launcher.")),
                (T("mc_hz_needs", "What it needs"),
                 T("mc_hz_needs_text", "It is made out of your own Minecraft: Java Edition, so it only starts for a "
                   "Microsoft account that owns it. The first start takes a minute or two longer than the others."))):
            lay.addWidget(section_label(title))
            lay.addWidget(label(text, "muted", wrap=True, size=9))
        lay.addStretch()

    def look(self) -> None:
        if self.found is None:
            tasks.run(self, H.newest, on_done=self._got, on_error=self._failed)

    def _got(self, found: dict) -> None:
        self.found = found
        self.build.setText(found["title"])
        self._changed()

    def _failed(self, exc) -> None:
        self.build.setText(str(exc))
        self._changed()


# ── its build, in the editor ─────────────────────────────────────────────────
class HorizonVersionPage(PageBase):
    """Horizon has builds, and a new one most hours."""

    def __init__(self, editor):
        super().__init__(T("mc_hz_page", "Version"))
        self.editor, self.ctl, self.inst = editor, editor.ctl, editor.inst
        card = Card()
        self.lay.addWidget(card)
        head = QHBoxLayout()
        head.setSpacing(12)
        badge = QLabel()
        badge.setPixmap(mc_icons.instance_icon(self.inst, 48))
        head.addWidget(badge)
        col = QVBoxLayout()
        self.title = label("", size=12, bold=True)
        col.addWidget(self.title)
        self.detail = label("", "muted", size=8.5)
        col.addWidget(self.detail)
        head.addLayout(col, 1)
        head.addWidget(button(T("mc_hz_again", "Install again"), icon_name="refresh", on_click=self._again))
        head.addWidget(button(T("mc_hz_newest", "Get the newest"), "primary", icon_name="download",
                              on_click=self._newest))
        card.body.addLayout(head)
        follow = ToggleRow(T("mc_hz_follow", "Follow the newest build"),
                           T("mc_hz_follow_hint", "Looks for one when you press Play, every six hours at most. Builds "
                             "are only kept for a week, so an instance left on an old one cannot be put back on it "
                             "once it is gone."),
                           bool(H.about(self.inst.config).get("follow", True)))
        follow.toggled.connect(self._follow)
        card.add(follow)
        self.lay.addWidget(label(T("mc_hz_kept", "Worlds, mods and settings stay as they are when the build changes."),
                                 "muted", wrap=True, size=8.5))
        self.lay.addStretch()
        self._say()

    def _say(self) -> None:
        h = H.about(self.inst.config)
        title = str(H.said(str(h.get("build") or "")).get("title") or h.get("build") or "?")
        self.title.setText(f"Horizon  ·  {title.removeprefix('Nightly ')}")
        self.detail.setText(T("mc_hz_is", "Minecraft {mc}, in Rust", mc=h.get("minecraft") or "?"))

    def _follow(self, on: bool) -> None:
        self.inst.set("horizon", {**H.about(self.inst.config), "follow": bool(on)})

    def _newest(self) -> None:
        ok, answer = run_with_progress(self.window(), T("mc_hz_getting", "Getting the newest Horizon…"),
                                       functools.partial(_newest_job, self.inst))
        if not ok:
            return
        got, gone = answer
        self._changed()
        said = [T("mc_hz_got", "This instance is on the newest build now.") if got
                else T("mc_hz_have", "This is the newest build already.")]
        if gone:
            said += ["", T("mc_hz_gone", "These mods were switched off, because Horizon's list has taken them down:"), *gone]
        alert(self, T("mc_hz_up_to_date", "Horizon"), "\n".join(said))

    def _again(self) -> None:
        ok, _build = run_with_progress(self.window(), T("mc_hz_reinstalling", "Installing Horizon again…"),
                                       functools.partial(_again_job, self.inst))
        if ok:
            self._changed()

    def _changed(self) -> None:
        self.editor.refresh_header()
        self._say()
        self.ctl.changed()


# ── its mods and packs, in the editor ────────────────────────────────────────
class HorizonContentPage(ContentPage):
    """The same page as every other instance's, over Horizon's folders and Horizon's list."""

    def __init__(self, ctl, inst: Instance, kind: C.Kind):
        super().__init__(ctl, inst, kind)
        self.subtitle.setText({
            "mod": T("mc_hz_mods_sub", "Tick a mod to have the game load it. Only Horizon's own mods (.hmod) run here."),
            "resourcepack": T("mc_rp_sub", "Resource packs change textures and sounds – turn them on in-game under "
                              "Options → Resource Packs."),
            "shader": T("mc_hz_sp_sub", "Choose which one to use in the game, under Options → Video Settings. Horizon "
                        "needs nothing else for them."),
        }[kind.key])

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading = True
        tasks.run(self, _describe_job, self.inst, self.kind, on_done=self._loaded, on_error=self._load_failed)

    def _toggle(self, items) -> None:
        for it in items:
            f = self._items.get(it.data(0, ROLE))
            if f is not None:
                self._switch([it], not f.enabled)

    def _switch(self, items, enabled: bool) -> None:
        if self.kind.key != "mod":
            self._populate(list(self._items.values()))       # which pack is on is chosen in the game
            return
        found = [f for it in items if (f := self._items.get(it.data(0, ROLE))) is not None and f.project_id]
        HM.switch(self.inst, {f.project_id: enabled for f in found})
        for f in found:
            f.enabled = enabled
        self._populate(list(self._items.values()))

    def _remove(self) -> None:
        paths = [Path(it.data(0, ROLE)) for it in self._selected()]
        names = ", ".join(it.text(0) for it in self._selected()[:5]) + ("…" if len(paths) > 5 else "")
        if not paths or not confirm(self, T("mc_remove_title", "Remove {n} item(s)?", n=len(paths)), names,
                                    ok_text=T("mc_remove", "Remove"), danger=True):
            return
        for path in paths:
            HM.remove(self.inst, self.kind, path)
        self.refresh()

    def _copy_in(self, files: list[Path]) -> None:
        if self.kind.key != "mod":
            super()._copy_in(files)
            return
        good = {}
        for path in files:
            said = HM.manifest(path) if path.is_file() and path.name.lower().endswith(self.kind.exts) else {}
            if said.get("id") and "native" not in said:
                good[str(said["id"])] = path
        if not good:
            alert(self, T("mc_nothing_added", "Nothing added"),
                  T("mc_hz_wrong_type", "Only Horizon's own mods (.hmod) can be added, and of those not the ones that "
                    "have to be compiled together with the game."))
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        for name, path in good.items():
            shutil.copy2(path, self.folder / f"{Path(name).name}.hmod")
        HM.switch(self.inst, dict.fromkeys(good, True))
        self.refresh()

    def _dialog(self) -> BrowserDialog:
        return BrowserDialog(T("mc_browser_title", "{kind} for {name}", kind=T(f"mc_kind_{self.kind.key}", self.kind.title), name=self.inst.name),
                             HM.HorizonCatalogue(self.inst, self.kind), self.window(), subtitle=self.inst.describe())

    def _browse(self) -> None:
        dialog = self._dialog()
        dialog.exec()
        if dialog.changed:
            self.refresh()
        dialog.deleteLater()

    def _check_updates(self) -> None:
        ok, found = run_with_progress(self.window(), T("mc_hz_updates", "Looking for updates…"),
                                      functools.partial(_updates_job, self.inst, self.kind))
        if not ok:
            return
        if not found:
            alert(self, T("mc_up_to_date", "Everything is up to date"),
                  T("mc_hz_no_updates", "Nothing newer on Horizon's list runs on this build."))
            return
        done = review(HM.HorizonCatalogue(self.inst, self.kind), [(entry, None) for entry, _have in found], self.window())
        if done:
            self.refresh()

