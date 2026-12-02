"""Party accounts to Tally (client's list, 1 Dec 2026: "Next step - Parties
A/c updation with Tally").

The CRM's party ledgers (clients, suppliers, karigars) as Tally ledger
masters, in Tally's XML import format - the same for Tally Prime and Tally
ERP 9:

* **File** - Tally: Import ▸ Masters (Prime) / Gateway ▸ Import Data ▸
  Masters (ERP 9), pick the file; for a ledger Tally already has, its import
  option (Combine / Replace / Ignore duplicates) decides.
* **Direct** - POSTed to Tally running on the network with its XML server on
  (F1 Help ▸ Settings ▸ Connectivity: "TallyPrime acts as Server", port 9000);
  Tally answers with how many ledgers it created / altered and any errors.

Only masters: name, group (Sundry Debtors / Sundry Creditors), address, state,
GSTIN, PAN, contact, credit days and the opening balance on the CRM master.
Bills and receipts are not sent (not asked yet - TO CONFIRM with the client).
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any, Iterable
from xml.sax.saxutils import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from diagold.db.models import Account
from diagold.services import settings

URL = "tally.url"
COMPANY = "tally.company"
DEFAULT_URL = "http://localhost:9000"

# Tally's own groups the CRM's groups / account types go under.
TALLY_GROUPS = ("Sundry Debtors", "Sundry Creditors", "Bank Accounts", "Cash-in-Hand",
                "Duties & Taxes", "Loans (Liability)", "Loans & Advances (Asset)",
                "Capital Account", "Current Assets", "Current Liabilities",
                "Direct Expenses", "Indirect Expenses", "Direct Incomes", "Indirect Incomes",
                "Sales Accounts", "Purchase Accounts")
KINDS = {"clients": ("Client", "Customer"), "suppliers": ("Supplier", "Vendor"),
         "workers": ("Worker", "Karigar")}


def tally_group(acc: Account) -> str:
    """The Tally group of a party: the CRM group when it is one of Tally's
    own, else Sundry Debtors for clients and Sundry Creditors for the rest."""
    g = (acc.group_name or "").strip()
    for t in TALLY_GROUPS:
        if g.lower() == t.lower():
            return t
    if g.lower() in ("accounts receivable", "debtors"):
        return "Sundry Debtors"
    if g.lower() in ("accounts payable", "creditors"):
        return "Sundry Creditors"
    return "Sundry Debtors" if (acc.account_type or "").lower() in ("client", "customer") \
        else "Sundry Creditors"


def parties(session: Session, kinds: Iterable[str] = ("clients", "suppliers", "workers"),
            active_only: bool = True) -> list[Account]:
    types = {t.lower() for k in kinds for t in KINDS.get(k, ())}
    q = select(Account).order_by(Account.name)
    if active_only:
        q = q.where(Account.is_active == True)  # noqa: E712
    return [a for a in session.scalars(q) if (a.account_type or "").lower() in types]


def _amount(acc: Account) -> str:
    """Tally keeps a debit opening as a negative figure."""
    amt = Decimal(str(acc.opening_balance or 0))
    if (acc.opening_balance_type or "Dr").strip().lower().startswith("d"):
        amt = -amt
    return f"{amt:.2f}"


def _t(v: Any) -> str:
    return escape(str(v or "").strip())


def ledger_xml(acc: Account) -> str:
    lines = [ln.strip() for ln in re.split(r"[\r\n]+", acc.address or "") if ln.strip()]
    if acc.city and acc.city.strip() and not any(acc.city.lower() in ln.lower() for ln in lines):
        lines.append(acc.city.strip())
    addr = "".join(f"<ADDRESS>{_t(ln)}</ADDRESS>" for ln in lines)
    parts = [
        f'<LEDGER NAME="{_t(acc.name)}">',
        f"<NAME.LIST TYPE=\"String\"><NAME>{_t(acc.name)}</NAME></NAME.LIST>",
        f"<PARENT>{_t(tally_group(acc))}</PARENT>",
        "<ISBILLWISEON>Yes</ISBILLWISEON>",
        f"<OPENINGBALANCE>{_amount(acc)}</OPENINGBALANCE>",
    ]
    if addr:
        parts.append(f'<ADDRESS.LIST TYPE="String">{addr}</ADDRESS.LIST>')
    for tag, val in (("LEDSTATENAME", acc.state), ("COUNTRYNAME", "India"),
                     ("PARTYGSTIN", acc.gstin), ("INCOMETAXNUMBER", acc.pan),
                     ("LEDGERCONTACT", acc.contact_person), ("LEDGERPHONE", acc.phone),
                     ("LEDGERMOBILE", acc.whatsapp_no), ("EMAIL", acc.email)):
        if val and str(val).strip():
            parts.append(f"<{tag}>{_t(val)}</{tag}>")
    if acc.gstin and acc.gstin.strip():
        parts.append("<GSTREGISTRATIONTYPE>Regular</GSTREGISTRATIONTYPE>")
    if acc.credit_days:
        parts.append(f"<BILLCREDITPERIOD>{int(acc.credit_days)} Days</BILLCREDITPERIOD>")
    parts.append("</LEDGER>")
    return "".join(parts)


def envelope(accounts: list[Account], company: str = "") -> str:
    company_var = (f"<STATICVARIABLES><SVCURRENTCOMPANY>{_t(company)}</SVCURRENTCOMPANY>"
                   "</STATICVARIABLES>") if company.strip() else ""
    body = "".join(f'<TALLYMESSAGE xmlns:UDF="TallyUDF">{ledger_xml(a)}</TALLYMESSAGE>'
                   for a in accounts)
    return ("<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY>"
            "<IMPORTDATA><REQUESTDESC><REPORTNAME>All Masters</REPORTNAME>"
            f"{company_var}</REQUESTDESC><REQUESTDATA>{body}</REQUESTDATA></IMPORTDATA>"
            "</BODY></ENVELOPE>")


def send(xml: str, url: str, timeout: int = 60) -> dict[str, int | str]:
    """POST to Tally's XML server; its counts back - CREATED, ALTERED, ERRORS
    (and the first error line, when there is one)."""
    req = urllib.request.Request(url, data=xml.encode("utf-8"), method="POST",
                                 headers={"Content-Type": "text/xml;charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            reply = r.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(f"Tally not reachable at {url} - is Tally open with its "
                              f"XML server on (port 9000)? {exc}") from exc
    out: dict[str, int | str] = {}
    for tag in ("CREATED", "ALTERED", "DELETED", "IGNORED", "ERRORS", "EXCEPTIONS"):
        m = re.search(rf"<{tag}>(\d+)</{tag}>", reply)
        out[tag.lower()] = int(m.group(1)) if m else 0
    m = re.search(r"<LINEERROR>(.*?)</LINEERROR>", reply, re.S)
    out["first_error"] = m.group(1).strip() if m else ""
    return out


def url(session: Session) -> str:
    return settings.get_setting(session, URL, DEFAULT_URL) or DEFAULT_URL


def company(session: Session) -> str:
    return settings.get_setting(session, COMPANY, "") or ""
