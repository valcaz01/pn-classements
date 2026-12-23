"""Vérifications hors ligne des changements de rang et de leur suivi dans t908."""
import sqlite3
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

SERVER = Path(__file__).resolve().parents[1] / "serveur"
sys.path.insert(0, str(SERVER))
import suivi_rangs as suivi


REGISTER = "/t908-gerer-les-groupes-forum-et-habbo"
FLASH = "/t945-jo-passe-major-0"


def flash(grade, kind="manual", previous="", domain="PN", pseudo="Jo"):
    return dict(pseudo=pseudo, domain=domain, grade=grade, previous=previous,
                kind=kind, pole="Formation" if domain == "PN" else domain)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        suivi.schema(self.db)

    def test_pn_transitions_in_both_directions(self):
        for before, after in [
            ("Gardien de la paix", "Brigadier"),
            ("Brigadier-chef", "Major"),
            ("Lieutenant", "Capitaine"),
            ("Commandant", "Commissaire adjoint"),
            ("Commissaire", "Superviseur"),
            ("Superviseuse", "Directrice adjointe"),
        ]:
            for kind, old, new in [("up", before, after), ("down", after, before)]:
                with self.subTest(old=old, new=new):
                    change = suivi.plan(self.db, 945, flash(new, kind, old))
                    self.assertIsNotNone(change)
                    self.assertEqual((change["previous"], change["grade"]), (old, new))

    def test_internal_grade_changes_do_not_change_groups(self):
        for old, new in [
            ("Brigadier", "Brigadier-chef"),
            ("Major", "Lieutenant"),
            ("Capitaine", "Commandante"),
            ("Commissaire", "Commissaire adjoint"),
            ("Directeur technique", "Directrice"),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIsNone(suivi.plan(self.db, 945, flash(new, "up", old)))
                self.assertIsNone(suivi.plan(self.db, 945, flash(old, "down", new)))

    def test_manual_uses_history_without_committing_the_change(self):
        suivi.remember(self.db, "PN", "Jo", "Major", 931)
        self.assertIsNone(suivi.plan(self.db, 940, flash("Lieutenante")))
        change = suivi.plan(self.db, 945, flash("Capitaine"))
        self.assertEqual(change["previous"], "Major")
        self.assertEqual(change["grade"], "Capitaine")
        self.assertEqual(suivi.plan(self.db, 945, flash("Capitaine")), change)
        suivi.remember(self.db, "PN", "Jo", "Capitaine", 945)
        self.assertIsNone(suivi.plan(self.db, 946, flash("Commandant")))

    def test_delayed_or_seeded_history_cannot_overwrite_a_newer_grade(self):
        suivi.remember(self.db, "PN", "Jo", "Capitaine", 944)
        suivi.remember(self.db, "PN", "Jo", "Major", 940)
        suivi.remember(self.db, "PN", "Jo", "Major")
        change = suivi.plan(self.db, 945, flash("Lieutenant"))
        self.assertEqual(change["previous"], "Capitaine")

    def test_points_alone_do_not_require_group_actions(self):
        self.assertIsNone(suivi.plan(self.db, 945, flash("Major", "regular")))
        suivi.remember(self.db, "PN", "Jo", "Major")
        self.assertIsNone(suivi.plan(self.db, 946, flash("Major", "regular")))
        self.assertIsNone(suivi.plan(self.db, 947, flash("Commandant", "regular")))

    def test_dont_guess_origin_when_a_grade_is_not_in_history(self):
        for item in (flash("Major"), flash("Major", "up"), flash("Lieutenant", "down"),
                     flash("Palier IV", "special", domain="Animation")):
            with self.subTest(item=item):
                self.assertIsNone(suivi.plan(self.db, 945, item))

    def test_explicit_transition_overrides_history(self):
        suivi.remember(self.db, "PN", "Jo", "Lieutenant", 914)
        change = suivi.plan(self.db, 945, flash("Major", "up", "Brigadier-chef"))
        self.assertEqual(change["previous"], "Brigadier-chef")
        # La mise à jour des effectifs d'une candidature peut précéder son Flash.
        suivi.remember(self.db, "PN", "Alice", "Major")
        self.assertIsNotNone(suivi.plan(self.db, 946, flash("Major", "entry", pseudo="ALICE")))

    def test_unambiguous_changes_with_no_history(self):
        for kind, grade in [("entry", "Brigadier"), ("exit", "Civil"), ("nomination", "Superviseur")]:
            with self.subTest(kind=kind):
                change = suivi.plan(self.db, 945, flash(grade, kind))
                self.assertIsNotNone(change)
                self.assertEqual(change["grade"], grade)

    def test_independent_domains_and_neighbors(self):
        suivi.remember(self.db, "PN", "Jo", "Capitaine", 920)
        suivi.remember(self.db, "Animation", "Jo", "Palier II", 921)
        suivi.remember(self.db, "IGPN", "Jo", "Palier VII", 922)
        self.assertIsNone(suivi.plan(self.db, 945, flash("Commandant")))
        for domain, old, sibling, other in [
            ("Animation", "Palier II", "Palier I", "Palier III"),
            ("IGPN", "Palier VII", "Palier VIII", "Palier VI"),
        ]:
            with self.subTest(domain=domain):
                for grade in (old, sibling):
                    self.assertIsNone(suivi.plan(self.db, 945, flash(grade, "special", domain=domain)))
                change = suivi.plan(self.db, 946, flash(other, "special", domain=domain))
                self.assertIsNotNone(change)
                self.assertEqual((change["previous"], change["grade"]), (old, other))


class Forum:
    """Faux forum avec relecture des réponses enregistrées, même après un timeout."""
    tech_profile = "/u97"

    def __init__(self):
        self.fid = 16
        self.guide = "pn-rangs-guide"
        self.replies = []
        self.lose_reply = False
        self.writes = 0

    @staticmethod
    def post(pid, profile, name, body):
        return (f'<div class="post" id="p{pid}"><div class="postprofile-name">'
                f'<a href="{profile}">{name}</a></div>'
                f'<ul class="profile-icons"><li><a href="/post?p={pid}&mode=editpost"></a></li></ul>'
                f'<div class="postbody"><div class="content">{body}</div></div></div>')

    def page(self, url):
        target = urlsplit(url)
        if target.path == REGISTER:
            body = (f'<link rel="canonical" href="{REGISTER}"><div id="main-content">'
                    f'<div class="sub-header-path"><a href="/f{self.fid}-supervision">Supervision</a></div>'
                    + self.post(4133, "/u1", "Direction", f'<div id="{self.guide}"></div>')
                    + "".join(self.replies) + "</div>")
        elif target.path == "/post":
            query = parse_qs(target.query)
            assert query["t"] == ["908"] and query["mode"] == ["reply"]
            body = ('<form action="/post" method="post" name="post"><input name="mode" value="reply">'
                    '<input name="t" value="908"><textarea name="message"></textarea>'
                    '<input type="submit" name="post" value="Envoyer"></form>')
        else:
            raise AssertionError(f"Lecture inattendue de {target.path}")
        return BeautifulSoup(body, "html.parser")

    def send(self, form, submit, changes, remove=()):
        assert form.select_one('[name=t][value="908"]') and form.select_one('[name=mode][value=reply]')
        assert submit == "post"
        self.writes += 1
        self.replies.append(self.post(4200+self.writes, self.tech_profile, "Admin", changes["message"]))
        if self.lose_reply:
            self.lose_reply = False
            raise TimeoutError("Réponse de Forumactif perdue après enregistrement")


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.forum = Forum()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        suivi.schema(db)
        self.change = suivi.plan(db, 945, flash("Major", "up", "Brigadier-chef"))

    def publish(self):
        return suivi.publish(self.forum, 945, FLASH, self.change)

    def card(self):
        return suivi.card_html(945, FLASH, self.change, self.forum.tech_profile)

    def test_card_matches_forum_buttons(self):
        doc = BeautifulSoup(self.card(), "html.parser")
        card, = doc.select('div#pn-rang-t945.pn-rang-card[data-pn-bot="/u97"]')
        for term in ("Jo", "Brigadier-chef", "Major"):
            self.assertIn(term, card.get_text(" ", strip=True))
        self.assertTrue(any(urlsplit(a["href"]).path == FLASH for a in card.select("a[href]")))
        status, = card.select("span#pn-rang-t945-etat")
        self.assertEqual(status.get_text(strip=True), "0/2 · À traiter")
        for target in ("forum", "habbo"):
            check, = card.select(f"span.pn-rang-check#pn-rang-t945-{target}")
            self.assertEqual(check.get_text(strip=True), "À confirmer")

    def test_replay_does_not_replace_a_confirmation(self):
        self.publish()
        self.assertEqual(self.forum.writes, 1)
        confirmed = self.forum.replies[0].replace("À confirmer", "Confirmé par Jo le 23/12/2026 à 09:00", 1)
        self.forum.replies[0] = confirmed.replace("0/2 · À traiter", "1/2 · En cours")
        self.publish()
        self.assertEqual(self.forum.writes, 1)
        self.assertIn("Confirmé par Jo", self.forum.replies[0])

    def test_deduplicate_on_middle_page_after_more_replies(self):
        # Le dernier message visible et la première page ne suffisent pas en reprise.
        page = self.forum.page
        marker = self.forum.post(4160, "/u97", "Admin", self.card())
        middle = REGISTER.replace("908-", "908p15-")
        last = REGISTER.replace("908-", "908p30-")

        def paged(url):
            if url == REGISTER:
                root = page(url)
                root.append(BeautifulSoup(f'<div class="pagination"><a href="{last}">3</a></div>', "html.parser"))
                return root
            if url not in (middle, last):
                return page(url)
            return BeautifulSoup(f'<link rel="canonical" href="{url}"><div class="sub-header-path">'
                                 '<a href="/f16-supervision">Supervision</a></div>'
                                 f'<div class="pagination"><a href="{REGISTER}">1</a><a href="{middle}">2</a></div>'
                                 + (marker if url == middle else ""), "html.parser")

        self.forum.page = paged
        self.publish()
        self.assertEqual(self.forum.writes, 0)

    def test_lost_ack_does_not_duplicate_a_card(self):
        self.forum.lose_reply = True
        try:
            self.publish()
        except TimeoutError:
            pass
        self.assertEqual(self.forum.writes, 1)
        self.publish()
        self.assertEqual(self.forum.writes, 1)
        self.assertEqual(len(self.forum.replies), 1)

    def test_copied_cards_are_not_bot_receipts(self):
        card = self.card()
        self.forum.replies.append(self.forum.post(4160, "/u18", "Lecteur", card))
        self.forum.replies.append(self.forum.post(4161, "/u97", "Admin", "<blockquote>"+card+"</blockquote>"))
        self.publish()
        self.assertEqual(self.forum.writes, 1)

    def test_no_write_to_an_unverified_register(self):
        for attribute, bad in [("fid", 8), ("guide", "remplace")]:
            with self.subTest(attribute=attribute):
                self.forum = Forum()
                setattr(self.forum, attribute, bad)
                with self.assertRaises((ValueError, RuntimeError)):
                    self.publish()
                self.assertEqual(self.forum.writes, 0)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        import demissions_manuelles as departures
        self.f = f = Forum()
        f.store = sqlite3.connect(":memory:")
        self.addCleanup(f.store.close)
        f.group_users = lambda: {"direction": {"/u1"}, "supervision": {"/u2"}}
        f.edit_roster = lambda: (None, '<div data-pn-roster="%7B%22members%22%3A%5B%5D%7D"></div>')
        self.actor = "/u2"
        self.result = "Brigadier-chef → Major"
        page = f.page

        def custom(path):
            if path == departures.FORUM:
                body = ('<dd class="dterm"><a class="topictitle" href="/t895-ancien">Ancien</a></dd>'
                        f'<dd class="dterm"><a class="topictitle" href="{FLASH}">Jo passe Major (0)</a>'
                        '<span class="topic-description">Changement de grade !</span></dd>')
            elif path == FLASH:
                title = "Jo passe Major (0)"
                body = (f'<div class="sub-header-path"><a href="{departures.FORUM}">Évolution</a></div>'
                        f'<h1 class="page-title">{title}</h1>'
                        + f.post(4201, self.actor, "Staff", '<div>POLICE NATIONALE · FLASH GRADE</div>'
                                 f'<b>{title}</b><div>Résultat</div><div>{self.result}</div>'))
            elif path.startswith("/t482-"):
                body = ('<div class="postbody"><div class="content"><div class="pnd-name"><strong>Superviseur</strong>'
                        '<div class="pnd-who"><a href="/u2">Staff</a></div></div></div></div>')
            else:
                return page(path)
            return BeautifulSoup(f'<link rel="canonical" href="{path}"><main id="main-content">{body}</main>', "html.parser")
        f.page = custom
        self.scan = lambda: departures.cycle(f)

    def test_from_discovery_to_persistent_receipt(self):
        self.scan()
        suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 1)
        self.assertEqual(self.f.store.execute("SELECT tid,etat FROM suivi_rangs").fetchall(), [(945, "publié")])
        self.f.next_depart_scan = self.f.rangs_due = 0
        self.scan()
        suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 1)

    def test_lost_response_then_retry_with_frozen_change(self):
        self.scan()
        self.f.lose_reply = True
        with self.assertLogs("pn.rangs", "WARNING"):
            suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 1)
        self.f.rangs_due = 0
        self.f.store.execute("UPDATE suivi_rangs SET retry=0")
        suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 1)
        self.assertEqual(self.f.store.execute("SELECT etat FROM suivi_rangs").fetchone()[0], "publié")

    def test_ignore_untrusted(self):
        self.actor = "/u3"
        self.scan()
        with self.assertLogs("pn.rangs", "WARNING"):
            suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 0)

    def test_ignore_internal(self):
        self.result = "Lieutenant → Major"
        self.scan()
        suivi.cycle(self.f)
        self.assertEqual(self.f.writes, 0)


if __name__ == "__main__":
    unittest.main()
