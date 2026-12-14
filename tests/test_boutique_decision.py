import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "serveur"))
from boutique_forum import Forum, requested_decision, result_message

OID = "45ee25ec-8016-44f9-8a4c-9e80d82a7ea3"


def parse(html):
    return BeautifulSoup(html, "html.parser")


def page(body):
    return parse('<main id="main-content"><div class="post"><div class="postprofile-name">'
                 '<a href="/u6">Supervision</a></div><div class="postbody"><div class="content">'
                 + body + '</div></div><ul class="profile-icons"><a href="/post?p=17&amp;mode=editpost">'
                 '</a></ul></div></main>')


class DecisionTests(unittest.TestCase):
    def test_long_reason_is_preserved_in_decision_and_receipt(self):
        reason = "Un premier paragraphe. " * 120 + "\nFin du motif."
        body = f'<div id="pn-review-cancel-{OID}"><div class="pn-review-reason">{reason}</div></div>'
        self.assertEqual(requested_decision(parse(body), OID), ("cancel", reason))
        receipt = result_message(dict(id=OID, state="cancel", kind="purchase", item="pe", amount=25, reason=reason))
        self.assertIn(reason, parse(receipt).get_text())
        self.assertIsNone(requested_decision(parse(body.replace(reason, "  ")), OID))

    def test_scoped_marker_reason_and_legacy(self):
        body = f'<div id="pn-review-cancel-{OID}"><div class="pn-review-reason">Pièce &lt;manquante&gt;</div></div>'
        self.assertEqual(requested_decision(parse(body), OID), ("cancel", "Pièce <manquante>"))
        self.assertIsNone(requested_decision(parse(body), "other"))
        self.assertIsNone(requested_decision(parse("<blockquote>"+body+"</blockquote>"), OID))
        self.assertEqual(requested_decision(parse("Validation boutique PN · 1 PE · "+OID), OID), ("done", None))

    def test_final_edit_is_verified_and_retry_is_idempotent(self):
        row = dict(id=OID, topic="/t88-achat", state="done", reviewedBy="/u6",
                   amount=25, balanceBefore=50, balanceAfter=25)
        decision = f'<div id="pn-review-done-{OID}">Validation en cours</div>'
        expected = result_message(row)
        form = parse('<form name="post"><input name="mode" value="editpost"><input name="p" value="17">'
                     f'<textarea name="message">{decision.replace("<","&lt;")}</textarea></form>')
        forum = Forum()
        forum.page = Mock(side_effect=[form, page(expected)])
        forum.send = Mock()
        forum.finish_reply(page(decision), row)
        forum.finish_reply(page(expected), row)
        self.assertEqual(forum.send.call_count, 1)
        self.assertIn("50 crédits", expected)
        self.assertIn("25 crédits", expected)
        self.assertNotIn(OID, parse(expected).get_text())

    def test_refusal_shows_reason_and_identical_balances(self):
        body = parse(result_message(dict(id=OID, state="cancel", amount=25, reason="<b>Motif</b>",
                                         balanceBefore=50, balanceAfter=50)))
        self.assertEqual(body.select_one(".pn-review-reason").get_text(), "<b>Motif</b>")
        self.assertEqual(body.get_text().count("50 crédits"), 2)
