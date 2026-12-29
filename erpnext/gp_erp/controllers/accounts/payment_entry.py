import frappe
from frappe import _
from frappe.utils import flt

from erpnext.accounts.doctype.payment_entry.payment_entry import PaymentEntry


class PaymentEntryGP(PaymentEntry):
    def validate_allocated_amount(self):
        super(PaymentEntryGP, self).validate_allocated_amount()

        if flt(self.unallocated_amount) > 0.01:
            if self.payment_type == "Pay":
                frappe.throw(
                    _(
                        "The amount paid is not equal to the total allocated amount. Please check the allocated amount on each invoice is correct."
                    )
                )
            else:
                frappe.throw(
                    _(
                        "The amount received is not equal to the total allocated amount. Please check the allocated amount on each invoice is correct."
                    )
                )

    def add_bank_gl_entries(self, gl_entries):
        start = len(gl_entries)
        super(PaymentEntryGP, self).add_bank_gl_entries(gl_entries)

        # paid from or into a party account instead of a bank: that row needs the party too.
        # v15 refuses a party on a real bank account.
        for entry in gl_entries[start:]:
            account_type = frappe.get_cached_value("Account", entry.account, "account_type")
            if account_type in ("Receivable", "Payable"):
                entry.party_type = self.party_type
                entry.party = self.party

    def finish_delete(self):
        log = frappe.db.get_value(
            "Deleted Document",
            {"deleted_name": self.name, "deleted_doctype": self.doctype},
        )
        if log:
            frappe.db.set_value("Deleted Document", log, "document_date", self.posting_date)
