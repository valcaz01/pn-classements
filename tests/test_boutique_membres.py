import copy
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from html import escape
from urllib.parse import urlsplit, parse_qs
from datetime import date, datetime
from unittest.mock import Mock
from tempfile import TemporaryDirectory
from bs4 import BeautifulSoup

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
from boutique_membres import FOUNDER_REGISTER, MembersForum, PARIS, order_info, point_for, unavailable
from boutique_flash import FORUM as FLASH_FORUM, MOTIF
from boutique_forum import Boutique, OrderRetry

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
        self.is_archive=False
        self.private_copy=""
        self.seed_owner=None
        self.seed_enabled=True
        self.card=""
        self.flashes=[]
        self.lose_flash_response=False
    def topics(self): return {888:PATH}
    def group_users(self): return GROUPS
    def page(self,path):
        def post(actor,text,pid):
            return f'<div class="post" id="p{pid}"><div class="postprofile-name"><a href="{actor}">Pseudo<i>settings</i></a></div><div class="topic-date">Ven 11 Déc 2026 - 14:17</div><div class="postbody"><div class="content">{text}</div></div><ul class="profile-icons"><a href="/post?p={pid}&amp;mode=editpost"></a></ul></div>'
        url=urlsplit(path)
        q=parse_qs(url.query)
        def soup(html): return BeautifulSoup(html,"html.parser")
        if url.path=="/viewtopic" and q["p"]==["42"]:
            return self.page("/t900-flash" if self.flashes else PATH)
        if url.path=="/post" and q.get("mode")==["reply"]:
            return soup('<form name="post" method="post" action="/post"><input name="t" value="888"><input name="mode" value="reply"></form>')
        if url.path=="/post" and q.get("mode")==["editpost"]:
            assert q["p"] in (["42"],["89"])
            data=self.flashes[0] if self.flashes else {"subject":"Re: Achat","description":""}
            raw=self.private_copy or f'<div id="pn-recu-signe-{OID}"></div>'
            return soup('<form name="post" action="/post"><input name="p" value="'+q["p"][0]+'"><input name="mode" value="editpost"><textarea name="message">'+escape(raw)+'</textarea><input name="subject" value="'+escape(data["subject"])+'"><input name="description" value="'+escape(data["description"])+'"></form>')
        if url.path=="/modcp":
            return soup('<form method="post" action="/modcp"><input name="t" value="888"><input name="f" value="73"><input name="mode" value="split"><select name="new_forum_id"><option value="f8">Évolution</option></select><input name="post_id_list[]" type="checkbox" value="42"><input name="split_type_all" type="submit"></form>')
        if path=="/t900-flash":
            f=self.flashes[0]
            return soup('<link rel="canonical" href="/t900-flash"><div class="sub-header-path"><a href="'+FLASH_FORUM+'">Évolution</a></div><main id="main-content">'+post(f["author"],f["message"],42)+'</main>')
        assert path==PATH,path
        card=f'<div class="pn-depot-carte pn-v2-{self.item}-{self.amount}" id="pn-depot-{OID}"></div>'
        replies=""
        for i,(actor,reason) in enumerate(self.responses):
            if self.flashes and i==0: continue
            action="cancel" if reason else "done"
            detail=f'<span class="pn-review-reason">{reason}</span>' if reason else ""
            content=self.card if i==0 and self.card else f'<div id="pn-review-{action}-{OID}">{detail}</div><span class="pn-decision-{self.item}-{self.amount}"></span>'
            replies+=post(actor,content,42+i)
        if self.item=="pe" and self.responses and self.seed_enabled:
            owner=self.seed_owner or self.responses[0][0]
            replies=post(owner,self.private_copy or f'<div id="pn-recu-signe-{OID}"></div>',89)+replies
        if self.is_archive: card=card.replace('></div>',f'><span class="pn-depot-done"></span></div>')
        fid=73 if self.is_archive else 72
        return soup(f'<link rel="canonical" href="{PATH}"><div class="sub-header-path"><a href="/f{fid}-boutique">Boutique</a></div><main id="main-content">'+post("/u21",card,22)+replies+'</main><a href="/modcp?mode=split&amp;t=888"></a>')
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
    def archive(self,row):
        self.is_archive=True
        if row["item"]=="pe" and row["state"]=="done":
            self.finish_reply(self.page(PATH),row)
        self.archived.append(row)
        return self.page(PATH)
    def auto_refuse(self,doc,row,reason): self.responses.append((self.tech_profile,reason))
    def send(self,form,submit,changes,remove=()):
        mode=form.select_one('[name=mode]')["value"]
        if mode=="reply":
            raise AssertionError("Le bot ne doit pas créer de réponse au nom d’Admin")
        elif mode=="editpost":
            if form.select_one('[name=p]')["value"]=="89":
                self.private_copy=changes["message"]
            else:
                self.card=changes["message"]
                if self.flashes: self.flashes[0].update(changes)
        elif mode=="split":
            assert submit=="split_type_all" and changes["post_id_list[]"]=="42" and changes["new_forum_id"]=="f8"
            assert not self.flashes and self.private_copy and "Ancien solde" not in self.card
            self.flashes.append(dict(subject=changes["subject"],message=self.card,author=self.responses[0][0],description=""))
            if self.lose_flash_response:
                self.lose_flash_response=False
                raise TimeoutError("Réponse perdue après division")
        else: raise AssertionError(mode)
        return BeautifulSoup("","html.parser")


class MemberTests(unittest.TestCase):
    def test_purchase_uses_the_same_inclusive_limits_as_notations(self):
        steps=[("Brigadier",10,"Brigadier-chef"),("Brigadier-chef",10,"Major"),
               ("Major",20,"Lieutenant"),("Lieutenant",30,"Capitaine"),("Capitaine",40,"Commandant"),
               ("Commandant",50,"Commissaire adjoint"),("Commissaire adjoint",60,"Commissaire")]
        for rank,limit,next_rank in steps:
            for before,expected,points in [(limit-1,rank,limit),(limit,next_rank,0),(limit-.5,next_rank,0),(limit-2.75,rank,limit-1.5)]:
                with self.subTest(rank=rank,pc=before):
                    member=dict(profileUrl="/u21",pseudo="Essai",rank=rank,pc=before,pole="Formation",since="2024-01-15")
                    point_for("/u21",on_date=date(2026,12,12))({"members":[member]})
                    self.assertEqual((member["rank"],member["pc"],member["pole"],member["since"]),
                                     (expected,points,"Formation","2024-01-15" if expected==rank else "2026-12-12"))
        member=dict(profileUrl="/u21",pseudo="Essai",rank="Commissaire",pc=100)
        point_for("/u21")({"members":[member]})
        self.assertEqual((member["rank"],member["pc"]),("Commissaire",101))

    def test_purchase_promotion_retries_without_a_second_debit_or_flash(self):
        f=self.fixture("pe",25)
        member=f.roster["members"][0]
        member.update(rank="Brigadier",pc=10,pole="Formation",since="2026-11-30")
        f.responses.append(("/u7",None))
        f.sync_promotion_profile=Mock(side_effect=[TimeoutError(),None])
        with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
        f.cycle();f.cycle()
        day=datetime.fromtimestamp(f.archived[0]["reviewedAt"]/1000,PARIS).date().isoformat()
        self.assertEqual((member["rank"],member["pc"],member["since"]),("Brigadier-chef",0,day))
        self.assertEqual((f.accounts["/u21"][0],len(f.markers),len(f.flashes)),(25,1,1))
        post=f.flashes[0]
        self.assertEqual((post["subject"],post["author"]),("Essai passe Brigadier-chef (0)","/u7"))
        self.assertIn("Changement de grade !",post["message"])
        self.assertIn("Brigadier → Brigadier-chef",post["message"])
        self.assertIn(">+1 PE<",post["message"])
        f.sync_promotion_profile.assert_called_with("/u21","Brigadier","Brigadier-chef")
        # Une ancienne ligne hors barème dont le flash a déjà été corrigé est réconciliée en lecture.
        with f.store:
            f.store.execute("UPDATE pe_flashes SET previous_grade=NULL,grade='Brigadier',points=11")
        self.assertEqual(f.reconcile_corrected_flashes(),1)
        self.assertEqual(f.reconcile_corrected_flashes(),0)
        self.assertEqual(f.store.execute("SELECT previous_grade,grade,points FROM pe_flashes").fetchone(),("Brigadier","Brigadier-chef",0))
        self.assertEqual((f.accounts["/u21"][0],len(f.flashes)),(25,1))

    def test_promotion_updates_only_matching_profile_fields(self):
        for special,female in ((False,False),(True,False),(False,True)):
            f=self.fixture("pe",25)
            member=f.roster["members"][0]
            member["rank"]="Brigadier-chef"
            source="Directeur" if special else "Brigadier"
            original_label="Brigadière" if female else "Brigadier"
            doc=BeautifulSoup(f'<form><select name="user_rank"><option selected value="3">{source}</option>'
                f'<option value="4">Brigadier-chef</option></select><input name="profile_field_13_1" value="[PN] {original_label} [Forma]"></form>',"html.parser")
            f.native_banking=Mock(return_value=(doc.form,25,[],""))
            def save(form,button,changes):
                expected={"profile_field_13_1":"[PN] Brigadière-cheffe [Forma]" if female else "[PN] Brigadier-chef [Forma]"}
                if not special: expected["user_rank"]="4"
                self.assertEqual(changes,expected)
                form.input["value"]=changes["profile_field_13_1"]
                if not special:
                    del form.option["selected"]
                    form.select_one('option[value="4"]')["selected"]=""
            f.send=Mock(side_effect=save)
            f.sync_promotion_profile("/u21","Brigadier","Brigadier-chef")
            f.sync_promotion_profile("/u21","Brigadier","Brigadier-chef")
            self.assertEqual(f.send.call_count,1)

    def test_watch_processes_a_new_reply_on_the_next_pass(self):
        f=self.fixture("pe",25)
        f.last_post_ids={888:"3001"}
        f.process_topic=Mock(wraps=f.process_topic)
        f.cycle();f.cycle()
        self.assertEqual(f.process_topic.call_count,1)
        f.responses.append(("/u7",None))
        f.last_post_ids[888]="3002"
        f.cycle()
        self.assertEqual(f.process_topic.call_count,2)
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(len(f.flashes),1)

    def test_partial_order_resumes_on_next_service_tick(self):
        with TemporaryDirectory() as directory:
            worker=Boutique(Path(directory))
            worker.secret.touch()
            worker.forum=Mock()
            worker.forum.cycle.side_effect=[OrderRetry(), None]
            worker.cycle()
            self.assertEqual(worker.retry_after,0)
            self.assertIn("reprise",worker.health.read_text(encoding="utf-8"))
            worker.cycle()
            self.assertEqual(worker.forum.cycle.call_count,2)
            self.assertEqual(worker.order_retries,0)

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
        self.assertIn("pn-debit-confirme-"+OID,f.private_copy)
        self.assertNotIn("pn-result-"+OID,f.private_copy)
        self.assertEqual(f.roster["members"][0]["pc"],3)
        self.assertEqual(f.flashes,[])
        f.cycle();f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(f.roster["members"][0]["pc"],4)
        self.assertEqual(len(f.flashes),1)
    def test_requires_two_separate_posts_by_same_reviewer_before_debit(self):
        f=self.fixture("pe",25)
        f.responses.append(("/u7",None))
        f.seed_enabled=False
        f.cycle()
        f.seed_enabled=True
        f.seed_owner="/u6"
        f.cycle()
        self.assertEqual(f.accounts["/u21"][0],50)
        self.assertEqual(f.markers,set())
        f.seed_owner="/u7"
        f.cycle();f.cycle()
        receipt=f.page(PATH).find(id="pn-result-"+OID).find_parent(class_="post")
        self.assertEqual(receipt.select_one(".postprofile-name a")["href"],"/u7")
        self.assertEqual(f.flashes[0]["author"],"/u7")
        self.assertEqual(f.accounts["/u21"][0],25)
    def test_confirmed_pe_flash_retry_after_lost_response(self):
        f=self.fixture("pe",25)
        f.cycle()
        self.assertEqual(f.flashes,[])
        f.responses.append(("/u7",None))
        f.lose_flash_response=True
        with self.assertLogs("pn.boutique", level="WARNING"), self.assertRaises(OrderRetry):
            f.cycle()
        f.topics=lambda: {}
        f.cycle();f.cycle()
        self.assertEqual(len(f.flashes),1)
        flash=f.flashes[0]
        self.assertEqual(flash["subject"],"Essai passe Major (4)")
        self.assertEqual(flash["topic_color"],"")
        self.assertEqual(flash["description"],"Achat d’un point d’évolution")
        self.assertEqual(flash["author"],"/u7")
        self.assertIn('href="/u7"',f.private_copy)
        self.assertIn('href="/viewtopic?p=42"',f.private_copy)
        self.assertIn('id="pn-flash-publie-'+OID+'"',flash["message"])
        self.assertIn("Ancien solde",f.private_copy)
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
