import copy
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from datetime import datetime
from unittest.mock import Mock
from bs4 import BeautifulSoup

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
from boutique_membres import FOUNDER_REGISTER, MembersForum, PARIS, order_info, unavailable
from boutique_flash import FORUM as FLASH_FORUM, MOTIF

OID="45ee25ec-8016-44f9-8a4c-9e80d82a7ea3"
PATH="/t888-achat"
GROUPS={"direction":{"/u6"},"supervision":{"/u7"}}


class Fixture(MembersForum):
    def __init__(self,item,amount):
        super().__init__()
        self.item,self.amount=item,amount
        self.accounts={"/u21":(50,[]),"/u22":(150,[])}
        self.roster={"members":[dict(profileUrl="/u21",pseudo="Essai",rank="Major",pc=3),dict(profileUrl="/u22",pseudo="Autre",rank="Lieutenant",pc=8)]}
        self.markers=set()
        self.tech_profile="/u9"
        self.ready_checked=True
        self.responses=[]
        self.archived=[]
        self.store=sqlite3.connect(":memory:")
        self.fail_point=False
        self.flashes=[]
        self.lose_flash_response=False
    def topics(self): return {888:PATH}
    def group_users(self): return GROUPS
    def page(self,path):
        def post(actor,text):
            return f'<div class="post"><div class="postprofile-name"><a href="{actor}">Pseudo<i>settings</i></a></div><div class="topic-date">Ven 11 Déc 2026 - 14:17</div><div class="postbody"><div class="content">{text}</div></div></div>'
        if path==FLASH_FORUM or path.startswith("/f8p"):
            href='<a href="/post?f=8&amp;mode=newtopic">Nouveau sujet</a>'
            links='<div class="pagination"><a href="/f8p50-evolution-des-grades">2</a></div>' if path==FLASH_FORUM else ''.join(
                f'<li class="row"><a class="topictitle" href="/t{900+i}-flash">{flash["subject"]}</a></li>' for i,flash in enumerate(self.flashes))
            return BeautifulSoup('<main id="main-content">'+href+links+'</main>',"html.parser")
        if path=="/post?f=8&mode=newtopic":
            return BeautifulSoup('<form name="post" method="post" action="/post"><input name="f" value="8"><input name="mode" value="newtopic"></form>',"html.parser")
        if path.endswith("-flash"):
            index=int(path.split("-")[0][2:])-900
            return BeautifulSoup('<div class="sub-header-path"><a href="/f8-evolution-des-grades">Évolution des gradés</a></div><main id="main-content">'+post(self.tech_profile,self.flashes[index]["message"])+'</main>',"html.parser")
        assert path==PATH, path
        card=f'<div class="pn-depot-carte pn-v2-{self.item}-{self.amount}" id="pn-depot-{OID}"></div>'
        replies=""
        for actor,reason in self.responses:
            action="cancel" if reason else "done"
            detail=f'<span class="pn-review-reason">{reason}</span>' if reason else ""
            replies+=post(actor,f'<div id="pn-review-{action}-{OID}">{detail}</div><span class="pn-decision-{self.item}-{self.amount}"></span>')
        return BeautifulSoup('<div class="sub-header-path"><a href="/f72-boutique">Boutique</a></div><main id="main-content">'+post("/u21",card)+replies+'</main>',"html.parser")
    def banking(self,buyer): return (None,*copy.deepcopy(self.accounts[buyer]),"")
    def save_bank(self,buyer,before,total,rows):
        assert self.accounts[buyer]==before
        self.accounts[buyer]=total,copy.deepcopy(rows)
    def check_member(self,credit): credit(copy.deepcopy(self.roster))
    def ensure_point(self,oid,credit):
        if self.fail_point:
            self.fail_point=False
            raise RuntimeError("Réponse retardée")
        if oid not in self.markers:
            credit(self.roster)
            self.markers.add(oid)
    def archive(self,row): self.archived.append(row)
    def auto_refuse(self,doc,row,reason): self.responses.append((self.tech_profile,reason))
    def send(self,form,submit,changes,remove):
        assert form.select_one('[name=f]')["value"]=="8" and submit=="post"
        self.flashes.append(changes)
        if self.lose_flash_response:
            self.lose_flash_response=False
            raise TimeoutError("Réponse perdue après publication")


class MemberTests(unittest.TestCase):
    def test_founder_native_register_is_not_credited_twice(self):
        svc=MembersForum()
        svc.tech_profile="/u97"
        doc=BeautifulSoup(f'<form><textarea name="{FOUNDER_REGISTER}"></textarea></form>',"html.parser")
        legacy=[dict(id="ancien-depot",kind="deposit",amount=100,state="pending")]
        svc.native_banking=Mock(side_effect=lambda path:(doc.form,50 if path=="/u1" else 0,legacy if path=="/u1" else [], ""))
        def persist(form,submit,changes):
            self.assertEqual(set(changes),{FOUNDER_REGISTER})
            doc.textarea.string=changes[FOUNDER_REGISTER]
        svc.send=Mock(side_effect=persist)
        svc.init_founder();svc.init_founder()
        self.assertEqual(svc.send.call_count,1)
        self.assertEqual(svc.banking("/u1")[1:3],(50,legacy))
        svc.save_bank("/u1",(50,legacy),25,legacy+[{"id":OID}])
        self.assertEqual(svc.banking("/u1")[1],25)
        self.assertEqual(json.loads(doc.textarea.get_text())["buyer"],"/u1")
        self.assertEqual(svc.native_banking("/u97")[1],0)

    def fixture(self,item,amount):
        forum=Fixture(item,amount)
        self.addCleanup(forum.store.close)
        return forum
    def test_role_matrix_and_no_double_entry(self):
        for actor in ("/u6","/u7","/u21"):
            for item,amount in (("deposit",50),("pe",25),("vip",50)):
                for reason in (None,"Test du motif"):
                    f=self.fixture(item,amount)
                    f.responses.append((actor,reason))
                    f.cycle();f.cycle()
                    allowed=actor=="/u6" or actor=="/u7" and item=="pe"
                    expected=50 if not allowed or reason else 50+(amount if item=="deposit" else -amount)
                    self.assertEqual(f.accounts["/u21"][0],expected)
                    self.assertEqual(f.accounts["/u22"],(150,[]))
                    self.assertEqual(f.roster["members"][0]["pc"],3+int(allowed and not reason and item=="pe"))
                    self.assertEqual(len(f.archived),int(allowed))
                    self.assertEqual(len(f.flashes),int(allowed and not reason and item=="pe"))
                    self.assertEqual(len(f.accounts["/u21"][1]),1)
                    if allowed:
                        self.assertEqual(f.archived[0]["balanceBefore"],50)
                        self.assertEqual(f.archived[0]["balanceAfter"],expected)
    def test_idempotent_after_debit(self):
        f=self.fixture("pe",25)
        f.responses.append(("/u7",None));f.fail_point=True
        with self.assertRaises(RuntimeError): f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(f.flashes,[])
        f.cycle();f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(f.roster["members"][0]["pc"],4)
        self.assertEqual(len(f.flashes),1)
    def test_confirmed_pe_flash_retry_after_lost_response(self):
        f=self.fixture("pe",25)
        f.cycle()
        self.assertEqual(f.flashes,[])
        f.responses.append(("/u7",None))
        f.lose_flash_response=True
        with self.assertLogs("pn.boutique", level="WARNING"):
            f.cycle()
        f.topics=lambda: {}
        f.cycle();f.cycle()
        self.assertEqual(len(f.flashes),1)
        flash=f.flashes[0]
        self.assertEqual(flash["subject"],"Essai passe Major (4)")
        self.assertEqual(flash["topic_color"],"")
        self.assertEqual(flash["description"],MOTIF)
        card=BeautifulSoup(flash["message"],"html.parser").find(id="pn-flash-achat-"+OID)
        self.assertIn(MOTIF,card.get_text())
        self.assertEqual(card.find("a",string="Voir le sujet de l’achat")["href"],PATH)
        self.assertEqual(card.find("a",string="Essai")["href"],"/u21")
        self.assertEqual([el.get_text(" ",strip=True) for el in card.select("b")],["Gradé","Résultat","Évolution des PE","Nouveau total"])
        self.assertIn("Évolution des PE +1 PE Nouveau total 4 PE",card.get_text(" ",strip=True))
        self.assertNotIn("crédit",card.get_text())
        self.assertEqual(f.store.execute("SELECT published FROM pe_flashes").fetchone(),("/t900-flash",))
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(f.roster["members"][0]["pc"],4)
    def test_flash_keeps_rank_and_points_at_time_of_purchase(self):
        f=self.fixture("pe",25)
        member=f.roster["members"][0]
        member.update(pc=9.5,pseudo="Test&Co")
        f.responses.append(("/u6",None))
        grant=f.ensure_point
        def disconnected(oid,credit):
            grant(oid,credit)
            raise TimeoutError("Confirmation de l’écriture perdue")
        f.ensure_point=disconnected
        with self.assertRaises(RuntimeError): f.cycle()
        self.assertEqual(f.flashes,[])
        member.update(pc=2,rank="Lieutenant")
        f.ensure_point=grant
        f.cycle();f.cycle()
        self.assertEqual(len(f.flashes),1)
        self.assertEqual(f.flashes[0]["subject"],"Test&Co passe Major (10,5)")
        self.assertIn("Test&amp;Co passe Major (10,5)",f.flashes[0]["message"])
        self.assertEqual(member["pc"],2)
    def test_previous_flash_queue_is_migrated(self):
        f=self.fixture("pe",25)
        f.store.execute("CREATE TABLE pe_flashes(oid TEXT PRIMARY KEY,purchase TEXT NOT NULL,pseudo TEXT NOT NULL,published TEXT)")
        f.responses.append(("/u6",None))
        f.cycle()
        self.assertEqual(f.flashes[0]["subject"],"Essai passe Major (4)")
    def test_funds_and_eligibility(self):
        for balance,has_grade in ((24,True),(50,False)):
            f=self.fixture("pe",25);f.accounts["/u21"]=(balance,[])
            if not has_grade: f.roster["members"].clear()
            f.responses.append(("/u7",None))
            f.cycle();f.cycle()
            self.assertEqual(f.accounts["/u21"][0],balance)
            self.assertEqual(f.archived[0]["state"],"cancel")
    def test_window_and_held(self):
        f=self.fixture("pe",25)
        row=order_info(f.page(PATH),PATH,datetime.now(PARIS))
        sun=int(datetime(2026,12,13,23,59,tzinfo=PARIS).timestamp()*1000)
        mon=int(datetime(2026,12,14,0,0,tzinfo=PARIS).timestamp()*1000)
        previous=dict(row,time=sun,id="other",state="done")
        self.assertTrue(unavailable(50,[previous],dict(row,time=sun)))
        self.assertFalse(unavailable(50,[previous],dict(row,time=mon)))
        self.assertTrue(unavailable(50,[dict(previous,item="vip",amount=50,state="pending")],row))
        pilot=dict(previous,purchaser="/u1",amount=30,time=sun)
        del pilot["item"]
        self.assertFalse(unavailable(50,[pilot],dict(row,purchaser="/u1",time=sun)))
    def test_amount_edit_and_invalid_amount(self):
        f=self.fixture("deposit",50);f.cycle();f.amount=100;f.responses.append(("/u6",None));f.cycle()
        self.assertEqual(f.accounts["/u21"][0],50)
        for item,amount in (("deposit",24),("deposit",1001),("vip",1),("pe",24)):
            f=self.fixture(item,amount);f.responses.append(("/u6",None));f.cycle()
            self.assertEqual(f.accounts["/u21"],(50,[]))
