"""What the helper can say about a game, and what each answer means.

One table for how it reads, one for what can be done about it. Kept apart from
the code that asks, because the whole of this was once wrong in a way nothing
in that code could show: a state counted as an update with no command that
could clear it, so Update could be pressed for ever.
"""

from __future__ import annotations

# Short enough for the bar under the hero; STATE_TEXT is the full sentence.
SHORT_STATE = {
    "ready": "Ready to play",
    "game-missing": "Not downloaded",
    "game-update": "Update waiting",
    "voice-missing": "Voice pack missing",
    "voice-update": "Voice update waiting",
    "predownload": "Ready to play",
    "prefix-missing": "Needs setting up",
    "wine-missing": "Needs a Wine build",
    "dxvk-missing": "Needs DXVK",
    "mfc140-missing": "Needs the Visual C++ runtime",
    "telemetry": "Telemetry reachable",
    "patch-missing": "Needs the patch",
    "patch-update": "Patch update waiting",
    "patch-unverified": "Patch not verified yet",
    "patch-concerning": "Patch flagged as risky",
    "not-built": "Not installed",
}

STATE_TEXT = {
    "ready": "Ready to play",
    "game-missing": "The game has not been downloaded yet",
    "game-update": "An update is waiting",
    "voice-missing": "A voice pack has not been downloaded yet",
    "voice-update": "A voice pack update is waiting",
    "predownload": "Ready to play (the next update can be pre-downloaded)",
    "prefix-missing": "The Windows environment has to be created",
    "wine-missing": "No Wine build has been chosen yet",
    "dxvk-missing": "DXVK has to be installed",
    "mfc140-missing": "The Visual C++ runtime has to be installed in the prefix",
    "telemetry": "The telemetry servers are still reachable",
    "patch-missing": "The community patch has to be installed",
    "patch-update": "The community patch has an update",
    "patch-unverified": ("The patch's own authors have not verified it against this game "
                         "build yet. Nothing is missing and nothing can be downloaded to "
                         "change it – playing is a decision, not an update."),
    "patch-concerning": ("The patch's own authors have flagged this build as risky to play "
                         "patched. Nothing can be downloaded to change it."),
    "migration": "The game folder has to be moved",
    "not-built": "Playrax's helper has to be built first",
    "unknown": "",
}


# The states that mean there is something to fetch before the game is current.
#
# Only states an update can actually clear belong here, and that is the whole
# point of the list. ``patch-unverified`` used to be in it, which made the game
# permanently claim an update was waiting: it is jadeite's own remote advice
# that it has not checked this patch against this game build, so there is
# nothing to download and no amount of updating moves it. The game sat on
# "Update waiting", Update ran, the state came back identical, and it was not
# possible to get the game out of that loop from Playrax at all.
UPDATE_STATES = ("game-update", "voice-update", "patch-update", "patch-missing")
# The states that are the patch authors' advice rather than work waiting. Said
# in the status line, never counted as an update.
ADVISORY_STATES = ("patch-unverified", "patch-concerning")
# The states with nothing left to do.
SETTLED_STATES = ("ready", "predownload")
# The states that mean the game has not been downloaded yet.
MISSING_STATES = ("game-missing", "voice-missing", "not-built")

# Which of the helper's commands moves a state forward. ``patch`` was never
# called from anywhere, so a game that wanted the patch asked for an update,
# got ``update`` – which has nothing to do with the patch – and stayed exactly
# where it was.
STATE_COMMAND = {
    "game-update": ("update", "Updating {name}"),
    "voice-update": ("update", "Updating the voice pack"),
    "game-missing": ("update", "Downloading {name}"),
    "voice-missing": ("update", "Downloading the voice pack"),
    "patch-missing": ("patch", "Installing the community patch"),
    "patch-update": ("patch", "Updating the community patch"),
    "prefix-missing": ("prepare", "Preparing Wine, DXVK and the prefix"),
    "dxvk-missing": ("prepare", "Installing DXVK"),
    "mfc140-missing": ("prepare", "Installing the Visual C++ runtime"),
}


def update_commands(state: str, name: str) -> list[tuple[str, str]]:
    """``(command, label)`` for the work ``state`` is actually asking for.

    Nothing at all for a game that is ready, or that is only being given the
    patch authors' advice. An unknown state falls back to ``update``, because
    the helper learns new ones faster than this does.
    """
    if state in SETTLED_STATES or state in ADVISORY_STATES:
        return []
    found = STATE_COMMAND.get(state)
    if found is None:
        return [("update", f"Updating {name}")]
    command, label = found
    return [(command, label.format(name=name))]
