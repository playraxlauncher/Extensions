# Contributing

There are two ways to get an extension to people through this repository.

| | Put it in here | Have your source listed |
|---|---|---|
| Where the code is | `extensions/<id>/` in this repository | In your own repository |
| Who looks after it | We do, with you | You do |
| What Playrax calls it | **Official** | **Unofficial** |
| Who sees it | Everybody, in the store | Everybody who follows your source from the list |
| A warning before it is installed | No | Yes, every time |
| How to ask | A pull request | [An issue](https://github.com/playraxlauncher/Extensions/issues/new?template=add-a-source.yml) |

You do not need either to share something. Anyone can host a source and hand out its address, see
[docs/source-format.md](docs/source-format.md).

## What is asked of every extension

This goes for both ways.

**It can be recognised**

- An icon: square, 256 pixels or so, never under 96. PNG.
- A banner: at least 1200 pixels wide, and two to three times as wide as it is tall. The name of the extension is
  written over its lower half, so keep that part quiet.
- A game also has a cover (600x900), a hero (1920x620) and a logo with nothing behind it, in `assets/`.
- Pictures are files in the extension, never links to somebody's server.
- You made them or may use them. What is not yours is named in `assets/CREDITS.md`: whose it is, and where it is from.

**It says what it is**

- `name`, `version`, `author`, `license`, `repository`, and `tags` people would search for.
- A `description` of two or three sentences. The first one is on the card in the store, so it says what the thing
  does. If something is odd about it, like a slow update or an account that is needed, that is in there too.
- `capabilities` for everything it touches, and `install_size` if what it fetches is large.
- `status` and `status_note` when it is broken or half working.
- Everything somebody reads is in `locales/en.json`, with the description as `about.description`. Other languages are welcome and
  never required. Playrax shows people whether an extension speaks theirs.
- Which services it talks to, if that is not obvious from its name.
- It does not use Playrax's name or logo as if we had made it.

**It is safe**

Extensions run inside Playrax, as the person who started it, with no sandbox. So:

- All of its code can be read. Nothing is packed, scrambled or put together at run time.
- What it downloads and runs comes from the game's or the tool's own publisher, over https, and is checked against a
  checksum or a signature where the publisher has one.
- It asks before it deletes anything it did not make, and before it changes another program's settings.
- Sign-ins go to the service they are for and to nobody else. Tokens are kept in the extension's own data folder,
  readable by the user alone.
- It does not count, track or report on anybody.
- It does not ask for a password that belongs to the system, and does not use `sudo`.
- It never touches another extension's data or Playrax's keys.
- No miners, no ads, no paid unlocks. A link where people can support you is fine in the description and on its settings page.

**It behaves**

- It imports from `playrax.api` and nowhere else.
- Nothing slow happens on the interface thread. `api.jobs` is there for that.
- Switched off, it leaves nothing running and nothing behind in the window.

**It stays out of trouble**

- It offers no games, keys or console files that somebody has no right to, and no links to them.
- It does not get around copy protection or anti-cheat, and does not help to cheat against other people.
- It does not unlock what has to be paid for, block a service's adverts, or pretend to be another program to be let in.
- Content for adults is said to be that, in the description and the tags.
- Nothing that is made to harass or demean people.

## Putting an extension in here

1. Fork the repository and put the extension in `extensions/<id>/`, with everything it needs inside that folder.
   [docs/writing-extensions.md](docs/writing-extensions.md) shows how to write one, and
   [examples/demonstration_extension](examples/demonstration_extension) is one to copy from.
2. Check it out next to [Playrax](https://github.com/playraxlauncher/Playrax) and Playrax follows your copy by itself.
   Press **Reload** in Settings → Extensions after an edit.
3. If there is something in it that can be tested without the game, put a test in `tests/`.
4. Run these:

   ```bash
   python3 tools/check_extensions.py
   python3 -m pytest
   ```

   Leave `index.json` and `dist/` alone. They are built after your change is in, and the one test that compares them with the
   manifests fails until then.
5. Open a pull request. Say what it does, how you tried it, and what you could not try. A screenshot helps.

For a change to one that is here already, raise its `version`, or nobody will be offered the change. Fixes are welcome
without asking first. For a new extension or a large change, open an issue before you write it, so that nobody does the
work twice.

### How it is decided

- The rules on this page are the ones that count, and they hold for our own extensions too. If one of ours breaks a rule, open an
  issue.
- You get an answer with a reason. "No" names the rule, or says plainly that it is a matter of what this source is for. You can
  change it and ask again.
- We would rather say no to something nobody will look after than let it rot. Being small, odd or only of use to a few people is no
  reason to say no.
- You stay its author and are named as that. You are asked before a large change to it. If you do not answer for half a year and
  it breaks, somebody else may take it over.

By sending it you agree that it is published under the licence in its manifest, GPL-3.0-or-later unless it says
otherwise.

## Having your source listed

1. Publish your `index.json`. A copy of this repository with your extensions in it does that for you: `tools/build_index.py`
   builds the index, the archives and the checksums.
2. Run the check on it. It fetches every picture and archive and lists what is missing. It runs nothing.

   ```bash
   python3 tools/check_source.py https://raw.githubusercontent.com/you/yours/main/index.json
   ```

3. [Ask for it to be listed](https://github.com/playraxlauncher/Extensions/issues/new?template=add-a-source.yml). The same
   check runs on your request and writes down what it found. Put that right, edit the request, and it looks again.
4. Somebody reads the code. That takes as long as it takes, and there may be questions.
5. It goes into [`sources.json`](sources.json), and from then on it is under **Sources** in every Playrax.

Being listed means that we looked at it once and found nothing wrong. It does not make your source official, and we do not
read every update you publish. Playrax says so to people before they install anything from it.

A source comes off the list when it breaks the rules above, when it changes hands without a word, or when its address has been
dead for a month. You are told first and have two weeks to put it right. One that is harmful comes off at once. It can come back
when the reason is gone. If you find one that is unsafe,
[tell us](SECURITY.md).

## Translating

Every extension has its words in `locales/`, one file for each language. Copy `en.json` to the code of your language, translate the
right-hand side and leave `{name}` and the like as they are. What is missing is shown in English, so half a file is useful too.
`about.name` and `about.description` are what the store shows. Keep the name when it is the name of a game or a service.

[The page about translating](https://playraxlauncher.github.io/docs/translating.html) has the rest.

## Using AI

You may use it, and nobody is turned away for using it or for not using it. Three things are asked:

- Say so: name it in the commit with a `Co-Authored-By` line, or in the pull request.
- Read what it wrote, and be able to answer questions about it yourself.
- Try it. "It should work" from an AI is not a test.

`CLAUDE.md` in this repository has what an AI needs to know, whichever one it is.

## Reporting something broken

[Open an issue](https://github.com/playraxlauncher/Extensions/issues/new?template=problem.yml) with the extension, its
version and the log. Please read the log first and take out anything private.
