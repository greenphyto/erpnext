import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, get_datetime, get_time

import erpnext
from erpnext.stock.doctype.delivery_note.delivery_note import DeliveryNote
from erpnext.gp_erp.controllers.stock.batch import set_batch_nos
from erpnext.stock.get_item_details import get_item_price
from erpnext.gp_erp.controllers.stock.stock_controller import StockControllerGP


class DeliveryNoteGP(DeliveryNote, StockControllerGP):
    def __init__(self, *args, **kwargs):
        super(DeliveryNoteGP, self).__init__(*args, **kwargs)
        if not cint(self.is_return):
            field_args = {
                "source_dt": "Delivery Note Item",
                "target_dt": "Sales Order Item",
                "join_field": "so_detail",
                "target_field": "delivered_qty",
                "target_parent_dt": "Sales Order",
                "target_parent_field": "per_delivered",
                "target_ref_field": "qty",
                "source_field": "qty",
                "percent_join_field": "against_sales_order",
                "status_field": "delivery_status",
                "keyword": "Delivered",
                "second_source_dt": "Sales Invoice Item",
                "second_source_field": "qty",
                "second_join_field": "so_detail",
                "overflow_type": "delivery",
                "second_source_extra_cond": """ and exists(select name from `tabSales Invoice`
                    where name=`tabSales Invoice Item`.parent and update_stock = 1)""",
                "extra_cond": " and qty > 0",
            }
            self.status_updater = [field_args]
            self.status_updater.extend(
                [
                    {
                        "source_dt": "Delivery Note Item",
                        "target_dt": "Sales Invoice Item",
                        "join_field": "si_detail",
                        "target_field": "billed_qty",
                        "target_parent_dt": "Sales Invoice",
                        "target_parent_field": "per_billed",
                        "target_ref_field": "stock_qty",
                        "source_field": "stock_qty",
                        "percent_join_field": "against_sales_invoice",
                        "overflow_type": "delivery",
                        "no_allowance": 1,
                    },
                ]
            )

    def before_insert(self):
        parent_before_insert = getattr(super(DeliveryNoteGP, self), "before_insert", None)
        if callable(parent_before_insert):
            parent_before_insert()
        if self.is_return:
            self.naming_series = "DO-RET-.YYYY.-.###"
            return
        # naming_series must be decided here, before set_new_name() runs
        # right after before_insert, otherwise flipping it in
        # before_validate (which runs later) is too late to affect naming.
        self.detect_lazada_order()
        if self.get("is_lazada_order"):
            self.naming_series = "LAZ-.YYYY.-.#####"

    def before_validate(self):
        parent_before_validate = getattr(super(DeliveryNoteGP, self), "before_validate", None)
        if callable(parent_before_validate):
            parent_before_validate()
        self.detect_lazada_order()
        if self.get("is_lazada_order"):
            lazada_customer = frappe.db.get_single_value("Lazada Settings", "lazada_customer")
            self.customer = lazada_customer
            warehouse = frappe.db.get_single_value("Lazada Settings", "default_warehouse")
            if warehouse:
                self.set_target_warehouse = warehouse
                for item in self.items:
                    item.warehouse = self.set_warehouse
                    item.target_warehouse = warehouse

    def detect_lazada_order(self):
        """Force is_lazada_order on whenever the customer matches the
        configured Lazada customer, in case the user forgot to tick it."""
        lazada_customer = frappe.db.get_single_value("Lazada Settings", "lazada_customer")
        if lazada_customer and self.customer == lazada_customer:
            self.is_lazada_order = 1

    def is_internal_transfer(self):
        if self.get("is_lazada_order"):
            return any(item.get("target_warehouse") for item in self.get("items"))

        return super(DeliveryNoteGP, self).is_internal_transfer()

    def apply_lazada_item_prices(self):
        lazada_customer = frappe.db.get_single_value("Lazada Settings", "lazada_customer")
        if (
            not frappe.db.get_single_value("Lazada Settings", "keep_item_price")
            or self.customer != lazada_customer
        ):
            return
        for item in self.items:
            prices = get_item_price(
                {
                    "item_code": item.item_code,
                    "price_list": "Standard Selling",
                    "customer": self.customer,
                    "uom": item.uom,
                    "transaction_date": self.posting_date,
                    "batch_no": item.batch_no,
                },
                item.item_code,
            )
            if prices:
                item.price_list_rate = item.rate = prices[0][1]
                item.discount_percentage = item.discount_amount = item.margin_rate_or_amount = 0
                item.amount = item.qty * item.rate

    def validate(self):
        self.validate_non_stock()
        super(DeliveryNoteGP, self).validate()
        self.apply_lazada_item_prices()
        self.update_reff_order()
        self.validate_donation()
        self.validate_replacement()
        self.add_item_batch_foms_id()
        self.validate_pledge()
        if not self.is_return:
            set_batch_nos(self, "warehouse", throw=True)
            set_batch_nos(self, "warehouse", throw=True, child_table="packed_items")
        try:
            self.link_internal_company()
        except Exception:
            pass

    def validate_target_warehouse(self):
        """Same as SellingController.validate_target_warehouse but without
        the "will be treated as material transfer" msgprint for non
        internal customers, which is noisy and not useful for us."""
        items = self.get("items") + (self.get("packed_items") or [])

        for d in items:
            if d.get("target_warehouse") and d.get("warehouse") == d.get("target_warehouse"):
                warehouse = frappe.bold(d.get("target_warehouse"))
                frappe.throw(
                    _(
                        "Row {0}: Delivery Warehouse ({1}) and Customer Warehouse ({2}) can not be same"
                    ).format(d.idx, warehouse, warehouse)
                )

    def validate_packed_qty(self):
        """Validate that if packed qty exists, it should be equal to qty"""

        has_packing_slip = self.name and frappe.db.exists(
            "Packing Slip", {"docstatus": 1, "delivery_note": self.name}
        )
        items_to_check = self.items
        if has_packing_slip:
            product_bundle_list = self.get_product_bundle_list()
            items_to_check = [
                i for i in (self.items + self.packed_items) if i.item_code not in product_bundle_list
            ]

        for item in items_to_check:
            if flt(item.packed_qty) and flt(item.packed_qty) != flt(item.qty):
                frappe.throw(
                    _("Row {0}: Packed Qty must be equal to {1} Qty.").format(
                        item.idx, frappe.bold(item.doctype)
                    ),
                    frappe.ValidationError,
                )

    def on_submit(self):
        super(DeliveryNoteGP, self).on_submit()
        self.clear_foms_id()
        try:
            self.set_other_reff()
        except Exception:
            pass

    def validate_non_stock(self):
        if not self.non_stock_item:
            return
        for d in self.get("items"):
            d.warehouse = ""
        self.set_warehouse = ""

    def validate_pledge(self):
        if self.customer == "Donor":
            self.is_pledge = 1
            if not self.contact_display:
                self.contact_display = self.donor_name

    def validate_donation(self):
        if self.is_donation and not self.organization_name:
            frappe.throw("Organization name must be set for Donation.")
        if self.is_pledge and not self.donor_name:
            frappe.throw("Donor name must be set for pledge purpose.")

        account = None
        if self.is_donation:
            account = frappe.get_value("Company", self.company, "donation_account")
        elif self.is_giveaway:
            account = frappe.get_value("Company", self.company, "giveaway_account")
        elif self.is_replacement:
            account = frappe.get_value("Company", self.company, "sales_replacement_account")
        elif self.is_production:
            account = frappe.get_value("Company", self.company, "production_delivery_account")
        elif self.is_marketing:
            account = frappe.get_value("Company", self.company, "marketing_delivery_account")
        elif self.is_pledge:
            account = frappe.get_value("Company", self.company, "donor_delivery_account")

        if account:
            for d in self.items:
                d.expense_account = account

        # R&D items are always expensed to the R&D account
        rnd_account = None
        for d in self.items:
            if d.get("rnd_item"):
                if rnd_account is None:
                    rnd_account = frappe.get_value(
                        "Company", self.company, "account_for_rnd_item_scrap"
                    )
                if rnd_account:
                    d.expense_account = rnd_account

    def validate_replacement(self):
        if not cint(self.is_replacement):
            return
        if not self.replacement_reason:
            frappe.throw(_("Please provide a reason for the replacement quantity."))

    def add_item_batch_foms_id(self):
        for d in self.get("items"):
            if not d.batch_no:
                continue
            d.foms_lot_name, d.foms_work_order = self._get_foms_lot(d.batch_no) or ("", "")

    def _get_foms_lot(self, batch):
        temp = frappe.db.sql(
            """
            SELECT w.foms_lot_name, w.foms_work_order
            FROM `tabStock Ledger Entry` s
            LEFT JOIN `tabStock Entry` se ON se.name = s.voucher_no
            LEFT JOIN `tabWork Order` w ON w.name = se.work_order
            WHERE s.batch_no = %s AND s.is_cancelled = 0 AND se.purpose = 'Manufacture'
        """,
            batch,
            as_dict=1,
        )
        if temp:
            return temp[0].foms_lot_name, temp[0].foms_work_order
        else:
            lot_id = frappe.db.get_value("Batch", batch, "foms_lot_id")
            return lot_id, ""

    def update_reff_order(self):
        so_list = []
        si_list = []
        for d in self.get("items"):
            if d.against_sales_order:
                so_list.append(d.against_sales_order)
            if d.against_sales_invoice:
                si_list.append(d.against_sales_invoice)
        self.sales_order_no = ", ".join(list(set(so_list)))
        self.sales_invoice_no = ", ".join(list(set(si_list)))
        self.get_sales_order_delivery_date()

    def get_sales_order_delivery_date(self):
        delivery_date = []
        for d in self.get("items"):
            if d.against_sales_order:
                deliv_date = frappe.get_value(
                    "Sales Order", d.against_sales_order, "delivery_date"
                )
                if deliv_date:
                    delivery_date.append(deliv_date)
        if not self.delivery_date and delivery_date:
            self.delivery_date = min(delivery_date)

    def link_internal_company(self):
        if not self.is_internal_customer:
            return

        so_number = next(
            (d.against_sales_order for d in self.items if d.against_sales_order), None
        )
        if not so_number:
            return

        inter_po_name = frappe.get_value(
            "Sales Order", so_number, "inter_company_order_reference"
        )
        if not inter_po_name:
            inter_po_name = frappe.db.get_value(
                "Sales Order",
                {"inter_company_order_reference": so_number, "docstatus": 1},
                "name",
            )
            if not inter_po_name:
                return
            frappe.db.set_value(
                "Sales Order",
                so_number,
                "inter_company_order_reference",
                inter_po_name,
            )

        represents_company = frappe.get_value(
            "Sales Order", so_number, "represents_company"
        )
        inter_pr_number = frappe.db.sql(
            """
            SELECT DISTINCT dni.parent
            FROM `tabDelivery Note Item` dni
            JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dn.docstatus = 1 AND dni.against_sales_order = %s
            ORDER BY dn.creation DESC LIMIT 1
        """,
            inter_po_name,
            as_dict=False,
        )

        if not inter_pr_number:
            return

        inter_pr_number = inter_pr_number[0][0]
        if inter_pr_number:
            frappe.db.set_value(
                "Purchase Receipt",
                inter_pr_number,
                "inter_company_reference",
                self.name,
            )
        self.inter_company_reference = inter_pr_number
        self.represents_company = represents_company

    def clear_foms_id(self):
        if self.foms_id:
            self.foms_id = None

    def set_other_reff(self):
        invoice = False
        for d in self.get("items"):
            if d.get("si_detail"):
                so_detail, so_name = frappe.get_value(
                    "Sales Invoice Item",
                    {"name": d.si_detail, "docstatus": 1},
                    ["so_detail", "sales_order"],
                ) or (None, None)
                if so_detail:
                    d.so_detail = so_detail
                    d.against_sales_order = so_name
                    frappe.db.set_value(
                        "Sales Invoice",
                        d.against_sales_invoice,
                        "delivery_note",
                        self.name,
                    )
            elif d.get("so_detail"):
                si_detail, si_name = frappe.get_value(
                    "Sales Invoice Item",
                    {"so_detail": d.so_detail, "docstatus": 1},
                    ["name", "parent"],
                ) or (None, None)
                if si_detail:
                    frappe.db.set_value(
                        "Sales Invoice Item", si_detail, "dn_detail", d.name
                    )
                    frappe.db.set_value(
                        "Sales Invoice Item",
                        si_detail,
                        "delivery_note",
                        d.parent,
                    )
                    frappe.db.set_value(
                        "Sales Invoice", si_name, "delivery_note", self.name
                    )
                    d.si_detail = si_detail
                    d.against_sales_invoice = si_name
                    invoice = True

        if invoice:
            self.per_billed = 100

    def close_request_form(self):
        for d in self.get("items"):
            batch = d.batch_no
            if not batch:
                continue
            reff_no = frappe.db.sql(
                """
                SELECT name, voucher_no, SUM(actual_qty) AS qty, actual_qty as total_qty
                FROM `tabStock Ledger Entry`
                WHERE batch_no = %s AND is_cancelled = 0
            """,
                batch,
                as_dict=1,
            )
            if reff_no:
                for reff in reff_no:
                    work_order = frappe.db.get_value(
                        "Stock Entry", reff.voucher_no, "work_order"
                    )
                    if not work_order:
                        continue
                    reff_so, reff_req = frappe.db.get_value(
                        "Work Order", work_order, ["sales_order_no", "request_no"]
                    ) or ("", "")
                    if reff_req:
                        for no in reff_req.strip().split(","):
                            percent = (reff.total_qty - reff.qty) / reff.total_qty * 100
                            doc = frappe.get_doc("Request", no)
                            for row in doc.get("items"):
                                if row.item_code == d.item_code:
                                    row.db_set("delivery_percent", percent)
                            doc.set_delivery_percent(db_update=True)


@frappe.whitelist()
def make_sales_invoice(source_name, target_doc=None, args=None):
    """Wraps the standard mapper to restore "Group same item and UOM"
    (group_same_item_uom), which merges Sales Invoice Item rows that
    share item_code/uom/conversion_factor/rate/batch_no when items are
    pulled in from multiple Delivery Notes. Registered via
    override_whitelisted_methods in hooks.py.
    """
    from erpnext.stock.doctype.delivery_note.delivery_note import (
        make_sales_invoice as _std_make_sales_invoice,
    )

    parsed_args = args
    if isinstance(parsed_args, str):
        parsed_args = frappe.parse_json(parsed_args)
    parsed_args = frappe._dict(parsed_args or {})

    doc = _std_make_sales_invoice(source_name, target_doc, args)

    if parsed_args.get("group_same_item_uom") in (None, "", 0, "0", False):
        return doc

    grouped_items = {}
    refs_by_key = {}
    for item in doc.items:
        key = (item.item_code, item.uom, item.conversion_factor, flt(item.rate, 4), item.batch_no)
        refs_by_key.setdefault(key, []).append(item.dn_detail)
        if key not in grouped_items:
            grouped_items[key] = item
            continue
        grouped_item = grouped_items[key]
        grouped_item.qty = flt(grouped_item.qty) + flt(item.qty)

    doc.items = list(grouped_items.values())
    for idx, item in enumerate(doc.items, 1):
        item.idx = idx
        item.stock_qty = flt(item.qty) * flt(item.conversion_factor or 1)
        item.amount = flt(item.qty) * flt(item.rate or 0)

        key = (item.item_code, item.uom, item.conversion_factor, flt(item.rate, 4), item.batch_no)
        if len(refs_by_key.get(key, [])) > 1:
            item.sales_order = None
            item.so_detail = None
            item.delivery_note = None
            item.dn_detail = None

    doc.run_method("calculate_taxes_and_totals")
    return doc


@frappe.whitelist()
def load_returned_data(filters):
    if isinstance(filters, str):
        filters = frappe.parse_json(filters)
    cond = ""
    if filters.get("customer"):
        cond += " AND so.customer = %(customer)s "
    if filters.get("item_code"):
        cond += " AND soi.item_code = %(item_code)s "
    return frappe.db.sql(
        """
        SELECT soi.name, so.name as so_number, so.customer, soi.item_code,
               soi.qty, soi.returned_qty, soi.replacement_qty as repl_qty,
               soi.returned_qty - soi.replacement_qty as repl_approx_qty
        FROM `tabSales Order Item` soi
        LEFT JOIN `tabSales Order` so ON so.name = soi.parent
        WHERE so.docstatus = 1 AND soi.returned_qty > 0 {cond}
    """.format(cond=cond),
        filters,
        as_dict=1,
    )
