"""Le contrôle d'accès au démarrage est en lecture seule sur les groupes."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
import boutique_membres as service


class Startup(unittest.TestCase):
    def run_checks(self, denied):
        forum = service.MembersForum()
        self.addCleanup(forum.http.close)
        forum.store = sqlite3.connect(":memory:")
        self.addCleanup(forum.store.close)
        forum.tech_profile = "/u97"
        forum.topics = lambda: {}
        forum.reconcile_corrected_flashes = lambda: 0
        marker_form, group_form = object(), object()
        writes = []
        def account(profile):
            return marker_form,0,[],writes[-1] if writes else "{}"
        def send(form,submit,changes):
            self.assertIs(form,marker_form)
            self.assertEqual(submit,"submit")
            self.assertEqual(list(changes),[service.MIRROR])
            writes.append(changes[service.MIRROR])
        forum.banking, forum.send = account, send
        def scan(f, gid):
            if denied and gid==7:
                raise ValueError("accès indisponible")
            return {"/u42":"Personne"}, group_form, None
        for mod, funcs in [(service.suivi_rangs, ("cycle","register","reply_form")),
                           (service.primes_podium, ("process_due","register","reply_form")),
                           (service.demissions_manuelles, ("cycle",)), (service.groupes_suivi, ("cycle",)),
                           (service.suggestions, ("cycle",))]:
            for func in funcs:
                self.enterContext(patch.object(mod,func))
        self.enterContext(patch.object(service.groupes_admin,"_scan",side_effect=scan))
        self.enterContext(patch.object(service.groupes_admin,"_button"))
        rows = [dict(grade="Major",profile="/u42",pseudo="Demo")]
        self.enterContext(patch.object(service.groupes_identite,"_roster",return_value=rows))
        self.enterContext(patch.object(service.groupes_identite,"_leadership",return_value=rows))
        self.enterContext(patch.object(service.groupes_identite,"_username",return_value="Demo"))
        forum.cycle()
        self.assertTrue(forum.ready_checked)
        self.assertEqual(len(writes),1)
        return json.loads(writes[0])["groupesForum"]

    def test_only_status_edited(self):
        self.assertEqual(self.run_checks(False)["7"],"ok")

    def test_denial_does_not_break_other_work(self):
        self.assertNotEqual(self.run_checks(True)["7"],"ok")
