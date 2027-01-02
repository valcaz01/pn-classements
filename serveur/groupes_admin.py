"""Accès au seul formulaire de membres de chaque groupe autorisé. Aucun réglage du groupe."""
import re
import time
import unicodedata
from urllib.parse import parse_qs, urlsplit

from boutique_forum import SessionExpired, local, unique

NAMES = {
    1:"Administrateurs", 3:"Gradés Débutants", 4:"Gradés Intermédiaires", 5:"Gradés Confirmés",
    6:"Hauts Gradés", 7:"Supervision", 8:"Direction", 13:"Inspecteurs — Hauts gradés",
    14:"GD — Formation", 15:"GD — Opération", 16:"GI — Formation", 17:"GI — Opération",
    18:"GC — Formation", 19:"GC — Opération", 20:"GC — Inspection", 21:"HG — Formation", 22:"HG — Opération",
}
WRITABLE = frozenset(NAMES) - {1,8}


def _key(value):
    return " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFC", value).casefold()).split())


def _query(url, **required):
    obj = urlsplit(local(url))
    query = parse_qs(obj.query)
    if obj.path != "/admin/" or any(query.get(k) != [str(v)] for k,v in required.items()):
        raise ValueError("Destination d'administration incorrecte")
    return query


def _check_session(doc, expected):
    # Forumactif peut répondre 200 avec l'écran de connexion. Sur une vraie
    # fiche d'utilisateur, le champ de changement de mot de passe est normal.
    if (not doc.select_one(expected)
            and doc.select_one('form input[name=password], form input[type=password]')):
        raise SessionExpired("Reconnexion au panneau des groupes nécessaire")


def index(forum):
    if time.monotonic() < getattr(forum,"group_index_expires",0):
        return forum.group_index
    home = forum.page(forum.bank_url)
    _check_session(home, 'a[href*="sub=groups"], input[name=username_edit]')
    routes = set()
    for a in home.select('a[href*="sub=groups"]'):
        if _key(a.get_text(" ",strip=True)) == "administration des groupes":
            _query(a["href"],part="users_groups",sub="groups")
            routes.add(a["href"])
    doc = forum.page(unique(list(routes)))
    _check_session(doc, 'a[href*="mode=editgroup"]')
    links = {}
    for link in doc.select('a[href*="mode=editgroup"]'):
        q = _query(link["href"],part="users_groups",sub="groups",mode="editgroup")
        gid = int(unique(q["g"]))
        if gid in NAMES:
            links[gid] = link["href"]
    if not set(NAMES).issubset(links):
        raise ValueError("Liste de groupes incomplète")
    forum.group_index = links
    forum.group_index_expires = time.monotonic()+120
    return links


def _scan(forum, gid, target=""):
    if type(gid) is not int or gid not in NAMES:
        raise ValueError("Groupe non autorisé")
    first = index(forum)[gid]
    pages, seen = [first], {0}
    people = {}
    add_form = remove_form = None
    for url in pages:
        _query(url,part="users_groups",sub="groups",mode="editgroup",g=gid)
        doc = forum.page(url)
        _check_session(doc, 'form[name=post_user]')
        title = unique(doc.select('form[name=post] input[name=group_name]')).get("value","")
        if _key(title) != _key(NAMES[gid]):
            raise ValueError("Nom du groupe inattendu")
        form = unique(doc.select('form[name=post_user]'))
        q = _query(form["action"],part="users_groups",sub="groups",mode="editgroup")
        hidden = unique(form.select('[name=g]'))
        mode = unique(form.select('[name=mode]'))
        if (hidden.get("type")!="hidden" or mode.get("type")!="hidden"
                or mode.get("value")!="editgroup"):
            raise ValueError("Champs d'adhésion inattendus")
        if (form.get("method","").lower() != "post" or hidden.get("value") != str(gid)
                or q.get("g",[str(gid)]) != [str(gid)] or not q.get("tid")
                or form.select_one('[name=group_delete],[name=group_update]')):
            raise ValueError("Formulaire de gestion non conforme")
        if url == first:
            add_form = form
        for row in form.select("tr"):
            links = row.select('td a[href*="sub=users"][href*="mode=edit"]')
            checks = row.select('input[name="user_delete[]"]')
            if not (links or checks):
                continue
            link = unique(links)
            args = _query(link["href"],part="users_groups",sub="users",mode="edit")
            uid = unique(args["u"])
            if not re.fullmatch(r"[1-9]\d*",uid):
                raise ValueError("Profil inattendu")
            profile = "/u"+uid
            for icon in link.select("i,.group-icon"):
                icon.extract()
            name = link.get_text(strip=True)
            if not name or profile in people:
                raise ValueError("Liste des membres ambiguë")
            people[profile] = name
            if checks:
                check = unique(checks)
                if check.get("type","").lower() != "checkbox" or check.get("value") != uid:
                    raise ValueError("Case de retrait incohérente")
                if profile == target and not check.has_attr("disabled"):
                    remove_form = form
        for a in form.select('a[href*="start="]'):
            q = _query(a["href"],part="users_groups",sub="groups",mode="editgroup",g=gid)
            n = int(unique(q["start"]))
            if q.get("usersearch") or n < 0 or len(seen)>50:
                raise ValueError("Liste de groupe filtrée ou incomplète")
            if n not in seen:
                pages.append(a["href"])
                seen.add(n)
    return people, add_form, remove_form


def read(forum,gid):
    return _scan(forum,gid)[0]


def _button(form,action):
    if not form or not form.select_one(f'input[name={action}][type=submit]:not([disabled])'):
        raise ValueError("Action de groupe indisponible")
    if action == "add_user_action" and not form.select_one('input[name=useradd]:not([disabled])'):
        raise ValueError("Champ de pseudo absent")


def probe(forum,gid):
    if gid not in WRITABLE:
        return False
    try:
        _, form, _ = _scan(forum,gid)
        _button(form,"add_user_action")
        _button(form,"user_delete_action")
        return True
    except ValueError:
        return False


def ensure(forum,gid,profile,username,want):
    if (type(gid) is not int or gid not in WRITABLE or type(want) is not bool
            or not re.fullmatch(r"/u[1-9]\d*",profile) or profile in ("/u1",getattr(forum,"tech_profile",None))
            or not username or username.strip()!=username or not username.isprintable()):
        raise ValueError("Cible interdite")
    people, add, remove = _scan(forum,gid,profile)
    if any((p==profile) != (n.casefold()==username.casefold()) for p,n in people.items()):
        raise ValueError("Incohérence du nom de compte")
    if (profile in people) == want:
        return False
    form,button = (add,"add_user_action") if want else (remove,"user_delete_action")
    _button(form,button)
    changes = {"useradd":username} if want else {"user_delete[]":profile[2:]}
    omit = {e["name"] for e in form.select("[name]")} - {"g","mode",button,*changes}
    try:
        response = forum.send(form,button,changes,omit)
        if response is not None:
            _check_session(response, 'form[name=post_user]')
    except SessionExpired:
        # SessionExpired dérive de OSError. Laisser le service recréer sa
        # session, puis refaire l'inventaire avant toute nouvelle écriture.
        raise
    except (OSError,RuntimeError):
        pass  # Une réponse perdue ne prouve pas l'échec. Ne jamais renvoyer en aveugle.
    updated = read(forum,gid)
    if (profile in updated) != want or (want and updated[profile].casefold()!=username.casefold()):
        raise RuntimeError("Modification non confirmée")
    return True
