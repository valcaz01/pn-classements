"""Publication des achats de PE dans Évolution des gradés."""
from html import escape
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re
from urllib.parse import urlsplit

from boutique_forum import author_path, fill, local, unique
from boutique_pe import ORDER_ID, TOPIC


FORUM = "/f8-evolution-des-grades"
MOTIF = "Achat d’un point d’expérience"
CARD = Path(__file__).with_suffix(".html").read_text(encoding="utf-8").replace("\n","")


def find_flash(forum, oid, purchase, title):
    pages = [FORUM]
    seen = set()
    purchase_id = int(TOPIC.fullmatch(purchase)[1])
    for path in pages:
        page = forum.page(path)
        main = page.select_one("#main-content")
        # Une page de connexion ou une erreur ne prouve pas l'absence du flash.
        if not main or not main.select_one('a[href*="mode=newtopic"][href*="f=8"]'):
            raise RuntimeError("Liste des flashs indisponible")
        for link in main.select("a.topictitle[href]"):
            row = link.find_parent("li", class_="row")
            bot = row and row.select_one(f'.topic-author a[href="{forum.tech_profile}"]')
            if not bot and link.get_text(strip=True) != title:
                continue
            topic = urlsplit(local(link["href"])).path
            number = TOPIC.fullmatch(topic)
            if topic in seen or not number or int(number[1]) <= purchase_id:
                continue
            seen.add(topic)
            doc = forum.page(topic)
            post = doc.select_one("#main-content .post")
            if not doc.select_one('.sub-header-path a[href^="/f8-"]') or not post:
                raise RuntimeError("Lecture du flash indisponible")
            card = post.select_one(f'.postbody .content [id="pn-flash-achat-{oid}"]')
            if (card and not card.find_parent("blockquote") and author_path(post) == forum.tech_profile
                    and any(urlsplit(a["href"]).path == purchase for a in card.select("a[href]"))):
                return topic
        for link in main.select('.pagination a[href^="/f8p"]'):
            path = urlsplit(local(link["href"])).path
            if re.fullmatch(r"/f8p\d+-[\w-]+", path) and path not in pages:
                pages.append(path)
    return None


def publish_flash(forum, oid, purchase, profile, name, rank, points):
    if not TOPIC.fullmatch(purchase) or not ORDER_ID.fullmatch(oid) or not re.fullmatch(r"/u[1-9]\d*",profile):
        raise ValueError("Référence de l’achat invalide")
    total = Decimal(str(points)).quantize(Decimal("0.1"),rounding=ROUND_HALF_UP)
    formatted = format(total,",.1f").removesuffix(".0").replace(","," ").replace(".",",")
    title = f"{name} passe {rank} ({formatted})"
    previous = find_flash(forum, oid, purchase, title)
    if previous:
        return previous
    form = unique(forum.page("/post?f=8&mode=newtopic").select("form[name=post]"))
    if (urlsplit(local(form["action"])).path != "/post"
            or unique(form.select('input[name=f]')).get("value") != "8"
            or unique(form.select('input[name=mode]')).get("value") != "newtopic"):
        raise ValueError("Destination du flash inattendue")
    message = fill(CARD, dict(oid=oid, title=escape(title), reason=MOTIF, purchase=purchase,
                              profile=profile, name=escape(name), rank=escape(rank), points=formatted))
    forum.send(form, "post", {"subject": title, "description": MOTIF, "message": message,
                              "topic_color": "", "topictype": "0", "disable_bbcode": "on"},
               ("preview", "disable_html"))
    path = find_flash(forum, oid, purchase, title)
    if not path:
        raise RuntimeError("Publication du flash à vérifier")
    return path
