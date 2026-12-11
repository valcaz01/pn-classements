from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "serveur"))
from boutique_pe import reservation, settle

OID="45ee25ec-8016-44f9-8a4c-9e80d82a7ea3"
PATH="/t888-achat"
ROW={"id":OID,"topic":PATH,"kind":"purchase","item":"pe","purchaser":"/u1","amount":25,"time":1796990000000,"state":"pending"}

class Sim:
    def __init__(self):
        self.rows=[deepcopy(ROW)]
        self.total=50
        self.roster={"members":[{"pseudo":"sami75.19","profileUrl":"/u1","pc":2}]}
        self.marker=set()
        self.fail=False

    def reviewers(self):
        return {"/u6"}

    def bank(self):
        return self.total,deepcopy(self.rows)

    def ensure_point(self,oid,credit):
        if oid not in self.marker:
            credit(self.roster)
            self.marker.add(oid)

    def check_member(self, credit):
        credit(deepcopy(self.roster))

    def debit_once(self,oid,reviewer,total,rows):
        if self.fail:
            self.fail=False
            raise TimeoutError()
        self.total-=25
        self.rows[0]["state"]="done"

class Tests(unittest.TestCase):
    def test_allowed_once_and_retry(self):
        f=Sim()
        f.fail=True
        with self.assertRaises(TimeoutError):settle(f,(OID,PATH,"/u6"))
        self.assertEqual((f.total,f.marker),(50,set()))
        settle(f,(OID,PATH,"/u6"))
        settle(f,(OID,PATH,"/u6"))
        self.assertEqual((f.total,f.roster["members"][0]["pc"]),(25,3))

    def test_private_buyer_product_price_topic_state(self):
        for key,val in dict(amount=50,purchaser="/u8",item="vip",topic="/t123-autre",state="cancel").items():
            f=Sim()
            f.rows[0][key]=val
            with self.assertRaises(ValueError):settle(f,(OID,PATH,"/u6"))
            self.assertEqual((f.total,f.marker),(50,set()))

    def test_authorization_and_week(self):
        f=Sim()
        with self.assertRaises(PermissionError):settle(f,(OID,PATH,"/u99"))
        f.rows.append(dict(ROW,id="another",state="done"))
        with self.assertRaises(ValueError):settle(f,(OID,PATH,"/u6"))
        self.assertEqual((f.total,f.marker),(50,set()))

    def test_funds_and_no_matching_member(self):
        f=Sim()
        f.total=24
        with self.assertRaises(ValueError):settle(f,(OID,PATH,"/u6"))
        f.total=50
        f.roster["members"].clear()
        with self.assertRaises(ValueError):settle(f,(OID,PATH,"/u6"))
        self.assertEqual((f.total,f.marker),(50,set()))
