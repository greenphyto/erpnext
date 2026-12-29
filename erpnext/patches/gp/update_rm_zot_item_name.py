import frappe

"""
bench --site erp-prod execute erpnext.patches.gp.update_rm_zot_item_name.execute

Restore the RM-ZOT item names given by the user. Part Number Settings of the parent
company overwrites Item.item_name with its row title on every save, so the title has
to be updated too.
"""

COMPANY = "Greenphyto Pte Ltd"

ITEM_NAMES = {
	"RM-ZOT-04": "Film Pillow Blank (Vegetable Packaging)-Kom",
	"RM-ZOT-06": "Standing Pouch Blank",
	"RM-ZOT-13": "Clear box 2-Open Box (190 x 156 x 56 mm) (Rocco Rocket)",
	"RM-ZOT-16": "Clear Box 1-Open Box (190 x 155 x 70 mm) (Baby Spinach)",
	"RM-ZOT-23": "Standing Pouch Mambo MY (3 Stars)",
	"RM-ZOT-24": "Film Pillow Pack komatsuna - Generic (3 Stars)",
	"RM-ZOT-26": "Film Pillow Pack Kailan - Generic (3 Stars)",
	"RM-ZOT-27": "Film Pillow Pack Kailan - MY (3 Stars)",
	"RM-ZOT-28": "Standing Pouch Kiki Crystal (Export) (3 Stars)",
	"RM-ZOT-29": "Standing Pouch Kiki Crystal - Generic (3 Stars)",
	"RM-ZOT-30": "Standing Pouch Japanese Tang Oh - Generic (3 Stars)",
	"RM-ZOT-31": "Standing Pouch Japanese Tang Oh MY (Export)(3 Stars)",
	"RM-ZOT-32": "Film Pillow Red Summer Pak Choy - MY",
	"RM-ZOT-33": "Clear Try 1-Container Mama Mesclun Top Seal - MY",
	"RM-ZOT-37": "Clear Try 1-Container Mama Mesclun Top Seal - SG",
}


def execute():
	# set_value instead of doc.save: saving the settings would also rewrite every other item
	rows = frappe.get_all(
		"Part Number Details",
		filters={"parent": COMPANY, "parenttype": "Part Number Settings"},
		fields=["name", "code", "title"],
	)

	for row in rows:
		title = ITEM_NAMES.get((row.code or "").strip())
		if title and row.title != title:
			print("Part Number Settings", row.code, row.title, "->", title)
			frappe.db.set_value("Part Number Details", row.name, "title", title)

	for item_code, item_name in ITEM_NAMES.items():
		current = frappe.db.get_value("Item", item_code, "item_name")
		if current and current != item_name:
			print("Item", item_code, current, "->", item_name)
			frappe.db.set_value("Item", item_code, "item_name", item_name)

	frappe.clear_document_cache("Part Number Settings", COMPANY)
