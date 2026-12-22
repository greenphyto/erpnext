import re

import frappe
from frappe.utils import add_days, cint, cstr, flt, getdate, nowdate

from erpnext.stock.doctype.batch.batch import update_batch_status

"""
Tools to prepare and fix batches of a draft Sales Invoice that references Delivery Notes.

1. List and cancel expired-scrap Stock Entry / Scrap Request that hold the batches of the Delivery Notes,
   then reactivate those batches (expiry = tomorrow). Asks Y/N before cancelling.
   bench --site erp-prod execute erpnext.gp_erp.tools.si_batch_tools.cancel_scrap_for_invoice --kwargs "{'invoice': 'INV5055/2026'}"

2. Rebuild invoice items: map to Delivery Note batch, group same batch and sum qty, reorder by batch number.
   dry_run=1 (default) saves then rolls back, nothing is kept.
   bench --site erp-prod execute erpnext.gp_erp.tools.si_batch_tools.rearrange_invoice_batches --kwargs "{'invoice': 'INV5055/2026'}"
   bench --site erp-prod execute erpnext.gp_erp.tools.si_batch_tools.rearrange_invoice_batches --kwargs "{'invoice': 'INV5055/2026', 'dry_run': 0}"
"""

PROTECTED_SITES = ("erp-prod",)

SYSTEM_REMARKS = ("Expired products (system)", "Expired items (system)")
DN_ITEM_FIELDS = ["name", "parent", "item_code", "batch_no", "qty", "against_sales_order", "so_detail", "docstatus"]
GROUP_FIELDS = (
	"uom",
	"rate",
	"price_list_rate",
	"discount_percentage",
	"discount_amount",
	"cost_center",
	"income_account",
	"item_tax_template",
	"project",
)
ROW_SKIP_KEYS = (
	"name", "idx", "parent", "parentfield", "parenttype", "doctype", "creation", "modified",
	"modified_by", "owner", "docstatus",
)


def assert_site_allowed(allow_prod):
	if frappe.local.site in PROTECTED_SITES and not cint(allow_prod):
		frappe.throw("Site {0} is protected. Pass allow_prod=1 to write here.".format(frappe.local.site))


def natural_key(value):
	return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", cstr(value))]


def parse_references(item):
	refs = []
	for reference in filter(None, (item.get("custom_delivery_note_references") or "").split(",")):
		parts = (reference.split("|") + [""] * 5)[:5]
		refs.append(
			frappe._dict(dn=parts[0], dn_detail=parts[1], qty=flt(parts[2]), so=parts[3], so_detail=parts[4])
		)
	return refs


def resolve_dn_item(dn_detail, taken=None):
	taken = taken if taken is not None else set()
	row = frappe.db.get_value("Delivery Note Item", dn_detail, DN_ITEM_FIELDS, as_dict=True)
	if not row:
		return None, ""
	if row.docstatus != 2:
		return row, ""

	current = row.parent
	for _ in range(5):
		nxt = frappe.db.get_value("Delivery Note", {"amended_from": current}, ["name", "docstatus"], as_dict=True)
		if not nxt:
			break
		current = nxt.name
		if nxt.docstatus == 1:
			break

	candidates = [
		c
		for c in frappe.get_all(
			"Delivery Note Item",
			filters={"parent": current, "docstatus": 1, "item_code": row.item_code, "so_detail": row.so_detail},
			fields=DN_ITEM_FIELDS,
		)
		if c.name not in taken and abs(flt(c.qty) - flt(row.qty)) < 1e-9
	]
	if not candidates:
		return row, "NO REPLACEMENT (cancelled DN {0})".format(row.parent)
	candidates.sort(key=lambda c: c.batch_no != row.batch_no)
	return candidates[0], "replaced {0} -> {1}".format(row.parent, candidates[0].parent)


def resolve_invoice_references(doc):
	original = {}
	for item in doc.items:
		for ref in parse_references(item):
			original.setdefault(ref.dn_detail, ref)

	resolved = {}
	notes = {}
	taken = set()
	for dn_detail in sorted(original):
		row, note = resolve_dn_item(dn_detail, taken)
		if not row:
			notes[dn_detail] = "DN ITEM NOT FOUND"
			continue
		if row.docstatus == 1:
			taken.add(row.name)
		resolved[dn_detail] = row
		notes[dn_detail] = note
	return original, resolved, notes


def cancel_scrap_for_invoice(invoice, only_system=1, extend_extra=0, answer=None, allow_prod=0):
	frappe.set_user("Administrator")
	only_system = cint(only_system)
	extend_extra = cint(extend_extra)

	doc = frappe.get_doc("Sales Invoice", invoice)
	original, resolved, notes = resolve_invoice_references(doc)
	batches = sorted({r.batch_no for r in resolved.values() if r.batch_no}, key=natural_key)
	warehouses = sorted({i.warehouse or doc.set_warehouse for i in doc.items if i.warehouse or doc.set_warehouse})

	print("=== cancel_scrap_for_invoice: {0} (docstatus {1}) ===".format(invoice, doc.docstatus))
	print("delivery note items: {0}, batches: {1}, warehouses: {2}".format(len(resolved), len(batches), warehouses))
	for dn_detail, note in notes.items():
		if note:
			print("  ref {0}: {1}".format(dn_detail, note))
	if not batches or not warehouses:
		print("nothing to do")
		return

	names = frappe.db.sql_list(
		"""
		select distinct se.name
		from `tabStock Entry` se
		inner join `tabStock Entry Detail` sed on sed.parent = se.name
		where se.docstatus = 1
			and se.purpose = 'Material Issue'
			and sed.s_warehouse in %(warehouses)s
			and sed.batch_no in %(batches)s
		order by se.posting_date, se.name
		""",
		{"warehouses": tuple(warehouses), "batches": tuple(batches)},
	)

	batch_set = set(batches)
	candidates = []
	extra_batches = set()
	print("")
	print("Candidates:")
	for name in names:
		se = frappe.get_doc("Stock Entry", name)
		scrap_request = frappe.db.get_value("Scrap Request", {"stock_entry": name, "docstatus": 1}, "name")
		system = (se.remarks or "").strip() in SYSTEM_REMARKS or bool(scrap_request)
		in_scope = [d for d in se.items if d.batch_no in batch_set and d.s_warehouse in warehouses]
		extra = [d for d in se.items if d.batch_no and d.batch_no not in batch_set]
		skip = only_system and not system

		print("{0} | {1} | {2} | scrap_request={3} | rows={4} in_scope={5} extra={6}{7}".format(
			se.name, se.posting_date, se.remarks, scrap_request or "-", len(se.items), len(in_scope),
			len(extra), " | SKIP (not system generated)" if skip else "",
		))
		for d in in_scope:
			print("    IN   row {0}: {1} | {2} | {3} | qty {4}".format(d.idx, d.item_code, d.batch_no, d.s_warehouse, flt(d.qty)))
		for d in extra:
			print("    EXTRA row {0}: {1} | {2} | {3} | qty {4}".format(d.idx, d.item_code, d.batch_no, d.s_warehouse, flt(d.qty)))
		if skip:
			continue
		candidates.append(frappe._dict(name=name, scrap_request=scrap_request))
		extra_batches.update(d.batch_no for d in extra)

	print("")
	print("Total to cancel: {0} (extra batches in them: {1})".format(len(candidates), len(extra_batches)))
	if not candidates:
		return

	if answer is None:
		try:
			answer = input("Cancel {0} document(s) and reactivate {1} batch(es)? [Y/N]: ".format(len(candidates), len(batches)))
		except EOFError:
			answer = "N"
	if cstr(answer).strip().upper() != "Y":
		print("Aborted, nothing changed")
		return
	assert_site_allowed(allow_prod)

	cancelled = failed = 0
	for c in candidates:
		try:
			if c.scrap_request:
				target = frappe.get_doc("Scrap Request", c.scrap_request)
				label = "Scrap Request {0} (Stock Entry {1})".format(c.scrap_request, c.name)
			else:
				target = frappe.get_doc("Stock Entry", c.name)
				label = "Stock Entry {0}".format(c.name)
			target.flags.ignore_permissions = True
			target.cancel()
			frappe.db.commit()
			cancelled += 1
			print("CANCELLED {0}".format(label))
		except Exception as e:
			frappe.db.rollback()
			failed += 1
			print("FAILED {0}: {1}".format(c.name, e))

	targets = set(batches) | (extra_batches if extend_extra else set())
	updated = reactivate_batches(targets)
	print("=== done: cancelled {0}, failed {1}, batches updated {2} ===".format(cancelled, failed, updated))


def reactivate_batches(batches):
	new_expiry = getdate(add_days(nowdate(), 1))
	print("")
	print("Reactivate {0} batch(es), expiry -> {1}".format(len(batches), new_expiry))
	updated = 0
	for batch in sorted(batches, key=natural_key):
		row = frappe.db.get_value("Batch", batch, ["expiry_date", "disabled"], as_dict=True)
		if not row:
			print("  {0}: NOT FOUND".format(batch))
			continue
		if row.expiry_date and getdate(row.expiry_date) >= new_expiry and not row.disabled:
			print("  {0}: keep {1}".format(batch, row.expiry_date))
			continue
		frappe.db.set_value("Batch", batch, {"expiry_date": new_expiry, "disabled": 0}, update_modified=False)
		update_batch_status(batch)
		updated += 1
		print("  {0}: {1} -> {2}{3}".format(batch, row.expiry_date, new_expiry, " (was disabled)" if row.disabled else ""))
	frappe.db.commit()
	return updated


def reactivate_invoice_batches(invoice, allow_prod=0):
	frappe.set_user("Administrator")
	assert_site_allowed(allow_prod)
	doc = frappe.get_doc("Sales Invoice", invoice)
	original, resolved, notes = resolve_invoice_references(doc)
	batches = {r.batch_no for r in resolved.values() if r.batch_no}
	print("=== reactivate_invoice_batches: {0} ===".format(invoice))
	updated = reactivate_batches(batches)
	print("=== done: batches updated {0} ===".format(updated))


def rearrange_invoice_batches(invoice, dry_run=1, force=0, allow_prod=0):
	frappe.set_user("Administrator")
	dry_run = cint(dry_run)
	if not dry_run:
		assert_site_allowed(allow_prod)
	force = cint(force)

	doc = frappe.get_doc("Sales Invoice", invoice)
	if doc.docstatus != 0:
		frappe.throw("Only draft Sales Invoice can be rearranged")

	print("=== rearrange_invoice_batches: {0} ({1}) ===".format(
		invoice, "DRY RUN (rolled back)" if dry_run else "APPLY"
	))
	before = (flt(doc.total_qty), flt(doc.total_net_weight), flt(doc.net_total), flt(doc.grand_total))
	old_rows = len(doc.items)

	original, resolved, notes = resolve_invoice_references(doc)
	for dn_detail, note in notes.items():
		if note:
			print("  ref {0}: {1}".format(dn_detail, note))

	template = {}
	warehouse_of = {}
	old_qty = {}
	for item in doc.items:
		old_qty[item.item_code] = old_qty.get(item.item_code, 0) + flt(item.qty)
		if item.get("custom_sales_order_references"):
			print("  WARNING row {0}: has custom_sales_order_references, kept as is".format(item.idx))
		for ref in parse_references(item):
			template.setdefault(ref.dn_detail, item)
			warehouse_of.setdefault(ref.dn_detail, item.warehouse or doc.set_warehouse)

	missing = [d for d in original if d not in resolved]
	if missing:
		frappe.throw("Delivery Note Item not found: {0}".format(", ".join(missing)))

	units = []
	changed = 0
	for dn_detail, ref in original.items():
		dn_row = resolved[dn_detail]
		item = template[dn_detail]
		if item.batch_no != dn_row.batch_no:
			changed += 1
		units.append(frappe._dict(
			dn_detail=dn_row.name, dn=dn_row.parent, item_code=dn_row.item_code, batch_no=dn_row.batch_no,
			qty=ref.qty, so=dn_row.against_sales_order or "", so_detail=dn_row.so_detail or "",
			template=item, warehouse=warehouse_of[dn_detail],
		))
	print("step 1 mapping: {0} delivery note item(s), {1} with batch different from invoice row".format(len(units), changed))

	unresolved = [d for d, note in notes.items() if note.startswith("NO REPLACEMENT")]
	print("")
	print("UNRESOLVED (cancelled DN without replacement, kept as is, not dropped): {0}".format(len(unresolved)))
	for dn_detail in unresolved:
		dn_row = resolved[dn_detail]
		rows = [i.idx for i in doc.items if dn_detail in [r.dn_detail for r in parse_references(i)]]
		print("  dn_detail {0} | DN {1} | {2} | batch {3} | qty {4} | invoice row idx {5}".format(
			dn_detail, dn_row.parent, dn_row.item_code, dn_row.batch_no, flt(original[dn_detail].qty), rows
		))
	print("")

	new_qty = {}
	for u in units:
		new_qty[u.item_code] = new_qty.get(u.item_code, 0) + u.qty
	mismatch = [(i, old_qty.get(i, 0), new_qty.get(i, 0)) for i in set(old_qty) | set(new_qty)
		if abs(old_qty.get(i, 0) - new_qty.get(i, 0)) > 1e-6]
	for i, o, n in mismatch:
		print("  QTY MISMATCH {0}: invoice {1} vs delivery note {2}".format(i, o, n))
	if mismatch and not force:
		print("ABORTED: qty mismatch, use force=1 to continue")
		return

	groups = {}
	for u in sorted(units, key=lambda u: (natural_key(u.batch_no), u.item_code, u.dn_detail)):
		key = (u.item_code, u.batch_no, u.warehouse) + tuple(cstr(u.template.get(f)) for f in GROUP_FIELDS)
		groups.setdefault(key, []).append(u)
	print("step 2 grouping: {0} row(s) -> {1} group(s)".format(old_rows, len(groups)))

	ordered = sorted(groups.values(), key=lambda g: (not g[0].batch_no, natural_key(g[0].batch_no), g[0].item_code))
	print("step 3 reorder by batch number")

	new_items = []
	for g in ordered:
		base = {k: v for k, v in g[0].template.as_dict().items() if k not in ROW_SKIP_KEYS}
		qty = sum(u.qty for u in g)
		base.update({
			"item_code": g[0].item_code,
			"batch_no": g[0].batch_no,
			"warehouse": g[0].warehouse,
			"qty": qty,
			"stock_qty": qty * flt(base.get("conversion_factor") or 1),
			"sales_order": None,
			"so_detail": None,
			"delivery_note": None,
			"dn_detail": None,
			"sales_invoice_item": None,
			"actual_batch_qty": 0,
			"actual_qty": 0,
			"custom_delivery_note_references": ",".join(
				"|".join([u.dn, u.dn_detail, cstr(flt(u.qty)), u.so, u.so_detail]) for u in g
			),
		})
		new_items.append(base)

	doc.flags.ignore_permissions = True
	doc.set("items", [])
	for row in new_items:
		doc.append("items", row)
	doc.save()

	after = (flt(doc.total_qty), flt(doc.total_net_weight), flt(doc.net_total), flt(doc.grand_total))
	print("")
	print("{0:>4} | {1:<12} | {2:<22} | {3:>8} | refs".format("idx", "item", "batch", "qty"))
	for row in doc.items:
		print("{0:>4} | {1:<12} | {2:<22} | {3:>8} | {4}".format(
			row.idx, row.item_code, row.batch_no, flt(row.qty),
			len([r for r in (row.custom_delivery_note_references or "").split(",") if r]),
		))

	print("")
	print("rows: {0} -> {1} (planned {2})".format(old_rows, len(doc.items), len(new_items)))
	print("before (qty, weight, net, grand): {0}".format(before))
	print("after  (qty, weight, net, grand): {0}".format(after))
	if len(doc.items) != len(new_items):
		print("WARNING: validate changed row count (batch stock short or expired, auto batch split)")

	same = all(abs(a - b) < 0.01 for a, b in zip(before, after))
	if not same:
		print("TOTALS CHANGED: rolled back")
		frappe.db.rollback()
		return
	if dry_run:
		frappe.db.rollback()
		print("DRY RUN: rolled back, nothing saved")
		return
	frappe.db.commit()
	print("=== APPLIED ===")
