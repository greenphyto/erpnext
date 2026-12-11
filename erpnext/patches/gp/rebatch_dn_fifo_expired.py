import frappe
from frappe.utils import cint, flt, getdate, nowdate

DELIVERY_NOTES = ["DO-2026-04993", "DO-2026-04996", "DO-2026-04997"]
RESET_FIELDS = ("name", "parent", "parentfield", "parenttype", "idx", "doctype")


def execute(dry_run=1, delivery_notes=None):
	dry_run = cint(dry_run)
	delivery_notes = frappe.parse_json(delivery_notes) if delivery_notes else DELIVERY_NOTES
	consumed = {}
	expired_batches = {}

	for name in delivery_notes:
		doc = frappe.get_doc("Delivery Note", name)
		if doc.docstatus != 0:
			print(f"{name}: skip, docstatus {doc.docstatus}")
			continue

		effective_date = getdate(doc.posting_date) if cint(doc.set_posting_time) else getdate(nowdate())
		new_rows = []
		for item in doc.items:
			new_rows.extend(allocate_row(doc, item, consumed))

		doc.set("items", [])
		for row in new_rows:
			doc.append("items", row)

		doc.calculate_taxes_and_totals()

		print(f"===== {name} (effective posting date {effective_date})")
		for row in doc.items:
			expiry = frappe.db.get_value("Batch", row.batch_no, "expiry_date") if row.batch_no else None
			flag = ""
			if expiry and getdate(expiry) < effective_date:
				flag = "EXPIRED"
				expired_batches.setdefault(row.batch_no, set()).add(name)
			print(
				f"  {row.idx} {row.item_code} {row.batch_no} qty={row.qty} stock_qty={row.stock_qty} exp={expiry} {flag}"
			)

		if not dry_run:
			doc.flags.ignore_validate = True
			doc.save()

	print("===== batches needing expiry update")
	for batch_no, dns in sorted(expired_batches.items()):
		print(f"  {batch_no}: {', '.join(sorted(dns))}")

	if dry_run:
		frappe.db.rollback()
		print("DRY RUN, rolled back")
	else:
		frappe.db.commit()
		print("COMMITTED")


def allocate_row(doc, item, consumed):
	row_data = item.as_dict()
	for field in RESET_FIELDS:
		row_data.pop(field, None)

	if not item.warehouse or not frappe.db.get_value("Item", item.item_code, "has_batch_no"):
		return [row_data]

	conversion_factor = flt(item.conversion_factor) or 1
	remaining = cint(item.qty)
	rows = []

	for batch in get_fifo_batches(item.item_code, item.warehouse):
		if remaining <= 0:
			break
		key = (item.item_code, item.warehouse, batch.batch_no)
		available = flt(batch.qty - consumed.get(key, 0), 6)
		packages = min(cint(flt(available / conversion_factor, 6)), remaining)
		if packages <= 0:
			continue

		stock_qty = flt(packages * conversion_factor, 6)
		consumed[key] = flt(consumed.get(key, 0) + stock_qty, 6)
		remaining -= packages

		new_row = row_data.copy()
		new_row.update(
			{
				"batch_no": batch.batch_no,
				"qty": packages,
				"stock_qty": stock_qty,
				"billed_amt": flt(flt(item.rate) * packages, item.precision("billed_amt")),
				"actual_batch_qty": flt(batch.qty),
			}
		)
		rows.append(new_row)

	if remaining > 0:
		frappe.throw(
			f"{doc.name} row {item.idx}: not enough batch stock for {item.item_code}, short {remaining} {item.uom}"
		)

	return rows


def get_fifo_batches(item_code, warehouse):
	return frappe.db.sql(
		"""
		select sle.batch_no, sum(sle.actual_qty) as qty
		from `tabStock Ledger Entry` sle
		join `tabBatch` b on b.name = sle.batch_no
		where sle.item_code = %s and sle.warehouse = %s and sle.is_cancelled = 0
			and ifnull(b.disabled, 0) = 0 and ifnull(b.is_salad_batch, 0) = 0
		group by sle.batch_no
		having qty > 0.000001
		order by ifnull(b.manufacturing_date, date(b.creation)), b.creation, sle.batch_no
		""",
		(item_code, warehouse),
		as_dict=True,
	)
