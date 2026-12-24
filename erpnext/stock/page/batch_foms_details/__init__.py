import frappe, json
from frappe.utils import datetime, now, get_datetime, flt, getdate, format_datetime, format_date, cint
from erpnext.gp_erp.doctype.foms_integration_settings.foms_integration_settings import FomsAPI,is_enable_integration, get_farm_id
from erpnext.controllers.foms import update_foms_batch as _update_foms_batch, get_wip_warehouse
from frappe.query_builder.functions import IfNull, Sum
LOG_DATA_NAME = "Batch FOMS All Data"
REFF_ID = "FOMS Batch for ERP"
# a smaller difference is only rounding between ERP and FOMS
QTY_TOLERANCE = 0.001

@frappe.whitelist()
def get_data(update=False, filters={}):
	api = FomsAPI()
	filters = frappe._dict( json.loads(filters) )

	log_name = frappe.db.exists("FOMS Data Mapping", {"data_name":LOG_DATA_NAME})
	non_stock_item = [ d.foms_raw_id for d in frappe.db.get_all("Item", {"is_stock_item":0}, ['foms_raw_id']) ]
	if filters.hide_expired:
		non_expired_batch_only = 1
	else:
		non_expired_batch_only = 0

	if not log_name:
		log = frappe.new_doc("FOMS Data Mapping")
		log.data_type = "Batch"
		log.data_name = LOG_DATA_NAME
		log.status = "Mapped"
		log.doc_type = "Batch"
		log.doc_name = "All Batch"
		raw_data = api.get_all_batch(active_batch_only=non_expired_batch_only)
		log.raw_data = json.dumps(raw_data)
		log.insert()
		log_name = log.name
	else:
		log = frappe.get_doc("FOMS Data Mapping", log_name)
	
	if not cint(update) and log_name:
		raw_data = log.get_data()
	else:
		log = frappe.get_doc("FOMS Data Mapping", log_name)
		raw_data = api.get_all_batch(active_batch_only=non_expired_batch_only)
		log.raw_data = json.dumps(raw_data)
		log.last_sync = now()
		log.save()

	# change with escape from WIP wh
	wip_warehouse = get_wip_warehouse()
	erp_batch_all = get_batch_qty_all(wip_warehouse)
	erp_batch = {}
	for d in erp_batch_all:
		if d.name not in erp_batch:
			erp_batch[d.name] = d
		else:
			erp_batch[d.name]["double"] = 1

	data = []

	batch_in_erp = set(frappe.get_all("Batch", pluck="name"))

	for d in raw_data.get("items") or []:
		d = frappe._dict(d)
		d.foms_qty = d.qtyLeft if d.qtyLeft is not None else ""
		d.foms_exp = format_date(d.expiryDate)
		d.batch_no = d.batchRefNo
		if not d.rawMaterialId:
			continue 

		if filters.get('hide_empty') and d.foms_qty == 0:
			continue

		if filters.get('batch_no') and filters.batch_no.lower() not in d.batchRefNo.lower() :
			continue

		if cint(d.rawMaterialId) in non_stock_item:
			continue

		if d.batch_no in erp_batch:
			d.erp_batch_missing = False
			batch = erp_batch.get(d.batch_no)
			d.erp_qty = batch.batch_qty
			d.double = batch.double
			d.erp_exp = format_date(batch.expiry_date)
		elif d.batch_no in batch_in_erp:
			# the batch exists but is used up: zero is a real quantity, not a missing one
			d.erp_batch_missing = False
			d.erp_qty = 0
			d.erp_exp = format_date(frappe.db.get_value("Batch", d.batch_no, "expiry_date", cache=True))
		else:
			d.erp_batch_missing = True
			d.erp_qty = ""
			d.erp_exp = ""
		d.update(get_button_state(d.erp_qty, d.foms_qty))
		data.append(d)
	
	stock_recon = frappe.get_value("Stock Reconciliation", {"reff_id":REFF_ID, "docstatus":0})

	result = {
		"data":data,
		"last_fetch": format_datetime(log.last_sync),
		"stock_recon":stock_recon
	}
	return result

def get_button_state(erp_qty, foms_qty):
	"""An empty quantity ("") means the system does not know the batch, 0 means it has no stock left"""
	erp_missing, foms_missing = erp_qty == "", foms_qty == ""
	if not erp_missing and not foms_missing:
		different = abs(flt(erp_qty) - flt(foms_qty)) >= QTY_TOLERANCE
	else:
		# nothing to copy when the other side has no stock either
		different = abs(flt(erp_qty) + flt(foms_qty)) >= QTY_TOLERANCE

	return {
		"can_update_foms": different and not erp_missing,
		"can_update_erp": different and not foms_missing,
	}

def get_batch_qty_all(escape_warehouse=None, batch_no=None):
	"""Stock per batch and warehouse. Since v15 the batch is in the Serial and Batch Bundle,
	older ledger entries have it in the ledger entry itself."""
	sle = frappe.qb.DocType("Stock Ledger Entry")
	entry = frappe.qb.DocType("Serial and Batch Entry")

	old_style = (
		frappe.qb.from_(sle)
		.select(sle.batch_no.as_("name"), sle.warehouse, Sum(sle.actual_qty).as_("batch_qty"))
		.where((sle.is_cancelled == 0) & (sle.batch_no != ""))
		.groupby(sle.batch_no, sle.warehouse)
	)
	in_bundle = (
		frappe.qb.from_(sle)
		.join(entry)
		.on(entry.parent == sle.serial_and_batch_bundle)
		.select(entry.batch_no.as_("name"), sle.warehouse, Sum(entry.qty).as_("batch_qty"))
		.where((sle.is_cancelled == 0) & (IfNull(sle.batch_no, "") == "") & (entry.batch_no != ""))
		.groupby(entry.batch_no, sle.warehouse)
	)
	if escape_warehouse:
		old_style = old_style.where(sle.warehouse.notin(escape_warehouse))
		in_bundle = in_bundle.where(sle.warehouse.notin(escape_warehouse))
	if batch_no:
		old_style = old_style.where(sle.batch_no == batch_no)
		in_bundle = in_bundle.where(entry.batch_no == batch_no)

	total = {}
	for d in old_style.run(as_dict=1) + in_bundle.run(as_dict=1):
		key = (d.name, d.warehouse)
		total[key] = total.get(key, 0) + flt(d.batch_qty)

	expiry = dict(frappe.get_all("Batch", {"name": batch_no} if batch_no else {}, ["name", "expiry_date"], as_list=1))
	return [
		frappe._dict(name=name, warehouse=warehouse, batch_qty=flt(qty, 6), expiry_date=expiry.get(name))
		for (name, warehouse), qty in total.items()
		if flt(qty, 6)
	]

@frappe.whitelist()
def update_foms_batch(batch_no, batch_id, warehouseID, qty):
	item_code = frappe.get_value("Batch", batch_no, "item")
	if not item_code:
		return {"error": f"Batch {batch_no} is not found in ERP"}

	if not cint(frappe.db.get_single_value("FOMS Integration Settings", "sync_sle")):
		return {"error": "Batch is not updated: 'Sync SLE' is disabled in FOMS Integration Settings"}

	# ignore WIP warehouse
	batch_qty = get_batch_qty_all(get_wip_warehouse(), batch_no)
	if len(batch_qty) > 1:
		return {
			"error":f"Multiple warehouse found for Batch {batch_no}, please resolve manually",
			"report_filter":{
				"batch_no":batch_no,
				"item_code":item_code
			}
		}

	# without stock in ERP the batch stays in the warehouse known by FOMS
	if batch_qty:
		warehouseID = frappe.get_value("Warehouse", batch_qty[0].warehouse, "foms_id")

	return _update_foms_batch(batch_no, item_code, warehouseID, qty, batch_id=batch_id)

@frappe.whitelist()
def update_erp_batch(batch_no,batch_id="",item_id="",warehouseID="",qty=0,expired_date="", stock_recon="",exp=""):
	if not batch_no:
		return {"error":"Batch number unknown"}
	
	# create batch
	# add batch
	if expired_date:
		expired_date = getdate(expired_date)
	
	exists = stock_recon or frappe.get_value("Stock Reconciliation", {"reff_id":REFF_ID, "docstatus":0})
	if not exists:
		doc = frappe.new_doc("Stock Reconciliation")
	else:
		doc = frappe.get_doc("Stock Reconciliation", exists)

	item_code = frappe.get_value("Batch", batch_no, "item")
	if not item_code:
		item_code = frappe.get_value("Item", {"foms_raw_id":item_id})
		if not item_code:
			return {"error":f"Missing Raw material with FOMS ID {item_id}"}
		
		batch = frappe.new_doc("Batch")
		batch.item = item_code
		batch.batch_id = batch_no
		batch.foms_id = batch_id
		batch.expired_date = expired_date
		batch.insert()
		# can create new batch if item are exists
	
	row_exists = doc.get("items", {"batch_no":batch_no})
	if row_exists:
		row = row_exists[0]
	else:
		row = doc.append("items")

	warehouse = frappe.get_value("Warehouse",{"foms_id": warehouseID})

	if not warehouse:
		return {"error":f"Missing warehouse with FOMS ID {warehouseID}"}

	row.batch_no = batch_no
	row.use_serial_batch_fields = 1
	row.item_code = item_code
	row.warehouse = warehouse
	row.qty = qty
	doc.reff_id = REFF_ID
	doc.purpose = "Stock Reconciliation"
	doc.save()

	return {
		"stock_recon":doc.name,
		"batchRefNo":batch_no,
		"qty":qty,
		"id":batch_id,
		"expired_date":expired_date
	}

	