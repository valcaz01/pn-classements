"""Consultations PN. Seuls la clôture du vote et l'affichage du statut sont automatiques."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
import re
import traceback
from urllib.parse import parse_qs, urlsplit

from boutique_flash import edit_form, topic_path
from boutique_forum import author_path, fields, local, unique
from boutique_pe import PARIS

LOG = logging.getLogger("pn.suggestions")
FORUM = "/f10-suggestions-des-membres"
LIST = re.compile(r"/f10(?:p(\d+))?-[a-zA-Z0-9-]+")
# Forumactif conserve les traits de soulignement du pseudo dans le lien du sujet.
TOPIC = re.compile(r"/t([1-9]\d*)-[a-zA-Z0-9_-]+")
TITLE = "[PN] Suggestion de "
ACTIVE = ("Suggestion · ", "Consultation en cours · ")
WAIT = "En attente d’étude par la Supervision"
BLUE, ORANGE = "#0000FF", "#FF9933"
MIN_ID = 906


def deadline(posted):
    # J+7 à 23 h 59 inclus. Compter en dates locales, y compris au changement d'heure.
    return datetime.combine(posted.astimezone(PARIS).date()+timedelta(days=8), time(), PARIS)


def active_description(end):
    return "Consultation en cours · Fin des votes le "+(end-timedelta(days=1)).strftime("%d/%m/%Y")


def discover(forum, path):
    doc = forum.page(path)
    if topic_path(doc) != path or not LIST.fullmatch(path) or not doc.select_one("#main-content"):
        raise ValueError("Rubrique des suggestions inaccessible")
    topics = {}
    for link in doc.select("#main-content a.topictitle[href]"):
        target = urlsplit(local(link["href"])).path
        match = TOPIC.fullmatch(target)
        if not match or int(match[1]) < MIN_ID or not link.get_text(" ",strip=True).startswith(TITLE):
            continue
        row = link.find_parent(class_="dterm")
        desc = row.select_one(".topic-description") if row else None
        if desc and desc.get_text(" ",strip=True).startswith(ACTIVE):
            topics[int(match[1])] = target
    offset = int(LIST.fullmatch(path)[1] or "0")
    pages = {}
    for link in doc.select("#main-content .pagination a[href]"):
        dest = urlsplit(local(link["href"])).path
        m = LIST.fullmatch(dest)
        if m and m[1] and int(m[1]) > offset:
            pages[int(m[1])] = dest
    return topics, pages[min(pages)] if pages else None


def native_links(doc, fragment):
    # Les liens des messages, citations et signatures ne sont jamais des commandes.
    return {a["href"] for a in doc.select(f'#main-content a[href*="{fragment}"]')
            if not a.find_parent(class_="post")}


def close_link(doc, tid, published):
    links = native_links(doc, "mode=close_vote")
    if not links:
        return None
    href = unique(list(links))
    url = urlsplit(local(href))
    query = parse_qs(url.query,keep_blank_values=True)
    if (url.path!="/post" or set(query)!={"topic_id","mode","vote_id","vote_start"}
            or query["mode"]!=["close_vote"] or query["topic_id"]!=[str(tid)]
            or not re.fullmatch(r"[1-9]\d*",unique(query["vote_id"]))
            or not re.fullmatch(r"\d{10}",unique(query["vote_start"]))
            or int(query["vote_start"][0])//60 != int(published.timestamp())//60):
        raise ValueError("Commande de clôture ambiguë")
    return href


def results(forum, doc, path):
    links = native_links(doc,"vote=viewresult")
    if links:
        target = urlsplit(local(unique(list(links))))
        if target.path!=path or parse_qs(target.query,keep_blank_values=True)!={"vote":["viewresult"]}:
            raise ValueError("Adresse du résultat inattendue")
        doc = forum.page(path+"?vote=viewresult")
        if topic_path(doc)!=path:
            raise ValueError("Autre sujet dans les résultats")
    values = {}
    for row in doc.select("fieldset.polls dl"):
        if row.find_parent(class_="post"):
            continue
        bar = row.select_one(".poll-bar-desc")
        if not bar:
            continue
        name = unique(row.select("dt")).get_text(" ",strip=True)
        amount = re.match(r"(\d+)\s*-",bar.get_text(" ",strip=True))
        if not amount or name in values:
            raise ValueError("Décompte ambigu")
        values[name] = int(amount[1])
    if set(values)!={"Pour","Contre"}:
        raise ValueError("Résultats absents ou inattendus")
    return values


@dataclass
class Poll:
    identity: tuple
    end: datetime
    close: str | None
    votes: dict
    form: object
    text: str
    color: str


def read(forum, tid, path, now):
    from boutique_membres import posted_at

    match = TOPIC.fullmatch(path)
    if not match or tid < MIN_ID or int(match[1])!=tid:
        raise ValueError("Adresse non confirmée")
    doc = forum.page(path)
    if topic_path(doc)!=path:
        raise ValueError("Sujet non confirmé")
    parents = doc.select('.sub-header-path a[href^="/f"]')
    if not parents or not LIST.fullmatch(parents[-1]["href"]):
        return None
    first = unique(doc.select("#main-content .post")[:1])
    pid = re.fullmatch(r"p([1-9]\d*)",first.get("id",""))
    if not pid:
        raise ValueError("Premier message non confirmé")
    published = datetime.fromtimestamp(posted_at(first,now)/1000,PARIS)
    close = close_link(doc,tid,published)
    if not close:
        closed = any(not t.find_parent(class_="post") for t in doc.select_one("#main-content").find_all(
            string=re.compile(r"\bsondage\s+clos\b",re.I)))
        if not closed or native_links(doc,"vote=viewresult") or doc.select_one('fieldset.polls input[type="radio"]'):
            raise ValueError("Clôture non confirmée")
    votes = results(forum,doc,path)
    form = edit_form(forum,first,pid[1])
    pairs = fields(form,"post")

    def get(name):
        return unique([v for k,v in pairs if k==name])

    subject, description = get("subject"), get("description")
    message = get("message").replace("\r\n","\n")
    if not subject.startswith(TITLE) or "SUGGESTION DES MEMBRES" not in message.upper():
        return None
    if not description.startswith(ACTIVE) and description!=WAIT:
        return None
    options = [v.strip() for k,v in pairs if re.fullmatch(r"poll_option_text\[\d+\]",k)]
    if not options:
        options = get("poll_option_text").strip().splitlines()
    # Après clôture, Forumactif remplace les 8 jours initiaux par le nombre
    # exact de jours écoulés. Ne pas arrondir ni réécrire cette valeur.
    length = get("poll_length")
    if (options!=["Pour","Contre"] or get("poll_title").strip()!="Es-tu pour cette suggestion ?"
            or any(k in ("poll_delete","delete") for k,v in pairs)
            or not re.fullmatch(r"0*(?:[0-7](?:\.[0-9]+)?|8(?:\.0+)?)",length)):
        raise ValueError("Sondage non conforme")
    color = dict(pairs).get("topic_color","").upper()
    # L'éditeur ajoute un espace avant border à chaque sauvegarde du tableau
    # BBCode. Normaliser seulement la comparaison, jamais le contenu envoyé.
    comparable = re.sub(r'^\[table +(?=border="0")', '[table ', message)
    identity = pid[1],author_path(first),subject,comparable,published
    return Poll(identity,deadline(published),close,votes,form,description,color)


def process(forum, tid, path, now, verifying=False):
    poll = read(forum,tid,path,now)
    if not poll or not poll.text.startswith(ACTIVE):
        return "terminé",0
    due = poll.end <= now
    if not due:
        if not poll.close:
            return "terminé",0  # Fermeture anticipée manuelle.
        text = active_description(poll.end)
        color = BLUE
    elif poll.close:
        if verifying:
            return "planifié",now.timestamp()+90
        # Relire séparément l'état fermé. Les autres votes échus passent avant les éditions.
        forum.page(poll.close)
        return "vérification",now.timestamp()+2
    else:
        text,color = WAIT,ORANGE
    if (poll.text,poll.color)!=(text,color):
        # Le formulaire vient du premier message. Conserver ses valeurs natives, en particulier le sondage.
        forum.send(poll.form,"post",{"description":text,"topic_color":color},
                   remove=("preview","add_poll_option","del_poll_option[0]","del_poll_option[1]"))
        saved = read(forum,tid,path,now)
        if (not saved or saved.identity!=poll.identity or (saved.text,saved.color)!=(text,color)
                or saved.close!=poll.close or (not poll.close and saved.votes!=poll.votes)
                or any(saved.votes[k]<v for k,v in poll.votes.items())):
            raise RuntimeError("Édition à vérifier")
    return ("terminé",0) if due else ("planifié",poll.end.timestamp())


def cycle(forum, now=None):
    if getattr(forum,"tech_profile",None)!="/u97":
        return
    now = (now or datetime.now(PARIS)).astimezone(PARIS)
    ts = now.timestamp()
    db = forum.store
    db.execute("""CREATE TABLE IF NOT EXISTS suggestions_pn(
        tid INTEGER PRIMARY KEY, path TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'nouveau',
        reveil REAL NOT NULL DEFAULT 0, bail REAL NOT NULL DEFAULT 0)""")
    # Au démarrage, diagnostic en lecture seule. Pas de vote, pas d'édition ni de nouveau message.
    first = not hasattr(forum,"suggestions_status")
    if first:
        forum.suggestions_status="v1-liste-à-vérifier"
    schedule = """SELECT tid,path,etat FROM suggestions_pn WHERE etat!='terminé' AND reveil<=? AND bail<=?
                  ORDER BY CASE etat WHEN 'planifié' THEN 0 WHEN 'vérification' THEN 1 ELSE 2 END,
                           reveil,tid LIMIT 1"""
    if first or (ts>=getattr(forum,"suggestion_scan",0) and not db.execute(schedule,(ts,ts)).fetchone()):
        forum.suggestion_scan = ts+120
        page = getattr(forum,"suggestion_page",None) or FORUM
        topics, following = discover(forum,page)
        with db:
            db.executemany("""INSERT INTO suggestions_pn(tid,path) VALUES (?,?)
                           ON CONFLICT(tid) DO UPDATE SET path=excluded.path""", topics.items())
        forum.suggestion_page = following
        forum.suggestion_scan = ts+(15 if following else 300)
        if first:
            forum.suggestions_status="v1-f10-ok"
            if topics:
                tid = min(topics)
                forum.suggestions_status="v1-sujet-à-vérifier"
                try:
                    poll = read(forum,tid,topics[tid],now)
                except Exception as exc:
                    lines = [str(f.lineno) for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__]
                    forum.suggestions_status="v1-"+type(exc).__name__+"-"+"-".join(lines)
                    raise
                if poll:
                    forum.suggestions_status="v1-sondage-ok" if poll.close else "v1-clos"
                    # Ce contrôle initial a déjà relu le vote natif. Si l'affichage est à jour,
                    # enregistrer l'échéance localement, y compris après une réouverture.
                    if (poll.close and poll.end > now and poll.color == BLUE
                            and poll.text == active_description(poll.end)):
                        with db:
                            saved = db.execute("""UPDATE suggestions_pn SET etat='planifié',reveil=?,bail=0
                                WHERE tid=? AND path=? AND bail<=? AND etat IN ('nouveau','terminé','planifié')""",
                                (poll.end.timestamp(),tid,topics[tid],ts))
                        if saved.rowcount == 1:
                            forum.suggestions_status=poll.end.strftime("v2-planifié-%Y%m%d-%H%M")
            return
    if not db.execute(schedule,(ts,ts)).fetchone():
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(schedule,(ts,ts)).fetchone()
        if not row:
            return
        tid,path,state = row
        db.execute("UPDATE suggestions_pn SET bail=? WHERE tid=?",(ts+180,tid))
    try:
        state, wake = process(forum,tid,path,now,state=="vérification")
    except Exception as exc:
        LOG.warning("Consultation à vérifier (%s)",type(exc).__name__)
        with db:
            db.execute("UPDATE suggestions_pn SET bail=? WHERE tid=?",(ts+(900 if isinstance(exc,ValueError) else 90),tid))
        return
    with db:
        db.execute("UPDATE suggestions_pn SET etat=?,reveil=?,bail=0 WHERE tid=?",(state,wake,tid))
