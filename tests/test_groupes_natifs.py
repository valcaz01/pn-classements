"""Tests hors ligne du formulaire des groupes Forumactif. Pas de client HTTP."""
from pathlib import Path
import sys
import unittest

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
from boutique_forum import Forum
from groupes_natifs import GROUPS, ensure, probe, read


PATH = "/g4-grades-intermediaires"
TOKEN = '<input type="hidden" name="g" value="4"><input type="hidden" name="tid" value="test">'


def row(uid, name, checkbox=True):
    box = f'<input name="members[]" value="{uid}" type="checkbox" checked>' if checkbox else ""
    return (f'<tr><td><a href="/u{uid}"><i>icône</i><b>{name}</b><span class="group-icon">+</span></a>'
            f'</td><td>{box}</td></tr>')


def group(rows="", page="", edit=True):
    rows = rows or "<tr><td colspan='2'>Ce groupe n'a pas de membres</td></tr>"
    listing = ('<table class="table1"><tr><th colspan="2">Modérateur du groupe</th></tr>'
               + row(10, "Modération", False) + '<tr><th colspan="2">Membres du groupe</th></tr>'
               + rows + '<tr><td colspan="2">En attente</td></tr>' + row(70, "Attente") + '</table>')
    if edit:
        listing = (f'<form method="POST" action="{PATH}">{listing}'
                   '<input name="username" type="text"><input type="button" value="Rechercher">'
                   '<input type="submit" name="add" value="Ajouter le membre">'
                   '<input type="submit" name="remove" value="Supprimer la sélection">'
                   + TOKEN + '</form>')
    return ('<div id="main-content"><h1 class="page-title">Gradés Intermédiaires</h1>'
            '<form method="post" action="/g1-administrateurs"><input name="groupstatus"></form>'
            + listing + '<div class="pagination">' + page + '</div></div>')


def confirmation(fields):
    return (f'<form method="post" action="{PATH}">{TOKEN}{fields}'
            '<input name="confirm" type="submit" value="Oui"><input type="submit" name="cancel"></form>')


REMOVE = '<input type="hidden" name="remove" value="1"><input type="hidden" name="members[]" value="21">'


class Fixture:
    # Utiliser le véritable encodage de Forum.send, sans ouvrir de session.
    send = Forum.send

    def __init__(self, initial=None, after=None, confirm="", disconnect=False):
        self.docs = {PATH: initial or group()}
        self.after = after
        self.confirm = confirm
        self.disconnect = disconnect
        self.posts, self.reads = [], []

    def page(self, url, data=None):
        if data is None:
            self.reads.append(url)
            return BeautifulSoup(self.docs[url], "html.parser")
        self.posts.append((url, data))
        if self.confirm and len(self.posts) == 1:
            return BeautifulSoup(self.confirm, "html.parser")
        if self.after is not None:
            self.docs = {PATH: self.after}
        if self.disconnect:
            raise TimeoutError("Réponse perdue")
        return BeautifulSoup("", "html.parser")


class NativeTests(unittest.TestCase):
    def test_probe_only_checks_controls_never_posts(self):
        js = '<a href="javascript:Pagination();">Page</a><a href="#">…</a>'
        for doc, expected in [(group(page=js), True), (group(row(11, "Jo")), True),
                              (group(edit=False), False), (group().replace(TOKEN, ""), False),
                              (group().replace('name="remove"', 'name="remove" disabled'), False),
                              (group().replace('name="username"', 'name="autre"'), False),
                              (group().replace('name="add"', 'name="autre"'), False)]:
            forum = Fixture(doc)
            self.assertIs(probe(forum, 4), expected)
            self.assertEqual(forum.reads, [PATH])
            self.assertEqual(forum.posts, [])
        forum = Fixture()
        for gid in [1, 2, 8, 10, 23, 24, 25, 26]:
            self.assertFalse(probe(forum, gid))
        self.assertEqual((forum.reads, forum.posts), ([], []))

    def test_moderator_members_icons_and_pagination(self):
        forum = Fixture(group(row(11, "Jo"), f'<a href="{PATH}?start=15">2</a>', False))
        forum.docs[PATH + "?start=15"] = group(row(21, "Li"), '<a href="?start=0">1</a>', False)
        self.assertEqual(read(forum, 4), {"/u10": "Modération", "/u11": "Jo", "/u21": "Li"})
        self.assertEqual(forum.reads, [PATH, PATH + "?start=15"])
        self.assertEqual(forum.posts, [])

    def test_add_from_empty_then_noop(self):
        forum = Fixture(after=group(row(21, "Li")))
        self.assertTrue(ensure(forum, 4, "/u21", "Li", True))
        self.assertFalse(ensure(forum, 4, "/u21", "li", True))
        self.assertEqual(len(forum.posts), 1)
        self.assertEqual(forum.posts[0][0], PATH)
        self.assertCountEqual(forum.posts[0][1], [("add", "Ajouter le membre"), ("username", "Li"),
                                                  ("g", "4"), ("tid", "test")])
        self.assertEqual(forum.reads, [PATH] * 3)

    def test_remove_single_member_from_second_page_without_other_selections(self):
        forum = Fixture(group(row(12, "Un"), '<a href="?start=15">2</a>'), group(row(12, "Un")))
        forum.docs[PATH + "?start=15"] = group(row(21, "Li") + row(22, "Deux")).replace('value="test"', 'value="page2"')
        self.assertTrue(ensure(forum, 4, "/u21", "Li", False))
        self.assertFalse(ensure(forum, 4, "/u21", "Li", False))
        self.assertEqual(len(forum.posts), 1)
        self.assertCountEqual(forum.posts[0][1], [("remove", "Supprimer la sélection"), ("members[]", "21"),
                                                  ("g", "4"), ("tid", "page2")])

    def test_can_only_modify_rank_and_combined_groups(self):
        allowed = {*range(3, 8), *range(13, 23)}
        for gid in sorted(allowed):
            with self.subTest(gid=gid):
                path = GROUPS[gid]
                def render(rows):
                    return (group(rows).replace(PATH, path)
                            .replace("Gradés Intermédiaires", path.split("-", 1)[1].replace("-", " "))
                            .replace('name="g" value="4"', f'name="g" value="{gid}"'))
                forum = Fixture()
                forum.docs = {path: render("")}
                forum.after = None
                with self.assertRaises(RuntimeError):
                    ensure(forum, gid, "/u21", "Li", True)
                self.assertEqual([url for url, _ in forum.posts], [path])
        forum = Fixture()
        for gid in [*sorted(set(range(32)) - allowed), "4", True, 4.0]:
            with self.subTest(gid=gid), self.assertRaises(ValueError):
                ensure(forum, gid, "/u21", "Li", True)
        for gid in [1, 2, 31]:
            with self.assertRaises(ValueError):
                read(forum, gid)
        self.assertEqual((forum.posts, forum.reads), ([], []))

    def test_read_only_specialty(self):
        forum = Fixture()
        forum.docs = {GROUPS[25]: group(row(21, "Li"), edit=False).replace("Gradés Intermédiaires", "IGPN")}
        self.assertEqual(read(forum, 25)["/u21"], "Li")

    def test_moderator_or_identity_conflict(self):
        forum = Fixture(group(row(21, "Li")))
        for uid, name, want in [("/u10", "Modération", False), ("/u21", "Autre", False),
                                ("/u4", "Li", True), ("21", "Li", True), ("/u22", "Li\n", True),
                                ("/u22", "", True), ("/u21", "Li", 1)]:
            with self.subTest(uid=uid, name=name), self.assertRaises(ValueError):
                ensure(forum, 4, uid, name, want)
        self.assertFalse(ensure(forum, 4, "/u10", "Modération", True))
        self.assertEqual(forum.posts, [])

    def test_incomplete_or_wrong_page_does_not_post(self):
        html = group(row(21, "Li"))
        for bad in [html.replace(PATH, "/g5-grades-confirmes"), html.replace(PATH, "https://example.org" + PATH),
                    html.replace("POST", "GET"), html.replace(TOKEN, TOKEN * 2), html.replace(TOKEN, ""),
                    html.replace('value="4"', 'value="5"'), html.replace("Intermédiaires", "Confirmés"),
                    html.replace('value="21"', 'value="22"'), html.replace("Membres du groupe", "Autre"),
                    group(row(21, "Li", False)), group(row(21, "Li"), edit=False),
                    group(row(21, "Li"), '<a href="/g4-grades-intermediaires?mode=remove">2</a>')]:
            forum = Fixture(bad)
            with self.assertRaises(ValueError):
                ensure(forum, 4, "/u21", "Li", False)
            self.assertEqual(forum.posts, [])

    def test_only_confirm_the_requested_action_for_one_member(self):
        forum = Fixture(group(row(21, "Li")), group(), confirmation(REMOVE))
        self.assertTrue(ensure(forum, 4, "/u21", "Li", False))
        self.assertEqual(len(forum.posts), 2)
        self.assertCountEqual(forum.posts[1][1], [("g", "4"), ("tid", "test"), ("remove", "1"),
                                                  ("members[]", "21"), ("confirm", "Oui")])
        for bad in [confirmation(REMOVE.replace("21", "22")), confirmation(REMOVE * 2),
                    confirmation(REMOVE.replace("remove", "add")), confirmation(REMOVE).replace(PATH, "/g7-supervision"),
                    confirmation(REMOVE).replace('value="4"', 'value="7"'), confirmation(""),
                    confirmation(REMOVE + '<input type="hidden" name="u" value="22">')]:
            forum = Fixture(group(row(21, "Li")), group(), bad)
            with self.assertRaises(ValueError):
                ensure(forum, 4, "/u21", "Li", False)
            self.assertEqual(len(forum.posts), 1)

    def test_network_loss_is_reconciled_without_second_post(self):
        forum = Fixture(after=group(row(21, "Li")), disconnect=True)
        self.assertTrue(ensure(forum, 4, "/u21", "Li", True))
        self.assertEqual(len(forum.posts), 1)
        self.assertEqual(forum.reads, [PATH, PATH])
        for disconnect in (True, False):
            forum = Fixture(disconnect=disconnect)
            with self.assertRaises(RuntimeError):
                ensure(forum, 4, "/u21", "Li", True)
            self.assertEqual(len(forum.posts), 1)
            self.assertEqual(forum.reads, [PATH, PATH])
