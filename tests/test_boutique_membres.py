import copy
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from html import escape
from urllib.parse import urlsplit, parse_qs
from datetime import date, datetime
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from bs4 import BeautifulSoup

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
from boutique_membres import FOUNDER_REGISTER, MIRROR, MembersForum, PARIS, order_info, point_for, unavailable
from boutique_flash import FORUM as FLASH_FORUM, MOTIF
from boutique_forum import BANK, LEDGER, Boutique, MissingTopic, OrderRetry, SessionExpired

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
        self.request_edits=[]
        self.flash_pid=42
        self.flashes=[]
        self.lose_flash_response=False
    def request_body(self):
        if self.request_edits:
            return self.request_edits[-1]
        return f'<div id="pn-depot-{OID}" class="pn-depot-carte pn-v2-{self.item}-{self.amount}"></div>'
    def signature_owner(self):
        if self.item=="pe" and self.seed_enabled:
            return next((self.seed_owner or actor for actor,reason in self.responses if reason is None),None)
    def topics(self):
        self.reply_counts={888:len(self.responses)+int(bool(self.signature_owner()))}
        return {888:PATH}
    def group_users(self): return GROUPS
    def page(self,path):
        def post(actor,text,pid):
            return f'<div class="post" id="p{pid}"><div class="postprofile-name"><a href="{actor}">Pseudo<i>settings</i></a></div><div class="topic-date">Ven 11 Déc 2026 - 14:17</div><div class="postbody"><div class="content">{text}</div></div><ul class="profile-icons"><a href="/post?p={pid}&amp;mode=editpost"></a></ul></div>'
        url=urlsplit(path)
        q=parse_qs(url.query)
        def soup(html): return BeautifulSoup(html,"html.parser")
        if url.path=="/viewtopic" and q["p"]==[str(self.flash_pid)]:
            return self.page("/t900-flash" if self.flashes else PATH)
        if url.path=="/post" and q.get("mode")==["reply"]:
            return soup('<form name="post" method="post" action="/post"><input name="t" value="888"><input name="mode" value="reply"></form>')
        if url.path=="/post" and q.get("mode")==["editpost"]:
            assert q["p"] in (["22"],[str(self.flash_pid)],["89"])
            data=self.flashes[0] if self.flashes else {"subject":"Re: Achat","description":""}
            raw=self.private_copy or f'<div id="pn-recu-signe-{OID}"></div>'
            if q["p"]==["22"]:
                raw=self.request_body()
                data={"subject":"[Essai] Achat","description":"En attente"}
            green = ' selected="selected"' if data.get("topic_color")=="#006600" else ''
            return soup('<form name="post" action="/post"><input name="p" value="'+q["p"][0]+'"><input name="mode" value="editpost"><textarea name="message">'+escape(raw)+'</textarea><input name="subject" value="'+escape(data["subject"])+'"><input name="description" value="'+escape(data["description"])+'">'
                        f'<select name="topic_color"><option value="">Aucune</option><option value="#006600"{green}>Vert</option></select></form>')
        if url.path=="/modcp":
            return soup(f'<form method="post" action="/modcp"><input name="t" value="888"><input name="f" value="73"><input name="mode" value="split"><select name="new_forum_id"><option value="f8">Évolution</option></select><input name="post_id_list[]" type="checkbox" value="{self.flash_pid}"><input name="split_type_all" type="submit"></form>')
        if path=="/t900-flash":
            f=self.flashes[0]
            return soup('<link rel="canonical" href="/t900-flash"><div class="sub-header-path"><a href="'+FLASH_FORUM+'">Évolution</a></div><main id="main-content">'+post(f["author"],f["message"],self.flash_pid)+'</main>')
        assert path==PATH,path
        card=self.request_body()
        replies=""
        for i,(actor,reason) in enumerate(self.responses):
            if self.flashes and 42+i==self.flash_pid: continue
            action="cancel" if reason is not None else "done"
            detail=f'<span class="pn-review-reason">{reason}</span>' if reason else ""
            content=self.card if 42+i==self.flash_pid and self.card else f'<div id="pn-review-{action}-{OID}">{detail}</div><span class="pn-decision-{self.item}-{self.amount}"></span>'
            replies+=post(actor,content,42+i)
        if owner:=self.signature_owner():
            replies=post(owner,self.private_copy or f'<div id="pn-recu-signe-{OID}"></div>',89)+replies
        if self.is_archive: card=card.replace('></div>',f'><span class="pn-depot-done"></span></div>')
        fid=73 if self.is_archive else 72
        return soup(f'<link rel="canonical" href="{PATH}"><div class="sub-header-path"><a href="/f{fid}-boutique">Boutique</a></div><main id="main-content">'+post("/u21",card,22)+replies+'</main><a href="/modcp?mode=split&amp;t=888"></a>')
    def banking(self,buyer): return (None,*copy.deepcopy(self.accounts[buyer]),"")
    def save_bank(self,buyer,before,total,rows,*,deposit_id=None):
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
    def send(self,form,submit,changes,remove=()):
        mode=form.select_one('[name=mode]')["value"]
        if mode=="reply":
            raise AssertionError("Le bot ne doit pas créer de réponse au nom d’Admin")
        elif mode=="editpost":
            if form.select_one('[name=p]')["value"]=="22":
                assert submit=="post"
                self.request_edits.append(changes["message"])
            elif form.select_one('[name=p]')["value"]=="89":
                self.private_copy=changes["message"]
            else:
                self.card=changes["message"]
                if self.flashes: self.flashes[0].update(changes)
        elif mode=="split":
            assert submit=="split_type_all" and changes["post_id_list[]"]==str(self.flash_pid) and changes["new_forum_id"]=="f8"
            assert not self.flashes and self.private_copy and "Ancien solde" not in self.card
            self.flashes.append(dict(subject=changes["subject"],message=self.card,author=self.responses[self.flash_pid-42][0],description=""))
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
        self.assertEqual((post["description"],post["topic_color"]),("Changement de grade !","#006600"))
        self.assertIn(MOTIF,post["message"])
        self.assertIn(f'href="{PATH}"',post["message"])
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

    def test_promotion_to_major_retries_only_the_missing_flash_color(self):
        f=self.fixture("pe",25)
        member=f.roster["members"][0]
        member.update(rank="Brigadier-chef",pc=10,pole="Formation")
        f.responses.append(("/u7",None))
        f.sync_promotion_profile=Mock()
        send=f.send
        def drop_color(form,submit,changes,remove=()):
            if "topic_color" in changes:
                changes=dict(changes,topic_color="")
            return send(form,submit,changes,remove)
        with patch.object(f,"send",side_effect=drop_color), self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry):
            f.cycle()
        post=f.flashes[0]
        self.assertEqual((post["subject"],post["description"],post["topic_color"]),("Essai passe Major (0)","Changement de grade !",""))
        self.assertIsNone(f.store.execute("SELECT published FROM pe_flashes").fetchone()[0])
        body=post["message"]
        self.assertIn("Brigadier-chef → Major",body)
        self.assertIn(MOTIF,body)
        self.assertIn(f'href="{PATH}"',body)
        f.topics=lambda: {}
        with patch.object(f,"send",wraps=send) as retry:
            f.cycle();f.cycle()
            retry.assert_called_once()
        self.assertEqual((post["topic_color"],post["message"],post["author"]),("#006600",body,"/u7"))
        self.assertEqual(f.store.execute("SELECT published FROM pe_flashes").fetchone(),("/t900-flash",))
        self.assertEqual((member["rank"],member["pc"]),("Major",0))
        self.assertEqual((f.accounts["/u21"][0],len(f.markers),len(f.flashes)),(25,1,1))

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

    def test_isolated_failures_keep_session_and_expiry_reconnects(self):
        with TemporaryDirectory() as directory, patch("boutique_forum.time.monotonic",return_value=100):
            worker=Boutique(Path(directory))
            worker.secret.touch()
            client=worker.forum=Mock()
            client.cycle.side_effect=OrderRetry()
            for _ in range(4):
                worker.cycle()
                self.assertIs(worker.forum,client)
                self.assertEqual(worker.retry_after,0)
            client.cycle.side_effect=SessionExpired()
            with self.assertLogs("pn.boutique",level="WARNING"): worker.cycle()
            self.assertIsNone(worker.forum)
            self.assertEqual(worker.retry_after,102)

    def test_listing_uses_full_html_and_rejects_anonymous_view(self):
        f=MembersForum()
        f.bank_url="/admin/"
        response=Mock(is_redirect=False,status_code=200)
        f.http.request=Mock(return_value=response)
        response.content=b'<a id="logout"></a><main id="main-content"><a href="/t888-achat" class="topictitle">Test</a></main>'
        self.assertEqual(f.topics(),{888:PATH})
        response.content=b'<main id="main-content"></main>'
        with self.assertRaises(SessionExpired): f.topics()
        response.is_redirect=True
        response.headers={"Location":"/login"}
        with self.assertRaises(SessionExpired): f.page(PATH)

    def test_expired_admin_login_is_not_an_order_error(self):
        f=self.fixture("deposit",25)
        f.admin_links={"/u21":"/admin/"}
        f.page=Mock(return_value=BeautifulSoup('<form><input name="password"></form>',"html.parser"))
        with self.assertRaises(SessionExpired): f.native_banking("/u21")

    def test_missing_page_html_and_http_error_stop_retries(self):
        f=MembersForum()
        response=Mock(is_redirect=False,status_code=200)
        f.http.request=Mock(return_value=response)
        response.content=b"<main>Le sujet ou message que vous recherchez n'existe pas</main>"
        for status in (200,404,410):
            response.status_code=status
            with self.assertRaises(MissingTopic): f.order_topic(PATH)

    def test_secondary_topic_error_is_not_a_deleted_order(self):
        forum=MembersForum()
        forum.http.request=Mock(return_value=Mock(is_redirect=False,status_code=404))
        with self.assertRaises(RuntimeError) as failure:
            forum.page("/t13-effectifs")
        self.assertNotIsInstance(failure.exception,MissingTopic)

    def test_unconfirmed_legacy_deposit_migrates_without_new_credit(self):
        f=self.fixture("deposit",25)
        f.responses.append(("/u6",None))
        at=order_info(f.page(PATH),PATH,datetime.now(PARIS))["time"]
        with f.store:
            f.store.execute("CREATE TABLE member_orders(oid TEXT PRIMARY KEY,tid INTEGER UNIQUE,buyer TEXT,item TEXT,amount INTEGER,at INTEGER,reviewer TEXT,reason TEXT,receipt TEXT,finished INTEGER DEFAULT 0)")
            f.store.execute("INSERT INTO member_orders(oid,tid,buyer,item,amount,at,reviewer) VALUES(?,888,'/u21','deposit',25,?,'/u6')",(OID,at))
        f.save_bank=Mock()
        with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
        f.save_bank.assert_not_called()
        self.assertEqual(f.store.execute("SELECT credit_sent FROM member_orders").fetchone(),(1,))

    def test_cached_last_post_does_not_hide_deposit_decision(self):
        f=self.fixture("deposit",25)
        f.last_post_ids={888:"3001"}
        with patch("boutique_membres.time.monotonic",return_value=100) as clock:
            f.cycle()
            f.responses.append(("/u6",None))
            clock.return_value=100.1  # Le compteur suffit, même sans mise à jour du lien.
            f.cycle()
        self.assertEqual(f.accounts["/u21"][0],75)
        self.assertEqual(len(f.archived),1)

    def test_underscored_buyer_existing_decision_processed_once(self):
        for item, amount in (("deposit",25),("pe",25),("vip",50)):
            path=f"/t888-membre_test_-{item}-{amount}-credits-habbo"
            with self.subTest(item=item), patch(__name__+".PATH",path):
                f=self.fixture(item,amount)
                balance=4 if item=="deposit" else 50
                f.accounts["/u21"]=(balance,[])
                f.responses.append(("/u6",None))
                f.topics=MembersForum.topics.__get__(f)
                native=f.page
                def page(url):
                    if url!="/f72-boutique":
                        return native(url)
                    return BeautifulSoup(f'<main id="main-content"><dl><dd><a class="topictitle" href="{path}">Test</a></dd>'
                        f'<dd class="posts">{len(f.responses)+int(bool(f.signature_owner()))}</dd>'
                        f'<dd class="lastpost"><a href="{path}#42">Dernier message</a></dd></dl></main>',"html.parser")
                f.page=page
                self.assertEqual(f.topics(),{888:path})
                f.cycle()
                f.checked_posts={}
                f.cycle()
                total,rows=f.accounts["/u21"]
                self.assertEqual(total,balance+(amount if item=="deposit" else -amount))
                self.assertEqual((len(rows),len(f.archived)),(1,1))
                self.assertEqual((rows[0]["topic"],rows[0]["reviewedBy"],rows[0]["state"]),(path,"/u6","done"))
                self.assertEqual(len(f.flashes),int(item=="pe"))

    def test_native_list_does_not_reload_unchanged_pending_or_closed_topics(self):
        for suffix in ("?view=newest", "#3001"):
            with self.subTest(suffix=suffix), patch("boutique_membres.time.monotonic",return_value=100) as clock:
                f=self.fixture("deposit",25)
                f.topics=MembersForum.topics.__get__(f)
                f.order_topic=Mock(wraps=f.order_topic)
                native=f.page
                def page(url):
                    if url!="/f72-boutique":
                        return native(url)
                    return BeautifulSoup(f'<main id="main-content"><dl><dd><a class="topictitle" href="{PATH}">Test</a></dd>'
                        f'<dd class="posts">{len(f.responses)}<dfn>Réponses</dfn></dd>'
                        f'<dd class="views">{int(clock.return_value)}<dfn>Vues</dfn></dd>'
                        f'<dd class="lastpost"><a href="{PATH}{suffix}">Dernier message</a></dd></dl></main>',"html.parser")
                f.page=page
                for now in (100,102,105,161,3700):
                    clock.return_value=now
                    f.cycle()
                self.assertEqual(f.order_topic.call_count,1)
                f.responses.append(("/u6",None))
                f.cycle()
                self.assertEqual(f.accounts["/u21"][0],75)
                f.checked_posts={}
                clock.return_value+=180
                f.cycle()
                self.assertEqual(f.order_topic.call_count,2)

    def test_recheck_eligibility_without_reopening_purchase(self):
        f=self.fixture("pe",25)
        f.order_topic=Mock(wraps=f.order_topic)
        with patch("boutique_membres.time.monotonic",return_value=100) as clock:
            f.cycle()
            clock.return_value+=61
            f.cycle()
            self.assertEqual(f.order_topic.call_count,1)
            member=f.roster["members"].pop(0)
            clock.return_value+=61
            f.cycle()
            self.assertEqual(f.responses,[])
            self.assertEqual(f.archived,[])
            self.assertIn("pn-staff-roster-",f.request_body())
            checks=f.order_topic.call_count
            clock.return_value+=61
            f.cycle()
            self.assertEqual(f.order_topic.call_count,checks)
            self.assertEqual(len(f.request_edits),1)
            f.roster["members"].append(member)
            clock.return_value+=61
            f.cycle()
            self.assertNotIn("pn-staff-roster-",f.request_body())
            self.assertEqual(f.archived,[])
            self.assertEqual(f.accounts["/u21"][0],50)
            f.responses.append(("/u7",None))
            f.cycle()
            self.assertEqual(len(f.archived),1)
            self.assertEqual(f.archived[0]["state"],"done")
            self.assertEqual(f.accounts["/u21"][0],25)

    def test_reply_visible_on_listing_before_topic_is_read_again(self):
        f=self.fixture("deposit",25)
        f.cycle()
        f.reply_counts={888:1}
        f.topics=lambda: {888:PATH}
        with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
        self.assertEqual(f.accounts["/u21"][0],50)
        f.responses.append(("/u6",None))
        f.cycle()
        self.assertEqual(f.accounts["/u21"][0],75)

    def test_deposit_timeout_never_resends_uncertain_credit(self):
        for committed in (False,True):
            with self.subTest(committed=committed):
                f=self.fixture("deposit",25)
                f.cycle()
                f.responses.append(("/u6",None))
                f.save_bank=MembersForum.save_bank.__get__(f)
                mirror=""
                def persist(form,submit,changes):
                    nonlocal mirror
                    if committed:
                        f.accounts["/u21"]=(int(changes[BANK]),json.loads(changes[LEDGER]))
                        mirror=changes[MIRROR]
                    raise TimeoutError("Confirmation perdue")
                f.send=Mock(side_effect=persist)
                f.banking=lambda buyer:(None,*copy.deepcopy(f.accounts[buyer]),mirror)
                with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
                if committed:
                    f.cycle()
                    self.assertFalse(f.store.execute("SELECT * FROM order_retries").fetchall())
                else:
                    with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
                f.cycle()
                self.assertEqual(f.send.call_count,1)
                self.assertEqual(f.accounts["/u21"][0],75 if committed else 50)
                self.assertEqual(len(f.archived),int(committed))

    def test_deleted_topic_is_held_without_blocking_next_deposit(self):
        f=self.fixture("deposit",25)
        f.responses.append(("/u6",None))
        f.archive=Mock(side_effect=MissingTopic("Sujet supprimé"))
        with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
        self.assertEqual(f.accounts["/u21"][0],75)
        f.topics=lambda: {889:"/t889-achat"}
        read=f.page
        def second(path):
            self.assertEqual(path,"/t889-achat")
            return BeautifulSoup(str(read(PATH)).replace(OID,"33467291-8016-44f9-8a4c-9e80d82a7ea3")
                                 .replace("/u21","/u22").replace(PATH,path),"html.parser")
        f.page=second
        f.archive.side_effect=None
        f.cycle(); f.cycle()
        self.assertEqual(f.archive.call_count,2)
        self.assertEqual((f.accounts["/u21"][0],f.accounts["/u22"][0]),(75,175))
        self.assertEqual(f.store.execute("SELECT * FROM order_retries").fetchall(),[("888",1,None)])

    def test_recovery_stage_survives_backoff_and_clears_only_after_recovery(self):
        f=self.fixture("deposit",25)
        f.admin_links={"/u21":"profile"}
        marker={"depositWatch":2}
        f.native_banking=lambda buyer:(None,0,[],json.dumps(marker))
        def publish(form,submit,changes):
            self.assertEqual(set(changes),{MIRROR})
            state=json.loads(changes[MIRROR])
            marker.clear()
            marker.update(state)
        f.send=publish
        f.process_topic=Mock(side_effect=[TimeoutError(),TimeoutError(),None])
        with patch("boutique_membres.time.time",return_value=100) as clock:
            for _ in range(2):
                with self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry): f.cycle()
            f.cycle()
            self.assertEqual(f.process_topic.call_count,2)
            self.assertEqual(marker["pendingStage"]["reference"],"888")
            clock.return_value=105
            f.cycle()
            self.assertEqual(marker,{"depositWatch":2})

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
        for actor in ("/u6","/u7","/u21","/u9"):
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
                        self.assertEqual(f.archived[0]["reviewedBy"],actor)
                    self.assertEqual(f.request_edits,[])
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
        f.last_post_ids={888:"89"}  # nouvelle signature du bon auteur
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
    def test_pe_without_unique_grade_waits_for_a_personal_refusal(self):
        for actor in ("/u7","/u6"):
            for duplicate in (False,True):
                with self.subTest(actor=actor,duplicate=duplicate):
                    f=self.fixture("pe",25)
                    if duplicate:
                        f.roster["members"].append(copy.deepcopy(f.roster["members"][0]))
                    else:
                        f.roster["members"].clear()
                    f.cycle()
                    f.checked_posts={}
                    f.cycle()
                    self.assertIn("pn-staff-roster-",f.request_body())
                    self.assertEqual(len(f.request_edits),1)
                    self.assertEqual(f.responses,[])
                    self.assertEqual(f.archived,[])
                    self.assertEqual(f.accounts["/u21"][0],50)
                    self.assertEqual([(r["id"],r["state"],r["amount"]) for r in f.accounts["/u21"][1]],[(OID,"pending",25)])
                    # Même un ancien message technique, une réponse du client et
                    # un refus sans motif ne doivent pas décider de la demande.
                    f.responses.extend([(f.tech_profile,"Aucune fiche unique dans la liste des gradés pour cet acheteur."),
                                        ("/u21","Je refuse"),(actor,"")])
                    f.cycle()
                    self.assertEqual(f.archived,[])
                    f.responses.append((actor,"Achat réservé aux gradés."))
                    f.cycle();f.cycle()
                    self.assertEqual(len(f.archived),1)
                    receipt=f.archived[0]
                    self.assertEqual((receipt["state"],receipt["reviewedBy"],receipt["reason"]),
                                     ("cancel",actor,"Achat réservé aux gradés."))
                    self.assertEqual((receipt["balanceBefore"],receipt["balanceAfter"]),(50,50))
                    self.assertEqual(f.accounts["/u21"],(50,[receipt]))
                    self.assertFalse(f.markers or f.flashes)

    def test_no_second_hold_for_insufficient_funds_or_existing_purchase(self):
        for item,price in (("pe",25),("vip",50)):
            for previous in ("pending","done",None):
                with self.subTest(item=item,previous=previous):
                    f=self.fixture(item,price)
                    row=order_info(f.page(PATH),PATH,datetime.now(PARIS))
                    balance=150 if previous else price-1
                    prior=[dict(row,id="other",state=previous)] if previous else []
                    f.accounts["/u21"]=(balance,copy.deepcopy(prior))
                    with patch("boutique_membres.time.monotonic",return_value=100) as clock:
                        f.order_topic=Mock(wraps=f.order_topic)
                        f.cycle()
                        checks=f.order_topic.call_count
                        clock.return_value+=61
                        f.cycle()
                        self.assertEqual(f.order_topic.call_count,checks)
                    self.assertEqual(f.responses,[])
                    self.assertIn("pn-staff-order-",f.request_body())
                    self.assertEqual(f.accounts["/u21"],(balance,prior))
                    if item=="vip":
                        f.responses.append(("/u7","Refus d’un superviseur non habilité"))
                        f.cycle()
                    self.assertEqual(f.archived,[])
                    actor="/u6" if item=="vip" else "/u7"
                    f.responses.append((actor,"Demande non recevable"))
                    f.cycle();f.cycle()
                    self.assertEqual(len(f.archived),1)
                    receipt=f.archived[0]
                    self.assertEqual((receipt["state"],receipt["reviewedBy"]),("cancel",actor))
                    self.assertEqual(f.accounts["/u21"],(balance,prior+[receipt]))
                    self.assertFalse(f.markers or f.flashes)

    def test_rejected_approval_cannot_be_replayed_when_eligibility_returns(self):
        for has_grade in (True,False):
            with self.subTest(has_grade=has_grade):
                f=self.fixture("pe",25)
                buyer=f.roster["members"][0]
                if has_grade:
                    f.accounts["/u21"]=(24,[])
                else:
                    f.roster["members"].remove(buyer)
                f.responses.append(("/u7",None))
                f.cycle()
                self.assertEqual(f.accounts["/u21"][0],24 if has_grade else 50)
                self.assertEqual(f.archived,[])
                self.assertEqual(f.responses,[("/u7",None)])
                if not has_grade:
                    f.roster["members"].append(buyer)
                f.accounts["/u21"]=(50,f.accounts["/u21"][1])
                for _ in range(2):
                    f.checked_posts={}
                    f.cycle()
                    self.assertEqual(f.accounts["/u21"][0],50)
                    self.assertFalse(f.archived or f.markers or f.flashes)
                f.responses.append(("/u6","Refus après vérification"))
                f.cycle()
                self.assertEqual(f.archived[0]["reviewedBy"],"/u6")
                self.assertEqual(f.archived[0]["state"],"cancel")
                self.assertEqual(f.accounts["/u21"][0],50)
                self.assertEqual(buyer["pc"],3)

    def test_new_pe_approval_uses_only_the_new_decision_for_the_flash(self):
        f=self.fixture("pe",25)
        member=f.roster["members"].pop(0)
        f.responses.append(("/u7",None))  # accord 42 impossible, faute de fiche
        f.cycle()
        self.assertIn("pn-staff-roster-42",f.request_body())
        f.roster["members"].append(member)
        f.checked_posts={}
        f.cycle()
        self.assertIn("pn-staff-clear-42",f.request_body())
        self.assertFalse(f.archived or f.markers or f.flashes)
        self.assertEqual(f.accounts["/u21"][0],50)
        f.flash_pid=43
        f.responses.append(("/u7",None))  # nouvel accord du même superviseur
        f.cycle();f.cycle()
        self.assertEqual(f.accounts["/u21"][0],25)
        self.assertEqual(member["pc"],4)
        self.assertEqual(len(f.archived),1)
        self.assertEqual(len(f.flashes),1)
        self.assertEqual(f.flashes[0]["author"],"/u7")
        self.assertIn('href="/viewtopic?p=43"',f.private_copy)

    def test_refusal_already_visible_needs_no_edit_to_the_purchase(self):
        f=self.fixture("pe",25)
        f.roster["members"].clear()
        f.responses.append(("/u7","Pas de fiche dans les effectifs"))
        f.cycle()
        self.assertEqual(f.request_edits,[])
        self.assertEqual(f.archived[0]["reviewedBy"],"/u7")
        self.assertEqual(f.accounts["/u21"][0],50)

    def test_lost_marker_response_cannot_replay_an_invalid_approval(self):
        f=self.fixture("vip",50)
        f.accounts["/u21"]=(25,[])
        f.responses.append(("/u6",None))
        send=f.send
        def lose_after_send(*args):
            send(*args)
            raise TimeoutError("Réponse perdue après mise à jour de la carte")
        with patch.object(f,"send",side_effect=lose_after_send), self.assertLogs("pn.boutique",level="WARNING"), self.assertRaises(OrderRetry):
            f.cycle()
        self.assertIn("pn-staff-order-42",f.request_body())
        f.cycle()
        self.assertEqual(len(f.request_edits),1)
        self.assertEqual(f.accounts["/u21"],(25,[]))
        f.accounts["/u21"]=(50,[])
        f.checked_posts={}
        f.cycle()
        self.assertIn("pn-staff-clear-42",f.request_body())
        self.assertEqual(f.archived,[])
        self.assertEqual(f.accounts["/u21"][0],50)
        f.responses.append(("/u6",None))
        f.cycle();f.cycle()
        self.assertEqual(len(f.archived),1)
        self.assertEqual(f.archived[0]["state"],"done")
        total,rows=f.accounts["/u21"]
        self.assertEqual(total,0)
        self.assertEqual([(r["id"],r["state"],r["reviewedBy"]) for r in rows],[(OID,"done","/u6")])
        self.assertNotIn("reviewAfter",rows[0])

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
        f=self.fixture("deposit",50);f.cycle();f.amount=100;f.responses.append(("/u6",None))
        with self.assertLogs("pn.boutique",level="WARNING") as logs, self.assertRaises(OrderRetry): f.cycle()
        self.assertIn("OrderMismatch"," ".join(logs.output))
        self.assertEqual(f.accounts["/u21"][0],50)
        for item,amount in (("deposit",24),("deposit",1001),("vip",1),("pe",24)):
            f=self.fixture(item,amount);f.responses.append(("/u6",None));f.cycle()
            self.assertEqual(f.accounts["/u21"],(50,[]))
