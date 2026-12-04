"""The application menu structure.

Built from ``HEADING OR SUB HEADING.xlsx`` and put in the legacy DIAGOLD
1.1.7778 order as the 12 Oct walkthrough videos show it: Masters, S.K.U.,
Quotation, Order, M.R.P., Production - Planning, Manufacturing, Purchase,
Inventory, Sale, Accounts, Tools, Reports, Window. ``key`` values are stable
identifiers used to look up the screen to open (see ``diagold/ui/registry.py``)
and to check User Rights permissions - an item moved to another menu keeps its
key (Order is still ``production_planning.order``), so rights and Tools ▸
Option settings already saved carry over.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str


@dataclass(frozen=True)
class MenuGroup:
    key: str
    label: str
    items: list[MenuItem] = field(default_factory=list)


def _g(key: str, label: str, items: list[tuple[str, str]]) -> MenuGroup:
    # An item key with a dot is already a full key (an item moved here from
    # another menu keeps its key).
    return MenuGroup(key, label, [MenuItem(ik if "." in ik else f"{key}.{ik}", il)
                                  for ik, il in items])


MENU: list[MenuGroup] = [
    _g("master", "Masters", [
        ("company", "Company"),
        ("user_right", "User Right"),
        ("currency", "Currency"),
        ("account", "Account"),
        ("metal", "Metal"),
        ("location", "Location"),
        ("parts_mould", "Parts / Mould"),
        ("sku_info", "SKU Info"),
        ("item", "Item"),
        ("family_category", "Family / Category"),
        ("colour", "Colour"),
        ("stone_group", "Stone Group"),
        ("stone_info", "Stone"),
        ("stone_shape", "Shape"),
        ("stone_kind", "Type"),
        ("stone_quality", "Quality"),
        ("stone_size", "Size"),
        ("setting_type", "Setting Type"),
        ("setting_labour", "Setting Labour Chart"),
        ("manufacturing", "Manufacturing"),
        ("default_process", "Set Default Process"),
        ("daily_metal_rate", "Daily Metal Rate"),
        ("daily_labour_rate", "Daily Labour Rates"),
        ("labour", "Labour"),
        ("set_margins", "Set Margins"),
        ("other", "Other"),
    ]),
    _g("sku", "S.K.U.", [
        ("stone_sku", "Stone SKU"),
        ("product_sku_master", "Product SKU Master"),
    ]),
    _g("quotation", "Quotation", [
        ("quotation", "Quotation"),
        ("day_book", "Day Book"),
        ("setting", "Setting"),
    ]),
    # The legacy Order menu (12 Oct video): Order, Day Book, Order List,
    # Ship Tracking Number, Status ▸. Order and its Day Book keep their
    # Production-Planning keys.
    _g("order", "Order", [
        ("production_planning.order", "Order"),
        ("production_planning.day_book", "Day Book"),
        ("order_list", "Order List"),
        ("ship_tracking", "Ship Tracking Number"),
        ("status", "Status"),
    ]),
    _g("mrp", "M.R.P.", [
        ("mrp", "MRP"),
        ("purchase_order", "Purchase Order"),
    ]),
    # In the legacy order (12 Oct video): WIP Job Card, Job Card, Job Mapping,
    # In-House, Job Card Bag, Job History F11, Printing Options, Inv Return ▸,
    # Day Book ▸, Reports ▸. Stone Issue on Job-Card is Inventory ▸ Stone ▸
    # Issue On Job Card there (same screen and key). Opening Stone Balances is
    # ours (no legacy item seen), last. Which items show is a switch in
    # Tools > Option, not a code change (11 Sept R10, C-01).
    _g("production_planning", "Production - Planning", [
        ("wip_job_card", "WIP Job Card"),
        ("job_card", "Job Card"),
        ("job_mapping", "Job Mapping"),
        ("in_house", "In-House"),
        ("job_card_bag", "Job Card Bag"),
        ("job_history", "Job History"),
        ("printing_options", "Printing Options"),
        ("inv_return", "Inv Return"),
        ("pp_day_book", "Day Book"),
        ("reports", "Reports"),
        ("opening_stone", "Opening Stone Balances"),
    ]),
    _g("manufacturing", "Manufacturing", [
        ("waxing", "Waxing"),
        ("issue", "Issue"),
        ("received", "Received"),
        ("repair_issue", "Repair Issue"),
        ("extra_issue", "Extra Issue"),
        ("issue_day_book", "Issue Day Book"),
        ("received_day_book", "Received Day Book"),
        ("job_costing", "Job Costing"),
        ("mfg_transfer", "MFG Transfer"),
        ("pending_mfg_transfer", "Pending for MFG Transfer"),
        ("mfg_transfer_day_book", "MFG Transfer Day Book"),
        ("stamping_engraving", "Stamping / Engraving List"),
        ("reports", "Reports"),
    ]),
    _g("purchase", "Purchase", [
        ("opening_stock", "Opening Stock"),
        ("metal", "Metal"),
        ("metal_debit_note", "Debit Note (Metal)"),
        ("parts_moulds", "Parts / Moulds"),
        ("stones", "Stones"),
        ("stone_debit_note", "Debit Note (Stone)"),
        ("ready_items", "Ready Items"),
        ("ready_item_return", "Ready Item Return"),
        ("approval", "Approval"),
        ("approval_return", "Approval Return"),
        ("settings", "Settings"),
        ("stone_approval", "Stone Approval"),
        ("stone_app_return", "Stone App Return"),
        ("reports", "Reports"),
    ]),
    _g("inventory", "Inventory", [
        ("metal", "Metal"),
        ("stone", "Stone"),
        ("parts_mould", "Parts / Mould"),
        ("physical_stock", "Physical Stock"),
        ("stock_transfer", "Stock Transfer"),
        ("ready_item_receipt", "Ready Item Receipt"),
        ("reports", "Reports"),
    ]),
    # 2 Oct (Session 3 D3): Approval is taken on the sale side only, so it
    # sits under Sale ▸ Ready Stock (and Sale ▸ Stone), not as its own item.
    _g("sale", "Sale", [
        ("ready_stock", "Ready Stock"),
        ("metal", "Metal"),
        ("stone", "Stone"),
        ("reports", "Reports"),
    ]),
    _g("account", "Accounts", [
        ("groups", "Groups"),
        ("voucher_entry", "Voucher Entry"),
        ("outstandings", "Outstandings"),
        ("day_book", "Day Book"),
        ("ledger", "Ledger"),
        ("trial_balance", "Trial Balance"),
        ("more", "More"),
    ]),
    _g("tools", "Tools", [
        ("option", "Option"),
        ("backup", "Backup"),
        ("read_barcode", "Read Barcode"),
        ("stock_reconciliation", "Stock Reconciliation"),
        ("stock_view", "Stock View"),
        ("barcode_catalog", "Barcode Catalog"),
        ("client_stone_price", "Client Wise Stone Price"),
        ("client_labour_price", "Client Wise Labour Price"),
        ("client_setting_price", "Client Wise Setting Price"),
        ("register_complaint", "Register a Complaint"),
        ("gatepass", "Gatepass"),
        ("advance_options", "Advance Options"),
        ("audit_log", "Audit Log"),
        ("negative_alerts", "Negative Stock Alerts"),
        ("login_requests", "Login Requests"),
        ("whatsapp_log", "WhatsApp Log"),
        ("o2d_sheet", "O2D Google Sheet"),
        ("software_update", "Software Update"),
        ("change_password", "Change Password"),
        ("shortcut_keys", "Shortcut Keys"),
    ]),
    _g("reports", "Reports", [
        ("all_reports", "All Reports"),
        ("mis_reports", "M.I.S. Reports"),
        ("sales_dashboard", "Sales Dashboard"),
        ("business_dashboard", "Business Dashboard"),
    ]),
    _g("window", "Window", [
        ("cascade", "Cascade"),
        ("tile", "Tile"),
        ("close_all", "Close All"),
    ]),
]

# Masters the client confirmed they do not use, so they are absent from MENU
# above rather than shown as empty screens (D2, D3 / UX6):
#   Findings     - "We don't use findings at all."   The model and CrudSpec are
#                  retained so nothing is lost if the client asks for it later;
#                  only the navigation entry is gone.
#   Voucher Type - "That's not useful to us."  Never built in the first place.
#                  (Account > Voucher Entry is a transaction screen, not this
#                  master, and stays.)
DROPPED_MASTERS: tuple[str, ...] = ("Findings", "Voucher Type")

# The S.K.U. menu carries exactly the two screens the client asked for next:
# Stone SKU and Product SKU Master (R31). The other two are absent because:
#   Packet No - the legacy menu entry is a single "Stone SKU/Packet No", and no
#               packet concept ever appeared on the shared screen. The separate
#               screen was a v0.1 invention. The model and its spec are kept so
#               it can come straight back if the client explains it (Q26).
#   SKU View  - opened on the call but never explained; a read-only analysis
#               layout with no agreed behaviour to build (see the 8 September
#               session, "opened but not walked through").
DROPPED_SKU_SCREENS: tuple[str, ...] = ("Packet No", "SKU View")

MENU_BY_KEY: dict[str, MenuGroup] = {g.key: g for g in MENU}
# Every item by its key, whichever menu it sits in.
ITEM_BY_KEY: dict[str, MenuItem] = {it.key: it for g in MENU for it in g.items}
GROUP_OF_ITEM: dict[str, MenuGroup] = {it.key: g for g in MENU for it in g.items}

ALL_ITEM_KEYS: list[str] = [item.key for g in MENU for item in g.items]
