"""Key/value settings, and the menu flags built on them (T-07).

The client said only two Production-Planning items are used day to day and
the rest should be dropped - but has not yet named the two (C-01). So every
item is a switch in configuration: the ones demonstrated and explained on the
call are on by default, the rest are off, and when the client answers the
menu is trimmed here, not in code.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from diagold.db.models import AppSetting
from diagold.db.session import SessionLocal

# Production-Planning items shown until the client names the two that
# survive. Demonstrated and explained: Job Mapping, Job Card Bag, Job History,
# Printing Options, Inv Return - plus Order and Stone Issue, which feed them.
# Hidden until confirmed: WIP Job Card, Job Card, In-House, Day Book, Reports.
PP_DEFAULT_VISIBLE: frozenset[str] = frozenset({
    "production_planning.order",
    "production_planning.stone_issue",
    # 12 Oct video: Job Card explodes the order into jobs before mapping.
    "production_planning.job_card",
    "production_planning.job_mapping",
    "production_planning.job_card_bag",
    "production_planning.job_history",
    "production_planning.printing_options",
    "production_planning.inv_return",
    # 18 Sept: the client walked every report and asked for two of them to
    # replace his Google Sheet, so Reports (and the opening-balance screen
    # they depend on) are on.
    "production_planning.reports",
    "production_planning.opening_stone",
    # Day Book ▸ - the Production-Planning day books (12 Oct video order).
    "production_planning.pp_day_book",
})
# Order and its Day Book moved to the Order menu (12 Oct video) but kept their
# keys; they are no longer Production-Planning switches and always show.
ALWAYS_SHOWN: frozenset[str] = frozenset({
    "production_planning.order", "production_planning.day_book"})

# Menu items outside Production Planning that are switched off by default but
# kept in the code, so the client can bring one back from Tools > Option
# (2 Oct Session 3, TR8 - "hidden by configuration, not deleted").
MENU_DEFAULT_HIDDEN: dict[str, str] = {
    "manufacturing.waxing": "Manufacturing ▸ Waxing - \"not of any use\" (2 Oct D2)",
    "purchase.approval": "Purchase ▸ Approval - approvals are on the sale side (2 Oct D3)",
    "purchase.approval_return": "Purchase ▸ Approval Return - sale side only (2 Oct D3)",
    "purchase.stone_approval": "Purchase ▸ Stone Approval - until confirmed (2 Oct C-03)",
    "purchase.stone_app_return": "Purchase ▸ Stone App Return - until confirmed (2 Oct C-03)",
    # 2 Oct D3: Purchase holds Opening Stock, Ready Items (+ Return), Metal and
    # Stones; the rest is pending the client's word (C-03 / Q5).
    "purchase.metal_debit_note": "Purchase ▸ Debit Note (Metal) - until confirmed (2 Oct C-03)",
    "purchase.stone_debit_note": "Purchase ▸ Debit Note (Stone) - until confirmed (2 Oct C-03)",
    "purchase.parts_moulds": "Purchase ▸ Parts / Moulds - until confirmed (2 Oct C-03)",
    "purchase.settings": "Purchase ▸ Settings - not discussed (2 Oct)",
    # Manufacturing items the PDF keeps (2 Oct §4.2) but nobody has explained
    # yet (Extra Issue: 28 Sept Q8; Stamping / Engraving and Repair Issue:
    # 28 Sept C-04) - off until they are, so the menu shows only what works.
    "manufacturing.repair_issue": "Manufacturing ▸ Repair Issue - to be explained (28 Sept C-04)",
    "manufacturing.extra_issue": "Manufacturing ▸ Extra Issue - to be explained (28 Sept Q8)",
    "manufacturing.stamping_engraving": "Manufacturing ▸ Stamping / Engraving List - to be "
                                        "explained (28 Sept C-04)",
    # Inventory items the 2 Oct recording lost - to be re-explained (C-05).
    "inventory.parts_mould": "Inventory ▸ Parts / Mould - not discussed (2 Oct)",
    "inventory.physical_stock": "Inventory ▸ Physical Stock - to be re-explained (2 Oct C-05)",
    "inventory.ready_item_receipt": "Inventory ▸ Ready Item Receipt - to be re-explained (2 Oct C-05)",
    # M.I.S. reports that were empty in legacy (9 Oct §4.10, §4.16, §4.23,
    # §4.29) - built, but off until the client ranks them (C-06 / Q1).
    "report.rejection_register": "M.I.S. ▸ Rejection Register - empty in legacy (9 Oct Q1)",
    "report.kundan_register": "M.I.S. ▸ KM Register - only if kundan work is done (9 Oct Q1)",
    "report.goods_not_delivered": "M.I.S. ▸ Goods Sold But Not Delivered - empty in legacy "
                                  "(9 Oct Q1)",
    "report.in_approval_status": "M.I.S. ▸ In-Approval Status - empty in legacy; same as "
                                 "Ready Stock Approval Balance (9 Oct Q1)",
    # Screens open as tabs here, so the legacy window arrangement has nothing to do.
    "window.cascade": "Window ▸ Cascade - screens open as tabs, nothing to arrange",
    "window.tile": "Window ▸ Tile - screens open as tabs, nothing to arrange",
}

# Behaviour switches (Tools > Option). Metal / mould / finding returns are
# "not used, never needed" (18 Sept D1) - off unless the client says otherwise.
FLAGS: dict[str, tuple[str, bool]] = {
    "pp.return_other_classes": ("Return to Inventory: show Metal / Mould / Finding classes", False),
    # 28 Sept Q3: off = the karigar owes only loss beyond the allowed %, as
    # the legacy Worker Ledger shows; on = every gram lost is owed.
    # Negative stock (28 Sept Q6) is a three-way choice, kept as the setting
    # "inventory.negative_stock" = block / warn / allow (default warn; going on past
    # the warning is logged for the admin - 1 Dec video).
    # Legacy asks "Save? Yes / No" before every save; staff expect it.
    # 5 Oct T-05 - legacy Option "Client wise price chart applicable"; on by
    # default since 23 Nov (a client on a chart is priced from it at once).
    "sale.client_chart": ("Client wise price chart applicable - a sale ticks \"Prices From "
                          "Client Chart\" when the client is on a chart", True),
    "ui.confirm_save": ("Ask \"Save? Yes / No\" before every save", True),
    "loss.charge_all": ("Worker ledger: karigar is charged for ALL loss, not only the excess "
                        "over the allowed % (to confirm - 28 Sept Q3)", False),
}
_MENU_PREFIX = "menu."


def get_setting(session: Session, key: str, default: str = "") -> str:
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    return row.value if row is not None else default


def set_setting(session: Session, key: str, value: str, user: str = "") -> None:
    """Store a value; who changed it and when is kept when it changes."""
    from datetime import datetime
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    if row is None:
        session.add(AppSetting(key=key, value=value, changed_by=user,
                               changed_at=datetime.now()))
    elif row.value != value:
        row.value = value
        row.changed_by, row.changed_at = user, datetime.now()
    session.flush()


def changed_info(session: Session, key: str) -> tuple[str, Any]:
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    return (row.changed_by, row.changed_at) if row is not None else ("", None)


# --------------------------------------------------------------------------
# Tools > Option settings tree (5 Oct §4.6, T-11): the legacy sections with
# Particulars / Value / Description; values are typed (bool / text / choice).
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Setting:
    section: str
    key: str
    label: str
    kind: str                  # bool / text / choice
    default: str
    description: str
    choices: tuple[tuple[str, str], ...] = ()


SECTIONS: tuple[str, ...] = ("Item SKU", "Order & Quotation", "Purchase", "Production Planning",
                             "Manufacturing", "Costing", "Inventory", "Accounts", "Sales",
                             "Others")
SETTINGS_TREE: tuple[Setting, ...] = (
    Setting("Order & Quotation", "opt.cref_applicable", "C-ref Applicable", "bool", "0",
            "Client reference used in quotation / order or not (the order print shows C-Ref "
            "only when on)"),
    Setting("Order & Quotation", "opt.add_sku_description", "Add SKU Description", "bool", "1",
            "Add the SKU description at order entry and on the order print"),
    Setting("Order & Quotation", "opt.show_price_in_print", "Show/Hide Price in PrintOut",
            "bool", "1", "Price on the order confirmation print"),
    Setting("Order & Quotation", "flag.sale.client_chart", "Client wise price chart applicable",
            "bool", "1", "Use the client's price chart (sale / approval tick Prices From "
                         "Client Chart for a client on a chart)"),
    Setting("Production Planning", "flag.pp.return_other_classes",
            "Return to Inventory: Metal / Mould / Finding classes", "bool", "0",
            "Show the other classes on Rtn To Inv"),
    Setting("Production Planning", "pp.remark_stones_used",
            "Rewrite the Order Remark with the stones used", "bool", "1",
            "After each receipt the order remark becomes \"daank/167/12.02, DIA./412/5.55, "
            "...\" - the stones in the piece, as the legacy does (12 Oct). One-job orders "
            "only"),
    Setting("Production Planning", "pp.receive_weight_optional",
            "Processes received without a weight", "text", "CASTING",
            "Comma-separated process names whose receipt may be saved with no gross / net "
            "even when the issue was weighed (19 Oct meeting: \"casting me metal receive "
            "don't mandatory\"). The next process then goes out at the last weight"),
    Setting("Others", "img.roots", "Image folders", "text",
            r"\\Server2\d\JewelleryER_25\Images",
            "Where product photos are, named <SKU>.jpg as in the legacy app (17 Nov). Several "
            "folders: separate with ;  - e.g. the 2025 and 2026 installs' Images folders. A "
            "photo attached to a SKU is copied into the first one"),
    Setting("Sales", "sale.repair_bill_only",
            "Repaired piece back to its client: bill the repair only", "bool", "1",
            "A piece out of a repair job sold to the client of the repair order is priced "
            "for the metal added, the NEW stones, setting and labour - not the whole piece "
            "again (17 Nov, to confirm: Q148). Off = the whole piece"),
    Setting("Production Planning", "pp.issue_net_less_stones",
            "Issue net = gross less the stones going out", "bool", "0",
            "On: an issue sending stones with the step (F3) and net typed equal to gross "
            "takes their carats / 5 off the net - job 25002 final setting 12.000 with "
            "3.300 ct -> 11.340 (17 Nov, to confirm: Q150). Off: they come off on the receipt "
            "- as the legacy NS-1430 final setting: issued 49.100 / 49.100 with 53.520 ct, "
            "received 47.784, loss 2.68 % (on, that job reads -24.45 %)"),
    Setting("Production Planning", "pp.repair_start_process",
            "A repair job's route starts at", "text", "HandMade",
            "Job Mapping on a repair job (a sold piece back on a Repair order) drops the "
            "group's steps before this process - the legacy repair job 30283 went "
            "HM CLR PP ST FP fs Meena Puwai, pending at HandMade (17 Nov). Blank = whole group"),
    Setting("Production Planning", "pp.jobs_on_order_save",
            "Allot jobs when the order is saved", "bool", "0",
            "Off = the legacy way (12 Oct video): an order's lines wait in Production - "
            "Planning ▸ Job Card ▸ Show Orders (Pending Orders For Explode) and the Job Card "
            "makes the jobs, with Prod Pcs and Job/Pcs. On = one job per line on save"),
    Setting("Production Planning", "pp.ask_merge_jobs",
            "Ask \"Do you want to merge jobs?\" on a multi-job issue", "bool", "1",
            "Yes keeps the ticked jobs together: each keeps its own weights and stones, "
            "and ticking one on a later voucher ticks the rest (12 Oct video) - what the "
            "legacy merge does is to confirm (question 115)"),
    Setting("Manufacturing", "loss.allowance_basis", "Loss allowance worked on", "choice",
            "issued", "Allowance % x the weight issued (5 Oct) or received back",
            (("issued", "Weight issued"), ("received", "Weight received back"))),
    Setting("Manufacturing", "loss.allowance_cap", "Allowance limited to the actual loss",
            "bool", "0", "Off (17 Nov, CHANDAN MONDAL ledger): ALW % x issued on every receipt, "
            "a gain too. On: never more than the loss, none on a gain (the MANIK JI rows of "
            "5 Nov) - until the client confirms (Q143)"),
    Setting("Manufacturing", "flag.loss.charge_all", "Charge the karigar for all loss", "bool",
            "0", "On = every gram lost is owed, not only the excess over the allowed %"),
    Setting("Manufacturing", "repair.carry_stones", "Repair: carry the old stones forward",
            "bool", "1", "A repair job keeps the old piece's stones (status OLD) and adds the "
            "stones issued in repair (NEW), as the legacy MFG TR Stone [only Repair] shows - "
            "UNCONFIRMED: the 2 Oct notes said stone detail is not carried (9 Oct Q5)"),
    Setting("Costing", "pricing.tag_display", "Tag price on the tag", "choice", "thousands",
            "How the tag prints the price (3,05,330.12 -> 305)",
            (("thousands", "In thousands (305)"), ("full", "Full price"))),
    Setting("Others", "opt.subcontract_costing", "Sub-Contract Costing Enable", "bool", "0",
            "Sub-contract costing (not used yet - to confirm)"),
    Setting("Sales", "sale.salesperson_required", "Sales Person required on a sale", "bool",
            "0", "Refuse a Ready Stock Sale with no Sales Person - the legacy field was always "
            "blank, so Sales MIS 'Sales Person Wise' showed one line (to confirm, 9 Oct Q3)"),
    Setting("Inventory", "stock.refuse_tag_zero", "Refuse a piece into stock with TAG 0", "bool",
            "1", "Ready Items purchase / opening and MFG transfer need a tag price (9 Oct: SR 172 "
            "BELGEE NS-2958 came in at TAG 0). A transfer line ticked Repair (tag 0) is let "
            "through"),
    Setting("Inventory", "inventory.negative_stock", "When a location would go below zero",
            "choice", "warn", "Warn, then allow - and the admin is told (Negative Stock "
            "Alerts) / block the save / allow silently",
            (("warn", "Warn, then allow"), ("block", "Block the save"),
             ("allow", "Allow silently"))),
    Setting("Others", "opt.multi_currency", "Allow Multi-Currency", "bool", "1",
            "Currency choice on the sale voucher"),
    Setting("Others", "flag.ui.confirm_save", "Ask \"Save? Yes / No\" before every save",
            "bool", "1", "Legacy asks before every save"),
    Setting("Others", "whatsapp.enabled", "WhatsApp: message the customer on dispatch", "bool",
            "0", "When a sale is dispatched (Ship Date + Ship By), message the customer if "
            "they opted in on the Account master (9 Oct A4 - text and trigger to confirm, Q12)"),
    Setting("Others", "whatsapp.provider", "WhatsApp: provider", "choice", "sandbox",
            "Sandbox logs the message without sending; Meta = WhatsApp Cloud API",
            (("sandbox", "Sandbox (log only)"), ("meta", "Meta WhatsApp Cloud API"))),
    Setting("Others", "whatsapp.phone_number_id", "WhatsApp: phone number id", "text", "",
            "Cloud API phone number id of Dia Gold's business number"),
    Setting("Others", "whatsapp.token", "WhatsApp: access token", "text", "",
            "Cloud API permanent access token"),
    Setting("Others", "whatsapp.template_name", "WhatsApp: template name", "text", "",
            "Approved template for dispatch (body variables: party, invoice no, pcs, ship "
            "date, ship by, tracking no, expected date). Blank = plain text"),
    Setting("Others", "whatsapp.language", "WhatsApp: template language", "text", "en",
            "Template language code, e.g. en or hi"),
    Setting("Others", "whatsapp.dispatch_text", "WhatsApp: message text", "text",
            "Dear {party}, your order has been dispatched from Dia Gold.",
            "The message; {party} {vrno} {pcs} {ship_date} {ship_by} {tracking} "
            "{tracking_no} {expected_date} are filled in"),
    Setting("Others", "whatsapp.test_number", "WhatsApp: test number", "text", "",
            "While testing, every message goes to this number instead of the customer"),
    Setting("Others", "opt.backup_path", "Backup Path", "text", "",
            "Folder Tools > Backup writes to (empty = DiaGoldBackups in your home folder)"),
    Setting("Others", "opt.prompt_metal_prices", "Prompt Daily Metal Prices", "bool", "0",
            "At login, open Daily Metal Rate when today's rate is not entered"),
    Setting("Others", "opt.show_export_window", "Show Export Window", "bool", "1",
            "Show the export window after the client name (legacy; kept for the client)"),
    Setting("Others", "opt.digicat_id", "DIGICAT id", "text", "1202", "DIGICAT membership ID"),
    Setting("Others", "opt.printer_name", "Printer Name", "text", "\\\\rohit\\ZD4212",
            "Printer for barcode / RFID tags (e.g. \\\\rohit\\ZD4212) - Tag Print picks it"),
    Setting("Others", "stone.polki_chart", "Stone: Polki weight chart", "text", "",
            "Standard weight of one polki per chalni size, as size=weight; ... (a range "
            "0.45-0.49 or 1.50+ allowed) - the Polki Avg Weight Chart compares with it. Blank = "
            "Dia Gold's POLKI WEIGHT sheet (6-8=0.03 ... KILWAS (1.50)+=1.50+)"),
    Setting("Others", "stone.polki_tolerance", "Stone: Polki weight tolerance %", "text", "15",
            "A polki's weight per piece may be this much (%) off the chart; more is red in the "
            "Polki Avg Weight Chart and asked about when a purchase or issue is saved"),
    Setting("Others", "tag.mode", "Tag: print as", "choice", "zpl",
            "Zebra label = each tag sent to the label printer in ZPL (as the old software); "
            "List = the tag list printed as a page on any printer",
            (("zpl", "Zebra label (ZPL)"), ("page", "List on a page"))),
    Setting("Others", "tag.dpi", "Tag: printer dpi", "choice", "300",
            "Dots per inch of the Zebra (on its label / Windows printer properties): the "
            "standard tag is sized for it",
            (("300", "300 dpi"), ("203", "203 dpi"))),
    Setting("Others", "tag.zpl_template", "Tag: ZPL layout", "text", "",
            "The tag in ZPL with {stock_no} {sku} {job_no} {c_ref} {pcs} {gross} {net} {dia} "
            "{polki} {cs} {stones} {st1_name} {st1_wt} .. {st3_wt} {price} {price_line} {pr} "
            "{metal} {size} {huid} {copies} filled in. Blank = the standard Dia Gold tag "
            "(100 x 13 mm)"),
)


def _legacy(section: str, label: str, kind: str, default: str, desc: str,
            choices: tuple[tuple[str, str], ...] = (), used: bool | str = False) -> Setting:
    """A row of the client's own Tools > Option (screenshots of 9 Oct), with
    the client's value. Rows the app does not act on yet say so."""
    import re as _re
    key = "legacy." + _re.sub(r"[^a-z0-9]+", "_", f"{section} {label}".lower()).strip("_")
    tail = {True: "", False: " (as in the old system; not used yet)",
            "fixed": " (the app always works this way; the switch is not used yet)"}[used]
    return Setting(section, key, label, kind, default, desc + tail, choices)


B = "bool"
LEGACY_SETTINGS: tuple[Setting, ...] = (
    _legacy("Item SKU", "SKU Currency", "text", "Rs",
            "This Currency is Use For Costing in SKU Master or Design Master"),
    _legacy("Item SKU", "Default Price Type", "text", "0",
            "This Price Type Will Be Show in SKU Master Or Design Master"),
    _legacy("Item SKU", "Manual Net Wt Entry", B, "0", "Net Wt Entry Calculation By Auto Or Manual"),
    _legacy("Item SKU", "Allow Stone Breakage %", B, "1", "Define Allow Stone Breakage % in Sku Master"),
    _legacy("Item SKU", "Default Metal Loss %", "text", "0", "Set Default Metal Loss %"),
    _legacy("Item SKU", "Default Avg Loss %", "text", "0", "Set Default Avg Loss %"),
    _legacy("Item SKU", "Default Stone Breakage %", "text", "0", "Set Default Stone Breakage %"),
    _legacy("Item SKU", "Manual G-Wt and N-Wt", B, "0", "Manual G-Wt and N-Wt"),
    _legacy("Purchase", "Ready Stock Purc Use Overheads %", B, "0",
            "Ready Stock Purc can be define Overheads %"),
    _legacy("Purchase", "Add Discount Column in Metal Purchase", B, "0",
            "Add Discount Column in Metal Purchase"),
    _legacy("Purchase", "Add Discount Column in Stone Purchase", B, "0",
            "Add Discount Column in Stone Purchase"),
    _legacy("Purchase", "Lock Re-Purchase of same SKU", B, "0", "True : Lock Re-Purchase of same SKU"),
    _legacy("Purchase", "UnLock Purchase of Readystock", B, "0",
            "True : UnLock Purchase of Readystock if Locked"),
    _legacy("Production Planning", "Starting Job No", "text", "25001",
            "Define Starting Job Number - the first job number when no job exists yet",
            used=True),
    _legacy("Production Planning", "Print Mould Image on Job sheet", B, "0",
            "Job Sheet Mould Images Print or Not"),
    _legacy("Production Planning", "Use X Check Function", B, "0", "Inventory X Check Enable or Disable"),
    _legacy("Production Planning", "Print Order Information on Job Sheet", B, "1",
            "Job Sheet Order Information Print or Not"),
    _legacy("Production Planning", "Set Job Mapping Manual", B, "1", "Set Job Mapping Default Value"),
    _legacy("Production Planning", "Print SType in Stone Catalouge", B, "0",
            "In-House --> Stone Catalouge Print SType"),
    _legacy("Manufacturing", "Mfg Loss % Calculation Method", "choice", "2",
            "0 : On Issue Wt  1 : On Use Wt  2 : On Return Wt. The loss allowance here is worked as "
            "set in 'Loss allowance worked on' above (5 Oct verified on issued weight) - asked",
            (("0", "0 : On Issue Wt"), ("1", "1 : On Use Wt"), ("2", "2 : On Return Wt"))),
    _legacy("Manufacturing", "Stone Entry At MFG Return", B, "1",
            "Stone Entry at the time of Setting Return", used="fixed"),
    _legacy("Manufacturing", "Use Outside Casting", B, "1", "Provision to outside casting/waxing"),
    _legacy("Manufacturing", "Print Order Dtls", B, "0", "Print Order Detail in Iss/Rtn Mfg Vouchers"),
    _legacy("Manufacturing", "Print Image", "choice", "1",
            "Print Picture in Iss/Rtn Mfg Vouchers",
            (("0", "0 : None"), ("1", "1 : Sku Image"), ("2", "2 : Process Image"))),
    _legacy("Manufacturing", "Worker Wise Sett Price", B, "0", "Define Worker Wise Setting Price in "
            "Setting Master"),
    _legacy("Manufacturing", "Waxing Issue Wt/Pcs", B, "0",
            "False : Calculate by Specific Gravity; True : Comes Metalwt From Mould"),
    _legacy("Manufacturing", "MFG Return Voucher Print With allow Dtls", B, "0",
            "False : Do not print allow Dtls; True : Print Allow Loss Wt, Allow % and allow"),
    _legacy("Manufacturing", "MFG Return Save Negative Loss Wt", B, "1",
            "False : Do not Save Negative Loss Wt; True : Save Negative Loss Wt", used="fixed"),
    _legacy("Manufacturing", "MFG Return Save Negative Gross Wt and Net Wt", B, "1",
            "False : Do not Save Negative Gross Wt and Net Wt; True : Save Negative"),
    _legacy("Manufacturing", "Add Allow Loss Value in WIP Costing", B, "0",
            "True : Add Allow Loss Value in WIP Costing"),
    _legacy("Costing", "Metal Price Comes From Metal Master", B, "1",
            "At the time of Qc to Ready Stock Metal Price Comes From Metal Rate", used="fixed"),
    _legacy("Costing", "Stone Price comes From SSKU Master (Sales Price)", B, "1",
            "At the time of Qc to Ready Stock Stone Price Comes From Stone SKU (sale price)",
            used="fixed"),
    _legacy("Costing", "Labour comes From SKU Master", B, "1",
            "At the time of Qc to Ready Stock Labour Comes From SKU Master"),
    _legacy("Costing", "Metal Price In Fine", B, "0", "Use Fine Wt To Calculate Metal Amount"),
    _legacy("Costing", "Metal Loss Add in Metal Amount", B, "1", "Add Loss % in Metal Amount"),
    _legacy("Costing", "Qc To Ready Trans Def Currency", "choice", "1", "0 : Base Curr  1 : SKU Curr",
            (("0", "0 : Base Curr"), ("1", "1 : SKU Curr"))),
    _legacy("Costing", "Qc To Ready Trans Add Stone Break Wt", B, "0",
            "Qc To Ready Trans Add Stone Break Wt"),
    _legacy("Costing", "Costing", B, "1", "Costing"),
    _legacy("Costing", "Breakage % In Qc To Ready Stock", B, "1", "Breakage % In Qc To Ready Stock"),
    _legacy("Costing", "Stone Price comes From SSKU Master (Cost Price)", B, "1",
            "At the time of Qc to Ready Stock Stone Price Comes From Stone SKU (cost price)"),
    _legacy("Costing", "Cut of Date For Mould", "text", "30/04/2014", "Cut of Date For Mould (dd/MM/yyyy)"),
    _legacy("Costing", "Cut of Date For Stone", "text", "30/04/2014", "Cut of Date For Stone (dd/MM/yyyy)"),
    _legacy("Inventory", "Prompt Tag Printing When Stock Entry", B, "1",
            "Ready Stock Entry, Print Tag After Save (the Tag List opens after an MFG transfer)",
            used=True),
    _legacy("Inventory", "Worker Metal Ledger Adjust by Actual Loss", B, "0",
            "True : Worker Metal Ledger Adjust by Actual Loss; False : Adjust by allowance"),
    _legacy("Inventory", "Load Stone is Selected", B, "1", "At the Time of load Stone comes as Selected"),
    _legacy("Inventory", "Daily Breakup Closing Value", B, "0",
            "True : Show Day Wise Closing; False : Show Record Wise Closing"),
    _legacy("Inventory", "Negative Stock Control", B, "0",
            "True : Can Not Issue When stock is not Available; False : You Can (see 'When a location "
            "would go below zero' above)"),
    _legacy("Inventory", "Metal Issue/Receipt with Tunch", B, "0", "True : Show Tunch Column"),
    _legacy("Inventory", "Metal Issue/Receipt Iss Tunch", B, "0",
            "True : Iss Tunch wt and in worker a/c add actual wt."),
    _legacy("Inventory", "Issue on JobCard Auto Fill", B, "0", "True : Issue on JobCard Auto Fill Req. Inv."),
    _legacy("Sales", "Lock Costing on Sale", B, "0", "Sales Costing is Disable"),
    _legacy("Sales", "ReCosting On Sale", B, "1", "In Sales Get Price From Stock Only"),
    _legacy("Sales", "Discount in Sale", B, "0", "Add Discount column in Sale"),
    _legacy("Sales", "Use Tag Price In Sale", B, "1", "Sales From Tag Price"),
    _legacy("Sales", "Weight Wise Sale", B, "0", "Weight Wise Sale"),
    _legacy("Sales", "Manual Sale", B, "0", "At the time of sale enter manualy"),
    _legacy("Sales", "Use Markup in Sale", B, "0", "True: Markup  False: Margin"),
    _legacy("Sales", "Sale By Sales Closing Stock", B, "0", "Sale By Sales Closing Stock"),
    _legacy("Sales", "Mt Price Comes From Order", B, "1", "Metal Price Comes From Order"),
    _legacy("Sales", "Loss % Comes From Order", B, "1", "Loss % Comes From Order"),
    _legacy("Sales", "Stone Price Comes From SSKU Master", B, "0", "Stone Price Comes From SSKU Master"),
    _legacy("Sales", "Labour Comes From SKU Master", B, "1", "Labour From SKU Master In Sales And Approvals"),
    _legacy("Sales", "Add Loss % in Fine Metal", B, "0", "Add Loss % in Fine Metal"),
    _legacy("Sales", "Warning when same SKU Send again as Approval", B, "0",
            "Same SKU Send again as Approval which was returned as App Return"),
    _legacy("Sales", "Approval Margin %", "text", "0", "Set Approval Margin %"),
    _legacy("Sales", "CALC For Cost", "text", "0", "CALC For Cost"),
    _legacy("Sales", "CALC For MRP", "text", "0", "CALC For MRP"),
    _legacy("Sales", "CALC For Export", "text", "0", "CALC For Export"),
    _legacy("Sales", "Hide Price Column", B, "0", "Hide Price Column"),
    _legacy("Sales", "Show Desc Column", B, "0", "Show SKU Description Column"),
)
SETTINGS_TREE = SETTINGS_TREE + LEGACY_SETTINGS
SETTING_BY_KEY = {st.key: st for st in SETTINGS_TREE}


def opt(key: str, session: Session | None = None) -> str:
    """A settings-tree value (its default when never set)."""
    default = SETTING_BY_KEY[key].default if key in SETTING_BY_KEY else ""
    if session is not None:
        return get_setting(session, key, default)
    with SessionLocal() as s:
        return get_setting(s, key, default)


def opt_on(key: str, session: Session | None = None) -> bool:
    return opt(key, session) == "1"


def menu_visible(menu_key: str, session: Session | None = None) -> bool:
    """Is this menu item shown? Production-Planning items and the ones in
    MENU_DEFAULT_HIDDEN are switchable; everything else follows the menu."""
    if menu_key in ALWAYS_SHOWN:
        return True
    if menu_key in MENU_DEFAULT_HIDDEN:
        default = "0"
    elif not menu_key.startswith("production_planning."):
        return True
    else:
        default = "1" if menu_key in PP_DEFAULT_VISIBLE else "0"
    if session is not None:
        return get_setting(session, _MENU_PREFIX + menu_key, default) == "1"
    with SessionLocal() as s:
        return get_setting(s, _MENU_PREFIX + menu_key, default) == "1"


def set_menu_visible(session: Session, menu_key: str, visible: bool) -> None:
    set_setting(session, _MENU_PREFIX + menu_key, "1" if visible else "0")


def flag(key: str, default: bool | None = None, session: Session | None = None) -> bool:
    if default is None:
        default = FLAGS.get(key, ("", False))[1]
    d = "1" if default else "0"
    if session is not None:
        return get_setting(session, "flag." + key, d) == "1"
    with SessionLocal() as s:
        return get_setting(s, "flag." + key, d) == "1"


def set_flag(session: Session, key: str, on: bool) -> None:
    set_setting(session, "flag." + key, "1" if on else "0")
