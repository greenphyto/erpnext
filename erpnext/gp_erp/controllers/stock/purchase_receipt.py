import frappe
from frappe import _
from frappe.utils import flt

from erpnext.accounts.utils import get_account_currency
from erpnext.stock import get_item_account, get_warehouse_account_map
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import PurchaseReceipt


class PurchaseReceiptGP(PurchaseReceipt):
    def validate(self):
        super().validate()
        try:
            self.link_internal_company()
        except Exception:
            pass
        self.validate_delivery_note_internal_sent()

    def on_submit(self):
        super().on_submit()
        self.update_bom_rate()

    def add_gl_entry(self, gl_entries, account, cost_center, debit, credit, remarks, against_account,
        debit_in_account_currency=None, credit_in_account_currency=None, account_currency=None,
        project=None, voucher_detail_no=None, item=None, posting_date=None):
        # GP: swap warehouse stock account for the item's Part Number Settings account (v14 get_item_account)
        if item and item.get("item_code") and not item.get("is_fixed_asset"):
            new_account = self.get_part_number_stock_account(account, item)
            if new_account != account:
                account = new_account
                account_currency = get_account_currency(account)
            against_account = self.get_part_number_stock_account(against_account, item)

        return super().add_gl_entry(gl_entries, account, cost_center, debit, credit, remarks, against_account,
            debit_in_account_currency=debit_in_account_currency,
            credit_in_account_currency=credit_in_account_currency,
            account_currency=account_currency, project=project,
            voucher_detail_no=voucher_detail_no, item=item, posting_date=posting_date)

    def get_part_number_stock_account(self, account, item):
        if not account:
            return account

        warehouse_account = get_warehouse_account_map(self.company)
        for warehouse in (item.get("warehouse"), item.get("from_warehouse"),
            item.get("rejected_warehouse"), self.get("supplier_warehouse")):
            if warehouse and warehouse_account.get(warehouse, {}).get("account") == account:
                return get_item_account(warehouse_account, warehouse, item.item_code) or account

        return account

    def link_internal_company(self):
        if not self.is_internal_supplier:
            return
        po_number = next((d.purchase_order for d in self.items if d.purchase_order), None)
        if not po_number:
            return
        inter_so_name = frappe.get_value("Purchase Order", po_number, "inter_company_order_reference")
        if not inter_so_name:
            inter_so_name = frappe.db.get_value(
                "Sales Order",
                {"inter_company_order_reference": po_number, "docstatus": 1},
                "name",
            )
            if not inter_so_name:
                return
            frappe.db.set_value("Purchase Order", po_number, "inter_company_order_reference", inter_so_name)
        represents_company = frappe.get_value("Purchase Order", po_number, "represents_company")
        inter_dn_number = frappe.db.sql("""
            SELECT DISTINCT dni.parent
            FROM `tabDelivery Note Item` dni
            JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dn.docstatus = 1 AND dni.against_sales_order = %s
            ORDER BY dn.creation DESC LIMIT 1
        """, (inter_so_name), as_dict=False)
        if not inter_dn_number:
            return
        inter_dn_number = inter_dn_number[0][0]
        if inter_dn_number:
            frappe.db.set_value("Delivery Note", inter_dn_number, "inter_company_reference", self.name)
        self.inter_company_reference = inter_dn_number
        self.represents_company = represents_company

    def validate_delivery_note_internal_sent(self):
        if not self.is_internal_supplier:
            return
        make_strict = frappe.db.get_single_value("Buying Settings", "forbidden_pr_before_dn")
        if not make_strict:
            return
        if not self.inter_company_reference:
            frappe.throw(_("Cannot create Purchase Receipt before Delivery Note is sent. <br>Please contact {} for more information.".format(self.supplier)))

    def update_bom_rate(self):
        if not frappe.db.get_single_value("Manufacturing Settings", "update_bom_rate_as_pr_price"):
            return
        item_list = []
        for d in self.get("items"):
            key = d.item_code
            if key not in item_list:
                item_list.append(key)
        _update_BOM_rate(item_list)


def _update_BOM_rate(item_list):
    bom_list = frappe.db.sql("""
        SELECT i.item_code, b.name, i.uom, i.qty, i.rate
        FROM `tabBOM Item` i
        LEFT JOIN `tabBOM` b ON b.name = i.parent
        WHERE b.is_active = 1 AND b.is_default = 1
            AND b.docstatus = 1
            AND i.item_code IN %(item_list)s
        GROUP BY b.name
    """, {"item_list": item_list}, as_dict=1, debug=0)
    for b in bom_list:
        bom = frappe.get_doc("BOM", b.name)
        bom.rm_cost_as_per = "Last Purchase Rate"
        bom.update_cost(update_parent=True, from_child_bom=False, update_hour_rate=False, save=True)
        bom.save()
