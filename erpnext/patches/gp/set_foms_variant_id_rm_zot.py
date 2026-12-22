import frappe

# bench --site erp-prod execute erpnext.patches.gp.set_foms_variant_id_rm_zot.execute

# Item.foms_variant_id = FOMS RawMaterialVariantTypeId, keyed by item code (RawMaterialRefNo)
VARIANT_IDS = {f"RM-ZOT-{n}": 158 + (n - 13) for n in range(13, 41)}


def execute():
	for item_code, variant_id in VARIANT_IDS.items():
		if not frappe.db.exists("Item", item_code):
			print(f"Skip {item_code}: Item not found")
			continue

		frappe.db.set_value("Item", item_code, "foms_variant_id", variant_id, update_modified=False)

	frappe.db.commit()
