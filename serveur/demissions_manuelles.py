"""Applique un flash de démission publié par la Supervision ou la Direction."""
import json
import logging
import re
import time
from datetime import datetime
from urllib.parse import quote, unquote, urlsplit

from boutique_flash import FORUM, forum_is, topic_path
from boutique_forum import author_path, unique
from boutique_pe import PARIS, TOPIC

DESCRIPTION = "Retour civil · démission"
PAGE = re.compile(r"/f8(?:p\d+)?-evolution-des-grades")


def discover(forum, path):
    doc = forum.page(path)
    if not PAGE.fullmatch(topic_path(doc)):
        raise ValueError("Évolution des gradés inaccessible")
    # Partager la lecture avec le suivi de Supervision, sans second sondage du forum.
    forum.rangs_pages = (getattr(forum, "rangs_pages", []) + [doc])[-2:]
    for link in doc.select("#main-content a.topictitle[href]"):
        topic = urlsplit(link["href"]).path
        match = TOPIC.fullmatch(topic)
        row = link.find_parent(class_="dterm")
        description = row.select_one(".topic-description") if row else None
        if (match and description and description.get_text(strip=True) == DESCRIPTION
                and link.get_text(strip=True).endswith(" retourne civil")):
            forum.store.execute("INSERT OR IGNORE INTO departs_manuels(tid,path) VALUES (?,?)", (int(match[1]),topic))
    pages = [urlsplit(a["href"]).path for a in doc.select(".pagination a[href]")]
    def offset(p):
        found = re.match(r"/f8p(\d+)",p)
        return int(found[1]) if found else 0
    return min((p for p in pages if PAGE.fullmatch(p) and offset(p)>offset(path)),key=offset,default=None)


def apply(forum, tid, path):
    doc = forum.page(path)
    if not forum_is(doc, 8) or topic_path(doc) != path:
        raise ValueError("Sujet de démission inaccessible")
    post = unique(doc.select("#main-content .post")[:1])
    card = post.select_one('.postbody .content .pn-retour-civil[data-pn-depart]')
    if not card or card.find_parent(["blockquote","q"]) or card.find_parent(class_=re.compile(r"^quote(?:content)?$")):
        return "sans instruction"
    actor = author_path(post)
    groups = forum.group_users()
    if actor not in groups["supervision"] | groups["direction"]:
        return "auteur non habilité"
    person = json.loads(unquote(card["data-pn-depart"]))
    heading = doc.select_one("h1.page-title")
    if (set(person) != {"id","pseudo","profil","rank","since"} or not all(isinstance(v,str) and v for v in person.values())
            or not heading or heading.get_text(strip=True) != person["pseudo"]+" retourne civil"
            or not re.fullmatch(r"/u[1-9]\d*",person["profil"]) or not card.find(string=person["pseudo"]+" retourne civil")
            or not card.find(string="Démission · Retour à la vie civile")):
        return "fiche à vérifier"
    marker = f'id="pn-depart-manuel-t{tid}"'
    _, before = forum.edit_roster()
    if marker in before:
        return "traité"
    attr = unique(list(re.finditer(r'data-pn-roster="([^"]+)"',before)))
    roster = json.loads(unquote(attr[1]))
    matches = [m for m in roster["members"] if str(m["id"]) == person["id"]
               or urlsplit(m.get("profileUrl","")).path.rstrip("/") == person["profil"]]
    if not matches:
        return "déjà absent"
    if len(matches) != 1:
        return "fiche à vérifier"
    member = matches[0]
    if (str(member["id"]) != person["id"] or member["pseudo"] != person["pseudo"] or member["rank"] != person["rank"]
            or member.get("since") != person["since"] or urlsplit(member["profileUrl"]).path.rstrip("/") != person["profil"]):
        return "fiche changée"
    roster["members"].remove(member)
    roster["updatedAt"] = datetime.now(PARIS).date().isoformat()
    author_name = unique([a for a in post.select(".postprofile-name a[href]") if a["href"] == actor])
    for icon in author_name.select("i,.group-icon"):
        icon.decompose()
    roster["updatedBy"] = author_name.get_text(strip=True)
    encoded = quote(json.dumps(roster,ensure_ascii=False,separators=(",",":")),safe="")
    after = before[:attr.start(1)] + encoded + before[attr.end(1):] + f'<span {marker} style="display:none"></span>'
    form, current = forum.edit_roster()
    if current != before:
        raise RuntimeError("Les effectifs viennent de changer")
    forum.send(form,"post",{"message":after},("preview",))
    _, saved = forum.edit_roster()
    attr_saved = unique(list(re.finditer(r'data-pn-roster="([^"]+)"',saved)))
    if marker not in saved or any(str(m["id"])==person["id"] for m in json.loads(unquote(attr_saved[1]))["members"]):
        raise RuntimeError("Retrait non confirmé")
    return "traité"


def cycle(forum):
    now = time.monotonic()
    if now < getattr(forum,"next_depart_scan",0):
        return
    forum.next_depart_scan = now+35
    db = forum.store
    db.execute("CREATE TABLE IF NOT EXISTS departs_manuels(tid INTEGER PRIMARY KEY,path TEXT NOT NULL,etat TEXT,retry REAL DEFAULT 0)")
    # La première page reçoit les nouveaux flashs. Le parcours des autres pages rattrape une interruption.
    with db:
        following = discover(forum,FORUM)
        more = getattr(forum,"depart_page",None)
        if more:
            following = discover(forum,more)
        forum.depart_page = following
    for tid, path in db.execute("SELECT tid,path FROM departs_manuels WHERE etat IS NULL AND retry<=? ORDER BY tid LIMIT 5",(time.time(),)).fetchall():
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT etat FROM departs_manuels WHERE tid=?",(tid,)).fetchone()[0] is not None:
                    continue
                status = apply(forum,tid,path)
                db.execute("UPDATE departs_manuels SET etat=? WHERE tid=?",(status,tid))
                if status in ("fiche changée","fiche à vérifier"):
                    logging.getLogger("pn.demissions").warning("Flash %s : %s",tid,status)
        except Exception as exc:
            with db:
                db.execute("UPDATE departs_manuels SET retry=? WHERE tid=?",(time.time()+120,tid))
            logging.getLogger("pn.demissions").warning("Retour civil %s à reprendre (%s)",tid,type(exc).__name__)
