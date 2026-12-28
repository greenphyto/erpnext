import frappe


def execute():
	# the import of the report keeps the value in the database, so existing sites need it set once
	frappe.db.set_value("Report", "General Ledger", "disable_prepared_report", 1)
	frappe.db.set_value("Report", "General Ledger", "prepared_report", 0)
