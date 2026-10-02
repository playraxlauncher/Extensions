# Achievements

The icon is drawn for this extension and is under the same licence as the rest
of the repository.

No emulator is included or installed by this extension. It reads files that a
Steam emulator has already written, and changes nothing in any game.

Which emulators write where, and the two file formats they write, are as
documented by [Sentinel](https://github.com/RemakeCode/sentinel) by
RemakeCode — the Goldberg/GSE, Goldberg SteamEmu, Goldberg Uplay R2, CODEX and
RUNE save paths, and the JSON and INI layouts.

Achievement names, descriptions, icons and global unlock percentages come from
Steam's own `IPlayerService/GetGameAchievements` endpoint, which needs no API
key. Icons are served from Steam's community CDN and are each game publisher's
own artwork.
