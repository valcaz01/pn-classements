"""Un flash de boutique provient du message Forumactif du validateur."""
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from boutique_forum import author_path, current_approval, fill, local, requested_decision, result_message, unique
from boutique_pe import ORDER_ID, SHOP_TOPIC

FORUM = "/f8-evolution-des-grades"
MOTIF = "Achat d’un point d’évolution"
CARD = Path(__file__).with_suffix(".html").read_text(encoding="utf-8").replace("\n", "")


def forum_is(doc, fid):
    return bool(doc.select_one(f'.sub-header-path a[href^="/f{fid}-"]'))


def topic_path(doc):
    return urlsplit(local(unique(doc.select('link[rel=canonical]'))['href'])).path


def checked_posts(doc, row):
    posts = doc.select("#main-content .post")
    if (not forum_is(doc, 73) or topic_path(doc) != row["topic"] or not posts
            or author_path(posts[0]) != row["purchaser"]
            or not posts[0].select_one(f'.pn-depot-carte[id="pn-depot-{row["id"]}"] .pn-depot-done')):
        raise ValueError("Achat validé absent de l’archive")
    return [p for p in posts[1:] if p.select_one(".postprofile-name a[href]")]


def decision_content(post, row):
    if not current_approval(post,row):
        return False
    content = post.select_one(".postbody .content")
    if not content or content.select_one("blockquote, .quote, .quotecontent"):
        return False
    return (requested_decision(content, row["id"]) == ("done", None)
            or content.find(id="pn-result-"+row["id"]) is not None)


def signed_receipt(posts, oid, reviewer, decision_post):
    """Un second message natif distinct, du même membre, dans le même achat."""
    for candidate in posts:
        if candidate is decision_post or author_path(candidate) != reviewer:
            continue
        content = candidate.select_one(".postbody .content")
        if (content and not content.select_one("blockquote,.quote,.quotecontent")
                and content.find(id="pn-recu-signe-"+oid)):
            return candidate
    return None


def signal_debit(forum, posts, row):
    """Signaler uniquement une écriture bancaire déjà relue, sans publier le solde."""
    oid, actor = row["id"], row["reviewedBy"]
    approval = next((p for p in posts if author_path(p)==actor and decision_content(p,row)),None)
    if approval is None or row["balanceBefore"]-row["balanceAfter"]!=25:
        return
    source=signed_receipt(posts,oid,actor,approval)
    if source is None or source.find(id="pn-debit-confirme-"+oid):
        return
    rid=re.fullmatch(r"p([1-9]\d*)",source.get("id",""))
    if not rid:
        return
    form=edit_form(forum,source,rid[1])
    raw=unique(form.select('textarea[name=message]')).get_text()
    parsed=BeautifulSoup(raw,"html.parser")
    if (not parsed.find(id="pn-recu-signe-"+oid) or parsed.find(id="pn-result-"+oid)
            or parsed.find(id="pn-debit-confirme-"+oid)):
        return
    marker=f'<span id="pn-debit-confirme-{oid}" hidden style="display:none"></span>'
    forum.send(form,"post",{"message":raw+marker,"disable_bbcode":"on"},("preview","disable_html","attach_sig"))


def prepare_receipt(forum, doc, row):
    """Garder le reçu bancaire en privé et mémoriser le message à diviser."""
    oid, reviewer = row["id"], row["reviewedBy"]
    if (not ORDER_ID.fullmatch(oid) or row.get("state") != "done" or row.get("item") != "pe"
            or not re.fullmatch(r"/u[1-9]\d*", reviewer) or reviewer == forum.tech_profile):
        raise ValueError("Validation personnelle du PE requise")
    posts = checked_posts(doc, row)
    candidates = [p for p in posts if author_path(p) == reviewer and decision_content(p, row)
                  and not p.select_one(f'a[id="pn-reviewed-{oid}"]')]
    post = candidates[0] if candidates else None
    if not post or not (pid := re.fullmatch(r"p([1-9]\d*)", post.get("id", ""))):
        raise ValueError("Message du validateur introuvable")

    def published(posts):
        return any(author_path(p) in (reviewer, forum.tech_profile)  # reprise d’un ancien reçu existant
                   and p.select_one(f'.postbody .content [id="pn-result-{oid}"]')
                   and p.select_one(f'a[id="pn-reviewed-{oid}"][href="{reviewer}"]')
                   and p.select_one(f'a[id="pn-flash-lien-{oid}"][href="/viewtopic?p={pid[1]}"]') for p in posts)

    if not published(posts):
        source = signed_receipt(posts, oid, reviewer, post)
        if source is None or not (rid := re.fullmatch(r"p([1-9]\d*)", source.get("id",""))):
            raise ValueError("Le reçu signé du validateur est requis")
        form = edit_form(forum,source,rid[1])
        note = (f'<span hidden style="display:none"><a id="pn-reviewed-{oid}" href="{reviewer}"></a>'
                f'<a id="pn-flash-lien-{oid}" href="/viewtopic?p={pid[1]}"></a></span>')
        forum.send(form, "post", {"message":result_message(row)+note, "disable_bbcode":"on"},
                   ("preview","disable_html","attach_sig"))
        if not published(checked_posts(forum.page(row["topic"]),row)):
            raise RuntimeError("Reçu privé à vérifier")
    return pid[1]


def edit_form(forum, post, pid):
    link = unique(post.select('ul.profile-icons a[href*="mode=editpost"]'))
    target = urlsplit(local(link["href"]))
    form = unique(forum.page(target.geturl()).select("form[name=post]"))
    if (target.path != "/post" or parse_qs(target.query).get("p") != [pid]
            or urlsplit(local(form["action"])).path != "/post"
            or unique(form.select('[name=p]')).get("value") != pid
            or unique(form.select('[name=mode]')).get("value") != "editpost"):
        raise ValueError("Édition d’un autre message interrompue")
    return form


def split_one(forum, doc, row, pid, title):
    tid = SHOP_TOPIC.fullmatch(row["topic"])[1]
    links = []
    for a in doc.select('a[href*="mode=split"]'):
        u = urlsplit(local(a["href"]))
        if u.path == "/modcp" and parse_qs(u.query).get("t") == [tid]:
            links.append(u.geturl())
    form = unique(forum.page(unique(list(dict.fromkeys(links)))).select('form:has(select[name=new_forum_id])'))
    if (urlsplit(local(form["action"])).path != "/modcp"
            or unique(form.select('[name=t]')).get("value") != tid
            or unique(form.select('[name=f]')).get("value") != "73"
            or unique(form.select('[name=mode]')).get("value") != "split"
            or not form.select_one('select[name=new_forum_id] option[value=f8]')
            or not form.find("input", attrs={"name":"post_id_list[]", "type":"checkbox", "value":pid})):
        raise ValueError("Destination ou sélection de la division inattendue")
    result = forum.send(form, "split_type_all", {"new_forum_id":"f8", "subject":title, "post_id_list[]":pid})
    # Certaines versions de Forumactif demandent une deuxième confirmation.
    for button in result.select('form [name=confirm]'):
        confirm = button.find_parent("form")
        def values(key):
            return [e.get("value", "") for e in confirm.find_all("input",attrs={"name":key})]
        if (urlsplit(local(confirm["action"])).path != "/modcp" or values("t") != [tid]
                or values("mode") != ["split"] or values("post_id_list[]") != [pid]
                or values("new_forum_id") not in (["f8"],["8"])):
            raise ValueError("Confirmation de division inattendue")
        forum.send(confirm, "confirm", {})
        break


def publish_flash(forum, row, pid, name, rank, points, archive_page=None, previous_rank=None):
    oid, buyer, purchase = row["id"],row["purchaser"],row["topic"]
    if (not SHOP_TOPIC.fullmatch(purchase) or not ORDER_ID.fullmatch(oid) or not re.fullmatch(r"/u[1-9]\d*", buyer)
            or not re.fullmatch(r"[1-9]\d*", pid)):
        raise ValueError("Référence du flash invalide")
    total = Decimal(str(points)).quantize(Decimal("0.1"),rounding=ROUND_HALF_UP)
    formatted = format(total,",.1f").removesuffix(".0").replace(","," ").replace(".",",")
    title = f"{name} passe {rank} ({formatted})"
    promoted = bool(previous_rank and previous_rank != rank)
    description = "Changement de grade !" if promoted else MOTIF
    color = "#006600" if promoted else ""
    change = ('<div style="margin:0 0 10px;padding:8px 12px;border-left:4px solid #1c9c62;border-radius:7px;'
              f'background:#e8f8ef;color:#17613d;font-weight:900">{description}</div>') if promoted else ""
    message = fill(CARD, dict(oid=oid,title=escape(title),reason=MOTIF,purchase=purchase,
                              profile=buyer,name=escape(name),points=formatted,change=change,
                              result=escape(f"{previous_rank} → {rank}" if promoted else rank),
                              gradient="#146b43,#2aa56a" if promoted else "#083d60,#167da6",
                              border="#73e1a7" if promoted else "#32bfe1",
                              kicker="#d9ffe9" if promoted else "#aee8f5"))
    expected = BeautifulSoup(message,"html.parser")
    link = "/viewtopic?p="+pid
    def read(path=link, doc=None):
        if doc is None:
            doc=forum.page(path)
        post=unique(doc.select(f'#main-content .post[id="p{pid}"]'))
        if author_path(post) != row["reviewedBy"]:
            raise ValueError("Auteur du flash inattendu")
        return doc,post

    def verified(post):
        content = post.select_one(".postbody .content")
        card = content and content.find(id="pn-flash-achat-"+oid)
        if not card or content.get_text(strip=True) != expected.get_text(strip=True):
            return False
        return ([urlsplit(local(a["href"])).path for a in content.select("a[href]")] == [purchase,buyer]
                and not content.select_one("blockquote,.quote,img,iframe,script,object,form"))

    doc,post=read(doc=archive_page)
    if forum_is(doc,73):
        posts=checked_posts(doc,row)
        if not any(author_path(p) in (row["reviewedBy"],forum.tech_profile)
                   and p.select_one(f'[id="pn-result-{oid}"]')
                   and p.select_one(f'a[id="pn-reviewed-{oid}"][href="{row["reviewedBy"]}"]')
                   and p.select_one(f'a[id="pn-flash-lien-{oid}"][href="/viewtopic?p={pid}"]') for p in posts):
            raise RuntimeError("Le reçu privé doit être conservé avant publication")
        if not verified(post):
            if not decision_content(post, row):
                raise ValueError("Le contenu de la validation a changé")
            form=edit_form(forum,post,pid)
            forum.send(form,"post",{"message":message,"disable_bbcode":"on"},("preview","disable_html","attach_sig"))
            doc,post=read(purchase)
            if not forum_is(doc,73) or not verified(post):
                raise RuntimeError("Carte publique à vérifier avant division")
        split_one(forum,doc,row,pid,title)
        doc,post=read()
    if not forum_is(doc,8) or doc.select_one("#main-content .post") != post or not verified(post):
        raise RuntimeError("Le message signé n’est pas encore le premier message du flash")
    form=edit_form(forum,post,pid)
    def metadata_matches(form):
        labels = tuple(unique(form.select(f'input[name={k}]')).get("value","") for k in ("subject","description"))
        if labels != (title, description):
            return False
        palette = form.select_one("select[name=topic_color]")
        if not promoted or palette is None:
            return True
        selected = palette.select_one("option[selected]") or palette.select_one("option")
        return selected is not None and selected.get("value", "") == color
    final_id = "pn-flash-publie-"+oid
    if not metadata_matches(form) or not post.find(id=final_id):
        marked = message + f'<span id="{final_id}" hidden style="display:none"></span>'
        forum.send(form,"post",{"subject":title,"description":description,"message":marked,"topic_color":color,"disable_bbcode":"on"},
                   ("preview","disable_html","attach_sig"))
        doc,post=read(topic_path(doc))
        if not forum_is(doc,8) or not verified(post) or not post.find(id=final_id) or not metadata_matches(edit_form(forum,post,pid)):
            raise RuntimeError("Présentation du flash non confirmée")
    path=topic_path(doc)
    if not SHOP_TOPIC.fullmatch(path):
        raise ValueError("Lien permanent du flash absent")
    return path
