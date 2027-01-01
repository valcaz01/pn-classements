"""Traitement des validations de PE du pilote Boutique (compte forum u1)."""
import math
import re
from datetime import datetime
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


BUYER = "/u1"
PRICE = 25
PARIS = ZoneInfo("Europe/Paris")
# Même plafond inclusif que le formulaire des notations et la liste des effectifs.
# Le grade de Commissaire et les grades sur nomination n'ont pas de passage automatique.
PROMOTIONS = {
    "Brigadier": (10, "Brigadier-chef"), "Brigadier-chef": (10, "Major"),
    "Major": (20, "Lieutenant"), "Lieutenant": (30, "Capitaine"),
    "Capitaine": (40, "Commandant"), "Commandant": (50, "Commissaire adjoint"),
    "Commissaire adjoint": (60, "Commissaire"),
}
ORDER_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
TOPIC = re.compile(r"/t([1-9]\d*)(?:-[a-zA-Z0-9-]+)")
# Les liens de la boutique conservent les underscores du pseudo Forumactif.
SHOP_TOPIC = re.compile(r"/t([1-9]\d*)-[a-zA-Z0-9_-]+")


def week(row):
    return datetime.fromtimestamp(row["time"] / 1000, PARIS).date().isocalendar()[:2]


def reservation(balance, rows, order_id, topic_path):
    """Les champs privés du compte et le sujet de la commande doivent correspondre."""
    if not ORDER_ID.fullmatch(order_id) or not SHOP_TOPIC.fullmatch(topic_path):
        raise ValueError("Référence de commande invalide")
    matches = [r for r in rows if r.get("id") == order_id]
    if len(matches) != 1:
        raise ValueError("Réservation introuvable ou ambiguë")
    row = matches[0]
    target = urlsplit(row.get("topic", ""))
    if (row.get("kind"), row.get("item"), row.get("purchaser"), row.get("amount")) != (
        "purchase", "pe", BUYER, PRICE
    ) or target.netloc or target.scheme or target.path != topic_path:
        raise ValueError("Cette opération ne correspond pas au PE de test")
    if row["state"] == "done":
        return row
    if row["state"] != "pending":
        raise ValueError("Cette réservation est close")
    if any(r is not row and r.get("kind") == "purchase" and r.get("item", "pe") == "pe"
           and r.get("state") in ("pending", "done") and week(r) == week(row) for r in rows):
        raise ValueError("Un PE a déjà été commandé cette semaine")
    held = sum(r["amount"] for r in rows if r.get("kind") == "purchase" and r.get("state") == "pending")
    if type(balance) is not int or balance < held or held < PRICE:
        raise ValueError("La banque ne couvre pas les crédits réservés")
    return row


def add_point(member, on_date=None):
    total = member["pc"] + 1
    step = PROMOTIONS.get(member.get("rank"))
    if step and total > step[0]:
        member["rank"] = step[1]
        member["since"] = (on_date or datetime.now(PARIS).date()).isoformat()
        total = max(0, total - step[0] - 1)
    member["pc"] = math.floor(total * 2 + 0.5) / 2


def credit_member(roster):
    def is_buyer(member):
        url = urlsplit(member.get("profileUrl", ""))
        return (url.scheme, url.hostname) in (
            ("https", "www.pn-rpg.fr"), ("https", "pn-rpg.fr"), ("https", "pn-rpg.forumactif.com"),
            ("", None)
        ) and unquote(url.path).rstrip("/") == BUYER
    members = [member for member in roster["members"] if is_buyer(member)]
    if len(members) != 1 or members[0]["pseudo"].casefold() != "sami75.19":
        raise ValueError("Fiche de sami75.19 absente ou ambiguë")
    points = members[0].get("pc")
    if type(points) not in (int, float) or not math.isfinite(points):
        raise ValueError("Solde de PE illisible")
    add_point(members[0])


def settle(forum, decision):
    """L'adaptateur authentifie l'auteur du message natif et conserve les reçus durables."""
    order_id, topic, reviewer = decision
    if reviewer not in forum.reviewers():
        raise PermissionError("Validation réservée aux groupes Supervision et Direction")
    balance, rows = forum.bank()
    row = reservation(balance, rows, order_id, topic)
    if row["state"] == "pending":
        forum.check_member(credit_member)
        forum.debit_once(order_id, reviewer, balance, rows)
    balance, rows = forum.bank()
    if reservation(balance, rows, order_id, topic)["state"] != "done":
        raise RuntimeError("Débit non confirmé par relecture")
    forum.ensure_point(order_id, credit_member)
