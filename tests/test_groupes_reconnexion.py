"""Reprise des adhésions depuis Boutique, avec forum et panneau entièrement en mémoire."""
from contextlib import nullcontext
from html import escape
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_groupes_admin as panel
import test_groupes_cycle as notice
import boutique_forum as bot
import boutique_membres as shop
import groupes_admin as admin
import groupes_suivi as groups


INDEX = "/admin/?part=users_groups&sub=groups"
LOGIN = '<form action="/login"><input type="password" name="password"></form>'
MEMBER = panel.member(42, "Jo")
EXPECTED = [("remove", 14), ("add", 4), ("add", 16)]


class Site(notice.Forum):
    """Les données survivent à la perte de session, contrairement au cache des liens."""

    def __init__(self):
        super().__init__()
        self.rows = {3: MEMBER, 14: MEMBER, 7: panel.member(7, "Responsable")}
        self.expire = None
        self.writes = []
        self.reads = []

    def request(self, method, url, data, **kwargs):
        q = parse_qs(urlsplit(url).query)
        if method == "POST":
            values = dict(data)
            gid = int(values["g"])
            if values.get("useradd") == "Jo" and "add_user_action" in values:
                self.writes.append(("add", gid))
                self.rows[gid] = MEMBER
            elif values.get("user_delete[]") == "42" and "user_delete_action" in values:
                self.writes.append(("remove", gid))
                self.rows[gid] = ""
            else:
                raise AssertionError("Action de groupe inattendue")
            if self.expire == "post" and gid == 4:
                # L'adhésion est enregistrée, mais la réponse renvoie vers /login.
                return SimpleNamespace(is_redirect=True, status_code=302, headers={"Location": "/login"})
            html = LOGIN if self.expire == "post200" else "<p>OK</p>"
        else:
            if q.get("sub") == ["users"]:
                key = "home"
                html = (f'<a href="{escape(INDEX)}">Administration des groupes</a>'
                        '<form><input type="password" name="password"></form>')
            elif "g" not in q:
                key = "index"
                html = "".join(f'<a href="{escape(link)}">Groupe</a>' for link in panel.PATHS.values())
            else:
                key = int(q["g"][0])
                html = panel.page(self.rows.get(key, ""), key)
            self.reads.append(key)
            if self.expire == key:
                html = LOGIN
        return SimpleNamespace(is_redirect=False, status_code=200, content=html.encode())

    def send(self, form, submit, values, remove):
        super().send(form, submit, values, remove)
        if self.expire == "retour" and self.edits[-1]["forum"].startswith("Confirmé"):
            raise bot.SessionExpired("Session perdue après édition")


class Session:
    cycle = shop.MembersForum.cycle
    ready_checked = True
    tech_profile = notice.Forum.tech_profile
    bank_url = panel.USER + "1"

    def __init__(self, site):
        self.site = self.http = site

    def connect(self, _):
        pass

    def topics(self):
        return {}

    def page(self, url, data=None):
        if urlsplit(url).path == "/admin/":
            return bot.Forum.page(self, url, data)
        return self.site.page(url)

    def send(self, form, submit, changes, remove=()):
        if submit == "post":
            return self.site.send(form, submit, changes, remove)
        return bot.Forum.send(self, form, submit, changes, remove)


class ReconnexionTests(unittest.TestCase):
    def setUp(self):
        self.site = Site()
        self.addCleanup(self.site.store.close)
        self.service = bot.Boutique(Path("."))
        self.service.secret = Mock()
        self.service.secret.read_text.return_value = "simulation"
        self.service.health = Mock()
        self.now = 1000
        clock = SimpleNamespace(monotonic=lambda: self.now, time=lambda: self.now)
        for module in (groups, admin, bot):
            self.enterContext(patch.object(module, "time", clock))
        self.enterContext(patch.object(bot, "sqlite3", SimpleNamespace(connect=lambda _: self.site.store)))
        self.enterContext(patch.object(bot, "closing", nullcontext))
        self.sessions = self.enterContext(patch.object(shop, "MembersForum", side_effect=lambda: Session(self.site)))
        for module, name in ((shop.suggestions, "cycle"), (shop.primes_podium, "process_due"),
                             (shop.demissions_manuelles, "cycle"), (shop.suivi_rangs, "cycle")):
            self.enterContext(patch.object(module, name))
        self.flash = self.enterContext(patch.object(groups, "verify_flash"))
        self.enterContext(patch.object(groups.groupes_identite, "resolve", return_value=("/u42", "Jo", "Formation")))

    def state(self):
        return self.site.store.execute(
            "SELECT statut, commande, bail FROM groupes_suivi WHERE tid=945").fetchone()

    def run_cycle(self, advance=10):
        self.now += advance
        self.service.cycle()

    def interrupted(self, at, stage="demandé", cmd=4201):
        self.site.expire = at
        with self.assertLogs("pn", "WARNING"):
            self.run_cycle()
        self.assertIsNone(self.service.forum)
        self.assertIn("SessionExpired", self.service.health.write_text.call_args.args[0])
        self.assertEqual(self.state(), (stage, cmd, self.now + 10))
        self.site.expire = None

    def test_expired_admin_login_on_each_read_is_not_a_permission_denial(self):
        for page in ("home", "index", 8, 7):
            with self.subTest(page=page):
                self.site.expire = page
                with self.assertRaises(bot.SessionExpired):
                    admin.read(Session(self.site), 7 if page == 7 else 8)
        self.assertEqual(self.site.writes, [])

    def test_expired_login_returned_by_post_also_requires_fresh_inventory(self):
        self.site.expire = "post200"
        with self.assertRaises(bot.SessionExpired):
            admin.ensure(Session(self.site), 4, "/u42", "Jo", True)
        self.site.expire = None
        self.assertFalse(admin.ensure(Session(self.site), 4, "/u42", "Jo", True))
        self.assertEqual(self.site.writes, [("add", 4)])

    def test_session_renewal_resumes_signed_request_before_any_write(self):
        self.interrupted(8)
        self.assertEqual(self.site.edits, [])
        self.assertEqual(self.site.writes, [])
        self.flash.assert_not_called()
        self.run_cycle(2)
        self.assertEqual(self.sessions.call_count, 2)
        self.assertEqual(self.state()[0], "demandé")
        self.assertEqual(self.site.writes, [])
        self.run_cycle(8)
        self.assertEqual(self.state(), ("terminé", 4201, 0))
        self.assertEqual(self.site.writes, EXPECTED)
        self.assertEqual(len(self.site.edits), 2)
        self.flash.assert_called_once()

    def test_rereads_rights_after_reconnection(self):
        self.interrupted(16)
        self.flash.assert_called_once()
        self.site.rows[7] = ""
        self.run_cycle()
        self.assertEqual(self.state(), ("ouvert", 4201, 0))
        self.assertIn("habilité", self.site.edits[-1]["info"])
        self.assertEqual(self.site.writes, [])

    def test_withdrawn_request_is_not_executed_after_reconnection(self):
        self.interrupted(7)
        self.site.withdrawn = True
        with self.assertLogs("pn.groupes", "WARNING"):
            self.run_cycle()
        self.assertEqual(self.state(), ("ouvert", 4201, 0))
        self.assertEqual(self.site.writes, [])
        self.flash.assert_not_called()

    def test_no_second_grant_when_redirect_follows_successful_post(self):
        card = BeautifulSoup(self.site.card, "html.parser")
        confirmation = "Confirmé par Responsable le 01/01/2027 à 10:00"
        card.select_one("#pn-rang-t945-habbo").string = confirmation
        card.select_one("#pn-rang-t945-etat").string = "1/2 · En cours"
        self.site.card = str(card)
        self.interrupted("post")
        self.assertEqual(self.site.writes, EXPECTED[:2])
        self.run_cycle()
        self.assertEqual(self.state(), ("terminé", 4201, 0))
        self.assertEqual(self.flash.call_count, 2)
        self.assertEqual(self.site.writes, EXPECTED)
        self.assertEqual({gid for gid, row in self.site.rows.items() if row == MEMBER}, {3, 4, 16})
        self.assertEqual(self.site.edits[-1]["habbo"], confirmation)
        self.assertEqual(self.site.edits[-1]["etat"], "2/2 · Terminé")

    def test_lost_final_confirmation_only_rereads_notice(self):
        self.interrupted("retour", stage="retour")
        self.site.reads.clear()
        self.run_cycle()
        self.assertEqual(self.state(), ("terminé", 4201, 0))
        self.assertEqual(self.site.reads, [])
        self.assertEqual(self.site.writes, EXPECTED)
        self.assertEqual(len(self.site.edits), 2)
        self.flash.assert_called_once()

    def test_retry_limit_is_per_signed_command(self):
        self.interrupted("home")
        self.interrupted("home", stage="retour")
        self.assertEqual(self.site.edits, [])
        self.run_cycle()
        self.assertEqual(self.state(), ("ouvert", 4201, 0))
        self.assertRegex(self.site.edits[-1]["info"].lower(), "session|connexion")
        self.assertEqual(self.site.writes, [])
        self.site.requests.append(notice.post(4202, "/u7", notice.REQUEST))
        self.interrupted("home", cmd=4202)
        self.run_cycle()
        self.assertEqual(self.state(), ("terminé", 4202, 0))
        self.assertEqual(self.site.writes, EXPECTED)


if __name__ == "__main__":
    unittest.main()
