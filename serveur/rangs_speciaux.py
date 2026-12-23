"""Vérifie le palier précédent d'un Flash Animation ou IGPN, sans stocker la notation."""
from datetime import date, timedelta
import json
import re
from urllib.parse import urlsplit

from boutique_flash import forum_is, topic_path
from boutique_forum import author_path, local, unique


_FORUMS = {54: ("Animation", "/f54-notations-animateurs"), 64: ("IGPN", "/f64-notations-igpn")}
_LEVELS = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII")
_KEY = re.compile(r"(54|64)-(\d{4}-\d{2}-\d{2})-([1-9]\d*)")
_IGNORE = re.compile(r"^(quote|quotecontent|codebox|signature)$")


def _original(node):
    return not node.find_parent(["blockquote", "q", "code"]) and not node.find_parent(class_=_IGNORE)


def _weekly_pages(forum, fid, start):
    # La liste elle-même n'est jamais paginée. Seul le sujet exact peut être ouvert.
    path = _FORUMS[fid][1]
    listing = forum.page(path)
    if topic_path(listing) != path:
        raise ValueError("Rubrique de notation inaccessible")
    title = f"Notes de la semaine du {start:%d/%m/%y} au {start + timedelta(days=6):%d/%m/%y}"
    links = {urlsplit(local(a["href"])).path for a in listing.select("#main-content a.topictitle[href]")
             if " ".join(a.get_text().split()).casefold() == title.casefold()}
    if not links:
        raise RuntimeError("Sujet de la semaine pas encore disponible")
    first = unique(list(links))
    match = re.fullmatch(r"(/t[1-9]\d*)(-[\w-]+)", first)
    if not match:
        raise ValueError("Lien du sujet de notation invalide")
    page = re.compile(rf"{match[1]}(?:p\d+)?{re.escape(match[2])}")
    todo, seen = [first], {first}
    for path in todo:
        doc = forum.page(path)
        if not forum_is(doc, fid) or topic_path(doc) not in (path, first):
            raise ValueError("Sujet de notation incohérent")
        yield doc
        for link in doc.select("#main-content .pagination a[href]"):
            if link.find_parent(class_="post"):
                continue
            dest = urlsplit(local(link["href"])).path
            if page.fullmatch(dest) and dest not in seen:
                seen.add(dest)
                todo.append(dest)


def _level(value):
    level = value.get("level") if isinstance(value, dict) else None
    if type(level) is not int or not 1 <= level <= len(_LEVELS):
        raise ValueError("Palier de notation invalide")
    return "Palier " + _LEVELS[level - 1]


def previous_level(forum, content, flash):
    """Renvoie le palier précédant cette révision. Une fiche en cours doit être relue plus tard."""
    marks = [m for m in content.select("[data-pn-special-flash]") if _original(m)]
    if not marks:
        return ""
    mark = unique(marks)
    key, revision = mark["data-pn-special-flash"], mark.get("data-revision", "")
    match = _KEY.fullmatch(key)
    if not match or not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", revision):
        raise ValueError("Identifiants du Flash spécial invalides")
    fid, week, person = int(match[1]), match[2], match[3]
    start = date.fromisoformat(week)
    if start.weekday() != 5 or flash.get("kind") != "special" or flash.get("domain") != _FORUMS[fid][0]:
        raise ValueError("Semaine ou pôle du Flash incohérent")

    for doc in _weekly_pages(forum, fid, start):
        rows = [r for r in doc.select("#main-content .post .postbody .content [data-pn-weekly]")
                if _original(r) and (r["data-pn-weekly"] == revision or
                                     (r.get("data-person") == person and r.get("data-week") == week))]
        if not rows:
            continue
        row = unique(rows)
        if row["data-pn-weekly"] != revision:
            raise RuntimeError("Révision de la notation pas encore disponible")
        try:
            sheet = json.loads(row.get("data-pn-sheet", ""))
        except (ValueError, RecursionError):
            raise ValueError("Fiche de notation illisible") from None
        if not isinstance(sheet, dict):
            raise ValueError("Fiche de notation absente")
        actor = sheet.get("actor")
        post = row.find_parent(class_="post")
        if (row.get("data-week") != week or row.get("data-person") != person
                or sheet.get("id") != key or sheet.get("revision") != revision
                or sheet.get("week") != week or sheet.get("ig") is not (fid == 64)
                or type(sheet.get("person")) is not int or str(sheet["person"]) != person
                or not isinstance(sheet.get("name"), str)
                or sheet["name"].strip().casefold() != flash["pseudo"].strip().casefold()
                or _level(sheet.get("result")) != flash.get("grade")
                or type(actor) is not int or actor <= 0 or actor == sheet["person"]
                or author_path(post) != f"/u{actor}"):
            raise ValueError("Le Flash et la fiche de notation ne concordent pas")
        # Sur une correction, base décrit le début de la semaine et non la dernière publication.
        return _level(sheet.get("expected"))
    raise RuntimeError("Fiche de notation pas encore disponible")
