import frappe

from erpnext.gp_erp.doctype.part_number_group.part_number_group import build_description

"""
bench --site erp-prod execute erpnext.patches.gp.update_part_number_group_description.execute
"""

SOURCE_FIELDS = ("item_default", "item_name", "packaging_size", "pack_type")


def execute():
	if not frappe.db.exists("DocType", "Part Number Group"):
		return

	frappe.reload_doc("gp_erp", "doctype", "part_number_group")

	meta = frappe.get_meta("Part Number Group")
	if not meta.has_field("description"):
		return

	fields = [f for f in SOURCE_FIELDS if meta.has_field(f)]
	groups = frappe.get_all("Part Number Group", fields=["name", "description", *fields])

	for group in groups:
		item_default = group.get("item_default")
		item_name = group.get("item_name")

		if meta.has_field("item_name") and not item_name and item_default:
			item_name = frappe.db.get_value("Item", item_default, "item_name") or item_default

		description = build_description(item_default, group.get("packaging_size"), group.get("pack_type"))

		values = {}
		if meta.has_field("item_name") and (group.get("item_name") or "") != (item_name or ""):
			values["item_name"] = item_name
		if (group.description or "") != description:
			values["description"] = description

		if values:
			print("Update Part Number Group", group.name, values)
			frappe.db.set_value("Part Number Group", group.name, values, update_modified=False)

	frappe.db.commit()
