"""What the store extensions share. A library: it adds nothing by itself.

    from playrax.api import require
    stores = require("storefronts")

    class MyStore(stores.Store):
        store_name = "My Store"
        ...

:class:`~.store.Store` says what is left for a store to fill in.
"""

from .catalogue import Catalogue, country, currency, day, price_of, words_of
from .dialogs import InstallDialog, UninstallDialog
from .gamesdb import fetch as fetch_from_gamesdb
from .saves import Place, inside, windows_folders
from .shop import Shops, shops
from .signin import Answers, SignIn, SignInPage, web_available
from .store import Choice, Details, Start, Store, StoreGame, make_runnable
from .tools import Answer, DownloadLog, Tool, ToolBox, ask, last_error, machine, work, writing
from .windows import (Box, find_linux_program, find_windows_program, folder_name, kind_of, may_delete, move_folder,
                      need_runner, real_path)

__all__ = ["Answer", "Answers", "Box", "Catalogue", "Choice", "Details", "DownloadLog", "InstallDialog", "Place", "Shops", "SignIn", "SignInPage", "Start", "Store",
           "StoreGame", "Tool", "ToolBox", "UninstallDialog", "ask", "country", "currency", "day", "fetch_from_gamesdb", "find_linux_program",
           "find_windows_program", "folder_name", "inside", "kind_of", "last_error", "machine", "make_runnable", "may_delete",
           "move_folder", "need_runner", "price_of", "real_path", "shops", "web_available", "windows_folders", "words_of", "work", "writing"]
