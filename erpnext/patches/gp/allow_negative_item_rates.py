import frappe


def execute():
	"""v14 had no check on negative rates. Greenphyto deducts deposits on the final
	Purchase Invoice with a negative rate line, which v15 refuses without this setting."""
	frappe.db.set_single_value("Selling Settings", "allow_negative_rates_for_items", 1)
