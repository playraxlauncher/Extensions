"""What the helper can say about a game, and what each answer means.

One table for how it reads, one for what can be done about it. Kept apart from
the code that asks, because the whole of this was once wrong in a way nothing
in that code could show: a state counted as an update with no command that
could clear it, so Update could be pressed for ever.
"""

from __future__ import annotations
from playrax.api import tr

# Short enough for the bar under the hero; STATE_TEXT is the full sentence.
SHORT_STATE = {
    "ready": tr("anime_ready"),
    "game-missing": tr("anime_s_missing"),
    "game-update": tr("anime_s_update"),
    "voice-missing": tr("anime_s_voice"),
    "voice-update": tr("anime_s_voice_update"),
    "predownload": tr("anime_ready"),
    "prefix-missing": tr("anime_s_prefix"),
    "wine-missing": tr("anime_s_wine"),
    "dxvk-missing": tr("anime_s_dxvk"),
    "mfc140-missing": tr("anime_s_mfc"),
    "telemetry": tr("anime_s_telemetry"),
    "patch-missing": tr("anime_s_patch"),
    "patch-update": tr("anime_s_patch_update"),
    "patch-unverified": tr("anime_s_unverified"),
    "patch-concerning": tr("anime_s_risky"),
    "not-built": tr("anime_s_none"),
}

STATE_TEXT = {
    "ready": tr("anime_ready"),
    "game-missing": tr("anime_t_missing"),
    "game-update": tr("anime_t_update"),
    "voice-missing": tr("anime_t_voice"),
    "voice-update": tr("anime_t_voice_update"),
    "predownload": tr("anime_t_pre"),
    "prefix-missing": tr("anime_t_prefix"),
    "wine-missing": tr("anime_t_wine"),
    "dxvk-missing": tr("anime_t_dxvk"),
    "mfc140-missing": tr("anime_t_mfc"),
    "telemetry": tr("anime_t_telemetry"),
    "patch-missing": tr("anime_t_patch"),
    "patch-update": tr("anime_t_patch_update"),
    "patch-unverified": (tr("anime_t_unverified")),
    "patch-concerning": (tr("anime_t_risky")),
    "migration": tr("anime_t_folder"),
    "not-built": tr("anime_t_helper"),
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
    "game-update": ("update", tr("anime_updating_name")),
    "voice-update": ("update", tr("anime_c_voice_update")),
    "game-missing": ("update", tr("anime_downloading_name")),
    "voice-missing": ("update", tr("anime_c_voice")),
    "patch-missing": ("patch", tr("anime_c_patch")),
    "patch-update": ("patch", tr("anime_c_patch_update")),
    "prefix-missing": ("prepare", tr("anime_prepare")),
    "dxvk-missing": ("prepare", tr("anime_c_dxvk")),
    "mfc140-missing": ("prepare", tr("anime_c_mfc")),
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
        return [("update", tr("anime_updating_name", name=name))]
    command, label = found
    return [(command, label.format(name=name))]
