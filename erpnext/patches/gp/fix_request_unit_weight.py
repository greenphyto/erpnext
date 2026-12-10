import frappe
from frappe.utils import flt, cint
from erpnext.stock.get_item_details import get_carton_detail

"""
bench --site erp-prod execute erpnext.patches.gp.fix_request_unit_weight.execute
"""
def execute(dry_run=False):
	rows = frappe.db.sql("""
		select ri.name, ri.parent, ri.item_code, ri.uom, ri.qty, ri.unit_weight, ri.is_carton,
			ri.carton_conversion, ri.carton_qty, p.total_weight as packaging_weight,
			r.proposed_customer
		from `tabRequest Items` ri
		inner join `tabRequest` r on r.name = ri.parent
		inner join `tabPackaging` p on p.name = ri.uom
		where r.docstatus < 2 and ifnull(r.non_package_item, 0) = 0
	""", as_dict=1)

	parents = set()
	for d in rows:
		new_weight = flt(d.packaging_weight)
		values = {}
		if abs(flt(d.unit_weight) - new_weight) > 1e-9:
			values["unit_weight"] = new_weight
			values["weight"] = new_weight * flt(d.qty)

		if values and cint(d.is_carton):
			carton = get_carton_detail(frappe._dict({
				"customer": d.proposed_customer,
				"item_code": d.item_code,
				"uom": d.uom,
				"qty": d.qty,
			}))
			if flt(carton.get("carton_conversion")) != flt(d.carton_conversion):
				values["carton_conversion"] = carton.get("carton_conversion")
			if flt(carton.get("carton_qty")) != flt(d.carton_qty):
				values["carton_qty"] = carton.get("carton_qty")

		if not values:
			continue

		print("{0} row {1} {2}: {3}".format(d.parent, d.name, d.uom, values))
		parents.add(d.parent)
		if not dry_run:
			frappe.db.set_value("Request Items", d.name, values, update_modified=False)

	if dry_run:
		print("{0} Request(s) affected (dry run)".format(len(parents)))
		return

	for parent in parents:
		total = frappe.db.sql("select sum(weight) from `tabRequest Items` where parent = %s", parent)[0][0]
		frappe.db.set_value("Request", parent, "total_weight", flt(total), update_modified=False)

	print("{0} Request(s) fixed".format(len(parents)))
