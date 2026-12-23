"""Lecture des cartes de la rubrique Évolution des gradés, sans requête ni écriture.

Le titre donne le grade d'arrivée, pas le rang de départ. Le rapprochement avec
l'historique relève de l'appelant, notamment pour les paliers et les Flash manuels.
"""
import re
import unicodedata

from bs4 import Comment, NavigableString, Tag


def _clean(value):
    return " ".join((value or "").split())


def _key(value):
    raw = unicodedata.normalize("NFD", _clean(value).casefold())
    return "".join(c for c in raw if not unicodedata.combining(c)).replace("’", "'")


_TIERS = ("Gradé débutant", "Gradé intermédiaire", "Gradé confirmé", "Haut gradé")
_LEVELS = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII")
_POLES = {_key(p): p for p in ("Formation", "Opération", "Inspection", "Animation", "IGPN")}
_GRADES = {
    "Civil": ("Civil", "Civile"),
    "Recrue": ("Recrue",),
    "Cadet": ("Cadet", "Cadette"),
    "Policier adjoint": ("Policier adjoint", "Policière adjointe"),
    "Gardien de la paix": ("Gardien de la paix", "Gardienne de la paix"),
    _TIERS[0]: ("Brigadier", "Brigadière", "Brigadier-chef", "Brigadière-chef", "Brigadière-cheffe"),
    _TIERS[1]: ("Major", "Lieutenant", "Lieutenante"),
    _TIERS[2]: ("Capitaine", "Commandant", "Commandante"),
    _TIERS[3]: ("Commissaire adjoint", "Commissaire adjointe", "Commissaire"),
    "Supervision": ("Superviseur", "Superviseuse"),
    "Direction": ("Directeur", "Directrice", "Directeur adjoint", "Directrice adjointe",
                  "Directeur technique", "Directrice technique"),
}
_NAMES = {_key(g).replace("-", " "): (g, tier) for tier, grades in _GRADES.items() for g in grades}


def _grade(value):
    return _NAMES.get(_key(value).replace("-", " "), ("", ""))


def rank(grade, domain="PN"):
    """Rang associé au grade officiel ou au palier dans son propre parcours."""
    if domain == "PN":
        return _grade(grade)[1]
    if domain in ("Animation", "IGPN"):
        level = _clean(grade).upper().removeprefix("PALIER ")
        if level in _LEVELS:
            return _TIERS[_LEVELS.index(level) // 2]
    return ""


_NUMBER = r"[+-]?\d+(?: \d{3})*(?:[.,]\d+)?"
_PN = re.compile(r"(?P<who>.{1,40}?) (?P<verb>passe|retourne) (?P<grade>[^()]{1,60}?)"
                 rf"(?: \({_NUMBER}(?: PE)?\))?", re.I)
_SPECIAL = re.compile(r"(.{1,40}?) · (Animateur|Agent IGPN) · Palier ([IVX]+)"
                      rf" \({_NUMBER} PE\)", re.I)
_IGNORE = {"quote", "quotecontent", "signature", "spoiler", "codebox", "edit", "last-edit"}
_LABELS = {"gradé", "membre", "grade", "nouveau grade", "ancien grade", "résultat", "pôle", "ancien pôle"}


def _lines(tag, depth=0):
    """N'extraire que la carte, jamais les citations, signatures ou commentaires."""
    if depth > 32:
        return
    for node in tag.children:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            if text := _clean(node):
                yield text
        elif (isinstance(node, Tag) and node.name not in {"script", "style", "blockquote", "q", "code"}
              and not node.has_attr("hidden") and not _IGNORE.intersection(node.get("class", ()))):
            yield from _lines(node, depth + 1)


def _facts(lines):
    result = {}
    values = iter(lines)
    for label in values:
        key = label.casefold().rstrip(" :")
        if key in _LABELS:
            result.setdefault(key, next(values, ""))
    return result


def parse_flash(title, description, content):
    """Analyse le premier message d'un Flash. N'infère jamais un ancien grade à partir des PE."""
    title = _clean(title)
    if not isinstance(content, Tag) or len(title) > 160:
        return None
    regular, special = _PN.fullmatch(title), _SPECIAL.fullmatch(title)
    if not (regular or special):
        return None
    lines = []
    for text in _lines(content):
        if re.fullmatch(r"(?:commentaire(?: de .+)?|le mot de nomination)\s*:?", text, re.I):
            break
        lines.append(text)
    if not lines:
        return None
    header = _key(lines[0]) == "police nationale · flash grade"
    titled = header and len(lines) > 1 and lines[1].casefold() == title.casefold()
    if special:
        # Le commentaire Animation est libre. Seul l'intitulé de la carte vaut ici.
        pseudo, label, level = special.groups()
        domain = "IGPN" if label.casefold() == "agent igpn" else "Animation"
        grade = "Palier " + level.upper()
        if not titled or not rank(grade, domain):
            return None
        return dict(pseudo=pseudo, domain=domain, grade=grade, previous="", kind="special", pole=domain)

    pseudo, verb, raw_grade = regular.groups()
    grade, tier = _grade(raw_grade)
    if not tier:
        return None
    if tier == "Civil":
        grade = "Civil"
    desc = _key(description)
    pole, previous = "", ""
    if tier == "Supervision" and content.select_one(".pn-nomination-supervision"):
        # Le visuel de nomination n'affiche pas le titre du sujet.
        if _key(lines[0]) != "police nationale" or len(lines) < 4:
            return None
        if _key(lines[1]) != "nomination a la supervision" or lines[2].casefold() != pseudo.casefold():
            return None
        details = lines[3].split(" · ")
        if _grade(details[0])[0] != grade or verb.casefold() != "passe":
            return None
        for item in details[1:]:
            if _key(item).startswith("pole "):
                pole = _POLES.get(_key(item)[5:], "")
        kind = "nomination"
    else:
        if not titled:
            return None
        fields = _facts(lines[2:])
        named = fields.get("gradé") or fields.get("membre")
        if named and named.casefold() != pseudo.casefold():
            return None
        pole = _POLES.get(_key(fields.get("pôle") or fields.get("ancien pôle")), "")
        result = fields.get("résultat", "")
        before, arrow, after = result.partition("→")
        previous = _grade(before if arrow else fields.get("ancien grade"))[0]
        # Seule une rétrogradation nécessitant une réaffectation précise le nouveau pôle.
        destination, _, suffix = (after if arrow else result).partition(" · ")
        if _key(suffix).startswith("pole "):
            pole = _POLES.get(_key(suffix)[5:], "")
        for value in (destination, fields.get("nouveau grade"), fields.get("grade")):
            if value and _grade(value)[0] != grade and not (tier == _grade(value)[1] == "Civil"):
                return None
        labels = {_key(line) for line in lines[2:]}
        if tier == "Civil":
            kind = "exit"
        elif "nouveau grade !" in labels and (
                desc == "nouveau grade !" or any(s.startswith("candidature acceptee") for s in labels)):
            kind = "entry"
        elif tier == "Supervision" and desc == "nomination a la supervision":
            kind = "nomination"
        elif "nouveau grade" in fields:
            kind = "manual"
        elif arrow:
            kind = "down" if verb.casefold() == "retourne" else "up"
        elif desc.startswith("perte de grade") or "perte de grade !" in labels:
            kind = "down"
        elif desc.startswith("changement de grade") or "changement de grade !" in labels:
            kind = "up"
        elif result:
            # « retourne » seul peut simplement signifier une perte de PE.
            kind = "regular"
        else:
            return None
    return dict(pseudo=pseudo, domain="PN", grade=grade, previous=previous, kind=kind, pole=pole)
