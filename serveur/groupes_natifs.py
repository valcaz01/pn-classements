"""Lecture et mise en conformité d'une seule adhésion via le formulaire Forumactif."""
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from boutique_forum import local, unique


GROUPS = {
    3: "/g3-grades-debutants", 4: "/g4-grades-intermediaires", 5: "/g5-grades-confirmes",
    6: "/g6-hauts-grades", 7: "/g7-supervision", 8: "/g8-direction", 9: "/g9-non-grade",
    10: "/g10-pole-formation", 11: "/g11-pole-operation", 12: "/g12-pole-inspection",
    13: "/g13-inspecteurs-hauts-grades", 14: "/g14-gd-formation", 15: "/g15-gd-operation",
    16: "/g16-gi-formation", 17: "/g17-gi-operation", 18: "/g18-gc-formation",
    19: "/g19-gc-operation", 20: "/g20-gc-inspection", 21: "/g21-hg-formation",
    22: "/g22-hg-operation", 23: "/g23-animation", 24: "/g24-vip", 25: "/g25-igpn",
    26: "/g26-chef-dequipe",
}
_WRITABLE = frozenset((*range(3, 8), *range(13, 23)))
_PROFILE = re.compile(r"/u[1-9]\d*")


def _slug(text):
    plain = unicodedata.normalize("NFKD", text.casefold())
    return re.sub("[^a-z0-9]+", "-", "".join(c for c in plain if not unicodedata.combining(c))).strip("-")


def _name(link):
    # Les icônes de groupe sont parfois incluses dans le lien du pseudo.
    for icon in link.select("i, .group-icon"):
        icon.extract()
    return " ".join(link.get_text().split())


def _destination(action, path):
    dest = urlsplit(local(action))
    return dest.path == path and (not dest.query or re.fullmatch(r"start=\d+", dest.query))


def _page_form(main, gid):
    path = GROUPS[gid]
    titles = main.select("h1.page-title")
    if titles and not ("-" + _slug(unique(titles).get_text(" "))).endswith("-" + path.split("-", 1)[1]):
        raise ValueError("Titre du groupe inattendu")
    forms = [f for f in main.select("form") if f.select_one("table.table1") and
             f.select_one('[name="g"], [name="add"], [name="remove"]') and not f.select_one('[name="groupstatus"]')]
    if forms:
        form = unique(forms)
        if (not _destination(form.get("action", ""), path)
                or unique(form.select('[name="g"]')).get("value") != str(gid)):
            raise ValueError("Le formulaire ne correspond pas au groupe demandé")
        return form
    if not titles:
        raise ValueError("Groupe non identifiable")
    return None


def _rows(main):
    for table in main.select("table.table1"):
        section = ""
        for row in table.select("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) == 1:
                section = _slug(cells[0].get_text(" "))
                if section == "membres-du-groupe":
                    yield None, "", False, row
                continue
            if section not in ("moderateur-du-groupe", "moderatrice-du-groupe", "membres-du-groupe"):
                continue
            links = [(a["href"].rstrip("/"), _name(a)) for a in row.select('td a[href^="/u"]')
                     if _PROFILE.fullmatch(a["href"].rstrip("/"))]
            if not links:
                if row.select_one('[name="members[]"]'):
                    raise ValueError("Profil du groupe manquant")
                continue
            profile, username = unique(list({pair for pair in links if pair[1]}))
            yield profile, username, section != "membres-du-groupe", row


def _scan(forum, gid, target=None):
    if type(gid) is not int or gid not in GROUPS:
        raise ValueError("Groupe non autorisé")
    path = GROUPS[gid]
    pages = [path]
    members, moderators = {}, set()
    first = selected = None
    for url in pages:
        main = unique(forum.page(url).select("#main-content"))
        form = _page_form(main, gid)
        if url == path:
            first = form
        listed = False
        for profile, username, moderator, row in _rows(main):
            if profile is None:
                listed = True
                continue
            if members.setdefault(profile, username) != username:
                raise ValueError("Pseudo incohérent dans le groupe")
            if moderator:
                moderators.add(profile)
            elif profile == target and form and row.find_parent("form") is form:
                box = row.select('input[type="checkbox"][name="members[]"]:not([disabled])')
                if len(box) == 1 and box[0].get("value") == target[2:]:
                    selected = form
        if not listed:
            raise ValueError("Liste des membres inaccessible")
        for link in main.select(".pagination a[href]"):
            raw = link["href"].strip()
            if not raw or raw.casefold().startswith(("javascript:", "#")):
                continue
            href = urljoin(path, raw)
            if not _destination(href, path):
                raise ValueError("Pagination du groupe inattendue")
            query = urlsplit(href).query
            dest = path + "?" + query if query and query != "start=0" else path
            if dest not in pages:
                if len(pages) >= 50:
                    raise ValueError("Liste du groupe incomplète")
                pages.append(dest)
    return members, moderators, first, selected


def read(forum, gid):
    """Membres et modérateur, indexés par le chemin stable /uN."""
    return _scan(forum, gid)[0]


def _check(form, gid, button):
    if (form is None or form.get("method", "").lower() != "post"
            or not _destination(form.get("action", ""), GROUPS[gid])):
        raise ValueError("Formulaire de gestion du groupe inaccessible")
    for key in ("g", "tid"):
        field = unique(form.select(f'[name="{key}"]'))
        if (field.get("type") != "hidden" or field.has_attr("disabled") or not field.get("value")
                or (key == "g" and field["value"] != str(gid))):
            raise ValueError("Champ de contrôle du groupe invalide")
    submit = unique(form.select(f'[name="{button}"]'))
    if submit.get("type") != "submit" or submit.has_attr("disabled"):
        raise ValueError("Action de groupe indisponible")
    if button == "add":
        field = unique(form.select('[name="username"]'))
        if field.name != "input" or field.get("type", "text") != "text" or field.has_attr("disabled"):
            raise ValueError("Champ d’ajout du membre inaccessible")


def probe(forum, gid):
    """Vérifie les deux commandes de gestion accessibles au compte courant, sans envoi."""
    if type(gid) is not int or gid not in _WRITABLE:
        return False
    try:
        _, _, form, _ = _scan(forum, gid)
        _check(form, gid, "add")
        _check(form, gid, "remove")
    except ValueError:
        return False
    return True


def _send(forum, form, button, changes):
    # Aucun autre membre coché, champ de statut ou action étrangère ne doit être envoyé.
    remove = {e["name"] for e in form.select("[name]")} - {"g", "tid", button, *changes}
    return forum.send(form, button, changes, remove)


def _confirm(forum, result, gid, action, uid, username):
    buttons = result.select('form [name="confirm"]') if result is not None else []
    if not buttons:
        return
    form = unique(buttons).find_parent("form")
    _check(form, gid, "confirm")
    values = {}
    for field in form.select('[name]'):
        name = field["name"]
        if name in ("g", "tid", "confirm", "cancel"):
            continue
        if (name not in ("members[]", "u", "user_id", "mode", action, "username")
                or field.get("type") != "hidden" or name in values):
            raise ValueError("Confirmation de groupe inattendue")
        values[name] = field.get("value", "")
    ids = [values[k] for k in ("members[]", "u", "user_id") if k in values]
    if (ids != [uid] or values.get("username", username) != username
            or values.get("mode", action if action in values else "") != action):
        raise ValueError("Cible ou opération de confirmation différente")
    _send(forum, form, "confirm", values)


def ensure(forum, gid, profile, username, want):
    """Retourne True après un changement vérifié, False si déjà conforme. Jamais de renvoi à l'aveugle."""
    if (type(gid) is not int or gid not in _WRITABLE or type(want) is not bool
            or not isinstance(profile, str) or not _PROFILE.fullmatch(profile)
            or not isinstance(username, str) or not username or username.strip() != username
            or not username.isprintable()):
        raise ValueError("Demande de modification de groupe invalide")
    members, moderators, first, selected = _scan(forum, gid, profile)
    if any((p == profile) != (n.casefold() == username.casefold()) for p, n in members.items()):
        raise ValueError("Profil et pseudo du groupe incompatibles")
    if (profile in members) == want:
        return False
    if profile in moderators:
        raise ValueError("Retrait du modérateur du groupe interdit")
    form, action = (first, "add") if want else (selected, "remove")
    _check(form, gid, action)
    changes = {"username": username} if want else {"members[]": profile[2:]}
    try:
        result = _send(forum, form, action, changes)
        _confirm(forum, result, gid, action, profile[2:], username)
    except (OSError, RuntimeError):
        # Une coupure après le POST ne permet pas de savoir si le forum l'a déjà traité.
        pass
    after = read(forum, gid)
    if (profile in after) != want or (want and after[profile].casefold() != username.casefold()):
        raise RuntimeError("Modification du groupe non confirmée après relecture")
    return True
