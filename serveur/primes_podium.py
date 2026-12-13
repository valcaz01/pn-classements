"""Primes bancaires du classement de recrutement officiellement annoncé sur Discord."""
import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, timedelta
from html import escape
from urllib.parse import urlencode, urlsplit

from boutique_flash import edit_form, forum_is, topic_path
from boutique_forum import author_path, local, unique

REGISTER = "/t718-registre-des-primes-du-podium-recrutement"
REGISTER_PAGE = re.compile(r"/t718(?:p[0-9]+)?-registre-des-primes-du-podium-recrutement")
LOG = logging.getLogger("pn.primes")


def podium_winners(rows):
    return [r for r in sorted(rows, key=lambda r: (-r[2], r[1].casefold())) if r[2] > 0][:3]


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS podium_weeks(
        week TEXT PRIMARY KEY, message TEXT NOT NULL, next_try REAL DEFAULT 0, finished INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS podium_rewards(
        week TEXT, rank INTEGER, habbo TEXT NOT NULL, name TEXT NOT NULL, points INTEGER NOT NULL,
        buyer TEXT, previous INTEGER, balance INTEGER, reason TEXT DEFAULT 'À vérifier',
        PRIMARY KEY(week, rank), UNIQUE(week, habbo), UNIQUE(week, buyer))""")


def enqueue(database, week, message, winners):
    if date.fromisoformat(week).weekday() != 0 or not str(message).isdigit() or len(winners) > 3:
        raise ValueError("Podium officiel invalide")
    expected = []
    for rank, (uid, name, points) in enumerate(winners, 1):
        if not str(uid).isdigit() or not name.strip() or type(points) is not int or points <= 0:
            raise ValueError("Identité ou score de podium invalide")
        expected.append((week, rank, str(uid), name, points))
    with closing(sqlite3.connect(database, timeout=60)) as db, db:
        schema(db)
        db.execute("BEGIN IMMEDIATE")
        stored = db.execute("SELECT message FROM podium_weeks WHERE week=?", (week,)).fetchone()
        if stored:
            actual = db.execute("SELECT week,rank,habbo,name,points FROM podium_rewards WHERE week=? ORDER BY rank", (week,)).fetchall()
            if stored != (str(message),) or actual != expected:
                raise ValueError("Le podium mémorisé diffère du classement annoncé")
            return
        db.execute("INSERT INTO podium_weeks(week,message) VALUES(?,?)", (week, str(message)))
        db.executemany("INSERT INTO podium_rewards(week,rank,habbo,name,points) VALUES(?,?,?,?,?)", expected)


class Unidentified(Exception):
    pass


def resolve(forum, name):
    doc = forum.page("/memberlist?" + urlencode({"username": name}))
    matches = {a["href"] for a in doc.select("td.avatar-mini a[href]")
               if re.fullmatch(r"/u[1-9]\d*", a["href"]) and a.get_text(strip=True).casefold() == name.casefold()}
    if len(matches) != 1:
        raise Unidentified()
    buyer = matches.pop()
    form, *_ = forum.native_banking(buyer)
    field = form.select_one('[name="profile_field_13_2"]')
    if not field or field.get("value", "").strip().casefold() != name.casefold():
        raise Unidentified()
    return buyer


def pay(forum, week, rank, uid, name):
    db = forum.store
    with db:
        db.execute("BEGIN IMMEDIATE")
        buyer, balance = db.execute("SELECT buyer,balance FROM podium_rewards WHERE week=? AND rank=?", (week, rank)).fetchone()
        if balance is not None:
            return
        if buyer is None:
            buyer = resolve(forum, name)
            db.execute("UPDATE podium_rewards SET buyer=? WHERE week=? AND rank=?", (buyer, week, rank))
    # Lier le destinataire durablement avant toute écriture distante.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT balance FROM podium_rewards WHERE week=? AND rank=?", (week, rank)).fetchone()[0] is not None:
            return
        amount = 4 - rank
        key = f"podium:{week}:{uid}"
        _, total, rows, _ = forum.banking(buyer)
        receipts = [row for row in rows if row.get("id") == key]
        if receipts:
            receipt = unique(receipts)
            before, after = receipt.get("previous"), receipt.get("balance")
            if (receipt.get("kind"), receipt.get("state"), receipt.get("item"), receipt.get("amount")) != (
                    "reward", "done", f"podium-{rank}", amount) or type(before) is not int or after != before + amount:
                raise ValueError("Versement existant incohérent")
        else:
            before, after = total, total + amount
            receipt = dict(id=key, time=int(time.time()*1000), kind="reward", state="done",
                           item=f"podium-{rank}", amount=amount, previous=before, balance=after)
            forum.save_bank(buyer, (total, rows), after, rows + [receipt])
        db.execute("UPDATE podium_rewards SET previous=?,balance=?,reason='' WHERE week=? AND rank=?",
                   (before, after, week, rank))


def reply_form(forum):
    form = unique(forum.page("/post?t=718&mode=reply").select("form[name=post]"))
    if (urlsplit(local(form["action"])).path != "/post" or form.get("method","").lower() != "post"
            or not form.select_one('[name=t][value="718"]') or not form.select_one('[name=mode][value=reply]')
            or not form.select_one('[name=post]')):
        raise ValueError("Réponse au registre indisponible")
    return form


def register(forum):
    doc = forum.page(REGISTER)
    if (topic_path(doc) != REGISTER or not forum_is(doc, 16)
            or not doc.select_one("#p3123 .postbody .content #pn-registre-primes-recrutement")):
        raise ValueError("Registre privé de Supervision indisponible")
    return doc


def report_html(week, rows):
    end = date.fromisoformat(week) - timedelta(days=1)
    period = f"{end-timedelta(days=6):%d/%m/%Y} au {end:%d/%m/%Y}"
    marker = "pn-primes-" + week
    signature = marker + "-" + hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()[:20]
    lines = []
    for rank, name, points, buyer, before, after, reason in rows:
        who = escape(name)
        if buyer and re.fullmatch(r"/u[1-9]\d*", buyer):
            who = f'<a href="{buyer}">{who}</a>'
        status = "Versée" if after is not None else "En attente · " + reason
        color = "#146243" if after is not None else "#825005"
        amount = 4 - rank
        change = f"{before} → {after}" if after is not None else "—"
        lines.append(f'<tr><td>{rank}</td><td>{who}</td><td>{points}</td><td>+{amount}</td>'
                     f'<td>{change}</td><td style="color:{color}">{escape(status)}</td></tr>')
    table = ('<table style="width:100%;text-align:left"><thead><tr><th>Place</th><th>Recruteur</th><th>PR</th>'
             '<th>Prime</th><th>Solde avant → après</th><th>Versement</th></tr></thead><tbody>'
             + "".join(lines) + "</tbody></table>") if rows else "Aucun point de recrutement cette semaine."
    card = (f'<div id="{marker}" style="background:#fff;border:1px solid #b9d1df;border-radius:8px;overflow:hidden">'
            f'<div id="{signature}" style="background:#123752;color:white;padding:12px 16px"><strong>Primes du podium recrutement</strong>'
            f'<br>Du {period}</div><div style="padding:12px 16px">{table}</div></div>')
    return marker, signature, card


def find_reply(forum, first, marker):
    pages, seen = [(REGISTER, first)], set()
    while pages:
        path, doc = pages.pop()
        if path in seen:
            continue
        seen.add(path)
        doc = doc if doc is not None else forum.page(path)
        if not forum_is(doc, 16) or not REGISTER_PAGE.fullmatch(topic_path(doc)):
            raise ValueError("Pagination du registre inattendue")
        for node in doc.select(".postbody .content #" + marker):
            post = node.find_parent(class_="post")
            if post and not node.find_parent("blockquote") and author_path(post) == forum.tech_profile:
                return post
        for link in doc.select(".pagination a[href]"):
            target = urlsplit(link["href"]).path
            if REGISTER_PAGE.fullmatch(target) and target not in seen:
                pages.append((target, None))
    return None


def publish_report(forum, week, rows):
    marker, signature, card = report_html(week, rows)
    first = register(forum)
    post = find_reply(forum, first, marker)
    if post and post.select_one("#" + signature):
        return
    if post:
        pid = re.fullmatch(r"p(\d+)", post.get("id", ""))
        if not pid:
            raise ValueError("Identifiant du relevé absent")
        form = edit_form(forum, post, pid[1])
    else:
        form = reply_form(forum)
    forum.send(form, "post", {"message": card}, remove=("disable_html", "attach_sig", "preview"))
    saved = find_reply(forum, register(forum), marker)
    if not saved or not saved.select_one("#" + signature):
        raise ValueError("La publication du relevé reste à confirmer")


def process_due(forum):
    db = forum.store
    schema(db)
    now = time.time()
    with db:
        db.execute("BEGIN IMMEDIATE")
        due = db.execute("SELECT week FROM podium_weeks WHERE finished=0 AND next_try<=? ORDER BY next_try,week LIMIT 1", (now,)).fetchone()
        if not due:
            return
        week = due[0]
        db.execute("UPDATE podium_weeks SET next_try=? WHERE week=?", (now+120, week))
    register(forum)
    reply_form(forum)
    for rank, uid, name in db.execute("SELECT rank,habbo,name FROM podium_rewards WHERE week=? AND balance IS NULL ORDER BY rank", (week,)).fetchall():
        try:
            pay(forum, week, rank, uid, name)
            continue
        except Unidentified:
            reason = "compte forum à identifier"
        except Exception as error:
            reason = "vérification bancaire en cours"
            LOG.warning("Prime %s place %s à reprendre (%s)", week, rank, type(error).__name__)
        with db:
            db.execute("UPDATE podium_rewards SET reason=? WHERE week=? AND rank=? AND balance IS NULL", (reason,week,rank))
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT rank,name,points,buyer,previous,balance,reason FROM podium_rewards WHERE week=? ORDER BY rank", (week,)).fetchall()
        publish_report(forum, week, rows)
        db.execute("UPDATE podium_weeks SET finished=?,next_try=? WHERE week=?",
                   (int(all(r[5] is not None for r in rows)), time.time()+600, week))
