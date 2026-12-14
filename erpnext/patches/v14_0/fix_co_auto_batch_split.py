import frappe


def run(delivery_date="2026-12-10"):
	# Resaves draft Consignment Orders so the auto-batch split (now package-rounded)
	# re-runs and persists; these drafts previously failed to save with
	# UOMMustBeIntegerError before the consignment_order.py fix was deployed.
	names = frappe.get_all(
		"Consignment Order",
		filters={"delivery_date": delivery_date, "docstatus": 0},
		pluck="name",
	)
	print(f"Found {len(names)} draft Consignment Order(s) for delivery_date={delivery_date}")

	ok, failed = [], []
	for name in names:
		try:
			doc = frappe.get_doc("Consignment Order", name)
			doc.save()
			frappe.db.commit()
			ok.append(name)
		except Exception as e:
			frappe.db.rollback()
			failed.append((name, str(e)[:500]))

	print(f"OK={len(ok)} FAILED={len(failed)}")
	for n, err in failed:
		print(f"FAIL {n}: {err}")
