import frappe

"""
bench --site test7 execute erpnext.patches.gp.update_packaging_list_description.execute
"""


def execute():
	if not frappe.db.exists("DocType", "Part Number Group"):
		return

	frappe.reload_doc("selling", "doctype", "packaging_list_available")

	# rows without a part number group keep their current value, same as fetch_from
	frappe.db.sql(
		"""
		UPDATE `tabPackaging List Available` pla
		INNER JOIN `tabPart Number Group` png ON png.name = pla.part_number_group
		SET pla.package_description = png.description
		"""
	)
