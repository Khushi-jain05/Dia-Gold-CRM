"""Declarative CRUD specs for the Master and SKU screens."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from diagold.db.models import (StoneMaster, WorkerProcess, 
    Complaint,
    ComplaintLine,
    GatePass,
    PriceChart,
    Account,
    InventoryReturn,
    InventoryReturnLine,
    Job,
    JobBagLine,
    Order,
    OrderLine,
    PrintTemplate,
    StoneIssue,
    StoneIssueLine,
    Item,
    ItemPriceRange,
    Colour,
    Company,
    Currency,
    DailyLabourRate,
    DailyMetalRate,
    DefaultProcessStep,
    FamilyCategory,
    Finding,
    LabourRate,
    Location,
    LocationMaterial,
    ManufacturingProcess,
    MarginComponent,
    MarginSet,
    Metal,
    MetalRatio,
    MetalVendor,
    OtherSetting,
    PartMould,
    MouldModification,
    ProcessCheckpoint,
    ProductSku,
    ProductSkuStone,
    Role,
    SettingLabourRate,
    SettingType,
    SkuInfo,
    StoneGroup,
    StoneInfo,
    StoneKind,
    StoneQuality,
    StoneShape,
    StoneSize,
    StonePacket,
    StoneSku,
    StoneSkuVendor,
    User,
)
from sqlalchemy import func, select

from diagold.db.session import SessionLocal
from diagold.services import costing, production, rates, settings
from diagold.ui.crud import ChildSpec, CrudSpec, Field, Shortcut

_metal_label = lambda m: f"{m.code} - {m.name}".strip(" -")
_account_label = lambda a: f"{a.code} - {a.name}"
_stone_label = lambda s: f"{s.code} - {s.name}".strip(" -")
_skuinfo_label = lambda s: f"{s.code} - {s.category}"


def _stone_sku_autofill(dialog, value) -> None:
    """Mirror the Stone SKU code into the Stone field as it's typed - matches
    the client's legacy screen, where Stone defaults to the same text as
    Stone SKU but can still be edited by hand. Never overwrites something the
    user has already typed into Stone themselves.
    """
    stone_editor = dialog.editors.get("stone")
    if stone_editor is None or stone_editor.text().strip():
        return
    stone_editor.setText(value if isinstance(value, str) else "")


SPECS: dict[str, CrudSpec] = {}


def _register(spec: CrudSpec) -> None:
    SPECS[spec.key] = spec


_register(CrudSpec(
    key="master.company",
    title="Companies",
    model=Company,
    order_by="name",
    fields=[
        Field("name", "Company Name", required=True),
        Field("legal_name", "Legal Name"),
        Field("address_line1", "Address Line 1", in_list=False),
        Field("address_line2", "Address Line 2", in_list=False),
        Field("city", "City"),
        Field("state", "State", in_list=False),
        Field("country", "Country", default="India", in_list=False),
        Field("pincode", "Pincode", in_list=False),
        Field("phone", "Phone"),
        Field("email", "Email"),
        Field("gstin", "GSTIN"),
        Field("pan", "PAN", in_list=False),
        Field("base_currency", "Base Currency", default="INR"),
        Field("financial_year_start", "FY Starts (MM-DD)", default="04-01", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

_register(CrudSpec(
    key="master.currency",
    title="Currencies",
    model=Currency,
    order_by="code",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("symbol", "Symbol"),
        Field("exchange_rate", "Rate to Base", type="float", decimals=6, default=1),
        Field("is_base", "Base Currency", type="bool"),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

def _validate_account(values: dict, children: dict) -> str | None:
    seen = set()
    for n, r in enumerate(children.get("processes", []), start=1):
        if not r.get("process_id"):
            return f"Select Worker Process row {n}: choose the process (or remove the row)."
        if r["process_id"] in seen:
            return f"Select Worker Process row {n}: that process is already on the list."
        seen.add(r["process_id"])
        for k in ("allow_metal_loss_pct", "allow_stone_loss_pct"):
            if not 0 <= float(r.get(k) or 0) < 100:
                return f"Select Worker Process row {n}: a loss % is between 0 and 100."
    return None


_register(CrudSpec(
    key="master.account",
    validate=_validate_account,
    title="Accounts",
    model=Account,
    order_by="name",
    search_hint="Search by code, name, city, GSTIN…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("account_type", "Type", type="choice",
              choices=list(Account.ACCOUNT_TYPES), default="Client",
              help_text="One master for every party. Type is mainly a filter."),
        Field("group_name", "Group", type="choice",
              choices=list(Account.ACCOUNT_GROUPS), default="Accounts Receivable",
              help_text="Payable / Receivable are listed first."),
        Field("contact_person", "Contact Person", in_list=False),
        Field("phone", "Phone"),
        Field("whatsapp_no", "WhatsApp No", in_list=False),
        Field("whatsapp_opt_in", "WhatsApp dispatch messages", type="bool", default=False,
              in_list=False),
        Field("email", "Email", in_list=False),
        Field("address", "Address", type="text", in_list=False),
        Field("city", "City"),
        Field("state", "State", in_list=False),
        Field("gstin", "GSTIN", in_list=False),
        Field("pan", "PAN", in_list=False),
        Field("currency_code", "Currency", default="INR", in_list=False),
        Field("opening_balance", "Opening Balance", type="float", in_list=False),
        Field("opening_balance_type", "Dr/Cr", type="choice", choices=["Dr", "Cr"],
              default="Dr", in_list=False),
        Field("credit_days", "Credit Days", type="int", in_list=False),
        Field("credit_limit", "Credit Limit", type="float", in_list=False),
        Field("price_chart_id", "Price Chart", type="fk", fk_model=PriceChart,
              fk_label=lambda c: c.name, in_list=False,
              help_text="Client-wise price chart (Tools ▸ Client Wise … Price) - used on a "
                        "sale when Prices From Client Chart is ticked."),
        Field("department", "Department", in_list=False,
              help_text="A karigar's process: HandMade, Setting, CASTING, PrePolish …"),
        Field("in_house", "In-house karigar", type="bool", default=False, in_list=False,
              help_text="Works inside the factory (dashboard: in-house vs out-house)."),
        # A karigar's wastage per process, as the legacy "Select Worker Process"
        # grid (17 Nov T-01): his receipts on that process start on it.
        Field("processes", "Select Worker Process", type="child", in_list=False,
              child=ChildSpec(
                  model=WorkerProcess, fk_attr="account_id", order_by="id", height=150,
                  row_template={"allow_metal_loss_pct": 0, "allow_stone_loss_pct": 0,
                                "labour_price": 0},
                  fields=[
                      Field("process_id", "Process", type="fk", fk_model=ManufacturingProcess,
                            fk_label=lambda p: p.name),
                      Field("allow_metal_loss_pct", "Allow Metal Loss %", type="float",
                            decimals=4),
                      Field("allow_stone_loss_pct", "Allow Stone Loss %", type="float",
                            decimals=4),
                      Field("labour_price", "L Price", type="float", decimals=2),
                  ],
              )),
        Field("invoice_layout", "Sale Invoice Layout", type="choice",
              choices=["DEFAULT", "CLIENT"], default="DEFAULT", in_list=False,
              help_text="Tools ▸ Advance Options ▸ Print Layouts"),
        Field("packing_layout", "Packing List Layout", type="choice",
              choices=["DEFAULT", "CLIENT"], default="DEFAULT", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

def _ratio_summary(rows: list[dict]) -> str:
    """Live running total under the ratio grid, so the rule is visible."""
    total = costing.ratio_total(rows)
    if not rows:
        return "No ratio rows — optional, but if present they must total 100.00"
    mark = "✓" if total == costing.RATIO_TOTAL else "✗"
    return f"{mark}  Total {total:.3f} / {costing.RATIO_TOTAL} "


def _validate_metal(values: dict, children: dict[str, list[dict]]) -> str | None:
    """Block the save unless the Mining Metal Ratio rows total exactly 100.00."""
    return costing.validate_metal_ratios(children.get("ratios", []))


_register(CrudSpec(
    key="master.metal",
    title="Metals",
    model=Metal,
    order_by="name",
    search_hint="Search by code, name, base metal, HSN…",
    validate=_validate_metal,
    fields=[
        Field("code", "Code", required=True,
              help_text="Short code staff filter by, e.g. 14KTCASTING590"),
        Field("name", "Name", required=True,
              help_text='Free text, e.g. "14KT CASTING 590".'),
        Field("print_on_tag", "Print on Tag"),
        Field("base_metal", "Base Metal", type="choice",
              choices=["GOLD", "SILVER", "PLATINUM", "PALLADIUM", "ALLOY", "OTHER"],
              default="GOLD"),
        Field("purity_fineness", "Purity / Fineness", type="float", decimals=4,
              help_text="Drives all costing. 590, 59.50 or 0.585 all understood."),
        Field("colour", "Colour", type="choice", choices=["", "Y", "W", "R", "G"]),
        Field("is_active", "Active", type="bool", default=True),

        # -- detail fields, off the list view ---------------------------
        Field("purity_for_custom", "Purity for Custom", type="float", decimals=4,
              in_list=False),
        Field("work_adjust_metal", "Work Adjust Metal", in_list=False),
        Field("specific_gravity", "Sp. Gravity", type="float", decimals=4, in_list=False),
        Field("purity_weight", "Purity Wt", type="float", decimals=4, in_list=False),
        Field("hsn_code", "HSN Code", in_list=False),
        Field("box_no", "Box #", in_list=False),
        Field("is_mrp", "MRP", type="bool", in_list=False),
        Field("is_effects_net_wt", "Is Effects Net Wt", type="bool", in_list=False),
        Field("description", "Description", type="text", in_list=False),

        # -- child grids -------------------------------------------------
        Field("ratios", "Mining Metal Ratio", type="child", in_list=False,
              help_text="Base metal plus alloy. The rows must total exactly 100.00 "
                        "or the record will not save.",
              child=ChildSpec(
                  model=MetalRatio,
                  fk_attr="metal_id",
                  order_by="id",
                  summary=_ratio_summary,
                  row_template={"base_metal": "ALLOY", "ratio_pct": 0},
                  default_rows=[
                      {"base_metal": "GOLD", "ratio_pct": 0},
                      {"base_metal": "ALLOY", "ratio_pct": 0},
                  ],
                  height=120,
                  fields=[
                      Field("base_metal", "Base Metal", type="choice",
                            choices=["GOLD", "SILVER", "PLATINUM", "PALLADIUM", "ALLOY"]),
                      Field("ratio_pct", "Ratio %", type="float", decimals=3),
                  ],
              )),
        Field("vendors", "Vendor List", type="child", in_list=False,
              help_text="Accounts that supply this metal head.",
              child=ChildSpec(
                  model=MetalVendor,
                  fk_attr="metal_id",
                  order_by="id",
                  height=90,
                  fields=[
                      Field("account_id", "Vendor", type="fk", fk_model=Account,
                            fk_label=_account_label),
                  ],
              )),
    ],
))

_register(CrudSpec(
    key="master.findings",
    title="Findings",
    model=Finding,
    order_by="name",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("category", "Category",
              help_text="e.g. Clasp, Post, Jump ring, Bail"),
        Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label),
        Field("weight", "Weight", type="float", decimals=4),
        Field("unit", "Unit", type="choice", choices=["gm", "ct", "pcs"], default="gm"),
        Field("rate", "Rate", type="float"),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

_register(CrudSpec(
    key="master.sku_info",
    title="SKU Info",
    model=SkuInfo,
    order_by="category",
    fields=[
        Field("code", "Code", required=True),
        Field("category", "Category", required=True,
              help_text="e.g. Ring, Necklace, Earring, Bangle"),
        Field("sub_category", "Sub-Category"),
        Field("hsn_code", "HSN Code"),
        Field("gender", "Gender", type="choice",
              choices=["Unisex", "Ladies", "Gents", "Kids"], default="Unisex"),
        Field("making_charge_type", "Making Charge Type", type="choice",
              choices=["Per Gram", "Per Piece", "Percentage", "Fixed"], default="Per Gram"),
        Field("making_charge", "Making Charge", type="float"),
        Field("description", "Description", type="text", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

_register(CrudSpec(
    key="master.other",
    title="Other Settings",
    model=OtherSetting,
    order_by="group_name",
    fields=[
        Field("group_name", "Group", required=True,
              help_text="e.g. Purity Standard, Location, Complaint Type"),
        Field("name", "Name", required=True),
        Field("value", "Value"),
        Field("notes", "Notes", type="text", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

def _guard_user_delete(user, session) -> str | None:
    """A login may be deleted while it owns no history; otherwise it is
    retired with the Active flag, so its name stays on what it did."""
    if user is None:
        return None
    if user.is_superuser and session.scalar(
        select(func.count()).select_from(User).where(User.is_superuser == True)
    ) <= 1:
        return ("This is the only superuser. Give another user the Superuser "
                "flag first, or nobody can administer the system.")
    if user.username == "admin":
        return ("The admin login is how the system is set up and recovered - "
                "clear its Active flag instead if it should not be used.")
    return None


# --- User Right (Master > User Right) -----------------------------------
_register(CrudSpec(
    key="master.user_right",
    title="Users",
    model=User,
    order_by="username",
    search_hint="Search by username, name, email, mobile…",
    # A login that owns no history can go; once it has issued or received
    # anything, the database refuses and the screen says to retire it with
    # the Active flag instead - its name has to stay on what it did.
    deletable=True,
    delete_guard=_guard_user_delete,
    fields=[
        Field("username", "Username", required=True,
              help_text="Role-shaped names such as CST1 or CAD are fine."),
        Field("full_name", "Full Name"),
        Field("email", "Email"),
        Field("mobile_number", "Mobile Number", help_text="Used for SMS."),
        Field("role_id", "Role", type="fk", fk_model=Role, fk_label=lambda r: r.name),
        Field("password", "Password", type="password", in_list=False),
        Field("password_confirm", "Confirm Password", type="password", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
        Field("is_superuser", "Superuser", type="bool", default=False,
              help_text="Superusers bypass all User-Right checks."),
    ],
))

# --- SKU module --------------------------------------------------------
# Kept but off the menu - see DROPPED_SKU_SCREENS in diagold/menu.py. The
# spec stays so the screen returns intact if the client explains Packet No.
_register(CrudSpec(
    key="sku.stone_packet",
    title="Stone Packets",
    model=StonePacket,
    order_by="packet_no",
    search_hint="Search by packet no, lot no, status…",
    fields=[
        Field("packet_no", "Packet No", required=True),
        Field("stone_id", "Stone", type="fk", fk_model=StoneInfo, fk_label=_stone_label),
        Field("lot_no", "Lot No"),
        Field("supplier_id", "Supplier", type="fk", fk_model=Account,
              fk_label=_account_label),
        Field("received_date", "Received Date", type="date"),
        Field("pieces", "Pieces", type="int"),
        Field("weight_ct", "Weight (ct)", type="float", decimals=4),
        Field("rate_per_ct", "Rate / ct", type="float"),
        Field("amount", "Amount", type="float"),
        Field("location", "Location", in_list=False),
        Field("status", "Status", type="choice",
              choices=["In Stock", "Partly Used", "Consumed", "Returned"], default="In Stock"),
        Field("remarks", "Remarks", type="text", in_list=False),
    ],
))



# --- Location (T-04) ----------------------------------------------------
_register(CrudSpec(
    key="master.location",
    title="Locations",
    model=Location,
    order_by="name",
    search_hint="Search by code, name, type, notes…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True,
              help_text="Where material physically sits — not a client."),
        Field("location_type", "Type", type="choice",
              choices=list(Location.LOCATION_TYPES), default="Karigar"),
        Field("is_active", "Active", type="bool", default=True,
              help_text="Deactivate rather than delete."),
        Field("account_id", "Linked Account", type="fk", fk_model=Account,
              fk_label=_account_label, in_list=False),
        Field("notes", "Notes", type="text", in_list=False),
        Field("materials", "Material Types Held", type="child", in_list=False,
              help_text="Tag whatever this location holds.",
              child=ChildSpec(
                  model=LocationMaterial,
                  fk_attr="location_id",
                  order_by="id",
                  height=110,
                  row_template={"material_type": "Gold"},
                  fields=[
                      Field("material_type", "Material Type", type="choice",
                            choices=list(LocationMaterial.MATERIAL_TYPES)),
                  ],
              )),
    ],
))

# --- Setting Type (T-12) ------------------------------------------------
_register(CrudSpec(
    key="master.setting_type",
    title="Setting Types",
    model=SettingType,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("price", "Price", type="float"),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Family / Category (T-12) -------------------------------------------
_register(CrudSpec(
    key="master.family_category",
    title="Families / Categories",
    singular_title="family / category",
    model=FamilyCategory,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True,
              help_text="The jewellery family an item belongs to. Add more "
                        "whenever a new family comes into use."),
        Field("description", "Description", type="text", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Colour (T-12) ------------------------------------------------------
_register(CrudSpec(
    key="master.colour",
    title="Colours",
    model=Colour,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("is_default", "Default", type="bool",
              help_text="Yellow is the client's default gold colour."),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Manufacturing Process (T-08) ---------------------------------------
_loss_choices = [f"{code} — {label}" for code, label, _ in costing.LOSS_BASES]
_process_label = lambda p: f"{p.code} - {p.name}"


def _loss_code(display: str) -> str:
    return (display or "").split("—")[0].strip()


_register(CrudSpec(
    key="master.manufacturing",
    title="Manufacturing Processes",
    model=ManufacturingProcess,
    order_by="name",
    search_hint="Search by code, name, module, base process…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Process", required=True),
        Field("loss_type", "Loss Type", type="choice",
              choices=[c for c, _, _ in costing.LOSS_BASES], default="N",
              help_text="P=PCS · G=GrossWt · N=NetWt · I=ISS_NWT · H=HOURLY · "
                        "S=ST PCS · F=Diff Wt. Loss is computed on this step's "
                        "own basis, never a global one."),
        Field("loss_percent", "Loss %", type="float", decimals=4),
        Field("base_process", "Base Process", default="Job Work"),
        Field("module", "Module"),
        Field("is_active", "Active", type="bool", default=True),

        Field("labour_type", "Labour Type", default="STD", in_list=False),
        Field("labour_accounting", "Labour Accounting", type="bool", in_list=False),
        Field("labour_gn", "Labour Gn", in_list=False),
        Field("process_type", "Type", type="choice", choices=["None", "Wax"],
              default="None", in_list=False),
        Field("is_print_vr", "Is Print Vr", type="bool", in_list=False),
        Field("order_srno", "Order Sr No", type="int", in_list=False),
        Field("department", "Department", in_list=False),
        Field("sequence", "Sequence", type="int", default=1, in_list=False),
        Field("rate_type", "Rate Type", type="choice",
              choices=["Per Gram", "Per Piece", "Per Hour", "Fixed"],
              default="Per Gram", in_list=False),
        Field("rate", "Rate", type="float", in_list=False),
        Field("is_inhouse", "In-House", type="bool", default=True, in_list=False),
        Field("check_weight_tolerance", "Check Weight Tolerance", type="bool", in_list=False),
        Field("fill_auto_stone", "Fill Auto Stone (F3)", type="bool", in_list=False),
        Field("fill_auto_mould", "Fill Auto Mould (F7)", type="bool", in_list=False),
        Field("use_diff_wt_as_metal", "Use Diff Wt As Metal", type="bool", in_list=False),

        Field("checkpoints", "QC Check Points", type="child", in_list=False,
              help_text="Checks carried out at this step.",
              child=ChildSpec(
                  model=ProcessCheckpoint,
                  fk_attr="process_id",
                  order_by="srno",
                  height=110,
                  row_template={"srno": 1, "checkpoint": ""},
                  fields=[
                      Field("srno", "Sr No", type="int"),
                      Field("checkpoint", "Check Point"),
                  ],
              )),
    ],
))

# --- Set Default Process (T-08, sequence itself pending Q13) -------------
_register(CrudSpec(
    key="master.default_process",
    title="Default Process Steps",
    model=DefaultProcessStep,
    order_by="step_no",
    search_hint="Search by remark…",
    fields=[
        Field("step_no", "Step", type="int", default=1, required=True),
        Field("process_id", "Process", type="fk", fk_model=ManufacturingProcess,
              fk_label=_process_label),
        Field("remark", "Remark"),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Daily Metal Rate (T-09; 2 Oct T-13: who / when, rate as on a date) ---
def _stamp_rate(values: dict, _children, _session) -> None:
    from datetime import datetime

    from diagold.services.auth import session_user
    u = session_user()
    values["entered_by"] = (u.full_name or u.username) if u else ""
    values["entered_at"] = datetime.now().replace(microsecond=0)


def _rate_as_on(widget) -> None:
    """Every metal's rate in force on a chosen date, and the day it was set -
    what a voucher dated that day copies and keeps."""
    from datetime import date

    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import (QDateEdit, QDialog, QHBoxLayout, QLabel, QTableWidget,
                                   QTableWidgetItem, QVBoxLayout)

    from diagold.db.session import SessionLocal
    from diagold.services import costing, rates
    from diagold.ui.crud import auto_fit
    dlg = QDialog(widget)
    dlg.setWindowTitle("Rate As On Date")
    dlg.setMinimumSize(620, 460)
    lay = QVBoxLayout(dlg)
    row = QHBoxLayout()
    row.addWidget(QLabel("As on"))
    when = QDateEdit(QDate.currentDate())
    when.setCalendarPopup(True)
    when.setDisplayFormat("dd-MM-yyyy")
    row.addWidget(when)
    row.addStretch(1)
    lay.addLayout(row)
    grid = auto_fit(QTableWidget(0, 4))
    grid.setHorizontalHeaderLabels(["Metal", "Rate / gram", "Rate for its purity", "Set on"])
    grid.verticalHeader().setVisible(False)
    lay.addWidget(grid, 1)

    def load() -> None:
        q = when.date()
        on = date(q.year(), q.month(), q.day())
        grid.setRowCount(0)
        with SessionLocal() as s:
            for m in s.scalars(select(Metal).order_by(Metal.name)):
                info = rates.rate_for(s, m.id, on)
                if not info.found:
                    continue
                r = grid.rowCount()
                grid.insertRow(r)
                purity = costing.purity_fraction(m)
                for c, v in enumerate([m.name, f"{info.rate:,.2f}",
                                       f"{(info.rate * purity):,.2f}",
                                       f"{info.effective_date:%d-%m-%Y}"]):
                    grid.setItem(r, c, QTableWidgetItem(v))

    when.dateChanged.connect(lambda _d: load())
    load()
    dlg.exec()



_register(CrudSpec(
    key="master.daily_metal_rate",
    title="Daily Metal Rates",
    model=DailyMetalRate,
    order_by="rate_date",
    search_hint="Search by remark…",
    fields=[
        Field("rate_date", "Date", type="date", required=True),
        Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label),
        Field("rate_per_gram", "Rate / gram", type="float", decimals=4,
              help_text="One rate per metal per day. Past days are never "
                        "overwritten, so old valuations stay reproducible."),
        Field("pure_rate_per_gram", "Pure Rate / gram", type="float", decimals=4,
              help_text="Optional. Rate for 100% pure metal; valuation scales "
                        "it by each head's purity."),
        Field("remark", "Remark", in_list=False),
        Field("entered_by", "Entered By", readonly=True,
              help_text="Filled in on save with the logged-in user."),
        Field("entered_at", "Entered At", readonly=True),
    ],
    before_save=_stamp_rate,
    extra_buttons=[("Rate As On Date", lambda w, _sel: _rate_as_on(w))],
))

# --- Daily Labour Rates (T-09, shape pending Q9) ------------------------
_register(CrudSpec(
    key="master.daily_labour_rate",
    title="Daily Labour Rates",
    model=DailyLabourRate,
    order_by="rate_date",
    search_hint="Search by remark…",
    fields=[
        Field("rate_date", "Date", type="date", required=True),
        Field("metal_id", "Metal / Karat", type="fk", fk_model=Metal,
              fk_label=_metal_label),
        Field("rate", "Labour Rate", type="float", decimals=4),
        Field("remark", "Remark", in_list=False,
              help_text="This master was never discussed on the call — it "
                        "mirrors Daily Metal Rate pending the client's "
                        "confirmation."),
    ],
))

# --- Labour (T-11) ------------------------------------------------------
_register(CrudSpec(
    key="master.labour",
    title="Labour Rates",
    model=LabourRate,
    order_by="karat",
    search_hint="Search by karat…",
    fields=[
        Field("karat", "Karat", required=True, help_text='e.g. "18KT"'),
        Field("metal_id", "Metal Head", type="fk", fk_model=Metal, fk_label=_metal_label),
        Field("rate", "Labour Rate", type="float", decimals=4),
        Field("unit", "Unit", type="choice",
              choices=["Per Gram", "Per Piece", "Fixed"], default="Per Gram"),
        Field("weight_basis", "Weight Basis", type="choice",
              choices=list(LabourRate.WEIGHT_BASES), default="Net Weight",
              help_text="Labour is charged on NET weight x the per-gram rate "
                        "(e.g. 30 gm net x 1,200 = 36,000), never on gross. "
                        "Stored explicitly so every figure is auditable."),
        Field("effective_from", "Effective From", type="date",
              help_text="Historic jobs keep the rate that applied on their date."),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Set Margins (T-10) -------------------------------------------------
_register(CrudSpec(
    key="master.set_margins",
    title="Margin Sets",
    model=MarginSet,
    order_by="margin_key",
    search_hint="Search by margin key…",
    fields=[
        Field("margin_key", "Margin Key", required=True, help_text='e.g. "50"'),
        Field("tag_margin_percent", "Tag Margin %", type="float", decimals=4,
              help_text="Tag price = cost + this %. The rule is cost + 50%: "
                        "nothing else goes into the tag price."),
        Field("customer_discount_percent", "Customer Discount %", type="float",
              decimals=4,
              help_text="Optional. A discount off the TAG price for the "
                        "customer; the tag price itself never includes it. "
                        "Leave 0 unless a discount is actually given."),
        Field("overall_percent", "Overall %", type="float", decimals=4),
        Field("loss_percent", "Loss %", type="float", decimals=4),
        Field("is_active", "Active", type="bool", default=True),

        Field("is_manual", "Manual?", type="bool", in_list=False),
        Field("advance_defination", "Advance Defination?", type="bool", in_list=False),
        Field("tagprice_margin", "TagPrice Margin?", type="bool", in_list=False),
        Field("stone_group_wise", "Stone Group Wise", type="bool", in_list=False),
        Field("round_off", "Round of ?", type="float", decimals=4, in_list=False),

        Field("components", "Define Margin % On", type="child", in_list=False,
              help_text="Margin is applied component-wise, not as one number on "
                        "the total. M = Margin (cost / (1 − rate)), "
                        "U = Markup (cost × (1 + rate)).",
              child=ChildSpec(
                  model=MarginComponent,
                  fk_attr="margin_set_id",
                  order_by="id",
                  height=150,
                  row_template={"component": "Labour", "percent": 0, "mode": "U"},
                  default_rows=[{"component": c, "percent": 0, "mode": "U"}
                                for c in MarginComponent.COMPONENTS],
                  fields=[
                      Field("component", "Component", type="choice",
                            choices=list(MarginComponent.COMPONENTS)),
                      Field("percent", "%", type="float", decimals=4),
                      Field("mode", "M / U", type="choice",
                            choices=list(MarginComponent.MODES)),
                  ],
              )),
    ],
))

# --- Setting Labour Chart (T-07) ---------------------------------------
_register(CrudSpec(
    key="master.setting_labour",
    title="Setting Labour Rates",
    model=SettingLabourRate,
    order_by="stone_group",
    search_hint="Search by stone group…",
    fields=[
        Field("stone_group", "Stone Group", type="choice",
              choices=list(SettingLabourRate.STONE_GROUPS), default="Diamond",
              required=True),
        Field("rate_per_piece", "Rate / piece", type="float", decimals=4,
              help_text="Per-piece rate paid to the karigar. Comes from the "
                        "client's chart — nothing is assumed here."),
        Field("setting_type_id", "Setting Type", type="fk", fk_model=SettingType,
              fk_label=lambda s: f"{s.code} - {s.name}"),
        Field("sku_id", "SKU", type="fk", fk_model=SkuInfo, fk_label=_skuinfo_label,
              help_text="Optional. A SKU row overrides the group rate."),
        Field("effective_from", "Effective From", type="date",
              help_text="An already-settled month never changes when a rate is updated."),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Parts / Mould register (T-13) -------------------------------------
_register(CrudSpec(
    key="master.parts_mould",
    title="Parts / Moulds",
    model=PartMould,
    order_by="code",
    search_hint="Search by mould no, item, part no, CAD file…",
    fields=[
        Field("code", "Mould #", required=True,
              help_text="e.g. SLR-0139, SCR-013 — no fixed format."),
        Field("name", "Item", required=True),
        Field("kind", "Kind", type="choice", choices=["Mould", "Part"], default="Mould"),
        Field("family_id", "Family", type="fk", fk_model=FamilyCategory,
              fk_label=lambda f: f.name),
        Field("wax_weight_per_pcs", "Wt/Pcs (Wax)", type="float", decimals=4),
        Field("no_of_pcs", "No. of Pcs", type="int", default=1),
        Field("location_id", "Location", type="fk", fk_model=Location,
              fk_label=lambda l: f"{l.code} - {l.name}"),
        Field("is_active", "Active", type="bool", default=True),

        Field("description", "Description", type="text", in_list=False),
        Field("vendor_id", "Vendor", type="fk", fk_model=Account,
              fk_label=_account_label, in_list=False),
        Field("vendor_code", "Vendor Code", in_list=False),
        Field("l_price_gms", "L Price (Gms)", type="float", decimals=4, in_list=False),
        Field("cad_file_desc", "CAD File Desc", in_list=False),
        Field("part_no", "Part No", in_list=False),
        Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label,
              in_list=False),
        Field("weight", "Weight", type="float", decimals=4, in_list=False),
        Field("cavity_count", "Cavities", type="int", default=1, in_list=False),
        Field("rate", "Rate", type="float", in_list=False),

        Field("modifications", "Modification Update", type="child", in_list=False,
              help_text="Append-only history. Saved entries cannot be changed "
                        "or removed — add a new row instead.",
              child=ChildSpec(
                  model=MouldModification,
                  fk_attr="mould_id",
                  order_by="id",
                  append_only=True,
                  height=130,
                  row_template={"weight": 0, "remark": ""},
                  fields=[
                      Field("modified_on", "Date", type="date"),
                      Field("weight", "Weight", type="float", decimals=4),
                      Field("remark", "Remark"),
                  ],
              )),
    ],
))

# --- Stone reference masters (T-06) -------------------------------------
_simple_lookup = lambda o: o.name

for _key, _title, _model, _hint in (
    ("master.stone_group", "Stone Groups", StoneGroup, "Search by code or name…"),
    ("master.stone_shape", "Shapes", StoneShape, "Search by code or name…"),
    ("master.stone_kind", "Types", StoneKind, "Search by code or name…"),
    ("master.stone_quality", "Qualities", StoneQuality, "Search by code or name…"),
):
    _register(CrudSpec(
        key=_key, title=_title, model=_model, order_by="name", search_hint=_hint,
        fields=[
            Field("code", "Code", required=True),
            Field("name", "Name", required=True),
            Field("is_active", "Active", type="bool", default=True),
        ],
    ))

_register(CrudSpec(
    key="master.stone_size",
    title="Sizes",
    model=StoneSize,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Size", required=True,
              help_text="Open-ended — add new sizes as they come into use."),
        Field("size_mm", "Size (mm)", type="float", decimals=4),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

_register(CrudSpec(
    key="master.stone_info",
    title="Stone Info",
    model=StoneInfo,
    order_by="code",
    search_hint="Search by code, stone, colour…",
    fields=[
        Field("code", "Code", required=True,
              help_text="Indexed and searchable — staff filter by it."),
        Field("name", "Stone", required=True),
        Field("stone_group_id", "Stone Group", type="fk", fk_model=StoneGroup,
              fk_label=_simple_lookup),
        Field("stone_kind_id", "Type", type="fk", fk_model=StoneKind,
              fk_label=_simple_lookup),
        Field("shape_id", "Shape", type="fk", fk_model=StoneShape,
              fk_label=_simple_lookup),
        Field("quality_id", "Quality", type="fk", fk_model=StoneQuality,
              fk_label=_simple_lookup),
        Field("weight_unit", "Weight Unit", type="choice",
              choices=list(StoneInfo.WEIGHT_UNITS), default="ct",
              help_text="Travels with the stone into costing — carats for "
                        "diamond, pieces for CZ."),
        Field("is_active", "Active", type="bool", default=True),
        Field("size_id", "Size", type="fk", fk_model=StoneSize,
              fk_label=_simple_lookup, in_list=False),
        Field("color", "Colour", in_list=False),
        Field("sieve", "Sieve", in_list=False),
        Field("rate_per_unit", "Rate / unit", type="float", in_list=False),
        Field("hsn_code", "HSN Code", in_list=False),
    ],
))

# ==========================================================================
# S.K.U. module (8 September session)
# ==========================================================================
_item_label = lambda i: f"{i.code} - {i.name}"
_family_label = lambda f: f.name
_size_label = lambda s: s.name
_stonesku_label = lambda s: s.sku_code


# --- Item master (T-24) -------------------------------------------------
_register(CrudSpec(
    key="master.item",
    title="Items",
    model=Item,
    order_by="name",
    search_hint="Search by item name or code…",
    fields=[
        Field("name", "Item Name", required=True),
        Field("code", "Code", required=True,
              help_text="Used as the prefix for SKU codes."),
        Field("virtual_design_code", "Virtual Design Code",
              help_text="Prefix for design / CAD codes."),
        Field("mould_code", "Mould Code", help_text="Prefix for rubber-mould codes."),
        Field("family_id", "Family", type="fk", fk_model=FamilyCategory,
              fk_label=_family_label,
              help_text="A SKU with this item picks this family up automatically."),
        Field("unit", "Unit", type="choice", choices=["Pcs", "Gms", "Cts", "Set"],
              default="Pcs"),
        Field("pcs", "Pcs", type="int", default=1),
        Field("is_active", "Active", type="bool", default=True),
        Field("number", "Number", type="int", in_list=False),
        Field("shopify_code", "Shopify Code", in_list=False,
              help_text="Stored only — no storefront integration is built on it."),
        Field("price_ranges", "Sales Price Range (M.I.S.)", type="child", in_list=False,
              child=ChildSpec(
                  model=ItemPriceRange, fk_attr="item_id", order_by="srno", height=110,
                  row_template={"srno": 1, "price_from": 0, "price_to": 0},
                  fields=[
                      Field("srno", "S.No", type="int"),
                      Field("price_from", "Price From", type="float"),
                      Field("price_to", "Price To", type="float"),
                  ],
              )),
    ],
))


# --- Stone SKU catalogue (Harshit's flat model) --------------------------
def _stone_sizes_summary(rows: list[dict]) -> str:
    sizes = [r for r in rows if (r.get("size") or r.get("range_label") or "").strip()]
    return f"{len(sizes)} size(s)"


def _stone_master_saved(master, _children, session) -> None:
    from diagold.services import stone_master
    session.refresh(master)
    stone_master.sync_sizes(session, master)


def _stone_master_delete(master, session) -> None:
    from diagold.services import stone_master
    for sku in list(master.sizes):
        why = stone_master.size_in_use(session, sku)
        if why:
            raise ValueError(why)
        session.delete(sku)
    session.flush()


def _stone_size_guard(sku, session) -> str | None:
    from diagold.services import stone_master
    return stone_master.size_in_use(session, sku)


def _stone_master_validate(values: dict, children: dict) -> str | None:
    seen = set()
    for n, r in enumerate(children.get("sizes", []), start=1):
        key = ((r.get("size") or "").strip().upper(), (r.get("range_label") or "").strip().upper())
        if not any(key):
            continue
        if key in seen:
            return f"Size row {n} repeats a size already on this stone."
        seen.add(key)
    return None


_register(CrudSpec(
    key="sku.stone_sku",
    # One Stone SKU holds all its sizes, as the legacy screen (5 Nov T-01):
    # the stone's details above, the Range / Size Info grid below.
    detail_panels=[("Stone SKU", ["name", "stone", "description", "mrp", "shape", "stone_type",
                                  "quality", "color"])],
    copyable=True,
    title="Stone SKUs",
    singular_title="Stone SKU",
    model=StoneMaster,
    order_by="name",
    search_hint="Search by Stone SKU, shape, quality, colour…",
    validate=_stone_master_validate,
    after_save=_stone_master_saved,
    before_delete=_stone_master_delete,
    form_width=980,
    fields=[
        Field("name", "Stone Sku", required=True),
        Field("stone", "Stone"),
        Field("description", "Description", in_list=False),
        Field("mrp", "MRP", in_list=False),
        Field("shape", "Shape"),
        Field("stone_type", "Type"),
        Field("quality", "Quality"),
        Field("color", "Color", in_list=False),
        Field("shelf_no", "Shelf No.", in_list=False),
        Field("rfid", "RFID#", in_list=False),
        Field("add_in_netwt", "Add In NetWt", type="bool", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
        Field("sizes", "Range / Size Info", type="child",
              child=ChildSpec(
                  model=StoneSku, fk_attr="master_id", order_by="id", height=230,
                  keep_ids=True, row_delete_guard=_stone_size_guard,
                  summary=_stone_sizes_summary,
                  row_template={"per": "Cts"},
                  fields=[
                      Field("range_label", "Range"),
                      Field("cost_price", "Cost Price", type="float"),
                      Field("sale_price", "Sale Price", type="float"),
                      Field("per", "Per", type="choice", choices=["Cts", "Pcs", "Gms"]),
                      Field("size", "Size"),
                      Field("wt_per_pcs", "Wt/Pcs", type="float", decimals=4),
                      Field("min_wt", "Min.Wt", type="float", decimals=4),
                  ],
              )),
    ],
))

_register(CrudSpec(
    key="sku.product_sku_master",
    title="Product SKUs",
    model=ProductSku,
    order_by="sku_code",
    search_hint="Search by SKU code, name, collection…",
    fields=[
        Field("sku_code", "SKU Code", required=True),
        Field("name", "Name"),
        Field("category_id", "Category", type="fk", fk_model=SkuInfo,
              fk_label=_skuinfo_label),
        Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label),
        Field("collection", "Collection"),
        Field("gender", "Gender", type="choice",
              choices=["Unisex", "Ladies", "Gents", "Kids"], default="Unisex"),
        Field("size", "Size", in_list=False),
        Field("gross_weight", "Gross Wt", type="float", decimals=4),
        Field("net_weight", "Net Wt", type="float", decimals=4),
        Field("metal_weight", "Metal Wt", type="float", decimals=4, in_list=False),
        Field("stone_weight_ct", "Stone Wt (ct)", type="float", decimals=4, in_list=False),
        Field("stone_pieces", "Stone Pcs", type="int", in_list=False),
        Field("making_charge_type", "MC Type", type="choice",
              choices=["Per Gram", "Per Piece", "Percentage", "Fixed"],
              default="Per Gram", in_list=False),
        Field("making_charge", "Making Charge", type="float", in_list=False),
        Field("wastage_pct", "Wastage %", type="float", in_list=False),
        Field("hsn_code", "HSN Code", in_list=False),
        Field("image_path", "Image Path", in_list=False),
        Field("description", "Description", type="text", in_list=False),
        Field("status", "Status", type="choice",
              choices=["Active", "Inactive", "Discontinued"], default="Active"),
    ],
))

# --- Location (T-04) ----------------------------------------------------
_register(CrudSpec(
    key="master.location",
    title="Locations",
    model=Location,
    order_by="name",
    search_hint="Search by code, name, type, notes…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True,
              help_text="Where material physically sits — not a client."),
        Field("location_type", "Type", type="choice",
              choices=list(Location.LOCATION_TYPES), default="Karigar"),
        Field("is_active", "Active", type="bool", default=True,
              help_text="Deactivate rather than delete."),
        Field("account_id", "Linked Account", type="fk", fk_model=Account,
              fk_label=_account_label, in_list=False),
        Field("notes", "Notes", type="text", in_list=False),
        Field("materials", "Material Types Held", type="child", in_list=False,
              help_text="Tag whatever this location holds.",
              child=ChildSpec(
                  model=LocationMaterial,
                  fk_attr="location_id",
                  order_by="id",
                  height=110,
                  row_template={"material_type": "Gold"},
                  fields=[
                      Field("material_type", "Material Type", type="choice",
                            choices=list(LocationMaterial.MATERIAL_TYPES)),
                  ],
              )),
    ],
))

# --- Setting Type (T-12) ------------------------------------------------
_register(CrudSpec(
    key="master.setting_type",
    title="Setting Types",
    model=SettingType,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("price", "Price", type="float"),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Family / Category (T-12) -------------------------------------------
_register(CrudSpec(
    key="master.family_category",
    title="Families / Categories",
    singular_title="family / category",
    model=FamilyCategory,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True,
              help_text="The jewellery family an item belongs to. Add more "
                        "whenever a new family comes into use."),
        Field("description", "Description", type="text", in_list=False),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Colour (T-12) ------------------------------------------------------
_register(CrudSpec(
    key="master.colour",
    title="Colours",
    model=Colour,
    order_by="name",
    search_hint="Search by code or name…",
    fields=[
        Field("code", "Code", required=True),
        Field("name", "Name", required=True),
        Field("is_default", "Default", type="bool",
              help_text="Yellow is the client's default gold colour."),
        Field("is_active", "Active", type="bool", default=True),
    ],
))

# --- Manufacturing Process (T-08) ---------------------------------------
_loss_choices = [f"{code} — {label}" for code, label, _ in costing.LOSS_BASES]
_process_label = lambda p: f"{p.code} - {p.name}"


# --- Product SKU Master (T-22) ------------------------------------------
def _stone_grid_summary(rows: list[dict]) -> str:
    """Pinned totals - staff read the totals, not the lines (UX11)."""
    pcs = sum(int(r.get("pieces") or 0) for r in rows)
    cts = sum(costing._dec(r.get("weight_cts")) for r in rows)
    amt = costing.stone_amount(rows)
    return f"TOTAL   {pcs} pcs   ·   {cts:.3f} cts   ·   {amt}"


def _fill_family_from_item(dialog, item_id) -> None:
    """Pick the Family up from the Item master when an Item is chosen.

    The client's rule: Family comes from the master automatically, while the
    metal karat is typed by hand every time. Only fills a blank Family, so a
    deliberate override is never stomped on.
    """
    family_editor = dialog.editors.get("family_id")
    if family_editor is None or family_editor.currentData() is not None:
        return
    if not item_id:
        return
    item = dialog.session.get(Item, item_id)
    if item is None or not item.family_id:
        return
    idx = family_editor.findData(item.family_id)
    if idx >= 0:
        family_editor.setCurrentIndex(idx)


def _sku_net_from_gross(dialog, gross) -> None:
    """Net Wt = Gross Wt - the SKU's stone carats / 5 (5 Nov T-02), as the
    gross is typed. Typed over by hand afterwards, it stays."""
    net_ed = dialog.editors.get("net_weight")
    grid = dialog.child_editors.get("stones")
    if net_ed is None:
        return
    ct = Decimal("0")
    if grid is not None:
        for r in grid.rows():
            ct += Decimal(str(r.get("weight_cts") or 0))
    g = Decimal(str(gross or 0))
    if g > 0:
        net_ed.setValue(float(max(g - ct * Decimal("0.2"), Decimal("0")).quantize(Decimal("0.0001"))))


def _show_metal_fineness(dialog, metal_id) -> None:
    """Put the chosen head's fineness beside the metal, as the legacy form does.

    Display only - costing always reads the fineness from the Metal master, so
    this copy can never drift into a calculation.
    """
    editor = dialog.editors.get("metal_fineness")
    if editor is None:
        return
    metal = dialog.session.get(Metal, metal_id) if metal_id else None
    editor.setValue(float(metal.purity_fineness) if metal is not None else 0.0)


def _fill_stone_price(grid, row: int, _value) -> None:
    """Pull a stone line's prices from the Stone SKU record.

    Each Stone SKU carries a single rate card - one range, one size, one pair
    of prices - so the line takes them straight off the chosen record. A figure
    the user typed themselves is left alone; only a blank, or one this function
    put there earlier, is replaced.
    """
    stone_sku_id = grid.cell_value(row, "stone_sku_id")
    if not stone_sku_id:
        return
    filled = getattr(grid, "_autofilled", None)
    if filled is None:
        filled = grid._autofilled = set()
    with SessionLocal() as session:
        sku = session.get(StoneSku, stone_sku_id)
    if sku is None:
        return
    for name, value in (("cost_price", sku.cost_price),
                        ("sale_price", sku.sale_price)):
        current = grid.cell_value(row, name)
        if current and (row, name) not in filled:
            continue
        grid.set_cell_value(row, name, value)
        filled.add((row, name))
    if sku.per:
        grid.set_cell_value(row, "per", sku.per)


def _price_product_sku(values: dict, children: dict, session) -> None:
    """Recompute the derived money panel from the stone grid and the metal head.

    Runs on every save so the stored figures always match the lines that
    produced them. Manual Price % is left alone - it is a separate override.
    """
    # A finished photo picked from anywhere goes into the image folder as
    # <SKU>.jpg, where every PC (and the legacy app) finds it (17 Nov T-07).
    from diagold.services import images
    src = values.get("image_finished") or ""
    if src and values.get("sku_code") and src not in (images.find("", values["sku_code"]),):
        values["image_finished"] = images.store(src, values["sku_code"])
    gross = Decimal(str(values.get("gross_weight") or 0))
    if gross > 0 and not Decimal(str(values.get("net_weight") or 0)):
        # Net never left at 0 (5 Nov: Gross 3.0000, Net 0.0000): gross less stones / 5.
        ct = sum((Decimal(str(r.get("weight_cts") or 0)) for r in children.get("stones", [])),
                 Decimal("0"))
        values["net_weight"] = max(gross - ct * Decimal("0.2"), Decimal("0"))
    metal = session.get(Metal, values.get("metal_id")) if values.get("metal_id") else None
    rate_info = None
    if metal is not None:
        rate_info = rates.rate_for(session, metal.id, date.today())
    pure_rate = rate_info.rate if rate_info else Decimal("0")

    result = costing.cost_sku(
        stone_lines=children.get("stones", []),
        net_weight=values.get("net_weight") or 0,
        metal=metal,
        pure_rate_per_gram=pure_rate,
    )
    values["stone_amount"] = result.stone_amount
    values["metal_rate"] = result.metal_rate
    values["metal_amount"] = result.metal_amount
    values["total_rs"] = result.total_rs
    values["default_price"] = result.default_price

    # Each stone line stores its own amount, computed from the SALE price.
    for row in children.get("stones", []):
        row["amount"] = costing.stone_line_amount(
            row.get("weight_cts"), row.get("sale_price")
        )


_register(CrudSpec(
    key="sku.product_sku_master",
    title="Product SKUs",
    model=ProductSku,
    order_by="sku_code",
    search_hint="Search by SKU, description, design no, style…",
    before_save=_price_product_sku,
    # One screen, not several scrolls (5 Nov T-11): sections side by side.
    form_columns=3,
    form_sections={"sku_code": "Identity", "metal_id": "Metal & Weight",
                   "stone_amount": "Pricing", "remark": "Classification",
                   "mt_plt_col": "Physical", "is_rubber": "Flags & Refs"},
    # The eleven shortcuts listed down the right of the legacy screen. The
    # client uses them by reflex, so they are bound and shown. Those whose
    # panel belongs to a module that is not built yet say so rather than
    # doing nothing silently.
    shortcuts=[
        Shortcut("Ctrl+S", "Stone Info", target="stones"),
        Shortcut("Ctrl+I", "Image", action="image_attach"),
        Shortcut("Ctrl+R", "Remove Image", action="image_remove"),
        Shortcut("F5", "More Details", target="design_no"),
        Shortcut("Ctrl+F", "Finding Info",
                 note="Findings are not used by the client, so this panel is "
                      "not built. Raised as decision D2 in the 3 September session."),
        Shortcut("Ctrl+O", "Parts/Mould Info", target="master_sku",
                 note="Jumps to the reference fields. The Parts/Mould panel "
                      "arrives with the Manufacturing module."),
        Shortcut("Ctrl+L", "Labour Info",
                 note="Per-SKU labour was dropped from this screen at the client's request. Labour rates live in the Labour master, and karigar setting labour in the Setting Labour Chart."),
        Shortcut("Ctrl+P", "Mfg Process Info",
                 note="The per-SKU process routing panel arrives with the "
                      "Production Planning module."),
        Shortcut("Ctrl+G", "Client Ref(s)",
                 note="Client references arrive with the Quotation module."),
        Shortcut("Ctrl+N", "Vendor Ref(s)",
                 note="Vendor references arrive with the Purchase module."),
        Shortcut("Ctrl+T", "Extra Metal",
                 note="Extra-metal lines arrive with the Manufacturing module."),
    ],
    fields=[
        Field("sku_code", "SKU", required=True,
              help_text='e.g. "ER-1337", "625 CHOKAR", "BANG-597".'),
        Field("tag_price", "Tag Price", type="float", in_list=False,
              help_text="The figure the legacy screen prints under the SKU. Never "
                        "explained, so it is stored as entered and nothing is "
                        "derived from it."),
        Field("description", "Description"),
        Field("item_id", "Item", type="fk", fk_model=Item, fk_label=_item_label,
              on_change=_fill_family_from_item,
              help_text="Classifies the SKU. Family fills in from the master; "
                        "the metal karat is typed by hand."),
        Field("family_id", "Family", type="fk", fk_model=FamilyCategory,
              fk_label=_family_label),
        Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label,
              on_change=_show_metal_fineness),
        Field("metal_fineness", "Fineness", type="float", decimals=4, readonly=True,
              in_list=False,
              help_text="From the chosen metal head. Costing reads the master, "
                        "never this copy."),
        Field("gross_weight", "Gross Wt", type="float", decimals=4,
              on_change=_sku_net_from_gross),
        Field("net_weight", "Net Wt", type="float", decimals=4,
              help_text="Gross less the stones / 5; can be typed over."),
        Field("is_active", "Active", type="bool", default=True),

        # -- money: derived, shown but never typed ----------------------
        Field("stone_amount", "Stone Amount", type="float", readonly=True, in_list=False),
        Field("metal_rate", "Mt Rate", type="float", decimals=4, readonly=True,
              in_list=False),
        Field("metal_amount", "Metal Amount", type="float", readonly=True, in_list=False),
        Field("total_rs", "TOTAL RS", type="float", readonly=True, in_list=False),
        Field("default_price", "Default Price RS", type="float", readonly=True,
              in_list=False,
              help_text="(Stone + Metal) × the margin multiplier. Recalculated on save."),
        # -- money: typed ------------------------------------------------
        # Labour Amount, Finding Labour and Setting Amount are deliberately
        # absent: the client confirmed they are not needed on this screen. The
        # verified record agrees - on ER-1337 all three were blank and TOTAL RS
        # equalled Stone Amount to the paisa. (Setting labour is still paid to
        # karigars; that lives in the Setting Labour Chart and its month-end
        # settlement, not here.)
        Field("manual_price_pct", "Manual Price %", type="float", decimals=4,
              in_list=False,
              help_text="A separate override. Stored alongside the derived price — "
                        "neither overwrites the other."),
        Field("extra_amount", "Extra Amt", type="float", in_list=False),

        # -- identity / classification ------------------------------------
        Field("remark", "Remark", in_list=False),
        Field("category", "Category", in_list=False),
        Field("category2", "Category 2", in_list=False),
        Field("pattern", "Pattern", in_list=False),
        Field("pattern2", "Pattern 2", in_list=False),
        Field("s_item", "S-Item", in_list=False),
        Field("style", "Style", in_list=False),
        Field("item_pcs", "Item Pcs", type="int", default=1, in_list=False),

        # -- physical -------------------------------------------------------
        Field("mt_plt_col", "Mt/Plt. Col", in_list=False),
        Field("enamal_col", "Enamal Col", in_list=False),
        Field("jewelry_size", "Jewelry Size", in_list=False),
        Field("chain_type", "Chain Type", in_list=False),
        Field("length", "L", in_list=False),
        Field("design_no", "Design No", in_list=False),
        Field("mt_loss_pct", "Mt Loss %", type="float", decimals=4, in_list=False),
        Field("tolerance_pct", "Tolerance %", type="float", decimals=4, in_list=False),
        Field("tolerance_g", "Tolerance G", type="bool", in_list=False),
        Field("avg_loss_pct", "Avg Loss %", type="float", decimals=4, in_list=False),
        Field("stamp", "Stamp", in_list=False),
        Field("snap", "Snap", in_list=False),
        Field("inscription", "Inscription", in_list=False),
        Field("jwl_type", "Jwl. Type", in_list=False),

        # -- flags ------------------------------------------------------------
        Field("is_rubber", "Rubber", type="bool", in_list=False),
        Field("is_master", "Master", type="bool", in_list=False),
        Field("is_cad", "CAD", type="bool", in_list=False),
        Field("is_cpx", "CPX", type="bool", in_list=False),
        Field("is_sizable", "Sizable", type="bool", in_list=False),
        Field("upc", "UPC", in_list=False),
        Field("link_cert", "Link Cert", in_list=False),
        Field("mc_pct", "MC %", type="float", decimals=4, readonly=True,
              in_list=False,
              help_text="Zero on every record seen and never explained — carried, "
                        "not computed."),
        Field("lc_pct", "LC %", type="float", decimals=4, readonly=True,
              in_list=False),

        # -- references (meaning not yet explained) -----------------------
        Field("master_sku", "MasterSKU", in_list=False),
        Field("sku_ref", "SKU Ref.", in_list=False),
        Field("hu_id", "HU Id", in_list=False),
        Field("min_pcs", "MIN.Pcs", type="int", in_list=False),
        Field("box_qty", "Box Qty", type="int", in_list=False),

        # -- images (T-25) --------------------------------------------------
        # Three images per SKU is the one thing the client asked for that the
        # legacy system does not already do. Cert Image already existed; the
        # CAD/STL file is a 3D attachment, deliberately separate from the CAD
        # image (which of the two the client meant is still open — Q20).
        Field("image_finished", "Finished", type="image", in_list=False),
        Field("image_design", "Design", type="image", in_list=False),
        Field("image_cad", "CAD", type="image", in_list=False),
        Field("image_cert", "Cert", type="image", in_list=False),
        Field("cad_stl_file", "CAD / STL File", in_list=False,
              help_text="A 3D file attachment — separate from the CAD image."),

        # -- stone bill of material ------------------------------------------
        Field("stones", "Stone Info", type="child", in_list=False,
              help_text="Amounts compute from the SALE price. Several rows per SKU "
                        "is normal.",
              child=ChildSpec(
                  model=ProductSkuStone, fk_attr="product_id", order_by="id",
                  height=200, summary=_stone_grid_summary,
                  row_template={"pieces": 0, "weight_cts": 0, "cost_price": 0,
                                "sale_price": 0, "per": "Cts"},
                  fields=[
                      Field("stone_sku_id", "SSKU", type="fk", fk_model=StoneSku,
                            fk_label=_stonesku_label, on_change=_fill_stone_price),
                      Field("description", "Description"),
                      Field("size_id", "Size", type="fk", fk_model=StoneSize,
                            fk_label=_size_label),
                      Field("wt_per_pcs", "Wt/Pcs", type="float", decimals=4),
                      Field("min_wt", "MinWt", type="float", decimals=4),
                      Field("pieces", "Pcs", type="int"),
                      Field("weight_cts", "Weight", type="float", decimals=4),
                      Field("brk_wt_pct", "Brk Wt%", type="float", decimals=4),
                      Field("cost_price", "Cost Price", type="float", decimals=4),
                      Field("sale_price", "Sale Price", type="float", decimals=4),
                      Field("per", "Per", type="choice",
                            choices=["Cts", "Pcs", "Gms"]),
                  ],
              )),
    ],
))


# ==========================================================================
# Production Planning (11 September session)
# ==========================================================================
_sku_label = lambda p: f"{p.sku_code}" + (f" - {p.description}" if p.description else "")
_location_label = lambda l: f"{l.code} - {l.name}"
_stone_sku_label = lambda s: s.sku_code
_job_fk_label = lambda j: j.label
_bag_line_label = lambda b: b.label
_mould_label = lambda m: f"{m.code} - {m.name}"


def _fill_order_line_from_sku(grid, row: int, sku_id) -> None:
    """Picking a SKU on an order line brings its description, metal and
    weights across; anything already typed on the line is left alone."""
    if not sku_id:
        return
    with SessionLocal() as s:
        sku = s.get(ProductSku, sku_id)
    if sku is None:
        return
    if not grid.cell_value(row, "sku_desc"):
        grid.set_cell_value(row, "sku_desc", sku.description)
    if not grid.cell_value(row, "metal_id") and sku.metal_id:
        grid.set_cell_value(row, "metal_id", sku.metal_id)
    if not grid.cell_value(row, "net_wt_per_pcs"):
        grid.set_cell_value(row, "net_wt_per_pcs", sku.net_weight)
    if not grid.cell_value(row, "gwt_per_pcs"):
        grid.set_cell_value(row, "gwt_per_pcs", sku.gross_weight)
    if not grid.cell_value(row, "loss_pct") and getattr(sku, "mt_loss_pct", None):
        grid.set_cell_value(row, "loss_pct", sku.mt_loss_pct)
    if not grid.cell_value(row, "tot_gross_wt"):
        pcs = grid.cell_value(row, "pcs") or 1
        grid.set_cell_value(row, "tot_gross_wt", Decimal(str(sku.gross_weight or 0)) * pcs)


def _order_line_guard(line, session) -> str | None:
    """A line a sale was made against cannot be removed from the order."""
    from diagold.db.models import ReadyVoucher, ReadyVoucherLine
    hit = session.execute(select(ReadyVoucher.vr_no).join(
        ReadyVoucherLine, ReadyVoucherLine.voucher_id == ReadyVoucher.id).where(
        ReadyVoucherLine.order_line_id == line.id).limit(1)).first()
    if hit:
        return (f"Line {line.sno} was sold against (sale Vr {hit[0]}) - it cannot be "
                "removed from the order.")
    return None


def _order_lines_summary(rows: list[dict]) -> str:
    pcs = sum(int(r.get("pcs") or 0) for r in rows)
    gwt = sum(Decimal(str(r.get("tot_gross_wt") or 0)) for r in rows)
    return f"{len(rows)} line(s) · {pcs} pcs · gross {gwt:.3f} g · one job per line on save"


def _validate_order(values: dict, children: dict[str, list[dict]]) -> str | None:
    if values.get("order_type") == "Customer" and not values.get("account_id"):
        return ("A customer order needs a customer.\n\nPick the account, or set "
                "Ord Type to Stock if this is for stock.")
    lines = [r for r in children.get("lines", [])
             if r.get("product_sku_id") or (r.get("sku_desc") or "").strip()]
    if not lines and not values.get("is_repair"):
        return ("An order needs at least one SKU line.\n\nPick a SKU on the line (or "
                "type a description), then Save. For a repair order tick Repair - its "
                "pieces are added with Repair List.")
    empty = [n for n, r in enumerate(lines, start=1) if int(r.get("pcs") or 0) <= 0]
    if empty:
        return (f"Line {empty[0]} has no pieces.\n\nEvery line needs Pcs of 1 or more - "
                "one job is allotted per line, for that many pieces.")
    return None


def _warn_order(values: dict, children: dict, session) -> str | None:
    """A delivery date before the order date (5 Nov R23: order 2026-10-10,
    delivery 2024-10-10 went through) - asked, not refused. A repair line
    typed in rather than picked on Repair List (17 Nov T-06: Order 3's job
    25007 came out 18KT, new weights, CAD -> CASTING, no link to the piece)."""
    od = values.get("order_date")
    notes = []
    if values.get("is_repair"):
        loose = []
        for n, r in enumerate(children.get("lines", []), start=1):
            line = session.get(OrderLine, r["id"]) if r.get("id") else None
            if line is None or not line.stock_item_id:
                loose.append(str(n))
        if loose:
            notes.append(f"Repair order line {', '.join(loose)} is not a piece picked on Repair "
                         "List, so its job starts as a new piece (the SKU's metal, no weights, "
                         "stones or C-Ref, the whole route).\n\nTo repair a sold piece: Sale "
                         "Return, Ready Repair Issue, then save the order with no line and use "
                         "Repair List.")
    dates = [("Delivery Date", values.get("delivery_date"))] + [
        (f"line {n} Del Dt", r.get("delivery_date"))
        for n, r in enumerate(children.get("lines", []), start=1)]
    before = [f"{what} {d:%d-%m-%Y}" for what, d in dates if od and d and d < od]
    if before:
        notes.append(f"{', '.join(before)} is before the order date {od:%d-%m-%Y}.")
    # More than six months out (17 Nov: Order 8 of 16-11-2026 due 30-11-2027).
    far = [f"{what} {d:%d-%m-%Y}" for what, d in dates if od and d and (d - od).days > 183]
    if far:
        notes.append(f"{', '.join(far)} is more than six months after the order date "
                     f"{od:%d-%m-%Y} - is the year right?")
    return "\n\n".join(notes) or None


def _prepare_order(values: dict, children: dict, session) -> None:
    if not values.get("order_no"):
        values["order_no"] = production.next_number(session, Order.order_no)
    if values.get("order_type") == "Stock":
        values["account_id"] = None
    # Serials are what link a line to its job, so they are always 1..n.
    kept = []
    for r in children.get("lines", []):
        if r.get("product_sku_id") or (r.get("sku_desc") or "").strip():
            kept.append(r)
    for n, r in enumerate(kept, start=1):
        r["sno"] = n
    children["lines"] = kept


def _order_saved(order, children, session) -> None:
    # Jobs on save, or later from Production - Planning ▸ Job Card (12 Oct).
    production.order_saved(session, order)


def _order_delete(order, session) -> None:
    production.delete_order(session, order)


def _order_repair_list(widget, order) -> None:
    """Repair List (2 Oct §4.11): pick existing pieces for a repair order -
    Select, Location, Barcode, Job No, SKU, C-Ref, Metal, Color, Pcs, G-Wt,
    N-Wt - and they become its lines, with a job each."""
    from PySide6.QtWidgets import QDialog, QMessageBox

    from diagold.services import sales
    from diagold.services.production import ProductionError
    from diagold.ui.ready_vouchers import PiecePicker
    if order is None:
        QMessageBox.information(widget, "Repair List", "Select a repair order first.")
        return
    if not order.is_repair:
        QMessageBox.information(widget, "Repair List", f"Order {order.order_no} is not ticked "
                                "Repair - edit it, tick Repair and Save first.")
        return
    with SessionLocal() as s:
        rows = sales.repair_stock(s, order.account_id)
    dlg = PiecePicker(rows, f"Repair Stock — Order {order.order_no}", widget)
    if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.picked():
        return
    with SessionLocal() as s:
        try:
            n = sales.attach_repair_pieces(s, s.get(Order, order.id),
                                           [r["stock_item_id"] for r in dlg.picked()])
            s.commit()
        except ProductionError as exc:
            s.rollback()
            QMessageBox.warning(widget, "Repair List", str(exc))
            return
    widget.reload()
    QMessageBox.information(widget, "Repair List", f"{n} piece(s) added to order "
                            f"{order.order_no}, each with its job.")


def _order_print(widget, order) -> None:
    """Order print (5 Oct §4.6): C-Ref when "C-ref Applicable", SKU
    descriptions when "Add SKU Description", prices when "Show/Hide Price in
    PrintOut", and the Order declaration at the foot."""
    from PySide6.QtWidgets import QMessageBox
    if order is None:
        QMessageBox.information(widget, "Print", "Select an order first.")
        return
    path = _order_sheet_pdf(order.id)
    QMessageBox.information(widget, "Print", f"Saved {path}")


def _order_sheet_pdf(order_id: int):
    from diagold.services import admin as ADM, documents, order_shipping
    with SessionLocal() as s:
        o = s.get(Order, order_id)
        a = s.get(Account, o.account_id) if o.account_id else None
        cref = settings.opt_on("opt.cref_applicable", s)
        desc = settings.opt_on("opt.add_sku_description", s)
        price = settings.opt_on("opt.show_price_in_print", s)
        head = ("<tr><th>#</th><th>SKU</th>" + ("<th>Description</th>" if desc else "")
                + ("<th>C-Ref</th>" if cref else "") + "<th>Metal</th><th>Colour</th>"
                "<th>Size</th><th>Pcs</th><th>Delivery</th>"
                + ("<th>Metal Amount</th>" if price else "") + "</tr>")
        rows = []
        for l in o.lines:
            sku = s.get(ProductSku, l.product_sku_id) if l.product_sku_id else None
            metal = s.get(Metal, l.metal_id) if l.metal_id else None
            rows.append(
                f"<tr><td>{l.sno}</td><td>{sku.sku_code if sku else ''}</td>"
                + (f"<td>{l.sku_desc or (sku.description if sku else '')}</td>" if desc else "")
                + (f"<td>{l.c_ref}</td>" if cref else "")
                + f"<td>{metal.name if metal else ''}</td><td>{l.colour}</td><td>{l.size}</td>"
                f"<td align=right>{l.pcs}</td>"
                f"<td>{l.delivery_date.strftime('%d-%m-%Y') if l.delivery_date else ''}</td>"
                + (f"<td align=right>{Decimal(str(l.metal_amount or 0)):,.2f}</td>"
                   if price else "") + "</tr>")
        html = (f"<h2>Order {o.order_no}</h2><p>Date {o.order_date:%d-%m-%Y} · "
                f"{a.name if a else ''}" + (f" · Ref {o.ref}" if o.ref else "")
                + (f" · Terms {o.terms}" if o.terms else "") + "</p>"
                "<table border=1 cellspacing=0 cellpadding=3 width=100%>" + head
                + "".join(rows) + "</table>" + order_shipping.print_html(o)
                + ADM.declaration_html(s, "order"))
        path = documents.PRINT_DIR / f"order_{o.order_no}.pdf"
    documents.to_pdf(html, path)
    return path


def _order_after_save(widget, order_id: int) -> None:
    """Save -> "Print Order Sheet? Yes / No", as the legacy order asks (12 Oct)."""
    from PySide6.QtWidgets import QMessageBox
    with SessionLocal() as s:
        o = s.get(Order, order_id)
        no = o.order_no if o else ""
    with SessionLocal() as s:
        on_save = settings.opt_on(production.JOBS_ON_SAVE_SETTING, s) or (o and o.is_repair)
    if not on_save:
        no = f"{no} saved. Its lines wait in Production - Planning ▸ Job Card ▸ Show Orders"
        no += " for their jobs"
    else:
        no = f"{no} saved"
    yes = QMessageBox.question(widget, "Order", f"Order {no}.\n\nPrint Order Sheet?")
    if yes == QMessageBox.StandardButton.Yes:
        QMessageBox.information(widget, "Print", f"Saved {_order_sheet_pdf(order_id)}")


def _order_shipping(widget, order) -> None:
    """Shipping Details (12 Oct video): despatch, order, buyer / consignee and
    export details of the selected order."""
    from PySide6.QtWidgets import QMessageBox
    from diagold.ui.order_shipping import open_for
    if order is None:
        QMessageBox.information(widget, "Shipping Details", "Select an order first.")
        return
    if open_for(widget, order.id):
        widget.reload()


def _order_requirement_sheet(widget, order) -> None:
    """Stone Requirements for every job of the selected order (§4.1 action)."""
    from PySide6.QtWidgets import QMessageBox
    from diagold.services import documents
    if order is None:
        QMessageBox.information(widget, "Requirement Sheet", "Select an order first.")
        return
    with SessionLocal() as s:
        jobs = list(s.scalars(select(Job).where(Job.order_id == order.id,
                                                Job.status != "cancelled")))
        templates = documents.templates_for(s, "stone_req")
        if not jobs or not templates:
            QMessageBox.information(widget, "Requirement Sheet",
                                    "This order has no jobs yet." if not jobs
                                    else "No Stone Requirements template is active.")
            return
        paths = [documents.print_job(s, j, templates[0]) for j in jobs]
        s.commit()
    QMessageBox.information(widget, "Requirement Sheet",
                            "Printed:\n" + "\n".join(str(p) for p in paths))


def _order_day_book(widget, _order) -> None:
    from diagold.ui.production import show_in_dialog
    from diagold.ui.reports import ReportWidget, build_specs
    show_in_dialog(widget, ReportWidget(build_specs()["order_day_book"]), "Order Day Book")


_register(CrudSpec(
    key="production_planning.order",
    title="Orders",
    model=Order,
    order_by="-order_no",
    date_field="order_date",
    search_hint="Search by ref, terms, remark…",
    validate=_validate_order,
    warn=_warn_order,
    before_save=_prepare_order,
    after_save=_order_saved,
    before_delete=_order_delete,
    after_accept=_order_after_save,
    form_width=1180, form_maximized=True,
    extra_buttons=[("Print", _order_print), ("Shipping Details", _order_shipping),
                   ("Requirement Sheet", _order_requirement_sheet),
                   ("Day Book", _order_day_book), ("Repair List", _order_repair_list)],
    fields=[
        Field("order_no", "Ord No", type="int", readonly=True,
              help_text="Allotted on save. Live numbers migrate as they are."),
        Field("order_date", "Date", type="date", default=date.today, required=True),
        Field("order_type", "Ord Type", type="choice", choices=list(Order.ORDER_TYPES),
              default="Customer"),
        Field("account_id", "Customer", type="fk", fk_model=Account, fk_label=_account_label),
        Field("ref", "Ref"),
        Field("terms", "Terms"),
        Field("currency_code", "Currency", default="INR", in_list=False),
        Field("delivery_date", "Delivery Date", type="date"),
        Field("priority", "Priority",
              help_text="Heard as an order-time field; values and effect not yet "
                        "explained (Q9). Free text until then."),
        Field("remark", "Remark"),
        Field("tracking_no", "Tracking No", in_list=False,
              help_text="The courier / despatch tracking number (12 Oct video). The rest "
                        "of the despatch and export details are under Shipping Details."),
        Field("is_repair", "Repair", type="bool", default=False,
              help_text="A repair order: its lines are existing pieces, picked with Repair "
                        "List on the order list. Each becomes a repair job that keeps the "
                        "old Stock No; the old stones are carried (status OLD) as Tools ▸ "
                        "Option says (to confirm, 9 Oct Q5)."),
        Field("lines", "SKU Lines", type="child",
              help_text="One job is allotted per line when the order is saved. "
                        "Field rules were explained on the call but the audio was "
                        "lost - defaults here are unconfirmed (C-05).",
              child=ChildSpec(
                  model=OrderLine, fk_attr="order_id", order_by="sno",
                  # Saved in place: a sale points at its order line (5 Nov -
                  # editing a sold order failed on the wholesale replace).
                  keep_ids=True, row_delete_guard=_order_line_guard,
                  summary=_order_lines_summary, height=190,
                  fields=[
                      Field("sno", "Sno", type="int", default=1),
                      Field("product_sku_id", "SKU", type="fk", fk_model=ProductSku,
                            fk_label=_sku_label, on_change=_fill_order_line_from_sku),
                      Field("sku_desc", "SKU Desc"),
                      Field("c_ref", "C-Ref"),
                      Field("line_po", "Line P.O."),
                      Field("metal_id", "Metal", type="fk", fk_model=Metal,
                            fk_label=_metal_label),
                      Field("loss_pct", "Loss%", type="float", decimals=3),
                      Field("colour", "Col", type="choice", choices=["Y", "W", "R", ""]),
                      Field("size", "Size"),
                      Field("pcs", "Pcs", type="int", default=1),
                      Field("gwt_per_pcs", "G-Wt/Pcs", type="float", decimals=3),
                      Field("net_wt_per_pcs", "N-Wt/Pcs", type="float", decimals=3),
                      Field("tot_gross_wt", "Tot GWt", type="float", decimals=3),
                      Field("metal_rate_unit", "Metal Rate Unit"),
                      Field("metal_amount", "Mt Amt", type="float"),
                      Field("delivery_date", "Del Dt", type="date"),
                      Field("priority", "Priority"),
                      Field("remark", "Remark"),
                  ],
              )),
    ],
))


def _fill_stone_line(grid, row: int, sku_id) -> None:
    if not sku_id:
        return
    with SessionLocal() as s:
        sku = s.get(StoneSku, sku_id)
    if sku is None:
        return
    if not grid.cell_value(row, "size"):
        grid.set_cell_value(row, "size", sku.size)
    # The user picked this stone / size: its per-piece weight and type follow.
    if sku.wt_per_pcs or not grid.cell_value(row, "wt_per_pcs"):
        grid.set_cell_value(row, "wt_per_pcs", sku.wt_per_pcs)
    if not grid.cell_value(row, "price_unit"):
        grid.set_cell_value(row, "price_unit", sku.per or "Cts")
    if sku.stone_type or not grid.cell_value(row, "s_type"):
        grid.set_cell_value(row, "s_type", sku.stone_type)
    # Where is it? Point Location at the place holding the most of it, unless
    # the user already chose a location that has some.
    with SessionLocal() as s:
        held = production.holdings(s, "stone", sku.id, sku.size)
        held = [(l.id, p, w) for l, p, w in held]
    current = grid.cell_value(row, "location_id")
    if held and not any(lid == current for lid, _, _ in held):
        grid.set_cell_value(row, "location_id", held[0][0])


def _fill_stone_weight(grid, row: int, pcs) -> None:
    """Weight follows pieces x weight-per-piece until typed by hand."""
    per = grid.cell_value(row, "wt_per_pcs")
    if per and not grid.cell_value(row, "weight"):
        grid.set_cell_value(row, "weight", Decimal(str(per)) * int(pcs or 0))


def _stone_issue_pending(widget, _selected) -> None:
    """Show Pending: jobs whose bag still needs stones; picking one opens a new
    Stone Issue on it with those lines filled in (28 Sept R3)."""
    from PySide6.QtWidgets import QDialog

    from diagold.ui.production import PendingDialog
    with SessionLocal() as s:
        rows = production.pending_stone_jobs(s)
    dlg = PendingDialog(
        "Show Pending — stones still to issue",
        "Jobs whose bag has not yet received every stone its SKU needs (Pnd). Open one "
        "to issue the missing stones.",
        [("job_no", "Job No"), ("sku", "SKU"), ("client", "Client"), ("lines", "Lines"),
         ("pnd_pcs", "Pnd Pcs"), ("pnd_wt", "Pnd Wt")],
        rows, "No job is waiting for stones.", widget)
    if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.picked:
        return
    with SessionLocal() as s:
        job = s.get(Job, dlg.picked["_job_id"])
        lines = production.pending_stone_lines(s, job)
    widget.new_with({"job_id": job.id, "lines": lines})


def _stone_issue_summary(rows: list[dict]) -> str:
    pcs = sum(int(r.get("pcs") or 0) for r in rows)
    wt = sum(Decimal(str(r.get("weight") or 0)) for r in rows)
    return f"{len(rows)} line(s) · {pcs} pcs · {wt:.3f}"


def _prepare_stone_issue(values: dict, children: dict, session) -> None:
    if not values.get("vr_no"):
        values["vr_no"] = production.next_number(session, StoneIssue.vr_no)
    for n, r in enumerate(children.get("lines", []), start=1):
        r["sno"] = n


def _stone_issue_saved(issue, children, session) -> None:
    # A new voucher posts; an edited one takes its old postings out first (6 Nov).
    production.repost_stone_issue(session, issue)


def _stone_issue_delete(issue, session) -> None:
    production.delete_stone_issue(session, issue)


def _stone_issue_job_picked(form, job_id) -> None:
    """"Inventory Already Issued on this JobNo..." (old software, 5 Dec video):
    a new Stone Issue on a job that already has one says so - and goes on."""
    if not job_id or getattr(form, "instance", None) is not None:
        return
    from PySide6.QtWidgets import QMessageBox
    with SessionLocal() as s:
        vrs = list(s.scalars(select(StoneIssue.vr_no).where(StoneIssue.job_id == job_id)
                             .order_by(StoneIssue.vr_no)))
    if vrs and getattr(form, "_issued_told", None) != job_id:
        form._issued_told = job_id
        QMessageBox.information(form, "Stone Issue",
                                "Stones already issued on this Job No (Vr "
                                + ", ".join(str(v) for v in vrs[-5:]) + "). "
                                "This voucher adds to them.")


def _stone_issue_warn(values: dict, children: dict, session) -> str | None:
    """"Stock Negative ... Do You Want To Continue" (12 Oct, Vr 14800) - asked
    when Tools ▸ Option says warn; block refuses at save, allow says nothing."""
    from diagold.services import inventory as INV
    from diagold.services import polki_chart as PC
    msgs = []
    if not values.get("is_opening") and INV.negative_mode(session) == "warn":
        short = production.stone_issue_shortfalls(session, children.get("lines", []))
        if short:
            msgs.append("Stock Negative...\n" + "\n".join(short))
    # Polki weight per piece against their chart (5 Dec: alert past 15%).
    far = PC.warning(session, children.get("lines", []))
    if far:
        msgs.append(far)
    return "\n\n".join(msgs) or None


_register(CrudSpec(
    key="production_planning.stone_issue",
    title="Stone Issue on Job-Card",
    model=StoneIssue,
    order_by="-vr_no",
    date_field="vr_date",
    search_hint="Search by ref, barcode, lot…",
    editable=True, before_delete=_stone_issue_delete,
    before_save=_prepare_stone_issue,
    after_save=_stone_issue_saved,
    warn=_stone_issue_warn,
    extra_buttons=[("Show Pending", _stone_issue_pending)],
    form_width=1180,
    fields=[
        Field("vr_no", "Vr No", type="int", readonly=True),
        Field("job_id", "Job No", type="fk", fk_model=Job, fk_label=_job_fk_label,
              required=True, on_change=_stone_issue_job_picked),
        Field("vr_date", "Date", type="date", default=date.today, required=True),
        Field("ref_no", "Ref No"),
        Field("account_id", "Account", type="fk", fk_model=Account,
              fk_label=_account_label, in_list=False),
        Field("barcode", "Barcode", in_list=False,
              help_text="Scan or type; lot and barcode are recorded on the voucher. "
                        "Barcode-driven line fill needs the label format (C-05)."),
        Field("lot_no", "Lot No", in_list=False),
        Field("is_opening", "Opening", type="bool", default=False,
              help_text="Opening: the stones were already with the job when the "
                        "system started - no location is reduced (assumption, C-05)."),
        Field("remark", "Remark", in_list=False),
        Field("lines", "Stones", type="child",
              help_text="Each line leaves its Location and lands in the job's bag as "
                        "Received in the bag of the Job No above.",
              child=ChildSpec(
                  model=StoneIssueLine, fk_attr="issue_id", order_by="sno",
                  summary=_stone_issue_summary, height=190,
                  row_template={"price_unit": "Cts"}, carry=("location_id",),
                  fields=[
                      Field("sno", "SNo", type="int", default=1),
                      # No Job column on the line (19 Nov): every line goes to
                      # the Job No above.
                      Field("location_id", "Location", type="fk", fk_model=Location,
                            fk_label=_location_label),
                      # SSKU = the stone's name once, Size = that stone's sizes;
                      # the pair is the Stone SKU (6 Nov).
                      Field("stone_sku_id", "SSKU", type="stone_sku", fk_model=StoneSku,
                            on_change=_fill_stone_line),
                      Field("size", "Size", type="stone_size"),
                      Field("particulars", "Particulars"),
                      Field("wt_per_pcs", "Wt/Pcs", type="float", decimals=4),
                      Field("req_pcs", "Req Pcs", type="int"),
                      Field("req_wt", "Req Wt", type="float", decimals=3),
                      Field("pcs", "Pcs", type="int", on_change=_fill_stone_weight),
                      Field("weight", "Weight", type="float", decimals=3),
                      Field("price_unit", "Price Unit", type="choice",
                            choices=["Cts", "Pcs", "Gms"]),
                      Field("s_type", "S Type"),
                      Field("remark", "Remark"),
                  ],
              )),
    ],
))


def _prepare_inv_return(values: dict, children: dict, session) -> None:
    if not values.get("vr_no"):
        values["vr_no"] = production.next_number(session, InventoryReturn.vr_no)
    for n, r in enumerate(children.get("lines", []), start=1):
        r["sno"] = n


def _inv_return_saved(ret, children, session) -> None:
    production.apply_inventory_return(session, ret)


def _inv_return_summary(rows: list[dict]) -> str:
    pcs = sum(int(r.get("pcs") or 0) for r in rows)
    wt = sum(Decimal(str(r.get("weight") or 0)) for r in rows)
    return f"{len(rows)} line(s) · {pcs} pcs · {wt:.3f}"


_register(CrudSpec(
    key="production_planning.inv_return",
    title="Return to Inventory",
    model=InventoryReturn,
    order_by="-vr_no",
    date_field="vr_date",
    search_hint="Search by remark…",
    editable=False, deletable=False,
    before_save=_prepare_inv_return,
    after_save=_inv_return_saved,
    form_width=1000,
    fields=[
        Field("vr_no", "Vr No", type="int", readonly=True),
        Field("material_class", "Return of", type="choice",
              choices=["stone", "metal", "mould", "finding"], default="stone",
              help_text="Rtn to Inv - Stone / Metal / Mould / Finding: four variants, "
                        "one shape. Stone lines pick a bag line of the job; metal names "
                        "the head; mould picks the mould; finding is described."),
        Field("job_id", "Job No", type="fk", fk_model=Job, fk_label=_job_fk_label,
              required=True),
        Field("vr_date", "Date", type="date", default=date.today, required=True),
        Field("location_id", "To Location", type="fk", fk_model=Location,
              fk_label=_location_label, required=True),
        Field("account_id", "Account", type="fk", fk_model=Account,
              fk_label=_account_label, in_list=False),
        Field("remark", "Remark", in_list=False),
        Field("lines", "Lines", type="child",
              child=ChildSpec(
                  model=InventoryReturnLine, fk_attr="return_id", order_by="sno",
                  summary=_inv_return_summary, height=170,
                  fields=[
                      Field("sno", "SNo", type="int", default=1),
                      Field("bag_line_id", "Bag line (stone)", type="fk",
                            fk_model=JobBagLine, fk_label=_bag_line_label),
                      Field("metal_id", "Metal", type="fk", fk_model=Metal,
                            fk_label=_metal_label),
                      Field("mould_id", "Mould", type="fk", fk_model=PartMould,
                            fk_label=_mould_label),
                      Field("particulars", "Particulars"),
                      Field("size", "Size"),
                      Field("pcs", "Pcs", type="int"),
                      Field("weight", "Weight", type="float", decimals=3),
                      Field("remark", "Remark"),
                  ],
              )),
    ],
))

_register(CrudSpec(
    key="production_planning.print_templates",
    title="Print Templates",
    model=PrintTemplate,
    order_by="kind",
    search_hint="Search templates…",
    copyable=True,
    fields=[
        Field("name", "Name", required=True),
        Field("kind", "Print", type="choice", choices=[k for k, _ in PrintTemplate.KINDS],
              required=True),
        Field("is_placeholder", "Placeholder", type="bool", default=False,
              help_text="On for the layouts we made up while waiting for the client's "
                        "Word format (C-02). Turn off once a layout matches it."),
        Field("is_active", "Active", type="bool", default=True),
        Field("body", "Layout (HTML)", type="text", in_list=False, rows=22,
              help_text="Placeholders: {{job_no}} {{sku}} {{sku_desc}} {{c_ref}} {{ord_ref}} "
                        "{{order_no}} {{order_date}} {{client}} {{delivery_date}} {{metal}} "
                        "{{karat}} {{colour}} {{pcs}} {{route}} {{remark}} {{photo}} "
                        "{{printed_on}} {{printed_by}} {{company}}. Repeating blocks: "
                        "{{#steps}} seq process short due_date worker status {{/steps}}, "
                        "{{#stones}} particulars size type req_pcs req_wt bal_pcs bal_wt "
                        "unit {{/stones}}, {{#findings}} particulars pcs weight {{/findings}}."),
    ],
))


# --------------------------------------------------------------------------
# Tools ▸ Register a Complaint, Gatepass (5 Oct §4.14, T-10 - confirm use, Q5)
# --------------------------------------------------------------------------
def _prepare_complaint(values: dict, children: dict, session) -> None:
    if not values.get("comp_no"):
        values["comp_no"] = production.next_number(session, Complaint.comp_no)


def _svc(name: str):
    return lambda w, sel: getattr(__import__("diagold.ui.service", fromlist=[name]), name)(w, sel)


_register(CrudSpec(
    key="tools.register_complaint",
    title="Complaint Registration",
    model=Complaint,
    order_by="-comp_no",
    date_field="comp_date",
    search_hint="Search by SKU, complaint…",
    before_save=_prepare_complaint,
    extra_buttons=[("Lookup History", _svc("complaint_lookup")),
                   ("Close", _svc("complaint_close")),
                   ("Complaint Register", _svc("complaint_register"))],
    fields=[
        Field("comp_no", "Comp No", type="int", readonly=True, help_text="Allotted on save."),
        Field("comp_date", "Date", type="date", default=date.today, required=True),
        Field("comp_from", "Complaint From", type="choice", choices=list(Complaint.FROM),
              default="Customer"),
        Field("account_id", "Account", type="fk", fk_model=Account, fk_label=_account_label),
        Field("job_no", "JOB#", type="int"),
        Field("stock_no", "STOCK#", type="int"),
        Field("sku", "SKU"),
        Field("complaint", "Complaint", type="text", rows=3),
        Field("lines", "Details", type="child", in_list=False,
              child=ChildSpec(model=ComplaintLine, fk_attr="complaint_id", order_by="id",
                              fields=[Field("comp_type", "Comp. Type"),
                                      Field("complaint", "Complaint"),
                                      Field("related_person", "Related Person"),
                                      Field("remark", "Remark")])),
        Field("status", "Status", type="choice", choices=["Open", "Closed"], default="Open"),
        Field("closed_on", "Closed On", type="date", in_list=False),
        Field("resolution", "Resolution", in_list=False),
    ],
))


def _prepare_gatepass(values: dict, children: dict, session) -> None:
    if not values.get("gp_no"):
        values["gp_no"] = production.next_number(session, GatePass.gp_no)


_register(CrudSpec(
    key="tools.gatepass",
    title="Gate Pass",
    model=GatePass,
    order_by="-gp_no",
    date_field="gp_date",
    search_hint="Search by destination, description, sealed no…",
    before_save=_prepare_gatepass,
    extra_buttons=[("Upload Picture", _svc("gatepass_photo")),
                   ("Print", _svc("gatepass_print")),
                   ("Register", _svc("gatepass_register"))],
    fields=[
        Field("gp_no", "GP#", type="int", readonly=True, help_text="Allotted on save."),
        Field("gp_date", "Date", type="date", default=date.today, required=True),
        Field("box_weight", "Box Weight", type="float", decimals=3),
        Field("box_pcs", "Box Pcs", type="int"),
        Field("box_description", "Box Description"),
        Field("destination", "Destination", required=True),
        Field("delivery_remark", "Delivery Remark", in_list=False),
        Field("packed_by", "Packed By"),
        Field("delivered_by", "Delivered By"),
        Field("sealed_no", "Sealed Number"),
        Field("received_by", "Received By"),
        Field("received_date", "Received Date", type="date", in_list=False),
        Field("receipt_remark", "Receipt Remark", in_list=False),
        Field("confirmed", "CONFIRMED", type="bool", default=False),
    ],
))


# Quotation (9 Oct T-12) registers itself on import.
from diagold.ui import quotation as _quotation  # noqa: E402,F401
