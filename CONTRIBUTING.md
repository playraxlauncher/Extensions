# Contributing

Made an extension? Keep it in a repository of your own and have it listed here as a source. That is how nearly all extensions
by other people reach Playrax.

1. Your code stays in your repository. You decide what goes in and when to release.
2. You publish an `index.json`, which makes your repository a *source*.
3. You ask for it to be listed. If it follows the rules below, it is added.
4. From then on everyone can find it in Playrax under **Extensions → Sources**, and on
   [the website](https://playraxlauncher.github.io/extensions.html).

Listed sources are marked **Unofficial**, and Playrax shows a warning before it installs something from one. You can also skip
the list and just give people the address of your source.

## The official extensions

The extensions in this repository are the ones Swight maintains. Following the rules does not get an extension in here. Swight
decides that case by case, and it depends on three things:

- whether it is something Playrax itself should offer and support
- whether Swight likes what it does and how it does it
- whether Swight knows and trusts the person behind it, because everything in here installs without a warning

Most extensions are better off in their own repository anyway, where their author has full control. If you still think yours
belongs here, [open an issue](https://github.com/playraxlauncher/Extensions/issues/new/choose) before you start. Pull requests
that add a new extension without one are usually closed. A no is not a judgement of your work, and you can always have your
source listed instead.

Fixes and improvements to the extensions that are already here are welcome. See [Changing an official
extension](#changing-an-official-extension).

## Rules for listed sources

These apply to every extension in your source, and to the official ones too.

**Presentation**

- A square icon, PNG, ideally 256 pixels and at least 96.
- A banner at least 1200 pixels wide and two to three times as wide as it is tall. The name is drawn over the lower half.
- Games also need a cover (600x900), a hero image (1920x620) and a transparent logo in `assets/`.
- Images are part of the extension and not loaded from somebody's server. You made them or are allowed to use them. Credit
  other people's work in `assets/CREDITS.md`.
- The manifest has `name`, `version`, `author`, `license`, `repository`, `tags`, a `description` and `capabilities`. Add
  `install_size` if it downloads a lot, and `status` with a `status_note` if it only partly works.
- Mention in the description if it needs an account or a subscription, and which services it contacts if the name doesn't say.
- All text is in `locales/en.json`, with the description as `about.description`. Other languages are optional.
- Don't use the Playrax name or logo in a way that looks official.

**Security**

Extensions are not sandboxed. They run with the same permissions as the user.

- All code is readable. No packed, obfuscated or generated-at-runtime code.
- Anything it downloads and runs comes from the official publisher of that game or tool, over https, and is checked against a
  checksum or signature if there is one.
- It asks before it deletes files it didn't create or changes the settings of other programs.
- Login details only go to the service they belong to. Tokens are stored in the extension's own data folder and readable by the
  user only.
- No tracking and no usage statistics.
- No `sudo`, and no asking for the system password.
- It leaves the data of other extensions and Playrax's own keys alone.
- No miners, ads or paid features. A donation link in the description or on the settings page is fine.

**Code**

- It only imports from `playrax.api`.
- Slow work runs in the background, for example with `api.jobs`.
- Disabling it stops everything it started and removes everything it added to the window.

**Content**

- No pirated games, keys, ROMs or BIOS files, and no links to them.
- No bypassing of DRM or anti-cheat, and no cheats for multiplayer games.
- No unlocking of paid features, no ad blocking for a service, and no pretending to be a different program to get access.
- Adult content is labelled in the description and the tags.
- Nothing made to harass people.

## Having your source listed

1. Publish an `index.json`. The simplest way is to copy the tools from this repository: `tools/build_index.py` creates the
   index, the archives and the checksums. [docs/source-format.md](docs/source-format.md) explains the format.
2. Check it. This downloads every image and archive and lists what is missing. It doesn't run any of the code.

   ```bash
   python3 tools/check_source.py https://raw.githubusercontent.com/you/yours/main/index.json
   ```

3. [Ask for it to be listed](https://github.com/playraxlauncher/Extensions/issues/new?template=add-a-source.yml). A bot runs the
   same check and posts the result. If something needs fixing, fix it and edit the issue to run the check again.
4. Someone reads through the code. This can take a while, and there may be questions.
5. Your source is added to [`sources.json`](sources.json).

If a source is turned down, you are told which rule is the reason, and you can ask again once that is fixed.

We look at the code once, when a source is added. We don't review every update, and Playrax tells users that.

A source is removed if it breaks the rules, changes owner without notice, or has been offline for a month. You get two weeks to fix
the problem first, unless the source is harmful. If you come across one that isn't safe, please [report it](SECURITY.md).

## Changing an official extension

Small fixes can go straight into a pull request. For bigger changes, open an issue first.

1. Fork this repository and clone it next to [Playrax](https://github.com/playraxlauncher/Playrax). Playrax then loads the
   extensions from your copy. Press **Reload** in Settings → Extensions after an edit.
2. Make your change and raise `version` in the extension's manifest. Without that, nobody gets the update.
3. Add a test in `tests/` if it can be tested without the game.
4. Run the checks:

   ```bash
   python3 tools/check_extensions.py
   python3 -m pytest
   ```

   Don't commit `index.json`, `dist/` or `thumbs/`. They are rebuilt after the merge. Until then, the test that compares them
   with the manifests fails, which is expected.
5. Open the pull request. Say what you changed and how you tested it.

Your contribution is published under the licence in the extension's manifest, which is GPL-3.0-or-later unless it says otherwise.

## Translating

Each extension has one file per language in `locales/`. Copy `en.json`, name it after your language code and translate the values.
Leave placeholders like `{name}` as they are. Missing lines are shown in English, so a partial translation is fine. More on
[the translation page](https://playraxlauncher.github.io/docs/translating.html).

## Using AI

AI tools are allowed. Please:

- say so, either in the pull request or with a `Co-Authored-By` line in the commit
- read and understand the code before you submit it
- test it yourself

[CLAUDE.md](CLAUDE.md) has the project notes for AI tools.

## Reporting bugs

[Open an issue](https://github.com/playraxlauncher/Extensions/issues/new?template=problem.yml) with the extension, its version
and the log. Check the log for private information first.
