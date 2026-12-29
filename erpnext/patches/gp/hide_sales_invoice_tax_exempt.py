import frappe


def execute():
	name = "Sales Invoice-exempt_from_sales_tax"
	if not frappe.db.exists("Custom Field", name):
		return

	frappe.db.set_value("Custom Field", name, "hidden", 1)
	frappe.clear_cache(doctype="Sales Invoice")
