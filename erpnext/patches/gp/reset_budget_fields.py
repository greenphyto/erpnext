import frappe


# bench --site test6 execute erpnext.patches.gp.reset_budget_fields.execute
def execute():
	frappe.db.delete("Property Setter", {"doc_type": "Budget", "field_name": "naming_series"})
	frappe.reload_doctype("Budget", force=True)
