import frappe, json, erpnext, math, random, time
from six import string_types
from frappe.utils import flt, now_datetime, cint, getdate, cstr, get_datetime, add_days, nowtime, today
from erpnext.controllers.foms import (
	create_bom_products, 
	get_bom_for_work_order, 
	get_foms_settings,
	create_work_order as _create_work_order,
	OPERATION_MAP_NAME,
	get_raw_item_foms,
	get_uom,
	create_raw_material as _create_raw_material,
	create_products as _create_products,
	create_delivery_order as _create_delivery_order,
	get_operation_map_name,
	create_finish_goods_stock as _create_finish_goods_stock,
	create_packaging, update_so_working, create_do_based_on_work_order,
	get_cost_center,
	get_previous_operation
)
from erpnext.stock.stock_ledger import get_valuation_rate
from frappe import _
from erpnext.manufacturing.doctype.job_card.job_card import make_stock_entry as make_stock_entry_jc, make_time_log
from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry as make_stock_entry_wo, create_job_card
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_return
from frappe.model.workflow import apply_workflow
from erpnext.stock.doctype.batch.batch import get_batch_no
from erpnext.gp_erp.controllers.stock.batch import get_available_batch
from erpnext.stock.serial_batch_bundle import get_batch_nos
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from frappe.utils.file_manager import save_file, save_url
from erpnext.foms.doctype.foms_data_mapping.foms_data_mapping import create_foms_data, update_data_result, make_in_progress, enqueue_foms_job, mark_failed, is_in_progress, should_run_now, reclaim_stale_in_progress
from contextlib import contextmanager
from datetime import datetime, timedelta
from erpnext.stock.utils import get_default_warehouse
from erpnext.stock.stock_ledger import get_valuation_rate
from erpnext.gp_erp.controllers.setup.company import switch_to_company_admin
from erpnext.stock.doctype.batch.batch import get_batch_qty, make_batch
from erpnext.gp_erp.doctype.request.request import (
	_get_forecast_settings,
	_resolve_item,
	_resolve_customer,
	_resolve_packaging,
	_get_item_price,
	create_or_update_forecast_request,
	get_lead_time_by_custom_names
)

PRECISION_FACTOR = 4
STOCK_TOLERANCE = 0.001

def get_data(data):
	if isinstance(data, string_types):
		data = json.loads(data)

	if type(data) == dict:
		data = frappe._dict(data)

	return data

@frappe.whitelist()
def update_item_safety_stock(item_code: str, safety_stock, company):
	"""Update Item.safety_stock given `item_code` and `safety_stock`.

	Args:
		item_code (str): The Item code (Item name).
		safety_stock (Any): New safety stock value (number-like).

	Returns:
		Dict with updated values.
	"""
	if not item_code:
		frappe.throw("item_code is required")

	if not frappe.db.exists("Item", item_code):
		frappe.throw(_(f"Item {item_code} not found"), frappe.DoesNotExistError)

	# coerce to float and validate non-negative
	try:
		new_val = flt(safety_stock)
	except Exception:
		frappe.throw("safety_stock must be a number")

	# Update the field
	frappe.db.set_value("Item", item_code, "safety_stock", new_val)

	# Also sync with reorder system:
	# - If Item has any reorder rows, update their reorder level to match safety stock
	# - If no reorder rows exist, set minimum order qty to 100
	reorder_rows = frappe.get_all(
		"Item Reorder",
		filters={"parent": item_code, "material_request_type":"Purchase"},
		pluck="name",
	)

	if reorder_rows:
		for row_name in reorder_rows:
			frappe.db.set_value("Item Reorder", row_name, "warehouse_reorder_level", new_val)
			break

		result = {
			"item_code": item_code,
			"safety_stock": new_val,
			"reorder_row_created": False,
			"updated": True,
		}
	else:
		data = frappe.db.sql("""
			SELECT
				sle.posting_date,
				sle.posting_time,
				sle.item_code,
				sle.warehouse,
				sle.actual_qty AS qty_in,
				sle.qty_after_transaction AS balance_after,
				sle.voucher_no AS purchase_receipt,
				pr.supplier,
				pr.supplier_name
			FROM
				`tabStock Ledger Entry` sle
			JOIN
				`tabPurchase Receipt` pr
					ON sle.voucher_type = 'Purchase Receipt'
					AND sle.voucher_no = pr.name
			WHERE
				sle.item_code = %s
				AND pr.company = %s
				AND sle.actual_qty > 0
				AND sle.voucher_type = 'Purchase Receipt'
			ORDER BY
				sle.posting_date DESC,
				sle.posting_time DESC
			LIMIT 1
		""", (item_code, company), as_dict=1)
		if data:
			data = data[0]
		else:
			data = {}

		item_doc = frappe.get_doc("Item", item_code)
		warehouse = data.get("warehouse")
		if not warehouse:
			warehouse = get_default_warehouse(item_code, company)
		
		pic = frappe.db.get_value("Part Number Details", {"code":item_code}, "pic")
		if not pic:
			pic = frappe.db.get_value("Part Number Details", {
				"material_group":item_doc.material_group, "pic": ['is', 'Set']
			}, "pic")

		if not pic or not warehouse:
			frappe.throw("PIC or Warehouse is missing")  

		else:
			# Create a default reorder row with reorder level and qty
			item_doc.append("reorder_levels", {
				"warehouse": warehouse,
				"warehouse_reorder_level": new_val,
				"warehouse_reorder_qty": flt(data.get("qty_in")) or new_val*2, # default 2 times from stock level
				"material_request_type": "Purchase",
				"pic": pic
			})
			item_doc.save()
			result = {
				"item_code": item_code,
				"safety_stock": new_val,
				"reorder_row_created": True,
				"reorder_qty": 100,
				"updated": True,
			}

	return result

def save_log(doctype, data_name, raw_data, reopen=False, now=False, endpoint=""):
	if frappe.conf.testing_site:
		now = 1
		
	for attempt in range(5):
		log = frappe.enqueue("erpnext.foms.doctype.foms_data_mapping.foms_data_mapping.create_foms_data",
			data_type=doctype, 
			data_name=data_name,
			raw=raw_data,
			reopen=reopen,
			now=now,
			endpoint=endpoint
		)
		if not (now and log and log.flags.save_conflict):
			return log
		# the log is the first write of a request, so start again with a fresh read
		frappe.db.rollback()

	raise frappe.QueryDeadlockError(f"FOMS log {data_name} is still being written by other requests")

def update_log(doctype, data_name, result_doctype, result, now=False, name_id=None):
	if now:
		update_data_result(
			data_type=doctype, 
			data_name=data_name,
			result_name=result,
			result_doctype=result_doctype,
			name_id=name_id
		)
	else:
		return frappe.enqueue("erpnext.foms.doctype.foms_data_mapping.foms_data_mapping.update_data_result",
			data_type=doctype, 
			data_name=data_name,
			result_name=result,
			result_doctype=result_doctype,
			name_id=name_id
		)

@frappe.whitelist()
def ping_data(data):
	print(data)
	data = get_data(data)
	if data.create_log == 1:
		save_log("TEST", "test", data, endpoint="ping_data")
		update_log("TEST", "test", "DOC TEST", "oke")

	return data

@frappe.whitelist()
def create_bom(data):
	data = get_data(data)
		
	product_id = data.get("productID")
	submit = get_foms_settings("auto_submit_bom")

	item = frappe.get_value("Item", {"foms_product_id":product_id})
	version = data.get("productVersionName")
	data_name = f"BOM {item} {version}"
	save_log("BOM", data_name, {"data":data}, endpoint="create_bom")
	result = create_bom_products(data, product_id, submit=submit)
	update_log("BOM", data_name, "BOM", result)
	return {"ERPBomId":result}

@frappe.whitelist()
def create_work_order(fomsWorkOrderID, fomsLotID, productID, salesOrderNo, qty, gross_weight, uom, submit=False, company="",
					  repeatHarvestGroupID=None, parentProductID=None, harvestSequence=None, harvestDate=None):
	if not company:
		company = erpnext.get_default_company()

	switch_to_company_admin(company)

	data_name = f"Work Order {fomsLotID}"
	save_log("Work Order", data_name, {
		"fomsWorkOrderID":fomsWorkOrderID, 
		"fomsLotID":fomsLotID, 
		"productID":productID, 
		"salesOrderNo":salesOrderNo, 
		"qty":qty, 
		"uom":uom, 
		"gross_weight":gross_weight,
		"submit":submit,
		"company":company,
		"repeatHarvestGroupID":repeatHarvestGroupID,
		"parentProductID":parentProductID,
		"harvestSequence":harvestSequence,
		"harvestDate":harvestDate
	}, endpoint="create_work_order")

	submit = get_foms_settings("auto_submit_work_order") or submit
	item_code = frappe.get_value("Item", {"foms_product_id":productID})
	if not item_code or productID==0:
		frappe.throw(_(f"Missing Item with Product ID {productID}"), frappe.DoesNotExistError)

	bom_no = get_bom_for_work_order(item_code)
	if not bom_no:
		frappe.throw(_(f"Missing BOM for {item_code}"), frappe.DoesNotExistError)

	qty = flt(qty) or 1
	log = frappe._dict({
		"workOrderNo":fomsWorkOrderID,
		"lotId":fomsLotID,
		"sales_order_no":salesOrderNo
	})

	doc = retry_on_conflict(_create_work_order, log, item_code, bom_no, qty, gross_weight, submit, return_doc=1, args={
		"use_rate_from_bom":0
	}, company=company,
		repeatHarvestGroupID=cint(repeatHarvestGroupID) if repeatHarvestGroupID else None,
		parentProductID=cint(parentProductID) if parentProductID else None,
		harvestSequence=cint(harvestSequence) if harvestSequence is not None else None,
		harvestDate=harvestDate
	)
	# seeding_jc = frappe.get_value("Job Card", {"work_order":doc.name, "status":"Open", "operation":OPERATION_MAP_NAME.get(1)})
	# transplanting_jc = frappe.get_value("Job Card", {"work_order":doc.name, "status":"Open", "operation":OPERATION_MAP_NAME.get(2)})
	# harvesting_jc = frappe.get_value("Job Card", {"work_order":doc.name, "status":"Open", "operation":OPERATION_MAP_NAME.get(3)})
	
	res = {
		"ERPWorkOrderID":doc.name,
		"ERPBOMId":doc.bom_no
	}

	update_log("Work Order", data_name, "Work Order", doc.name)

	return res

@frappe.whitelist()
def update_qty_after_finish(erpWorkOrderID, batch_id, new_qty, submit=1, posting_date="", posting_time="", remark=""):
	# warehouse finish goods
	company = frappe.get_value("Work Order", erpWorkOrderID, "company")
	wh_name = frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse")
	item = frappe.get_value("Batch", batch_id, "item")
	posting_date = posting_date or today()
	posting_time = posting_time or nowtime()
	if not item:
		return {"result": False, "error": "Batch ID Not Found!"}
	
	# Siapkan dokumen utama
	sr = frappe.get_doc({
		"doctype": "Stock Reconciliation",
		"company": company,
		"posting_date": posting_date,
		"posting_time": posting_time,
		"purpose": "Stock Reconciliation",
		"remarks": remark or "Auto Stock Reconciliation via custom script",
	})

	# Tambahkan baris items
	child = sr.append("items", {})
	child.item_code = item
	child.warehouse = wh_name
	child.qty = new_qty
	child.batch_no = batch_id
	sr.reff_id = erpWorkOrderID

	# Simpan & submit
	sr.insert(ignore_permissions=True)

	if submit:
		sr.submit()

	return {"result":True}

@frappe.whitelist()
def start_work_order(erpWorkOrderID="", ERPWorkOrderID=""):
	erpWorkOrderID = erpWorkOrderID or ERPWorkOrderID
	work_order_name = frappe.db.get_value("Work Order", erpWorkOrderID)

	if not work_order_name:
		frappe.throw(_(f"Work Order {erpWorkOrderID} not found!"), frappe.DoesNotExistError)

	doc = frappe.get_doc("Work Order", work_order_name)

	transfer_material = doc.qty - doc.material_transferred_for_manufacturing
	if transfer_material:
		se_doc = make_stock_entry_wo(doc.name, 'Material Transfer for Manufacture', transfer_material)
		se_doc.submit()	

def get_item_overide():
	settings = frappe.get_doc("FOMS Integration Settings")
	overide_map = {}
	for d in settings.get("item_conversion"):
		if cint(d.enable):
			overide_map[d.from_item] = {
				"cf":d.conversion_factor,
				"item":d.to_item,
				"uom":d.from_uom
			}
	return overide_map

def get_uom_overide(reverse=False):
	settings = frappe.get_doc("FOMS Integration Settings")
	overide_map = {}
	for d in settings.get("uom_conversion"):
		if cint(d.enable):
			if not reverse:
				overide_map[(d.item_code, d.from_uom)] = {
					"cf":d.conversion_factor,
					"uom":d.to_uom
				}
			else:
				cf = 1/ flt(d.conversion_factor)
				overide_map[(d.item_code, d.to_uom)] = {
					"cf": cf,
					"uom":d.from_uom
				}
	return overide_map


def make_stock_entry_with_materials(wo_doc, job_card_name, materials, wip_warehouse, operation_name, percentage=100, cur_percent=100, global_percent=100, company=""):
	missing_warehouses = []
	override_items = get_item_overide()
	company = company or erpnext.get_default_company()
	cost_center = get_cost_center(operation_name, company)

	# Create stock entry
	se = make_stock_entry_jc(job_card_name)
	se.stock_entry_type_view = get_stock_entry_type(operation_name)
	se.items = []
	se.fg_completed_qty = wo_doc.qty * flt(global_percent)/100

	# Load BOM for item costing
	bom = frappe.get_doc("BOM", se.bom_no)

	for d in materials:
		d = frappe._dict(d)
		source_warehouse = frappe.get_value("Warehouse", {"foms_id": cint(d.sourceWarehouseId)}, debug=0)
		if not source_warehouse:
			missing_warehouses.append(d.sourceWarehouseRefNo)
			continue

		item_code = frappe.get_value("Item", {"foms_raw_id": cstr(d.rawMaterialId)}) or d.rawMaterialRefNo
		uom = get_uom(d.uom)
		qty = flt(d.qty)

		# Handle override item
		is_override = False
		original_item = None
		if item_code in override_items:
			is_override = True
			override = override_items[item_code]
			uom = override['uom']
			original_item = item_code
			item_code = override['item']
			qty = qty  # can apply conversion rate here if needed

		# Round qty if needed
		if uom == 'Unit':
			qty = round(qty)

		# Auto get batch for override items
		batch_no = d.rawMaterialBatchRefNo
		if is_override:
			batch_no = get_batch_no(item_code, source_warehouse, qty)

		qty = flt(qty, PRECISION_FACTOR, floor=True)
		# validate qty based on tolerance
		actual_qty = get_batch_qty(batch_no, source_warehouse)
		if abs(qty - actual_qty) < STOCK_TOLERANCE:
			qty = actual_qty
		else:
			# throw qty not enough
			if qty > actual_qty:
				frappe.throw(_(f"Not enough stock for item {item_code} in warehouse {source_warehouse}. Required: {qty}, Available: {actual_qty}"))

		# Add item row to stock entry
		row = se.append("items")
		row.item_code = item_code
		row.original_item = original_item if is_override else None
		row.s_warehouse = source_warehouse
		row.t_warehouse = wip_warehouse
		row.qty = qty
		row.uom = uom
		row.batch_no = batch_no
		row.cost_center = cost_center
		row.set_basic_rate_manually = 1

		# Fetch rate from BOM
		row.basic_rate = 0
		for m in wo_doc.get("required_items"):
			if (m.item_code == item_code or m.item_code == original_item) and m.operation == operation_name:
				row.basic_rate = m.rate
				break

	# Add packaging items if operation is Harvesting
	if se.operation == "Harvesting":
		packaging_cost_center = frappe.get_value("Company", se.company, "cost_center_for_packing")
		used = {}
		for d in wo_doc.required_items:
			if not d.is_packaging:
				continue

			# Find batch with required qty
			# less what the rows above already take from that batch
			batch_info = [
				b
				for b in get_available_batch(d.item_code, d.required_qty)
				if b.qty - used.get((b.warehouse, b.batch_id), 0) >= flt(d.required_qty)
			]
			if not batch_info:
				continue  # skip if not available
			batch_key = (batch_info[0].warehouse, batch_info[0].batch_id)
			used[batch_key] = used.get(batch_key, 0) + flt(d.required_qty)

			pack_row = se.append("items")
			pack_row.item_code = d.item_code
			pack_row.s_warehouse = batch_info[0].get("warehouse")
			pack_row.batch_no = batch_info[0].get("batch_id")
			pack_row.t_warehouse = wip_warehouse
			pack_row.cost_center = packaging_cost_center
			pack_row.qty = cint(d.required_qty * global_percent/100)
			pack_row.uom = d.uom
			pack_row.basic_rate = d.rate
			pack_row.set_basic_rate_manually = 1

	# Raise error if any warehouse not found
	if missing_warehouses:
		frappe.throw(f"Warehouse not found: {', '.join(set(missing_warehouses))}")

	# Manpower and utilities are not booked per operation. They are booked once,
	# on the saleable qty, when the Work Order is finished:
	# see add_rate_card_additional_costs()
	se.additional_costs = []

	se.set_rate_for_outgoing_items()
	se.set_expense_account()
	return se


def get_stock_entry_type(operation):
	if operation == "Seeding":
		return "Seeding Transfer"
	elif operation == "Transplanting":
		return "Transplanting Transfer"
	elif operation == "Harvesting":
		return "Harvesting Transfer"
	else:
		return "Harvesting Finished Goods"

@frappe.whitelist()
def update_work_order_operation_status(operationNo, percentage=0, rawMaterials=[], ERPWorkOrderID="", erpWorkOrderID="", now=False):
	ERPWorkOrderID = ERPWorkOrderID or erpWorkOrderID
	percentage = flt(percentage)
	rawMaterials = get_data(rawMaterials)
	data_name = f"Operation {operationNo} Work Order {ERPWorkOrderID}"
	log_res = save_log("Work Order", data_name, {
		"ERPWorkOrderID":ERPWorkOrderID, 
		"operationNo":operationNo, 
		"percentage":percentage, 
		"rawMaterials":rawMaterials, 
		"now": cint(now)
	}, now=1, endpoint="update_work_order_operation_status")

	if log_res.status != "Unknown":
		return
	
	if cint(get_foms_settings("disable_woirk_order_operation_update")):
		return {
			"result": False,
			"percentage": 0,
			"error":"Temporary disabled"
		}
	
	data_name = f"Operation {operationNo} Work Order {ERPWorkOrderID}"
	operationName = OPERATION_MAP_NAME.get( cint(operationNo) )
	work_order_name = frappe.db.get_value("Work Order", ERPWorkOrderID)
	if not work_order_name:
		frappe.throw(_(f"Missing Work Order no {ERPWorkOrderID}"))
		
	temp = frappe.db.get_value("Job Card", {
		"work_order":work_order_name,
		"operation": operationName,
		"docstatus":["!=", 2]
	}, ['name', 'docstatus'], cache=False , as_dict=1) or {}

	job_card_name = temp.get("name")

	if temp.get("docstatus") == 1:
		update_log("Work Order", data_name, "Job Card", temp.get("name"))
		return {
			"result": True,
			"percentage": percentage,
			"message": "Already updated"
		}
	
	wip_warehouse = frappe.get_value("Job Card", job_card_name, "wip_warehouse")

	# create stock entry
	if job_card_name and frappe.db.get_value("Stock Entry", {"job_card": job_card_name, "docstatus":1}, cache=False, debug=0):
		update_log("Work Order", data_name, "Job Card", temp.get("name"))
		return {
			"result": True,
			"percentage": percentage,
			"message": "Already updated (se)"
		}

	handler_kwargs = {
		"log_name": log_res.name,
		"ERPWorkOrderID": ERPWorkOrderID,
		"operationNo": operationNo,
		"percentage": percentage,
		"rawMaterials": rawMaterials,
	}
	if should_run_now(now):
		return post_work_order_operation(**handler_kwargs)

	# Accept the request immediately and let a worker post it. When that fails the log is
	# Failed and the scheduler (run_pending_harvesting_transfer) tries again.
	enqueue_foms_job(
		method="erpnext.controllers.erp_api.post_work_order_operation",
		log_name=log_res.name,
		handler_kwargs=handler_kwargs,
	)
	return {
		"result": True,
		"percentage": percentage,
		"message": "Queued",
	}

def post_work_order_operation(log_name, ERPWorkOrderID, operationNo, percentage, rawMaterials):
	return run_foms_posting(
		_update_work_order_operation_status,
		log_name,
		log_name=log_name,
		ERPWorkOrderID=ERPWorkOrderID,
		operationNo=operationNo,
		percentage=percentage,
		rawMaterials=rawMaterials,
	)

def post_work_order_finish_goods(log_name, **kwargs):
	return run_foms_posting(_submit_work_order_finish_goods, log_name, log_name=log_name, **kwargs)

@contextmanager
def foms_stock_queue(timeout=30):
	"""Let FOMS postings that change stock take turns. Lots use the same materials, and the
	database refuses a write when another lot changed the same stock in the meantime. After
	the timeout the posting continues without its turn; the retry then handles a conflict."""
	name = f"foms-stock-{frappe.conf.db_name}"[:64]
	frappe.db.commit() # the turn must start with a fresh read
	locked = frappe.db.sql("select get_lock(%s, %s)", (name, timeout))[0][0]
	try:
		yield
	finally:
		if locked:
			frappe.db.sql("select release_lock(%s)", name)

def retry_on_conflict(method, *args, max_attempts=5, **kwargs):
	"""Run and commit. Run again from a fresh read when another transaction changed the same
	records at the same moment."""
	for attempt in range(1, max_attempts + 1):
		try:
			with foms_stock_queue():
				try:
					result = method(*args, **kwargs)
					frappe.db.commit()
					return result
				except Exception:
					frappe.db.rollback() # before the next lot gets its turn
					raise
		except frappe.QueryDeadlockError:
			if attempt == max_attempts:
				raise
			time.sleep(random.uniform(0.1, 0.5) * attempt)

def run_foms_posting(method, foms_log, max_attempts=5, **kwargs):
	"""Run one FOMS posting in its own transaction. Lots that use the same materials at the same
	moment conflict in the database: post again from a fresh read. Anything else that is not
	posted marks the log Failed, because a log that stays In Progress is ignored by the next
	call from FOMS and by the scheduler."""
	def post():
		result = method(**kwargs)
		if result and result.get("result") is False:
			mark_failed(foms_log, error_message=result.get("error"))
		return result

	try:
		return retry_on_conflict(post, max_attempts=max_attempts)
	except Exception as e:
		mark_failed(foms_log, error_message=str(e), commit=True)
		raise

from erpnext.manufacturing.doctype.work_order.work_order import close_work_order, make_scrap_materials
def _update_work_order_operation_status(log_name, ERPWorkOrderID, operationNo, percentage, rawMaterials):
	operationNo = cint(operationNo)
	operationName = OPERATION_MAP_NAME.get(operationNo)
	work_order_name = frappe.db.get_value("Work Order", ERPWorkOrderID)
	company = frappe.db.get_value("Work Order", ERPWorkOrderID, "company")
	data_name = f"Operation {operationNo} Work Order {ERPWorkOrderID}"
	log = frappe.get_doc("FOMS Data Mapping", log_name)

	# skip before operation 3 has done
	operation_2_status = frappe.db.get_value("Stock Entry", {
		"work_order":work_order_name,
		"operation": OPERATION_MAP_NAME.get(2),
		"docstatus":1
	})
	if operationNo == 3  and not operation_2_status:
		return {
			"result":False,
			"error":"Operation 2 should be complete first."
		}

	switch_to_company_admin(company)

	# Check if a job card has been created
	existing_jc = frappe.db.get_value("Job Card", {
		"work_order": work_order_name,
		"operation": operationName,
		"docstatus": 1
	}, ["name"], as_dict=1)

	if existing_jc:
		update_log("Work Order", data_name, "Job Card", existing_jc.name)
		return {
			"result": True,
			"percentage": percentage,
			"message": "Already updated (se)"
		}

	# Skip if the mapping status is not Unknown
	if log.status == "Mapped":
		return

	make_in_progress(log.name, commit=1)

	# FOMS can send the same operation twice at the same moment: wait for the other call,
	# then read the latest Job Card so the materials are issued only once
	frappe.db.get_value("Work Order", work_order_name, "name", for_update=True)
	existing_jc = frappe.db.get_value("Job Card", {
		"work_order": work_order_name,
		"operation": operationName,
		"docstatus": 1
	}, "name", for_update=True)
	if existing_jc:
		update_log("Work Order", data_name, "Job Card", existing_jc, name_id=log.name)
		return {
			"result": True,
			"percentage": percentage,
			"message": "Already updated (se)"
		}

	# Handle full cancellation (100% scrap)
	if percentage == 0:
		close_work_order(work_order=work_order_name, status="Closed")
		se = make_scrap_materials(work_order_name, 100)
		se.save()
		se.submit()
		update_log("Work Order", data_name, "Stock Entry", se.name)
		update_log("Work Order", f"Cancel Operation {operationNo} Work Order {ERPWorkOrderID}", "Stock Entry", se.name)
		return {
			"result": True,
			"percentage": percentage,
			"close": 1
		}

	# Get the work order document
	wo_doc = frappe.get_doc("Work Order", work_order_name)
	prev_qty = get_previous_qty(work_order_name, operationName)
	global_percent = prev_qty/wo_doc.qty * 100 * percentage/100

	# Create a job card
	for d in wo_doc.operations:
		if d.operation == operationName:
			operation_row = d.as_dict()
			operation_row.job_card_qty = wo_doc.qty
			job_card_doc = create_job_card(wo_doc, operation_row, False, True)
			break
	else:
		frappe.throw(f"Operation {operationName} not found in Work Order.")

	# Scrap material for the remainder (if <100%)
	if percentage < 100:
		scrap_doc = make_scrap_materials(work_order_name, percentage=(100 - percentage))
		scrap_doc.save()
		scrap_doc.submit()

	job_card_name = job_card_doc.name
	wip_warehouse = job_card_doc.wip_warehouse

	# Make stock entry according to percentage
	se_doc = make_stock_entry_with_materials(
		wo_doc, 
		job_card_name,
		rawMaterials,
		wip_warehouse,
		operationName,
		percentage=100,
		cur_percent=percentage,
		global_percent=global_percent
	)
	se_doc.save()
	se_doc.submit()

	# Start and complete job cards if necessary.
	job_card = frappe.get_doc("Job Card", job_card_name)
	job_card.for_quantity = wo_doc.qty * flt(global_percent)/100

	if not job_card.job_started:
		start_args = frappe._dict({
			"job_card_id": job_card.name,
			"start_time": now_datetime()
		})
		job_card.validate_sequence_id()
		job_card.add_time_log(start_args)
		job_card.started_time = now_datetime()
		job_card.job_started = 1

	complete_args = frappe._dict({
		"job_card_id": job_card.name,
		"complete_time": now_datetime(),
		"completed_qty": job_card.for_quantity
	})
	job_card.validate_sequence_id()
	job_card.add_time_log(complete_args)
	job_card.save()
	job_card.submit()

	update_log("Work Order", data_name, "Job Card", job_card.name, log_name)
	return {
		"result": True,
		"percentage": percentage
	}

def get_previous_qty(work_order, cur_operation):
	# get valid qty after do partially etc
	# if not any previous, so use WO qty itself
	prev_opr = get_previous_operation(cur_operation)
	temp = frappe.db.sql("""
		SELECT 
			se.purpose,
			SUM(se.fg_completed_qty) AS qty,
			wo.qty AS wo_qty,
			se.is_return,
			se.operation
		FROM
			`tabWork Order` wo
				LEFT JOIN
			`tabStock Entry` se ON se.work_order = wo.name
				AND se.docstatus = 1
				AND se.is_return = 0
				AND IFNULL(se.operation, '') = %s
				AND se.purpose = 'Material Transfer for Manufacture'
		WHERE
			wo.name = %s
	""",(prev_opr, work_order), as_dict=1)
	if temp:
		return temp[0].qty or temp[0].wo_qty
	else:
		return 0

def run_pending_harvesting_transfer():
	now_time = get_datetime()
	end_range = now_time - timedelta(minutes=5)
	old_month = now_time - timedelta(days=30)

	# release logs stuck In Progress (worker crash / lost job) so they get retried
	reclaim_stale_in_progress(stale_minutes=30)

	# save traceback and print after end of looping
	errors = []

	data = frappe.db.sql("select name,data_name, raw_data from `tabFOMS Data Mapping` where status in ('Unknown', 'Failed') and data_type = 'Work Order' and created_on between %s and %s ", (old_month, end_range), as_dict=1)
	for d in data:
		data = json.loads(d.raw_data)

		if not data.get('ERPWorkOrderID'):
			continue

		if "Operation 3" in d.data_name:
			try:
				post_work_order_operation(
					log_name=d.name,
					ERPWorkOrderID=data.get('ERPWorkOrderID'), 
					operationNo=flt(data.get('operationNo')), 
					percentage=flt(data.get('percentage')), 
					rawMaterials=data.get('rawMaterials'),
				)
			except Exception as e:
				errors.append({
					"data_name": d.data_name,
					"error": str(e),
					"traceback": frappe.get_traceback()
				})
	if errors:
		frappe.log_error(message=json.dumps(errors), title="Error in scheduled harvesting transfer")
		err_msg = "\n".join([f"{e['data_name']}:\n{e['error']}\n{e['traceback']}" for e in errors])
		frappe.throw(_(f"Errors occurred during scheduled harvesting transfer:\n{err_msg}"))	
		
@frappe.whitelist()
def submit_work_order_finish_goods(erpWorkOrderID, packets=0, qty=0, expiryDate="", draft=False, now=False):
	data_name = f"Finish Work Order {erpWorkOrderID}"
	if not packets and not qty:
		frappe.throw("Number of Packets or Qty must be set")

	# overwrite expiry date +1 as FOMS still using when batch written to the date but erp expired at the date
	expiryDate = add_days( getdate(expiryDate), 1)

	log_data = {
		"erpWorkOrderID": erpWorkOrderID,
		"qty": qty,
		"packets": packets,
		"expiryDate": expiryDate,
		"draft":cint(draft),
		"now":cint(draft),
	}

	if now:
		log_data['now'] = now

	# a worker is already processing this request: ignore the duplicate call
	if is_in_progress("Work Order", data_name):
		return {
			"result": True,
			"message": "In Progress",
		}

	# saved now, the worker and the scheduler need the log
	log = save_log("Work Order", data_name, log_data, reopen=1, now=1, endpoint="submit_work_order_finish_goods")
	frappe.db.commit()

	handler_kwargs = {
		"erpWorkOrderID": erpWorkOrderID,
		"packets": packets,
		"qty": qty,
		"expiryDate": expiryDate,
		"draft": draft,
		"log_name": log.name,
	}
	if should_run_now(now):
		return post_work_order_finish_goods(**handler_kwargs)

	# When the worker fails the log is Failed and the scheduler (run_pending_harvesting) tries again
	enqueue_foms_job(
		method="erpnext.controllers.erp_api.post_work_order_finish_goods",
		log_name=log.name,
		handler_kwargs=handler_kwargs,
	)
	return {
		"result": True,
		"message": "Queued",
	}

def get_saleable_qty(se_doc):
	"""Net saleable qty = sum of finished-good rows going into a stock
	warehouse (is_finished_item, has t_warehouse). Excludes process-loss /
	scrap rows (is_process_loss / is_scrap_item)."""
	qty = 0
	for d in se_doc.get("items"):
		if (
			d.is_finished_item
			and d.t_warehouse
			and not d.get("is_process_loss")
			and not d.get("is_scrap_item")
		):
			qty += flt(d.qty)
	return qty


def add_rate_card_additional_costs(se_doc, wo_doc, qty):
	"""Append manpower + utilities as additional costs on the finish
	Manufacture entry, so the cost is capitalised into the finished-good
	valuation and posted to GL.

	Rates come from the Harvesting row of the Work Order operations table
	(wages_cost -> manpower, electrical_cost -> utilities), per kg;
	amount = saleable qty * rate. No Harvesting row means no additional cost.
	Expense accounts come from the item's Rate Card (expense_for_manpower /
	expense_for_utilities). Rows with a missing account or zero amount are
	skipped.
	"""
	rate_card = frappe.db.get_value("Item", wo_doc.production_item, "rate_card")
	if not rate_card:
		return

	rc = frappe.get_doc("Rate Card", rate_card)
	detail = None
	for d in wo_doc.get("operations"):
		if d.operation == "Harvesting":
			detail = d
			break
	if not detail:
		return

	# qty is the net saleable qty (finished-good rows); do not fall back to
	# wo_doc.qty which is the gross/initiated qty
	produced_qty = flt(qty)
	if produced_qty <= 0:
		return
	# manpower/utilities are production costs; prefer the production cost
	# center, then fall back to packing / company default so the P&L expense
	# GL legs always have a cost center
	cost_center = (
		frappe.get_value("Company", se_doc.company, "cost_center_for_production")
		or frappe.get_value("Company", se_doc.company, "cost_center_for_packing")
		or frappe.get_value("Company", se_doc.company, "cost_center")
	)

	# the additional-cost GL legs are posted against the finished-good item
	# row's cost center (see stock_entry.get_gl_entries), so make sure every
	# incoming (t_warehouse) row carries one for the P&L expense accounts.
	# Assign unconditionally: validate_cost_center() during save only
	# overwrites from the account default when that account has one, otherwise
	# it keeps this value.
	if cost_center:
		for d in se_doc.get("items"):
			if d.t_warehouse:
				d.cost_center = cost_center

	cost_rows = [
		(flt(detail.wages_cost), rc.expense_for_manpower, "Manpower (Rate Card)"),
		(flt(detail.electrical_cost), rc.expense_for_utilities, "Utilities (Rate Card)"),
	]

	for rate, account, description in cost_rows:
		amount = flt(rate) * produced_qty
		if amount <= 0:
			continue
		if not account:
			frappe.msgprint(
				_("Rate Card {0}: missing expense account for {1}, skipping additional cost").format(
					rc.name, description
				)
			)
			continue

		row = se_doc.append("additional_costs")
		row.expense_account = account
		row.description = description
		row.amount = amount
		if cost_center:
			row.cost_center = cost_center


from erpnext.controllers.erp import detect_work_order_different
def _submit_work_order_finish_goods(erpWorkOrderID, packets=0, qty=0, expiryDate="", draft=False, log_name=None):
	ERPWorkOrderID = erpWorkOrderID
	data_name = f"Finish Work Order {ERPWorkOrderID}"

	if get_foms_settings("disable_woirk_order_operation_update"):
		return {
			"ERPStockEntry": "Temporary disabled"
		}

	company = frappe.db.get_value("Work Order", ERPWorkOrderID, "company")
	switch_to_company_admin(company)

	# locked: the worker and the scheduler must not finish the same Work Order twice
	wo_doc = frappe.get_doc("Work Order", ERPWorkOrderID, for_update=True)
	work_order_name = wo_doc.name
	status = wo_doc.status
	conversion_factor = wo_doc.conversion_factor
	producted_qty = wo_doc.qty
	qty_from_packet = flt(conversion_factor) * flt(packets)
	qty = flt(qty) or qty_from_packet
	
	# skip before operation 3 has done
	operation_3_status = frappe.db.get_value("Stock Entry", {
		"work_order":work_order_name,
		"operation": OPERATION_MAP_NAME.get(3),
		"docstatus":1
	})
	if not operation_3_status:
		return {
			"result":False,
			"error":"Operation 3 should be complete first."
		}

	if status == "Completed":
		update_log("Work Order", data_name, "Work Order", work_order_name)
		return {
			"result":True,
			"message":"Already complete"
		}
	
	if not work_order_name:
		frappe.throw(_(f"Work Order {ERPWorkOrderID} not found!"), frappe.DoesNotExistError)
	
	se_doc = make_stock_entry_wo(work_order_name,"Manufacture", qty, return_doc=1)

	se_doc.stock_entry_type_view = get_stock_entry_type("Harvesting Finish")
	se_doc.expense_loss_account = frappe.get_value("Company", se_doc.company , "production_loss_account")
	enable_excess_qty = frappe.db.get_single_value("Manufacturing Settings", "enable_attrition_qty")
	finish_uom, finish_item_code = None, None

	# get rate from incoming rate from prev process, and get prorate until near prev amount 109.5
	rate_map = se_doc.get_previous_rate()
	for row in se_doc.get("items"):
		if row.s_warehouse:
			row.basic_rate = flt(rate_map.get(row.batch_no), 8)
			row.rate_map = row.basic_rate
			row.valuation_rate = row.basic_rate
			row.set_basic_rate_manually = 1
		if enable_excess_qty:
			# attrition_qty = self.
			if row.t_warehouse:
				row.qty = qty
				row.amount = qty * flt(row.basic_rate)
				finish_uom =  row.uom
				finish_item_code = row.item_code

	# add fake item
	if enable_excess_qty and producted_qty > qty:
		child = se_doc.append("items")
		child.qty = producted_qty - qty
		child.uom = finish_uom
		child.item_code = finish_item_code
		child.t_warehouse = frappe.db.get_single_value("Manufacturing Settings", "default_scrap_warehouse")
		child.is_process_loss = 1
		child.expense_account = se_doc.expense_loss_account

	se_doc.set_expense_account()

	# make_stock_entry_wo adds the standard "Operating Cost as per Work Order / BOM",
	# which holds the same rates: drop it, or manpower and utilities are booked twice
	se_doc.additional_costs = []
	add_rate_card_additional_costs(se_doc, wo_doc, get_saleable_qty(se_doc))

	se_doc.flags.ignore_double_entries = 1

	if not draft:
		se_doc.save()
		se_doc.submit()
		detect_work_order_different(se_doc)
	else:
		se_doc.flags.ignore_validate = 1
		se_doc.flags.ignore_mandatory = 1
		se_doc.flags.ignore_permissions = 1
		se_doc.save()

	# Create Draft Delivery Note
	for d in se_doc.get("items"):
		if d.is_finished_item:
			frappe.db.set_value("Batch", d.batch_no, "expiry_date", getdate(expiryDate))
			create_do_based_on_work_order(se_doc.work_order, d.qty, d.t_warehouse, d.batch_no)

	update_log("Work Order", data_name, "Work Order", work_order_name, name_id=log_name)

	return {
		"ERPStockEntry":se_doc.name
	}

def run_pending_harvesting():
	now_time = get_datetime()
	end_range = now_time - timedelta(minutes=10)
	old_month = now_time - timedelta(days=30)

	# release logs stuck In Progress (worker crash / lost job) so they get retried
	reclaim_stale_in_progress(stale_minutes=30)

	errors = []

	data_list = frappe.db.sql("select name, raw_data, data_name from `tabFOMS Data Mapping` where status in ('Unknown', 'Failed') and created_on between  %s and %s ", (old_month, end_range), as_dict=1)
	for d in data_list:
		data = json.loads(d.raw_data)
		if "ERPWorkOrderID" in data:
			data['erpWorkOrderID'] = cstr(data['ERPWorkOrderID'])
			del data['ERPWorkOrderID']

		if not data.get('erpWorkOrderID'):
			continue
		
		if "Finish Work Order" in d.data_name:
			try:
				post_work_order_finish_goods(
					erpWorkOrderID=data.get('erpWorkOrderID'), 
					packets=flt(data.get('packets')), 
					qty=flt(data.get('qty')), 
					expiryDate=data.get('expiryDate'), 
					draft=cint(data.get('draft')),
					log_name=d.name
				)
			except Exception as e:
				errors.append({
					"data_name": d.data_name,
					"error": str(e),
					"traceback": frappe.get_traceback()
				})
	if errors:
		frappe.log_error(message=json.dumps(errors), title="Error in scheduled harvesting finish")
		err_msg = "\n".join([f"{e['data_name']}:\n{e['error']}\n{e['traceback']}" for e in errors])
		frappe.throw(_(f"Errors occurred during scheduled harvesting finish:\n{err_msg}"))

def add_wip_additional_cost(stock_entry, work_order):
	# get all additional from transfer material
	data = frappe.db.sql("""
		SELECT 
			c.expense_account,
			c.exchange_rate,
			c.account_currency,
			c.description,
			c.amount,
			c.base_amount
		FROM
			`tabLanded Cost Taxes and Charges` c
				LEFT JOIN
			`tabStock Entry` s ON s.name = c.parent
		WHERE
			c.parentfield = 'additional_costs'
				AND c.parenttype = 'Stock Entry'
				AND s.work_order = %s
				AND s.purpose = 'Material Transfer for Manufacture'
				AND s.docstatus = 1
	""", (work_order), as_dict=1, debug=0)
	data_map = {}
	for d in data:
		key = (d.expense_account, d.description)
		if key in data_map:
			data_map[key].amount = data_map[key].amount + d.amount
			data_map[key].base_amount = data_map[key].base_amount + d.base_amount
		else:
			data_map[key] = d
		
	
	for key, d in data_map.items():
		row = stock_entry.append("additional_costs")
		row.update(d)

	return stock_entry

# Create Material Reserve
@frappe.whitelist()
def create_raw_material_reserve(items, erpWorkOrderID="", ERPWorkOrderID=""):
	ERPWorkOrderID = erpWorkOrderID or ERPWorkOrderID
	work_order_name, qty, source_warehouse = frappe.get_value("Work Order", ERPWorkOrderID, ["name", "qty", "source_warehouse"]) or ("", 1, "")
	if not work_order_name:
		frappe.throw(_(f"Work Order {ERPWorkOrderID} not found!"), frappe.DoesNotExistError)
	
	se_doc = make_stock_entry_wo(work_order_name, "Material Transfer for Manufacture", qty, return_doc=1)
	
	# overide items as request
	se_doc.items = []
	se_doc.from_warehouse = source_warehouse
	for d in items:
		d = frappe._dict(d)
		item_code = get_raw_item_foms(d.rawMaterialId, d.rawMaterialRefNo)
		if not item_code:
			continue

		is_stock_item = frappe.get_value("Item", item_code, "is_stock_item")
		if not is_stock_item:
			continue
		
		row = se_doc.append("items")
		src_warehouse = frappe.get_value("Warehouse", {"foms_id":d.sourceWarehouseId})
		row.s_warehouse = src_warehouse or source_warehouse
		row.item_code = item_code
		row.batch_no = d.rawMaterialBatchRefNo
		row.qty = d.qtyReserve
		row.uom = get_uom(d.uom)

	se_doc.save()
	se_doc.submit()

	return {
		"ERPStockEntry":se_doc.name
	}

# Create Material Request 
@frappe.whitelist()
def create_material_request(
		transactionDate,
		requiredBy,
		requestedBy,
		items=[],
		cancel=False,
		company=""
	):
	if not company:
		company = erpnext.get_default_company()

	item_str = ", ".join([d.get("rawMaterialRefNo") for d in items])
	data_name = f"Create Material Request {item_str}"
	save_log("Material Request", data_name, {
		"transactionDate":transactionDate, 
		"requiredBy":requiredBy, 
		"requestedBy":requestedBy, 
		"items":items, 
		"company":company,
		"cancel":cancel
	}, endpoint="create_material_request" )
	# find draft
	doc_name = frappe.get_value("Material Request", {"requested_by":requestedBy, "workflow_state":"Draft"})
	if doc_name:
		doc = frappe.get_doc("Material Request", doc_name)
	else:
		# create material request
		doc = frappe.new_doc("Material Request")
		doc.company = company
		doc.transaction_date = getdate(transactionDate)
		doc.requiredBy = getdate(requiredBy)
		doc.requested_by = requestedBy

	overide_map = get_item_overide()

	for d in items:
		d = frappe._dict(d)
		row = doc.get("items", {"foms_request_id": cstr(d.id) })
		if row:
			row = row[0]
		else:
			row = doc.append("items")

		item_code = d.rawMaterialRefNo
		qty = d.qtyRequest

		qty_conversion = 1
		overide_item = False
		if item_code in overide_map:
			overide_item = True
			qty_conversion = overide_map[item_code]['cf']
			item_code = overide_map[item_code]['item']

		row.foms_request_id = d.id
		row.item_code = item_code
		row.qty = qty * qty_conversion
		row.uom = get_uom(d.uom)
		row.schedule_date = getdate(d.requestDate)
	
	doc.flags.ignore_mandatory = 1
	doc.save()
	apply_workflow(doc, "Submit")

	update_log("Material Request", data_name, "Material Request", doc.name)

	return {
		"materialRequestNo": doc.name
	}

# Create Material Request 
@frappe.whitelist()
def create_material_return(data):
	# logger
	data = frappe._dict(get_data(data))
	data_name = f"Material Return {data.return_against}"
	save_log("Material Return", data_name, data, endpoint="create_material_return")
	# create purchase receipt return
	return_against = frappe.db.get_value("Purchase Receipt", data.return_against)
	if not return_against:
		frappe.throw(_(f"Purchase receipt {data.return_against} not found"), frappe.DoesNotExistError)

	if not data.get("items"):
		frappe.throw(_("Items to return must be set"))

	doc = frappe.get_doc(make_purchase_return(return_against))

	return_qty = {}
	for d in data.get("items"):
		d = frappe._dict(d)
		if flt(d.return_qty) <= 0:
			frappe.throw(_("Return qty must be more than 0 for item {0}, batch {1}").format(d.item_code, d.batch_no or "-"))

		item = find_return_row(doc, d)
		if not item:
			frappe.throw(_("Item {0} with batch {1} ({2}) is not found in Purchase Receipt {3}").format(
				d.item_code, d.batch_no or "-", d.uom, return_against
			))

		# the same batch can be rejected in more than one line
		return_qty[item] = flt(return_qty.get(item)) + flt(d.return_qty)

	for item, qty in return_qty.items():
		item.qty = qty * -1
		item.received_qty = item.qty

	# keep the rejected rows only
	doc.set("items", list(return_qty))

	doc.save()

	update_log("Material Return", data_name, "Purchase Receipt", doc.name)

	return {
		"purchaseReturnNo":doc.name
	}

def find_return_row(doc, d):
	uom = get_uom(d.uom)
	rows = [row for row in doc.get("items") if row.item_code == d.item_code and row.uom == uom]
	for row in rows:
		if cstr(row.batch_no) == cstr(d.batch_no) and (row.batch_no or not get_source_bundle(row)):
			return row

	# since v15 the batch can live only in the Serial and Batch Bundle of the receipt
	for row in rows:
		bundle = not row.batch_no and get_source_bundle(row)
		if bundle and d.batch_no in get_batch_nos(bundle):
			row.serial_and_batch_bundle = None
			row.use_serial_batch_fields = 1
			row.batch_no = d.batch_no
			return row

def get_source_bundle(row):
	return frappe.db.get_value("Purchase Receipt Item", row.purchase_receipt_item, "serial_and_batch_bundle")
	
@frappe.whitelist()
def create_update_packaging(data):
	# logger
	data = frappe._dict(data)
	data_name = f"Packaging {data.packageName}"
	save_log("Packaging", data_name, data, endpoint="create_update_packaging")

	item = frappe.get_value("Item", data.itemCode)
	if not item:
		frappe.throw(_(f"Missing Item with ID {data.itemCode}"))
	doc = frappe.get_doc("Item", item)
	pack_name = create_packaging(data)
	row = doc.get("packaging", {"packaging":data.packageName})
	if not row:
		row = doc.append("packaging")
		row.packaging = pack_name
		doc.save()

	update_log("Packaging", data_name,"Packaging",  pack_name)

	return {
		"PackageID":pack_name
	}

@frappe.whitelist()
def update_delivery_note_signature(data):
	# logger
	"""
	doNumber:"",
	attachments: [base64image, base64image],
	signature:"base64image"
	"""
	data = frappe._dict(data)

	data_name = f"Update DO Signature {data.doNumber}"
	save_log("Delivery Note", data_name, data, endpoint="update_delivery_note_signature")

	do_number = frappe.get_value("Delivery Note", data.doNumber)
	if not do_number:
		frappe.throw(_(f"Missing Delivery Note with ID {data.doNumber}"))
	
	doc = frappe.get_doc("Delivery Note", data.doNumber)
	# convert base64 image from json to data

	image_urls = []
	for d in data.get("attachments") or []:
		file_name = d.get("filename")
		encoded_content = d.get("image")
		image_url = d.get("imageUrl")
		if not encoded_content and not image_url:
			frappe.throw(_("Attachment must have content value"))

		folder = "Home/Attachments"
		if encoded_content:
			# doc.db
			file_save = save_file(
				file_name,
				encoded_content,
				"Delivery Note",
				do_number,
				folder=folder,
				decode=True,
				is_private=1,
				df="attachment",
			)
			image_urls.append(file_save.file_url)
		else:
			image_urls.append(image_url)

	path_src = ";".join(image_urls)
	doc.db_set("attachment", path_src)	

	# signature
	if "image/png" not in data.signature:
		signature = "data:image/png;base64,"+cstr(data.signature)
	else:
		signature  = data.signature

	doc.db_set("signature", signature)
	doc.db_set("signature_by", data.signature_by)
	doc.db_set("delivery_completed_at", get_datetime(data.completed_at))
	doc.db_set("delivery_completed_by", data.completed_by)
	doc.db_set("taken_at", get_datetime(data.taken_at))

	update_log("Delivery Note", data_name, "Delivery Note", doc.name)

	return True


@frappe.whitelist()
def create_raw_material(data):
	data = frappe._dict(data)
	# logger
	name = data.get("rawMaterialRefNo")
	data_name = f"Create Raw Material {name}"
	save_log("Raw Material", data_name, data, endpoint="create_raw_material")

	res = _create_raw_material(data)

	update_log("Raw Material", data_name, "Item", res)
	
	return {
		"rawMaterialNo":res
	}

@frappe.whitelist()
def create_product(data):
	# logger
	res = _create_products(data)
	return {
		"ProductNo":res
	}

@frappe.whitelist()
def create_delivery_order(data):
	# logger
	res = _create_delivery_order(data)
	return {
		"DeliveryOrderNo":res
	}

@frappe.whitelist()
def create_stock_issue(data):
	# logger
	return _create_stock_entry(data)

def _create_stock_entry(data):
	data = frappe._dict(data)
	args = data
	if not args.purpose:
		args.purpose = "Material Issue"
	args.do_not_save = 1
	args.do_not_submit = 1
	for d in args.get("items"):
		d = frappe._dict(d)
		args.qty = d.qty
		args.item = d.item
		args.uom = d.uom
		args.serial_no = d.serial_no
		args.batch_no = d.batch_no
		args.rate = d.rate
		break
	
	doc = make_stock_entry(**args)
	doc.work_order = args.work_order
	doc.job_card = args.job_card
	if not args.cost_center:
		args.cost_center = frappe.get_value("Company", args.company, "cost_center")
	
	if not args.expense_account and args.is_opening == "No":
		args.expense_account = frappe.get_value("Company", args.company, "stock_adjustment_account")

	idx = 0
	if len(args.get("items")) > 1:
		for d in args.get("items"):
			idx += 1
			if idx == 1:
				continue

			d = frappe._dict(d)
			row = doc.append("items")
			row.update({
				"item_code": d.item,
				"s_warehouse": args.source,
				"t_warehouse": args.target,
				"qty": d.qty,
				"basic_rate": d.rate or d.basic_rate,
				"conversion_factor": d.conversion_factor or 1.0,
				"transfer_qty": flt(d.qty) * (flt(d.conversion_factor) or 1.0),
				"serial_no": d.serial_no,
				"batch_no": d.batch_no,
				"cost_center": args.cost_center,
				"expense_account": d.expense_account,
			})

	doc.save()

	return {
		"StockEntryNo":doc.name
	}

@frappe.whitelist()
def remove_expired_stock(data):
	data = frappe._dict(data)
	# mandatory batch no
	for d in data.get("items"):
		if not d.batch_no:
			frappe.throw(_(f"Missing batch no for item {d.item}"), frappe.DoesNotExistError)

	_create_stock_entry(data)

@frappe.whitelist()
def create_material_consume(data):
	data = frappe._dict(data)
	# mandatory batch no
	if not data.work_order:
		frappe.throw(_(f"Work Order must be set!"), frappe.DoesNotExistError)
	if not data.operation_no:
		frappe.throw(_(f"Operation No must be set!"), frappe.DoesNotExistError)
	
	work_order = frappe.get_value("Work Order", data.work_order)
	if not work_order:
		frappe.throw(_(f"Work Order {data.work_order} is not exists"), frappe.DoesNotExistError)

	operation_name = get_operation_map_name(cint(data.operation_no))
	job_card = frappe.get_value("Job Card", {"operation":operation_name, "work_order":work_order})

	result = None
	if not job_card:
		frappe.msgprint("Job Card did not exists")
	else:
		data.purpose = "Material Transfer for Manufacture"
		data.job_card = job_card
		_create_stock_entry(data)

	
	return {
		"StockEntryNo":result
	}

from erpnext.gp_erp.doctype.request.request import create_request_form as _create_request_form, update_request
@frappe.whitelist()
def create_request_form(data):
	# logger
	"""
		data = {
			"department": "",
			"postingDate":"",
			"deliveryDate":"",
			"FOMSOrderID:"",
			"items":[
				{
					"itemCode":"",
					"qty":1,
					"uom":"",
					"packaging":"",
					"rate":"",
					"unitUOM":"",
					"unitWeight":1,
					"weight":1
				}
			]
		}	
	"""
	data = frappe._dict(data)
	result = _create_request_form(data)
	return {
		"RequestNo": result
	}

@frappe.whitelist()
def create_finish_goods_stock(data):
	return _create_finish_goods_stock(data)

@frappe.whitelist()
def update_request_data(data):
	return update_request(data.get("request_no"), data.get("items"), data.get("delivery_date"))

@frappe.whitelist(methods='DELETE')
def delete_item(itemCode):
	from frappe.model.delete_doc import check_if_doc_is_linked
	item_code_name = frappe.db.exists("Item", {"item_code":itemCode})
	if not item_code_name:
		return True
	
	doc = frappe.get_doc("Item", item_code_name)
	doc.flags.allow_delete = True

	if check_if_doc_is_linked(doc, "Delete", True):
		doc.delete()
		return True
	else:
		doc.db_set("disabled", 1)
		return False
		
@frappe.whitelist()
def get_document_lotid(lotid=""):
	# 1. Validation for empty parameter
	if not lotid:
		frappe.throw(_("The parameter 'lotid' is required."), frappe.ValidationError)
	
	data = {"transactions": []}

	# 2. Fetch Batch details
	batch = frappe.db.get_value("Batch", {"foms_lot_id": lotid}, "*", as_dict=1)
	
	# 3. Check if Batch exists, if not throw 404
	if not batch:
		frappe.throw(
			msg=_("Batch with Lot ID '{0}' not found.").format(lotid), 
			exc=frappe.DoesNotExistError
		)

	# Batch
	data['batch'] = batch

	# get ledger
	sle = frappe.db.sql("""
		SELECT 
			sle.posting_date,
			sle.warehouse,
			sle.voucher_type,
			sle.voucher_no,
			sle.actual_qty
		FROM
			`tabStock Ledger Entry` sle
		WHERE
			sle.batch_no = %s
		ORDER BY sle.posting_date DESC, sle.posting_time DESC, sle.name DESC
	""", (data['batch'].name), as_dict=1)
	for d in sle:
		doc = frappe.get_doc(d.voucher_type, d.voucher_no)
		data["transactions"].append(doc.as_dict())
		if doc.doctype == "Stock Entry" and doc.purpose == "Manufacture":
			data['batch']['work_order'] = doc.work_order

	return data

@frappe.whitelist()
def get_delivery_by_lotid(lotid=None, delivery_date=""):
	if isinstance(lotid, str):
		lotid = json.loads(lotid)
	lotid = lotid or []

	use_delivery_date = cstr(getdate(delivery_date))
	dn_list = []
	data = {}
	for lot in lotid:
		data['batch'] = {}
		batch = frappe.db.get_value("Batch", {"foms_lot_id": lot}, "*", as_dict=1)
		if not batch:
			continue

		data['batch'][lot] = batch

	cond = ""
	filters = {}
	if delivery_date:
		cond = " AND dn.delivery_date = %(delivery_date)s "
		filters = {
			"delivery_date": use_delivery_date
		}

	if lotid:
		cond += " AND dni.foms_lot_name in %(lots)s "
		filters['lots'] = lotid
	# Get Delivery Note Items for the batch on the specified delivery date
	dn_items = frappe.db.sql("""
		SELECT 
			dn.name AS delivery_note,
			dni.item_code,
			dni.qty,
			dni.batch_no,
			dn.posting_date
		FROM
			`tabDelivery Note Item` dni
				JOIN
			`tabDelivery Note` dn ON dn.name = dni.parent
		WHERE
			dn.docstatus != 2
			{}
		ORDER BY dn.delivery_date DESC
	""".format(cond), filters, as_dict=1, debug=0)

	data['transactions'] = []
	for d in dn_items:
		dn_list.append(d)
		doc = frappe.get_doc("Delivery Note", d.delivery_note)
		data['transactions'].append(doc.as_dict())

	return data

@frappe.whitelist()
def update_package_size(lotID, newSize):
	existing_work_order = frappe.db.get_value("Work Order", {"foms_lot_name": lotID})
	if not existing_work_order:
		frappe.throw(_(f"No Work Order found for Lot ID {lotID}"), frappe.DoesNotExistError)

	# find packaging size name
	packname = frappe.get_value("Packaging", {"quantity": newSize, "uom":"Gram"}, "name") or frappe.throw(_(f"Packaging Size {newSize} Gram not found"), frappe.DoesNotExistError)
	uompack = frappe.get_value("UOM", packname, "name") or frappe.throw(_(f"UOM for Packaging Size {newSize} Gram not found"), frappe.DoesNotExistError)

	wo_doc = frappe.get_doc("Work Order", existing_work_order)
	old_size = wo_doc.packet_size
	if old_size == uompack:
		return True
	
	# change size WO
	wo_doc.packet_size = uompack
	wo_doc.conversion_factor = flt(newSize)/1000
	# update packaging item qty
	# one size now: a Work Order split over several sizes keeps a single row,
	# otherwise every row would get the total number of packs
	pack_rows = [row for row in wo_doc.get("required_items") if row.is_packaging]
	if pack_rows:
		# keep the row already made for this size, it carries that size's package item
		keep = next((row for row in pack_rows if cstr(row.description).endswith(f"({uompack})")), pack_rows[0])
		if len(pack_rows) > 1:
			keep.description = f"{frappe.db.get_value('Item', keep.item_code, 'description') or ''} ({uompack})"
			removed = [row.name for row in pack_rows if row.name != keep.name]
			frappe.db.delete("Work Order Item", {"name": ["in", removed]})
			wo_doc.required_items = [row for row in wo_doc.required_items if row.name not in removed]
			for idx, row in enumerate(wo_doc.required_items, 1):
				row.idx = idx
				row.db_update()

		keep.required_qty = wo_doc.qty / wo_doc.conversion_factor
		keep.amount = keep.required_qty * keep.rate
		keep.db_update()
	wo_doc.db_update()

	# add comment
	wo_doc.add_comment("Comment", f"Packet size updated from {old_size} to <b>{uompack}</b>")	
	return True

@frappe.whitelist()
def get_item_order(item_code, company):
	# check exists
	item = frappe.db.get_value("Item", item_code)
	if not item:
		frappe.throw(_(f"Item {item_code} not found"), frappe.DoesNotExistError)
	
	pos = frappe.db.sql("""
		SELECT
			po.name AS purchase_order,
			poi.name AS purchase_order_item,
			po.status AS po_status,
			po.transaction_date,
			poi.schedule_date AS required_date,
			poi.item_code,
			poi.stock_qty AS ordered_qty,
			(poi.received_qty * poi.conversion_factor) AS received_qty,
			(poi.stock_qty - (poi.received_qty * poi.conversion_factor)) AS outstanding_qty,
			poi.stock_uom,
			poi.warehouse,
			CASE
				WHEN poi.received_qty <= 0 THEN 'Pending Receipt'
				WHEN poi.received_qty < poi.stock_qty THEN 'Partially Received'
				ELSE 'Fully Received'
			END AS receipt_status
		FROM
			`tabPurchase Order` po
				JOIN
			`tabPurchase Order Item` poi ON poi.parent = po.name
		WHERE
			po.docstatus = 1
				AND po.status NOT IN ('Closed', 'Completed', 'To Bill')
				AND poi.item_code = %s
				AND po.company = %s
				AND po.transaction_date >= '2025-01-01'
		ORDER BY poi.schedule_date ASC
	""", (item_code, company), as_dict=1)

	for po in pos:
		po.ordered_qty = flt(po.ordered_qty)
		po.received_qty = flt(po.received_qty)
		po.outstanding_qty = flt(po.outstanding_qty)

	return pos


@frappe.whitelist()
def receive_forecast(data):
	"""
	Receive forecast data from external server.

	Args:
		data: Array of forecast items with veg_name, packages, uom_in_kg,
			  forecast_date, customer

	Returns:
		dict with status, request_name, and item details
	"""
	# Parse data
	if isinstance(data, string_types):
		data = json.loads(data)

	# Validate payload
	if not data or not isinstance(data, list):
		frappe.throw(_("Invalid payload: expected array of objects"))

	required_fields = ["veg_name", "packages", "uom_in_kg", "forecast_date", "customer"]
	for i, item in enumerate(data):
		missing = [f for f in required_fields if f not in item]
		if missing:
			frappe.throw(_("Item {0}: missing fields: {1}").format(i, ", ".join(missing)))

	# Get Forecast Settings
	try:
		settings = _get_forecast_settings()
	except Exception as e:
		return {"status": "error", "message": str(e)}

	# Group items by customer + forecast_date
	grouped = {}
	failed_items_global = []

	for item in data:
		# Resolve customer
		customer_name = _resolve_customer(item["customer"], settings)
		if not customer_name:
			failed_items_global.append({
				"veg_name": item["veg_name"],
				"status": "failed",
				"error": "Customer '{0}' not found in mapping".format(item["customer"])
			})
			continue

		key = (customer_name, item["forecast_date"])
		if key not in grouped:
			grouped[key] = {"successful": [], "failed": []}

		# Resolve item
		item_code = _resolve_item(item["veg_name"], settings)
		if not item_code:
			grouped[key]["failed"].append({
				"veg_name": item["veg_name"],
				"status": "failed",
				"error": "Item '{0}' not found in mapping".format(item["veg_name"])
			})
			continue

		# Resolve packaging
		packaging = _resolve_packaging(item_code, item["uom_in_kg"])
		if not packaging:
			grouped[key]["failed"].append({
				"veg_name": item["veg_name"],
				"status": "failed",
				"error": "Packaging not found for quantity {0}".format(item["uom_in_kg"])
			})
			continue

		# Get rate
		rate = _get_item_price(item_code)

		grouped[key]["successful"].append({
			"veg_name": item["veg_name"],
			"item_code": item_code,
			"qty": item["packages"],
			"uom": packaging["uom"],
			"packaging_item": packaging["package_item"],
			"rate": rate,
			"status": "success"
		})

	# Process each group
	results = []
	for (customer_name, forecast_date), group_data in grouped.items():
		if group_data["successful"]:
			result = create_or_update_forecast_request(
				group_data["successful"], customer_name, forecast_date, settings
			)
			# Add failed items to details
			result["details"].extend(group_data["failed"])
			result["items_failed"] += len(group_data["failed"])
			results.append(result)
		else:
			results.append({
				"request_name": None,
				"items_processed": len(group_data["failed"]),
				"items_success": 0,
				"items_failed": len(group_data["failed"]),
				"details": group_data["failed"]
			})

	# Add globally failed items (unknown customer)
	if failed_items_global and results:
		results[0]["details"].extend(failed_items_global)
		results[0]["items_failed"] += len(failed_items_global)
	elif failed_items_global:
		results.append({
			"request_name": None,
			"items_processed": len(failed_items_global),
			"items_success": 0,
			"items_failed": len(failed_items_global),
			"details": failed_items_global
		})

	# Return combined results
	if len(results) == 1:
		return results[0]

	return {
		"status": "success",
		"requests_created": len(results),
		"results": results
	}


@frappe.whitelist()
def get_lead_time(veg_names):
	"""
	Get lead time for items by custom names from Forecast Settings.

	Args:
		veg_names: JSON string array of veg names (e.g., '["Kai Lan", "Komatsuna"]')

	Returns:
		dict with min_lead_time, max_lead_time, and detail
	"""
	if isinstance(veg_names, string_types):
		veg_names = json.loads(veg_names)

	return get_lead_time_by_custom_names(veg_names)


@frappe.whitelist()
def get_item_price(item_code, is_selling=1, customer=None, transaction_date=None):
	"""
	Get item price from Item Price master.

	Args:
		item_code: Item code (mandatory)
		is_selling: 1 for selling price (Standard Selling), 0 for buying price (Standard Buying)
		customer: Customer name or custom name from Forecast Settings (optional)
		transaction_date: Transaction date for price validity (optional)

	Returns:
		dict with item_code, price_list_rate, currency, uom, price_list_name
	"""
	# Resolve price list based on is_selling flag
	price_list = "Standard Selling" if cint(is_selling) else "Standard Buying"
	currency = frappe.db.get_value("Price List", price_list, "currency")

	# Resolve customer: check if it's a custom name from Forecast Settings
	resolved_customer = None
	if customer:
		# Query Forecast Settings child table (Subtitution Name)
		customer_mapping = frappe.get_all(
			"Subtitution Name",
			filters={
				"parent": "Forecast Settings",
				"custom_name": customer,
				"ref_doctype": "Customer",
			},
			fields=["ref_name"],
			limit=1,
		)
		if customer_mapping:
			resolved_customer = customer_mapping[0].ref_name

	# Use resolved customer name, or original if not found in mapping
	final_customer = resolved_customer if resolved_customer else customer

	# Build filters for Item Price query
	filters = {
		"item_code": item_code,
		"price_list": price_list,
	}

	# Customer-specific pricing
	if final_customer:
		filters["customer"] = final_customer
	else:
		# No customer specified: get prices with no customer (general pricing)
		# or if all prices have customer, we'll handle below
		filters["customer"] = ["in", ["", None]]

	# Transaction date validity
	tx_date = transaction_date or today()
	filters["valid_from"] = ["<=", tx_date]

	# Query Item Price, order by valid_from desc (most recent first)
	prices = frappe.get_all(
		"Item Price",
		filters=filters,
		fields=["name", "price_list_rate", "uom", "valid_from", "customer"],
		order_by="valid_from desc",
		limit=1,
	)

	# If no general price found and no customer specified, try to get most recent price
	if not prices and not final_customer:
		filters.pop("customer", None)
		prices = frappe.get_all(
			"Item Price",
			filters=filters,
			fields=["name", "price_list_rate", "uom", "valid_from", "customer"],
			order_by="valid_from desc",
			limit=1,
		)

	if prices:
		price = prices[0]
		return {
			"item_code": item_code,
			"price_list_rate": flt(price["price_list_rate"]),
			"uom": price["uom"] or "",
			"price_list_name": price_list,
			"currency": currency,
			"customer": price.get("customer") or "",
		}
	else:
		return {
			"item_code": item_code,
			"price_list_rate": 0,
			"uom": "",
			"price_list_name": price_list,
			"currency": currency,
			"message": "No price found for this item in {0}".format(price_list),
		}


@frappe.whitelist()
def get_item_uom(item_code=None):
	"""
	Get UOM details for an item, or for all enabled items when item_code is empty.

	Args:
		item_code: Item code or custom name from Forecast Settings (optional)

	Returns:
		Always a list of dicts with item_code, stock_uom, default_packaging and
		uoms list with conversion factors. One element when item_code is given,
		all enabled items when item_code is not given.
	"""
	if not item_code:
		return _get_all_item_uom()

	# Resolve custom name from Forecast Settings
	resolved_item = None
	if item_code:
		item_mapping = frappe.get_all(
			"Subtitution Name",
			filters={
				"parent": "Forecast Settings",
				"custom_name": item_code,
				"ref_doctype": "Item",
			},
			fields=["ref_name"],
			limit=1,
		)
		if item_mapping:
			resolved_item = item_mapping[0].ref_name

	# Use resolved item code or original
	final_item = resolved_item if resolved_item else item_code

	# Get item document
	item = frappe.get_cached_doc("Item", final_item)

	# Build UOM list
	uoms = []
	for uom in item.uoms:
		uoms.append({
			"uom": uom.uom,
			"conversion_factor": flt(uom.conversion_factor),
		})

	return [{
		"item_code": final_item,
		"stock_uom": item.stock_uom,
		"default_packaging": item.default_packaging or "",
		"uoms": uoms,
	}]

@frappe.whitelist()
def get_item_purchase_history(item_code=None, supplier_code=None, company=None, item_name=None):
	# validate
	if not company:
		frappe.throw(_("Company is required"))

	conditions = ""
	params = [company]

	if item_code:
		conditions += " AND poi.item_code = %s"
		params.append(item_code)
	if supplier_code:
		conditions += " AND po.supplier = %s"
		params.append(supplier_code)
	if item_name:
		conditions += " AND poi.item_name LIKE %s"
		params.append(f"%{item_name}%")

	history = frappe.db.sql("""
		SELECT
			MAX(poi.item_code) AS item_code,
			IF(it.is_stock_item = 1, it.item_name, poi.item_name) AS item_name,
			po.supplier AS supplier_id,
			po.company,
			SUM(poi.stock_qty) AS total_ordered_qty,
			poi.stock_uom,
			MAX(po.transaction_date) AS last_purchase_date,
			it.is_stock_item = 0 AS is_non_stock
		FROM
			`tabPurchase Order` po
				JOIN
			`tabPurchase Order Item` poi ON poi.parent = po.name
				JOIN
			`tabItem` it ON it.name = poi.item_code
		WHERE
			po.docstatus = 1
				AND po.company = %s
				{conditions}
		GROUP BY
			po.supplier, IF(it.is_stock_item = 1, poi.item_code, poi.item_name)
		ORDER BY
			MAX(po.transaction_date) DESC
	""".format(conditions=conditions), tuple(params), as_dict=1)

	for row in history:
		row.total_ordered_qty = flt(row.total_ordered_qty)
		row.is_non_stock = cint(row.is_non_stock)

	return history

def _get_all_item_uom():
	items = frappe.get_all(
		"Item",
		filters={"disabled": 0},
		fields=["name", "stock_uom", "default_packaging"],
		order_by="name asc",
		limit_page_length=0,
	)

	uom_map = {}
	rows = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parenttype": "Item"},
		fields=["parent", "uom", "conversion_factor"],
		order_by="parent asc, idx asc",
		limit_page_length=0,
	)
	for r in rows:
		uom_map.setdefault(r.parent, []).append({
			"uom": r.uom,
			"conversion_factor": flt(r.conversion_factor),
		})

	return [
		{
			"item_code": d.name,
			"stock_uom": d.stock_uom,
			"default_packaging": d.default_packaging or "",
			"uoms": uom_map.get(d.name, []),
		}
		for d in items
	]

@frappe.whitelist()
def get_item_material(item_code=None, item_group=None):
	conditions = ["i.disabled = 0"]
	values = {}
	if item_code:
		conditions.append("i.name = %(item_code)s")
		values["item_code"] = item_code
	elif item_group:
		grp = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"], as_dict=1)
		if not grp:
			frappe.throw(_("Item Group {0} not found").format(item_group), frappe.DoesNotExistError)
		groups = frappe.get_all(
			"Item Group",
			filters={"lft": [">=", grp.lft], "rgt": ["<=", grp.rgt]},
			pluck="name",
		)
		conditions.append("i.item_group IN %(item_groups)s")
		values["item_groups"] = groups

	rows = frappe.db.sql("""
		SELECT
			i.name AS item_code,
			i.item_name,
			i.material_number,
			i.material_group,
			mg.material_type,
			i.description,
			CASE
				WHEN IFNULL(b.total_qty, 0) > 0 THEN b.total_value / b.total_qty
				ELSE i.valuation_rate
			END AS valuation_rate
		FROM
			`tabItem` i
				LEFT JOIN
			`tabMaterial Group` mg ON mg.name = i.material_group
				LEFT JOIN
			(
				SELECT
					item_code,
					SUM(actual_qty) AS total_qty,
					SUM(stock_value) AS total_value
				FROM
					`tabBin`
				WHERE
					actual_qty > 0
				GROUP BY item_code
			) b ON b.item_code = i.name
		WHERE
			{conditions}
		ORDER BY i.name
	""".format(conditions=" AND ".join(conditions)), values, as_dict=1)

	for d in rows:
		d.material_number = d.material_number or ""
		d.material_group = d.material_group or ""
		d.material_type = d.material_type or ""
		d.description = d.description or ""
		d.valuation_rate = flt(d.valuation_rate)

	if item_code and not rows:
		frappe.throw(_("Item {0} not found or disabled").format(item_code), frappe.DoesNotExistError)

	return rows

@frappe.whitelist()
def get_stock_snapshot(warehouse, date=None):
	if not warehouse:
		frappe.throw(_("warehouse is required"))

	wh = frappe.db.get_value("Warehouse", warehouse, ["name", "is_group", "lft", "rgt"], as_dict=1)
	if not wh:
		frappe.throw(_("Warehouse {0} not found").format(warehouse), frappe.DoesNotExistError)

	snapshot_date = getdate(date) if date else getdate(today())

	if wh.is_group:
		warehouses = frappe.get_all(
			"Warehouse",
			filters={"lft": [">=", wh.lft], "rgt": ["<=", wh.rgt], "is_group": 0},
			pluck="name",
		)
	else:
		warehouses = [wh.name]

	if not warehouses:
		return {"warehouse": wh.name, "date": cstr(snapshot_date), "items": []}

	items = frappe.db.sql("""
		SELECT
			t.item_code,
			i.item_name,
			i.material_number AS part_number,
			i.stock_uom,
			t.warehouse,
			t.qty_after_transaction AS qty,
			t.valuation_rate,
			t.stock_value
		FROM (
			SELECT
				sle.item_code,
				sle.warehouse,
				sle.qty_after_transaction,
				sle.valuation_rate,
				sle.stock_value,
				ROW_NUMBER() OVER (
					PARTITION BY sle.item_code, sle.warehouse
					ORDER BY sle.posting_date DESC, sle.posting_time DESC, sle.creation DESC
				) AS rn
			FROM
				`tabStock Ledger Entry` sle
			WHERE
				sle.is_cancelled = 0
				AND sle.posting_date <= %(date)s
				AND sle.warehouse IN %(warehouses)s
		) t
			JOIN
		`tabItem` i ON i.name = t.item_code
		WHERE
			t.rn = 1
			AND t.qty_after_transaction != 0
		ORDER BY t.item_code, t.warehouse
	""", {"date": snapshot_date, "warehouses": warehouses}, as_dict=1)

	for d in items:
		d.qty = flt(d.qty)
		d.valuation_rate = flt(d.valuation_rate)
		d.stock_value = flt(d.stock_value)

	return {
		"warehouse": wh.name,
		"date": cstr(snapshot_date),
		"items": items,
	}

@frappe.whitelist()
def update_batch_distribution(lotId, breakdown):
	if not lotId:
		frappe.throw(_("lotId is required"))

	breakdown = get_data(breakdown)
	if not isinstance(breakdown, (list, tuple)):
		frappe.throw(_("breakdown must be a list"))

	# register tracing log so a missing/failed batch leaves a trace to retry later
	data_name = f"Batch Distribution {lotId}"

	# a worker is already processing this lot: ignore the duplicate call
	if is_in_progress("Batch", data_name):
		return {
			"status": "in_progress",
			"lotId": lotId,
			"message": f"Batch Distribution for lot_id {lotId} is already in progress",
		}

	log_data = {
		"lotId": lotId,
		"breakdown": breakdown,
	}
	log = create_foms_data(
		data_type="Batch",
		data_name=data_name,
		raw=log_data,
		reopen=1,
		endpoint="update_batch_distribution",
	)
	frappe.db.commit()

	batch_id = frappe.db.get_value("Batch", {"foms_lot_id": lotId}, "name")

	# Batch not created yet: keep the log pending (Unknown) so it is retried
	# when a new Batch arrives or by the scheduler fallback.
	if not batch_id:
		return {
			"status": "pending",
			"lotId": lotId,
			"message": f"No Batch found for lot_id {lotId} yet, queued for retry",
		}

	if should_run_now():
		return _run_batch_distribution(
			log_name=log.name,
			data_name=data_name,
			batch_id=batch_id,
			breakdown=breakdown,
		)

	# Process asynchronously; on failure the log stays Unknown and the
	# scheduler (run_pending_batch_distribution) retries it later.
	enqueue_foms_job(
		method="erpnext.controllers.erp_api._run_batch_distribution",
		log_name=log.name,
		handler_kwargs={
			"log_name": log.name,
			"data_name": data_name,
			"batch_id": batch_id,
			"breakdown": breakdown,
		},
	)
	return {
		"status": "queued",
		"lotId": lotId,
		"batch": batch_id,
		"rows": len(breakdown),
	}

def _run_batch_distribution(log_name, data_name, batch_id, breakdown):
	_apply_batch_distribution(batch_id, breakdown)
	# mark log as Mapped to the resulting Batch
	update_data_result(
		data_type="Batch",
		data_name=data_name,
		result_name=batch_id,
		result_doctype="Batch",
		name_id=log_name,
	)

	return {
		"status": "success",
		"batch": batch_id,
		"rows": len(breakdown),
	}

def _get_packaging_customers(batch):
	work_orders = set()
	if batch.reference_doctype == "Stock Entry" and batch.reference_name:
		work_order = frappe.db.get_value("Stock Entry", batch.reference_name, "work_order")
		if work_order:
			work_orders.add(work_order)

	lot_id = batch.get("foms_lot_id")
	if lot_id:
		work_orders.update(frappe.get_all(
			"Work Order",
			filters={"foms_lot_id": lot_id, "docstatus": ["!=", 2]},
			pluck="name",
		))

	if not work_orders:
		return {}

	request_nos = frappe.get_all(
		"Work Order",
		filters={"name": ["in", list(work_orders)], "docstatus": ["!=", 2]},
		pluck="request_no",
	)
	requests = []
	for request_no in request_nos:
		requests += [r.strip() for r in (request_no or "").split(",") if r.strip()]
	if not requests:
		return {}

	customers = {
		d.name: d.proposed_customer
		for d in frappe.get_all(
			"Request",
			filters={"name": ["in", requests]},
			fields=["name", "proposed_customer"],
		)
	}
	request_items = frappe.get_all(
		"Request Items",
		filters={"parent": ["in", requests], "item_code": batch.item},
		fields=["parent", "uom", "weight", "unit_weight", "qty"],
	)

	found = {}
	for ri in request_items:
		customer = customers.get(ri.parent)
		if not customer:
			continue
		weight = flt(ri.weight) or flt(ri.unit_weight) * flt(ri.qty) or flt(ri.qty)
		by_customer = found.setdefault(ri.uom, {})
		by_customer[customer] = by_customer.get(customer, 0) + weight

	return {uom: list(by_customer.items()) for uom, by_customer in found.items()}

def _split_by_customer(shares, qty, stock_qty):
	shares = shares or []
	total = sum(w for _c, w in shares)
	if not shares or total <= 0:
		return [(None, qty, stock_qty)]
	if len(shares) == 1:
		return [(shares[0][0], qty, stock_qty)]

	if abs(qty - round(qty)) < 1e-6:
		qty = int(round(qty))

	result = []
	used_qty = 0
	used_stock = 0.0
	for i, (customer, weight) in enumerate(shares):
		if i == len(shares) - 1:
			part_qty = qty - used_qty
			part_stock = stock_qty - used_stock
		else:
			part_qty = int(math.floor(qty * weight / total + 0.5))
			part_stock = stock_qty * part_qty / qty if qty else 0
			used_qty += part_qty
			used_stock += part_stock
		result.append((customer, part_qty, part_stock))
	non_zero = [r for r in result if r[1] > 0]
	return non_zero or result

def _apply_batch_distribution(batch_id, breakdown):
	batch = frappe.get_doc("Batch", batch_id)
	item_code = batch.item
	packaging_customers = _get_packaging_customers(batch)
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")

	def _norm(s):
		# tolerate spacing differences, e.g. "Package(200g)" vs "Package (200g)"
		return "".join((s or "").split()).lower()

	# resolve the real packaging / UOM name once (payload may send it without the
	# space, e.g. "Package(200g)" instead of the stored "Package (200g)")
	def _resolve_packaging(name):
		name = cstr(name).strip()
		if not name or name.lower() in ("null", "none", "undefined"):
			return None
		if frappe.db.exists("Packaging", name):
			return name
		target = _norm(name)
		for p in frappe.get_all("Packaging", pluck="name"):
			if _norm(p) == target:
				return p
		return name

	batch.set("batch_distribution", [])
	for row in breakdown:
		row = get_data(row)
		packaging = _resolve_packaging(row.get("packaging"))
		payload_qty = flt(row.get("qty"))
		payload_uom = row.get("uom") or ""

		# conversion_factor = stock-uom per 1 packaging unit (from the item's UOM
		# Conversion Detail, keyed by the packaging name).
		conversion_factor = 1.0
		if packaging:
			conversion_factor = flt(
				frappe.db.get_value(
					"UOM Conversion Detail",
					{"parent": item_code, "uom": packaging},
					"conversion_factor",
				)
			) or 1.0

		# interpret payload qty based on its uom:
		#  - uom == packaging  -> qty is already in packaging units
		#  - otherwise (stock uom, e.g. "kg") -> qty is in stock uom, convert down
		if packaging and _norm(payload_uom) == _norm(packaging):
			qty = payload_qty
			stock_qty = payload_qty * conversion_factor
		else:
			stock_qty = payload_qty
			qty = payload_qty / conversion_factor if conversion_factor else payload_qty

		# qty (in packaging units) rounded to 2 decimals
		qty = round(flt(qty), 2)

		shares = packaging_customers.get(packaging) if packaging else None
		for customer, part_qty, part_stock_qty in _split_by_customer(shares, qty, stock_qty):
			if not packaging and not customer:
				existing = next(
					(d for d in batch.get("batch_distribution") if not d.packaging and not d.customer),
					None,
				)
				if existing:
					existing.qty = round(flt(existing.qty) + flt(part_qty), 2)
					existing.stock_qty = flt(existing.stock_qty) + flt(part_stock_qty)
					continue

			batch.append("batch_distribution", {
				"packaging": packaging,
				"qty": part_qty,
				# UOM of this line = the packaging (the conversion key on the item);
				# when no packaging, fall back to the item's stock uom
				"uom": packaging or stock_uom,
				"conversion_factor": conversion_factor,
				"stock_uom": stock_uom,
				"stock_qty": part_stock_qty,
				"customer": customer,
			})
	batch.save(ignore_permissions=True)

def retry_batch_distribution_on_new_batch(doc, method=None):
	"""Batch.after_insert hook: a new batch may satisfy a pending distribution.

	IMPORTANT: this runs inside the transaction of whatever created the Batch
	(e.g. a finished-goods Stock Entry submit). run_pending_batch_distribution
	commits/rolls back, which would corrupt that outer transaction (a failed
	distribution would roll back the just-inserted Batch and break the caller).
	So we enqueue the retry to run AFTER the current transaction commits, in its
	own job, fully isolated from the caller.
	"""
	lot_id = getattr(doc, "foms_lot_id", None)
	if not lot_id:
		return

	# Never run inline here (would be inside the caller's transaction). Defer to
	# after the current transaction commits. On sites without a worker the
	# scheduler fallback (cron) still retries pending distributions.
	frappe.enqueue(
		"erpnext.controllers.erp_api.run_pending_batch_distribution",
		queue="default",
		enqueue_after_commit=True,
		lot_id=lot_id,
	)

def run_pending_batch_distribution(lot_id=None, auto_commit=True):
	"""Retry pending Batch Distribution logs whose target Batch now exists.

	Runs as its own job (enqueued from Batch.after_insert after commit) or from
	the scheduler. Each item is wrapped in a SAVEPOINT so a failure never
	corrupts the surrounding transaction. `auto_commit` persists results at the
	end; pass False when running inside another transaction that will commit.
	"""
	now_time = get_datetime()
	old_range = now_time - timedelta(days=10)

	conditions = """
		status in ('Unknown', 'Failed')
		and data_type = 'Batch'
		and endpoint = 'update_batch_distribution'
		and created_on between %(old_range)s and %(now_time)s
	"""
	params = {"old_range": old_range, "now_time": now_time}

	if lot_id:
		conditions += " and data_name = %(data_name)s"
		params["data_name"] = f"Batch Distribution {lot_id}"

	data_list = frappe.db.sql(
		f"""
		select name, raw_data, data_name
		from `tabFOMS Data Mapping`
		where {conditions}
		""",
		params,
		as_dict=1,
	)

	errors = []
	for d in data_list:
		data = json.loads(d.raw_data)
		pending_lot = data.get("lotId")
		breakdown = data.get("breakdown") or []
		if isinstance(breakdown, str):
			breakdown = json.loads(breakdown or "[]")

		if not pending_lot:
			continue

		batch_id = frappe.db.get_value("Batch", {"foms_lot_id": pending_lot}, "name")
		if not batch_id:
			# batch still not available, leave the log pending
			continue

		make_in_progress(d.name)
		# Use a SAVEPOINT instead of a global commit/rollback so this retry never
		# corrupts the caller's transaction (e.g. a finished-goods Stock Entry
		# submit that just inserted the Batch and triggered this via after_insert).
		savepoint = f"batch_dist_{d.name}"
		frappe.db.savepoint(savepoint)
		try:
			_apply_batch_distribution(batch_id, breakdown)
			update_data_result(
				data_type="Batch",
				data_name=d.data_name,
				result_name=batch_id,
				result_doctype="Batch",
				name_id=d.name,
			)
		except Exception as e:
			# roll back only this item's changes, keep the caller's work intact
			frappe.db.rollback(save_point=savepoint)
			mark_failed(d.name, error_message=str(e))
			errors.append({
				"data_name": d.data_name,
				"error": str(e),
				"traceback": frappe.get_traceback(),
			})

	if auto_commit:
		frappe.db.commit()

	if errors:
		frappe.log_error(
			message=json.dumps(errors),
			title="Error in run_pending_batch_distribution",
		)

def run_pending_mix_product():
	from erpnext.controllers.foms import (
		_submit_salad_finished_goods_now,
		get_existing_mix_stock_entry,
		mix_children_ready,
	)

	now_time = get_datetime()
	old_range = now_time - timedelta(days=10)

	errors = []

	data_list = frappe.db.sql(
		"""
		select name, raw_data, data_name
		from `tabFOMS Data Mapping`
		where status in ('Unknown', 'Failed')
			and data_type = 'Stock Entry'
			and endpoint = 'submit_salad_finished_goods'
			and created_on between %s and %s
		""",
		(old_range, now_time),
		as_dict=1,
	)
	for d in data_list:
		data = json.loads(d.raw_data)
		salad_lot_id = data.get("lot_id")
		if not salad_lot_id:
			continue

		# lot already produced a repack: mark the log as complete (Mapped) like a
		# finished process and move on
		existing_se = get_existing_mix_stock_entry(salad_lot_id)
		if existing_se:
			update_data_result(
				data_type="Stock Entry",
				data_name=d.data_name,
				result_name=existing_se,
				result_doctype="Stock Entry",
				name_id=d.name,
			)
			continue

		children = data.get("children") or []
		if isinstance(children, str):
			children = json.loads(children or "[]")

		# wait until every child batch (from other work orders) exists and has stock
		if not mix_children_ready(children):
			continue

		savepoint = f"pending_mix_{d.name}"
		frappe.db.savepoint(savepoint)
		try:
			_submit_salad_finished_goods_now(data)
		except Exception as e:
			frappe.db.rollback(save_point=savepoint)
			mark_failed(d.name, error_message=str(e))
			errors.append({
				"data_name": d.data_name,
				"error": str(e),
				"traceback": frappe.get_traceback()
			})

	frappe.db.commit()

	if errors:
		frappe.log_error(message=json.dumps(errors), title="Error in scheduled mix product")
		err_msg = "\n".join([f"{e['data_name']}:\n{e['error']}\n{e['traceback']}" for e in errors])
		frappe.throw(_(f"Errors occurred during scheduled mix product:\n{err_msg}"))

@frappe.whitelist()
def submit_salad_finished_goods(data=None, **kwargs):
	from erpnext.controllers.foms import submit_salad_finished_goods as _submit_salad_finished_goods

	if data is None:
		data = kwargs

	return _submit_salad_finished_goods(data)

from erpnext.gp_erp.doctype.request.request import process_bulk_upload_requests as _process_bulk_upload_requests

@frappe.whitelist()
def bulk_upload_requests(csv_content, auto_submit=0):
	"""
	Create or merge draft Requests from a forecast CSV in one call.
	Rows are grouped by (Delivery Date, Customer, Department); one Request per group.
	"""
	frappe.has_permission("Request", "create", throw=True)
	if flt(auto_submit):
		frappe.has_permission("Request", "submit", throw=True)
	return _process_bulk_upload_requests(csv_content, auto_submit=auto_submit)
