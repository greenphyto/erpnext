import frappe
from frappe.utils import cint

from erpnext.gp_erp.doctype.part_number_group.part_number_group import build_description

"""
bench --site test7 execute erpnext.patches.gp.update_part_number_group_description.add_groups_to_settings
"""

COMPANY = "Greenphyto Pte Ltd"
AFTER_MATERIAL_GROUP = "Labels"
GROUP_MATERIAL_GROUP = "Part Number Group"
GROUP_NUMBER_START = 500000
GROUP_NUMBER_END = 599999
SOURCE_FIELDS = ("item_default", "item_name", "packaging_size", "pack_type")


def execute():
	update_descriptions()
	add_groups_to_settings()


def update_descriptions():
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


def ensure_group_material_group():
	if frappe.db.exists("Material Group", GROUP_MATERIAL_GROUP):
		return
	frappe.get_doc(
		{
			"doctype": "Material Group",
			"material_group_name": GROUP_MATERIAL_GROUP,
			"material_type": GROUP_MATERIAL_GROUP,
			"shortform": "PNG",
			"price_control": "MAP",
			"number_start": GROUP_NUMBER_START,
			"number_end": GROUP_NUMBER_END,
		}
	).insert(ignore_permissions=True)


def add_groups_to_settings():
	if not frappe.db.exists("DocType", "Part Number Group") or not frappe.db.exists(
		"Part Number Settings", COMPANY
	):
		return

	groups = frappe.get_all(
		"Part Number Group", fields=["name", "description", "item_name"], order_by="name asc"
	)
	groups = [g for g in groups if cint(g.name)]
	if not groups:
		return

	ensure_group_material_group()

	doc = frappe.get_doc("Part Number Settings", COMPANY)
	existing_codes = {(d.code or "").strip() for d in doc.data_mapping}
	used_numbers = {cint(d.part_number) for d in doc.data_mapping if d.part_number}

	new_rows = []
	for g in sorted(groups, key=lambda x: cint(x.name)):
		if g.name in existing_codes or cint(g.name) in used_numbers:
			continue
		new_rows.append(
			{
				"material_group": GROUP_MATERIAL_GROUP,
				"code": g.name,
				"title": g.description or g.item_name or g.name,
				"part_number": cint(g.name),
				"price": "MAP",
				"company": COMPANY,
			}
		)

	if not new_rows:
		return

	rows = list(doc.data_mapping)
	positions = [i for i, d in enumerate(rows) if d.material_group == AFTER_MATERIAL_GROUP]
	insert_at = positions[-1] + 1 if positions else len(rows)

	for values in new_rows:
		print("Add Part Number Settings row", values["code"], values["title"])
		row = doc.append("data_mapping", values)
		rows.insert(insert_at, row)
		doc.data_mapping.remove(row)
		insert_at += 1

	doc.data_mapping = rows
	for idx, d in enumerate(doc.data_mapping, start=1):
		d.idx = idx

	doc.save(ignore_permissions=True)
	frappe.db.commit()
