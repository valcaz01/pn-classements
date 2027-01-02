"""Suivi des changements de rang. Ne modifie ni les droits, ni les effectifs."""
from html import escape
import json
import logging
import re
import time
from urllib.parse import unquote, urlsplit

from boutique_flash import forum_is, topic_path
from boutique_forum import author_path, local, unique
from rangs_flash import parse_flash, rank
import groupes_suivi

NOTICE = "/t908-gerer-les-groupes-forum-et-habbo"
PAGE = re.compile(r"/t908(?:p\d+)?-gerer-les-groupes-forum-et-habbo")
FLASH = re.compile(r"/t([1-9]\d*)-[A-Za-z0-9_-]+")
BADGES = {
    "Gradé débutant": "https://i.servimg.com/u/f29/18/47/64/19/05-gra10.png",
    "Gradé intermédiaire": "https://i.servimg.com/u/f29/18/47/64/19/06-gra10.png",
    "Gradé confirmé": "https://i.servimg.com/u/f29/18/47/64/19/07-gra10.png",
    "Haut gradé": "https://i.servimg.com/u/f29/18/47/64/19/08-hau10.png",
    "Supervision": "https://i.servimg.com/u/f29/18/47/64/19/09-sup10.png",
    "Direction": "https://i.servimg.com/u/f29/18/47/64/19/10-dir10.png",
}
LOG = logging.getLogger("pn.rangs")


def schema(db):
    groupes_suivi.schema(db)
    db.execute("""CREATE TABLE IF NOT EXISTS suivi_rangs(
        tid INTEGER PRIMARY KEY, path TEXT NOT NULL, description TEXT, etat TEXT,
        retry REAL DEFAULT 0, essais INTEGER DEFAULT 0, fiche TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dernier_rang(
        domaine TEXT, nom TEXT, grade TEXT NOT NULL, tid INTEGER NOT NULL,
        PRIMARY KEY(domaine,nom))""")


def remember(db, domain, pseudo, grade, tid=0):
    if not pseudo or not rank(grade, domain):
        return
    db.execute("""INSERT INTO dernier_rang VALUES (?,?,?,?)
        ON CONFLICT(domaine,nom) DO UPDATE SET grade=excluded.grade, tid=excluded.tid
        WHERE excluded.tid > dernier_rang.tid""", (domain, pseudo.strip().casefold(), grade, tid))


def plan(db, tid, flash):
    domain, name = flash["domain"], flash["pseudo"].strip().casefold()
    last = db.execute("SELECT grade,tid FROM dernier_rang WHERE domaine=? AND nom=?", (domain, name)).fetchone()
    previous = flash["previous"]
    if not previous and last and last[1] < tid and (last[1] or flash["kind"] != "entry"):
        previous = last[0]
    dest, source = rank(flash["grade"], domain), rank(previous, domain)
    if not dest or dest == source or flash["kind"] == "regular":
        return None
    if not source and flash["kind"] not in ("entry", "exit", "nomination"):
        return None
    return dict(flash, previous=previous)


def card_html(tid, path, change, bot):
    match = FLASH.fullmatch(path)
    if not match or int(match[1]) != tid or not re.fullmatch(r"/u[1-9]\d*", bot):
        raise ValueError("Origine du suivi invalide")
    def safe(text):
        return escape(text).replace("[", "&#91;").replace("]", "&#93;")
    domain = change["domain"]
    old, new = change["previous"], change["grade"]
    before, after = rank(old, domain), rank(new, domain)
    entry = change["kind"] == "entry" or before in ("Civil", "Recrue", "Cadet", "Policier adjoint", "Gardien de la paix")
    if change["kind"] == "exit" or after == "Civil":
        label, action = "Départ", "Retrait"
    elif entry:
        label, action = "Arrivée", "Remise"
    elif change["kind"] == "nomination":
        label, action = "Nomination", "Mise à jour"
    else:
        label, action = "Changement de rang", "Mise à jour"
    key = f"pn-rang-t{tid}"
    portrait = BADGES.get(after, BADGES["Supervision"])
    def detail(grade, category):
        return safe(grade) + (f' <span style="color:#44647a">({safe(category)})</span>' if category != grade else "")
    progression = (detail(old, before) + " → " if old else "") + detail(new, after)
    def row(code, title):
        return (f'<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;'
                f'padding:12px 16px;border-top:1px solid #d6e5ef"><strong>{action} du {title}</strong>'
                f'<span id="{key}-{code}" class="pn-rang-check">À confirmer</span></div>')
    return (
        f'<div id="{key}" class="pn-rang-card" data-pn-bot="{bot}" data-pn-gestion="{groupes_suivi.management(change)}" '
        f'data-pn-nom="{safe(change["pseudo"])}" data-pn-cible="{safe(after)}" style="width:100%;box-sizing:border-box;'
        'background:#fff;border:1px solid #bbd4e4;border-radius:12px;overflow:hidden;text-align:left;'
        'color:#113754;font:14px/1.5 Arial,sans-serif">'
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;'
        'background:#0b3959;background:linear-gradient(110deg,#0b2f4c,#116589);border-bottom:3px solid #efbd54;color:#fff">'
        '<div><div style="color:#ffdc8c;font-size:11px;letter-spacing:1px;font-weight:bold;text-transform:uppercase">'
        f'Supervision · {safe(domain)} · {label}</div><strong style="font-size:21px;color:#fff">{safe(change["pseudo"])}</strong></div>'
        f'<img src="{portrait}" width="39" alt="" style="image-rendering:pixelated;display:block;margin:0"></div>'
        f'<div style="background:#eff7fc;padding:12px 16px;font-weight:bold">{progression}</div>'
        + row("habbo", "badge Habbo") + row("forum", "groupe forum") +
        f'<span id="{key}-info" style="display:block;margin:0 16px;font-size:13px;font-weight:bold;color:#184765"></span>'
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;'
        'background:#f4f8fc;border-top:1px solid #d6e5ef;padding:10px 16px;font-weight:bold">'
        f'<span id="{key}-etat">0/2 · À traiter</span><a href="{path}" style="color:#07567d;text-decoration:underline">'
        'Voir le Flash</a></div></div>')


def register(forum):
    doc = forum.page(NOTICE)
    if (topic_path(doc) != NOTICE or not forum_is(doc, 16)
            or not doc.select_one("#p4133 .postbody .content #pn-rangs-guide")):
        raise ValueError("Notice de Supervision indisponible")
    return doc


def reply_form(forum):
    form = unique(forum.page("/post?t=908&mode=reply").select("form[name=post]"))
    if (urlsplit(local(form["action"])).path != "/post" or form.get("method","").lower() != "post"
            or not form.select_one('[name=t][value="908"]') or not form.select_one('[name=mode][value=reply]')
            or not form.select_one('[name=post]')):
        raise ValueError("Réponse au suivi indisponible")
    return form


def exists(forum, tid, first, exhaustive=True):
    # Le dernier message est en fin du sujet. En reprise, vérifier aussi les anciennes pages.
    todo, seen = {NOTICE}, set()
    while todo:
        path = max(todo, key=lambda x: int((re.search(r"p(\d+)-", x) or [None, "0"])[1]))
        todo.remove(path)
        doc = first if path == NOTICE else forum.page(path)
        if not forum_is(doc, 16) or not PAGE.fullmatch(topic_path(doc)):
            raise ValueError("Pagination de Supervision invalide")
        seen.add(path)
        for node in doc.select(f'.postbody .content div#pn-rang-t{tid}.pn-rang-card[data-pn-bot="{forum.tech_profile}"]'):
            parent = node.find_parent(class_="post")
            if node.find_parent(class_=re.compile(r"^(quote|quotecontent|signature)$")):
                continue
            if parent and not node.find_parent(["blockquote", "q"]) and author_path(parent) == forum.tech_profile:
                return int(re.fullmatch(r"p(\d+)",parent["id"])[1])
        if not exhaustive and path != NOTICE:
            break
        for link in doc.select(".pagination a[href]"):
            dest = urlsplit(link["href"]).path
            if PAGE.fullmatch(dest) and dest not in seen:
                todo.add(dest)
    return False


def publish(forum, tid, path, change, exhaustive=True):
    existing = exists(forum, tid, register(forum), exhaustive)
    if existing:
        return existing
    html = card_html(tid, path, change, forum.tech_profile)
    forum.send(reply_form(forum), "post", {"message":html, "disable_smilies":"on"},
               remove=("disable_html", "attach_sig", "preview", "notify"))
    pid = exists(forum, tid, register(forum), False)
    if not pid:
        raise RuntimeError("Publication de la fiche à vérifier")
    return pid


def discover(db, doc):
    # Le numéro d'un nouveau sujet Forumactif est croissant. Ne rien générer pour les anciens sujets.
    for link in doc.select("#main-content a.topictitle[href]"):
        path = urlsplit(link["href"]).path
        match = FLASH.fullmatch(path)
        if not match or int(match[1]) <= 908:
            continue
        row = link.find_parent(class_="dterm")
        desc = row.select_one(".topic-description") if row else None
        db.execute("""INSERT OR IGNORE INTO suivi_rangs(tid,path,description)
                      VALUES(?,?,?)""", (int(match[1]), path, desc.get_text(" ", strip=True) if desc else ""))


def baseline(forum):
    # Les Flashs manuels ne précisent pas toujours le grade d'origine.
    # Les instantanés ne remplacent jamais une transition déjà observée.
    _, source = forum.edit_roster()
    raw = unique(re.findall(r'data-pn-roster="([^"]+)"', source))
    members = [(m["pseudo"], m["rank"], m.get("profileUrl")) for m in json.loads(unquote(raw))["members"]]
    leads = forum.page("/t482-roles-de-la-direction-et-des-superviseurs")
    for title in leads.select("#main-content .postbody .content .pnd-name"):
        person = title.select_one(".pnd-who a[href]")
        grade = title.select_one("strong")
        if person and grade:
            members.append((person.get_text(strip=True), grade.get_text(strip=True), person["href"]))
    if not members:
        raise ValueError("Instantané de départ manquant")
    with forum.store:
        for name, grade, profile in members:
            remember(forum.store, "PN", name, grade)
            groupes_suivi.keep_profile(forum.store, name, profile)


def inspect_topic(forum, tid, path, description):
    from rangs_speciaux import previous_level
    doc = forum.page(path)
    match = FLASH.fullmatch(topic_path(doc))
    if not forum_is(doc, 8) or not match or int(match[1]) != tid:
        raise ValueError("Flash à vérifier")
    title = unique(doc.select("h1.page-title")).get_text(" ", strip=True)
    post = unique(doc.select("#main-content .post")[:1])
    content = post.select_one(".postbody .content")
    if not content:
        raise ValueError("Message inaccessible")
    flash = parse_flash(title, description, content)
    if not flash:
        return None
    actor = author_path(post)
    if actor != forum.tech_profile:
        groups = getattr(forum, "rangs_groups", {})
        if time.monotonic() >= getattr(forum, "rangs_expiry", 0):
            groups = forum.group_users()
            if not all(groups.get(key) for key in ("direction","supervision")):
                raise ValueError("Groupes de Supervision indisponibles")
            forum.rangs_groups = groups
            forum.rangs_expiry = time.monotonic() + 60
        if actor not in groups["direction"] | groups["supervision"]:
            LOG.warning("Flash %s : auteur à vérifier", tid)
            return None
    if flash["kind"] == "special":
        flash["previous"] = previous_level(forum, content, flash)
    return flash


def prepare(forum, tid, path, description):
    db = forum.store
    flash = inspect_topic(forum, tid, path, description)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT etat,fiche FROM suivi_rangs WHERE tid=?", (tid,)).fetchone()
        if not row or row[0] or row[1]:
            return
        change = plan(db, tid, flash) if flash else None
        if flash:
            remember(db, flash["domain"], flash["pseudo"], flash["grade"], tid)
        if change:
            # Figer le changement avant d'écrire. Après une coupure, reprendre exactement cette fiche.
            db.execute("UPDATE suivi_rangs SET fiche=?,retry=0 WHERE tid=?",
                       (json.dumps(change, ensure_ascii=False), tid))
        else:
            db.execute("UPDATE suivi_rangs SET etat=? WHERE tid=?",
                       ("sans changement" if flash else "hors suivi", tid))


def deliver(forum, tid):
    db = forum.store
    # Une tentative reste enregistrée même si le serveur s'arrête pendant l'envoi.
    with db:
        updated = db.execute("""UPDATE suivi_rangs SET essais=essais+1,retry=?
            WHERE tid=? AND fiche IS NOT NULL AND etat IS NULL AND retry<=?""",
            (time.time()+180, tid, time.time()))
        if not updated.rowcount:
            return
    with db:
        db.execute("BEGIN IMMEDIATE")
        path, data, n = db.execute("SELECT path,fiche,essais FROM suivi_rangs WHERE tid=?", (tid,)).fetchone()
        change = json.loads(data)
        pid = publish(forum, tid, path, change, exhaustive=n>1)
        groupes_suivi.open_case(db, tid, pid, change)
        db.execute("UPDATE suivi_rangs SET etat='publié',fiche=NULL WHERE tid=?", (tid,))


def cycle(forum):
    db = forum.store
    schema(db)
    with db:
        for doc in getattr(forum, "rangs_pages", []):
            discover(db, doc)
    forum.rangs_pages = []
    now = time.monotonic()
    if now >= getattr(forum, "rangs_baseline", 0):
        forum.rangs_baseline = now + 120
        try:
            baseline(forum)
            forum.rangs_baseline = now + 3600
        except Exception as exc:
            LOG.warning("Initialisation des rangs à reprendre (%s)", type(exc).__name__)
    if now < getattr(forum, "rangs_due", 0):
        return
    forum.rangs_due = now + 3
    # Un seul Flash par passage, après le traitement prioritaire des achats.
    row = db.execute("""SELECT tid,path,description,fiche,essais FROM suivi_rangs
        WHERE etat IS NULL AND retry<=? AND (fiche IS NULL OR ?)
        ORDER BY tid LIMIT 1""", (time.time(), now >= getattr(forum, "next_forum_post", 0))).fetchone()
    if not row:
        return
    tid, path, description, ready, attempts = row
    try:
        if not ready:
            prepare(forum, tid, path, description)
        if time.monotonic() >= getattr(forum, "next_forum_post", 0):
            deliver(forum, tid)
    except Exception as exc:
        with db:
            db.execute("""UPDATE suivi_rangs SET retry=?,essais=essais+1 WHERE tid=? AND etat IS NULL""",
                       (time.time()+min(1800, 40*2**min(6, attempts)), tid))
        LOG.warning("Suivi du Flash %s à reprendre (%s)", tid, type(exc).__name__)
