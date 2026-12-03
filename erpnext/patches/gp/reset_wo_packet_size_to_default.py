import frappe
from frappe.utils import flt

"""
Reset packet size of open work orders to the item's default packaging.

Targets submitted work orders (status "Not Started" / "In Process") whose
conversion_factor is greater than 0.3 and which have no request_no / sales_order_no.
Skipped when the item has no default packaging with weight <= 0.3.

Updates only work order packet_size and conversion_factor. qty and required
items are not touched.

Usage:
    bench --site erp-prod execute erpnext.patches.gp.reset_wo_packet_size_to_default.execute --kwargs '{"dry_run": 1}'
    bench --site erp-prod execute erpnext.patches.gp.reset_wo_packet_size_to_default.execute
"""

MAX_WEIGHT = 0.3


def execute(dry_run=0):
	work_orders = frappe.get_all(
		"Work Order",
		filters={
			"docstatus": 1,
			"status": ["in", ["Not Started", "In Process"]],
			"conversion_factor": [">", MAX_WEIGHT],
		},
		fields=[
			"name",
			"production_item",
			"qty",
			"packet_size",
			"conversion_factor",
			"request_no",
			"sales_order_no",
		],
		order_by="name asc",
	)

	for wo in work_orders:
		if wo.request_no or wo.sales_order_no:
			print("SKIP (linked request/sales order)", wo.name)
			continue

		default = frappe.db.get_value(
			"Packaging List Available",
			{"parent": wo.production_item, "parentfield": "packaging", "default": 1},
			["packaging", "weight"],
			as_dict=True,
		)
		if not default or not flt(default.weight) or flt(default.weight) > MAX_WEIGHT:
			print("SKIP (no valid default packaging)", wo.name, wo.production_item)
			continue

		print(
			"[DRY RUN]" if dry_run else "FIX",
			wo.name,
			"|",
			wo.packet_size,
			wo.conversion_factor,
			"->",
			default.packaging,
			default.weight,
		)
		if dry_run:
			continue

		frappe.db.set_value(
			"Work Order",
			wo.name,
			{"packet_size": default.packaging, "conversion_factor": default.weight},
			update_modified=True,
		)

	if not dry_run:
		frappe.db.commit()
