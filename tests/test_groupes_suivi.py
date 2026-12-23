"""Vérification hors ligne des droits et des transitions de groupe déduites d'un Flash."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
import groupes_identite
import groupes_admin
from groupes_suivi import apply_groups, desired, management


SUPERVISOR, DIRECTOR, MEMBER = "/u41", "/u42", "/u43"
EDITABLE = {*range(3, 8), *range(13, 23)}


def flash(grade="Major", previous="Brigadier-chef", kind="up", pole="Formation", domain="PN"):
    return dict(pseudo="PseudoHabbo", grade=grade, previous=previous, pole=pole, kind=kind, domain=domain)


class RoutingTests(unittest.TestCase):
    def test_routing(self):
        for change in (flash(), flash("Brigadière", "", "entry"), flash("Civil", "Major", "exit")):
            self.assertEqual(management(change), "pn")
        for change in (flash("Superviseuse", "Commissaire", "nomination"),
                       flash("Commissaire adjoint", "Superviseur", "down"), flash("Civil", "Superviseuse", "exit")):
            self.assertEqual(management(change), "supervision")
        for change in (flash("Directeur technique", "Commissaire"), flash("Major", "Directrice"),
                       flash("Grade inconnu"), flash("Major", domain="Autre"), flash("Lieutenant", "Major"),
                       flash("Palier III", "Palier II", "special", "Animation", "Animation"),
                       flash("Palier VII", "Palier VI", "special", "IGPN", "IGPN")):
            self.assertEqual(management(change), "manuel")

    def test_ranks_are_cumulative_but_technical_groups_exclusive(self):
        rows = [
            ("Brigadier", {3}, 14, 15, None),
            ("Brigadière-cheffe", {3}, 14, 15, None),
            ("Major", {3, 4}, 16, 17, None),
            ("Lieutenante", {3, 4}, 16, 17, None),
            ("Capitaine", {3, 4, 5}, 18, 19, 20),
            ("Commandante", {3, 4, 5}, 18, 19, 20),
            ("Commissaire adjointe", {3, 4, 5, 6}, 21, 22, 13),
            ("Commissaire", {3, 4, 5, 6}, 21, 22, 13),
        ]
        for grade, ranks, formation, operation, inspection in rows:
            for pole, group in [("Formation", formation), ("Opération", operation), ("Inspection", inspection)]:
                change = flash(grade, "Gardien de la paix", "entry", pole)
                with self.subTest(grade=grade, pole=pole):
                    if group is None:
                        with self.assertRaises(ValueError):
                            desired(change, pole)
                    else:
                        self.assertEqual(desired(change, pole), ranks | {group})

    def test_no_technical_group_for_supervision_or_departure(self):
        promotion = flash("Superviseuse", "Commissaire", "nomination")
        self.assertEqual(desired(promotion, "Formation"), {3, 4, 5, 6, 7})
        self.assertEqual(desired(flash("Civil", "Major", "exit", ""), ""), set())

    def test_unsupported_destinations_are_never_group_ids(self):
        for grade, pole in [("Major", ""), ("Major", "IGPN"), ("Major", "Animation"),
                            ("Major", "14"), ("Directeur", "Formation"), ("Inconnu", "Opération")]:
            with self.subTest(grade=grade, pole=pole), self.assertRaises(ValueError):
                desired(flash(grade, pole=pole), pole)


class Forum:
    tech_profile = "/u97"

    def __init__(self):
        self.groups = {gid: {} for gid in range(1, 31)}
        self.groups[7][SUPERVISOR] = "Sup"
        self.groups[8][DIRECTOR] = "Dir"
        self.groups[1][self.tech_profile] = "Admin"
        self.writes = []
        self.interrupt = False

    def seed(self, *groups):
        for gid in groups:
            self.groups[gid][MEMBER] = "NomForum"

    def memberships(self):
        return {gid for gid, users in self.groups.items() if MEMBER in users}

    def read(self, gid):
        return self.groups[gid].copy()

    def ensure(self, gid, profile, username, want):
        if gid not in EDITABLE or (profile, username) != (MEMBER, "NomForum"):
            raise AssertionError("Mauvais groupe ou compte ciblé")
        if (profile in self.groups[gid]) == want:
            return False
        self.writes.append((gid, want))
        if want:
            self.groups[gid][profile] = username
        else:
            del self.groups[gid][profile]
        if self.interrupt:
            self.interrupt = False
            raise RuntimeError("Réponse perdue après une première modification")
        return True


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.forum = Forum()
        self.enterContext(patch.object(groupes_admin, "read", Forum.read))
        self.enterContext(patch.object(groupes_admin, "ensure", Forum.ensure))
        self.resolve = self.enterContext(patch.object(groupes_identite, "resolve"))
        self.resolve.return_value = (MEMBER, "NomForum", "Formation")

    def apply(self, change, actor=SUPERVISOR, profile=MEMBER):
        return apply_groups(self.forum, change, profile, actor)

    def rejected(self, change, actor=SUPERVISOR, profile=MEMBER):
        with self.assertRaises((ValueError, RuntimeError)):
            self.apply(change, actor, profile)
        self.assertEqual(self.forum.writes, [])

    def test_promotion_uses_verified_identity_and_keeps_other_memberships(self):
        protected = {10, 23, 24, 25, 26, 27}
        self.forum.seed(3, 14, *protected)
        change = flash(pole="")
        name, description = self.apply(change)
        self.assertEqual(name, "Sup")
        self.assertTrue(description)
        self.assertEqual(self.forum.memberships(), {3, 4, 16} | protected)
        self.assertCountEqual(self.forum.writes, [(4, True), (16, True), (14, False)])
        self.assertEqual(self.forum.groups[7], {SUPERVISOR: "Sup"})

    def test_demotion_and_departure(self):
        self.forum.seed(3, 4, 5, 6, 13, 24)
        self.resolve.return_value = (MEMBER, "NomForum", "Opération")
        self.apply(flash("Commandant", "Commissaire adjoint", "down", "Opération"), DIRECTOR)
        self.assertEqual(self.forum.memberships(), {3, 4, 5, 19, 24})
        self.apply(flash("Civil", "Commandant", "exit", "Opération"))
        self.assertEqual(self.forum.memberships(), {24})

    def test_only_director_can_add_or_remove_supervision(self):
        self.forum.seed(3, 4, 5, 6, 21)
        promotion = flash("Superviseuse", "Commissaire", "nomination")
        self.rejected(promotion)
        name, _ = self.apply(promotion, DIRECTOR)
        self.assertEqual(name, "Dir")
        self.assertEqual(self.forum.memberships(), {3, 4, 5, 6, 7})
        self.forum.writes.clear()
        exit_flash = flash("Civil", "Superviseuse", "exit")
        self.rejected(exit_flash)
        self.apply(exit_flash, DIRECTOR)
        self.assertEqual(self.forum.memberships(), set())

    def test_old_flash_cannot_remove_supervision_by_ordinary_operator(self):
        self.forum.seed(3, 4, 5, 6, 7)
        self.rejected(flash())

    def test_unauthorized_actor_and_protected_profiles(self):
        self.forum.seed(3, 14)
        self.rejected(flash(), "/u99")
        self.rejected(flash(), self.forum.tech_profile)
        self.rejected(flash(), DIRECTOR, "/u44")
        for protected in (1, 8):
            with self.subTest(group=protected):
                self.forum.seed(protected)
                self.rejected(flash(), DIRECTOR)
                self.forum.groups[protected].pop(MEMBER)

    def test_self_founder_and_bot_are_protected(self):
        for uid, actor in [(DIRECTOR, DIRECTOR), ("/u1", DIRECTOR), (self.forum.tech_profile, DIRECTOR)]:
            with self.subTest(uid=uid):
                self.resolve.return_value = (uid, "NomForum", "Formation")
                self.rejected(flash(), actor, uid)

    def test_no_writes_when_identity_check_fails(self):
        self.forum.seed(3, 14)
        for error in (ValueError("Profil non confirmé"), RuntimeError("Liste indisponible")):
            self.resolve.side_effect = error
            self.rejected(flash(), DIRECTOR)

    def test_identity_change_during_preflight_prevents_all_writes(self):
        self.forum.seed(3, 14)
        self.resolve.side_effect = [(MEMBER, "NomForum", "Formation"), (MEMBER, "NomForum", "Opération")]
        self.rejected(flash(), DIRECTOR)
        self.assertEqual(self.resolve.call_count, 2)

    def test_actor_losing_access_before_first_write_is_rejected(self):
        self.forum.seed(3, 14)
        def verify(forum, change, profile):
            forum.groups[7].pop(SUPERVISOR, None)
            return MEMBER, "NomForum", "Formation"
        self.resolve.side_effect = verify
        self.rejected(flash())

    def test_no_unsupported_automation(self):
        for change in (flash("Directrice"), flash("Major", "Directeur adjoint"),
                       flash("Palier III", "Palier II", "special", "Animation", "Animation"),
                       flash("Palier III", "Palier II", "special", "IGPN", "IGPN")):
            with self.subTest(change=change):
                self.rejected(change, DIRECTOR)
        self.resolve.return_value = (MEMBER, "NomForum", "Inspection")
        self.rejected(flash("Major", pole="Inspection"), DIRECTOR)

    def test_retry_reconciles_then_replay_is_a_noop(self):
        self.forum.seed(3, 14)
        self.forum.interrupt = True
        with self.assertRaises(RuntimeError):
            self.apply(flash())
        self.assertEqual(len(self.forum.writes), 1)
        self.apply(flash())
        self.apply(flash())
        self.assertEqual(self.forum.memberships(), {3, 4, 16})
        self.assertCountEqual(self.forum.writes, [(4, True), (16, True), (14, False)])
