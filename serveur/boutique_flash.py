"""Publication des achats de PE dans Évolution des gradés."""
from html import escape
import re
from urllib.parse import urlsplit

from boutique_forum import author_path, local, unique
from boutique_pe import ORDER_ID, TOPIC


FORUM = "/f8-evolution-des-grades"
MOTIF = "Achat d’un point d’expérience"


def buyer_name(post, buyer):
    if author_path(post) != buyer:
        raise ValueError("Auteur du sujet d’achat inattendu")
    link = unique(post.select(f'.postprofile-name a[href="{buyer}"]'))
    name = "".join(s for s in link.strings if not s.find_parent(["i", "svg"])).strip()
    if not name or len(name) > 80:
        raise ValueError("Pseudo de l’acheteur illisible")
    return name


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


def publish_flash(forum, oid, purchase, name):
    if not TOPIC.fullmatch(purchase) or not ORDER_ID.fullmatch(oid):
        raise ValueError("Référence de l’achat invalide")
    title = name + " gagne 1 PE"
    previous = find_flash(forum, oid, purchase, title)
    if previous:
        return previous
    form = unique(forum.page("/post?f=8&mode=newtopic").select("form[name=post]"))
    if (urlsplit(local(form["action"])).path != "/post"
            or unique(form.select('input[name=f]')).get("value") != "8"
            or unique(form.select('input[name=mode]')).get("value") != "newtopic"):
        raise ValueError("Destination du flash inattendue")
    message = (
        f'<div id="pn-flash-achat-{oid}" style="width:100%;box-sizing:border-box;background:#fff;'
        'border:1px solid #b5cddb;border-radius:10px;overflow:hidden;color:#163e55">'
        '<div style="background:#104663;color:#fff;padding:12px 16px;border-bottom:3px solid #34a6c1">'
        '<small>POLICE NATIONALE · FLASH GRADE</small>'
        f'<div style="font-size:20px;font-weight:bold">{escape(title)}</div></div>'
        f'<div style="padding:14px 16px"><strong>Motif</strong><br>{MOTIF}<br>'
        f'<a href="{purchase}" style="color:#075b86;text-decoration:underline">Voir le sujet de l’achat</a>'
        '</div></div>'
    )
    forum.send(form, "post", {"subject": title, "description": MOTIF, "message": message,
                              "topic_color": "#006600", "topictype": "0", "disable_bbcode": "on"},
               ("preview", "disable_html"))
    path = find_flash(forum, oid, purchase, title)
    if not path:
        raise RuntimeError("Publication du flash à vérifier")
    return path
