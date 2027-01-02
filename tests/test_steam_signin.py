"""Signing in to Steam: with a phone, with a code, and that a slow Steam or a wrong code is not taken for the end of it."""

import sys
import time

import pytest
from PySide6.QtWidgets import QLineEdit

#: Aurelia as far as it signs somebody in: what it writes, and when it waits. Good is the code ABCDE.
AURELIA = """#!/usr/bin/env python3
import os, sys, time
args, how = sys.argv[1:], os.environ["HOW"]
open(os.environ["LOG"], "a").write(" ".join(args) + chr(10))
if "--qr" in args:
    time.sleep(0.5 if how == "slow" else 0)
    print('a line of its log'); print('{"event": "qr_challenge", "url": "https://s.team/q/1/2"}', flush=True)
    sys.stdin.readline(); sys.exit(1)
if os.environ.get("AURELIA_PASSWORD") != "right":
    sys.exit("Error: login failed: steam-vent login flow failed: Network error: Remote returned an error code: InvalidPassword")
if how == "none": print("Login successful."); sys.exit(0)
if how == "phone": time.sleep(0.6); print("Login successful."); sys.exit(0)
sys.stderr.write("email: a***@example.org" if how == "email" else "device code: "); sys.stderr.flush()
if how == "approved": time.sleep(0.4); print("Login successful."); sys.exit(0)
if sys.stdin.readline().strip() == "ABCDE": print("Login successful."); sys.exit(0)
sys.exit("Error: login failed: steam-vent login flow failed: Confirmation error: Aborted")
"""


def until(qapp, what, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not what():
        qapp.processEvents()
        time.sleep(0.005)
    return what()


@pytest.fixture
def steam(manager, qapp, tmp_path, monkeypatch):
    store = manager.extensions["steam_library"].instance
    module = sys.modules[type(store).__module__ + ".signin"] if type(store).__module__ + ".signin" in sys.modules else __import__("importlib").import_module(type(store).__module__ + ".signin")
    tool = tmp_path / "aurelia"
    tool.write_text(AURELIA)
    tool.chmod(0o755)
    monkeypatch.setenv("LOG", str(tmp_path / "log"))
    monkeypatch.setattr(store, "ensure_tools", lambda *_a: None)
    monkeypatch.setattr(store, "command", lambda *a: [str(tool), *a])
    monkeypatch.setattr(store, "account_name", lambda: "Ann")
    made = []

    def sign(how: str):
        monkeypatch.setenv("HOW", how)
        made.append(module.SteamSignIn(store))
        return made[-1]
    sign.module, sign.calls = module, lambda: (tmp_path / "log").read_text().splitlines()
    yield sign
    for one in made:
        one.reject()
        one.deleteLater()


def with_password(qapp, sign, how, password="right"):
    one = sign(how)
    assert until(qapp, lambda: one._talk is not None)            # it begins with the phone
    one.ways.set_value("password")
    one._way("password")
    one.name.setText("ann")
    one.password.setText(password)
    one.sign_in()
    return one


def test_a_code_from_the_app_belongs_to_the_sign_in_that_asked(steam, qapp):
    """It was given to a second sign-in, and the page went back to asking for the phone."""
    one = with_password(qapp, steam, "code")
    assert until(qapp, lambda: one._wants_code) and one.pages.currentIndex() == 2 and not one.guard_field.isHidden() and not one.guard_answers.isHidden()
    QLineEdit.setText(one.guard, "")
    one.guard.insert("abcde")
    one.guard.textEdited.emit("abcde")
    assert one.guard.text() == "ABCDE", "Steam tells large letters from small ones"
    one._send_code()
    assert until(qapp, lambda: one.account == "Ann")
    calls = [c for c in steam.calls() if "--username" in c]
    assert len(calls) == 1 and "--code" in calls[0] and "--guard" not in calls[0] and "right" not in calls[0], "one sign-in, and the password is not where others can read it"


def test_a_wrong_code_is_said_and_another_can_be_typed(steam, qapp):
    one = with_password(qapp, steam, "email")
    assert until(qapp, lambda: one._wants_code) and one.guard_answers.isHidden(), "a phone has nothing to do with a mail"
    one.guard.setText("WRONG")
    one._send_code()
    assert until(qapp, lambda: one._wants_code and one._wrong == 1)
    assert one.text.text() == steam.module.tr("steamlib_wrong_mail")
    one.guard.setText("ABCDE")
    one._send_code()
    assert until(qapp, lambda: one.account == "Ann")


def test_too_many_wrong_codes_are_the_end_of_it(steam, qapp):
    one = with_password(qapp, steam, "code")
    for _ in range(steam.module.TRIES):
        assert until(qapp, lambda: one._wants_code)
        one.guard.setText("WRONG")
        one._send_code()
    assert until(qapp, lambda: one.text.text() == steam.module.tr("steamlib_too_many")) and one.pages.currentIndex() == 1 and one.go.isEnabled()
    assert len(steam.calls()) <= steam.module.TRIES + 1


@pytest.mark.parametrize("how", ["approved", "none", "phone"])
def test_the_phone_may_say_yes_instead(steam, qapp, monkeypatch, how):
    monkeypatch.setattr(steam.module, "QUIET", 150)
    one = with_password(qapp, steam, how)
    seen = []
    assert until(qapp, lambda: (seen.append((one.pages.currentIndex(), one.guard_field.isHidden())), one.account == "Ann")[1])
    if how == "phone":
        assert (2, True) in seen, "nothing was asked for, so it is the phone that Steam waits for"


def test_a_wrong_password_is_said(steam, qapp):
    one = with_password(qapp, steam, "code", "wrong")
    assert until(qapp, lambda: one.text.text() == steam.module.tr("steamlib_wrong_password")) and one.pages.currentIndex() == 1


def test_a_slow_steam_is_not_taken_for_a_failure(steam, qapp, monkeypatch):
    monkeypatch.setattr(steam.module, "SLOW", 120)
    one = steam("slow")
    assert until(qapp, lambda: one.text.text() == steam.module.tr("steamlib_slow")) and one.again.isHidden()
    assert until(qapp, lambda: one.code.shown) and one.text.text() == steam.module.tr("steamlib_scan")
    qapp.processEvents()
    time.sleep(0.2)
    qapp.processEvents()
    assert one.text.text() == steam.module.tr("steamlib_scan"), "with a code there it is the phone that is slow"


def test_each_sign_in_says_what_is_right_on_the_phone_for_that_one(steam, qapp, manager):
    """The library signs in as Steam's client and the website as a browser: what is right for the one is wrong for the other."""
    from PySide6.QtWidgets import QLabel

    from playrax.api import require
    stores, store = require("storefronts"), manager.extensions["steam_library"].instance
    here = [w.text() for w in steam("none").findChildren(QLabel)]
    assert "Steam client" in here and "Other" in here and "Web" not in here
    page = stores.SignInPage(store="Steam", address="about:blank", finish=str, until_web=True, answers=tuple(store.web_answers))
    dialog = stores.SignIn(store.api, page)
    there = [w.text() for w in dialog.findChildren(QLabel)]
    assert "Web" in there and "Other" in there and "Steam client" not in there
    dialog.reject()
    dialog.deleteLater()


def test_whoever_wants_one_of_them_is_asked_for_that_one_only(manager, monkeypatch):
    import sys as system
    store = manager.extensions["steam_library"].instance
    asked = []
    monkeypatch.setattr(store, "sign_in_website", lambda: asked.append("website") or True)
    monkeypatch.setattr(store, "ask_account", lambda: asked.append("library") or "Ann")
    monkeypatch.setattr(store, "refresh", lambda *_a, **_k: None)
    monkeypatch.setattr(system.modules[type(store).__mro__[1].__module__], "web_available", lambda: True)
    monkeypatch.setattr(store.web, "_have", {})
    store.set_account("")
    try:
        store.sign_in_where_missing()
        assert asked == ["website"], "the shop began with the library's sign-in, which is no use there"
        store.sign_in()
        assert asked == ["website", "library"], "and the library went on with the website's by itself"
    finally:
        store.set_account("")

