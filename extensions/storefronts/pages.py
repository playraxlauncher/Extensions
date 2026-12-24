"""A store's page in Settings, and a game's pages in Properties."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.game import CompatPage, LaunchPage
from playrax.api.run import format_last_played, format_size
from playrax.api.ui import Card, FlowLayout, FormRow, PathField, ToggleRow, button, label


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
            lambda values: store.save_launch_entry(game.id, values), parent, name=game.title, folder=(store.record(game.id) or record)["path"])))
    pages.append((tr("prop_tab_launch"), lambda _g, parent: LaunchPage(_Launcher(store, game.id), parent)))
    return pages


__all__ = ["AccountPage", "GamePage", "format_size", "store_pages"]
