"""Identité d'un gradé PN pour le suivi des groupes, en lecture seule.

Les appels reçoivent un Flash analysé par rangs_flash puis enrichi par plan().
Une source ambiguë, inaccessible ou contradictoire doit interrompre le traitement.
Animation, IGPN et Direction ne sont pas des destinations automatiques.
"""
import json
import re
from urllib.parse import parse_qs, unquote, urlsplit

import primes_podium
from boutique_flash import forum_is, topic_path
from boutique_forum import local, unique
from rangs_flash import _grade, rank


_LEADS = "/t482-roles-de-la-direction-et-des-superviseurs"
_TIERS = {"Gradé débutant", "Gradé intermédiaire", "Gradé confirmé", "Haut gradé", "Supervision"}
_POLES = {"formation": "Formation", "opération": "Opération", "operation": "Opération",
          "inspection": "Inspection"}
_PROFILE = re.compile(r"(?:https://(?:www\.pn-rpg\.fr|pn-rpg\.fr|pn-rpg\.forumactif\.com))?(/u[1-9][0-9]*)/?")


def _profile(value):
    match = _PROFILE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Identifiant de profil PN invalide")
    return match[1]


def _name(value):
    if not isinstance(value, str) or not value.strip() or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError("Pseudo absent ou invalide")
    return value.strip()


def _pole(value):
    if value == "":
        return ""
    if isinstance(value, str) and value.strip().casefold() in _POLES:
        return _POLES[value.strip().casefold()]
    raise ValueError("Pôle PN inconnu")


def _roster(forum):
    # edit_roster vérifie l'identifiant du message avant d'en retourner le source.
    _, source = forum.edit_roster()
    raw = unique(re.findall(r'data-pn-roster="([^"]+)"', source))
    data = json.loads(unquote(raw))
    members = data.get("members") if isinstance(data, dict) else None
    if not isinstance(members, list) or not members:
        raise ValueError("Liste des gradés illisible")
    for row in members:
        if not isinstance(row, dict):
            raise ValueError("Fiche de gradé illisible")
        grade, tier = _grade(row.get("rank"))
        if tier not in _TIERS and tier != "Direction":
            raise ValueError("Grade inconnu dans les effectifs")
        yield dict(pseudo=_name(row.get("pseudo")), profile=_profile(row.get("profileUrl")),
                   grade=grade, pole=_pole(row.get("pole", "")))


def _leadership(forum):
    doc = forum.page(_LEADS)
    if not forum_is(doc, 7) or topic_path(doc) != _LEADS:
        raise ValueError("Sujet de l'encadrement non confirmé")
    first = unique(doc.select("#main-content .post")[:1])
    roster = unique(first.select(".postbody .content #pn-dir"))
    if not roster.select_one(".pnd-sup .pnd-name, [data-pnd-pole] .pnd-name"):
        raise ValueError("Liste de la Supervision manquante")
    if any(len(card.select(".pnd-name")) != 1 for card in roster.select(".pnd-card")):
        raise ValueError("Fiche d'encadrement incomplète")
    for title in roster.select(".pnd-name"):
        grade, tier = _grade(unique(title.find_all("strong", recursive=False)).get_text(strip=True))
        if tier not in ("Supervision", "Direction"):
            raise ValueError("Fonction d'encadrement inconnue")
        card = title.find_parent(class_="pnd-card")
        who = unique(title.select("small"))
        if not who.select_one("a"):
            # Le modèle de secours « autres superviseurs » est rempli côté
            # navigateur depuis le registre t13. Il peut être vide côté serveur.
            if card and card.has_attr("data-pnd-autres") and not who.get_text(strip=True):
                continue
            if who.get_text(strip=True).casefold() in (
                    "en attente de nomination", "aucun titulaire actif référencé pour le moment."):
                continue
        link = unique(title.select(".pnd-who a[href]"))
        pseudo = _name(link.get_text(strip=True))
        details = who.get_text(" ", strip=True).removeprefix(pseudo)
        parts = [s.strip() for s in details.split("·") if s.strip()]
        poles = [_pole(s) for s in parts if s.casefold() in _POLES]
        if card and card.has_attr("data-pnd-pole"):
            poles.append(_pole(card["data-pnd-pole"]))
        pole = unique(list(set(poles))) if poles or tier == "Supervision" else ""
        yield dict(pseudo=pseudo, profile=_profile(link["href"]), grade=grade, pole=pole)


def _lookup(forum, change, known=""):
    if change.get("domain") != "PN":
        raise ValueError("Ce parcours ne relève pas des groupes PN")
    key = _name(change.get("pseudo")).casefold()
    normal, leads = list(_roster(forum)), list(_leadership(forum))
    if not leads:
        raise ValueError("Encadrement vide ou incomplet")
    matches = []
    for rows in (normal, leads):
        found = [r for r in rows if r["pseudo"].casefold() == key]
        if found:
            matches.append(unique(found))
    # Le registre technique t13 peut conserver des fiches d'encadrement.
    # Un doublon cohérent ne donne jamais deux comptes à traiter.
    ids = {m["profile"] for m in matches}
    if known:
        ids.add(known)
    if len(ids) > 1 or any(r["profile"] in ids and r["pseudo"].casefold() != key
                           for r in normal + leads):
        raise ValueError("Profil et pseudo discordants dans les effectifs")
    if not matches:
        return None
    row = matches[-1]
    tier = rank(row["grade"])
    if tier in ("Supervision", "Direction") and row not in leads:
        raise ValueError("Encadrement absent de la liste officielle")
    if len(matches) > 1 and (rank(matches[0]["grade"]) != tier or
                             (tier != "Direction" and matches[0]["pole"] != row["pole"])):
        raise ValueError("Les deux listes ne concordent pas")
    return row


def snapshot(forum, change):
    """Fiche {profile, pole, grade, pseudo} à l'instant de la lecture, ou None si absent.

    Seule la lecture intégrale des deux listes PN peut constater une absence.
    Cette observation seule n'autorise aucun retrait de groupe.
    """
    return _lookup(forum, change)


def _username(forum, profile, pseudo):
    doc = forum.page(profile)
    # Les profils ModernBB ne donnent pas de lien canonical. Le lien d'édition
    # natif permet de vérifier l'UID sans ouvrir ni modifier la fiche admin.
    ids = set()
    for a in doc.select('a[href*="part=users_groups"]'):
        dest = urlsplit(local(a["href"]))
        query = parse_qs(dest.query, keep_blank_values=True)
        if dest.path == "/admin/" and all(query.get(k) == [v] for k, v in
                {"part": "users_groups", "sub": "users", "mode": "edit"}.items()):
            ids.add(unique(query.get("u", [])))
    if ids != {profile[2:]}:
        raise ValueError("Identifiant de la fiche forum non confirmé")
    habbo = unique(doc.select("#field_id2 dd")).get_text(strip=True)
    title = unique(doc.select("title")).get_text(strip=True)
    if habbo.casefold() != pseudo.casefold() or not title.startswith("Profil - "):
        raise ValueError("Le profil ne confirme pas le pseudo Habbo")
    return _name(title.removeprefix("Profil - "))


def resolve(forum, change, known_profile=""):
    """Retourne (profil /uN, nom de compte Forumactif, pôle) ou échoue sans écrire.

    known_profile est l'UID de confiance déjà rattaché à ce Flash ou à l'effectif.
    Un départ exige l'ancien rang et l'absence du pseudo ET de ce profil dans
    les deux listes. Sans UID, seule la recherche exacte contrôlée du podium
    peut identifier un ancien membre. Pour les actifs, l'effectif fait foi.
    """
    if change.get("domain") != "PN":
        raise ValueError("Parcours manuel")
    pseudo = _name(change.get("pseudo"))
    dest = rank(change.get("grade"))
    pole = _pole(change.get("pole", ""))
    profile = _profile(known_profile) if known_profile else ""
    if change.get("kind") == "exit":
        if dest != "Civil" or rank(change.get("previous")) not in _TIERS:
            raise ValueError("Départ sans ancien rang PN confirmé")
        if not profile:
            try:
                profile = _profile(primes_podium.resolve(forum, pseudo))
            except primes_podium.Unidentified as exc:
                raise ValueError("Compte de l'ancien gradé non identifié") from exc
        if _lookup(forum, change, profile) is not None:
            raise ValueError("Le gradé figure encore dans l'effectif")
    else:
        if dest not in _TIERS:
            raise ValueError("Rang non automatisé")
        row = _lookup(forum, change, profile)
        if not row or rank(row["grade"]) != dest:
            raise ValueError("Le rang du Flash n'est pas confirmé dans l'effectif")
        if not row["pole"] or (pole and pole != row["pole"]):
            raise ValueError("Pôle absent ou différent du Flash")
        profile, pole = row["profile"], row["pole"]
    return profile, _username(forum, profile, pseudo), pole
