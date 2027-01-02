"""Sondages ModernBB simulés en mémoire. Aucun compte ni appel réseau."""
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
import sqlite3
import sys
import unittest
from urllib.parse import parse_qs,urlsplit

from bs4 import BeautifulSoup
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"serveur"))
from boutique_forum import Forum
from boutique_pe import PARIS
import suggestions as s

POSTED=datetime(2026,12,23,10,15,28,tzinfo=PARIS)
END=datetime(2026,12,31,tzinfo=PARIS)
TEXT="[b]POLICE NATIONALE · SUGGESTION DES MEMBRES[/b]\nExemple : < & >"
TITLE=s.TITLE+"Exemple — Démonstration"
DATE="Consultation en cours · Fin des votes le 30/12/2026"
PAGE="/f10p25-suggestions-des-membres"


def doc(path,body):
    return BeautifulSoup('<link rel="canonical" href="'+path+'"><main id="main-content">'+body+'</main>',"html.parser")


class Fake(Forum):
    def __init__(self):
        self.store=sqlite3.connect(":memory:")
        self.tech_profile="/u97"
        self.options=["Pour","Contre"]
        self.length="0"
        self.description="Suggestion · Divers"
        self.color=""
        self.reads=[]
        self.edits=[]
        self.closes=[]
        self.ballots=[5,3]
        self.pages={s.FORUM:[906]}
        self.fid=10
        self.mode="close_vote"
        self.subject=TITLE
        self.message=TEXT
        self.start=int(POSTED.timestamp())
        self.lose=False
        self.blocked=False
        self.relative=False
        self.malicious=""
        self.vote_topic=906

    def page(self,href,data=None):
        url=urlsplit(href)
        path=url.path
        q=parse_qs(url.query)
        self.reads.append(href)
        if path in self.pages:
            slug = getattr(self, "slug", "exemple")
            html="".join(f'<dd class="dterm"><a class="topictitle" href="/t{i}-{slug}">{self.subject}</a>'
                         f'<span class="topic-description">{self.description}</span></dd>' for i in self.pages[path])
            return doc(path,html+f'<div class="pagination"><a href="{PAGE if PAGE in self.pages else s.FORUM}">2</a></div>')
        if path.startswith("/t"):
            href=f"/post?topic_id={self.vote_topic}&vote_id=83&vote_start={self.start}&mode={self.mode}"
            results="".join(f'<dl><dt><label>{o}</label></dt><dd class="poll-bar"><div class="poll-bar-desc">'
                            f'{v} - 50%</div></dd></dl>' for o,v in zip(self.options,self.ballots))
            vote=('<a href="'+escape(href)+'">Clôturer</a>' if self.mode else "")
            if self.mode=="close_vote" or self.blocked:
                vote+=f'<a href="{path}?vote=viewresult">Résultats</a>'
            else:
                vote+='<span>Sondage clos</span>'
            day="Aujourd’hui à 10:15" if self.relative else getattr(self, "day", "Mer 23 Déc 2026 - 10:15")
            return doc(path,f'<div class="sub-header-path"><a href="{s.FORUM}"></a><a href="/f{self.fid}-exemple"></a></div>'
                       f'<div class="content"><fieldset class="polls">{results}</fieldset><div class="right-box">{vote}</div></div><div class="post" id="p42">'
                       f'<div class="postprofile-name"><a href="/u2">Exemple</a></div><div class="topic-date">{day}</div>'
                       f'<div class="postbody"><div class="content">{self.malicious}</div></div>'
                       '<ul class="profile-icons"><a href="/post?p=42&amp;mode=editpost">Modifier</a></ul></div>')
        assert path=="/post"
        if data is not None:
            payload=dict(data)
            assert payload["p"]=="42" and payload["mode"]=="editpost"
            assert payload["message"]==self.message and payload["subject"]==self.subject
            assert payload["poll_length"]==self.length and payload["disable_html"]=="on"
            assert not {"poll_delete","del_poll_option[0]","del_poll_option[1]","add_poll_option","preview"} & set(payload)
            assert [payload["poll_option_text["+str(i)+"]"] for i in (0,1)]==self.options
            self.edits.append(payload)
            if hasattr(self,"after_save"):
                self.message=self.after_save(self.message)
            self.description,self.color=payload["description"],payload["topic_color"]
            return doc(path,"")
        if q["mode"]==["close_vote"]:
            self.closes.append(q)
            if not self.blocked:
                self.mode="open_vote"
            if self.lose:
                raise TimeoutError
            return doc(path,"")
        assert q["mode"]==["editpost"]
        options="".join(f'<input name="poll_option_text[{i}]" value="{o}">'
                        f'<button name="del_poll_option[{i}]">Supprimer</button>' for i,o in enumerate(self.options))
        return doc(path,'<form name="post" action="/post" method="post"><input name="mode" value="editpost">'
                    f'<input name="p" value="42"><input name="subject" value="{self.subject}">'
                    f'<input name="description" value="{self.description}"><select name="topic_color"><option value=""></option>'
                    f'<option selected="selected" value="{self.color}">Couleur</option></select>'
                    f'<textarea name="message">{escape(self.message)}</textarea><input type="checkbox" name="disable_html" value="on" checked>'
                    f'<input name="poll_length" value="{self.length}"><input name="poll_title" value="Es-tu pour cette suggestion ?">'
                    f'{options}<input type="checkbox" name="poll_delete"><input type="submit" name="post" value="Envoyer"></form>')


class Tests(unittest.TestCase):
    def setUp(self):
        self.f=Fake()
        self.addCleanup(self.f.store.close)

    def test_calendar(self):
        self.assertEqual(s.deadline(POSTED),END)
        for month,elapsed in ((3,191),(10,193)):
            start=datetime(2026,month,23,tzinfo=PARIS)
            self.assertEqual(s.deadline(start).timestamp()-start.timestamp(),elapsed*3600)

    def test_slug_underscore_year_boundary_and_change_of_vote(self):
        f=self.f
        f.slug="pn-suggestion-de-exemple_-nouveau-bareme"
        f.day="Jeu 31 Déc 2026 - 19:02"
        f.start=int(datetime(2026,12,31,19,2,50,tzinfo=PARIS).timestamp())
        f.description="Consultation en cours · Fin des votes le 07/01/2027"
        f.color,f.length,f.ballots=s.BLUE,"8",[3,2]
        now=datetime(2027,1,2,2,20,tzinfo=PARIS)
        end=datetime(2027,1,8,tzinfo=PARIS)
        self.assertEqual(s.discover(f,s.FORUM)[0],{906:"/t906-"+f.slug})
        s.cycle(f,now)
        self.assertEqual(f.store.execute("SELECT etat,reveil,bail FROM suggestions_pn").fetchall(),
                         [("planifié",end.timestamp(),0)])
        self.assertEqual(f.suggestions_status,"v2-planifié-20270108-0000")
        self.assertFalse(f.edits+f.closes)
        # Changement de choix avant l'échéance. Le compteur ne doit pas être figé au démarrage.
        f.ballots=[2,3]
        s.cycle(f,end-timedelta(seconds=1))
        self.assertFalse(f.edits+f.closes)
        s.cycle(f,end)
        f.length="7.20637"
        s.cycle(f,end+timedelta(seconds=5))
        self.assertEqual((len(f.closes),len(f.edits)),(1,1))
        self.assertEqual((f.ballots,f.description),([2,3],s.WAIT))

    def test_reopened_poll_rearmed_only_after_confirmation(self):
        f=self.f
        f.description,f.color,f.mode,f.length=DATE,s.BLUE,"","1.27"
        s.cycle(f,POSTED+timedelta(days=2))
        s.cycle(f,POSTED+timedelta(days=2))
        def state():
            return f.store.execute("SELECT etat,reveil FROM suggestions_pn").fetchone()
        self.assertEqual(state(),("terminé",0))
        del f.suggestions_status
        s.cycle(f,POSTED+timedelta(days=3))
        self.assertEqual(state(),("terminé",0))
        f.mode,f.length="close_vote","8"
        del f.suggestions_status
        s.cycle(f,POSTED+timedelta(days=4))
        self.assertEqual(state(),("planifié",END.timestamp()))
        self.assertFalse(f.edits+f.closes)

    def test_first_pass_then_schedule_and_verify(self):
        f=self.f
        f.relative=True
        s.cycle(f,POSTED)
        self.assertEqual(f.suggestions_status,"v1-sondage-ok")
        self.assertEqual(f.edits+f.closes,[])
        s.cycle(f,POSTED)
        self.assertEqual((f.color,f.description),(s.BLUE,DATE))
        n=len(f.reads)
        f.relative=False
        s.cycle(f,POSTED+timedelta(seconds=30))
        self.assertEqual(len(f.reads),n)
        s.cycle(f,END-timedelta(seconds=1))
        self.assertFalse(f.closes)
        s.cycle(f,END)
        self.assertEqual(len(f.closes),1)
        self.assertEqual(f.color,s.BLUE)
        s.cycle(f,END+timedelta(seconds=4))
        s.cycle(f,END+timedelta(hours=1))
        self.assertEqual((f.color,f.description),(s.ORANGE,s.WAIT))
        self.assertEqual((len(f.edits),len(f.closes)),(2,1))

    def test_after_closing_forum_returns_elapsed_days(self):
        f=self.f
        f.length="8"
        f.description,f.color=DATE,s.BLUE
        f.ballots=[7,1]
        s.cycle(f,POSTED)
        s.cycle(f,POSTED)
        s.cycle(f,END)
        f.length="7.5726388888889"
        s.cycle(f,END+timedelta(seconds=5))
        s.cycle(f,END+timedelta(hours=1))
        self.assertEqual((len(f.closes),len(f.edits)),(1,1))
        self.assertEqual((f.color,f.description),(s.ORANGE,s.WAIT))
        self.assertEqual(f.ballots,[7,1])
        self.assertEqual(f.edits[0]["poll_length"],"7.5726388888889")

    def test_restart_after_native_close_does_not_close_again(self):
        f=self.f
        f.description,f.color,f.mode=DATE,s.BLUE,"open_vote"
        f.length="7.5726388888889"
        s.cycle(f,END)
        self.assertEqual(f.suggestions_status,"v1-clos")
        self.assertFalse(f.closes+f.edits)
        s.cycle(f,END+timedelta(seconds=10))
        self.assertEqual((len(f.closes),len(f.edits)),(0,1))
        self.assertEqual((f.color,f.description),(s.ORANGE,s.WAIT))

    def test_table_spacing_is_harmless_but_content_is_checked(self):
        f=self.f
        f.description,f.color,f.mode=DATE,s.BLUE,"open_vote"
        f.length="7.5726388888889"
        f.message='[table   border="0"]'+TEXT+'[/table]'
        f.after_save=lambda msg: msg.replace('[table ', '[table  ')
        self.assertEqual(s.process(f,906,"/t906-exemple",END),("terminé",0))
        self.assertTrue(f.edits[0]["message"].startswith('[table   border='))
        self.assertTrue(f.message.startswith('[table    border='))
        f.description,f.color=DATE,s.BLUE
        f.after_save=lambda msg: msg.replace("Exemple", "Exemple modifié")
        with self.assertRaises(RuntimeError):
            s.process(f,906,"/t906-exemple",END)

    def test_ambiguous_duration_is_not_accepted(self):
        for value in ("8.000000000000001","8.9","7,5","-1","1e0","","NaN","7.0.5","7."):
            with self.subTest(value=value):
                self.f.length=value
                with self.assertRaises(ValueError):
                    s.process(self.f,906,"/t906-exemple",END)
                self.assertFalse(self.f.closes+self.f.edits)

    def test_native_fallback_8_days_and_second_page(self):
        f=self.f
        f.length="8"
        f.description,f.color=DATE,s.BLUE
        f.pages={s.FORUM:[901,905],PAGE:[906]}
        s.cycle(f,POSTED)
        s.cycle(f,POSTED+timedelta(seconds=30))
        self.assertEqual(f.store.execute("SELECT tid,reveil FROM suggestions_pn").fetchall(),[(906,END.timestamp())])
        self.assertFalse(f.edits)
        f.mode=""
        f.ballots=[0,0]
        s.cycle(f,END+timedelta(days=1))
        self.assertEqual((f.color,f.description),(s.ORANGE,s.WAIT))
        self.assertFalse(f.closes)

    def test_edit_by_staff_between_closure_and_publication(self):
        f=self.f
        s.cycle(f,END)
        s.cycle(f,END)
        f.description="Transmise à la Direction"
        s.cycle(f,END+timedelta(seconds=10))
        self.assertEqual((len(f.closes),len(f.edits)),(1,0))

    def test_fail_closed(self):
        for key,value in (("subject","Autre sujet"),("description","Suggestion refusée"),("description",s.WAIT),
                          ("options",["Pour","Contre","Autre"]),("options",["Oui","Non"]),("message","Autre texte"),
                          ("vote_topic",912),("start",int(POSTED.timestamp())-120),("fid",30),("length","9")):
            with self.subTest(key=key):
                f=Fake()
                self.addCleanup(f.store.close)
                setattr(f,key,value)
                try:
                    s.process(f,906,"/t906-exemple",END)
                except ValueError:
                    pass
                self.assertFalse(f.closes+f.edits)

    def test_closed_link_in_reply_cannot_trigger_action(self):
        f=self.f
        f.malicious='<a href="/post?mode=close_vote&amp;topic_id=999">Faux lien</a>'
        f.mode=""
        f.blocked=True
        with self.assertRaises(ValueError):
            s.process(f,906,"/t906-exemple",END)
        self.assertFalse(f.closes+f.edits)

    def test_lost_confirmation_recovered_without_second_close(self):
        f=self.f
        f.lose=True
        s.cycle(f,END)
        with self.assertLogs("pn.suggestions",level="WARNING"):
            s.cycle(f,END)
        self.assertFalse(f.edits)
        s.cycle(f,END+timedelta(seconds=91))
        self.assertEqual((len(f.closes),len(f.edits)),(1,1))

    def test_denied_closure_does_not_mark_vote_closed_or_loop(self):
        f=self.f
        f.length="8"
        f.blocked=True
        s.cycle(f,END)
        s.cycle(f,END)
        s.cycle(f,END+timedelta(seconds=5))
        s.cycle(f,END+timedelta(seconds=20))
        self.assertEqual((len(f.closes),len(f.edits)),(1,0))
        f.blocked=False
        s.cycle(f,END+timedelta(seconds=100))
        s.cycle(f,END+timedelta(seconds=105))
        self.assertEqual((len(f.closes),len(f.edits)),(2,1))

    def test_diagnostics_do_not_include_the_poll_or_its_author(self):
        f=self.f
        f.options=["Oui","Non"]
        with self.assertRaises(ValueError):
            s.cycle(f,POSTED)
        self.assertRegex(f.suggestions_status,r"^v1-ValueError-[\d-]+$")
        self.assertFalse(f.closes+f.edits)
