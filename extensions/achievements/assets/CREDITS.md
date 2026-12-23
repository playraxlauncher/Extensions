# Achievements

The icon is drawn for this extension and is under the same licence as the rest
of the repository.

No emulator is included or installed by this extension. It reads files that a
Steam emulator has already written. The only thing it ever changes is that
emulator's own achievement file, and only when you flip one of the switches
the "unlock and re-lock" setting adds.

Which emulators write where, and the two file formats they write, are as
documented by [Sentinel](https://github.com/RemakeCode/sentinel) by
RemakeCode — the Goldberg/GSE, Goldberg SteamEmu, Goldberg Uplay R2, CODEX and
RUNE save paths, and the JSON and INI layouts.

Sentinel is also where the order Steam is asked in comes from: Steam's own
endpoint first, then [SteamHunters](https://steamhunters.com/) joined to the
Steam Community achievement page by display name.

`uplay-steam.json`, which maps the Ubisoft game ids Goldberg's Uplay R2 build
names its folders after to Steam app ids, is copied from Sentinel, which took
it from [PSerban93/Achievements](https://github.com/PSerban93/Achievements).
Both are MIT-licensed:

> MIT License — Copyright (c) 2026 Remake Code
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

Achievement names, descriptions, icons and global unlock percentages come from
Steam's own `IPlayerService/GetGameAchievements` endpoint, which needs no API
key. Icons are served from Steam's community CDN and are each game publisher's
own artwork.
