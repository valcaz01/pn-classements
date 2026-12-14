import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from urllib.parse import quote, unquote
from bs4 import BeautifulSoup

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
import demissions_manuelles as dm

PATH = "/t100-demo-retourne-civil"
TARGET = dict(id="stable1",pseudo="Demo",profil="/u42",rank="Major",since="2026-12-01")
MEMBER = dict(id="stable1",pseudo="Demo",profileUrl="/u42",rank="Major",since="2026-12-01",pc=4,pole="Opération")


class Fixture:
    def __init__(self):
        self.store = sqlite3.connect(":memory:")
        self.member = MEMBER.copy()
        self.message = self.roster()
        self.groups = {"supervision":{"/u2"},"direction":set()}
        self.marker = True
        self.writes = 0
        self.lose_response = False

    def roster(self):
        payload = dict(members=[self.member,dict(id="other",profileUrl="/u43")],notations=[{"week":"2026-12-07"}])
        return 'original <div data-pn-roster="'+quote(json.dumps(payload))+'"></div> reste'

    def page(self, path):
        if path==dm.FORUM:
            body = ('<dd class="dterm"><a class="topictitle" href="'+PATH+'">Demo retourne civil</a>'
                    '<span class="topic-description">'+dm.DESCRIPTION+'</span></dd>')
        else:
            assert path==PATH
            attr = 'data-pn-depart="'+quote(json.dumps(TARGET))+'"' if self.marker else ''
            body = ('<h1 class="page-title">Demo retourne civil</h1><div class="sub-header-path"><a href="'+dm.FORUM+'"></a></div>'
                    '<div class="post"><div class="postprofile-name"><a href="/u2">Staff<i class="group-icon">settings</i></a></div>'
                    '<div class="postbody"><div class="content"><div class="pn-retour-civil" '+attr+'>'
                    '<b>Demo retourne civil</b><b>Démission · Retour à la vie civile</b></div></div></div></div>')
        return BeautifulSoup('<link rel="canonical" href="'+path+'"><main id="main-content">'+body+'</main>',"html.parser")

    def group_users(self):
        return self.groups

    def edit_roster(self):
        return object(), self.message

    def send(self, form, button, changes, remove):
        self.writes += 1
        self.message = changes["message"]
        if self.lose_response:
            self.lose_response = False
            raise TimeoutError()


class DepartTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.store.close)

    def test_return_and_restart_after_lost_response(self):
        self.f.lose_response = True
        dm.cycle(self.f)
        self.assertIn('id="pn-depart-manuel-t100"',self.f.message)
        self.f.store.execute("UPDATE departs_manuels SET retry=0")
        self.f.store.commit()
        self.f.next_depart_scan=0
        dm.cycle(self.f)
        self.assertEqual(self.f.writes,1)
        self.assertEqual(self.f.store.execute("SELECT etat FROM departs_manuels").fetchone(),("traité",))
        roster=json.loads(unquote(re.search(r'data-pn-roster="([^"]+)',self.f.message)[1]))
        self.assertEqual([m["id"] for m in roster["members"]],["other"])
        self.assertEqual(roster["notations"],[{"week":"2026-12-07"}])
        self.assertEqual(roster["updatedBy"],"Staff")

    def test_copy_and_ordinary_post_cannot_change_roster(self):
        self.f.groups["supervision"].clear()
        self.assertEqual(dm.apply(self.f,100,PATH),"auteur non habilité")
        self.f.marker=False
        self.assertEqual(dm.apply(self.f,100,PATH),"sans instruction")
        self.assertEqual(self.f.writes,0)

    def test_rehired_or_changed_member(self):
        self.f.member["id"]="rehire"
        self.f.message=self.f.roster()
        self.assertEqual(dm.apply(self.f,100,PATH),"fiche changée")
        self.assertEqual(self.f.writes,0)

    def test_direction(self):
        self.f.groups={"supervision":set(),"direction":{"/u2"}}
        self.assertEqual(dm.apply(self.f,100,PATH),"traité")
