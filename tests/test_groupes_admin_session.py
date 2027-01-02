"""Connexion au panneau des groupes. Seul le transport HTTP est simulé."""
from html import escape
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import groupes_admin as admin
from boutique_forum import Forum, SessionExpired, local
from test_groupes_admin import NEXT, PATHS, member, page


HOME = "/admin/?part=users_groups&sub=users&tid=test"
GROUPS = "/admin/?part=users_groups&sub=groups&tid=test"
LOGIN = ('<form action="/login" method="post"><input name="username">'
         '<input name="password" type="password"><input type="submit" name="login"></form>')
PAGES = {
    HOME: f'<a href="{escape(GROUPS)}">Administration des groupes</a>',
    GROUPS: "".join(f'<a href="{escape(url)}">Modifier</a>' for url in PATHS.values()),
    PATHS[4]: page(member(), pagination=f'<a href="{escape(NEXT)}">2</a>'),
    NEXT: page(member(42, "Autre")),
}


def panel(docs):
    responses = {local(path): html.encode("utf-8") for path, html in docs.items()}

    def request(method, url, **kwargs):
        if method != "GET" or kwargs.get("data") is not None:
            raise AssertionError("Aucune écriture permise")
        return SimpleNamespace(status_code=200, is_redirect=False, content=responses[url])

    forum = Forum()
    forum.http = SimpleNamespace(request=request)
    forum.bank_url = HOME
    return forum


class AdminSessionTests(unittest.TestCase):
    def test_login_with_http_200_interrupts_every_stage_including_pagination(self):
        for path in PAGES:
            with self.subTest(path=path):
                forum = panel({**PAGES, path: LOGIN})
                with self.assertRaises(SessionExpired):
                    admin.read(forum, 4)

    def test_password_field_on_a_valid_panel_does_not_signal_expiry(self):
        field = '<form name="settings"><input name="password" type="password"></form>'
        forum = panel({path: field + html for path, html in PAGES.items()})
        self.assertEqual(admin.read(forum, 4), {"/u39": "Pseudo", "/u42": "Autre"})

    def test_incomplete_page_without_login_still_blocks_membership_changes(self):
        for path in PAGES:
            with self.subTest(path=path):
                forum = panel({**PAGES, path: "<p>Page incomplète</p>"})
                with self.assertRaises(ValueError):
                    admin.ensure(forum, 4, "/u43", "Nouveau", True)
