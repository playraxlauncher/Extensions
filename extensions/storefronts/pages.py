"""A store's page in Settings, and a game's pages in Properties."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.game import CompatPage, LaunchPage
from playrax.api.run import format_last_played, format_size
from playrax.api.ui import Card, FlowLayout, FormRow, PathField, ToggleRow, button, confirm, label
from playrax.api import clock as clocks


class AccountPage(QWidget):
    """Who is signed in, what there is, and how games from this store are installed."""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)

        self.card = Card()
        self.who = label("", size=12.5, bold=True)
        self.card.add(self.who)
        self.about = label("", "muted", wrap=True, size=9)
        self.card.add(self.about)
        self.problem = label("", "error", wrap=True, size=9)
        self.card.add(self.problem)
        row = FlowLayout(h_spacing=8, v_spacing=8)
        self.sign_in = button(tr("store_signin"), "primary", on_click=store.sign_in)
        self.look = button(tr("store_look_again"), icon_name="refresh", on_click=lambda: store.refresh())
        self.sign_out = button(tr("store_signout"), on_click=store.sign_out)
        self.website = button(tr("shop_sign_in_website"), "primary", on_click=store.sign_in_website)
        row.addWidget(self.sign_in)
        row.addWidget(self.website)
        row.addWidget(self.look)
        row.addWidget(self.sign_out)
        if store.shop_home:
            row.addWidget(button(tr("store_open_website"), icon_name="bag", on_click=lambda: store.open_shop()))
        self.card.body.addLayout(row)
        lay.addWidget(self.card)

        card = Card()
        self.folder = PathField(directory=True, placeholder=str(store.games_folder()))
        self.folder.setText(str(store.config.get("folder") or ""))
        self.folder.edit.editingFinished.connect(self._folder_chosen)
        self.folder.changed.connect(lambda _text: self._folder_chosen())
        card.add(FormRow(tr("store_folder"), self.folder, tr("store_folder_hint"), control_stretch=2))
        self.uninstalled = ToggleRow(tr("store_show_uninstalled"), tr("store_show_uninstalled_hint"),
                                     bool(store.config.get("show_uninstalled", True)))
        self.uninstalled.toggled.connect(self._show_uninstalled)
        card.add(self.uninstalled)
        if store.has_saves:
            cloud = ToggleRow(tr("saves_on"), tr("saves_on_hint", store=store.store_name), bool(store.config.get("cloud_saves", True)))
            cloud.toggled.connect(lambda on: store.config.set("cloud_saves", bool(on)))
            card.add(cloud)
        store.account_rows(card)
        lay.addWidget(card)

        self.others = Card()
        self.others.add(label(tr("store_found_elsewhere"), bold=True))
        self.others.add(label(tr("store_found_elsewhere_hint"), "muted", wrap=True, size=9))
        self.others_list = QVBoxLayout()
        self.others_list.setSpacing(8)
        self.others.body.addLayout(self.others_list)
        row = QHBoxLayout()
        self.take_all = button(tr("store_take_over_all"), icon_name="plus", on_click=self._take_over)
        row.addWidget(self.take_all)
        row.addStretch()
        self.others.body.addLayout(row)
        self._others: list = []
        lay.addWidget(self.others)
        lay.addStretch()
        self.refresh()

    def refresh(self) -> None:
        store = self.store
        signed_in = bool(store.account) or not store.needs_account
        self.who.setText(tr("store_signed_in_as", name=store.account) if store.account
                         else store.store_name if signed_in else tr("store_signed_out"))
        if signed_in:
            games, installed = store.games_known(), store.records.peek()
            text = tr("store_counts", games=sum(g.installable or k in installed for k, g in games.items()), installed=len(installed))
            if store.refreshing:
                text = tr("store_looking")
            else:
                when = float(store.library.peek().get("fetched_at") or 0)
                if when:
                    text += "  ·  " + tr("store_looked", when=format_last_played(when))
        else:
            text = tr("store_signed_out_text", store=store.store_name)
        self.about.setText(text)
        self.problem.setText(store.problem)
        self.problem.setVisible(bool(store.problem))
        self.sign_in.setVisible(store.needs_account and not store.account)
        self.website.setVisible(bool(store.shop_home) and store.web.begun and store.website_waits)
        self.sign_out.setVisible(store.needs_account and bool(store.account))
        self.look.setVisible(signed_in)
        self.look.setEnabled(not store.refreshing)
        found = store.found_elsewhere() if signed_in else {}
        self.others.setVisible(bool(found))
        now = [(key, entry["title"], entry["path"], entry.get("by") or "", store.adding(key)) for key, entry in found.items()]
        if now != self._others:
            self._others = now
            self._list_others()

    def _list_others(self) -> None:
        """Which games they are, whose they are, and a button for each."""
        while self.others_list.count():
            old = self.others_list.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for key, title, path, by, adding in self._others:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(12)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(label(title))
            home = str(Path.home())
            short = "~" + path[len(home):] if path.startswith(home + "/") else path
            words.addWidget(label(f"{by}  ·  {short}" if by else short, "faint", wrap=True, size=8.5))
            line.addLayout(words, 1)
            add = button(tr("store_taking_over" if adding else "store_take_over"), on_click=lambda _=False, k=key, p=path: self.store.take_over(k, Path(p)))
            add.setEnabled(not adding)
            line.addWidget(add)
            self.others_list.addWidget(row)
        waiting = [one for one in self._others if not one[4]]
        self.take_all.setVisible(len(self._others) > 1)
        self.take_all.setEnabled(bool(waiting))

    def _folder_chosen(self) -> None:
        self.store.config.set("folder", self.folder.text())

    def _show_uninstalled(self, on: bool) -> None:
        self.store.config.set("show_uninstalled", bool(on))
        self.store.changed()

    def _take_over(self) -> None:
        self.store.take_over_all()
        self.refresh()


class GamePage(QWidget):
    """One game: where it is, which version, and what can be done with it."""

    def __init__(self, store, game, record: dict, parent=None):
        super().__init__(parent)
        self.store, self.game = store, game
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(14)
        card = Card()
        card.add(label(tr("gameext_ready", name=game.title), size=12.5, bold=True))
        facts = [record["path"]]
        version = str(record.get("version") or "")
        if version:
            facts.append(tr("store_version", version=version))
        if record.get("language"):
            facts.append(tr("store_language", language=record["language"]))
        card.add(label("\n".join(facts), "muted", wrap=True, size=9))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        folder = Path(record["path"])
        row.addWidget(button(tr("gameext_open_folder"), icon_name="folder", on_click=lambda: store.api.ui.open_path(folder)))
        if store.can_verify:
            row.addWidget(button(tr("gameext_repair"), on_click=lambda: self._do(store.repair)))
        row.addWidget(button(tr("store_move"), on_click=lambda: self._do(store.ask_move)))
        row.addWidget(button(tr("gameext_uninstall"), icon_name="trash", on_click=lambda: self._do(store.ask_uninstall)))
        card.body.addLayout(row)
        lay.addWidget(card)
        ways = store.start_options(game, record)
        if len(ways) > 1:
            choose = QComboBox()
            for key, name in ways:
                choose.addItem(name, key)
            choose.setCurrentIndex(max(0, choose.findData(store.launch_entry(game.id).get("start_option"))))
            choose.currentIndexChanged.connect(
                lambda _i: store.save_launch_entry(game.id, {"start_option": choose.currentData() if choose.currentIndex() else None}))
            start = Card()
            start.add(FormRow(tr("store_start_option"), choose, tr("store_start_option_hint"), control_stretch=1))
            lay.addWidget(start)
        extra = store.game_card(game, record) if hasattr(store, "game_card") else None
        if extra is not None:
            lay.addWidget(extra)
        lay.addStretch()

    def _do(self, what) -> None:
        window = self.window()
        if hasattr(window, "accept"):
            window.accept()                          # out of the way, so that the work is seen where it is shown
        what(self.game.id)


class SavesPage(QWidget):
    """A game's saves: how it stands with the cloud, and all that was put by."""

    def __init__(self, store, game, parent=None):
        super().__init__(parent)
        self.store, self.game, self.saves = store, game, store.saves
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(14)
        card = Card()
        on = ToggleRow(tr("saves_this"), tr("saves_this_hint", store=store.store_name), store.launch_entry(game.id).get("cloud_saves") is not False)
        on.toggled.connect(self._turn)
        on.setEnabled(bool(store.config.get("cloud_saves", True)))
        card.add(on)
        self.said = label("", "muted", wrap=True, size=9.4)
        card.add(self.said)
        row = FlowLayout(h_spacing=8, v_spacing=8)
        self.go = button(tr("saves_now"), "primary", icon_name="refresh", on_click=lambda: self._go())
        self.mine = button(tr("saves_push"), icon_name="upload", on_click=lambda: self._go("here"))
        self.theirs = button(tr("saves_pull"), icon_name="download", on_click=lambda: self._go("there"))
        self.open = button(tr("saves_folder"), icon_name="folder", on_click=self._open)
        for one in (self.go, self.mine, self.theirs, self.open):
            row.addWidget(one)
        card.body.addLayout(row)
        lay.addWidget(card)
        self.shelf = Card()
        self.shelf.add(label(tr("saves_kept"), bold=True))
        self.shelf.add(label(tr("saves_kept_hint"), "muted", wrap=True, size=9))
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.shelf.body.addLayout(self.list)
        lay.addWidget(self.shelf)
        lay.addStretch()
        self._places: list | None = None
        self.saves.heard.append(self._heard)
        store.api.jobs.run_async(self.saves.places, game.id, on_done=self._found, on_error=lambda exc: self._found([], str(exc)))
        self.refresh()

    def _found(self, places: list, wrong: str = "") -> None:
        import shiboken6
        if shiboken6.isValid(self):
            self._places, self._wrong = places, wrong
            self.refresh()

    def _heard(self, key: str) -> None:
        import shiboken6
        if not shiboken6.isValid(self):
            raise RuntimeError
        if key == self.game.id:
            self.refresh()

    def refresh(self) -> None:
        kind, words = self.saves.states.get(self.game.id, ("", ""))
        some = (self.saves.kept.peek().get(self.game.id) or {}).values()
        when = max((float(p.get("when") or 0) for p in some), default=0)
        if self._places is None:
            text = tr("saves_looking")
        elif not self._places:
            text = getattr(self, "_wrong", "") or tr("saves_none", name=self.game.title)
        elif words:
            text = words
        else:
            text = tr("saves_last", when=format_last_played(when)) if when else tr("saves_never")
        self.said.setText(text)
        there = bool(self._places)
        for one in (self.go, self.mine, self.theirs):
            one.setVisible(there)
            one.setEnabled(kind != "busy" and self.saves.wanted(self.game.id))
        self.open.setVisible(there)
        while self.list.count():
            old = self.list.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        kept = self.saves.archives(self.game.id)
        for path, at, whose, size in kept:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(label(clocks.text(at, "%Y-%m-%d  %H:%M")))
            row.addWidget(label(f"{tr('saves_from_here' if whose == 'here' else 'saves_from_cloud')}  ·  {format_size(size)}", "muted", size=9))
            row.addStretch()
            row.addWidget(button(tr("saves_restore"), compact=True, on_click=lambda _=False, path=path: self._restore(path)))
            self.list.addWidget(line)
        self.shelf.setVisible(bool(kept))

    def _turn(self, on: bool) -> None:
        with self.store.chosen.edit() as data:
            entry = data.setdefault(self.game.id, {})
            entry.pop("cloud_saves", None)
            if not on:
                entry["cloud_saves"] = False
        self.refresh()

    def _go(self, force: str = "") -> None:
        if force and not confirm(self.window(), tr("saves_push" if force == "here" else "saves_pull"), tr("saves_force_text"), ok_text=tr("saves_push" if force == "here" else "saves_pull")):
            return
        self.saves.now(self.game.id, force, done=lambda _what: self._heard(self.game.id))

    def _open(self) -> None:
        folder = next((p.folder for p in self._places or [] if p.folder.is_dir()), None)
        if folder is not None:
            self.store.api.ui.open_path(folder)

    def _restore(self, path: Path) -> None:
        if self.store.api.process.busy(self.store.api.games.find(self.game.id)):
            self.store.api.ui.toast(tr("store_busy", name=self.game.title), "error")
            return
        if confirm(self.window(), tr("saves_restore"), tr("saves_restore_text"), ok_text=tr("saves_restore")):
            self.store.api.jobs.run_async(self.saves.restore, self.game.id, path, on_done=lambda _n: (self.store.api.ui.toast(tr("saves_restored"), "success"), self._heard(self.game.id)),
                                          on_error=lambda exc: self.store.api.ui.toast(str(exc), "error"))


class _Launcher:
    """What :class:`LaunchPage` asks of a game's controller, answered for a game of a store."""

    def __init__(self, store, key: str):
        self.store, self.key = store, key

    def launch_entry(self) -> dict:
        return self.store.launch_entry(self.key)

    def save_launch_entry(self, entry: dict) -> None:
        self.store.save_launch_entry(self.key, entry)


def store_pages(store, game, record: dict | None) -> list:
    if record is None:
        return []
    pages = [(tr("gameext_tab"), lambda _g, parent: GamePage(store, game, store.record(game.id) or record, parent))]
    if (record.get("platform") or "windows") == "windows":
        pages.append((tr("prop_tab_compat"), lambda _g, parent: CompatPage(
            store.launch_entry(game.id), store.default_prefix(game),
            lambda values: store.save_launch_entry(game.id, values), parent, name=game.title, folder=(store.record(game.id) or record)["path"], exe=lambda: store.program_of(game.id))))
    if store.has_saves:
        pages.append((tr("saves_tab"), lambda _g, parent: SavesPage(store, game, parent)))
    pages.append((tr("prop_tab_launch"), lambda _g, parent: LaunchPage(_Launcher(store, game.id), parent)))
    return pages


__all__ = ["AccountPage", "GamePage", "format_size", "store_pages"]
