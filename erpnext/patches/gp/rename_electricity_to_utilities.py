import frappe
from frappe.model.utils.rename_field import rename_field


def execute():
	"""Keep the existing rates and accounts when Rate Card moves from electricity to utilities."""
	for doctype, old, new in (
		("Rate Card", "expense_for_electricity", "expense_for_utilities"),
		("Rate Card Detail", "electricity", "utilities"),
	):
		if frappe.db.has_column(doctype, old):
			rename_field(doctype, old, new)
