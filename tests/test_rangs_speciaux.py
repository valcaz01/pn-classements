"""Relecture hors ligne des fiches de notation Animation et IGPN."""
from html import escape
import json
from pathlib import Path
import sys
import unittest

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
from rangs_flash import parse_flash
from rangs_speciaux import previous_level


ANIM = "/f54-notations-animateurs"
IGPN = "/f64-notations-igpn"
TOPIC = "/t955-notes-de-la-semaine-du-26-12-26-au-01-01-27"
NEXT = TOPIC.replace("955-", "955p15-")
TITLE = "Notes de la semaine du 26/12/26 au 01/01/27"
REV = "9be52362-fe4e-4ac2-8e98-94ee5e285ad7"
WEEK = "2026-12-26"


def soup(html):
    return BeautifulSoup(html, "html.parser")


def public(fid=54, key=None, revision=REV):
    role = "Agent IGPN" if fid == 64 else "Animateur"
    title = f"Jo · {role} · Palier III (0 PE)"
    card = (f'<div class="content"><div data-pn-special-flash="{key or f"{fid}-{WEEK}-21"}" '
            f'data-revision="{revision}"><div>POLICE NATIONALE · FLASH GRADE</div>'
            f'<h3>{title}</h3></div></div>')
    content = soup(card).div
    return content, parse_flash(title, "", content)


def private(fid=54, author=12, row_revision=REV, row_person=21, row_week=WEEK, raw=None, **changes):
    sheet = dict(id=f"{fid}-{WEEK}-21", week=WEEK, person=21, actor=12, ig=fid == 64, revision=REV,
                 name="Jo", expected={"level": 2}, base={"level": 1}, result={"level": 3},
                 comment="commentaire confidentiel")
    sheet.update(changes)
    payload = escape(json.dumps(sheet) if raw is None else raw)
    return (f'<div class="post"><div class="postprofile-name"><a href="/u{author}">Profil</a></div>'
            '<div class="postbody"><div class="content">'
            f'<div data-pn-weekly="{row_revision}" data-week="{row_week}" data-person="{row_person}" '
            f'data-pn-sheet="{payload}"></div></div></div></div>')


def page(path, body, fid=54):
    return (f'<link rel="canonical" href="https://www.pn-rpg.fr{path}"><div id="main-content">'
            f'<div class="sub-header-path"><a href="/f{fid}-notes">Notes</a></div>{body}</div>')


def link(topic=TOPIC, title=TITLE):
    return f'<a class="topictitle" href="{topic}">{title}</a>'


class Forum:
    def __init__(self, body="", fid=54, links=None):
        path = IGPN if fid == 64 else ANIM
        self.docs = {path: page(path, link() if links is None else links), TOPIC: page(TOPIC, body, fid)}
        self.calls = []

    def page(self, path):
        self.calls.append(path)
        return soup(self.docs[path])


class PreviousTests(unittest.TestCase):
    def test_exact_week_across_new_year_and_correction(self):
        for fid, path in [(54, ANIM), (64, IGPN)]:
            with self.subTest(fid=fid):
                forum = Forum(private(fid, corrects="ancienne-revision"), fid,
                              link("/t914-autre", TITLE + " (archives)") + link())
                self.assertEqual(previous_level(forum, *public(fid)), "Palier II")
                self.assertEqual(forum.calls, [path, TOPIC])

    def test_no_marker_no_request(self):
        forum = Forum()
        for content in [soup("<div>ancien flash</div>"), soup('<blockquote>' + str(public()[0]) + '</blockquote>')]:
            self.assertEqual(previous_level(forum, content, {}), "")
        self.assertEqual(forum.calls, [])

    def test_invalid_key_domain_or_week_no_request(self):
        forum = Forum()
        for options in [dict(key="x"), dict(key="64-2026-12-26-21"), dict(key="54-2026-12-27-21"),
                        dict(key="54-2026-13-26-21"), dict(revision="")]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                previous_level(forum, *public(**options))
        self.assertEqual(forum.calls, [])

    def test_only_paginate_correct_topic_and_skip_citations(self):
        nav = (f'<div class="pagination"><a href="/f54p15-notations-animateurs">2</a>'
               f'<a href="/t954p15-autre">2</a><a href="{NEXT}#123">2</a><a href="{TOPIC}">1</a></div>')
        forum = Forum('<div class="quote">' + private() + '</div>' + nav +
                      private(row_person=22, row_revision="autre"))
        forum.docs[NEXT] = page(NEXT, private() + nav)
        self.assertEqual(previous_level(forum, *public()), "Palier II")
        self.assertEqual(forum.calls, [ANIM, TOPIC, NEXT])

    def test_no_private_forum_pagination_or_ambiguous_topic(self):
        for links in ['<div class="pagination"><a href="/f54p15-notations-animateurs">2</a></div>',
                      link() + link("/t954-doublon"), link("https://example.org" + TOPIC), link("/post")]:
            forum = Forum(links=links)
            with self.subTest(links=links), self.assertRaises((RuntimeError, ValueError)):
                previous_level(forum, *public())
            self.assertEqual(forum.calls, [ANIM])

    def test_cannot_read_redirected_topic_or_wrong_forum(self):
        for fid, path in [(54, "/t606-autre"), (64, TOPIC)]:
            forum = Forum()
            forum.docs[TOPIC] = page(path, private(), fid)
            with self.subTest(fid=fid), self.assertRaises(ValueError):
                previous_level(forum, *public())

    def test_incomplete_publication_can_be_retried(self):
        for body in ["", private(row_revision="ancienne")]:
            forum = Forum(body)
            with self.assertRaises(RuntimeError):
                previous_level(forum, *public())
            forum.docs[TOPIC] = page(TOPIC, private())
            self.assertEqual(previous_level(forum, *public()), "Palier II")

    def test_contradictions_are_refused_and_discreet(self):
        for override in [dict(author=18), dict(actor=True), dict(actor=21, author=21),
                         dict(id="54-2026-12-26-12"), dict(person=31), dict(row_person=31),
                         dict(ig=True), dict(revision="autre"), dict(week="2026-12-19"),
                         dict(row_week="2026-12-19"), dict(name="Autre"), dict(result={"level": 4}),
                         dict(expected={"level": True}), dict(expected={"level": 9}),
                         dict(expected=None), dict(raw="commentaire confidentiel"), dict(raw="[]")]:
            with self.subTest(override=override), self.assertRaises(ValueError) as error:
                previous_level(Forum(private(**override)), *public())
            self.assertNotIn("confidentiel", str(error.exception))

    def test_two_cards_in_same_post_list_are_refused(self):
        with self.assertRaises(ValueError):
            previous_level(Forum(private() + private()), *public())
