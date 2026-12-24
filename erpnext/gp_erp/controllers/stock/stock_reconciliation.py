import frappe
from frappe import _
from frappe.utils import cint

from erpnext.stock.doctype.stock_reconciliation.stock_reconciliation import StockReconciliation
from erpnext.gp_erp.controllers.stock.stock_controller import StockControllerGP


class StockReconciliationGP(StockReconciliation, StockControllerGP):
    def before_save(self):
        if self.purpose == "Opening Stock":
            for d in self.items:
                if not d.batch_no:
                    exists = frappe.get_value("Batch", {"item": d.item_code})
                    if exists:
                        d.batch_no = exists
                    else:
                        doc = frappe.new_doc("Batch")
                        doc.item = d.item_code
                        doc.insert(ignore_permissions=1)
                        d.batch_no = doc.name
        else:
            for d in self.items:
                if not d.batch_no:
                    frappe.throw(_("Row {0}, Batch No must be set.").format(d.idx))

    def on_submit(self):
        super(StockReconciliationGP, self).on_submit()
        self.update_work_order_revised_qty()

    def on_cancel(self):
        self.ignore_linked_doctypes = ("GL Entry", "Stock Ledger Entry", "Repost Item Valuation")
        self.make_sle_on_cancel()
        self.make_gl_entries_on_cancel()
        self.repost_future_sle_and_gle()
        if self.purpose == "Opening Stock":
            self.delete_auto_created_batches()
        self.reset_foms_sync()

    def update_work_order_revised_qty(self):
        if self.purpose != "Stock Reconciliation":
            return
        for d in self.get("items"):
            work_order = d.batch_no and get_work_order_of_batch(d.item_code, d.batch_no)
            if work_order:
                frappe.db.set_value("Work Order", work_order, "revised_qty", d.qty)

    def reset_foms_sync(self):
        old_doc = self.get_doc_before_save()
        if old_doc and old_doc.docstatus == 1 and self.docstatus == 2:
            for d in self.get("items"):
                d.db_set("foms_sync", 0)


def get_work_order_of_batch(item_code, batch_no):
    """Work Order that produced the batch. A Work Order that only used the batch as a
    material does not count, its produced quantity is not revised."""
    entry = frappe.qb.DocType("Stock Entry")
    row = frappe.qb.DocType("Stock Entry Detail")
    work_order = frappe.qb.DocType("Work Order")
    bundle = frappe.qb.DocType("Serial and Batch Entry")

    # since v15 the batch can live in the bundle instead of the row
    in_bundle = frappe.qb.from_(bundle).select(bundle.parent).where(bundle.batch_no == batch_no)

    result = (
        frappe.qb.from_(row)
        .inner_join(entry)
        .on(entry.name == row.parent)
        .inner_join(work_order)
        .on(work_order.name == entry.work_order)
        .select(work_order.name)
        .where(
            (entry.docstatus == 1)
            & (entry.purpose == "Manufacture")
            & (row.is_finished_item == 1)
            & (row.item_code == item_code)
            & (work_order.production_item == item_code)
            & ((row.batch_no == batch_no) | row.serial_and_batch_bundle.isin(in_bundle))
        )
        .limit(1)
    ).run()
    return result[0][0] if result else None
