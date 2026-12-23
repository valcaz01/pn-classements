"""Tests locaux de la gestion des adhésions dans le panneau Forumactif."""
from html import escape
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
import groupes_admin as admin
from boutique_forum import Forum


EDIT = "/admin/?part=users_groups&sub=groups&mode=editgroup"
ACTION = EDIT + "&tid=test&_t=test"
USER = "/admin/?part=users_groups&sub=users&mode=edit&u="
NAMES = {
    1: "Administrateurs", 3: "Gradés Débutants", 4: "Gradés Intermédiaires", 5: "Gradés Confirmés",
    6: "Hauts Gradés", 7: "Supervision", 8: "Direction", 13: "Inspecteurs — Hauts gradés",
    14: "GD — Formation", 15: "GD — Opération", 16: "GI — Formation", 17: "GI — Opération",
    18: "GC — Formation", 19: "GC — Opération", 20: "GC — Inspection", 21: "HG — Formation",
    22: "HG — Opération",
}
PATHS = {gid: f"{EDIT}&g={gid}" for gid in NAMES}
NEXT = PATHS[4] + "&start=20&usersearch="


def member(uid=39, name="Pseudo", checked=False):
    mark = " checked" if checked else ""
    return (f'<tr class="row1"><td><a href="{escape(USER)}{uid}"><b>{escape(name)}</b></a></td>'
            f'<td><input type="checkbox" name="user_delete[]" value="{uid}"{mark}></td></tr>')


def page(rows="", gid=4, pagination=""):
    # Les propriétés du groupe et son modérateur se trouvent dans le premier formulaire.
    # Seul le deuxième peut servir à la gestion des adhésions.
    return (f'<form name="post" method="post" action="{escape(ACTION)}">'
            f'<input name="group_name" value="{NAMES[gid]}">'
            f'<a href="{escape(USER)}17">Modérateur</a>'
            '<input name="group_status" value="2"><input type="submit" name="group_update">'
            '<input type="submit" name="group_delete"></form>'
            f'<form name="post_user" method="post" action="{escape(ACTION)}">'
            f'<input type="hidden" name="g" value="{gid}"><input type="hidden" name="mode" value="editgroup">'
            '<input type="text" name="useradd"><input type="submit" name="add_user_action" value="Ajouter le membre">'
            f'<table>{rows}</table><div class="pagination">{pagination}</div>'
            '<input type="submit" name="user_delete_action" value="Supprimer la sélection"></form>')


class Panel:
    # Encodage identique au bot. Le transport est strictement en mémoire, même après une erreur.
    send = Forum.send
    tech_profile = "/u97"

    def __init__(self, initial=None, after=None, disconnect=False):
        self.docs = {0: page() if initial is None else initial}
        self.after = after
        self.disconnect = disconnect
        self.reads, self.posts = [], []

    def page(self, url, data=None):
        dest = urlsplit(url)
        params = parse_qs(dest.query, keep_blank_values=True)
        if (dest.netloc not in ("", "www.pn-rpg.fr") or dest.path != "/admin/" or
                any(params.get(k) != [v] for k, v in
                    {"part": "users_groups", "sub": "groups", "mode": "editgroup"}.items())):
            raise AssertionError("Accès hors du formulaire des membres")
        if data is None:
            self.reads.append(params)
            return BeautifulSoup(self.docs[int(params.get("start", ["0"])[0])], "html.parser")
        self.posts.append((params, data))
        if self.after is not None:
            self.docs = {0: self.after}
        if self.disconnect:
            raise TimeoutError("Réponse du panneau perdue")
        return BeautifulSoup("", "html.parser")


class AdminGroupsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(admin, "index", return_value=PATHS))

    def assert_action(self, forum, gid, want):
        self.assertEqual(len(forum.posts), 1)
        params, data = forum.posts[0]
        self.assertEqual(params, parse_qs(urlsplit(ACTION).query))
        expected = [("g", str(gid)), ("mode", "editgroup")]
        if want:
            expected += [("useradd", "Pseudo"), ("add_user_action", "Ajouter le membre")]
        else:
            expected += [("user_delete[]", "39"), ("user_delete_action", "Supprimer la sélection")]
            if ("useradd", "") in data:
                expected.append(("useradd", ""))
        self.assertCountEqual(data, expected)

    def test_read_only_identifies_members_from_second_form(self):
        for gid in (1, 7, 8):
            with self.subTest(gid=gid):
                forum = Panel(page(member(39, "Jo & Li"), gid))
                self.assertEqual(admin.read(forum, gid), {"/u39": "Jo & Li"})
                self.assertEqual(forum.reads[0]["g"], [str(gid)])
                self.assertEqual(forum.posts, [])

    def test_probe_never_submits_either_form(self):
        for gid in sorted(set(NAMES) - {1, 8}):
            with self.subTest(gid=gid):
                forum = Panel(page(member(), gid))
                self.assertTrue(admin.probe(forum, gid))
                self.assertEqual(forum.posts, [])
        for bad in (page().replace('name="useradd"', 'name="other"'),
                    page().replace('name="add_user_action"', 'name="group_update"'),
                    page().replace('name="user_delete_action"', 'name="group_delete"')):
            forum = Panel(bad)
            self.assertFalse(admin.probe(forum, 4))
            self.assertEqual(forum.posts, [])

    def test_only_rank_and_combined_groups_writable(self):
        for gid in (0, 1, 2, 8, 9, 10, 11, 12, 23, 24, 25, 26, 27, 30, 99):
            forum = Panel(page(member(), gid if gid in NAMES else 4))
            with self.subTest(gid=gid):
                self.assertFalse(admin.probe(forum, gid))
                for want in [True, False]:
                    with self.assertRaises((ValueError, RuntimeError)):
                        admin.ensure(forum, gid, "/u39", "Pseudo", want)
                self.assertEqual(forum.posts, [])

    def test_add_and_replay_from_empty_group(self):
        for gid in (3, 4, 7, 13, 22):
            with self.subTest(gid=gid):
                forum = Panel(page(gid=gid), page(member(), gid))
                self.assertTrue(admin.ensure(forum, gid, "/u39", "Pseudo", True))
                self.assertFalse(admin.ensure(forum, gid, "/u39", "Pseudo", True))
                self.assert_action(forum, gid, True)
                self.assertGreaterEqual(len(forum.reads), 3)

    def test_founder_and_bot_are_protected(self):
        forum = Panel()
        for profile in ("/u1", forum.tech_profile):
            for want in (True, False):
                with self.assertRaises(ValueError):
                    admin.ensure(forum, 4, profile, "Pseudo", want)
        self.assertEqual(forum.posts, [])

    def test_wrong_or_filtered_pagination_blocks_all_writes(self):
        for url in (NEXT.replace("g=4", "g=7"), NEXT + "autre", "https://example.org" + NEXT):
            forum = Panel(page(pagination=f'<a href="{escape(url)}">2</a>'))
            with self.assertRaises(ValueError):
                admin.ensure(forum, 4, "/u39", "Pseudo", True)
            self.assertEqual(len(forum.reads), 1)
            self.assertEqual(forum.posts, [])

    def test_read_and_remove_from_second_page_without_other_selections(self):
        nav = f'<a href="{escape(NEXT)}">2</a>'
        forum = Panel(page(member(50, "Autre", True), pagination=nav), page(member(50, "Autre")))
        forum.docs[20] = page(member() + member(51, "Troisième", True))
        self.assertEqual(admin.read(forum, 4), {"/u50": "Autre", "/u39": "Pseudo", "/u51": "Troisième"})
        self.assertTrue(admin.ensure(forum, 4, "/u39", "Pseudo", False))
        self.assertFalse(admin.ensure(forum, 4, "/u39", "Pseudo", False))
        self.assert_action(forum, 4, False)

    def test_add_never_removes_an_already_checked_member(self):
        other = member(50, "Autre", True)
        forum = Panel(page(other), page(other + member()))
        self.assertTrue(admin.ensure(forum, 4, "/u39", "Pseudo", True))
        self.assert_action(forum, 4, True)

    def test_absent_member_removal_is_a_noop(self):
        forum = Panel(page(member(50, "Autre")))
        self.assertFalse(admin.ensure(forum, 4, "/u39", "Pseudo", False))
        self.assertEqual(forum.posts, [])

    def test_no_write_to_wrong_group_or_form(self):
        html = page()
        for doc in (page(gid=7), html.replace("Gradés Intermédiaires", "Direction"),
                    html.replace('method="post"', 'method="get"'), html.replace("editgroup", "deletegroup"),
                    html.replace('action="/admin/', 'action="https://example.org/admin/'),
                    html.replace('name="post_user"', 'name="other"'), html + html):
            forum = Panel(doc)
            with self.assertRaises((ValueError, RuntimeError)):
                admin.ensure(forum, 4, "/u39", "Pseudo", True)
            self.assertEqual(forum.posts, [])

    def test_identity_conflicts_do_not_change_membership(self):
        for rows, want in [(member(39, "Autre"), False), (member(50, "Pseudo"), True),
                           (member().replace('value="39"', 'value="50"'), False)]:
            forum = Panel(page(rows))
            with self.assertRaises((ValueError, RuntimeError)):
                admin.ensure(forum, 4, "/u39", "Pseudo", want)
            self.assertEqual(forum.posts, [])

    def test_network_loss_requires_reread_not_a_second_post(self):
        forum = Panel(after=page(member()), disconnect=True)
        self.assertTrue(admin.ensure(forum, 4, "/u39", "Pseudo", True))
        self.assert_action(forum, 4, True)
        self.assertGreaterEqual(len(forum.reads), 2)
        for disconnect in (True, False):
            forum = Panel(disconnect=disconnect)
            with self.assertRaises(RuntimeError):
                admin.ensure(forum, 4, "/u39", "Pseudo", True)
            self.assert_action(forum, 4, True)
            self.assertGreaterEqual(len(forum.reads), 2)
