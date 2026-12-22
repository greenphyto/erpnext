# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt


import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname, revert_series_if_last
from frappe.utils import cint, flt, get_link_to_form, getdate, nowdate
from frappe.utils.data import add_days
from frappe.utils.jinja import render_template


class UnableToSelectBatchError(frappe.ValidationError):
	pass


def get_batch_status(batch_qty, expiry_date):
	if flt(batch_qty) <= 0:
		return "Empty"
	if expiry_date and getdate(expiry_date) < getdate():
		return "Expired"
	return "Active"


def update_batch_status(batch_no=None):
	"""Recalculate Batch.status for one batch, or for all batches if batch_no is not given.

	Needed because expiry depends on the date, so no Stock Ledger Entry is posted when a batch expires.
	Rule must stay the same as get_batch_status.
	"""
	new_status = """case
		when ifnull(batch_qty, 0) <= 0 then 'Empty'
		when expiry_date < %(today)s then 'Expired'
		else 'Active'
	end"""
	condition = "and name = %(batch_no)s" if batch_no else ""

	frappe.db.sql(
		f"""update `tabBatch` set status = {new_status}
		where not (status <=> {new_status}) {condition}""",
		{"today": nowdate(), "batch_no": batch_no},
	)


def get_name_from_hash():
	"""
	Get a name for a Batch by generating a unique hash.
	:return: The hash that was generated.
	"""
	temp = None
	while not temp:
		temp = frappe.generate_hash()[:7].upper()
		if frappe.db.exists("Batch", temp):
			temp = None

	return temp


def batch_uses_naming_series():
	"""
	Verify if the Batch is to be named using a naming series
	:return: bool
	"""
	use_naming_series = cint(frappe.db.get_single_value("Stock Settings", "use_naming_series"))
	return bool(use_naming_series)


def _get_batch_prefix():
	"""
	Get the naming series prefix set in Stock Settings.

	It does not do any sanity checks so make sure to use it after checking if the Batch
	is set to use naming series.
	:return: The naming series.
	"""
	naming_series_prefix = frappe.db.get_single_value("Stock Settings", "naming_series_prefix")
	if not naming_series_prefix:
		naming_series_prefix = "BATCH-"

	return naming_series_prefix


def _make_naming_series_key(prefix):
	"""
	Make naming series key for a Batch.

	Naming series key is in the format [prefix].[#####]
	:param prefix: Naming series prefix gotten from Stock Settings
	:return: The derived key. If no prefix is given, an empty string is returned
	"""
	if not str(prefix):
		return ""
	else:
		return prefix.upper() + ".#####"


def get_batch_naming_series():
	"""
	Get naming series key for a Batch.

	Naming series key is in the format [prefix].[#####]
	:return: The naming series or empty string if not available
	"""
	series = ""
	if batch_uses_naming_series():
		prefix = _get_batch_prefix()
		key = _make_naming_series_key(prefix)
		series = key

	return series


def get_item_shelf_life_in_days(item_code, reference_doctype=None, reference_name=None):
	"""Resolve item shelf life in days, preferring company-specific mapping when available."""
	has_expiry_date, shelf_life_in_days = frappe.db.get_value(
		"Item", item_code, ["has_expiry_date", "shelf_life_in_days"]
	) or (0, None)

	if not (reference_doctype and reference_name):
		return has_expiry_date, shelf_life_in_days
	if not frappe.db.exists("DocType", reference_doctype):
		return has_expiry_date, shelf_life_in_days

	meta = frappe.get_meta(reference_doctype)
	if not meta.has_field("company"):
		return has_expiry_date, shelf_life_in_days

	reference_company = frappe.db.get_value(reference_doctype, reference_name, "company")
	if not reference_company:
		return has_expiry_date, shelf_life_in_days

	mapped_shelf_life = frappe.db.get_value(
		"Shell Life Companies",
		{"parent": item_code, "parenttype": "Item", "company": reference_company},
		"shelf_life_in_days",
	)
	if mapped_shelf_life is not None:
		shelf_life_in_days = mapped_shelf_life

	return has_expiry_date, shelf_life_in_days


class Batch(Document):
	def autoname(self):
		"""Generate random ID for batch if not specified"""

		if self.batch_id:
			self.name = self.batch_id
			return

		create_new_batch, batch_number_series = frappe.db.get_value(
			"Item", self.item, ["create_new_batch", "batch_number_series"]
		)

		if not create_new_batch:
			frappe.throw(_("Batch ID is mandatory"), frappe.MandatoryError)

		while not self.batch_id:
			if batch_number_series:
				self.batch_id = make_autoname(batch_number_series, doc=self)
			elif batch_uses_naming_series():
				self.batch_id = self.get_name_from_naming_series()
			else:
				self.batch_id = get_name_from_hash()

			# User might have manually created a batch with next number
			if frappe.db.exists("Batch", self.batch_id):
				self.batch_id = None
		if self.flags.add_last_symbol:
			self.batch_id += "-"+str(self.flags.add_last_symbol)
		self.name = self.batch_id

	def onload(self):
		self.image = frappe.db.get_value("Item", self.item, "image")

	def after_delete(self):
		revert_series_if_last(get_batch_naming_series(), self.name)

	def validate(self):
		self.item_has_batch_enabled()
		self.set_batchwise_valuation()
		self.set_status()

	def set_status(self):
		self.status = get_batch_status(self.batch_qty, self.expiry_date)

	def item_has_batch_enabled(self):
		if frappe.db.get_value("Item", self.item, "has_batch_no") == 0:
			frappe.throw(_("The selected item cannot have Batch"))

	def set_batchwise_valuation(self):
		if self.is_new():
			self.use_batchwise_valuation = 1

	def before_save(self):
		has_expiry_date, shelf_life_in_days = get_item_shelf_life_in_days(
			self.item, self.get("reference_doctype"), self.get("reference_name")
		)
		if not self.expiry_date and has_expiry_date and shelf_life_in_days and self.item_group != "Raw Material":
			self.expiry_date = add_days(self.manufacturing_date, shelf_life_in_days)
		
		if has_expiry_date and not self.expiry_date and self.item_group != "Raw Material":
			frappe.throw(
				msg=_("Please set {0} for Batched Item {1}, which is used to set {2} on Submit.").format(
					frappe.bold("Shelf Life in Days"),
					get_link_to_form("Item", self.item),
					frappe.bold("Batch Expiry Date"),
				),
				title=_("Expiry Date Mandatory"),
			)

	def get_name_from_naming_series(self):
		"""
		Get a name generated for a Batch from the Batch's naming series.
		:return: The string that was generated.
		"""
		naming_series_prefix = _get_batch_prefix()
		# validate_template(naming_series_prefix)
		naming_series_prefix = render_template(str(naming_series_prefix), self.__dict__)
		key = _make_naming_series_key(naming_series_prefix)
		name = make_autoname(key)

		return name


@frappe.whitelist()
def get_batch_qty(
	batch_no=None, warehouse=None, item_code=None, posting_date=None, posting_time=None
):
	"""Returns batch actual qty if warehouse is passed,
			or returns dict of qty by warehouse if warehouse is None

	The user must pass either batch_no or batch_no + warehouse or item_code + warehouse

	:param batch_no: Optional - give qty for this batch no
	:param warehouse: Optional - give qty for this warehouse
	:param item_code: Optional - give qty for this item"""

	out = 0
	if batch_no and warehouse:
		cond = ""
		if posting_date and posting_time:
			cond = " and timestamp(posting_date, posting_time) <= timestamp('{0}', '{1}')".format(
				posting_date, posting_time
			)

		out = float(
			frappe.db.sql(
				"""select sum(actual_qty)
			from `tabStock Ledger Entry`
			where is_cancelled = 0 and warehouse=%s and batch_no=%s {0}""".format(
					cond
				),
				(warehouse, batch_no),
			)[0][0]
			or 0
		)

	if batch_no and not warehouse:
		out = frappe.db.sql(
			"""select warehouse, sum(actual_qty) as qty
			from `tabStock Ledger Entry`
			where is_cancelled = 0 and batch_no=%s
			group by warehouse""",
			batch_no,
			as_dict=1,
		)

	if not batch_no and item_code and warehouse:
		out = frappe.db.sql(
			"""select batch_no, sum(actual_qty) as qty
			from `tabStock Ledger Entry`
			where is_cancelled = 0 and item_code = %s and warehouse=%s
			group by batch_no""",
			(item_code, warehouse),
			as_dict=1,
		)

	return out


@frappe.whitelist()
def get_batches_by_oldest(item_code, warehouse):
	"""Returns the oldest batch and qty for the given item_code and warehouse"""
	batches = get_batch_qty(item_code=item_code, warehouse=warehouse)
	batches_dates = [
		[batch, frappe.get_value("Batch", batch.batch_no, "expiry_date")] for batch in batches
	]
	batches_dates.sort(key=lambda tup: tup[1])
	return batches_dates


@frappe.whitelist()
def split_batch(batch_no, item_code, warehouse, qty, new_batch_id=None):
	"""Split the batch into a new batch"""
	batch = frappe.get_doc(dict(doctype="Batch", item=item_code, batch_id=new_batch_id)).insert()

	company = frappe.db.get_value(
		"Stock Ledger Entry",
		dict(item_code=item_code, batch_no=batch_no, warehouse=warehouse),
		["company"],
	)

	stock_entry = frappe.get_doc(
		dict(
			doctype="Stock Entry",
			purpose="Repack",
			company=company,
			items=[
				dict(item_code=item_code, qty=float(qty or 0), s_warehouse=warehouse, batch_no=batch_no),
				dict(item_code=item_code, qty=float(qty or 0), t_warehouse=warehouse, batch_no=batch.name),
			],
		)
	)
	stock_entry.set_stock_entry_type()
	stock_entry.insert()
	stock_entry.submit()

	return batch.name


def set_auto_batch_rows(
	doc, warehouse_field, child_table="items", enabled=None, allow_expired=False, priority_warehouses=None
):
	if enabled is None:
		if not doc.company or not frappe.db.get_value("Company", doc.company, "enable_auto_batch"):
			return
	elif not enabled:
		return

	priority_warehouses = priority_warehouses or []

	# Track qty already allocated to earlier rows per (item, warehouse, batch) so
	# that multiple rows of the same item do not double-count the same batch
	# stock. Without this, two rows that each fit in one batch keep that batch
	# even when their combined qty exceeds the available batch stock.
	consumed = {}

	def available(item_code, warehouse, batch_no, batch_qty):
		return flt(flt(batch_qty) - consumed.get((item_code, warehouse, batch_no), 0.0), 6)

	def consume(item_code, warehouse, batch_no, batch_qty):
		key = (item_code, warehouse, batch_no)
		consumed[key] = flt(consumed.get(key, 0.0) + flt(batch_qty), 6)

	for item in list(doc.get(child_table)):
		if not item.get(warehouse_field) or not item.item_code:
			continue
		if not frappe.db.get_value("Item", item.item_code, "has_batch_no"):
			continue

		item_warehouse = item.get(warehouse_field)
		conversion_factor = flt(item.conversion_factor) or 1
		required_qty = flt(item.stock_qty or item.qty * conversion_factor)
		if required_qty <= 0:
			continue

		# Exhaust the row's own warehouse first, then fall back to the
		# consignment priority warehouses in order.
		ordered_warehouses = []
		for wh in [item_warehouse] + list(priority_warehouses):
			if wh and wh not in ordered_warehouses:
				ordered_warehouses.append(wh)

		remaining_qty = required_qty
		# Each allocation is a (warehouse, batch_no, qty) tuple so split rows can
		# point to the correct warehouse.
		allocations = []

		if item.batch_no:
			expiry_date = frappe.db.get_value("Batch", item.batch_no, "expiry_date")
			if expiry_date and getdate(expiry_date) < getdate(doc.posting_date) and not allow_expired:
				item.batch_no = None
			else:
				selected_qty = available(
					item.item_code,
					item_warehouse,
					item.batch_no,
					get_batch_qty(batch_no=item.batch_no, warehouse=item_warehouse),
				)
				if selected_qty >= required_qty:
					consume(item.item_code, item_warehouse, item.batch_no, required_qty)
					continue
				if selected_qty > 0:
					allocations.append((item_warehouse, item.batch_no, selected_qty))
					remaining_qty = flt(remaining_qty - selected_qty, 6)
				item.batch_no = None

		for warehouse in ordered_warehouses:
			if remaining_qty <= 0:
				break
			partial_batch_no = (
				allocations[0][1]
				if allocations and allocations[0][0] == warehouse
				else None
			)
			batches = (
				get_batches(
					item.item_code,
					warehouse,
					qty=remaining_qty,
					allow_expired=allow_expired,
				)
				or []
			)
			for batch in batches:
				if partial_batch_no and batch.batch_id == partial_batch_no:
					continue
				batch_qty = flt(
					min(available(item.item_code, warehouse, batch.batch_id, batch.qty), remaining_qty), 6
				)
				if batch_qty <= 0:
					continue
				allocations.append((warehouse, batch.batch_id, batch_qty))
				remaining_qty = flt(remaining_qty - batch_qty, 6)
				if remaining_qty <= 0:
					break

		if not allocations or remaining_qty > 0:
			frappe.msgprint(
				_("Insufficient batch stock for Item {0}. Required {1}, available {2}. No changes made.").format(
					item.item_code,
					required_qty,
					required_qty - flt(remaining_qty),
				),
				indicator="orange",
				alert=True,
			)
			continue

		allocations = [a for a in allocations if flt(a[2] / conversion_factor, 6) > 0]
		if not allocations:
			continue

		for warehouse, batch_no, batch_qty in allocations:
			consume(item.item_code, warehouse, batch_no, batch_qty)

		item.set(warehouse_field, allocations[0][0])
		item.batch_no = allocations[0][1]
		item.qty = allocations[0][2] / conversion_factor
		item.stock_qty = allocations[0][2]
		row_data = item.as_dict()
		for field in ("name", "parent", "parentfield", "parenttype", "idx", "doctype"):
			row_data.pop(field, None)
		for warehouse, batch_no, batch_qty in allocations[1:]:
			new_item = doc.append(child_table, row_data.copy())
			new_item.set(warehouse_field, warehouse)
			new_item.batch_no = batch_no
			new_item.qty = batch_qty / conversion_factor
			new_item.stock_qty = batch_qty


def set_batch_nos(doc, warehouse_field, throw=False, child_table="items", allow_expired=False, include_salad_batch=False):
	"""Automatically select `batch_no` for outgoing items in item table"""
	for d in doc.get(child_table):
		qty = d.get("stock_qty") or d.get("transfer_qty") or d.get("qty") or 0
		warehouse = d.get(warehouse_field, None)
		if warehouse and qty > 0 and frappe.db.get_value("Item", d.item_code, "has_batch_no"):
			if not d.batch_no:
				if doc.docstatus == 0:
					throw = False
				d.batch_no = get_batch_no(
					d.item_code,
					warehouse,
					qty,
					throw,
					d.serial_no,
					allow_expired=allow_expired,
					include_salad_batch=include_salad_batch,
					posting_date=doc.get("posting_date"),
					posting_time=doc.get("posting_time"),
				)
			else:
				batch_qty = get_batch_qty(
					batch_no=d.batch_no,
					warehouse=warehouse,
					posting_date=doc.get("posting_date"),
					posting_time=doc.get("posting_time"),
				)
				if doc.docstatus == 1:
					if flt(batch_qty, d.precision("qty")) < flt(qty, d.precision("qty")):
						frappe.throw(
							_(
								"Row #{0}: The batch {1} has only {2} qty. Please select another batch which has {3} qty available."
							).format(d.idx, d.batch_no, batch_qty, qty)
						)


@frappe.whitelist()
def get_batch_no(item_code, warehouse, qty=1, throw=False, serial_no=None, allow_expired=False, include_salad_batch=False, posting_date=None, posting_time=None):
	"""
	Get batch number using First Expiring First Out method.
	:param item_code: `item_code` of Item Document
	:param warehouse: name of Warehouse to check
	:param qty: quantity of Items
	:return: String represent batch number of batch with sufficient quantity else an empty String
	"""

	batch_no = None
	batches = get_batches(
		item_code,
		warehouse,
		qty,
		throw,
		serial_no,
		allow_expired=allow_expired,
		include_salad_batch=include_salad_batch,
		posting_date=posting_date,
		posting_time=posting_time,
	)

	for batch in batches:
		if flt(qty) <= flt(batch.qty):
			batch_no = batch.batch_id
			break

	if not batch_no and throw:
		frappe.msgprint(
			_(
				"Please select a Batch for Item {0}. Unable to find a single batch that fulfills this requirement"
			).format(frappe.bold(item_code))
		)
		raise UnableToSelectBatchError

	return batch_no


def get_batches(item_code, warehouse, qty=1, throw=False, serial_no=None, allow_expired=False, include_salad_batch=False, posting_date=None, posting_time=None):
	from erpnext.stock.doctype.serial_no.serial_no import get_serial_nos

	cond = ""
	if serial_no and frappe.get_cached_value("Item", item_code, "has_batch_no"):
		serial_nos = get_serial_nos(serial_no)
		batch = frappe.get_all(
			"Serial No",
			fields=["distinct batch_no"],
			filters={"item_code": item_code, "warehouse": warehouse, "name": ("in", serial_nos)},
		)

		if not batch:
			validate_serial_no_with_batch(serial_nos, item_code)

		if batch and len(batch) > 1:
			return []

		cond = " and `tabBatch`.name = %s" % (frappe.db.escape(batch[0].batch_no))

	if posting_date and posting_time:
		cond += " and (`tabStock Ledger Entry`.posting_date < %s or (`tabStock Ledger Entry`.posting_date = %s and `tabStock Ledger Entry`.posting_time <= %s))"
		query_values = (item_code, warehouse, posting_date, posting_date, posting_time)
	else:
		query_values = (item_code, warehouse)

	if not allow_expired and warehouse and cint(frappe.db.get_value("Warehouse", warehouse, "allow_expired_product")):
		allow_expired = True

	if not allow_expired:
		cond += " and (`tabBatch`.expiry_date >= CURRENT_DATE or `tabBatch`.expiry_date IS NULL)"

	if not include_salad_batch:
		cond += " and ifnull(`tabBatch`.is_salad_batch, 0) = 0"

	return frappe.db.sql(
		"""
		select batch_id, sum(`tabStock Ledger Entry`.actual_qty) as qty
		from `tabBatch`
			join `tabStock Ledger Entry` ignore index (item_code, warehouse)
				on (`tabBatch`.batch_id = `tabStock Ledger Entry`.batch_no )
		where `tabStock Ledger Entry`.item_code = %s and `tabStock Ledger Entry`.warehouse = %s
			and `tabStock Ledger Entry`.is_cancelled = 0
			{0}
		group by batch_id
		order by `tabBatch`.expiry_date ASC, `tabBatch`.creation ASC
	""".format(
			cond
		),
		query_values,
		as_dict=True,
	)

import erpnext
from frappe.utils import getdate
def get_available_batch(item_code, qty, skip_wip_warehouse=False, company="", date="", include_salad_batch=False):
	from erpnext.stock.report.batch_wise_balance_history.batch_wise_balance_history import get_item_warehouse_batch_map
	if not skip_wip_warehouse:
		wip_warehouse = get_wip_warehouse()
	else:
		wip_warehouse = []
	start_date = getdate("2000-01-01")
	end_date = getdate(date)
	company = company or erpnext.get_default_company()
	filters = frappe._dict({
		'company': company, 
		'from_date': start_date, 
		'to_date': end_date, 
		'item_code': item_code
	})
	iwb_map = get_item_warehouse_batch_map(filters, float_precision=4)
	result = []
	for item, val in iwb_map.items():
		for wh in sorted(val):
			for batch in sorted(val[wh]):
				qty_dict = val[wh][batch]
				if qty_dict.bal_qty > qty and wh not in wip_warehouse:
					if not include_salad_batch and cint(frappe.db.get_value("Batch", batch, "is_salad_batch")):
						continue
					result.append(frappe._dict({'batch_id':batch, 'qty': qty_dict.bal_qty, 'warehouse':wh}))

	return result

def get_available_batch_portion(item_code, qty, skip_wip_warehouse=False, company="", date="", strategy="FIFO"):
	from erpnext.stock.report.batch_wise_balance_history.batch_wise_balance_history import get_item_warehouse_batch_map
	from frappe.utils import getdate, nowdate

	if not skip_wip_warehouse:
		wip_warehouse = get_wip_warehouse()
	else:
		wip_warehouse = []

	start_date = getdate("2000-01-01")
	end_date = getdate(date or nowdate())
	today = getdate(nowdate())
	company = company or erpnext.get_default_company()

	filters = frappe._dict({
		'company': company,
		'from_date': start_date,
		'to_date': end_date,
		'item_code': item_code
	})

	iwb_map = get_item_warehouse_batch_map(filters, float_precision=4)
	batch_list = []

	for item, val in iwb_map.items():
		for wh in val:
			if wh in wip_warehouse:
				continue
			for batch_id in val[wh]:
				qty_dict = val[wh][batch_id]
				if qty_dict.bal_qty <= 0:
					continue

				batch_doc = frappe.get_doc("Batch", batch_id)
				expiry = batch_doc.expiry_date or getdate("2099-12-31")
				if expiry < today:
					continue

				batch_list.append(frappe._dict({
					'batch_id': batch_id,
					'qty': qty_dict.bal_qty,
					'warehouse': wh,
					'expiry_date': expiry,
					'creation': batch_doc.creation
				}))

	# Sorting strategy
	if strategy == "Expired First":
		batch_list.sort(key=lambda b: (b.expiry_date, b.batch_id))
	elif strategy == "Small First":
		batch_list.sort(key=lambda b: (b.qty, b.batch_id))
	else:  # FIFO default
		batch_list.sort(key=lambda b: (b.creation, b.batch_id))

	result = []
	remaining = qty
	for b in batch_list:
		if remaining <= 0:
			break
		used = min(b.qty, remaining)
		result.append(frappe._dict({
			'batch_id': b.batch_id,
			'qty': used,
			'warehouse': b.warehouse
		}))
		remaining -= used
	return result if result else []

def get_wip_warehouse():
	data = [d.name for d in frappe.get_list("Warehouse", {"is_wip_warehouse":1})]
	wip_settings = frappe.get_value("Manufacturing Settings", "Manufacturing Settings", "default_wip_warehouse")
	if wip_settings:
		data.append(wip_settings)

	return data


def validate_serial_no_with_batch(serial_nos, item_code):
	if frappe.get_cached_value("Serial No", serial_nos[0], "item_code") != item_code:
		frappe.throw(
			_("The serial no {0} does not belong to item {1}").format(
				get_link_to_form("Serial No", serial_nos[0]), get_link_to_form("Item", item_code)
			)
		)

	serial_no_link = ",".join(get_link_to_form("Serial No", sn) for sn in serial_nos)

	message = "Serial Nos" if len(serial_nos) > 1 else "Serial No"
	frappe.throw(_("There is no batch found against the {0}: {1}").format(message, serial_no_link))


def make_batch(args):
	if frappe.db.get_value("Item", args.item, "has_batch_no"):
		args.doctype = "Batch"
		return frappe.get_doc(args).insert().name


@frappe.whitelist()
def get_pos_reserved_batch_qty(filters):
	import json

	if isinstance(filters, str):
		filters = json.loads(filters)

	p = frappe.qb.DocType("POS Invoice").as_("p")
	item = frappe.qb.DocType("POS Invoice Item").as_("item")
	sum_qty = frappe.query_builder.functions.Sum(item.qty).as_("qty")

	reserved_batch_qty = (
		frappe.qb.from_(p)
		.from_(item)
		.select(sum_qty)
		.where(
			(p.name == item.parent)
			& (p.consolidated_invoice.isnull())
			& (p.status != "Consolidated")
			& (p.docstatus == 1)
			& (item.docstatus == 1)
			& (item.item_code == filters.get("item_code"))
			& (item.warehouse == filters.get("warehouse"))
			& (item.batch_no == filters.get("batch_no"))
		)
		.run()
	)

	flt_reserved_batch_qty = flt(reserved_batch_qty[0][0])
	return flt_reserved_batch_qty

@frappe.whitelist()
def pick_batches(item_code, warehouse, required_qty, uom=None):
	from erpnext.stock.get_item_details import get_conversion_factor
	"""Pick batches to fulfill required_qty, auto-convert if UOM differs from stock_uom."""
	required_qty = flt(required_qty)
	stock_uom = frappe.get_cached_value("Item", item_code, "stock_uom")

	# Get conversion factor (1 target_uom = X stock_uom)
	conversion_factor = 1.0
	if uom and uom != stock_uom:
		conversion_factor = get_conversion_factor(item_code, uom).get("conversion_factor") or 1.0

	# Convert required qty into stock UOM
	stock_qty_needed = required_qty * conversion_factor

	selected, remaining = [], stock_qty_needed
	for b in get_batches(item_code, warehouse):
		if remaining <= 0:
			break

		available = flt(b["qty"])
		take = min(available, remaining)

		selected.append({
			"batch_id": b["batch_id"],
			"qty": round(take / conversion_factor, 4),   # converted to requested uom
			"actual_qty_conv": round(available / conversion_factor, 4),   # converted to requested uom
			"stock_qty": round(take, 4),                 # quantity in stock uom
			"actual_qty": round(available, 4)            # full available qty before taking
		})

		remaining -= take

	return selected
