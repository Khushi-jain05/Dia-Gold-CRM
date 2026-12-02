"""Parties to Tally (client's list 1 Dec, next step) on the demo data, with a
stand-in Tally XML server.

    python tests/tally_parties.py
"""
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-tally-")

from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.services.demo_data import load_demo
with SessionLocal() as _s:
    load_demo(_s)
    _s.commit()
from diagold.db.models import Account
from diagold.services import tally as T

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


with SessionLocal() as s:
    a = Account(code="TLY1", name="R & K Jewellers <Delhi>", account_type="Client",
                group_name="Accounts Receivable", address="12 Karol Bagh\nGali 4", city="Delhi",
                state="Delhi", gstin="07ABCDE1234F1Z5", pan="ABCDE1234F", phone="011-555",
                opening_balance=15000, opening_balance_type="Dr", credit_days=30)
    w = Account(code="TLY2", name="Ramesh Karigar", account_type="Worker",
                group_name="Accounts Payable", opening_balance=2500, opening_balance_type="Cr")
    s.add_all([a, w])
    s.flush()
    check("client -> Sundry Debtors", T.tally_group(a), "Sundry Debtors")
    check("karigar -> Sundry Creditors", T.tally_group(w), "Sundry Creditors")
    accs = T.parties(s, ["clients", "workers"])
    check("both kinds picked", {a.id, w.id} <= {x.id for x in accs}, True)
    check("suppliers left out when not ticked",
          any((x.account_type or "").lower() == "supplier" for x in accs), False)
    xml = T.envelope([a, w], "Dia Gold 2026-27")
    root = ET.fromstring(xml)                        # well-formed, names escaped
    leds = root.findall(".//LEDGER")
    check("two ledgers", len(leds), 2)
    la = leds[0]
    check("name kept with & and <>", la.get("NAME"), "R & K Jewellers <Delhi>")
    check("Dr opening is negative in Tally", la.findtext("OPENINGBALANCE"), "-15000.00")
    check("Cr opening is positive", leds[1].findtext("OPENINGBALANCE"), "2500.00")
    check("address lines + city", [e.text for e in la.findall("ADDRESS.LIST/ADDRESS")],
          ["12 Karol Bagh", "Gali 4", "Delhi"])
    check("GSTIN / state / PAN", (la.findtext("PARTYGSTIN"), la.findtext("LEDSTATENAME"),
                                  la.findtext("INCOMETAXNUMBER")),
          ("07ABCDE1234F1Z5", "Delhi", "ABCDE1234F"))
    check("credit days", la.findtext("BILLCREDITPERIOD"), "30 Days")
    check("company", root.findtext(".//SVCURRENTCOMPANY"), "Dia Gold 2026-27")

    got = {}

    class Tally(BaseHTTPRequestHandler):
        def do_POST(self):
            got["body"] = self.rfile.read(int(self.headers["Content-Length"])).decode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<RESPONSE><CREATED>1</CREATED><ALTERED>1</ALTERED>"
                             b"<ERRORS>0</ERRORS></RESPONSE>")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Tally)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    r = T.send(xml, f"http://127.0.0.1:{srv.server_port}")
    check("Tally's counts read back", (r["created"], r["altered"], r["errors"]), (1, 1, 0))
    check("the XML reached Tally", "Ramesh Karigar" in got.get("body", ""), True)
    try:
        T.send(xml, "http://127.0.0.1:1", timeout=3)
        check("Tally closed -> clear message", False, True)
    except ConnectionError as exc:
        check("Tally closed -> clear message", "port 9000" in str(exc), True)
    s.rollback()

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
