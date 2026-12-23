import json
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
import groupes_identite as identity


def flash(**values):
    base = dict(domain="PN", kind="up", pseudo="Liz.", grade="Major",
                previous="Brigadier-chef", pole="")
    return {**base, **values}


def member(name, uid, grade="Major", pole="Opération"):
    return dict(pseudo=name, profileUrl=f"https://www.pn-rpg.fr/u{uid}", rank=grade, pole=pole)


def card(name, uid, grade="Superviseur", pole="Formation"):
    detail = " · " + pole if pole else ""
    return (f'<div class="pnd-name"><strong>{grade}</strong>'
            f'<small class="pnd-who"><a href="/u{uid}">{name}</a> · 21/12/2026{detail}</small></div>')


class Forum:
    """Seules les lectures sont disponibles. Tout chemin inattendu fait échouer le test."""

    def __init__(self):
        self.visits = []
        self.members = [member("Autre", 5), member("Liz.", 42, "Lieutenant")]
        self.leads = (
            f'<link rel="canonical" href="{identity._LEADS}">'
            '<div class="sub-header-path"><a href="/f7-effectifs"></a></div>'
            '<div id="main-content"><div class="post"><div class="postbody">'
            '<div class="content"><div id="pn-dir"><div class="pnd-dir">'
            + card("Responsable", 1, "Directeur Technique", "")
            + '</div><div class="pnd-sup">' + card("Cheffe", 6, "Superviseuse")
            + '</div></div></div></div></div></div>')
        self.profile = (
            '<title>Profil - CompteForum</title><dl id="field_id2"><dd>Liz.</dd></dl>'
            '<a href="/admin/?part=users_groups&amp;mode=edit&amp;sub=users&amp;u=42">Admin</a>')
        self.results = '<table><tr><td class="avatar-mini"><a href="/u42">Liz.</a></td></tr></table>'
        self.habbo = "Liz."

    def edit_roster(self):
        self.visits.append("t13")
        value = quote(json.dumps({"members": self.members}))
        return None, f'<div data-pn-roster="{value}"></div>'

    def page(self, url):
        self.visits.append(url)
        data = {identity._LEADS: self.leads, "/u42": self.profile,
                "/memberlist?username=Liz.": self.results}
        return BeautifulSoup(data[url], "html.parser")

    def native_banking(self, profile):
        self.visits.append("native:" + profile)
        return BeautifulSoup(f'<input name="profile_field_13_2" value="{self.habbo}">', "html.parser"), 0, [], ""


class IdentityTest(unittest.TestCase):
    def setUp(self):
        self.forum = Forum()
        self.exit = flash(grade="Civil", kind="exit", previous="Lieutenant", pole="Opération")

    def test_real_forum_username_and_same_tier(self):
        self.assertEqual(identity.snapshot(self.forum, flash(pseudo="LIZ.")),
                         dict(profile="/u42", pole="Opération", grade="Lieutenant", pseudo="Liz."))
        self.assertEqual(identity.resolve(self.forum, flash(), "/u42"), ("/u42", "CompteForum", "Opération"))

    def test_supervisor_title_and_pole_from_t482(self):
        self.forum.members.pop()
        self.forum.leads = self.forum.leads.replace("Cheffe", "Liz.").replace("/u6", "/u42")
        change = flash(grade="Superviseur", kind="nomination")
        self.assertEqual(identity.snapshot(self.forum, change)["grade"], "Superviseuse")
        self.assertEqual(identity.resolve(self.forum, change), ("/u42", "CompteForum", "Formation"))

    def test_same_supervisor_on_both_lists_and_empty_backup_slot(self):
        extra = ('<div class="pnd-card" data-pnd-autres hidden><div class="pnd-name">'
                 '<strong>Superviseur</strong><small></small></div></div>')
        current = ('<div class="pnd-card" data-pnd-pole="Formation">'
                   + card("Liz.", 42, "Superviseur", "Formation") + '</div>')
        self.forum.leads = self.forum.leads.replace('<div class="pnd-sup">', '<div class="pnd-sup">' + extra + current)
        self.forum.members[-1] = member("Liz.", 42, "Superviseur", "Formation")
        change = flash(grade="Superviseur", kind="nomination")
        self.assertEqual(identity.resolve(self.forum, change), ("/u42", "CompteForum", "Formation"))
        self.forum.leads = self.forum.leads.replace('data-pnd-pole="Formation"', 'data-pnd-pole="Inspection"')
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, change)

    def test_wrong_grade_pole_and_old_uid(self):
        for change, uid in [(flash(grade="Capitaine"), ""), (flash(pole="Inspection"), ""),
                            (flash(), "/u5"), (flash(), "Liz."), (flash(), "/u42?u=5")]:
            with self.subTest(change=change, uid=uid), self.assertRaises(ValueError):
                identity.resolve(self.forum, change, uid)

    def test_exit_verifies_both_lists(self):
        self.forum.members.pop()
        self.assertIsNone(identity.snapshot(self.forum, self.exit))
        self.assertEqual(self.forum.visits, ["t13", identity._LEADS])
        self.assertEqual(identity.resolve(self.forum, self.exit, "/u42"),
                         ("/u42", "CompteForum", "Opération"))
        self.assertNotIn("native:/u42", self.forum.visits)
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, flash())

    def test_exit_without_known_profile_requires_exact_podium_match(self):
        self.forum.members.pop()
        self.assertEqual(identity.resolve(self.forum, self.exit), ("/u42", "CompteForum", "Opération"))
        self.assertIn("native:/u42", self.forum.visits)
        self.forum.habbo = "Liz"
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit)
        self.forum.results += self.forum.results.replace("/u42", "/u5")
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit)

    def test_reject_departure_while_listed_even_under_alias(self):
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit, "/u42")
        self.forum.members.pop()
        self.forum.leads = self.forum.leads.replace("/u6", "/u42")
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit, "/u42")
        self.forum.leads = self.forum.leads.replace("Cheffe", "Liz.")
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit)

    def test_missing_source_rank_and_manual_paths_refused_before_lookup(self):
        for change in [dict(self.exit, previous=""), dict(self.exit, previous="Directeur"),
                       flash(domain="IGPN"), flash(domain="Animation"), flash(grade="Directrice"),
                       flash(grade="Civil"), flash(kind="exit")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                identity.resolve(self.forum, change, "/u42")
        self.assertFalse(self.forum.visits)

    def test_duplicate_roster_entries(self):
        for row in [member("Liz.", 42), member("liz.", 77), member("Alias", 42)]:
            self.forum.members.append(row)
            with self.assertRaises(ValueError):
                identity.snapshot(self.forum, flash())
            self.forum.members.pop()
        self.forum.leads = self.forum.leads.replace("Cheffe", "Liz.").replace("/u6", "/u42")
        with self.assertRaises(ValueError):
            identity.snapshot(self.forum, flash())

    def test_missing_or_untrusted_sources_do_not_prove_exit(self):
        self.forum.members.pop()
        leads = self.forum.leads
        for bad in ["", leads.replace("/f7-", "/f8-"), leads.replace("/t482-", "/t481-"),
                    leads.replace("pnd-sup", "wrong"), leads.replace('href="/u6"', 'href="/login"')]:
            self.forum.leads = bad
            with self.assertRaises(ValueError):
                identity.resolve(self.forum, self.exit, "/u42")
        self.forum.leads = leads
        self.forum.members = []
        with self.assertRaises(ValueError):
            identity.resolve(self.forum, self.exit, "/u42")

    def test_member_profile_links_are_local_and_exact(self):
        for link in ["https://www.pn-rpg.fr.example/u42", "/u42/edit", "/u42?foo=1", "/u0", "Liz.", ""]:
            self.forum.members[-1]["profileUrl"] = link
            with self.subTest(link=link), self.assertRaises(ValueError):
                identity.resolve(self.forum, flash())

    def test_profile_requires_verified_uid_habbo_and_forum_name(self):
        src = self.forum.profile
        for bad in [src.replace("u=42", "u=43"), src.replace("u=42", "u=42&u=1"),
                    src.replace("Liz.", "Liz"), src.replace("Profil - ", "Autre - "),
                    src.replace("CompteForum", ""), src.replace("mode=edit", "mode=read"),
                    src.replace("/admin/", "https://example.org/admin/"), src + src]:
            self.forum.profile = bad
            with self.assertRaises(ValueError):
                identity.resolve(self.forum, flash())


if __name__ == "__main__":
    unittest.main()
