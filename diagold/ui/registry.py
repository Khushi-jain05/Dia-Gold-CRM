"""Maps a menu key to the widget that should open for it."""
from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QWidget

from diagold.menu import GROUP_OF_ITEM, ITEM_BY_KEY, MENU_BY_KEY
from diagold.services.auth import CurrentUser
from diagold.ui.crud import CrudWidget
from diagold.ui import inventory as inventory_ui
from diagold.ui import sales as sales_ui
from diagold.ui import accounts as accounts_ui
from diagold.ui.manufacturing import ItemSearchWidget, MfgTransferWidget, ProcessVoucherWidget
from diagold.ui.permissions import PermissionMatrixWidget
from diagold.ui.placeholder import PlaceholderWidget
from diagold.ui.production import (
    JobBagWidget,
    JobHistoryWidget,
    JobCardWidget,
    JobMappingWidget,
    OpeningStockWidget,
    OptionsWidget,
    PrintingOptionsWidget,
    StoneReturnWidget,
)
from diagold.ui.reports import SECTIONS, ReportWidget, build_specs
from diagold.ui.specs import SPECS

# Menu keys that get a real screen but not via a plain CrudSpec.
_CUSTOM: dict[str, Callable[[CurrentUser], QWidget]] = {
    "master.user_right": lambda user: PermissionMatrixWidget(user),
    # The legacy Quotation screen (19 Nov video), not the list + form.
    "quotation.quotation": lambda user: __import__(
        "diagold.ui.quotation", fromlist=["QuotationWidget"]).QuotationWidget(user),
    "production_planning.job_card": lambda user: JobCardWidget(user),
    "production_planning.job_mapping": lambda user: JobMappingWidget(user),
    "production_planning.job_card_bag": lambda user: JobBagWidget(user),
    "production_planning.job_history": lambda user: JobHistoryWidget(user),
    "production_planning.printing_options": lambda user: PrintingOptionsWidget(user),
    "production_planning.inv_return": lambda user: StoneReturnWidget(user),
    "production_planning.opening_stone": lambda user: OpeningStockWidget(user),
    "production_planning.day_book":
        lambda user: ReportWidget(build_specs()["order_day_book"], user),
    # Order menu (12 Oct video)
    "order.order_list": lambda user: ReportWidget(build_specs()["order_list"], user),
    "order.ship_tracking": lambda user: ReportWidget(build_specs()["order_tracking"], user),
    "tools.option": lambda user: OptionsWidget(user),
    "reports.business_dashboard": lambda user: __import__(
        "diagold.ui.business_dashboard",
        fromlist=["BusinessDashboardWidget"]).BusinessDashboardWidget(user),
    "reports.sales_dashboard": lambda user: __import__(
        "diagold.ui.sales_reports", fromlist=["SalesDashboardWidget"]).SalesDashboardWidget(user),
    # Admin (5 Oct T-11)
    "tools.advance_options": lambda user: __import__(
        "diagold.ui.admin", fromlist=["AdvanceOptionsWidget"]).AdvanceOptionsWidget(user),
    "tools.backup": lambda user: __import__(
        "diagold.ui.admin", fromlist=["BackupWidget"]).BackupWidget(user),
    "tools.audit_log": lambda user: ReportWidget(__import__(
        "diagold.ui.admin", fromlist=["audit_spec"]).audit_spec(), user),
    "tools.login_requests": lambda user: __import__(
        "diagold.ui.admin", fromlist=["LoginRequestsWidget"]).LoginRequestsWidget(user),
    "tools.negative_alerts": lambda user: ReportWidget(__import__(
        "diagold.ui.admin", fromlist=["negative_alerts_spec"]).negative_alerts_spec(), user),
    "quotation.day_book": lambda user: ReportWidget(__import__(
        "diagold.ui.quotation", fromlist=["day_book_spec"]).day_book_spec(), user),
    "mrp.mrp": lambda user: ReportWidget(build_specs()["mrp_stone"], user),
    "tools.software_update": lambda user: __import__(
        "diagold.ui.updater", fromlist=["SoftwareUpdateWidget"]).SoftwareUpdateWidget(user),
    "tools.o2d_sheet": lambda user: __import__(
        "diagold.ui.o2d", fromlist=["O2DSheetWidget"]).O2DSheetWidget(user),
    "tools.whatsapp_log": lambda user: ReportWidget(__import__(
        "diagold.ui.mis_reports", fromlist=["whatsapp_log_spec"]).whatsapp_log_spec(), user),
    # Stock tools (5 Oct T-09)
    "tools.stock_reconciliation": lambda user: __import__(
        "diagold.ui.stock_tools", fromlist=["StockReconWidget"]).StockReconWidget(user),
    "tools.barcode_catalog": lambda user: __import__(
        "diagold.ui.stock_tools", fromlist=["BarcodeCatalogWidget"]).BarcodeCatalogWidget(user),
    "tools.stock_view": lambda user: __import__(
        "diagold.ui.stock_tools", fromlist=["StockViewWidget"]).StockViewWidget(user),
    # Client price charts (5 Oct T-05)
    "tools.client_labour_price": lambda user: __import__(
        "diagold.ui.price_charts", fromlist=["PriceChartWidget"]).PriceChartWidget("labour", user),
    "tools.client_stone_price": lambda user: __import__(
        "diagold.ui.price_charts", fromlist=["PriceChartWidget"]).PriceChartWidget("stone", user),
    "tools.client_setting_price": lambda user: __import__(
        "diagold.ui.price_charts", fromlist=["PriceChartWidget"]).PriceChartWidget("setting", user),
    "manufacturing.mfg_transfer": lambda user: MfgTransferWidget(user),
    "manufacturing.job_costing": lambda user: __import__(
        "diagold.ui.job_costing", fromlist=["job_costing_screen"]).job_costing_screen(user),
    "manufacturing.item_search": lambda user: ItemSearchWidget(user),
    "manufacturing.issue": lambda user: ProcessVoucherWidget("issue", user),
    "manufacturing.received": lambda user: ProcessVoucherWidget("receive", user),
    "manufacturing.issue_day_book":
        lambda user: ReportWidget(build_specs()["issue_day_book"], user),
    "manufacturing.received_day_book":
        lambda user: ReportWidget(build_specs()["received_day_book"], user),
    "manufacturing.pending_mfg_transfer":
        lambda user: ReportWidget(build_specs()["pending_mfg_transfer"], user),
    "manufacturing.mfg_transfer_day_book":
        lambda user: ReportWidget(build_specs()["mfg_transfer_day_book"], user),
    "sale.metal": lambda user: sales_ui._inv("metal_sale", user),
    # Accounts (5 Oct T-01 / T-02 / T-04)
    "account.groups": lambda user: CrudWidget(accounts_ui.group_spec(),
                                              rights=getattr(user, "rights", None)),
    "account.day_book": lambda user: ReportWidget(accounts_ui.specs()["acc_day_book"], user),
    "account.ledger": lambda user: ReportWidget(accounts_ui.specs()["party_ledger"], user),
    "account.trial_balance": lambda user: ReportWidget(accounts_ui.specs()["trial_balance"],
                                                       user),
    "inventory.stock_transfer": lambda user: __import__(
        "diagold.ui.stock_transfer", fromlist=["StockTransferWidget"]).StockTransferWidget(user),
    # Purchase (2 Oct §4.5, T-07): Metal / Stones are the Inventory purchase
    # vouchers; Ready Items and Ready Item Return bring barcoded pieces in / out.
    "purchase.metal": lambda user: sales_ui._inv("metal_purchase", user),
    "purchase.stones": lambda user: sales_ui._inv("stone_purchase", user),
    "purchase.ready_items": sales_ui._ready("rp_purchase"),
    "purchase.ready_item_return": sales_ui._ready("rp_return"),
    "manufacturing.worker_statement":
        lambda user: ReportWidget(build_specs()["worker_metal_ledger"], user),
}

# Reports open from the top menu, one report per tab, the way Inventory ▸
# Metal ▸ … does - there is no list down the side any more. Each report has
# the screen key "report.<spec key>"; a menu item listed here opens a submenu
# of report sections (a section with no title puts its reports straight in).
REPORT_PREFIX = "report."
_SECTIONS = dict(SECTIONS)
REPORT_MENUS: dict[str, list[tuple[str | None, tuple[str, ...]]]] = {
    "reports.all_reports": list(SECTIONS),
    "reports.mis_reports": [(None, _SECTIONS["M.I.S. Reports"])],
    # Day Book ▸ and Reports ▸ as two menus, the legacy way (12 Oct video).
    "production_planning.pp_day_book": [(None, _SECTIONS["Day Books"])],
    "production_planning.reports": [(t, _SECTIONS[t]) for t in (
        "Outstanding", "Analysis", "Other")],
    # Order ▸ Status ▸ - orders by how far their jobs are.
    "order.status": [(None, ("order_status_pending", "order_status_in_production",
                             "order_status_ready", "order_status_cancelled"))],
    "manufacturing.reports": [(t, _SECTIONS[t]) for t in ("Manufacturing", "Registers",
                                                         "Karigar")],
    "inventory.reports": [(t, _SECTIONS[t]) for t in ("Inventory", "Registers", "Karigar")],
    "sale.reports": [(None, _SECTIONS["Sale"] + _SECTIONS["Sales Analysis"] + (
        "ready_stock", "ready_closing_stock", "sku_status", "client_metal_os",
        "account_ledger"))],
    "purchase.reports": [(None, ("rp_register", "inv_metal_day_book", "inv_stone_day_book",
                                 "account_ledger"))],
    "inventory.metal._reports": [(None, (
        "raw_material_flow", "metal_analysis", "metal_summary", "worker_metal_balance", "worker_fine_by_head",
        "inv_metal_day_book", "worker_metal_ledger"))],
    "inventory.stone._reports": [(None, (
        "raw_material_flow", "stone_analysis", "stone_ledger", "job_card_analysis_stone", "inv_stone_day_book", "inv_rtn_os_stone",
        "worker_stone_ledger", "worker_stone_balance", "location_stone_balance",
        "stone_summary", "polki_avg_weight"))],
}


def report_key(spec_key: str) -> str:
    return REPORT_PREFIX + spec_key


def report_title(spec_key: str) -> str:
    return build_specs()[spec_key].title

# Screens reached from a button rather than the workbook's menu - the legacy
# "Item Search" link sits at the top right of every screen.
EXTRA_SCREENS: dict[str, str] = {**{report_key(k): report_title(k)
                                     for _t, keys in SECTIONS for k in keys},
                                  "manufacturing.item_search": "Item Search",
                                  "manufacturing.worker_statement": "Worker Metal Ledger",
                                  **{report_key(f"order_status_{k}"): v for k, v in (
                                      ("pending", "Pending"),
                                      ("in_production", "In Production"),
                                      ("ready", "Ready"), ("cancelled", "Cancelled"))},
                                  **inventory_ui.sub_labels(), **sales_ui.sub_labels(),
                                  **accounts_ui.sub_labels()}
# Menu items that open a submenu rather than a screen (Inventory ▸ Metal ▸ …,
# Sale ▸ Ready Stock ▸ …).
SUBMENUS = {parent: [(inventory_ui.sub_key(parent, k), label) for k, label in items]
            for parent, items in inventory_ui.SUBMENUS.items()}
SUBMENUS.update({parent: [(sales_ui.sub_key(parent, k), label) for k, label in items]
                 for parent, items in sales_ui.SUBMENUS.items()})
SUBMENUS.update({parent: [(accounts_ui.sub_key(parent, k), label) for k, label in items]
                 for parent, items in accounts_ui.SUBMENUS.items()})


def _group_label(menu_key: str) -> str:
    group = GROUP_OF_ITEM.get(menu_key) or MENU_BY_KEY.get(menu_key.split(".", 1)[0])
    return group.label if group else menu_key

def _item_label(menu_key: str) -> str:
    if menu_key in EXTRA_SCREENS:
        return EXTRA_SCREENS[menu_key]
    item = ITEM_BY_KEY.get(menu_key)
    return item.label if item else menu_key


def build_widget(menu_key: str, user: CurrentUser) -> QWidget:
    if menu_key.startswith(REPORT_PREFIX):
        return ReportWidget(build_specs()[menu_key[len(REPORT_PREFIX):]], user)
    if menu_key in REPORT_MENUS:
        # Opened by key rather than from the menu: the first report of it.
        return ReportWidget(build_specs()[REPORT_MENUS[menu_key][0][1][0]], user)
    if menu_key in _CUSTOM:
        return _CUSTOM[menu_key](user)
    if menu_key.rsplit(".", 1)[0] in sales_ui.SUBMENUS:
        return sales_ui.build_screen(menu_key, user)
    if menu_key.rsplit(".", 1)[0] in accounts_ui.SUBMENUS:
        return accounts_ui.build_screen(menu_key, user)
    if menu_key.rsplit(".", 1)[0] in SUBMENUS:
        return inventory_ui.build_screen(menu_key, user)

    spec = SPECS.get(menu_key)
    if spec is not None:
        return CrudWidget(
            spec,
            can_edit=user.can_edit(menu_key),
            rights=user.rights,
        )

    return PlaceholderWidget(_item_label(menu_key), _group_label(menu_key))


def has_real_screen(menu_key: str) -> bool:
    if menu_key.startswith(REPORT_PREFIX) or menu_key in REPORT_MENUS:
        return True
    if menu_key.rsplit(".", 1)[0] in sales_ui.SUBMENUS:
        return sales_ui.has_screen(menu_key)
    if menu_key.rsplit(".", 1)[0] in accounts_ui.SUBMENUS:
        return accounts_ui.has_screen(menu_key)
    if menu_key.rsplit(".", 1)[0] in SUBMENUS:
        return menu_key.rsplit(".", 1)[1] not in inventory_ui.PENDING_EXPLANATION
    return menu_key in _CUSTOM or menu_key in SPECS or menu_key in SUBMENUS
