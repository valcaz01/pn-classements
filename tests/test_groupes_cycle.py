"""Cycle complet de la notice de gestion, sans accès réseau."""
from html import escape
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
import groupes_suivi as groups
import suivi_rangs as ranks


CHANGE = dict(pseudo="Jo", previous="Brigadier-chef", grade="Major",
              domain="PN", kind="up", pole="Formation")
REQUEST = ('<div id="pn-appliquer-t945-p4200-u7">Demande de mise à jour des groupes · '
           '<a href="/viewtopic?p=4200#4200">Voir la fiche</a></div>')


def post(pid, author, message):
    return (f'<div class="post" id="p{pid}"><div class="postprofile-name">'
            f'<a href="{author}">Compte</a></div>'
            f'<ul class="profile-icons"><li><a href="/post?p={pid}&amp;mode=editpost">Éditer</a></li></ul>'
            f'<div class="postbody"><div class="content">{message}</div></div></div>')


def fields(source):
    doc = BeautifulSoup(source, "html.parser")
    return {key: doc.select_one(f"span#pn-rang-t945-{key}").get_text(strip=True)
            for key in ("habbo", "forum", "info", "etat")}


class Forum:
    tech_profile = "/u97"

    def __init__(self):
        self.store = sqlite3.connect(":memory:")
        ranks.schema(self.store)
        with self.store:
            groups.keep_profile(self.store, "JO", "/u42")
            groups.open_case(self.store, 945, 4200, CHANGE)
        self.card = ranks.card_html(945, "/t945-jo-passe-major", CHANGE, self.tech_profile)
        self.author = self.tech_profile
        self.requests = [post(4201, "/u7", REQUEST)]
        self.edits = []
        self.fail = None
        self.withdrawn = False

    def page(self, url):
        target = urlsplit(url)
        if target.path == "/post" and parse_qs(target.query) == {"p": ["4200"], "mode": ["editpost"]}:
            html = ('<form name="post" action="/post" method="post"><input name="p" value="4200">'
                    '<input name="mode" value="editpost"><input name="t" value="908">'
                    f'<textarea name="message">{escape(self.card)}</textarea></form>')
        elif url == ranks.NOTICE or url in ("/viewtopic?p=4200", "/viewtopic?p=4201", "/viewtopic?p=4202"):
            requests = "" if self.withdrawn and url != ranks.NOTICE else "".join(self.requests)
            html = (f'<link rel="canonical" href="{ranks.NOTICE}">'
                    '<div class="sub-header-path"><a href="/f16-supervision">Supervision</a></div>'
                    '<div id="main-content">'
                    + post(4133, "/u1", '<div id="pn-rangs-guide"></div>')
                    + post(4200, self.author, self.card) + requests + '</div>')
        else:
            raise AssertionError(url)
        return BeautifulSoup(html, "html.parser")

    def send(self, form, submit, values, remove):
        if form.select_one('[name=p]')["value"] != "4200" or submit != "post":
            raise AssertionError("Mauvais message édité")
        self.edits.append(fields(values["message"]))
        if len(self.edits) == 2 and self.fail == "before":
            raise TimeoutError("Édition non enregistrée")
        self.card = values["message"]
        if len(self.edits) == 2 and self.fail == "after":
            raise TimeoutError("Réponse perdue après enregistrement")


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.forum = Forum()
        self.addCleanup(self.forum.store.close)
        self.clock = self.mock(groups, "time")
        self.clock.monotonic.return_value = self.clock.time.return_value = 1000
        self.read = self.mock(groups.groupes_admin, "read")
        self.read.side_effect = lambda forum, gid: {7: {"/u7": "Responsable"}, 8: {"/u1": "Direction"}}[gid]
        self.apply = self.mock(groups, "apply_groups")
        self.apply.return_value = "Responsable", "Ajout : GI Formation"
        self.verify = self.mock(groups, "verify_flash")

    def mock(self, module, name):
        handle = patch.object(module, name)
        self.addCleanup(handle.stop)
        return handle.start()

    def cycle(self, advance=10):
        self.clock.monotonic.return_value += advance
        self.clock.time.return_value += advance
        groups.cycle(self.forum)

    def state(self):
        return self.forum.store.execute(
            "SELECT statut, commande, auteur FROM groupes_suivi WHERE tid=945").fetchone()

    def test_confirm_then_ignore_same_request_and_new_click(self):
        self.cycle()
        self.verify.assert_called_once_with(self.forum, 945, CHANGE)
        self.apply.assert_called_once_with(self.forum, CHANGE, "/u42", "/u7")
        self.assertEqual(self.state(), ("terminé", 4201, "/u7"))
        start, final = self.forum.edits
        self.assertIn("En cours", start["info"])
        self.assertEqual(start["forum"], "À confirmer")
        self.assertEqual(final["habbo"], "À confirmer")
        self.assertEqual(final["etat"], "1/2 · En cours")
        self.assertTrue(final["forum"].startswith("Confirmé par Responsable le "))
        self.assertEqual(final["info"], "Groupes vérifiés · Ajout : GI Formation")
        self.cycle()
        # Une autre fiche ouverte force une nouvelle lecture de la notice.
        with self.forum.store:
            groups.open_case(self.forum.store, 946, 4203, dict(CHANGE, pseudo="Autre"))
        self.forum.requests.append(post(4202, "/u7", REQUEST))
        self.cycle()
        self.assertEqual(self.state(), ("terminé", 4201, "/u7"))
        self.assertEqual(len(self.forum.edits), 2)
        self.apply.assert_called_once()

    def test_habbo_confirmation_preserved(self):
        doc = BeautifulSoup(self.forum.card, "html.parser")
        doc.select_one("#pn-rang-t945-habbo").string = "Confirmé par Léa le 21/12/2026"
        doc.select_one("#pn-rang-t945-etat").string = "1/2 · En cours"
        self.forum.card = str(doc)
        self.cycle()
        final = fields(self.forum.card)
        self.assertEqual(final["habbo"], "Confirmé par Léa le 21/12/2026")
        self.assertEqual(final["etat"], "2/2 · Terminé")
        self.assertEqual(self.state()[0], "terminé")

    def test_impersonation_quotes_and_other_card_are_ignored(self):
        self.forum.requests = [
            post(4201, "/u8", REQUEST),
            post(4202, "/u7", f"<blockquote>{REQUEST}</blockquote>"),
            post(4203, "/u7", f'<div class="signature">{REQUEST}</div>'),
            post(4204, "/u7", REQUEST.replace("4200", "4199")),
            post(4205, "/u7", REQUEST.replace("#4200", "#4199")),
        ]
        self.cycle()
        self.assertEqual(self.state(), ("ouvert", 0, None))
        self.assertFalse(self.forum.edits)
        self.verify.assert_not_called()
        self.apply.assert_not_called()

    def test_request_removed_between_discovery_and_application(self):
        self.forum.withdrawn = True
        with self.assertLogs("pn.groupes", "WARNING"):
            self.cycle()
        self.assertEqual(self.state(), ("ouvert", 4201, "/u7"))
        self.assertFalse(self.forum.edits)
        self.apply.assert_not_called()

    def test_card_author_is_not_bot(self):
        self.forum.author = "/u7"
        with self.assertLogs("pn.groupes", "WARNING"):
            self.cycle()
        self.assertFalse(self.forum.edits)
        self.apply.assert_not_called()

    def test_refused_actor_requires_a_new_reply(self):
        self.read.side_effect = None
        self.read.return_value = {}
        self.cycle()
        self.assertEqual(self.state(), ("ouvert", 4201, "/u7"))
        self.assertIn("À vérifier", fields(self.forum.card)["info"])
        self.read.side_effect = lambda forum, gid: {"/u7": "Responsable"} if gid == 7 else {}
        self.cycle()
        self.apply.assert_not_called()
        self.forum.requests.append(post(4202, "/u7", REQUEST))
        self.cycle()
        self.assertEqual(self.state(), ("terminé", 4202, "/u7"))
        self.apply.assert_called_once()

    def retry_final_edit(self, failure, attempts):
        self.forum.fail = failure
        with self.assertLogs("pn.groupes", "WARNING"):
            self.cycle()
        self.assertEqual(self.state(), ("retour", 4201, "/u7"))
        self.apply.assert_called_once()
        self.cycle(10)
        self.assertEqual(len(self.forum.edits), 2)
        self.cycle(50)
        self.assertEqual(self.state(), ("terminé", 4201, "/u7"))
        self.assertEqual(len(self.forum.edits), attempts)
        self.assertEqual(fields(self.forum.card), self.forum.edits[1])
        self.apply.assert_called_once()
        self.verify.assert_called_once()

    def test_retry_edit_after_group_change_does_not_repeat_attribution(self):
        self.retry_final_edit("before", 3)

    def test_lost_confirmation_after_edit_only_rereads_card(self):
        self.retry_final_edit("after", 2)


if __name__ == "__main__":
    unittest.main()
