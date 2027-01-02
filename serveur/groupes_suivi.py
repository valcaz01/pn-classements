"""Application limitée aux accès PN, sur demande d'un responsable dans la notice privée."""
from datetime import datetime
from html import escape
import json
import logging
import re
import time
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from boutique_flash import edit_form, forum_is, topic_path
from boutique_forum import SessionExpired, author_path, unique
from boutique_pe import PARIS
from rangs_flash import rank
import groupes_admin
import groupes_identite

LOG = logging.getLogger("pn.groupes")
LEVEL = {"Gradé débutant":3, "Gradé intermédiaire":4, "Gradé confirmé":5,
         "Haut gradé":6, "Supervision":7}
ACCESS = {
    "Formation": {3:14, 4:16, 5:18, 6:21},
    "Opération": {3:15, 4:17, 5:19, 6:22},
    "Inspection": {5:20, 6:13},
}
MANAGED = set(LEVEL.values()) | {g for levels in ACCESS.values() for g in levels.values()}
NAME = {3:"GD", 4:"GI", 5:"GC", 6:"HG", 7:"Supervision"}
LABEL = {**NAME, **{g:f"{NAME[level]} {pole}" for pole, levels in ACCESS.items() for level, g in levels.items()}}
COMMAND = re.compile(r"pn-appliquer-t([1-9]\d*)-p([1-9]\d*)-u([1-9]\d*)")
UID = re.compile(r"/u[1-9]\d*")


class Blocked(ValueError):
    """Explication courte utilisable sur la fiche, sans données techniques privées."""


def management(change):
    before, after = rank(change["previous"]), rank(change["grade"])
    if (change["domain"] != "PN" or "Direction" in (before, after)
            or after not in (*LEVEL, "Civil") or before == after):
        return "manuel"
    return "supervision" if "Supervision" in (before, after) else "pn"


def desired(change, pole):
    if management(change) == "manuel":
        raise Blocked("Ce changement doit être traité manuellement.")
    target = rank(change["grade"])
    if target == "Civil":
        return set()
    level = LEVEL[target]
    groups = set(range(3, level + 1))
    if level != 7:
        specific = ACCESS.get(pole, {}).get(level)
        if not specific:
            raise Blocked("Vérifiez le rang et le pôle dans les effectifs.")
        groups.add(specific)
    return groups


def apply_groups(forum, change, known_profile, actor):
    """La réponse ne fournit ni groupe, ni pseudo, ni droit à accorder."""
    mode = management(change)
    if mode == "manuel" or not UID.fullmatch(actor) or actor == forum.tech_profile:
        raise Blocked("Demande non autorisée.")
    directions = groupes_admin.read(forum, 8)
    supervision = groupes_admin.read(forum, 7)
    if actor not in directions and (actor not in supervision or mode == "supervision"):
        raise Blocked("Seul un responsable habilité peut appliquer ces groupes.")
    name = directions.get(actor) or supervision[actor]
    try:
        profile, username, pole = groupes_identite.resolve(forum, change, known_profile)
    except ValueError as exc:
        raise Blocked("Le compte ou le rang ne correspond pas encore aux effectifs. Vérifiez la liste.") from exc
    if (not UID.fullmatch(profile) or known_profile and known_profile != profile or
            profile in (actor, forum.tech_profile, "/u1") or profile in directions or
            profile in groupes_admin.read(forum, 1)):
        raise Blocked("Compte protégé ou auto-attribution interdite.")
    if profile in supervision and mode != "supervision":
        raise Blocked("Ce compte est déjà dans la Supervision. Intervention de la Direction nécessaire.")
    target = desired(change, pole)
    previous = {7} if profile in supervision else set()
    for gid in sorted(MANAGED - {7}):
        entries = groupes_admin.read(forum, gid)
        if profile in entries:
            if entries[profile].casefold() != username.casefold():
                raise Blocked("Le pseudo du profil a changé. Vérifiez son identité.")
            previous.add(gid)
    add, remove = sorted(target - previous), sorted(previous - target, reverse=True)
    if 7 in add + remove and (mode != "supervision" or actor not in directions):
        raise Blocked("La Direction doit valider les changements de Supervision.")
    if add or remove:
        # Relire les données après l'inventaire des groupes, avant toute écriture.
        if (groupes_identite.resolve(forum, change, profile) != (profile, username, pole)
                or actor not in groupes_admin.read(forum, 8 if actor in directions else 7)):
            raise Blocked("La liste ou les droits ont changé. Vérifiez la fiche.")
        # Les accès confidentiels de l'ancien pôle sont fermés avant d'ouvrir les nouveaux.
        for gid in remove + add:
            groupes_admin.ensure(forum, gid, profile, username, gid in target)
    # ensure relit chaque groupe modifié. Les autres ont déjà été contrôlés ci-dessus.
    summary = []
    if remove:
        summary.append("Retrait : " + ", ".join(LABEL[x] for x in remove))
    if add:
        summary.append("Ajout : " + ", ".join(LABEL[x] for x in add))
    if not summary:
        summary.append("Accès déjà conformes")
    return name, " · ".join(summary)


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rang_profils(
        nom TEXT PRIMARY KEY, profil TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS groupes_suivi(
        tid INTEGER PRIMARY KEY, carte INTEGER UNIQUE NOT NULL, nom TEXT NOT NULL, fiche TEXT NOT NULL,
        profil TEXT NOT NULL, commande INTEGER NOT NULL DEFAULT 0, auteur TEXT, statut TEXT DEFAULT 'ouvert',
        retour TEXT, signature TEXT, bail REAL NOT NULL DEFAULT 0)""")


def keep_profile(db, name, profile):
    url = urlsplit(profile or "")
    path = url.path.rstrip("/")
    if not UID.fullmatch(path) or url.netloc not in ("", "www.pn-rpg.fr","pn-rpg.fr","pn-rpg.forumactif.com"):
        return
    db.execute("""INSERT INTO rang_profils(nom,profil) VALUES(?,?)
                   ON CONFLICT(nom) DO UPDATE SET profil=excluded.profil""",
               (name.strip().casefold(), path))


def open_case(db, tid, card, change):
    if management(change) == "manuel":
        return
    name = change["pseudo"].strip().casefold()
    known = db.execute("SELECT profil FROM rang_profils WHERE nom=?", (name,)).fetchone()
    db.execute("""INSERT OR IGNORE INTO groupes_suivi(tid,carte,nom,fiche,profil)
                  VALUES(?,?,?,?,?)""", (tid, card, name, json.dumps(change, ensure_ascii=False),
                                          known[0] if known else ""))


def original(node):
    return not (node.find_parent(["q","blockquote","code","pre"]) or
                node.find_parent(class_=re.compile("^(quote|quotecontent|codebox|signature|spoiler)$")))


def commands(doc):
    """Un clic doit créer une vraie réponse du responsable, jamais une citation ou une signature."""
    for post in doc.select("#main-content .post[id]"):
        pid = re.fullmatch(r"p([1-9]\d*)", post["id"])
        body = post.select_one(".postbody .content")
        if not pid or not body:
            continue
        nodes = body.select('div[id^="pn-appliquer-"]')
        if len(nodes) != 1 or not original(nodes[0]):
            continue
        token = COMMAND.fullmatch(nodes[0]["id"])
        if not token or int(pid[1]) <= int(token[2]):
            continue
        if (" ".join(body.get_text(" ", strip=True).split()) !=
                "Demande de mise à jour des groupes · Voir la fiche"):
            continue
        links = nodes[0].select("a[href]")
        if len(links) != 1 or links[0]["href"] != f"/viewtopic?p={token[2]}#{token[2]}":
            continue
        try:
            actor = author_path(post)
        except ValueError:
            continue
        if actor == "/u"+token[3]:
            yield int(pid[1]), int(token[1]), int(token[2]), actor


def check_page(doc):
    import suivi_rangs
    if not forum_is(doc,16) or not suivi_rangs.PAGE.fullmatch(topic_path(doc)):
        raise ValueError("Notice privée attendue")


def read_commands(forum):
    import suivi_rangs
    db = forum.store
    first = suivi_rangs.register(forum)
    # Les réponses arrivent à la fin. Relire les pages précédentes jusqu'à la dernière relève.
    offset = lambda p: int((re.search(r"p(\d+)-",p) or [None, "0"])[1])
    todo, seen = {suivi_rangs.NOTICE}, set()
    latest = getattr(forum, "groupes_latest", 0)
    maximum = latest
    while todo:
        path = max(todo,key=offset)
        todo.remove(path)
        doc = first if path == suivi_rangs.NOTICE else forum.page(path)
        check_page(doc)
        seen.add(path)
        ids = [int(p["id"][1:]) for p in doc.select("#main-content .post[id]") if re.fullmatch("p[0-9]+",p["id"])]
        maximum = max([maximum] + ids)
        with db:
            for cmd, tid, card, actor in sorted(commands(doc)):
                db.execute("""UPDATE groupes_suivi SET commande=?,auteur=?,statut='demandé',retour=NULL,
                           signature=NULL,bail=0 WHERE tid=? AND carte=? AND commande<? AND statut='ouvert'""",
                           (cmd,actor,tid,card,cmd))
        if path != suivi_rangs.NOTICE and (not ids or min(ids)<=latest):
            break
        for link in doc.select(".pagination a[href]"):
            dest = urlsplit(link["href"]).path
            if suivi_rangs.PAGE.fullmatch(dest) and dest not in seen:
                todo.add(dest)
    forum.groupes_latest = maximum


def _source(forum, tid, card, change):
    # Le message d'origine doit toujours être la fiche du bot dans le bon sujet.
    doc = forum.page("/viewtopic?p="+str(card))
    check_page(doc)
    post = unique(doc.select(f'#main-content .post#p{card}'))
    if author_path(post) != forum.tech_profile:
        raise ValueError("Auteur de la fiche incohérent")
    form = edit_form(forum,post,str(card))
    source = unique(form.select("textarea[name=message]")).get_text()
    if any(n.get("value")!="908" for n in form.select("input[name=t]")):
        raise ValueError("Destination d'édition inattendue")
    key = f"pn-rang-t{tid}"
    root = unique(BeautifulSoup(source,"html.parser").select("div.pn-rang-card"))
    if (root.get("id") != key or root.get("data-pn-bot") != forum.tech_profile or
            root.get("data-pn-gestion") != management(change) or
            root.get("data-pn-nom") != change["pseudo"] or
            root.get("data-pn-cible") != rank(change["grade"])):
        raise ValueError("L'identité de la fiche a changé")
    fields = {k: unique(root.select(f"span#{key}-{k}")).get_text(strip=True)
              for k in ("forum","habbo","info","etat")}
    return form, source, fields


def _replace(source, key, text):
    tag = re.compile(r'(<span\b(?=[^>]*\sid=["\']'+re.escape(key)+r'["\'])[^>]*>)[^<]*(</span>)',re.I)
    safe = escape(text).replace("[","&#91;").replace("]","&#93;")
    new, count = tag.subn(lambda m:m[1]+safe+m[2],source)
    if count!=1:
        raise ValueError("Zone d'édition de la fiche ambiguë")
    return new


def update(forum,tid,card,change,info,signature=""):
    form, source, fields = _source(forum, tid, card, change)
    target = signature or "À confirmer"
    if fields["info"] == info and fields["forum"] == target:
        return
    if fields["forum"] != "À confirmer" and fields["forum"] != target:
        raise ValueError("Fiche déjà modifiée")
    key = f"pn-rang-t{tid}-"
    result = _replace(source, key+"info", info)
    if signature:
        result = _replace(result,key+"forum",signature)
        etat = "1/2 · En cours" if fields["habbo"]=="À confirmer" else "2/2 · Terminé"
        result = _replace(result,key+"etat",etat)
    forum.send(form,"post",{"message":result,"disable_smilies":"on"},remove=("disable_html","preview","attach_sig"))
    _, _, after = _source(forum,tid,card,change)
    if (after["info"]!=info or after["forum"]!=target or
            fields["habbo"]!="À confirmer" and fields["habbo"]!=after["habbo"]):
        raise RuntimeError("Réponse de la fiche à contrôler")


def verify_flash(forum, tid, change):
    import suivi_rangs
    db = forum.store
    path, desc = db.execute("SELECT path,description FROM suivi_rangs WHERE tid=?", (tid,)).fetchone()
    reread = suivi_rangs.inspect_topic(forum,tid,path,desc)
    if (not reread or any(reread[k]!=change[k] for k in ("domain","pseudo","grade","kind","pole"))
            or reread["previous"] and reread["previous"]!=change["previous"]):
        raise Blocked("Le Flash a changé depuis la création de cette fiche.")
    if db.execute("SELECT 1 FROM groupes_suivi WHERE nom=? AND tid>?",
                  (change["pseudo"].strip().casefold(),tid)).fetchone():
        raise Blocked("Une fiche plus récente existe pour ce membre.")


def process(forum, row):
    tid,card,data,known,cmd,actor,stage,info,signature = row
    db = forum.store
    change = json.loads(data)
    if stage == "demandé":
        # Vérifier la réponse signée à nouveau, même après redémarrage.
        req = forum.page("/viewtopic?p="+str(cmd))
        check_page(req)
        if (cmd,tid,card,actor) not in commands(req):
            raise Blocked("La demande n’est plus disponible.")
        step = "Lecture des groupes Direction et Supervision impossible."
        try:
            if management(change)=="manuel":
                raise Blocked("Traitement manuel uniquement.")
            if actor not in groupes_admin.read(forum,8) and (
                    management(change)=="supervision" or actor not in groupes_admin.read(forum,7)):
                raise Blocked("Ce changement nécessite un responsable habilité.")
            step = "Impossible de relire le Flash ou de contrôler son auteur."
            verify_flash(forum,tid,change)
            step = "Impossible de confirmer la mise à jour de la fiche."
            update(forum,tid,card,change,"En cours · Vérification des groupes du forum…")
            step = "Modification des groupes non confirmée. Vérifiez les accès avant de réessayer."
            name, detail = apply_groups(forum,change,known,actor)
            stamp = datetime.now(PARIS).strftime("%d/%m/%Y à %H:%M")
            signature = f"Confirmé par {name} le {stamp}"
            info = "Groupes vérifiés · "+detail
        except Blocked as exc:
            signature, info = "", f"À vérifier · {exc} (demande n°{cmd})"
        except SessionExpired:
            raise
        except Exception as exc:
            LOG.warning("Flash %s, demande %s : %s (%s)",tid,cmd,step,type(exc).__name__)
            signature, info = "", f"À vérifier · {step} (demande n°{cmd})"
        with db:
            db.execute("UPDATE groupes_suivi SET statut='retour',retour=?,signature=? WHERE tid=?",
                       (info,signature,tid))
    # Les reprises de cette étape éditent seulement la fiche, sans rejouer les changements.
    update(forum,tid,card,change,info,signature)
    with db:
        db.execute("UPDATE groupes_suivi SET statut=?,bail=0 WHERE tid=?",
                   ("terminé" if signature else "ouvert",tid))


def cycle(forum):
    db = forum.store
    if not db.execute("SELECT 1 FROM groupes_suivi WHERE statut!='terminé' LIMIT 1").fetchone():
        return
    now = time.monotonic()
    if now < getattr(forum,"group_poll",0):
        return
    forum.group_poll = now + 8
    if not db.execute("SELECT 1 FROM groupes_suivi WHERE statut IN ('demandé','retour') AND bail<=?",
                      (time.time(),)).fetchone():
        read_commands(forum)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT tid,carte,fiche,profil,commande,auteur,statut,retour,signature
                            FROM groupes_suivi WHERE statut IN ('demandé','retour') AND bail<=?
                            ORDER BY commande LIMIT 1""",(time.time(),)).fetchone()
        if not row:
            return
        db.execute("UPDATE groupes_suivi SET bail=? WHERE tid=?", (time.time()+300,row[0]))
    try:
        process(forum,row)
    except SessionExpired:
        # Conserver la commande signée. Au premier échec on prépare le texte
        # de secours sans le publier. Au second, seule la fiche sera éditée.
        # Une confirmation déjà enregistrée en phase retour reste intacte.
        tid, cmd = row[0], row[4]
        failure = ("À vérifier · Connexion du service interrompue malgré une reconnexion. "
                   f"Contrôlez les accès avant de réessayer (demande n°{cmd}).")
        with db:
            db.execute("""UPDATE groupes_suivi SET
                       statut=CASE WHEN statut='demandé' AND retour IS NOT NULL THEN 'retour' ELSE statut END,
                       retour=COALESCE(retour,?), bail=?
                       WHERE tid=? AND commande=? AND statut IN ('demandé','retour')""",
                       (failure,time.time()+10,tid,cmd))
        LOG.warning("Session interrompue pour le Flash %s, demande %s",tid,cmd)
        raise
    except Exception as exc:
        LOG.warning("Confirmation du Flash %s à reprendre (%s)",row[0],type(exc).__name__)
        with db:
            if isinstance(exc,Blocked):
                db.execute("UPDATE groupes_suivi SET statut='ouvert',bail=0 WHERE tid=?", (row[0],))
            else:
                db.execute("UPDATE groupes_suivi SET bail=? WHERE tid=?", (time.time()+45,row[0]))
