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

OID="45ee25ec-8016-44f9-8a4c-9e80d82a7ea3"
PATH="/t888-achat"
GROUPS={"direction":{"/u6"},"supervision":{"/u7"}}


class Fixture(MembersForum):
    def __init__(self,item,amount):
        super().__init__()
        self.item,self.amount=item,amount
        self.accounts={"/u21":(50,[]),"/u22":(150,[])}
        self.roster={"members":[dict(profileUrl="/u21",pseudo="Essai",pc=3),dict(profileUrl="/u22",pseudo="Autre",pc=8)]}
        self.markers=set()
        self.tech_profile="/u9"
        self.ready_checked=True
        self.responses=[]
        self.archived=[]
        self.store=sqlite3.connect(":memory:")
        self.fail_point=False
    def topics(self): return {888:PATH}
    def group_users(self): return GROUPS
    def page(self,unused):
        def post(actor,text):
            return f'<div class="post"><div class="postprofile-name"><a href="{actor}">Pseudo</a></div><div class="topic-date">Ven 11 Déc 2026 - 14:17</div><div class="postbody"><div class="content">{text}</div></div></div>'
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
                    self.assertEqual(len(f.accounts["/u21"][1]),1)
                    if allowed:
                        self.assertEqual(f.archived[0]["balanceBefore"],50)
                        self.assertEqual(f.archived[0]["balanceAfter"],expected)
    def test_idempotent_after_debit(self):
        f=self.fixture("pe",25)
        f.responses.append(("/u7",None));f.fail_point=True
        with self.assertRaises(RuntimeError): f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        f.cycle();f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(f.roster["members"][0]["pc"],4)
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
