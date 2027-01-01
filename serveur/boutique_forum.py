"""Passerelle Forumactif du pilote. Aucun port ouvert, aucun secret dans le forum."""
import json
from html import escape
from pathlib import Path
import logging
import re
import sqlite3
from contextlib import closing
import time
import traceback
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, SoupStrainer

from boutique_pe import BUYER, ORDER_ID, PRICE, SHOP_TOPIC, settle


class SessionExpired(PermissionError):
    """Le forum demande une nouvelle connexion du compte technique."""


class TopicUnavailable(RuntimeError):
    """Réponse HTTP pour une page de sujet quelconque."""


class MissingTopic(RuntimeError):
    """Le sujet a disparu. Aucune action automatique ne doit le recréer."""


ORIGIN = "https://www.pn-rpg.fr"
BANK = "profile_field_10_3"
LEDGER = "profile_field_2_4"

def current_approval(post, row):
    """Un clic écarté avant régularisation ne peut servir de reçu ou de Flash."""
    cutoff = row.get("reviewAfter", 0)
    if not cutoff:
        return True
    pid = re.fullmatch(r"p([1-9]\d*)", post.get("id",""))
    return bool(pid and int(pid[1]) > cutoff)


def requested_decision(content, oid):
    if not content or content.select_one("blockquote, .quote, .quotecontent"):
        return None
    for state in ("done", "cancel"):
        card = content.find(id=f"pn-review-{state}-{oid}")
        if card is None:
            continue
        if state == "done":
            return state, None
        detail = card.select_one(".pn-review-reason")
        reason = detail.get_text("\n", strip=True) if detail else ""
        return (state, reason) if reason else None
    text = content.get_text(" ", strip=True)
    if text == f"Validation boutique PN · 1 PE · {oid}":
        return ("done", None)
    prefix = f"Refus boutique PN · 1 PE · {oid} · "
    if text.startswith(prefix):
        reason = text[len(prefix):].strip()
        if reason:
            return ("cancel", reason)
    return None


CARD, DETAIL, BALANCES = [part.strip().replace("\n", "") for part in re.split(
    r"<!-- (?:detail|balances) -->", Path(__file__).with_name("boutique_decision.html").read_text(encoding="utf-8"))]
THEMES = {
    "done": dict(deep="#064d3b", mid="#137357", accent="#51bc91", edge="#a4cdbd", tint="#d9f3e7", paper="#f8fcfa", art="https://raw.githubusercontent.com/valcaz01/pn-classements/main/forum/boutique-achat-valide.png?v=2"),
    "cancel": dict(deep="#732536", mid="#a03d4a", accent="#df8390", edge="#debac0", tint="#fae7e9", paper="#fffafa", art="https://raw.githubusercontent.com/valcaz01/pn-classements/main/forum/boutique-achat-refuse.png?v=2"),
}


def fill(template, values):
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template)


def credit_text(amount):
    if type(amount) is not int or amount < 0:
        raise ValueError("Solde enregistré invalide")
    return f"{amount:,}".replace(",", " ") + (" crédit" if amount <= 1 else " crédits")


def result_message(row):
    accepted = row["state"] == "done"
    subject = "Dépôt" if row.get("kind") == "deposit" else "Achat"
    article = "Placement en banque" if subject == "Dépôt" else ("Pass VIP" if row.get("item") == "vip" else "1 PE")
    values = dict(THEMES[row["state"]], id="pn-result-"+row["id"],
                  title=subject+(" validé" if accepted else " refusé"),
                  operation=article+" · "+credit_text(row["amount"]), detail="", balances="")
    if not accepted:
        reason = escape(row["reason"]).replace("[", "&#91;").replace("]", "&#93;")
        values.update(detailLabel="Motif du refus", detailText=reason)
        values["detail"] = fill(DETAIL, values)
    if "balanceBefore" in row and "balanceAfter" in row:
        values.update(before=credit_text(row["balanceBefore"]), after=credit_text(row["balanceAfter"]))
        values["balances"] = fill(BALANCES, values)
    return fill(CARD, values)


def author_path(post):
    profiles = [a["href"] for a in post.select(".postprofile-name a[href]") if not a.find_parent(class_="postbody")
                and re.fullmatch(r"/u[1-9]\d*", a["href"])]
    return unique(profiles)


def local(url):
    dest = urlsplit(urljoin(ORIGIN, url))
    if dest.scheme != "https" or dest.netloc != "www.pn-rpg.fr":
        raise ValueError("Le formulaire doit rester sur le forum PN")
    return dest.geturl()


def fields(form, submit):
    pairs = []
    for e in form.select("input[name], textarea[name], select[name]"):
        kind = e.get("type", "").lower()
        if e.has_attr("disabled") or kind in ("submit", "button", "file", "reset", "image"):
            continue
        if kind in ("radio", "checkbox") and not e.has_attr("checked"):
            continue
        if e.name == "select":
            options = e.select("option[selected]") or ([] if e.has_attr("multiple") else e.select("option")[:1])
            pairs.extend((e["name"], o.get("value", o.get_text())) for o in options)
        else:
            pairs.append((e["name"], e.get_text() if e.name == "textarea" else e.get("value", "")))
    button = form.find(attrs={"name": submit})
    if not button or form.get("method", "get").lower() != "post":
        raise ValueError("Formulaire de confirmation indisponible")
    return pairs + [(submit, button.get("value", ""))]


def unique(nodes):
    if len(nodes) != 1:
        raise ValueError("Élément du forum absent ou ambigu")
    return nodes[0]


class Forum:
    def __init__(self):
        self.http = requests.Session()
        self.http.headers.update({"User-Agent": "PN-Boutique/1", "Cache-Control": "no-cache"})
        self.bank_url = None
        self.store = None
        self.next_forum_post = 0

    def page(self, url, data=None):
        url = local(url)
        for _ in range(5):
            path = urlsplit(url).path
            if self.bank_url and path == "/login":
                raise SessionExpired("Session Forumactif expirée")
            res = self.http.request("GET" if data is None else "POST", url, data=data,
                                    timeout=(6, 20), allow_redirects=False)
            if res.is_redirect:
                url = local(urljoin(url, res.headers["Location"]))
                if res.status_code not in (307, 308):
                    data = None
                continue
            if res.status_code in (404, 410) and data is None and SHOP_TOPIC.fullmatch(path):
                raise TopicUnavailable(path)
            if res.status_code != 200:
                raise RuntimeError("Réponse Forumactif " + str(res.status_code))
            form_only = data is None and urlsplit(url).path=="/post"
            return BeautifulSoup(res.content, "html.parser", from_encoding="utf-8",
                                 parse_only=SoupStrainer("form") if form_only else None)
        raise RuntimeError("Trop de redirections Forumactif")

    def send(self, form, submit, changes, remove=()):
        params = [(k, v) for k, v in fields(form, submit) if k not in changes and k not in remove]
        is_post = urlsplit(local(form["action"])).path == "/post" and submit == "post"
        # Le délai anti-flood concerne les nouvelles publications. Les éditions
        # sont relues à chaque étape et reprises si le forum les a refusées.
        creates_post = is_post and ("mode","editpost") not in params
        if creates_post:
            delay = self.next_forum_post - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        try:
            return self.page(form["action"], params + list(changes.items()))
        finally:
            if creates_post:
                self.next_forum_post = time.monotonic() + 6.5

    def connect(self, password):
        home = self.page("/login")
        # ModernBB affiche aussi un formulaire de connexion dans le panneau latéral.
        form = unique([f for f in home.select("form[method]") if f.select_one("input[name=password]")
                       and f.select_one('input[type=submit][name=login], button[type=submit][name=login]')
                       and f.get("method", "").lower() == "post"])
        if urlsplit(local(form["action"])).path != "/login":
            raise ValueError("Adresse de connexion inattendue")
        self.send(form, "login", {"username": "Admin", "password": password}, ("autologin",))
        profile = self.page(BUYER)
        logout = profile.select_one("#logout img")
        if not logout or not re.search(r"\[\s*Admin\s*\]", logout.get("alt", ""), re.I):
            raise PermissionError("Connexion du compte technique non confirmée")
        links = [a["href"] for a in profile.select("a[href]") if self.is_bank_form(a["href"])]
        if not links:
            raise PermissionError("Accès bancaire du compte technique indisponible")
        self.bank_url = links[0]
        self.bank()

    @staticmethod
    def is_bank_form(url):
        parts = urlsplit(urljoin(ORIGIN, url))
        q = parse_qs(parts.query)
        return (parts.scheme, parts.netloc, parts.path) == ("https", "www.pn-rpg.fr", "/admin/") and all(
            q.get(k) == [v] for k, v in {"u":"1", "mode":"edit", "sub":"users", "part":"users_groups"}.items())

    def account(self):
        doc = self.page(self.bank_url)
        bank = unique(doc.select(f'[name="{BANK}"]'))
        form = bank.find_parent("form")
        if not self.is_bank_form(form["action"]) or unique(form.select('[name=username_edit]')).get("value", "").casefold() != "sami75.19":
            raise ValueError("Le compte ouvert doit être sami75.19")
        total = bank.get("value") or "0"
        if not re.fullmatch(r"[0-9]{1,8}", total):
            raise ValueError("Solde illisible")
        rows = json.loads(unique(form.select(f'textarea[name="{LEDGER}"]')).get_text() or "[]")
        if not isinstance(rows, list) or not all(isinstance(r,dict) and type(r.get("amount")) is int and r["amount"] > 0 for r in rows):
            raise ValueError("Journal bancaire illisible")
        return form, int(total), rows

    def bank(self):
        return self.account()[1:]

    def reviewers(self):
        users = set()
        for path in ("/g7-supervision", "/g8-direction"):
            doc = self.page(path)
            users.update(a["href"] for a in doc.select("#main-content table.table1 tr td a[href]") if re.fullmatch(r"/u[1-9]\d*", a["href"]))
        return users

    def edit_roster(self):
        f = unique(self.page("/post?p=13&mode=editpost").select("form[name=post]"))
        if urlsplit(local(f["action"])).path != "/post" or unique(f.select("input[name=p]")).get("value") != "13":
            raise ValueError("Message des effectifs inattendu")
        return f, unique(f.select("textarea[name=message]")).get_text()

    def ensure_point(self, oid, credit):
        marker = f'id="pn-achat-pe-{oid}"'
        _, before = self.edit_roster()
        if marker in before:
            return
        attr = unique(list(re.finditer(r'data-pn-roster="([^"]+)"', before)))
        roster = json.loads(unquote(attr[1]))
        credit(roster)
        encoded = quote(json.dumps(roster, ensure_ascii=False, separators=(",", ":")), safe="")
        after = before[:attr.start(1)] + encoded + before[attr.end(1):] + f'<span {marker} style="display:none"></span>'
        form, fresh = self.edit_roster()
        if before != fresh:
            raise RuntimeError("Les effectifs viennent de changer")
        self.send(form, "post", {"message":after}, ("preview",))
        if marker not in self.edit_roster()[1]:
            raise RuntimeError("Le forum n’a pas confirmé le PE")

    def check_member(self, credit):
        _, before = self.edit_roster()
        attr = unique(list(re.finditer(r'data-pn-roster="([^"]+)"', before)))
        credit(json.loads(unquote(attr[1])))

    def debit_once(self, oid, reviewer, total, original):
        form, fresh, rows = self.account()
        if total != fresh or rows != original:
            raise RuntimeError("Le compte vient de changer")
        row = unique([r for r in rows if r["id"] == oid])
        row.update(state="done", reviewedBy=reviewer, reviewedAt=int(time.time()*1000), processedBy="PN-Boutique",
                   balanceBefore=total, balanceAfter=total-PRICE)
        journal = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        if len(journal) >= 29000:
            raise ValueError("Journal bancaire plein")
        reply = self.send(form, "submit", {BANK:str(total-PRICE), LEDGER:journal})
        actual, saved = self.bank()
        if actual != total-PRICE or unique([r for r in saved if r["id"] == oid]).get("processedBy") != "PN-Boutique":
            # Ne consigner que le type de réponse, jamais les champs du profil.
            msgs = " ".join(n.get_text(" ",strip=True).lower() for n in reply.select(
                ".error, .errorwrap, .msg, .message, .warning, .messagebox, .box-content, .alert, .box-msg, .infomessage, .admin_error, .message-text"))
            for label, pattern in (("Protection du fondateur",r"fondateur|founder"),
                                   ("Authentification demandée",r"mot de passe|password"),
                                   ("Droits insuffisants",r"pas autoris|permission|interdi|pas le droit"),
                                   ("Champ de profil refusé",r"obligatoire|invalide|rempli|champ"),
                                   ("Session expirée",r"session|expir")):
                if re.search(pattern,msgs):
                    raise BankResponse(label)
            raise RuntimeError("Débit à vérifier dans le journal")

    def decision(self, topic, oid):
        doc = self.page(topic)
        if not doc.select_one('.sub-header-path a[href^="/f72-"]'):
            return None
        posts = [p for p in doc.select("#main-content .post") if not p.find_parent(class_="post")]
        if not posts or not posts[0].select_one(f'.pn-commande-pe[id="pn-depot-{oid}"]'):
            return None
        if author_path(posts[0]) != BUYER:
            return None
        for post in posts[1:]:
            content = post.select_one(".postbody .content")
            decision = requested_decision(content, oid)
            if decision:
                reviewer = author_path(post)
                if reviewer in self.reviewers():
                    return (oid, topic, reviewer), decision[1]
        return None

    def reject(self, decision, reason):
        oid, path, reviewer = decision
        if reviewer not in self.reviewers():
            raise PermissionError("Décision non autorisée")
        # Si un PE est déjà inscrit, terminer le premier accord avant toute autre décision.
        if f'id="pn-achat-pe-{oid}"' in self.edit_roster()[1]:
            raise ValueError("PE déjà inscrit")
        form,total,rows = self.account()
        row = unique([r for r in rows if r.get("id") == oid and r.get("topic") == path and
                      r.get("state") == "pending" and r.get("item") == "pe" and r.get("kind") == "purchase"
                      and r.get("purchaser") == BUYER and r.get("amount") == PRICE])
        row.update(state="cancel",reason=reason,reviewedBy=reviewer,reviewedAt=int(time.time()*1000),processedBy="PN-Boutique",
                   balanceBefore=total,balanceAfter=total)
        self.send(form,"submit",{LEDGER:json.dumps(rows,ensure_ascii=False,separators=(",",":"))})
        actual,saved=self.bank()
        if actual != total or unique([r for r in saved if r["id"] == oid]).get("state") != "cancel":
            raise RuntimeError("Refus non confirmé")

    def cycle(self):
        _, rows = self.bank()
        for r in rows:
            if (r.get("purchaser"),r.get("kind"),r.get("item"),r["amount"]) != (BUYER,"purchase","pe",PRICE):
                continue
            oid, path = r.get("id",""), r.get("topic","")
            if not ORDER_ID.fullmatch(oid) or not SHOP_TOPIC.fullmatch(path):
                continue
            if r.get("processedBy") == "PN-Boutique" and r["state"] in ("done","cancel"):
                if self.store.execute("SELECT 1 FROM archived WHERE oid=?",(oid,)).fetchone() is None:
                    if r["state"] == "done":
                        prior = self.store.execute("SELECT topic, reviewer, reason FROM decisions WHERE oid=?", (oid,)).fetchone()
                        if not prior or prior[0] != path or prior[2] is not None:
                            raise ValueError("Décision de validation absente")
                        settle(self, (oid, path, prior[1]))
                    self.archive(r)
                    with self.store:
                        self.store.execute("INSERT OR IGNORE INTO archived VALUES (?)",(oid,))
                continue
            if r["state"] != "pending":
                continue
            prior=self.store.execute("SELECT topic, reviewer, reason FROM decisions WHERE oid=?",(oid,)).fetchone()
            if prior and prior[0] != path:
                raise ValueError("Le sujet a changé")
            decision=((oid,path,prior[1]),prior[2]) if prior else self.decision(path, oid)
            if decision:
                approval, reason = decision
                if not prior:
                    with self.store:
                        self.store.execute("INSERT INTO decisions VALUES (?,?,?,?)",(oid,path,approval[2],reason))
                if reason:
                    self.reject(approval,reason)
                else:
                    settle(self, approval)

    def finish_reply(self, doc, row):
        oid = row["id"]
        expected = (row["state"], row.get("reason") if row["state"] == "cancel" else None)
        matches = []
        for post in doc.select("#main-content .post"):
            content = post.select_one(".postbody .content")
            if not content or post.find_parent(class_="post") or author_path(post) != row["reviewedBy"]:
                continue
            marker = content.find(id="pn-result-"+oid)
            if marker and not marker.find_parent("blockquote"):
                return
            if current_approval(post,row) and requested_decision(content, oid) == expected:
                matches.append(post)
        post = matches[0] if matches else None
        if post is None:
            raise RuntimeError("Réponse de décision introuvable")
        edit = unique(post.select('ul.profile-icons a[href*="mode=editpost"]'))
        pid = unique(parse_qs(urlsplit(local(edit["href"])).query).get("p", []))
        form = unique(self.page(edit["href"]).select("form[name=post]"))
        if (unique(form.select('input[name=p]')).get("value") != pid
                or unique(form.select('input[name=mode]')).get("value") != "editpost"
                or requested_decision(BeautifulSoup(unique(form.select('textarea[name=message]')).get_text(), "html.parser"), oid) != expected):
            raise ValueError("Le message de décision a changé")
        self.send(form, "post", {"message":result_message(row), "disable_bbcode":"on"},
                  ("preview", "disable_html"))
        result = self.page(row["topic"]).select_one(f'#main-content .postbody .content [id="pn-result-{oid}"]')
        if not result or author_path(result.find_parent(class_="post")) != row["reviewedBy"]:
            raise RuntimeError("Publication de la décision à reprendre")

    def order_topic(self,path):
        try:
            doc=self.page(path)
        except TopicUnavailable as error:
            # Une erreur sur une page annexe ne prouve pas la suppression de la demande.
            if error.args[0]==path:
                raise MissingTopic("Sujet indisponible") from error
            raise
        if not doc.select_one("#main-content .post") and re.search(
            r"sujet (?:ou message |ou le message )?(?:que vous recherchez |demandé )?n['’]existe (?:pas|plus)",
            doc.get_text(" ",strip=True), re.I):
            raise MissingTopic("Sujet supprimé")
        return doc

    def archive(self,row):
        path,oid,state=row["topic"],row["id"],row["state"]
        number=SHOP_TOPIC.fullmatch(path)[1]
        def read():
            doc=self.order_topic(path)
            if not doc.select_one('.sub-header-path a[href^="/f72-"], .sub-header-path a[href^="/f73-"]'):
                raise ValueError("Sujet hors boutique")
            first = doc.select_one('#main-content .post')
            if not first or author_path(first) != row.get("purchaser", BUYER):
                raise ValueError("Auteur du reçu inattendu")
            return doc, unique(first.select(f'.postbody .content .pn-depot-carte[id="pn-depot-{oid}"]'))
        def mod(doc,mode):
            for a in doc.select('a[href*="modcp"]'):
                u=urlsplit(local(a["href"]))
                q=parse_qs(u.query)
                if u.path=="/modcp" and q.get("mode")==[mode] and q.get("t")==[number]:
                    return a["href"]
        doc,card=read()
        if not card.select_one(".pn-depot-"+state):
            edit=unique(card.find_parent(class_="post").select('ul.profile-icons a[href*="mode=editpost"]'))
            form=unique(self.page(edit["href"]).select("form[name=post]"))
            raw=unique(form.select("textarea[name=message]")).get_text()
            if f'id="pn-depot-{oid}"' not in raw or not raw.rstrip().endswith("</div>"):
                raise ValueError("Reçu non reconnu")
            ok=state=="done"
            title="Achat validé !" if ok else "Achat refusé !"
            raw=re.sub(r"<br\s*/?>en attente d[’']un superviseur", "", raw, flags=re.I)
            if "Achat demandé par" in raw:
                body=BeautifulSoup(raw, "html.parser")
                amount=body.find("div", string="Montant de l’achat")
                if amount and amount.parent:
                    for redundant in list(amount.parent.find_next_siblings()):
                        redundant.decompose()
                    raw=str(body)
            receipt=raw.rstrip()[:-6]+f'<span class="pn-depot-{state}" hidden style="display:none"></span></div>'
            self.send(form,"post",{"message":receipt,"description":title,"topic_color":"#006600" if ok else "#FF0000"},("preview","disable_html"))
            doc,card=read()
            if not card.select_one(".pn-depot-"+state):
                raise RuntimeError("Reçu à vérifier")
        if not doc.select_one('.sub-header-path a[href^="/f73-"]'):
            move=mod(doc,"move")
            if not move:
                raise PermissionError("Déplacement indisponible")
            select=unique(self.page(move).select("select[name=new_forum]"))
            if not select.select_one('option[value="f73"]'):
                raise PermissionError("Archive indisponible")
            self.send(select.find_parent("form"),"confirm",{"new_forum":"f73"},("shadow","leave_shadow"))
            doc,_=read()
            if not doc.select_one('.sub-header-path a[href^="/f73-"]'):
                raise RuntimeError("Archivage à reprendre")
        # Le relevé chiffré est publié uniquement après le déplacement dans l'archive du staff.
        self.finish_reply(doc, row)
        if not mod(doc,"unlock"):
            lock=mod(doc,"lock")
            if not lock:
                raise PermissionError("Verrouillage indisponible")
            confirm=self.page(lock).select_one("form input[name=confirm]")
            if confirm:
                self.send(confirm.find_parent("form"),"confirm",{})
            doc,_=read()
            if not mod(doc,"unlock"):
                raise RuntimeError("Verrouillage à reprendre")
            return doc


class BankResponse(RuntimeError):
    """Diagnostic prédéfini ne contenant aucune donnée du compte."""


class OrderRetry(RuntimeError):
    """Une opération enregistrée doit reprendre à son dernier point confirmé."""


class Boutique:
    def __init__(self,directory):
        self.secret=directory / "boutique-forum.secret"
        self.database=directory / "boutique-pe.sqlite3"
        self.health=directory / "boutique-pe.etat"
        self.forum=None
        self.retry_after=0
        self.order_retries=0
        self.network_failures=0

    def cycle(self):
        if not self.secret.is_file():
            self.forum=None
            return
        if time.monotonic() < self.retry_after:
            return
        try:
            if self.forum is None:
                from boutique_membres import MembersForum
                forum=MembersForum()
                forum.connect(self.secret.read_text(encoding="utf-8").rstrip("\r\n"))
                self.forum=forum
            with closing(sqlite3.connect(self.database)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS decisions (oid TEXT PRIMARY KEY, topic TEXT, reviewer TEXT, reason TEXT)")
                db.execute("CREATE TABLE IF NOT EXISTS archived (oid TEXT PRIMARY KEY)")
                self.forum.store=db
                self.forum.cycle()
            health="Connecté · boutique membres vérifiée"
            if getattr(self.forum,"has_isolated_orders",False) is True:
                health+=" · dossier isolé à vérifier"
            self.health.write_text(health+"\n",encoding="utf-8")
            self.order_retries=0
            self.network_failures=0
            if not self.forum.has_open_orders:
                self.retry_after=time.monotonic()+4
        except OrderRetry:
            self.order_retries+=1
            self.health.write_text("Traitement enregistré · reprise au prochain passage\n",encoding="utf-8")
            # Un dossier isolé ne doit pas déconnecter le bot ni retarder les autres.
            self.network_failures=0
        except Exception as error:
            # Les réponses, paramètres de session et données de profil restent privés.
            logging.getLogger("pn.boutique").warning("Boutique suspendue (%s)",type(error).__name__)
            connecting = self.forum is None
            if not isinstance(error,(requests.Timeout,requests.ConnectionError)):
                self.forum=None
            frames = traceback.extract_tb(error.__traceback__)
            location = next((f for f in reversed(frames) if f.filename.endswith(("boutique_forum.py","boutique_membres.py","boutique_pe.py")) and f.name != "unique"), None)
            stage = f" · {location.name} (ligne {location.lineno})" if location else ""
            detail = " · "+str(error) if isinstance(error,BankResponse) else ""
            self.health.write_text("Connexion ou traitement à vérifier · "+type(error).__name__+stage+detail+"\n",encoding="utf-8")
            # Une session expirée peut être renouvelée au prochain passage. En cas
            # de refus à la connexion, éviter les tentatives en rafale.
            self.network_failures=min(self.network_failures+1,7)
            delay=min(120,2**self.network_failures)
            if connecting and isinstance(error,(PermissionError,ValueError)):
                delay=300
            self.retry_after=time.monotonic()+delay
