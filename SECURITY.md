# Security

## Reporting something

If you found a way to harm people who use one of these extensions, please tell us before you tell everybody.

On GitHub, open **Security → Report a vulnerability** in this repository. Only the maintainers can read what you write there. If that
button is missing, open an ordinary issue that says you found a security problem and nothing about what it is, and we will find a
private way to talk.

Please write down:

- what somebody could do with it
- how to make it happen, step by step, or a small example
- the version, from Settings → About and the extension's version from Settings → Extensions

We try to answer within a week. Playrax is made in somebody's free time, so a fix can take longer than that. When it is out, the notes
name you, unless you would rather not be named. There is no money for reports.

## What to report here

- An extension in this repository that leaks a sign-in, runs something it should not, or accepts a download it did not check
- A source on our list ([`sources.json`](sources.json)) that does something harmful. It is taken off the list first and talked about
  after that
- A way past `tools/check_source.py` that hides something from whoever reads the code

Problems of the launcher itself belong to [Playrax](https://github.com/playraxlauncher/Playrax/security).

Extensions run inside Playrax with no sandbox, and can do whatever you can do. That is how they work and not a flaw in itself. For the same
reason the code of every extension here is read before it gets in.


## Which versions

Only the newest one. Fixes are not put into older versions.
