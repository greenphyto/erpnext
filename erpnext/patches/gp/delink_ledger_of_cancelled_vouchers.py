import frappe

VOUCHERS = ("Purchase Invoice", "Sales Invoice", "Payment Entry", "Journal Entry")


def execute():
	"""Mark the Payment Ledger rows of cancelled vouchers as delinked.

	Some vouchers cancelled in v14 kept their first row active. The v14 payable report added
	the reversal as well, so they came to 0. v15 reads active rows only and shows them as unpaid.
	"""
	ple = frappe.qb.DocType("Payment Ledger Entry")

	for doctype in VOUCHERS:
		voucher = frappe.qb.DocType(doctype)
		rows = (
			frappe.qb.from_(ple)
			.join(voucher)
			.on(voucher.name == ple.voucher_no)
			.select(ple.name)
			.where((ple.voucher_type == doctype) & (ple.delinked == 0) & (voucher.docstatus == 2))
		).run(pluck=True)

		if rows:
			frappe.qb.update(ple).set(ple.delinked, 1).where(ple.name.isin(rows)).run()
