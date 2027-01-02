"""Opérations de boutique liées à l'auteur du sujet et aux groupes natifs Forumactif."""
import json
import logging
import math
import re
import time
import traceback
from datetime import datetime, timedelta
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from boutique_forum import BANK, LEDGER, Forum, MissingTopic, OrderRetry, SessionExpired, author_path, local, requested_decision, unique
from boutique_flash import edit_form, forum_is, prepare_receipt, publish_flash, signed_receipt, signal_debit, topic_path
from boutique_pe import ORDER_ID, PARIS, PROMOTIONS, SHOP_TOPIC, add_point, week
import primes_podium
import demissions_manuelles
import suivi_rangs
import groupes_admin
import groupes_identite
import groupes_suivi
import suggestions

MIRROR = "profile_field_2_5"
FOUNDER_REGISTER = "profile_field_2_6"
GROUPS = {"direction": "/g8-direction", "supervision": "/g7-supervision"}
PRICES = {"pe": 25, "vip": 50}
PROFILE = re.compile(r"/u[1-9]\d*")
REVIEW_MARK = re.compile(r"pn-staff-(?:roster|order|clear)-[0-9]+")
FEMININE_PROFILE = {"Brigadier":"Brigadière","Brigadier-chef":"Brigadière-cheffe","Lieutenant":"Lieutenante",
                    "Commandant":"Commandante","Commissaire adjoint":"Commissaire adjointe"}
MONTHS = ["jan", "fév", "mar", "avr", "mai", "juin", "juil", "aoû", "sep", "oct", "nov", "déc"]


class TopicWatch(NamedTuple):
    version: tuple
    pending: tuple | None
    review_at: float


class OrderMismatch(ValueError):
    """Les données de la fiche ont divergé du registre de la boutique."""


def posted_at(post, now):
    elem = post.select_one(".topic-date")
    if not elem:
        raise ValueError("Date native absente")
    stamp = elem.get_text(" ", strip=True).lower().replace("’", "'")
    hour = re.search(r"(\d{1,2}):(\d{2})\s*$", stamp)
    if not hour:
        raise ValueError("Heure native illisible")
    today = now.astimezone(PARIS).date()
    if "aujourd'hui" in stamp:
        date = today
    elif "hier" in stamp:
        date = today - timedelta(days=1)
    else:
        match = re.search(r"(\d{1,2})\s+([a-zéû]+)\.?\s+(\d{4})", stamp)
        if not match:
            raise ValueError("Date native illisible")
        words = match[2]
        month = next((i for i,k in enumerate(MONTHS,1) if words.startswith(k) and not (k=="juin" and words.startswith("juil"))), None)
        if not month:
            raise ValueError("Mois natif inconnu")
        date = today.replace(year=int(match[3]), month=month, day=int(match[1]))
    return int(datetime(date.year,date.month,date.day,int(hour[1]),int(hour[2]),tzinfo=PARIS).timestamp()*1000)


def order_info(doc, path, now):
    if doc.select_one('.sub-header-path a[href^="/f73-"]') or not doc.select_one('.sub-header-path a[href^="/f72-"]'):
        return None
    post = doc.select_one("#main-content .post")
    if not post:
        return None
    cards = post.select('.postbody .content .pn-depot-carte[id^="pn-depot-"]')
    if len(cards) != 1 or cards[0].find_parent(["blockquote"]) or cards[0].find_parent(class_=["quote","quotecontent"]):
        return None
    card = cards[0]
    matches = [re.fullmatch(r"pn-v2-(deposit|vip|pe)-([1-9]\d{0,3})", c) for c in card.get("class",[])]
    tags = [m for m in matches if m]
    oid = card["id"].removeprefix("pn-depot-")
    if len(tags)!=1 or not ORDER_ID.fullmatch(oid):
        return None
    product, amount = tags[0][1], int(tags[0][2])
    if (product=="deposit" and not 25<=amount<=1000) or (product in PRICES and amount!=PRICES[product]):
        return None
    return dict(id=oid,topic=path,time=posted_at(post,now),purchaser=author_path(post),
                kind="deposit" if product=="deposit" else "purchase",item=product,amount=amount,state="pending")


def allowed(item, reviewer, groups):
    return reviewer in groups["direction"] or (item=="pe" and reviewer in groups["supervision"])


def unavailable(total,rows,row):
    if row["kind"]=="deposit":
        return ""
    purchases = [r for r in rows if r.get("kind")=="purchase" and r.get("state") in ("pending","done") and r["id"]!=row["id"]]
    for r in purchases:
        # L'article préliminaire à 30 crédits était explicitement un PE de test.
        if row["purchaser"]=="/u1" and not r.get("item") and r["amount"]==30:
            continue
        if r.get("item","pe")!=row["item"]:
            continue
        if row["item"]=="vip":
            return "Un Pass VIP est déjà en cours ou attribué."
        if week(r)==week(row):
            return "Un PE est déjà en cours ou attribué cette semaine."
    held = sum(r["amount"] for r in purchases if r["state"]=="pending")
    return "Solde disponible insuffisant." if total-held<row["amount"] else ""


def roster_member(roster, buyer):
    if not PROFILE.fullmatch(buyer):
        raise ValueError("Profil inattendu")
    matches=[]
    for member in roster["members"]:
        url=urlsplit(member.get("profileUrl",""))
        if (not url.netloc and not url.scheme or url.scheme=="https" and url.netloc in ("www.pn-rpg.fr","pn-rpg.fr","pn-rpg.forumactif.com")) and url.path.rstrip("/")==buyer:
            matches.append(member)
    if len(matches)!=1:
        raise Ineligible("Aucune fiche unique dans la liste des gradés pour cet acheteur.")
    member=matches[0]
    if type(member.get("pc")) not in (int,float) or not math.isfinite(member["pc"]):
        raise ValueError("Solde de PE illisible")
    if not all(isinstance(member.get(k),str) and member[k].strip() for k in ("pseudo","rank")):
        raise ValueError("Pseudo ou grade des effectifs illisible")
    return member


def point_for(buyer, remember=None, on_date=None):
    def credit(roster):
        member=roster_member(roster,buyer)
        before = member["rank"]
        add_point(member, on_date)
        if remember:
            remember(member, before)
    return credit


class Ineligible(ValueError):
    pass


class MembersForum(Forum):
    def reconcile_corrected_flashes(self):
        # Une ancienne version a pu enregistrer comme définitif un total hors barème.
        # Reprendre uniquement les flashes déjà rectifiés sur le forum, sans rejouer l’achat.
        rows = self.store.execute(
            "SELECT f.oid,f.published,f.pseudo,f.grade,f.points,f.source_post,o.reviewer "
            "FROM pe_flashes f JOIN member_orders o ON o.oid=f.oid "
            "WHERE o.finished=1 AND f.published IS NOT NULL AND f.previous_grade IS NULL"
        ).fetchall()
        confirmed = 0
        for oid,path,name,rank,points,pid,actor in rows:
            step = PROMOTIONS.get(rank)
            if not step or points != step[0]+1 or not pid or not SHOP_TOPIC.fullmatch(path):
                continue
            doc = self.page(path)
            post = doc.select_one("#main-content .post")
            card = post.find(id="pn-flash-achat-"+oid) if post else None
            target = step[1]
            if not (card and forum_is(doc,8) and post.get("id")=="p"+str(pid)
                    and author_path(post)==actor and post.find(id="pn-flash-publie-"+oid)
                    and card.find(string=f"{name} passe {target} (0)") and card.find(string="0 PE")
                    and card.find(string=f"{rank} → {target}")):
                continue
            canonical = topic_path(doc)
            if not SHOP_TOPIC.fullmatch(canonical) or SHOP_TOPIC.fullmatch(canonical)[1] != SHOP_TOPIC.fullmatch(path)[1]:
                continue
            with self.store:
                self.store.execute("UPDATE pe_flashes SET grade=?,points=0,previous_grade=?,published=? WHERE oid=? AND grade=? AND points=?",
                                   (target,rank,canonical,oid,rank,points))
            confirmed += 1
        return confirmed

    def sync_promotion_profile(self, buyer, old_rank, rank):
        if buyer == "/u1" or not old_rank or old_rank == rank:
            return
        current = {}
        self.check_member(lambda roster: current.update(roster_member(roster,buyer)))
        if current["rank"] != rank:
            return  # Une promotion ultérieure a déjà remplacé celle de cet achat.
        form, *_ = self.native_banking(buyer)
        select = unique(form.select('select[name="user_rank"]'))
        selected = select.select_one("option[selected]") or select.find("option")
        changes = {}
        if selected and selected.get_text(strip=True) == old_rank:
            target = unique([o for o in select.select("option") if o.get_text(strip=True) == rank])
            changes["user_rank"] = target["value"]
        field = unique(form.select('[name="profile_field_13_1"]'))
        value = field.get("value", "") if field.name == "input" else field.get_text()
        match = re.fullmatch(r"(\s*(?:\[PN\]\s*)?)([^\[\]]+?)((?:\s*\[[^\]]+\])*\s*)",value,re.I)
        if match:
            label = match[2].casefold().replace(" ", "-")
            masculine = old_rank.casefold().replace(" ", "-")
            feminine = FEMININE_PROFILE.get(old_rank,old_rank).casefold().replace(" ", "-")
            if label == masculine:
                changes[field["name"]] = match[1]+rank+match[3]
            elif label == feminine or (old_rank=="Brigadier-chef" and label=="brigadière-chef"):
                changes[field["name"]] = match[1]+FEMININE_PROFILE.get(rank,rank)+match[3]
        if not changes:
            return
        self.send(form,"submit",changes)
        saved, *_ = self.native_banking(buyer)
        if "user_rank" in changes and not saved.select_one(f'select[name="user_rank"] option[selected][value="{changes["user_rank"]}"]'):
            raise RuntimeError("Le rang du profil reste à vérifier")
        if field["name"] in changes:
            actual = unique(saved.select('[name="profile_field_13_1"]'))
            if (actual.get("value","") if actual.name=="input" else actual.get_text()) != changes[field["name"]]:
                raise RuntimeError("Le champ Grade reste à vérifier")

    def connect(self,password):
        super().connect(password)
        self.admin_links={}

    def native_banking(self,buyer):
        if not PROFILE.fullmatch(buyer):
            raise ValueError("Profil inattendu")
        def valid(url):
            dest=urlsplit(local(url))
            query=parse_qs(dest.query)
            return dest.path=="/admin/" and all(query.get(k)==[v] for k,v in
                {"u":buyer[2:],"mode":"edit","sub":"users","part":"users_groups"}.items())
        if buyer not in self.admin_links:
            profile=self.page(buyer)
            links=[a["href"] for a in profile.select('a[href*="part=users_groups"]') if valid(a["href"])]
            self.admin_links[buyer]=unique(list(dict.fromkeys(links)))
        page=self.page(self.admin_links[buyer])
        if not page.select_one(f'[name="{BANK}"]') and page.select_one('form input[name="password"]'):
            raise SessionExpired("Le panneau d'administration demande une reconnexion")
        bank=unique(page.select(f'[name="{BANK}"]'))
        form=bank.find_parent("form")
        if not form or not valid(form["action"]):
            raise ValueError("Le formulaire ne correspond pas au titulaire")
        ledger=unique(form.select(f'textarea[name="{LEDGER}"]'))
        mirror=unique(form.select(f'textarea[name="{MIRROR}"]'))
        raw=bank.get("value") or "0"
        if not re.fullmatch(r"\d{1,8}",raw):
            raise ValueError("Solde natif illisible")
        rows=json.loads(ledger.get_text() or "[]")
        if not isinstance(rows,list) or not all(isinstance(r,dict) and type(r.get("amount")) is int and r["amount"]>0 for r in rows):
            raise ValueError("Historique natif illisible")
        return form,int(raw),rows,mirror.get_text()

    def banking(self,buyer):
        if buyer!="/u1":
            return self.native_banking(buyer)
        # Le bot ne modifie jamais le profil protégé du fondateur. Ce registre séparé
        # est privé et ne fait pas partie du solde dépensable du compte technique.
        form,*_=self.native_banking(self.tech_profile)
        value=unique(form.select(f'textarea[name="{FOUNDER_REGISTER}"]')).get_text()
        data=json.loads(value or "null")
        if not isinstance(data,dict) or data.get("buyer")!="/u1" or type(data.get("total")) is not int or data["total"]<0 or not isinstance(data.get("rows"),list):
            raise ValueError("Registre du fondateur non initialisé")
        return form,data["total"],data["rows"],""

    def save_bank(self,buyer,before,total,rows,*,deposit_id=None):
        form,previous,stored,_=self.banking(buyer)
        if before!=(previous,stored) or not 0<=total<=99999999:
            raise RuntimeError("Le compte vient de changer")
        def compact(value):
            return json.dumps(value,ensure_ascii=False,separators=(",",":"))
        keys=("id","topic","time","kind","item","amount","state")
        projection=compact({"total":total,"rows":[{k:r[k] for k in keys if k in r} for r in rows]})
        ledger=compact(rows)
        if max(len(projection),len(ledger))>=29950:
            raise RuntimeError("Capacité du journal de profil atteinte")
        if buyer=="/u1":
            register=compact(dict(buyer=buyer,total=total,rows=rows))
            if len(register)>=29950:
                raise ValueError("Capacité du registre atteinte")
            changes={FOUNDER_REGISTER:register}
        else:
            changes={BANK:str(total),LEDGER:ledger,MIRROR:projection}
        if deposit_id:
            # Ne jamais rejouer un POST après une coupure. Seule la relecture du
            # journal du même bénéficiaire peut alors confirmer le crédit.
            with self.store:
                claimed=self.store.execute(
                    "UPDATE member_orders SET credit_sent=1 WHERE oid=? AND buyer=? AND item='deposit' "
                    "AND reviewer IS NOT NULL AND reason IS NULL AND credit_sent=0 AND receipt IS NULL AND finished=0",
                    (deposit_id,buyer))
                if claimed.rowcount!=1:
                    raise RuntimeError("Crédit déjà transmis, vérification nécessaire")
        self.send(form,"submit",changes)
        _,saved,confirmed,display=self.banking(buyer)
        if saved!=total or rows!=confirmed or (buyer!="/u1" and display!=projection):
            raise RuntimeError("Mise à jour bancaire non confirmée")

    def group_users(self):
        groups={}
        for name,path in GROUPS.items():
            groups[name]=set()
            pages=[path]
            for url in pages:
                doc=self.page(url)
                groups[name].update(a["href"] for a in doc.select("#main-content table.table1 tr td a[href]") if PROFILE.fullmatch(a["href"]))
                for a in doc.select("#main-content .pagination a[href]"):
                    parts=urlsplit(local(a["href"]))
                    dest=parts.path+("?"+parts.query if parts.query else "")
                    if re.match(r"^/g"+path[2]+r"(?:p\d+)?-",parts.path) and dest not in pages:
                        pages.append(dest)
        return groups

    def topics(self):
        pages=["/f72-boutique"]
        topics={}
        self.last_post_ids={}
        self.reply_counts={}
        for url in pages:
            doc=self.page(url)
            if self.bank_url and not doc.select_one("#logout"):
                raise SessionExpired("La connexion du compte technique est à vérifier")
            if not doc.select_one("#main-content"):
                raise ValueError("Forum Boutique indisponible")
            for a in doc.select("#main-content a.topictitle[href]"):
                if a.get_text(" ",strip=True).casefold()=="utiliser la boutique":
                    continue
                path=urlsplit(local(a["href"])).path
                if m:=SHOP_TOPIC.fullmatch(path):
                    tid=int(m[1])
                    topics[tid]=path
                    listing=a.find_parent("dl")
                    if listing:
                        # Le lien « dernier message » peut être ?view=newest sans #id.
                        # Compter les réponses, y compris zéro, jamais les vues.
                        count=listing.select_one("dd.posts")
                        if count:
                            value=re.match(r"\d+",count.get_text(" ",strip=True))
                            if value:
                                self.reply_counts[tid]=int(value[0])
                        last=listing.select_one("dd.lastpost")
                        for link in (last or listing).select('a[href*="#"]'):
                            target=urlsplit(link["href"])
                            if target.fragment.isdecimal() and re.fullmatch(rf"/t{tid}(?:p\d+)?-[\w-]+",target.path):
                                self.last_post_ids[tid]=target.fragment
                                break
            for a in doc.select("#main-content .pagination a[href]"):
                path=urlsplit(local(a["href"])).path
                if re.fullmatch(r"/f72p\d+-[\w-]+",path) and path not in pages:
                    pages.append(path)
        return topics

    def mark_review(self,doc,row,code,cutoff):
        """Indicateur d'interface sur la carte initiale, sans réponse, motif ni solde."""
        oid=row["id"]
        target=[f"pn-staff-{code or 'clear'}-{cutoff}"] if code or cutoff else []
        def markers(page):
            first=page.select_one("#main-content .post")
            card=unique(first.select(f'.postbody .content .pn-depot-carte[id="pn-depot-{oid}"]'))
            return [c for c in card["class"] if REVIEW_MARK.fullmatch(c)]
        if markers(doc)==target:
            return
        first=doc.select_one("#main-content .post")
        pid=re.fullmatch(r"p([1-9]\d*)",first.get("id",""))
        if not pid or author_path(first)!=row["purchaser"] or not forum_is(doc,72):
            raise OrderMismatch("Impossible d'identifier la carte d'achat")
        form=edit_form(self,first,pid[1])
        raw=unique(form.select("textarea[name=message]")).get_text()
        tag=unique(list(re.finditer(r'<div\b(?=[^>]*\bid="pn-depot-'+re.escape(oid)+r'")[^>]*?\bclass="([^"]*)"',raw)))
        classes=[c for c in tag[1].split() if not REVIEW_MARK.fullmatch(c)]
        if ("pn-depot-carte" not in classes or f'pn-v2-{row["item"]}-{row["amount"]}' not in classes
                or "pn-depot-done" in raw or "pn-depot-cancel" in raw):
            raise OrderMismatch("Carte déjà traitée ou modifiée")
        message=raw[:tag.start(1)]+" ".join(classes+target)+raw[tag.end(1):]
        if raw!=message:
            self.send(form,"post",{"message":message},("preview","disable_html"))
        if markers(self.page(row["topic"]))!=target:
            raise OrderMismatch("Indicateur de vérification à relire")

    def purchase_issue(self,row,total,rows):
        if unavailable(total,rows,row):
            return "order"
        if row["item"]=="pe":
            try: self.check_member(point_for(row["purchaser"]))
            except Ineligible: return "roster"
        return ""

    def pending_changed(self,pending,groups):
        # Conserver le contrôle périodique des réservations et des droits sans
        # charger le sujet. Toute décision sera revérifiée sur le sujet d'origine.
        row,actors,previous_issue=pending
        if actors:
            if not groups:
                groups.update(self.group_users())
            if any(allowed(row["item"],actor,groups) for actor in actors):
                return True
        if row["kind"]=="deposit":
            return False
        _,total,rows,_=self.banking(row["purchaser"])
        matches=[r for r in rows if r.get("id")==row["id"]]
        if len(matches)>1 or (matches and matches[0].get("state")!="pending"):
            return True
        issue=self.purchase_issue(row,total,rows)
        return issue!=previous_issue or (not matches and issue!="order")

    def process_topic(self,tid,path,groups):
        doc=self.order_topic(path)
        row=order_info(doc,path,datetime.now(PARIS))
        if not row:
            if self.store.execute("SELECT 1 FROM member_orders WHERE tid=? AND finished=0",(tid,)).fetchone():
                raise OrderMismatch("La demande enregistrée n'est plus lisible")
            return
        oid,buyer=row["id"],row["purchaser"]
        immutable=(tid,buyer,row["item"],row["amount"],row["time"])
        with self.store:
            self.store.execute("INSERT OR IGNORE INTO member_orders(oid,tid,buyer,item,amount,at) VALUES (?,?,?,?,?,?)",(oid,*immutable))
        record=self.store.execute("SELECT tid,buyer,item,amount,at,reviewer,reason,finished,credit_sent FROM member_orders WHERE oid=?",(oid,)).fetchone()
        if not record or record[:5]!=immutable:
            raise OrderMismatch("Référence ou données de demande modifiées")
        if record[7]:
            return
        posts=doc.select("#main-content .post")[1:]
        if len(posts)<getattr(self,"reply_counts",{}).get(tid,0):
            # La liste peut annoncer la nouvelle réponse avant que le sujet ne la serve.
            raise OrderMismatch("Réponse annoncée mais pas encore visible")
        # Le premier des deux messages PE est une signature, pas une décision.
        cached=getattr(self,"checked_posts",{}).get(tid)
        if (cached and cached.pending and cached.pending[0]["id"]==oid and not record[5]
                and cached.review_at>time.monotonic() and not any(
                    p.select_one(f'.pn-decision-{row["item"]}-{row["amount"]}') for p in posts)):
            return cached.pending
        _,total,rows,mirror=self.banking(buyer)
        matches=[r for r in rows if r.get("id")==oid]
        if len(matches)>1:
            raise OrderMismatch("Plusieurs lignes du journal portent la même référence")
        existing=matches[0] if matches else None
        if existing and any(existing.get(k)!=row[k] for k in ("topic","purchaser","kind","item","amount","time")):
            raise OrderMismatch("La demande ne correspond plus au journal")
        if record[8]:
            if not existing or existing.get("state")!="done" or existing.get("reviewedBy")!=record[5]:
                raise RuntimeError("Envoi bancaire incertain, crédit à vérifier sans nouvel envoi")
            if buyer!="/u1":
                display=json.loads(mirror or "{}")
                if display.get("total")!=total or not any(
                        r.get("id")==oid and r.get("state")=="done" and r.get("amount")==row["amount"]
                        for r in display.get("rows",[])):
                    raise RuntimeError("Crédit à vérifier dans la copie de consultation")
        row["version"]=2
        before=(total,list(rows))
        issue=self.purchase_issue(row,total,rows) if not existing or existing["state"]=="pending" else ""
        # L'absence de fiche n'empêche ni la demande, ni la réservation de fonds
        # disponibles. Un achat en double ou sans provision ne réserve rien de plus.
        if not existing and issue!="order":
            self.save_bank(buyer,before,total,rows+[row])
            rows=rows+[row]
            existing=row
            before=(total,list(rows))
        reviewer,reason=record[5:7]
        # Le registre local fait foi. Les marqueurs HTML servent uniquement
        # à informer le gestionnaire et ne peuvent pas autoriser un débit.
        previous,cutoff=self.store.execute(
            "SELECT issue,cutoff FROM review_hold WHERE oid=?",(oid,)).fetchone() or ("",0)
        if not reviewer:
            decisions=[]
            actors=set()
            for post in posts:
                content=post.select_one(".postbody .content")
                if not content or not content.select_one(f'.pn-decision-{row["item"]}-{row["amount"]}'):
                    continue
                decision=requested_decision(content,oid)
                actor=author_path(post)
                if not decision or actor==self.tech_profile:
                    continue
                if not groups:
                    groups.update(self.group_users())
                if not allowed(row["item"],actor,groups):
                    actors.add(actor)
                    continue
                if decision[0]=="done":
                    pid=re.fullmatch(r"p([1-9]\d*)",post.get("id",""))
                    if not pid or int(pid[1])<=cutoff:
                        continue
                    if issue or previous:
                        # Ne jamais rejouer un ancien clic après régularisation.
                        cutoff=int(pid[1])
                        continue
                    if row["item"]=="pe" and signed_receipt(posts,oid,actor,post) is None:
                        continue
                decisions.append((actor,decision[1]))
            if not decisions:
                if row["kind"]=="purchase":
                    if issue or previous or cutoff:
                        with self.store:
                            self.store.execute("INSERT OR REPLACE INTO review_hold(oid,issue,cutoff) VALUES(?,?,?)",
                                               (oid,issue,cutoff))
                    self.mark_review(doc,row,issue,cutoff)
                return row,tuple(actors),issue
            reviewer,reason=decisions[0]
            with self.store:
                claimed=self.store.execute("UPDATE member_orders SET reviewer=?,reason=? WHERE oid=? AND reviewer IS NULL",(reviewer,reason,oid))
                if claimed.rowcount!=1:
                    raise OrderMismatch("Une décision concurrente a déjà été enregistrée")
        if not existing or existing["state"]=="pending":
            if not reason and issue:
                raise ValueError("Solde ou réservation à vérifier")
            new_total=total if reason else total+(row["amount"] if row["kind"]=="deposit" else -row["amount"])
            receipt=dict(row,state="cancel" if reason else "done",reviewedBy=reviewer,reviewedAt=int(time.time()*1000),
                         balanceBefore=total,balanceAfter=new_total,processedBy="PN-Boutique")
            if reason:
                receipt["reason"]=reason
            updated=[receipt if r["id"]==oid else r for r in rows] if existing else rows+[receipt]
            if row["kind"]=="deposit" and not reason:
                self.save_bank(buyer,before,new_total,updated,deposit_id=oid)
            else:
                self.save_bank(buyer,before,new_total,updated)
        else:
            receipt=existing
        if cutoff and receipt["state"]=="done":
            receipt=dict(receipt,reviewAfter=cutoff)
        pe_granted = receipt["state"]=="done" and receipt["item"]=="pe"
        if pe_granted:
            try:
                signal_debit(self,posts,receipt)
            except Exception as error:
                # Un indicateur d’affichage ne doit jamais interrompre un achat payé.
                logging.getLogger("pn.boutique").warning("Indicateur de débit indisponible pour %s (%s)",oid,type(error).__name__)
            def remember(member, previous=None):
                # Sauver le résultat exact avant l'écriture distante. En cas de reprise,
                # le marqueur de la liste évite de recalculer le total déjà confirmé.
                with self.store:
                    self.store.execute(
                        "INSERT INTO pe_flashes(oid,purchase,pseudo,grade,points,previous_grade) VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(oid) DO UPDATE SET pseudo=excluded.pseudo,grade=excluded.grade,points=excluded.points,previous_grade=excluded.previous_grade",
                        (oid,path,member["pseudo"],member["rank"],member["pc"],previous))
            day = datetime.fromtimestamp(receipt["reviewedAt"]/1000,PARIS).date()
            self.ensure_point(oid,point_for(buyer,remember,day))
            # Achat amorcé avec une version qui inscrivait seulement le marqueur du PE.
            if not self.store.execute("SELECT 1 FROM pe_flashes WHERE oid=? AND grade IS NOT NULL",(oid,)).fetchone():
                self.check_member(lambda roster: remember(roster_member(roster,buyer)))
            previous,rank = self.store.execute("SELECT previous_grade,grade FROM pe_flashes WHERE oid=?",(oid,)).fetchone()
            self.sync_promotion_profile(buyer,previous,rank)
        with self.store:
            self.store.execute("UPDATE member_orders SET receipt=? WHERE oid=?",(json.dumps(receipt),oid))
        self.finish_order(receipt)

    def finish_reply(self,doc,row):
        if row.get("item") != "pe" or row["state"] != "done":
            return super().finish_reply(doc,row)
        with self.store:
            self.store.execute("BEGIN IMMEDIATE")
            pid = prepare_receipt(self,doc,row)
            saved = self.store.execute(
                "UPDATE pe_flashes SET source_post=? WHERE oid=? AND (source_post IS NULL OR source_post=?)",
                (pid,row["id"],pid))
            if saved.rowcount != 1:
                raise ValueError("Le message associé au flash a changé")

    def finish_order(self,row):
        verified=self.archive(row)
        if row.get("item")=="pe" and row["state"]=="done" and verified is not None:
            self.fresh_archives[row["id"]]=verified
        with self.store:
            self.store.execute("UPDATE member_orders SET finished=1 WHERE oid=?",(row["id"],))

    def report_stage(self, error, reference):
        frames = [f for f in traceback.extract_tb(error.__traceback__)
                  if f.filename.endswith(("boutique_membres.py","boutique_flash.py","boutique_forum.py"))]
        stage = {"reference":str(reference),"error":type(error).__name__,
                 "steps":[f"{f.name}:{f.lineno}" for f in frames[-5:]]}
        logging.getLogger("pn.boutique").warning("Reprise boutique : %s",stage)
        if not hasattr(self,"admin_links"):
            return
        try:
            form,_,_,mirror=self.native_banking(self.tech_profile)
            display=json.loads(mirror or "{}")
            if display.get("pendingStage")!=stage:
                display["pendingStage"]=stage
                self.send(form,"submit",{MIRROR:json.dumps(display,ensure_ascii=False,separators=(",",":"))})
        except Exception:
            logging.getLogger("pn.boutique").warning("État de reprise indisponible")

    def retry_order(self,reference,error):
        # Une erreur locale n'invalide ni la session ni les autres commandes.
        if isinstance(error,SessionExpired):
            raise error
        key=str(reference)
        count=self.store.execute("SELECT attempts FROM order_retries WHERE ref=?",(key,)).fetchone()
        attempt=(count[0] if count else 0)+1
        # Le premier incident transitoire est relu dès le cycle suivant.
        # Un sujet supprimé attend une vérification manuelle, même après redémarrage.
        retry=None if isinstance(error,MissingTopic) else time.time()+(0 if attempt==1 else min(600,2**min(10,attempt)))
        with self.store:
            self.store.execute("INSERT OR REPLACE INTO order_retries(ref,attempts,retry) VALUES(?,?,?)",
                               (key,attempt,retry))
        if attempt==1 or retry is None:
            self.report_stage(error,reference)
        if getattr(self,"admin_links",None):
            self.admin_links.clear()

    def clear_retry(self,reference):
        with self.store:
            self.store.execute("DELETE FROM order_retries WHERE ref=?",(str(reference),))
        # Ne retirer l'alerte qu'après vérification de la dernière reprise.
        if not hasattr(self,"admin_links") or self.store.execute("SELECT 1 FROM order_retries LIMIT 1").fetchone():
            return
        try:
            form,_,_,mirror=self.native_banking(self.tech_profile)
            display=json.loads(mirror or "{}")
            if display.pop("pendingStage",None) is not None:
                self.send(form,"submit",{MIRROR:json.dumps(display,ensure_ascii=False,separators=(",",":"))})
        except Exception:
            logging.getLogger("pn.boutique").warning("Alerte de reprise à actualiser")

    def cycle(self):
        self.store.execute("CREATE TABLE IF NOT EXISTS review_hold(oid TEXT PRIMARY KEY,issue TEXT,cutoff INTEGER)")
        self.store.execute("CREATE TABLE IF NOT EXISTS member_orders(oid TEXT PRIMARY KEY,tid INTEGER UNIQUE,buyer TEXT,item TEXT,amount INTEGER,at INTEGER,reviewer TEXT,reason TEXT,receipt TEXT,finished INTEGER DEFAULT 0)")
        if "credit_sent" not in {col[1] for col in self.store.execute("PRAGMA table_info(member_orders)")}:
            with self.store:
                self.store.execute("BEGIN IMMEDIATE")
                self.store.execute("ALTER TABLE member_orders ADD COLUMN credit_sent INTEGER NOT NULL DEFAULT 0")
                # Une validation déjà commencée avant la migration a pu atteindre
                # Forumactif. On relit son journal sans renvoyer le crédit.
                self.store.execute("UPDATE member_orders SET credit_sent=1 WHERE item='deposit' AND "
                                   "reviewer IS NOT NULL AND reason IS NULL AND receipt IS NULL AND finished=0")
        self.store.execute("CREATE TABLE IF NOT EXISTS order_retries(ref TEXT PRIMARY KEY,attempts INTEGER NOT NULL,retry REAL)")
        self.store.execute("CREATE TABLE IF NOT EXISTS pe_flashes(oid TEXT PRIMARY KEY,purchase TEXT NOT NULL,pseudo TEXT NOT NULL,published TEXT,grade TEXT,points NUMERIC)")
        columns={col[1] for col in self.store.execute("PRAGMA table_info(pe_flashes)")}
        for col,kind in (("grade","TEXT"),("points","NUMERIC"),("source_post","TEXT"),("previous_grade","TEXT")):
            if col not in columns:
                self.store.execute(f"ALTER TABLE pe_flashes ADD COLUMN {col} {kind}")
        if not getattr(self,"tech_profile",None):
            # Forumactif's own account link from the connected user's profile edit form.
            f=self.page("/profile?mode=editprofile").select_one('form input[name=user_id]')
            if not f or not re.fullmatch(r"[1-9]\d*",f.get("value","")):
                raise ValueError("Identité du bot indisponible")
            self.tech_profile="/u"+f["value"]
            self.init_founder()
        # Une échéance de sondage passe avant les autres vérifications de ce cycle.
        try:
            suggestions.cycle(self)
        except Exception as error:
            logging.getLogger("pn.suggestions").warning("Consultations à reprendre (%s)",type(error).__name__)
        topics=self.topics()
        retries=dict(self.store.execute("SELECT ref,retry FROM order_retries"))
        waiting={ref for ref,due in retries.items() if due is None or due>time.time()}
        self.fresh_archives={}
        self.has_open_orders=bool(topics)
        if not hasattr(self,"checked_posts"):
            self.checked_posts={}
        self.checked_posts={tid:v for tid,v in self.checked_posts.items() if tid in topics}
        finished=self.store.execute("SELECT tid,receipt FROM member_orders WHERE finished=0 AND receipt IS NOT NULL").fetchall()
        failures=0
        for tid,receipt in finished:
            topics.pop(tid,None)
            if str(tid) in waiting:
                continue
            try: self.finish_order(json.loads(receipt))
            except Exception as error:
                failures+=1
                self.retry_order(tid,error)
                logging.getLogger("pn.boutique").warning("Archivage à reprendre, sujet %s (%s)",tid,type(error).__name__)
            else:
                if str(tid) in retries:
                    self.clear_retry(tid)
        groups={}
        # Priorité aux nouvelles réponses, avant les contrôles de fond.
        changed,unchanged=[],[]
        for tid,path in sorted(topics.items()):
            if str(tid) in waiting:
                continue
            prior=self.store.execute("SELECT finished,reviewer FROM member_orders WHERE tid=?",(tid,)).fetchone()
            if prior and prior[0]:
                continue  # Le déplacement peut ne pas être encore visible sur la liste.
            last=getattr(self,"last_post_ids",{}).get(tid)
            count=getattr(self,"reply_counts",{}).get(tid)
            version=(path,last,count)
            cached=self.checked_posts.get(tid)
            if cached and cached.version==version and str(tid) not in retries and not (prior and prior[1]):
                if time.monotonic()<cached.review_at:
                    continue
                # Sans aucun indicateur exploitable, une vérification de secours
                # par minute évite de laisser une demande invisible indéfiniment.
                if last is not None or count is not None:
                    unchanged.append((tid,path,version,cached))
                    continue
            changed.append((tid,path,version,None))
        for tid,path,version,cached in changed+unchanged:
            try:
                if cached and (not cached.pending or not self.pending_changed(cached.pending,groups)):
                    self.checked_posts[tid]=cached._replace(review_at=time.monotonic()+60)
                    continue
                pending=self.process_topic(tid,path,groups)
                self.checked_posts[tid]=TopicWatch(version,pending,time.monotonic()+60)
            except Exception as error:
                failures+=1
                self.retry_order(tid,error)
                logging.getLogger("pn.boutique").warning("Sujet %s suspendu (%s)",tid,type(error).__name__)
            else:
                if str(tid) in retries:
                    self.clear_retry(tid)
        pending = (" FROM pe_flashes f JOIN member_orders o ON o.oid=f.oid"
                   " WHERE f.published IS NULL AND o.finished=1 AND o.receipt IS NOT NULL")
        for (oid,) in self.store.execute("SELECT f.oid"+pending).fetchall():
            if oid in waiting:
                continue
            try:
                # Deux instances éventuelles doivent relire l'état après avoir pris le verrou.
                with self.store:
                    self.store.execute("BEGIN IMMEDIATE")
                    task = self.store.execute("SELECT o.receipt,f.source_post,f.pseudo,f.grade,f.points,f.previous_grade"+pending+" AND f.oid=?", (oid,)).fetchone()
                    if task:
                        receipt,pid,name,grade,points,previous=task
                        row=json.loads(receipt)
                        if grade is None:  # Ancienne demande déjà archivée.
                            snapshot={}
                            self.check_member(lambda roster: snapshot.update(roster_member(roster,row["purchaser"])))
                            name,grade,points=snapshot["pseudo"],snapshot["rank"],snapshot["pc"]
                            self.store.execute("UPDATE pe_flashes SET pseudo=?,grade=?,points=? WHERE oid=?", (name,grade,points,oid))
                        if not pid:
                            pid=prepare_receipt(self,self.page(row["topic"]),row)
                            self.store.execute("UPDATE pe_flashes SET source_post=? WHERE oid=?", (pid,oid))
                            continue  # Mémoriser le message avant toute division, même en cas de panne.
                        published = publish_flash(self,row,pid,name,grade,points,self.fresh_archives.pop(oid,None),previous)
                        self.store.execute("UPDATE pe_flashes SET published=? WHERE oid=?", (published,oid))
            except Exception as error:
                failures+=1
                self.retry_order(oid,error)
                logging.getLogger("pn.boutique").warning("Flash du PE à reprendre pour %s (%s)",oid,type(error).__name__)
            else:
                if oid in retries:
                    self.clear_retry(oid)
        try:
            primes_podium.process_due(self)
        except Exception as error:
            logging.getLogger("pn.primes").warning("Relevé de Supervision à reprendre (%s)", type(error).__name__)
        try:
            demissions_manuelles.cycle(self)
        except Exception as error:
            logging.getLogger("pn.demissions").warning("Lecture des flashs à reprendre (%s)",type(error).__name__)
        try:
            suivi_rangs.cycle(self)
            groupes_suivi.cycle(self)
        except SessionExpired:
            # Boutique.cycle renouvelle la connexion et les liens du panneau.
            raise
        except Exception as error:
            logging.getLogger("pn.rangs").warning("Suivi à reprendre (%s)",type(error).__name__)
        if failures:
            raise OrderRetry("Des opérations restent à vérifier")
        self.has_isolated_orders=bool(retries and self.store.execute("SELECT 1 FROM order_retries LIMIT 1").fetchone())
        if not getattr(self,"ready_checked",False):
            # Sondage en situation réelle : seule la copie de consultation du compte technique est touchée.
            corrected = self.reconcile_corrected_flashes()
            self.banking("/u1")
            try:
                primes_podium.register(self)
                primes_podium.reply_form(self)
                podium_access = "verified"
            except Exception:
                podium_access = "à vérifier"
            mirror_form,total,rows,mirror=self.banking(self.tech_profile)
            display=json.loads(mirror or "{}")
            if not self.has_isolated_orders:
                display.pop("pendingStage",None)
            display["depositWatch"]=3
            display["shopHumanReview"]=1
            if corrected:
                display["reconciledPurchasePromotions"]=display.get("reconciledPurchasePromotions",0)+corrected
            display["retoursCivilsManuels"] = 1 if hasattr(self,"depart_page") else 0
            try:
                suivi_rangs.register(self)
                suivi_rangs.reply_form(self)
                display["suiviRangs"] = "908-ok" if hasattr(self, "depart_page") and self.tech_profile == "/u97" else "à vérifier"
            except Exception:
                display["suiviRangs"] = "accès à vérifier"
            # Lecture seule des formulaires d'un rang, d'un accès de pôle et de la Supervision.
            status = {"source":"panneau-v2", "reconnexion":1}
            def where(exc):
                return type(exc).__name__+"-"+"-".join(str(f.lineno) for f in traceback.extract_tb(exc.__traceback__)
                    if "groupes_" in f.filename)
            for gid in (4, 16, 7, 8, 1):
                try:
                    people, group_form, _ = groupes_admin._scan(self, gid)
                    if gid in groupes_admin.WRITABLE:
                        groupes_admin._button(group_form,"add_user_action")
                        groupes_admin._button(group_form,"user_delete_action")
                    status[str(gid)] = "ok" if people else "vide"
                except Exception as exc:
                    status[str(gid)] = where(exc)
            try:
                ordinary = list(groupes_identite._roster(self))
                leads = list(groupes_identite._leadership(self))
                sample = next(row for row in ordinary if row["grade"] in ("Major","Lieutenant","Capitaine","Brigadier"))
                groupes_identite._username(self,sample["profile"],sample["pseudo"])
                status["effectifs"] = "ok" if leads else "vide"
            except Exception as exc:
                status["effectifs"] = where(exc)
            display["groupesForum"] = status
            display["suggestions"] = getattr(self,"suggestions_status","v1-indisponible")
            display.update(total=total,rows=[{k:r[k] for k in ("id","topic","time","kind","item","amount","state") if k in r} for r in rows],
                           service="boutique-membres-v2",peFlashForum=8,peFlashFormat="grade-total",peFlashAuthor="validator-native-post",peFlashProgress=5,pePurchasePromotion=1,founderReadback="verified-native-register",weeklyRecruitmentRewards=1,podiumRegisterAccess=podium_access,checkedAt=int(time.time()*1000))
            own=json.dumps(display,ensure_ascii=False,separators=(",",":"))
            self.send(mirror_form,"submit",{MIRROR:own})
            _,again,confirmed,published=self.banking(self.tech_profile)
            if (total,rows,own)!=(again,confirmed,published):
                raise RuntimeError("Le témoin du service n'a pas été relu")
            self.ready_checked=True

    def init_founder(self):
        form,*_=self.native_banking(self.tech_profile)
        field=unique(form.select(f'textarea[name="{FOUNDER_REGISTER}"]'))
        if field.get_text().strip():
            self.banking("/u1")
            return
        _,total,rows,_=self.native_banking("/u1")
        if total!=50 or any(r.get("kind")=="purchase" and r.get("state")=="pending" for r in rows):
            raise ValueError("La reprise doit correspondre aux 50 crédits disponibles autorisés")
        register=json.dumps(dict(buyer="/u1",total=total,rows=rows),ensure_ascii=False,separators=(",",":"))
        self.send(form,"submit",{FOUNDER_REGISTER:register})
        if self.banking("/u1")[1:3]!=(total,rows):
            raise RuntimeError("Reprise du solde non confirmée")
