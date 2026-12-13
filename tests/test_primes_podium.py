import ast
import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import discord

SERVER = Path(__file__).resolve().parents[1] / "serveur"
sys.path.insert(0, str(SERVER))
import primes_podium as primes

WEEK = "2026-12-14"
ROWS = [("12", "Zoé", 40), ("22", "Ada", 40), ("33", "Bob", 10), ("44", "Tom", 0)]


class Forum:
    tech_profile = "/u97"

    def __init__(self, path):
        self.store = sqlite3.connect(path)
        self.names = {"Ada": "/u1", "Zoé": "/u2", "Bob": "/u3"}
        self.accounts = {u: (10, []) for u in self.names.values()}
        self.report = ""
        self.posts = self.edits = 0
        self.lose_bank = self.lose_reply = False

    def banking(self, buyer):
        return (None, *self.accounts[buyer], None)

    def native_banking(self, buyer):
        name = next(n for n, u in self.names.items() if u == buyer)
        return (BeautifulSoup(f'<input name="profile_field_13_2" value="{name}">', "html.parser"),)

    def save_bank(self, buyer, before, total, rows):
        assert self.accounts[buyer] == before
        self.accounts[buyer] = (total, rows)
        if self.lose_bank:
            self.lose_bank = False
            raise TimeoutError("Réponse bancaire perdue")

    def page(self, url):
        path = urlsplit(url).path
        if path == "/memberlist":
            name = parse_qs(urlsplit(url).query)["username"][0]
            body = f'<td class="avatar-mini"><a href="{self.names[name]}">{name}</a></td>' if name in self.names else ""
        elif path == primes.REGISTER:
            body = f'<link rel="canonical" href="{primes.REGISTER}"><div class="sub-header-path"><a href="/f16-supervision"></a></div>'
            body += '<div id="p3123"><div class="postbody"><div class="content"><div id="pn-registre-primes-recrutement"></div></div></div></div>'
            if self.report:
                body += ('<div class="post" id="p4000"><div class="postprofile-name"><a href="/u97">Admin</a></div>'
                         '<ul class="profile-icons"><li><a href="/post?p=4000&mode=editpost"></a></li></ul>'
                         f'<div class="postbody"><div class="content">{self.report}</div></div></div>')
        elif path == "/post":
            mode = parse_qs(urlsplit(url).query)["mode"][0]
            body = (f'<form name="post" action="/post" method="post"><input name="mode" value="{mode}">'
                    '<input name="p" value="4000"><input name="t" value="718"><textarea name="message"></textarea><input name="post"></form>')
        else:
            raise AssertionError(path)
        return BeautifulSoup(body, "html.parser")

    def send(self, form, submit, changes, remove):
        if form.select_one('[name=mode]')["value"] == "editpost":
            self.edits += 1
        else:
            self.posts += 1
        self.report = changes["message"]
        if self.lose_reply:
            self.lose_reply = False
            raise TimeoutError()


class PrimesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "banque.db"
        self.f = Forum(self.path)
        self.addCleanup(self.f.store.close)
        self.winners = primes.podium_winners(ROWS)

    def run_due(self):
        with self.f.store:
            self.f.store.execute("UPDATE podium_weeks SET next_try=0")
        primes.process_due(self.f)

    def test_podium_tie_and_replay(self):
        self.assertEqual([r[1] for r in self.winners], ["Ada", "Zoé", "Bob"])
        self.assertEqual(primes.podium_winners(ROWS[2:]), [ROWS[2]])
        primes.enqueue(self.path, WEEK, 83, self.winners)
        self.run_due()
        primes.enqueue(self.path, WEEK, 83, self.winners)
        self.run_due()
        self.assertEqual([b for b, _ in self.f.accounts.values()], [13, 12, 11])
        self.assertEqual((self.f.posts, self.f.edits), (1, 0))
        self.assertIn("10 → 13", self.f.report)
        with self.assertRaises(ValueError):
            primes.enqueue(self.path, WEEK, 83, [])

    def test_missing_and_lost_bank_ack_recover_without_second_credit(self):
        del self.f.names["Zoé"]
        self.f.lose_bank = True
        primes.enqueue(self.path, WEEK, 83, self.winners)
        self.run_due()
        self.assertEqual([b for b, _ in self.f.accounts.values()], [13, 10, 11])
        self.assertIn("compte forum à identifier", self.f.report)
        self.f.names["Zoé"] = "/u2"
        self.run_due()
        self.assertEqual([(b, len(r)) for b, r in self.f.accounts.values()], [(13, 1), (12, 1), (11, 1)])
        self.assertEqual((self.f.posts, self.f.edits), (1, 1))

    def test_empty_podium_and_lost_report_ack(self):
        primes.enqueue(self.path, WEEK, 83, [])
        self.f.lose_reply = True
        with self.assertRaises(TimeoutError):
            self.run_due()
        self.run_due()
        self.assertIn("Aucun point", self.f.report)
        self.assertEqual((self.f.posts, self.f.edits), (1, 0))
        self.assertEqual([b for b, _ in self.f.accounts.values()], [10]*3)

    def test_discord_send_timeout_reuses_official_message_before_crediting(self):
        tree = ast.parse((SERVER / "pn_bot.py").read_text(encoding="utf-8"))
        bot_class = next(n for n in tree.body if getattr(n, "name", "") == "PNBot")
        fn = next(n for n in bot_class.body if getattr(n, "name", "") == "post_podium")
        snapshots, messages = [], []
        archive = {"semaine_du": "2026-12-07", "classement": [dict(id=u, pseudo=n, points=p) for u,n,p in ROWS]}
        ns = dict(datetime=datetime, PARIS=ZoneInfo("Europe/Paris"), timedelta=timedelta, asyncio=asyncio,
                  REPO=self.path.parent, HEBDO_STATE=None, HEBDO_CHANNEL_ID=1, read_json=lambda *a: archive,
                  write_json=lambda p,s: snapshots.append(json.loads(json.dumps(s))), enqueue_podium=primes.enqueue,
                  podium_winners=primes.podium_winners, podium_embeds=lambda *a: [discord.Embed(title="Podium")])
        exec(compile(ast.Module(body=[fn],type_ignores=[]), "<post_podium>", "exec"), ns)
        async def send(embeds):
            messages.append(SimpleNamespace(id=83, author=SimpleNamespace(id=7), embeds=embeds))
            raise TimeoutError()
        async def history(**kwargs):
            yield preview
            for msg in messages:
                yield msg
        preview = SimpleNamespace(author=SimpleNamespace(id=7), embeds=[discord.Embed(title="Aperçu")])
        bot = SimpleNamespace(user=SimpleNamespace(id=7), boutique=SimpleNamespace(database=self.path),
                              channel=AsyncMock(return_value=SimpleNamespace(history=history, send=send)))
        state = {"fichier": "archive.json"}
        with self.assertRaises(TimeoutError):
            asyncio.run(ns["post_podium"](bot, state, WEEK))
        self.assertTrue(snapshots[-1]["podium_tentative"])
        self.assertFalse(self.f.store.execute("SELECT name FROM sqlite_master WHERE name='podium_weeks'").fetchall())
        asyncio.run(ns["post_podium"](bot, snapshots[-1], WEEK))
        self.assertTrue(snapshots[-1]["publie"])
        self.assertEqual(len(messages), 1)
        self.run_due()
        self.assertEqual([b for b, _ in self.f.accounts.values()], [13, 12, 11])
