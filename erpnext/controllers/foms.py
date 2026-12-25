import frappe, erpnext
from erpnext.gp_erp.doctype.foms_integration_settings.foms_integration_settings import FomsAPI,is_enable_integration, get_farm_id
from frappe.core.doctype.sync_log.sync_log import get_pending_log
from frappe.utils import cint, flt, cstr, get_time, getdate,add_days, get_datetime, now, get_link_to_form
from erpnext.accounts.party import get_party_details
from erpnext.foms.doctype.foms_data_mapping.foms_data_mapping import create_foms_data, make_in_progress, update_data_result, enqueue_foms_job, should_run_now
from erpnext.manufacturing.doctype.work_order.work_order import make_work_order
from frappe import _
from frappe.core.doctype.sync_log.sync_log import update_success, create_log, delete_log, set_error

import json, math, re
from erpnext import get_company_currency, get_default_company
from bs4 import BeautifulSoup as bs
from erpnext.stock import get_warehouse_account_map, get_item_account
from erpnext.stock.doctype.batch.batch import get_batch_qty, get_batches, make_batch
from erpnext.stock.serial_batch_bundle import get_batch_nos
from frappe.utils import strip_html_tags
from requests.exceptions import ConnectionError, Timeout


"""
Make Supplier from ERP to FOMS
can update or delete
supplierID = foms_id
"""

DEFAULT_LEAD_TIME = 14

# VARIABLE
OPERATION_MAP = {
	"Nursery":1,
	"Seeding":1,
	"Transfer + Growth":2,
	"Harvesting":3,
	"Packaging":3
}

OPERATION_MAP_NAME = {
	1:"Seeding",
	2:"Transplanting",
	3:"Harvesting",
}

OPERATION_MAP_BY_NAME = {
	"Seeding":1,
	"Transplanting":2,
	"Harvesting":3,
}

# FOMS UOM to ERP UOM
UOM_MAP = {
	"L":"Litre",
	"l":"Litre",
	"g":"Gram",
	"kg":"Kg",
	"unit":"Unit",
	"ml":"Millilitre",
}

UOM_MAP_REV = {
    "Litre": "L",
    "Gram": "g",
    "Kg": "kg",
    "Unit": "unit",
    "Millilitre": "ml"
}

# see on hooks.py on sync_log_method
METHOD_MAP = {
	"Supplier":1,
	"Customer":2,
	"Warehouse":3,
	"Purchase Receipt":4,
	"Sales Order":5,
	"Stock Reconciliation":6,
	"Scrap Request":7,
	"Department":8,
	"Delivery Note":9,
	"Request":10,
	"Stock Entry":11,
	"Batch":12,
}

UOM_KG_CONVERTION = {
	"Gram":1000,
	"Litre":1,
	"Millilitre":1000
}

TRANFER_AGAIN = 'Job Card'
ITEM_GROUP_NOT_SYNC = ['Products', "Fixed Assets", "Services"]
COMPANY_ALLOWED_WITH_FOMS = ["Greenphyto Pte Ltd", "Greenphyto Tech Sdn Bhd"]

def is_allowed_foms_company(company=None, doc=None):
	if not COMPANY_ALLOWED_WITH_FOMS:
		return True

	company_name = company
	if not company_name and doc:
		company_name = doc.get("company")

	if not company_name:
		company_name = get_default_company()

	return company_name in COMPANY_ALLOWED_WITH_FOMS

def get_uom(uom_foms, default=""):
	uom_foms = uom_foms or default or'kg'
	uom = UOM_MAP.get(uom_foms) or UOM_MAP.get(uom_foms.lower())

	if not uom:
		uom = frappe.db.exists("UOM", uom_foms)
	
	if not uom:
		frappe.throw(_(f"Missing UOM for {uom_foms}"), frappe.DoesNotExistError)
	
	return uom

def convert_uom(uom):
	for key, val in UOM_MAP.items():
		if val == uom:
			return key
	
	return 'kg'

def get_foms_settings(field):
	return frappe.db.get_single_value("FOMS Integration Settings", field)


def get_deleted_document(doctype, docname):
	exists = frappe.db.exists("Deleted Document", {"deleted_doctype":doctype, "deleted_name":docname})
	if exists:
		data = frappe.get_value("Deleted Document", exists, "data")
		doc_data = frappe._dict(json.loads(data))
		return doc_data
	
	return {}

def get_operation_number(operation):
	return OPERATION_MAP_BY_NAME.get(operation) or 1

def get_previous_operation(operation):
	if operation == "Manufacture":
		return OPERATION_MAP_NAME.get(3)
	else:
		cur_no = OPERATION_MAP_BY_NAME.get(operation) or 1
		if cur_no == 1:
			return ""
		
		prev_no = cur_no - 1
		return OPERATION_MAP_NAME.get(prev_no)

def get_default_wip_account(company):
	warehouse_account = get_warehouse_account_map(company)
	return warehouse_account['WIP']

def get_default_expense_production_account(company):
	expense_account = frappe.get_value("Company", company, "default_cost_expense_account" )
	if not expense_account:
		frappe.throw(_("Please set Default Cost Expense Account in {} Company Settings".format(company)))

	return expense_account
	
class GetData():
	def __init__(self, data_type, get_data, get_key_name, post_process, doc_type="", show_progress=False, manual_save_log=False):
		self.data_type = data_type
		self.show_progress = show_progress
		self.get_data = get_data
		self.get_key_name = get_key_name
		self.post_process = post_process
		self.manual_save_log = manual_save_log
		self.doc_type = doc_type or data_type
		self._log_name = None
	
	def setup(self):
		self.api = FomsAPI()
		self.farm_id = get_farm_id()

	def run(self):
		self.setup()
		title = f"Get FOMS {self.data_type}..."
		def show_progress_bar(percent):
			if self.show_progress:
				frappe.publish_realtime("progress_foms_download", {
					"percent":percent,
					"title":title
				})

		data = self.get_data(self)

		def do_create(i):
			d = frappe._dict(data[i])

			# pull to foms data mapping
			result = None
			try:
				result = self.post_process(self, d)
			except Exception as e:
				print(e)
			
			if result:
				if not self.manual_save_log:
					key_name = self._log_name or self.get_key_name(d)
					save_log(self.doc_type, result, key_name, d)

			percent = (i+1)/total_count*100
			if i % 10 == 0:
				show_progress_bar(percent)

		
		total_count = len(data)
		for i in range(total_count):
			do_create(i)

# ###### TOOLS ###### #

# for create one-by-obe log, based on doctype and name
DOCTYPE_WITHOUT_DELETE_LOG = ["Stock Reconciliation"]
def sync_log(doc, method=""):
	method_id = METHOD_MAP.get(doc.get("doctype"))
	if not method_id:
		return

	if not is_enable_integration():
		return 
	
	cancel = doc.docstatus == 2


	if doc.flags.ignore_syncing:
		return

	if cancel:
		if delete_log(doc.doctype, doc.name) and doc.doctype not in DOCTYPE_WITHOUT_DELETE_LOG:
			return

	log_name = create_log(doc.doctype, doc.name, method=method_id, doc_method=method)

	try:
		start_sync_enquee(log_name)
	except:
		pass

def start_sync_enquee(log_name):
	log = frappe.get_doc("Sync Log", log_name)
	log.sync()

def sync_controller(doctype, controller):
	if not is_enable_integration():
		return 
		
	api = FomsAPI()

	logs = get_pending_log({"doctype": doctype})
	count = len(logs)
	i = 0
	for log in logs:
		# create new if not have
		if log.update_type == "Update":
			try:
				controller(log, api=None)
				# keep what already reached FOMS, or it is sent again on the next run
				frappe.db.commit()
			except Exception as e:
				error = json.dumps({"error": cstr(e), "traceback": frappe.get_traceback()})
				frappe.db.rollback()
				# an unreachable FOMS never saw the record, so it costs no retry
				unreachable = isinstance(e, (ConnectionError, Timeout))
				set_error(log.name, error, count=not unreachable)
				frappe.db.commit()
				# FOMS is unreachable, leave the rest for the next run
				if unreachable:
					break
		
		show_progress(i, count)
		i+=1
	show_progress(i, count)

def update_reff_id(res, doc, key_name):
	if res and 'id' in res:
		doc.db_set("foms_id", res['id'])
		doc.db_set("foms_name", res.get(key_name))

def save_log(doc_type, data_name, key_name, data):
	map_doc = create_foms_data(doc_type, key_name, data)
	map_doc.doc_type = doc_type
	map_doc.doc_name = data_name
	map_doc.save()

def show_progress(current=0, total=100):
	if not current:
		return
	
	percent = current/total*100
	frappe.publish_progress(percent, title="Sync FOMS data..")
	frappe.publish_realtime(
		event="foms_sync_progress",
		message={
			"percent":percent
		}
	)


# ###### ***** ##### #


# RAW MATERIAL (GET)
def get_raw_material(show_progress=False, reff_no=""):
	def get_data(gd):
		raw = gd.api.get_raw_material(gd.farm_id, reff_no=reff_no)
		data = raw.get("items")
		return data

	def post_process(gd, log):
		try:
			result = create_raw_material(log) 
			return result
		except Exception as e:
			print("Error: ", e)

	def get_key_name(log):
		return log.get("rawMaterialRefNo")
	
	GetData(
		data_type = "Item",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress
	).run()


# PRODUCTS (GET)
def get_products(show_progress=False):
	def get_data(gd):
		raw = gd.api.get_products(gd.farm_id)
		data = raw.get("items")
		return data

	def post_process(gd, log):
		return create_products(log) 

	def get_key_name(log):
		return log.get("productID")
	
	GetData(
		data_type = "Item",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress
	).run()


# EQUIPTMENT (GET)
# Pending

# RECIPE (GET)
def get_recipe(show_progress=False, item_code=""):
	submit = get_foms_settings("auto_submit_bom")

	def get_data(gd):
		if not item_code:
			data = gd.api.get_product_list_for_recipe(gd.farm_id)
		else:
			product_id = frappe.get_value("Item", item_code, "foms_product_id")
			data = [frappe._dict({'id':product_id})]
		
		return data

	def post_process(gd, log):
		product_id =  log.get("id")
		raw = gd.api.get_product_process(gd.farm_id, product_id)
		version = raw.get("productVersionName")
		item_code = frappe.get_value("Item", {"foms_product_id": product_id})
		gd._log_name = f"Get BOM {item_code} version {version}"
		return create_bom_products(raw, product_id, submit)

	def get_key_name(log):
		return log.get("productId")
	
	GetData(
		data_type = "Recipe",
		doc_type="BOM",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress
	).run()

def get_product_storage_duration(product_id, api=None):
	if not api:
		api = FomsAPI()
	farm_id = get_foms_settings("farm_id")
	res = api.get_recipe(farm_id, product_id)
	return res.get("recipeControlForStorage", {}).get("recipeControlValue") or 30
	
# WAREHOUSE
def sync_warehouse(doc, method=""):
	sync_log(doc, method)

	# The sync stores the FOMS reference on its own copy of the document. Put it on this one too,
	# otherwise the form gets a copy without it and the next save clears it.
	reference = frappe.db.get_value("Warehouse", doc.name, ["foms_id", "foms_name"], as_dict=True)
	if reference:
		doc.update(reference)

def update_warehouse():
	sync_controller("Warehouse", _update_warehouse)

def get_foms_warehouse_code(doc):
	"""Return the FOMS warehouseID (12 characters at most), unique among ERP warehouses."""
	if doc.foms_id and doc.foms_name:
		return doc.foms_name

	code = doc.name[:12]
	number = 2
	while frappe.db.exists("Warehouse", {"foms_name": code, "name": ["!=", doc.name]}):
		suffix = f"-{number}"
		code = doc.name[:12 - len(suffix)] + suffix
		number += 1

	return code

def _update_warehouse(log, api=None):
	if not api:
		api = FomsAPI()

	api.log = log

	if log.update_type != "Delete":
		farm_id = get_foms_settings("farm_id")
		name = frappe.db.exists("Warehouse", log.docname)
		if name:
			doc = frappe.get_doc("Warehouse", log.docname)
			if not is_allowed_foms_company(doc=doc):
				return

			wh_id = get_foms_warehouse_code(doc)
			data = {
				"farmId": farm_id,
				"warehouseID": wh_id,
				"warehouseName": doc.warehouse_name,
				"countryCode": "SG", # not yet
				"capacity": 0,
				"uom": "Kg", # not yet
				"address": "",
				"noRackRow": cint(doc.row_no),
				"noRackLevel": cint(doc.level_no),
				"noOfLane": cint(doc.lane_no),
				"isFromERP": True
			}

			if doc.foms_id:
				data["id"] = doc.foms_id 

			res = api.update_warehouse(data)
			if res and "id" in res:
				# keep `modified`, the form that triggered this sync is still using it
				doc.db_set({"foms_id": res["id"], "foms_name": res.get("warehouseID")}, update_modified=False)
			return res
	else:
		doc_data = get_deleted_document("Warehouse", log.docname)
		if not doc_data:
			return
		
		res = api.delete_warehouse(doc_data.foms_id)

def sync_all_warehouse(show_progress=False):
	# foms to erp
	foms_all_warehouses()

	# find not exist foms id 
	docs = frappe.db.get_all("Warehouse", {"foms_id": ['is', 'not set']})
	for d in docs:
		# generate log
		create_log("Warehouse", d.name, method=METHOD_MAP.get("Warehouse"))

	# from erp to foms
	update_warehouse()

	return True

def foms_all_warehouses():
	farm_id = get_farm_id()
	api = FomsAPI()
	data = api.get_all_warehouse(farm_id)
	company = erpnext.get_default_company()
	for d in data.get("items", []):
		# not yet finish
		wh_name = d.get("warehouseName")
		name = frappe.db.get_value("Warehouse", wh_name)
		if not name:
			abbr = frappe.get_cached_value("Company", company, "abbr")
			wh_name = wh_name + " - "+abbr
			name = frappe.db.get_value("Warehouse", wh_name)

		if name:
			frappe.db.set_value("Warehouse", name, "foms_id", d['id'])
			frappe.db.set_value("Warehouse", name, "foms_name", d['warehouseID'])
		else:
			# create warehouse
			doc = frappe.new_doc("Warehouse")
			doc.warehouse_name = wh_name
			doc.foms_id = d['id']
			doc.foms_name = d['warehouseID']
			doc.flags.ignore_syncing = True
			doc.insert()
			print("Create", wh_name)

# RAW MATERIAL RECEIPT
def update_stock_receipt():
	sync_controller("Purchase Receipt", _update_stock_receipt)

def _update_stock_receipt(log, api=None):
	if not api:
		api = FomsAPI()

	api.log = log  # working with log
	doc = frappe.get_doc("Purchase Receipt", log.docname)

	if not is_allowed_foms_company(doc=doc):
		return

	if doc.docstatus == 2:
		_delete_receipt_batches(doc, api)
		return

	for d in doc.get("items"):
		if d.item_group in ITEM_GROUP_NOT_SYNC:
			continue

		for batch_no in get_receipt_row_batches(d):
			batch = frappe.db.get_value("Batch", batch_no, ["foms_id", "expiry_date"], as_dict=1)
			if not batch or cint(batch.foms_id):
				continue

			warehouse_id = cint(frappe.get_value("Warehouse", d.warehouse, "foms_id"))
			supplier_id = cint(frappe.get_value("Supplier", doc.supplier, "foms_id"))
			raw_id = cint(frappe.get_value("Item", d.item_code, "foms_raw_id"))

			# balance of this batch only, expired and reserved stock is still physically there
			qty = flt(
				get_batch_qty(
					batch_no, d.warehouse, for_stock_levels=True, ignore_reserved_stock=True
				)
			)

			# need convert current PR receive to item default
			data = {
				"id": 0,
				"rawMaterialId": raw_id,
				"batchRefNo": batch_no,
				"dateOfCreation": doc.creation,
				"expiryDate": add_days( getdate(batch.expiry_date), -1),
				"warehouseId": warehouse_id,
				"supplierId": supplier_id,
				"quantity": qty
			}

			res = api.update_raw_material_receipt(data)
			if res:
				frappe.db.set_value("Batch", batch_no, "foms_id", res.get('id'))
				frappe.db.set_value("Batch", batch_no, "foms_name", res.get('batchRefNo'))

def get_receipt_row_batches(row):
	# since v15 the batch can live in the Serial and Batch Bundle instead of the row
	if row.batch_no:
		return [row.batch_no]

	return list(get_batch_nos(row.serial_and_batch_bundle))

def _delete_receipt_batches(doc, api):
	# cancel clears batch and bundle on the receipt rows, so read them from the ledger
	voucher = {"voucher_type": doc.doctype, "voucher_no": doc.name}
	batch_nos = set(frappe.db.get_all("Stock Ledger Entry", voucher, pluck="batch_no"))
	bundles = frappe.db.get_all("Serial and Batch Bundle", voucher, pluck="name")
	if bundles:
		batch_nos.update(
			frappe.db.get_all("Serial and Batch Entry", {"parent": ("in", bundles)}, pluck="batch_no")
		)

	for batch_no in filter(None, batch_nos):
		batch = frappe.db.get_value("Batch", batch_no, ["foms_id", "reference_name"], as_dict=1)
		deleted = not batch
		if deleted:
			batch = get_deleted_document("Batch", batch_no)

		# a batch that existed before this receipt stays in FOMS
		if batch.get("reference_name") != doc.name or not cint(batch.get("foms_id")):
			continue

		api.delete_batch_no(cint(batch.get("foms_id")))
		if not deleted and api.last_result.status_code == 200:
			frappe.db.set_value("Batch", batch_no, {"foms_id": None, "foms_name": None})

# RAW MATERIAL RECEIPT
def update_stock_entry_receipt():
	sync_controller("Purchase Receipt", _update_stock_entry_receipt)

def _update_stock_entry_receipt(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Stock Entry", log.docname)

	if doc.purpose in ['Repack', 'Manufacture']:
		return

	# find overide
	for d in doc.get("items"):
		entries = {} if d.batch_no else get_batch_nos(d.serial_and_batch_bundle)
		for batch_no in get_receipt_row_batches(d):
			batch_foms_id = cint(frappe.get_value("Batch", batch_no, "foms_id"))

			expiry_date = frappe.get_value("Batch", batch_no, "expiry_date")
			warehouse_id = cint(frappe.get_value("Warehouse", d.t_warehouse, "foms_id"))
			supplier_id = cint(frappe.get_value("Supplier", doc.from_supplier, "foms_id"))
			raw_id = cint(frappe.get_value("Item", d.item_code, "foms_raw_id"))

			# a bundle can hold several batches, each with its own share of the row
			qty = abs(flt(entries[batch_no].qty)) if len(entries) > 1 else d.transfer_qty

			# need convert current PR receive to item default
			data = {
				"id": batch_foms_id,
				"rawMaterialId": raw_id,
				"batchRefNo": batch_no,
				"dateOfCreation": doc.creation,
				"expiryDate": add_days( getdate(expiry_date), -1),
				"warehouseId": warehouse_id,
				"supplierId": supplier_id,
				"quantity": qty
			}

			api.log = log  # working with log
			res = api.update_raw_material_receipt(data)
			if res:
				frappe.db.set_value("Batch", batch_no, "foms_id", res.get('id'))
				frappe.db.set_value("Batch", batch_no, "foms_name", res.get('batchRefNo'))

# erpnext.controllers.foms.push_batch
def push_batch():
	api = FomsAPI()

	# this only if 1 batch 1 warehouse
	data = frappe.db.sql("""
		SELECT 
			s.warehouse,
			s.batch_no,
			b.item,
			b.expiry_date,
			b.foms_id,
			b.creation,
			(s.actual_qty) AS qty,
			b.reference_name,
			b.reference_doctype
		FROM
			`tabStock Ledger Entry` s
				LEFT JOIN
			`tabBatch` b ON s.batch_no = b.name
		WHERE
			s.is_cancelled = 0
		GROUP BY s.warehouse , s.batch_no
	""", as_dict=1)
	for d in data:		
		if not d.item or "TEST" in d.item:
			continue

		warehouse_id = frappe.get_value("Warehouse", d.warehouse, "foms_id")
		# supplier_id = frappe.get_value("Supplier", doc.supplier, "foms_id")
		raw_id = frappe.get_value("Item", d.item, "foms_raw_id")

		qty = d.qty

		# supplier
		if d.reference_doctype in ['Purchase Receipt']:
			supplier_name = frappe.get_value(d.reference_doctype, d.reference_name, "supplier")
			supplier_id = frappe.get_value("Supplier", supplier_name, "foms_id")
		else:
			supplier_id = "226" # temporary use Bio-Flora

		# need convert current PR receive to item default
		data = {
			"id": cint(d.foms_id),
			"rawMaterialId": raw_id,
			"batchRefNo": d.batch_no,
			"dateOfCreation": getdate(d.creation),
			"expiryDate": add_days( getdate(d.expiry_date), -1),
			"warehouseId": warehouse_id,
			"supplierId": supplier_id,
			"quantity": qty
		}

		res = api.update_raw_material_receipt(data)
		if res:
			frappe.db.set_value("Batch", d.batch_no, "foms_id", res.get('id'))
			frappe.db.set_value("Batch", d.batch_no, "foms_name", res.get('batchRefNo'))

def create_foms_batch(batch_no, warehouse="", qty=0):
	batch = frappe.get_doc("Batch", batch_no)
	if cint(batch.foms_id):
		return batch.foms_id
	
	api = FomsAPI()
	# else sync batch
	raw_id = frappe.get_value("Item", batch.item, "foms_raw_id")
	if not warehouse:
		batch_stock = get_batch_qty(batch.name)
		wip_warehouse = get_foms_settings("wip_warehouse")
		for d in batch_stock:
			if d.warehouse == wip_warehouse:
				continue
			
			_create_foms_batch(batch.name, d.warehouse, d.qty)
	else:
		_create_foms_batch(batch.name, warehouse, qty)

def _create_foms_batch(batch_no, warehouse="", qty=0):
	batch = frappe.get_doc("Batch", batch_no)
	if cint(batch.foms_id):
		return batch.foms_id
	
	api = FomsAPI()
	# else sync batch
	raw_id = frappe.get_value("Item", batch.item, "foms_raw_id")
	supplier_id = frappe.get_value("Supplier", batch.supplier, "foms_id") 
	expiry_date = batch.expiry_date
	if not expiry_date:
		expiry_date = add_days(getdate(), 365*3)

	data = {
		"id": cint(batch.foms_id),
		"rawMaterialId": raw_id,
		"batchRefNo": batch.name,
		"dateOfCreation": getdate(batch.creation),
		"expiryDate": add_days( getdate(expiry_date), -1),
		"warehouseId": frappe.get_value("Warehouse", warehouse, "foms_id"),
		"supplierId": supplier_id,
		"quantity": qty
	}
	res = api.update_raw_material_receipt(data)
	if res:
		frappe.db.set_value("Batch", batch.name, "foms_id", res.get('id'))
		frappe.db.set_value("Batch", batch.name, "foms_name", res.get('batchRefNo'))

# STOCK ENTRY
def update_stock_entry(log, api=""):
	company = frappe.get_value("Stock Entry", log.docname, "company")
	if not is_allowed_foms_company(company=company):
		return

	purpose = frappe.get_value("Stock Entry", log.docname, "purpose")
	if purpose == "Material Transfer":
		_update_material_transfer(log, api)
	elif purpose == "Material Receipt":
		_update_stock_entry_receipt(log, api)


# MATERIAL TRANSFER
def update_material_transfer():
	sync_controller("Stock Entry", _update_material_transfer)

def _update_material_transfer(log, api=None):
	if not api:
		api = FomsAPI()

	purpose = frappe.get_value("Stock Entry", log.docname, "purpose")
	if purpose != "Material Transfer":
		return
	
	doc = frappe.get_doc("Stock Entry", log.docname)

	for d in doc.get("items"):

		warehouse_id = frappe.get_value("Warehouse", d.t_warehouse, "foms_id")

		# need convert current PR receive to item default
		data = {
			"batchRefNo": d.batch_no,
			"warehouseId": warehouse_id
		}

		api.log = log  # working with log
		res = api.update_material_transfer(data)

# SUPPLIER (POST)
def sync_all_supplier(show_progress=False):

	# matching existing first
	foms_all_supplier()
	
	# find not exist foms id 
	suppliers = frappe.db.get_all("Supplier", {"foms_id": ['is', 'not set']})
	for d in suppliers:
		# generate log
		create_log("Supplier", d.name, method=METHOD_MAP.get("Supplier"))

	# push the log
	update_foms_supplier()

	return True

def foms_all_supplier():
	farm_id = get_farm_id()
	api = FomsAPI()
	data = api.get_all_supplier(farm_id)
	for d in data.get("items", []):
		# not yet finish
		name = d.get("supplierName")
		frappe.db.set_value("Supplier", {"supplier_name": name}, "foms_id", d['id'])
		frappe.db.set_value("Supplier", {"supplier_name": name}, "foms_name", d['supplierRefNo'])

def update_foms_supplier():
	sync_controller("Supplier", _update_foms_supplier)


def _update_foms_supplier(log, api=None):
	if not api:
		api = FomsAPI()

	if not is_allowed_foms_company(frappe.db.get_value("Supplier", log.docname, "company")):
		return

	api.log = log

	exists = frappe.get_value("Supplier", log.docname)
	if not exists:
		set_error(log.name, "Record not found")
		return

	if log.update_type != "Delete":
		supplier = frappe.get_doc("Supplier", log.docname)
		if cint(supplier.disabled) == 1:
			return
		farm_id = get_farm_id()
		address = get_html_text(supplier.primary_address)
		details = get_party_details(supplier.name, party_type="Supplier")
		if not address:
			address = get_html_text(details.address_display or details.company_address_display or "")

		data = {
			"farmId": farm_id,
			"id": cint(supplier.foms_id),
			"supplierID": supplier.supplier_code,
			"supplierName": supplier.supplier_name,
			"address": address,
			"contact": supplier.mobile_no or  details.contact_mobile or "",
			"email": supplier.email_id or details.contact_email or "user@example.com",
			"creditLimit": 0,
			"creditTermID": 0,
			"contactPerson": details.contact_person,
			"countryCode": frappe.db.get_single_value('FOMS Integration Settings', "country_id"),
			"rmDeviceIds": "",
			"rmDeviceId":  [],
			"isFromErp": True
		}

		if supplier.foms_id:
			data['Id'] = supplier.foms_id
	
		res = api.create_or_update_supplier(data)
		update_reff_id(res, supplier, "supplierID")

	else:
		doc_data = get_deleted_document("Supplier", log.docname)
		if not doc_data:
			return
		
		res = api.delete_supplier(doc_data.foms_id)


# CUSTOMER (POST)
def sync_all_customer(show_progress=False):
	foms_all_customer()

	# find not exist foms id 
	customers = frappe.db.get_all("Customer", {"foms_id": ['is', 'not set']})
	for d in customers:
		# generate log
		create_log("Customer", d.name, method=METHOD_MAP.get("Customer"))

	# push the log
	update_foms_customer()

	return True

# def delete_customer


def foms_all_customer(show_progress=False):
	farm_id = get_farm_id()
	api = FomsAPI()
	data = api.get_all_customer(farm_id)
	for d in data.get("items", []):
		# not yet finish
		name = d.get("customerName")
		frappe.db.set_value("Customer", {"customer_name": name}, "foms_id", d['id'])
		frappe.db.set_value("Customer", {"customer_name": name}, "foms_name", d['customerRefNo'])

def update_foms_customer():
	sync_controller("Customer", _update_foms_customer)

def _update_foms_customer(log, api=None):
	if not api:
		api = FomsAPI()

	if not is_allowed_foms_company(frappe.db.get_value("Customer", log.docname, "company")):
		return
	
	api.log = log

	exists = frappe.get_value("Customer", log.docname)
	if not exists:
		set_error(log.name, "Record not found")
		return

	if log.update_type != "Delete":
		customer = frappe.get_doc("Customer", log.docname)
		if cint(customer.disabled) == 1:
			return
		
		details = get_party_details(customer.name, party_type="Customer")
		farm_id = get_farm_id()
		
		address = get_html_text(customer.primary_address)
		if not address:
			details = get_party_details(customer.name, party_type="Customer")
			address = get_html_text(details.address_display or details.company_address_display or "")

		shipping_address = get_html_text(details.get("shipping_address") or address)

		customer_name = customer.customer_name
		cust_id = customer.customer_code
		if cust_id == "C00008":
			customer_name = "Cash Sales"

		data = {
			"farmId": farm_id,
			"customerRefNo": cust_id,
			"customerName": customer_name,
			"address": address,
			"contact": customer.mobile_no or  details.contact_mobile or "" ,
			"email": customer.email_id or details.contact_email or "user@example.com",
			"creditLimit": 0,
			"creditTermID": 0,
			"contactPerson": details.contact_person or "",
			"countryCode": frappe.db.get_single_value('FOMS Integration Settings', "country_id"),
			"deliveryAddress": shipping_address,
		}

		if customer.foms_id:
			data['Id'] = customer.foms_id

		res = api.create_or_update_customer(data)
		update_reff_id(res, customer, "customerRefNo" )
	else:
		doc_data = get_deleted_document("Customer", log.docname)
		if not doc_data:
			return
		
		res = api.delete_customer(doc_data.foms_id)

# PACKAGING (GET)
def get_packaging(show_progress=False, item_code=""):
	api = FomsAPI()
	filters = {"foms_product_id":['!=', 0]}
	if item_code:
		filters['item_code'] = item_code

	data = frappe.db.get_all("Item", filters, ['name', 'foms_product_id'])
	for d in data:
		packs = api.get_packaging(d.foms_product_id)
		# update existing packaging/create new
		# the sync to items, if not have added if no ignore
		doc = frappe.get_doc("Item", d.name)
		default_item_pack = None
		for d in packs or []:
			pack_name = create_packaging(d)
			exists = False
			for row in doc.get("packaging"):
				if row.package_item:
					default_item_pack = row.package_item
				if row.packaging == pack_name:
					exists = True

			if not exists:
				row = doc.append("packaging")
				row.packaging = pack_name
				row.package_item = default_item_pack

		doc.save()

def create_packaging(log):
	name = frappe.get_value("Packaging", log.get("packageName"))
	log = frappe._dict(log)
	if not name:
		doc = frappe.new_doc("Packaging")
		doc.title = log.packageName[:159]
		doc.description = log.packageName
		doc.package_type = log.packageType
		doc.foms_id = log.id		
	else:
		doc = frappe.get_doc("Packaging", name)
		doc.foms_id = log.id		
		doc.description = log.packageName

	doc.quantity = log.packageWeight
	doc.uom = get_uom(log.uom, "g")
	factor = UOM_KG_CONVERTION.get(doc.uom) or 1
	doc.total_weight = flt(doc.quantity/factor)

	if doc.is_new():
		doc.insert(ignore_permissions=1)
	else:
		doc.save()

	return doc.name

# BATCH (GET)
def get_batch(show_progress=False):
	def get_data(gd):
		data = gd.api.get_all_batch()
		if "items" in data:
			return data.get("items")
		return {}

	def post_process(gd, log):
		return create_batch(log) 

	def get_key_name(log):
		return log.get("batchRefNo")
	
	GetData(
		data_type = "Batch",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress
	).run()

def create_batch(log):
	log = frappe._dict(log)
	name = frappe.db.get_value("Batch", log.batchRefNo)
	if not name:
		doc = frappe.new_doc("Batch")
		doc.batch_id = log.batchRefNo
		item_code = frappe.db.get_value("Item", {"foms_raw_id": cstr(log.rawMaterialId)})
		if not item_code:
			return ""
		doc.item = item_code
	else:
		doc = frappe.get_doc("Batch", name)
	shelf_life_in_days = frappe.db.get_value(
		"Item", doc.item, ["shelf_life_in_days"]
	) or 0
	doc.manufacturing_date = getdate(log.dateOfCreation) or getdate()
	doc.expiry_date = getdate(log.expiryDate) or add_days(getdate(), shelf_life_in_days)
	doc.foms_id = log.id
	if doc.is_new():
		doc.insert(ignore_permissions=1)
	else:
		doc.save()

	name = doc.name

	return name

def get_stock_batch(show_progress=False):
	def get_data(gd):
		data = gd.api.get_all_batch()
		return [data]

	def post_process(gd, log):
		try:
			return crate_batch_stock_recon(log) 
		except Exception as e:
			print("Error: ", e)

	def get_key_name(log):
		date = get_datetime()
		name = f"Sync Stock Batch on {date}"
		return name
	
	GetData(
		data_type = "Batch",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress
	).run()

# create stock recon from FOMS
def crate_batch_stock_recon(data={}, log_name="", dummy=False):
	if log_name:
		log = frappe.get_doc("FOMS Data Mapping", log_name)
		data = log.get_data()

	doc = frappe.new_doc("Stock Reconciliation")
	doc.purpose = "Stock Reconciliation"
	doc.flags.ignore_syncing = 1
	missing_item = []
	already_add = []
	for d in data.get("items"):
		expiry_date = get_datetime(d.get("expiryDate"))
		if not expiry_date:
			expiry_date = get_datetime(d.get("dateOfCreation"))
		if not expiry_date:
			expiry_date = get_datetime("2000-01-01")

		if expiry_date < get_datetime():
			continue
		
		qty = flt(d.get("qtyLeft"))
		if qty <= 0:

			if dummy:
				qty = abs(flt(d.get("qtyAdd"))) or 1000
			else:
				continue

		item_data = frappe.db.get_value("Item", {'foms_raw_id':cstr(d.get("rawMaterialId"))}, ['name', "is_stock_item"], as_dict=1)
		if not item_data:
			missing_item.append( cstr(d.get("rawMaterialId")) )
			print("Missing Item", d.get("rawMaterialId") )
			continue

		if not item_data.is_stock_item:
			continue

		warehouse = frappe.db.get_value("Warehouse", {'foms_id':cstr(d.get("warehouseId"))})
		if not warehouse:
			print("Missing Warehouse", d.get("warehouseId") )
			continue

		batch_no = frappe.db.get_value("Batch", {'foms_id':d.get("id")})
		if not batch_no:
			batch_no = create_batch(d)

		key = (item_data.name, warehouse, batch_no)
		if not key in already_add:
			already_add.append(key)
		else:
			continue

		row = doc.append("items")
		row.item_code = item_data.name
		row.warehouse = warehouse
		row.qty = qty
		row.batch_no = batch_no

	if missing_item:
		missing_item = list(set(missing_item))
		count = len(missing_item)
		temp = ", ".join(missing_item)
		print(f"Missing item with {temp}, total count {count}")

	doc.flags.ignore_validate = 1
	doc.flags.ignore_mandatory = 1
	doc.insert(ignore_permissions=1)

# STOCK LEDGER ENTRY
def sync_sle(doc, method=""):
	force = frappe.flags.force
	if doc.actual_qty < 0 or not doc.batch_no:
		return

	qty = frappe.db.get_value("Stock Ledger Entry", {
		"is_cancelled":0,
		"batch_no":doc.batch_no,
		"warehouse":doc.warehouse
	}, "sum(actual_qty) as qty")
	update_foms_batch(doc.batch_no, doc.item_code, doc.warehouse, qty)

def update_foms_batch(batch_no, item_code, warehouse, qty, disable=False, expiry_date="", batch_id=0, force=False, log=None):
	item_id = frappe.get_value("Item", item_code, "foms_raw_id")
	if not item_id:
		# not raw material
		return

	if not cint(frappe.db.get_single_value("FOMS Integration Settings", "sync_sle")) and not force:
		return

	# skip sync transfer to WIP
	wip_warehouse = get_wip_warehouse()
	if warehouse in wip_warehouse:
		return
	
	api = FomsAPI()
	api.log = log
	batch_id = cint(batch_id) or frappe.get_value("Batch", batch_no, "foms_id")
	batch_exp = expiry_date or frappe.get_value("Batch", batch_no, "expiry_date")
	warehouse_id = cint(warehouse) or frappe.get_value("Warehouse", warehouse, "foms_id")
	data = {
		"rawMaterialId": item_id,
		"batchRefNo": batch_no,
		"rawMaterialTypeId": 0,
		"rawMaterialVariantTypeId": 0,
		"dateOfCreation": now(),
		"qtyAdd": 0,
		"quantity": qty,
		"quantityUOM": None,
		"totalCost": 0.0,
		"expiryDate": getdate(batch_exp),
		"lossRatePercent": 0,
		"rackNumbers": None,
		"warehouseName": None,
		"warehouseId": warehouse_id,
		"supplierId": 0,
		"isFromERP": True,
		"id": 0
	}
	if not batch_id:
		# create new batch
		res = api.update_raw_material_batch_qty(data)
		if res:
			batch_id = res.get("id")
			if batch_id:
				frappe.db.set_value("Batch", batch_no, "foms_id", batch_id)


	data['id'] = cint(batch_id)
		
	res = api.update_raw_material_batch_qty(data)

	return res

def get_wip_warehouse():
	data = [d.name for d in frappe.get_list("Warehouse", {"is_wip_warehouse":1})]
	wip_settings = frappe.get_value("Manufacturing Settings", "Manufacturing Settings", "default_wip_warehouse")
	if wip_settings:
		data.append(wip_settings)

	return data

# SALES ORDER (POST)
def update_foms_sales_order():
	sync_controller("Sales Order", _update_foms_sales_order)

def _update_foms_sales_order(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Sales Order", log.docname)
	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log

	if doc.docstatus == 0:
		return

	# skip if not stock item
	non_stock = False
	for d in doc.items:
		stock_item = frappe.get_value("Item", d.item_code, "is_stock_item")
		if not stock_item:
			non_stock = True

	is_product_bundle = len(doc.get("packed_items"))
	is_salad_order = any(d.get("is_salad_product") for d in doc.get("items"))

	if non_stock and not is_product_bundle and not is_salad_order:
		return

	if doc.docstatus == 1:
		products = []
		for table_field in ['items', 'packed_items', 'bom_item']:
			customer_foms_id = frappe.get_value("Customer", doc.customer, "foms_id")
			farm_id = get_farm_id()

			so_id = cint(doc.get("foms_id"))
			req_id = cint(doc.get("req_id"))
			use_weight_order = cint(doc.non_package_item) == 1

			
			for d in doc.get(table_field):
				product_id = frappe.get_value("Item", d.item_code, "foms_product_id")
				if not product_id:
					continue

				weight_order = False
				if d.get("is_salad_product") or use_weight_order:
					weight_order = True

				package_id = frappe.get_value("Packaging", d.uom, "foms_id")
				child_id = cint(d.get("foms_id"))
				item = {
					"isWeightOrder": weight_order,
					"productId": product_id,
					"uom": convert_uom(d.stock_uom),
					"totalNetWeight": d.stock_qty,
					"isRootInclude": "false",
					"unitPrice": d.rate,
					"id":child_id
				}

				if not weight_order:
					item["quantity"] = d.qty

				if package_id:
					item["packageId"] = cint(package_id)

				products.append(item)

		data = {
			"orderType": "One-off",
			"deliveryDate": getdate(doc.delivery_date),
			"customerId": customer_foms_id or "",
			"purchaseOrderNumber": doc.po_no or "-",
			"saleOrder": {
				"saleOrderNumber":doc.name, 
				"farmId": farm_id,
				"subSaleOrders": products,
				"id": so_id
			},
			"farmId": farm_id,
			"id":req_id
		}

		res = api.create_customer_order(data)
		if res:
			doc.foms_id = res['saleOrder']['id']
			doc.req_id = res['id']
			for d in res['saleOrder']['subSaleOrders']:
				item_code = frappe.get_value("Item", {"foms_product_id": cstr(d['productId'])})
				packaging = frappe.get_value("Packaging", {"foms_id": cstr(d['packageId'])})
				# key on product id, package id, uom, quantity, unit price
				for row in doc.get(table_field, {
					"item_code":item_code,
					"uom":packaging
				}):
					row.foms_id = d['id']
					row.db_update()
			doc.db_update()
		
	if doc.docstatus == 2:
		res = api.cancel_sales_order(doc.foms_id)

def get_foms_format(date):
	return getdate(date).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'

def update_foms_delivery():
	sync_controller("Delivery Note", _sync_delivery_note2)

def _sync_delivery_note2(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Delivery Note", log.docname)
	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log

	if doc.docstatus == 0 :
		return
	
	if doc.is_donation or doc.is_giveaway:
		api.update_log(True, "No sync for Donation and Giveaway")
		return
	
	if doc.docstatus == 2:
		if doc.foms_id:
			cancel_delivery_note(doc.foms_id, log, api)
		else:
			api.update_log(True, "No sync becuase not have FOMS ID at cancel")
		return

	if doc.foms_id:
		api.update_log(True, "Already have FOMS ID")
		return


	# skip if not stock
	non_stock = False
	for d in doc.items:
		if not d.batch_no:
			non_stock = True
	
	if non_stock:
		return

	address = doc.shipping_address or doc.company_address or doc.address_display
	address = get_html_text(address)
	remarks = get_html_text(doc.instructions)

	data = frappe._dict({
		"farmId": 0,
		"deliveryOrderRefNo": doc.name,
		"erpDeliveryOrderId": doc.name,
		"erpSaleOrderNo": doc.sales_order_no,
		"erpPurchaseOrderNo": doc.po_no,
		"customer": doc.customer,
		"customerAddress": address,
		"remarks": remarks,
		"deliveryOrderDetails": [],
		"id": cint(doc.foms_id)
	})

	for d in doc.get("items"):
		data.deliveryOrderDetails.append({
			"itemCode": d.item_code,
			"itemName": d.item_name,
			"qty": d.stock_qty,
			"uom": d.stock_uom,
			"fomsLotId":d.foms_lot_name,
			"fomsWorkOrderId": cint(d.foms_work_order),
			"remarks": get_html_text(d.description),
			"warehouse": d.warehouse,
			"batchNo": d.batch_no,
			"id": 0
		})

	res = api.create_delivery_note(data)
	if res:
		frappe.db.set_value("Delivery Note", doc.name, "foms_id", res)

def cancel_delivery_note(foms_id, log, api=None):
	if not api:
		api = FomsAPI()
	if foms_id:
		res = api.cancel_delivery_note(cint(foms_id))

def get_html_text(html_text):
	soup = bs(html_text or "", "html.parser")
	txt = soup.get_text(separator=", ")
	txt = txt.rstrip().rstrip(',')
	return txt

# REQUEST FORM
def update_foms_forecast():
	sync_controller("Request", _update_foms_forecast)

def _update_foms_forecast(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Request", log.docname)
	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log

	if doc.docstatus == 0:
		return

	def day_selected(date):
		key_list = ['isMonday', 'isTuesday', 'isWednesday', 'isThursday', 'isFriday', 'isSaturday', 'isSunday']
		day_no = getdate(date).weekday()
		return key_list[day_no]

	if doc.docstatus == 1:
		department_foms_id = frappe.get_value("Department", doc.department, "foms_id")
		farm_id = get_farm_id()

		so_id = cint(doc.get("foms_id"))
		req_id = cint(doc.get("req_id"))
		delivery_date = getdate(doc.delivery_date)
		end_delivery_date = add_days(delivery_date, 1)
		use_weight_order = cint(doc.non_package_item) == 1
		proposed_customer = cint(frappe.get_value("Customer", doc.get("proposed_customer"), "foms_id")) or 0
		products = []
		
		for d in doc.get("items") + doc.get("salad_items"):
			if d.get("is_salad_product"):
				continue
			
			temp = frappe.get_value("Item", d.item_code, ["foms_product_id", "stock_uom"], as_dict=1)
			product_id = temp.foms_product_id
			if not product_id:
				continue

			weight_order = False
			if d.get("is_salad_product") or use_weight_order:
				weight_order = True
				
			stock_uom = temp.stock_uom
			package_id = frappe.get_value("Packaging", d.uom, "foms_id")
			child_id = cint(d.get("foms_id"))
			item = {
				"isWeightOrder": weight_order,
				"productId": cint(product_id),
				"uom": convert_uom(stock_uom),
				"totalNetWeight": flt(d.get("weight")) or flt(d.get("stock_qty")),
				"isRootInclude": "false",
				"unitPrice": d.rate,
				"id":child_id
			}

			if not weight_order:
				item["quantity"] = d.qty
			
			if package_id:
				item["packageId"] = cint(package_id)

			products.append(item)

		data = {
			"orderType": "Internal / Forecast",
			"startDeliveryDate": delivery_date,
			"endDeliveryDate": end_delivery_date,
			"departmentId": department_foms_id or "",
			"proposedCustomerId": proposed_customer,
			"saleOrder": {
				"saleOrderNumber":doc.name, 
				"farmId": farm_id,
				"subSaleOrders": products,
				"id": so_id
			},
			"farmId": farm_id,
			"id":req_id
		}

		day_name = day_selected(delivery_date)
		data[day_name] = True

		res = api.create_forecast_order(data)
		if res:
			doc.foms_id = res['saleOrder']['id']
			doc.req_id = res['id']
			for d in res['saleOrder']['subSaleOrders']:
				item_code = frappe.get_value("Item", {"foms_product_id": cstr(d['productId'])})
				packaging = frappe.get_value("Packaging", {"foms_id": cstr(d['packageId'])})
				# key on product id, package id, uom, quantity, unit price
				for row in doc.get("items", {
					"item_code":item_code,
					"uom":packaging
				}):
					row.foms_id = d['id']
					row.db_update()
			doc.db_update()
	
	if doc.docstatus == 2:
		res = api.cancel_sales_order(doc.foms_id)

# SCRAP REQUEST
def update_foms_scrap_request():
	sync_controller("Scrap Request", _update_foms_scrap_request)

def _update_foms_scrap_request(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Scrap Request", log.docname)
	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log
	for d in doc.get("items"):
		batch_id = frappe.get_value("Batch", d.batch, "foms_id")
		data = {
			"RawMaterialBatchID": cint(batch_id)
		}
		res = api.post_scrap_issue(data)

# DEPARTMENT
def update_foms_department():
	sync_controller("Department", _update_foms_department)

def _update_foms_department(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Department", log.docname)
	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log
	data = {
		"name": doc.name,
		"departmentName": doc.department_name,
		"parentDepartment": doc.parent_department,
		"company": doc.company,
		"id": cint(doc.foms_id)
	}
	res = api.update_foms_department(data)

	id = res.get("id")
	doc.db_set("foms_id", cint(id))

# SALES RECONCILLIATION (POST)
def update_foms_stock_recon():
	sync_controller("Stock Reconciliation", _update_foms_stock_recon)

def _update_foms_stock_recon(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Stock Reconciliation", log.docname)

	def resolve_log(reason=""):
		# nothing to push to FOMS for this log, close it out instead of leaving it stuck "Pending"
		update_success([{"log": log.name, "request": reason}])

	if not is_allowed_foms_company(doc=doc):
		resolve_log("Company not enabled for FOMS sync")
		return

	if cint(doc.get("foms_sync_no")):
		resolve_log("Don't Sync to FOMS is checked")
		return
	
	farm_id = get_farm_id()
	api.log = log

	success = 0
	synced_any = False
	for d in doc.get("items"):
		if d.item_group != "Raw Material":
			success += 1
			continue
		
		if d.foms_sync:
			success += 1
			continue

		item_id = frappe.db.get_value("Item", d.item_code, "foms_raw_id", debug=0)
		batch_id = frappe.db.get_value("Batch", d.batch_no, "foms_id")
		qty_adjust = flt(d.quantity_difference)
		reason = f"Stock Recon {doc.name} from ERP"
		if doc.docstatus == 2:
			qty_adjust = -1 * qty_adjust
			reason = f"[Cancel] Stock Recon {doc.name} from ERP"
		res = api.update_batch_recon(item_id, batch_id, qty_adjust, reason)
		synced_any = True
		if res:
			d.db_set("foms_sync", 1)
			success += 1
	
	doc.sync_percent = success/len(doc.get("items"))*100 if doc.get("items") else 100
	doc.db_update()

	if not synced_any:
		resolve_log("No new Raw Material items pending sync")

def create_raw_material(log):
	name = frappe.get_value("Item", log.get("rawMaterialRefNo"))
	types = "Raw Material"
	log = frappe._dict(log)
	
	if not name:
		doc = frappe.new_doc("Item")
		doc.item_code = log.rawMaterialRefNo
		doc.item_name = log.rawMaterialName
		doc.description = log.rawMaterialDescription
		doc.item_group = types
		if doc.item_code not in ['RM-NS-WW']:
			doc.stock_uom = get_uom(log.unitOfMeasurement)
			doc.is_purchase_item = 1
			doc.is_sales_item = 0
			doc.is_stock_item = 1
			doc.has_expiry_date = 1
			doc.has_batch_no = 1
			doc.create_new_batch = 1
			doc.batch_number_series = doc.item_code + "-" + "BN.#####"
			doc.lead_time_days = cint(log.requestLeadTime) or doc.lead_time_days or DEFAULT_LEAD_TIME
			doc.min_order_qty = flt(log.minimumOrderQuantity)
			doc.safety_stock = log.safetyLevel
			doc.shelf_life_in_days = 365
			doc.valuation_method = "FIFO"
			doc.foms_raw_id = log.id
			doc.get_item_material_group(set_data=1)
		doc.insert(ignore_permissions=1)
		name = doc.name
	else:
		# validate_id
		exists_id = frappe.db.get_value("Item", {"item_code":['!=', log.rawMaterialRefNo], "foms_raw_id":cstr(log.id)}, "name")
		if exists_id:
			frappe.throw(_(f"ID {log.id} already use by another item ({exists_id})!"))
		doc = frappe.get_doc("Item", name)
		# doc.item_name = log.rawMaterialName
		doc.description = log.rawMaterialDescription
		if doc.item_code not in ['RM-NS-WW']:
			doc.item_group = types
			if not doc.lead_time_days:
				doc.lead_time_days = cint(log.requestLeadTime) or doc.lead_time_days or DEFAULT_LEAD_TIME
			if not doc.min_order_qty:
				doc.min_order_qty = flt(log.minimumOrderQuantity)
			if not doc.safety_stock:
				doc.safety_stock = log.safetyLevel

			doc.shelf_life_in_days = 365
			doc.is_stock_item = 1
			if not doc.foms_raw_id:
				doc.foms_raw_id = log.id

		try:
			doc.save()
		except Exception as e:
			print(f"Skip for {doc.name}")
			print("Error:", e)

	return name

def create_products(log):
	name = frappe.get_value("Item", log.get("productID"))
	if not name and cint(log.get("id")):
		# the product code can be changed in FOMS, its id stays the same
		name = frappe.db.get_value("Item", {"foms_product_id": cint(log.get("id"))})
	types = "Products"
	log = frappe._dict(log)
	if not name:
		doc = frappe.new_doc("Item")
		doc.item_code = log.productID
		doc.item_name = log.productName
		doc.description = log.productDesc or log.productDetail or log.productName
		doc.stock_uom = get_uom(log.unitOfMeasurement)
		doc.foms_product_id = log.id
		doc.is_stock_item = 1
		doc.valuation_method = "FIFO"
		doc.batch_number_series = doc.item_code + "-" + "BN.#####"
		name = doc.name
	else:
		doc = frappe.get_doc("Item", name)
		# doc.item_name = log.productName
		doc.description = log.productDesc or log.productDetail or log.productName
		doc.is_stock_item = 1
		if not doc.foms_product_id:
			doc.foms_product_id = log.id

	doc.item_group = types
	doc.shelf_life_in_days = log.defaultExpiryDays
	if not doc.shelf_life_in_days:
		doc.shelf_life_in_days = get_product_storage_duration(log.id)
	doc.has_expiry_date = 1
	doc.has_batch_no = 1
	doc.create_new_batch = 1
	doc.batch_number_series = doc.item_code + "-" + "BN.#####"
	doc.get_item_material_group(set_data=1)
	doc.weight_per_unit = 1
	doc.weight_uom = "Kg"
	# the product list does not have this key, only the product sent by FOMS
	if "isSaladProduct" in log:
		doc.salad_product = cint(log.isSaladProduct)


	if doc.is_new():
		doc.insert(ignore_permissions=1)
	else:
		doc.save()

	create_workstation_process(doc.item_code)

	name = doc.name

	return name

def create_workstation_process(item_code):
	default = get_foms_settings("workstation")
	calculation_type = "Per KG" if frappe.get_value("Item", item_code, "stock_uom") == "Kg" else "Per Qty"
	for i,operation in OPERATION_MAP_NAME.items():
		exists = get_workstation_name(item_code, operation)
		if not exists or exists == default:
			doc = frappe.new_doc("Workstation")
			doc.item_code = item_code
			doc.operation = operation
			doc.calculation_type = calculation_type
			doc.insert(ignore_permissions=1)

def get_operation_no(operation):
	return OPERATION_MAP.get(operation) or 1

def create_bom_products(log, product_id, submit=False, force_new=False):
	log = frappe._dict(log)
	if not product_id:
		frappe.throw(_(f"Missing Item with Product ID {product_id}"), frappe.DoesNotExistError)
	item_name = frappe.get_value("Item", {"foms_product_id":product_id})

	name = None
	bom = None

	if item_name:
		
		# join process Preharvest and PostHarvest
		if "process" in log:
			all_process = log.process
		else:
			all_process = log.preHarvestProcess + log.postHarvestProcess
		
		name, status = find_existing_bom(item_name, log.productVersionName) 

		if name:
			bom = frappe.get_doc("BOM", name)
		else:
			bom = frappe.new_doc("BOM")

		if bom.docstatus == 0 or force_new:
			if force_new:
				bom = frappe.new_doc("BOM")

			item_lead_time = frappe.get_value("Item", item_name, "lead_time_days")

			operation_map = {}
			bom.item = item_name
			bom.storage_duration = get_product_storage_duration(product_id)
			bom.is_default = 1
			bom.foms_recipe_version = log.productVersionName
			bom.lead_time_days = cint(log.leadTimeDays) or item_lead_time or DEFAULT_LEAD_TIME
			bom.with_operations = 1
			bom.transfer_material_against = TRANFER_AGAIN
			bom.rm_cost_as_per = "Valuation Rate"
			bom.operations = []
			bom.items = []

			if item_lead_time != bom.lead_time_days:
				frappe.db.set_value("Item", item_name, "lead_time_days", bom.lead_time_days)
						
			for op in all_process:
				op = frappe._dict(op)
				operation_name = get_operation_map_name(op.processName)

				if not operation_name in operation_map:
					op_row = bom.append("operations")
					op_row.operation = operation_name
					op_row.time_in_mins = 60
					op_row.workstation = get_workstation_name(item_name, operation_name)
					op_row.description = operation_name
					operation_map[operation_name] = op_row

				if op.productRawMaterial:
					for rm in op.productRawMaterial:
						rm = frappe._dict(rm)
						rm_item_name = frappe.get_value("Item", {"item_code":rm.rawMaterialRefNo, "is_stock_item":1})
						if not rm_item_name:
							continue

						uom = get_uom(rm.uomrm)
						if uom in ['Unit']:
							qty = cint(rm.qtyrmInKg or rm.qtyrm )
						else:
							qty = rm.qtyrmInKg or rm.qtyrm 

						if qty == 0 or math.isinf( flt(qty) ):
							continue

						row = bom.append("items")
						row.item_code = rm.rawMaterialRefNo
						row.uom = get_uom(rm.uomrm)
						row.qty = qty
						row.stock_uom = frappe.get_value("Item", row.item_code, "stock_uom")
						row.operation = operation_name
			
			if not bom.items:
				return ""
			
			bom.save()
			name = bom.name

		if submit and bom:
			if bom.docstatus == 0:
				bom.submit()

		# update packaging
		get_packaging(item_code = item_name)
	
	return name

def get_workstation_name(item_name, operation_name):
	# get from rate card and table rate card
	res = frappe.db.sql("""
		SELECT 
			rdi.workstation
		FROM
			`tabRate Card Detail` rdi
				LEFT JOIN
			`tabItem` i ON i.rate_card = rdi.parent
		WHERE
			rdi.operation = %s
				AND i.name = %s
	""",(operation_name, item_name), as_dict=1)
	if res and res[0].workstation:
		return res[0].workstation
	else:
		return get_workstation_name_default(item_name, operation_name)

def get_workstation_name_default(item_name, operation_name):
	name = frappe.get_value("Workstation", {"item_code":item_name, "operation": operation_name})
	if name:
		return name
	else:
		return get_foms_settings("workstation")

def find_existing_bom(item, foms_version):
	return frappe.get_value("BOM", {
		"item":item, 
		"foms_recipe_version":foms_version,
		"operation_no": "",
		"docstatus":["!=", 2]
	}, ["name", "docstatus"]) or (None, None)

def get_operation_map_name(operation):
	op_no = get_operation_no(operation)
	return OPERATION_MAP_NAME.get(op_no or 1)

def get_routing_name(operation):
	operation_name = get_operation_map_name(operation)
	routing_name = operation_name
	name = frappe.get_value("Routing", routing_name)
	if not name:
		doc = frappe.new_doc("Routing")
		doc.routing_name = routing_name
		row = doc.append("operations")
		row.operation = get_operation_name(operation)
		row.operation_time = get_foms_settings("operation_time") or 60
		row.workstation = get_foms_settings("workstation")
		row.fixed_time = 1
		doc.insert(ignore_permissions=1)
		name = doc.name

	return name

def get_operation_name(operation):
	operation_name = get_operation_map_name(operation)
	name = frappe.get_value("Operation", operation_name)
	if not name:
		doc = frappe.new_doc("Operation")
		doc.__newname = operation_name
		doc.description = operation_name
		doc.insert(ignore_permissions=1)
		name = doc.name
	
	return name

def get_bom_for_work_order(item_code):
	return frappe.get_value("BOM", {
		"item":item_code,
		"docstatus":1,
		"is_default":1
	}, "name", order_by="foms_recipe_version")
	
# WORK ORDER (GET)
def get_work_order(show_progress=False, work_order=""):
	def get_data(gd):
		data = gd.api.get_work_order_list(gd.farm_id, work_order=work_order)
		return data

	def post_process(gd, log):
		detail_log = gd.api.get_work_order_detail(gd.farm_id, work_order=log.id)
		if not detail_log:
			return

		submit = get_foms_settings("auto_submit_work_order")
		for d in detail_log:
			d = frappe._dict(d)
			# update data
			d.workOrderNo = log.get("workOrderNo")
			d.id = log.get("id")

			item_code = d.get("productRefNo")
			bom_no = get_bom_for_work_order(item_code)
			qty = 1

			result = None
			try:
				if bom_no:
					result = create_work_order(d, item_code, bom_no, qty, submit)
				
				save_log("Work Order", result, d.get("lotId"), log)
			except Exception as e:
				print("error with ",item_code, d.workOrderNo, d.id)
				continue

	def get_key_name(log):
		return log.get("workOrderNo")
	
	GetData(
		data_type = "Work Order",
		doc_type="Work Order",
		get_data=get_data,
		get_key_name = get_key_name,
		post_process=post_process,
		show_progress=show_progress,
		manual_save_log=1
	).run()

def create_work_order(log, item_code, bom_no, qty=1, gross_weight=1, submit=False, return_doc=False, args={}, company="",
					  repeatHarvestGroupID=None, parentProductID=None, harvestSequence=None, harvestDate=None):
	doc = make_work_order(bom_no, item_code, qty, gross_weight, args=args)
	validate_operation(doc)
	doc.foms_work_order = log.workOrderNo
	doc.foms_lot_id = log.id
	doc.foms_lot_name = log.lotId
	doc.gross_weight = gross_weight
	doc.company = company
	sales_order_no = []
	request_no = []
	for so in log.sales_order_no:
		if frappe.db.exists("Sales Order", so):
			sales_order_no.append(so)
		elif frappe.db.exists("Request", so):
			request_no.append(so)

	doc.sales_order_no = ", ".join(sales_order_no or [])
	doc.request_no = ", ".join(request_no or [])
	doc.use_multi_level_bom = 0 #if use multi level bom it will use exploed items as raw material, but if not it will use bom items
	# Repeat harvest trace fields, kept as reference information.
	# A Work Order is flagged as repeat harvest when a parent product is provided.
	if parentProductID:
		doc.is_repeat_harvest = 1
		doc.parent_product_id = parentProductID
		doc.parent_product_item = frappe.get_value("Item", {"foms_product_id": parentProductID})
	if repeatHarvestGroupID:
		doc.repeat_harvest_group_id = repeatHarvestGroupID
	if harvestSequence is not None:
		doc.harvest_sequence = harvestSequence
	if harvestDate:
		doc.harvest_date = harvestDate

	doc.insert()

	if submit:
		doc.submit()

	if return_doc:
		return doc
	return doc.name

def update_so_working(sub_so_id, lot_id):
	parent = frappe.get_value("Sales Order Item", {"foms_id":cstr(sub_so_id)})
	if not parent:
		return
	
	doc = frappe.get_doc("Sales Order", parent)
	for d in doc.get("items"):
		if d.foms_id == cstr(sub_so_id):
			d.db_set("lot_id", lot_id)
	doc.db_update()


def validate_operation(doc):
	# use default
	workstation_warehouse = get_foms_settings("workstation")
	for d in doc.operations:
		if not d.get("workstation"):
			d.workstation = workstation_warehouse

def get_raw_item_foms(item_id="", item_code=""):
	if item_id:
		item = frappe.get_value("Item", {"foms_raw_id":item_id})
	
	if not item and item_code:
		item = frappe.get_value("Item", item_code)
	
	return item

def create_delivery_order(log):
	# need to add foms id
	log = frappe._dict(log)
	doc = frappe.new_doc("Delivery Note")
	exists = frappe.get_value("Delivery Note", {"foms_id":cstr(log.id)})
	if exists:
		return exists

	if not log.get("company"):
		log.company = erpnext.get_default_company()
	
	doc.foms_id = log.id
	doc.company = log.company
	doc.customer = log.CustomerName
	for d in log.get("items") or []:
		d = frappe._dict(d)
		row = doc.append("items")
		row.item_code = d.Product_Id
		row.uom = d.uom
		row.qty = d.DONumberOfPacket
		row.rate = d.Price
		row.against_sales_order = d.SOnumber
	
	doc.save()

	return doc.name

from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
def create_do_based_on_work_order(wo_name, qty_finish, warehouse, batch_use):
	wo_doc = frappe.get_doc("Work Order", wo_name)
	if not wo_doc.sales_order_no:
		return
	
	so_list = wo_doc.sales_order_no
	qty_finish = qty_finish or flt(wo_doc.produced_qty)
	item_code = wo_doc.production_item


	temp = so_list.replace(" ", "")
	so_list = temp.split(",")
	for so_name in so_list:
		so_name = frappe.get_value("Sales Order", so_name)
		if not so_name:
			continue

		if qty_finish == 0:
			break
		
		dn_doc = make_delivery_note(so_name)
		# change warehouse
		dn_doc.set_warehouse = warehouse
		for d in dn_doc.get("items"):
			if qty_finish == 0:
				dn_doc.remove(d)
				break

			# filter item based on work order
			if d.item_code != item_code:
				dn_doc.remove(d)
				continue

			d.warehouse = warehouse
			if d.stock_qty >= qty_finish:
				d.qty = qty_finish/d.conversion_factor
				qty_finish = 0
			else:
				qty_finish = qty_finish - d.stock_qty
			d.batch_no = batch_use

		dn_doc.flags.ignore_validate = 1
		dn_doc.flags.ignore_mandatory = 1
		dn_doc.save()


def create_finish_goods_stock(data):
	"""
	reff:
	https://docs.erpnext.com/docs/user/manual/en/manufacturing-without-creating-bom

	question:
	- how to select account no when add cost

	data = {
		"material_reff":"",
		"posting_date":"2024-01-12 08:12:32",
		"company":"", // opt
		"bom":"",
		"id":"",
		"item_code":"",
		"qty":"",
		"uom":"",
		"batch":"",
		"batch_exp":"", // opt if not set, it will created from erp
		"batch_mfg":"", // opt
		"work_order_id":"",
		"lot_id":"",
		"rack_no":"",
		"customer_order_no:":"",
		"warehouse":""
		"materials":[{  // material consumed at end of process
			"item_code":"",
			"qty":"",
			"uom":"",
			"batch":"",
			"warehouse":""
		}],
		"additional_cost":[{
			"expense_account":"",
			"description":"",
			"amount":0
		}]
	}
	"""
	data = frappe._dict(data)

	# optional if find exist 

	doc = frappe.new_doc("Stock Entry")
	doc.foms_id = data.id
	# doc.material_reff = data.material_reff
	doc.posting_date = getdate(data.posting_date)
	doc.posting_time = get_time(data.posting_date)
	doc.stock_entry_type = "Manufacture"
	doc.company = get_default_company()
	doc.work_order_id = data.work_order_id
	doc.lot_id = data.lot_id
	doc.rack_no = data.rack_no
	doc.customer_order_no = data.customer_order_no
	if data.bom:
		doc.from_bom = 1
	if not "optional" in data.bom:
		doc.bom_no = data.bom

	# default_expense = frappe.db.get_single_value("Manufacturing Settings", "default_expense_account") 
	# if not default_expense:
	# 	frappe.throw(_("Please set <b>Default Expense Account</b> on Manufacturing Settings!"))

	# material issue
	for d in data.get("materials") or []:
		d = frappe._dict(d)
		row = doc.append("items")
		row.item_code = d.item_code
		row.qty = d.qty
		row.uom = d.uom
		row.s_warehouse = d.warehouse

	# finish goods
	row = doc.append("items")
	row.item_code = data.item_code
	row.qty = data.qty
	row.uom = data.uom
	row.t_warehouse = data.warehouse
	row.is_finished_item = 1

	# add cost
	for d in data.get("additional_cost") or []:
		row = doc.append("additional_costs")
		row.update(d)
		# row.expense_account = default_expense

	# temporary
	doc.flags.ignore_validate = 1
	doc.flags.ignore_mandatory = 1

	doc.insert(ignore_permissions=1)
	doc.submit()

	return {
		"StockEntryNo":doc.name
	}

def get_cost_center(operation_name, company):
	company = company or erpnext.get_default_company()
	if operation_name in ['Seeding', 'Transplanting']:
		cc = frappe.get_value("Company", company, "cost_center_for_production")
		if not cc:
			frappe.throw(_("Missing Cost Center for Production, please update the Company Settings"))
		return cc 
	else:
		cc = frappe.get_value("Company", company, "cost_center_for_packing")
		if not cc:
			frappe.throw(_("Missing Cost Center for Packing, please update the Company Settings"))
		return cc
	
def cancel_repack_se(doc, method=""):
	if not doc.purpose == "Repack":
		return
	
	frappe.db.set_value("Request Items", {"stock_entry":doc.name}, "stock_entry", "")
	frappe.db.set_value("Sales Order Item", {"stock_entry":doc.name}, "stock_entry", "")


def create_item_change_repack(doc, method=""):
	if doc.docstatus != 1 or doc.purpose != "Manufacture" or doc.get("auto_repack"):
		return

	settings = frappe.get_single("Manufacturing Settings")
	mappings = {(row.from_item, row.warehouse): row for row in settings.get("item_change", [])}
	items = [item for item in doc.items if (item.item_code, item.t_warehouse) in mappings]
	if not items:
		return

	if frappe.db.exists("Stock Entry", {"auto_repack_source": doc.name, "docstatus": ["!=", 2]}):
		return

	repack = frappe.new_doc("Stock Entry")
	repack.stock_entry_type = "Repack"
	repack.stock_entry_type_view = "Repack"
	repack.purpose = "Repack"
	repack.naming_series = frappe.db.get_value("Stock Entry Type", "Repack", "series") or "MAT-STE-.YYYY.-"
	repack.company = doc.company
	repack.posting_date = doc.posting_date
	repack.posting_time = doc.posting_time
	repack.remarks = "Auto Repack: Manufacture {0}".format(doc.name)
	repack.flags.ignore_validate_update_after_submit = True

	for item in items:
		mapping = mappings[(item.item_code, item.t_warehouse)]
		sample_qty = 0
		if doc.work_order and frappe.db.exists(
			"Delivery Note", {"work_order": doc.work_order, "is_production": 1, "docstatus": 1}
		):
			sample_qty = frappe.db.get_value(
				"Delivery Note Item",
				{"parent": ["in", frappe.get_all("Delivery Note", filters={"work_order": doc.work_order, "is_production": 1, "docstatus": 1}, pluck="name")], "item_code": item.item_code},
				"stock_qty",
			) or 0

		qty = item.qty - sample_qty
		if qty <= 0:
			continue
		common = {
			"qty": qty,
			"uom": item.uom,
			"conversion_factor": item.conversion_factor,
			"basic_rate": item.basic_rate,
		}
		repack.append("items", {**common, "item_code": mapping.from_item, "s_warehouse": mapping.warehouse})
		repack.append("items", {**common, "item_code": mapping.to_item, "t_warehouse": mapping.warehouse, "is_finished_item": 1})

	repack.insert(ignore_permissions=True)
	repack.submit()
	frappe.db.set_value("Stock Entry", doc.name, "auto_repack", repack.name)


def cancel_item_change_repack(doc, method=""):
	if doc.purpose != "Manufacture" or not doc.get("auto_repack"):
		return

	doc.flags.ignore_links = True
	doc.ignore_linked_doctypes = ("Stock Entry",)
	repack = frappe.get_doc("Stock Entry", doc.auto_repack)
	if repack.docstatus == 1:
		repack.flags.ignore_links = True
		repack.ignore_linked_doctypes = ("Stock Entry",)
		repack.cancel()

def detect_salad_items(doc, method=""):
	if not doc.stock_entry_type == "Manufacture" or not doc.work_order:
		return
	
	is_salad_item = frappe.get_value("Work Order", doc.work_order, "is_salad_item")
	if not is_salad_item:
		return 

	cancelled = doc.docstatus == 2
	
	wo_doc = frappe.get_doc("Work Order", doc.work_order)
	req_list = []
	so_list = []
	if wo_doc.request_no:
		req_list = wo_doc.request_no.split(", ")
	if wo_doc.sales_order_no:
		so_list = wo_doc.sales_order_no.split(", ")

	if req_list:
		for req in req_list:
			make_salad_product(req, "Request", wo_doc.production_item, wo_name=wo_doc.name, cancelled=cancelled)
	if so_list:
		for so in so_list:
			make_salad_product(so, "Sales Order", wo_doc.production_item, wo_name=wo_doc.name, cancelled=cancelled)

	# not yet for SO

@frappe.whitelist()
def manually_create_salad(doctype, name):
	doc = frappe.get_doc(doctype, name)
	done_list = []
	txt = ""
	for d in doc.get("items"):
		if not d.is_salad_product or d.stock_entry:
			continue
		se_name = make_salad_product(name,doctype, parent_item=d.item_code)
		done_list.append(se_name)

		link = get_link_to_form("Stock Entry", se_name)
		msg = f"Created salad product <b>{d.item_code}</b> ({link})<br>"
		txt += msg

	return txt

def make_salad_product(name,doctype, item_code="", parent_item="", wo_name="", cancelled=False):
	def get_batch_produced(wo_name):
		temp = frappe.db.sql("""
			SELECT 
				si.batch_no
			FROM
				`tabStock Entry Detail` si
					LEFT JOIN
				`tabStock Entry` s ON s.name = si.parent
			WHERE
				s.work_order = %s
					AND si.is_finished_item = 1
					   """, (wo_name), as_dict=1, debug=0)
		if temp:
			return temp[0].get("batch_no")
		
	salad_table = "salad_items" if doctype == "Request" else "bom_item"

	req_doc = frappe.get_doc(doctype, name)
	if wo_name:
		for d in req_doc.get(salad_table):
			if d.item_code == item_code:
				parent_item = d.parent_item
				if not cancelled:
					d.progress = 100
					d.batch_no = get_batch_produced(wo_name)
					d.work_order = wo_name
				else:
					d.progress = 0
					d.batch_no = ""
				d.db_update()
				break
	
	if not parent_item:
		return

	def get_progress(salad_item):
		progress = []
		for d in req_doc.get(salad_table):
			if d.parent_item == salad_item:
				progress.append(d.progress)
		
		parent_progress = sum(progress)/len(progress)
		return parent_progress
	
	se_name = ""
	for d in req_doc.get("items"):
		if d.item_code == parent_item:
			progress = get_progress(d.item_code)
			d.db_set("progress", progress)

			if d.stock_entry and progress < 100:
				# cancel repack entry
				repack = frappe.get_doc("Stock Entry", d.stock_entry)
				repack.cancel()
				d.stock_entry = ""
				d.db_update()

			if not d.stock_entry and progress>=100:
				# find longest date
				exp_list = []
				for s in req_doc.get(salad_table):
					if s.parent_item == d.item_code:
						if s.batch_no:
							exp_date = frappe.get_value("Batch", s.batch_no, "expiry_date")
							exp_list.append(getdate(exp_date))

				if exp_list:
					expiry_date = max(exp_list)
				else:
					# add default 2 weeks
					expiry_date = add_days(getdate(), 14)

				se_name = create_repack_entry(d.salad_recipe, d.qty,expiry_date, submit=1)
				d.db_set("stock_entry", se_name)

	return se_name

def create_repack_entry(bom_name, qty,expiry_date, submit=False):
	from erpnext.stock.doctype.batch.batch import get_batch_no
	from erpnext.gp_erp.controllers.stock.batch import get_available_batch
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type_view = "Repack"
	se.naming_series = frappe.get_value("Stock Entry Type", se.stock_entry_type_view, "series")
	se.purpose = "Repack"
	se.bom_no = bom_name
	se.from_bom = 1
	se.fg_completed_qty = qty
	warehouse = frappe.db.get_single_value('Manufacturing Settings', "default_fg_warehouse")
	se.from_warehouse = warehouse
	se.to_warehouse = warehouse
	se.use_multi_level_bom = 0
	se.get_items()
	finish_batch = ""

	# change warehouse for non finish goods
	for d in se.items:
		is_manufacture_item = frappe.get_value("Item", d.item_code, "default_bom")
		if not is_manufacture_item:
			data = get_available_batch(d.item_code, d.qty)
			if data:
				d.s_warehouse = data[0].get("warehouse")
				d.batch_no = data[0].get("batch_id")

		if d.is_finished_item:
			d.batch_no = make_batch(frappe._dict(
				{
					"item": d.item_code,
					"qty_to_produce": d.qty,
					"reference_doctype": se.doctype,
					"expiry_date":expiry_date
				}
			))
			finish_batch = d.batch_no

	if finish_batch:
		frappe.db.set_value("Batch", finish_batch, "reference_name", se.name)

	se.flags.ignore_permissions = 1
	se.save()
	if submit:
		se.submit()

	return se.name


from erpnext.manufacturing.doctype.bom.bom import get_bom_items_as_dict
from erpnext.stock.doctype.batch.batch import get_batch_no
from erpnext.gp_erp.controllers.stock.batch import get_available_batch

def get_data_dummy_work_order(item='', qty=10, work_order="", lot_id='', reff=[], operation_no=None):
	"""
	Operation 0: creating Work order
	Operation 1: creating Work order
	Operation 2: creating Work order
	Operation 3: creating Work order
	"""
	default_bom = ""
	if not item and work_order:
		item = frappe.get_value("Work Order", work_order, "production_item")
		default_bom = frappe.get_value("Work Order", work_order, "bom_no")

	if not default_bom:
		default_bom = frappe.get_value("Item", item, "default_bom")

	company = erpnext.get_default_company()
	item_dict = get_bom_items_as_dict(
			default_bom,
			company,
			qty=qty,
			fetch_exploded=0,
			fetch_qty_in_stock_uom=False,
		)

	payload = {}
	if operation_no == 0 or lot_id:
		import random
		# create WO
		item_id = frappe.get_value('Item', item, "foms_product_id")
		payload = {
			"fomsWorkOrderID": random.randint(10,9999),
			"fomsLotID": lot_id,
			"productID": item_id,
			"salesOrderNo": reff,
			"qty": qty,
			"uom": "Kg",
			"submit": True,
			"gross_weight":qty * 1.8
		}

	elif operation_no:
		payload = {
			"ERPWorkOrderID": work_order,
			"operationNo": cint(operation_no),
			"percentage": 100,
			"rawMaterials": [],
		}
		if operation_no == 3:
			payload['now'] = 1

		operation = OPERATION_MAP_NAME.get( cint(operation_no) )
		item_list = []
		for key, val in item_dict.items():
			if key[1] == operation:
				item_code = key[0]
				item = frappe._dict({
					"sourceWarehouseId": "",
					"sourceWarehouseRefNo": "",
					"rawMaterialId": "",
					"rawMaterialRefNo": "",
					"rawMaterialBatchRefNo": "",
					"qty": val.qty * qty,
					"uom": UOM_MAP_REV.get(val.uom)
				})
				batch_list = get_available_batch(item_code, item.qty)

				batch, warehouse = "", ""
				for dt in batch_list:
					batch = dt.batch_id
					warehouse = dt.warehouse
				if not batch:
					print(f"WARNING: {item_code}, Not found for batch available")
				
				item.sourceWarehouseId = frappe.get_value("Warehouse", warehouse, 'foms_id')
				item.sourceWarehouseRefNo = warehouse
				item.rawMaterialId = frappe.get_value("Item", item_code, 'foms_raw_id')
				item.rawMaterialRefNo = item_code
				item.rawMaterialBatchRefNo = batch
				item_list.append(item)
		
		payload['rawMaterials'] = item_list

	return json.dumps(payload)

def create_prod_variance_entry(doc, method=""):
	if not doc.work_order or doc.docstatus != 1:
		return

	if doc.purpose != "Manufacture":
		return
	
	wo_doc = frappe.get_doc("Work Order", doc.work_order)
	
	# collect prod variance from all process
	# create journal entry
	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Production Variance"
	je.work_order = doc.work_order
	je.posting_date = doc.posting_date
	je.company = doc.company
	je.remark = f"Production Variance for Work Order {doc.work_order} based on Stock Entry {doc.name}"
	account_settings = get_cost_account(wo_doc.production_item, doc.company)
	total_variance = 0
	costs_data = frappe.db.sql("""
		SELECT 
			ac.description AS cost_desc,
			SUM(ac.amount) AS amount
		FROM
			`tabStock Entry` se
				JOIN
			`tabLanded Cost Taxes and Charges` ac ON ac.parent = se.name
		WHERE
			se.work_order = %s
				AND se.purpose = 'Material Transfer for Manufacture'
				AND se.docstatus = 1
		GROUP BY ac.description
		ORDER BY ac.description			   
		""", (doc.work_order), as_dict=1, debug=0)

	if not costs_data:
		return
	
	total_variance = sum([d.amount for d in costs_data])
	# credit variance account
	cost_center = frappe.db.get_value("Company", doc.company, "cost_center_for_production")
	credit = je.append("accounts")
	credit.account = frappe.db.get_value("Company", doc.company, "default_cost_expense_account")
	credit.cost_center = cost_center
	credit.credit_in_account_currency = flt(total_variance)
	credit.credit = flt(total_variance)
	
	for d in costs_data:
		# append to journal entry
		if flt(d.amount) == 0:
			continue

		# use 100% portion
		debit = je.append("accounts")
		debit.account = account_settings.get(d.cost_desc)
		debit.debit_in_account_currency = flt(d.amount)
		debit.debit = flt(d.amount)
		debit.cost_center = cost_center

	je.insert()
	je.submit()

def get_cost_account(item_code, company):
	data = {}
	res = frappe.db.sql("""
		SELECT 
			i.item_code,
			r.expense_for_utilities,
			r.expense_for_manpower,
			r.expense_for_machinery,
			r.expense_for_consumable
		FROM
			`tabItem` i
				LEFT JOIN
			`tabRate Card` r ON r.name = i.rate_card
		WHERE
			i.name = %s
			""", (item_code), as_dict=1)
	if res:		 
		res = res[0]
		data['Utilities Cost'] = res.expense_for_utilities
		# description on entries made before the rename to utilities
		data['Electrical Cost'] = res.expense_for_utilities
		data['Wages Cost'] = res.expense_for_manpower
		data['Machinery Cost'] = res.expense_for_machinery
		data['Consumable Cost'] = res.expense_for_consumable
	
	return frappe._dict(data)

def check_missing_wo_rate(doc, method=""):	
	zero_rate = False
	for d in doc.required_items:
		if d.rate == 0:
			zero_rate = True
			break

	if zero_rate:
		notif = frappe.get_doc("Notification", "Missing Work Order Rate")
		notif.send(doc)

def check_missing_se_rate(doc, method=""):	
	zero_rate = False
	for d in doc.items:
		if d.basic_rate == 0:
			zero_rate = True
			break

	if zero_rate:
		notif = frappe.get_doc("Notification", "Missing rate Stock Entry")
		notif.send(doc)

def extract_variant(item_code):
	# extract variant from item code, example: ["ZOT12", "RM-NS-NPA", "PD-001"] => variant is 12, NPA, 001
	parts = item_code.split("-")
	if len(parts) > 1:
		return parts[-1]

	match = re.search(r"(\d+)$", item_code or "")
	if match:
		return match.group(1)

	# Temporary

	return item_code

@frappe.whitelist()
def create_new_foms_item(item_code):
	"""
		Create new item when receive new item from FOMS, to avoid issue with existing item that already link with other data in ERP
	"""
	api = FomsAPI()
	farm_id = get_farm_id()
	item = frappe.get_doc("Item", item_code)
	# if item.foms_raw_id:
	# 	return "Already Exists"
	
	allowed_groups = [
		"Miscellaneous",
		"Accessories",
		"Tooling & Moulding",
		"Trays & Boards",
		"Power Connector",
		"Dimmer Controller",
		"Gataway",
		"LED",
		"Other Packaging",
		"Nutrition",
		"Seeds",
		"Herbs"
	]
	# check item group
	if item.material_group not in allowed_groups:
		return "Not Allowed Group"
	exist_group = api.get_item_category(farm_id, item.material_group)
	if not exist_group:
		# create
		shortform = frappe.get_value("Material Group", item.material_group, "shortform")
		temp = api.create_item_category(farm_id, item.material_group, shortform)
		frappe.db.set_value("Material Group", item.material_group, "foms_id", temp.get("id"))
		exist_group = api.get_item_category(farm_id, item.material_group)

	exist_material = []
	foms_category_id = 0
	foms_variant_id = 0
	item_variant_code = extract_variant(item.item_code)
	for d in exist_group:
		foms_category_id = d.get("id")
		for x in d.get("rawMaterialVariantTypes"):
			exist_material.append(x.get("variantTypeShortForm"))
			if x.get("variantTypeShortForm") == item_variant_code:
				foms_variant_id = x.get("id")
	
	# check product variance
	if item_variant_code and item_variant_code not in exist_material:
		temp = api.create_product_variant(item.foms_variant_id, foms_category_id, item.item_name, item_variant_code)
		item.db_set("foms_variant_id", temp.get("id") or item.foms_variant_id)
		foms_variant_id = temp.get("id")
	else:
		if not item.foms_variant_id:
			item.db_set("foms_variant_id", foms_variant_id)

	# check product
	default_safety_level = 1000
	default_min_level = 100
	foms_uom = UOM_MAP_REV.get(item.stock_uom) or "unit"
	data = {
		"isDraft": False,
		"isSeed": False,
		"isNutrient": False,
		"rawMaterialMapping": {},
		"maximumLevel": 99999,
		"minimumOrderQuantity": item.min_order_qty or default_min_level,
		"batches": [],
		"rawMaterialRefNo": item.item_code,
		"rawMaterialName": item.item_name,
		"rawMaterialDescription": strip_html_tags(item.description),
		"rawMaterialTypeId": foms_category_id,
		"rawMaterialVariantTypeId": item.foms_variant_id,
		"unitOfMeasurement": foms_uom,
		"safetyLevel": item.safety_stock or default_safety_level,
		"requestLeadTime": item.lead_time_days or 21,
		"FarmId": farm_id
	}

	if item.foms_raw_id:
		data["id"] = item.foms_raw_id

	temp = api.create_raw_material_on_foms(data)
	if temp:
		item.db_set("foms_raw_id", temp.get("id"))
		item.foms_raw_id = temp.get("id")

	if item.foms_raw_id:
		batches = get_available_batch(item.item_code, 0, True, company="Greenphyto Pte Ltd")
		for d in batches:
			create_foms_batch(d.batch_id, d.warehouse, d.qty)

	return item.name


FOMS_BATCH_STATUS_MAP = {
	"Active": "Active",
	"Expired": "Expired",
	"Empty": "Empty",
}

def _update_raw_material_status(log, api=None):
	if not api:
		api = FomsAPI()

	doc = frappe.get_doc("Batch", log.docname)
	if not cint(doc.foms_id):
		return

	if not is_allowed_foms_company(doc=doc):
		return

	api.log = log

	status = FOMS_BATCH_STATUS_MAP.get(doc.status)
	if not status:
		return

	data = {
		"rawMaterialBatchId": cint(doc.foms_id),
		"status": status
	}
	api.update_raw_material_status(data)

# erpnext.controllers.foms.daily_update_batch_status


def daily_update_batch_status():
	if not is_enable_integration():
		return

	batches = frappe.db.sql("""
		SELECT name, batch_qty, expiry_date, foms_id, status as old_status
		FROM `tabBatch`
		WHERE foms_id > 0 AND disabled = 0
	""", as_dict=1)

	api = FomsAPI()
	for batch in batches:
		if flt(batch.batch_qty) <= 0:
			new_status = "Empty"
		elif batch.expiry_date and getdate(batch.expiry_date) < getdate():
			new_status = "Expired"
		else:
			new_status = "Active"

		foms_status = FOMS_BATCH_STATUS_MAP.get(new_status)
		if not foms_status:
			continue

		if new_status != batch.old_status:
			frappe.db.set_value("Batch", batch.name, "status", new_status)

		data = {
			"rawMaterialBatchId": cint(batch.foms_id),
			"status": foms_status
		}
		api.update_raw_material_status(data)

# STOCK ENTRY


def get_batch_from_lot_id(lot_id):
	return frappe.db.get_value("Batch", {"foms_lot_id": lot_id}, "name")


def notify_late_sync_foms_and_work_order():
	"""Notify about Work Orders with mismatched FOMS and ERP operation status."""
	if not is_enable_integration():
		return

	from erpnext.manufacturing.doctype.work_order.work_order import get_foms_task_status

	work_orders = frappe.get_all(
		"Work Order",
		filters={"docstatus": 1, "foms_work_order": ["is", "set"], "status":"In Process"},
		fields=["name", "production_item", "foms_work_order", "foms_lot_name"],
	)
	mismatches = []
	for work_order in work_orders:
		for task in get_foms_task_status(
			work_order.name, work_order.production_item, work_order.foms_work_order
		):
			if task.foms_status == task.erp_status:
				continue
			mismatches.append(
				{
					"work_order": work_order.name,
					"lot": work_order.foms_lot_name or "",
					"operation": task.operation,
					"foms_status": "Complete" if task.foms_status else "Incomplete",
					"erp_status": "Issued" if task.erp_status else "Not Found",
				}
			)
			if len(mismatches) >= 5:
				break
		if len(mismatches) >= 5:
			break

	if not mismatches:
		return

	doc = frappe._dict(
		doctype="Work Order",
		name=mismatches[0]["work_order"],
	)
	doc.foms_mismatches = mismatches
	frappe.get_doc("Notification", "Late Sync FOMS and Work Order").send(doc)


def notify_unsynced_requests():
	"""Notify about submitted Requests that have not received a FOMS ID."""
	requests = frappe.get_all(
		"Request",
		filters={"docstatus": 1},
		or_filters=[
			["foms_id", "is", "not set"],
			["foms_id", "=", ""],
		],
		pluck="name",
	)

	if not requests:
		return

	notification = frappe.get_doc("Notification", "Request Not Sync")
	for request_name in requests:
		notification.send(frappe.get_doc("Request", request_name))


def submit_salad_finished_goods(data):
	if isinstance(data, str):
		data = json.loads(data)

	data = frappe._dict(data)
	salad_lot_id = data.get("lot_id")

	if not salad_lot_id:
		frappe.throw(_("Missing lot_id"), frappe.ValidationError)

	data_name = f"Mix Product {salad_lot_id}"

	# only a single repack is allowed per lot_id
	existing_se = get_existing_mix_stock_entry(salad_lot_id)
	if existing_se:
		# make sure the log is marked complete (Mapped) to the produced repack
		if frappe.db.exists("FOMS Data Mapping", {"data_type": "Stock Entry", "data_name": data_name}):
			update_data_result(
				data_type="Stock Entry",
				data_name=data_name,
				result_name=existing_se,
				result_doctype="Stock Entry",
			)
			frappe.db.commit()
		return {
			"result": True,
			"message": "Already complete",
			"stock_entry": existing_se,
		}

	# if there is already a pending (not yet executed) job for this lot, report it
	existing_log = frappe.db.get_value(
		"FOMS Data Mapping",
		{"data_type": "Stock Entry", "data_name": data_name},
		["name", "status"],
		as_dict=True,
	)
	if existing_log and existing_log.status == "In Progress":
		return {
			"result": True,
			"message": "In Progress",
		}

	# register the pending job
	log = create_foms_data(
		data_type="Stock Entry",
		data_name=data_name,
		raw=data,
		reopen=1,
		endpoint="submit_salad_finished_goods",
	)
	frappe.db.commit()

	# if the child batches are already available, process it asynchronously
	# right away; otherwise leave it pending (Unknown) for run_pending_mix_product
	# to execute once the children are ready.
	children = data.get("children") or []
	if isinstance(children, str):
		children = json.loads(children or "[]")

	if mix_children_ready(children):
		# run synchronously when the caller asks (now=1) or Manufacturing
		# Settings disables enqueueing; otherwise hand off to a worker.
		if should_run_now(data.get("now")):
			_submit_salad_finished_goods_now(data=data)
			return {
				"result": True,
				"message": "Completed",
			}

		enqueue_foms_job(
			method="erpnext.controllers.foms._submit_salad_finished_goods_now",
			log_name=log.name,
			handler_kwargs={"data": data},
		)
		return {
			"result": True,
			"message": "Queued",
		}

	return {
		"result": True,
		"message": "Scheduled",
	}

def get_existing_mix_stock_entry(salad_lot_id):
	"""Return the submitted Repack Stock Entry already produced for this lot, if any."""
	return frappe.db.get_value(
		"Stock Entry",
		{"fom_lot_id": salad_lot_id, "purpose": "Repack", "docstatus": 1},
		"name",
	)

def mix_children_ready(children):
	"""Check every child material already has an existing batch with available stock.

	Child batches are produced by other work orders, so the mix can only run once
	all of them are complete (batch exists AND has stock qty)."""
	for child in children or []:
		child = frappe._dict(child)
		batch_no = child.get("batch_no")
		lot_id = child.get("lot_id")

		if not batch_no and lot_id:
			batch_no = get_batch_from_lot_id(lot_id)

		if not batch_no or not frappe.db.exists("Batch", batch_no):
			return False

		warehouse = child.get("warehouse")
		available = get_batch_qty(batch_no=batch_no, warehouse=warehouse)
		if warehouse:
			total = flt(available)
		else:
			# no warehouse: get_batch_qty returns a list of {warehouse, qty}
			total = sum(flt(row.get("qty")) for row in (available or []))
		if total <= 0:
			return False

	return True

def _submit_salad_finished_goods_now(data):
	if isinstance(data, str):
		data = json.loads(data)

	data = frappe._dict(data)
	salad_item_code = data.get("salad_item_code")
	salad_lot_id = data.get("lot_id")
	qty = flt(data.get("qty"))
	expiry_date = data.get("expiry_date")
	warehouse = data.get("warehouse")
	children = data.get("children") or []
	if isinstance(children, str):
		children = json.loads(children or "[]")
	request_no = data.get("requestNo") or []
	if isinstance(request_no, str):
		request_no = json.loads(request_no or "[]")

	# guard against double submit for the same lot
	existing_se = get_existing_mix_stock_entry(salad_lot_id)
	if existing_se:
		return {
			"result": True,
			"message": "Already complete",
			"stock_entry": existing_se,
		}

	data_name = f"Mix Product {salad_lot_id}"
	log = create_foms_data(
		data_type="Stock Entry",
		data_name=data_name,
		raw=data,
		reopen=1,
		endpoint="submit_salad_finished_goods",
	)
	make_in_progress(log.name)

	if not salad_item_code:
		frappe.throw(_("Missing salad_item_code"), frappe.ValidationError)
	if not salad_lot_id:
		frappe.throw(_("Missing lot_id"), frappe.ValidationError)
	if not qty:
		frappe.throw(_("Missing qty"), frappe.ValidationError)
	if not children:
		frappe.throw(_("Missing children materials"), frappe.ValidationError)

	item_data = frappe.get_value("Item", salad_item_code, ["name", "salad_product", "default_bom", "default_packaging", "has_batch_no"], as_dict=True)
	if not item_data:
		frappe.throw(_(f"Item {salad_item_code} not found"), frappe.DoesNotExistError)
	if not cint(item_data.salad_product):
		frappe.throw(_(f"Item {salad_item_code} is not a salad product"), frappe.ValidationError)

	if not cint(item_data.has_batch_no):
		frappe.db.set_value("Item", salad_item_code, "has_batch_no", 1)



	try:
		fg_warehouse = warehouse or frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse")

		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type_view = "Repack"
		se.naming_series = frappe.get_value("Stock Entry Type", "Repack", "series") or "STE-RPK-.YYYY.-"
		se.purpose = "Repack"
		se.bom_no = item_data.default_bom
		se.from_bom = 1
		se.fg_completed_qty = qty
		se.to_warehouse = fg_warehouse
		se.fom_lot_id = salad_lot_id
		se.request_no = ",".join(str(r) for r in request_no) if request_no else None

		packaging = frappe.db.get_value(
			"Packaging List Available",
			{"parent": salad_item_code, "parentfield": "packaging", "default": 1},
			["packaging", "package_item"],
			as_dict=True,
		)
		pack_item = (packaging and packaging.package_item) or frappe.db.get_single_value(
			"Manufacturing Settings", "default_packaging"
		)
		packaging_uom = item_data.default_packaging
		packaging_size = frappe.db.get_value(
			"UOM Conversion Detail",
			{"parent": salad_item_code, "uom": packaging_uom},
			"conversion_factor",
		)
		if pack_item and packaging_uom and flt(packaging_size):
			pack_qty = round(flt(qty) / flt(packaging_size))
			pack_batch = get_available_batch(pack_item, pack_qty)
			if pack_batch:
				pack_row = se.append("items")
				pack_row.item_code = pack_item
				pack_row.qty = pack_qty
				pack_row.uom = frappe.get_value("Item", pack_item, "stock_uom")
				pack_row.s_warehouse = pack_batch[0].get("warehouse")
				pack_row.batch_no = pack_batch[0].get("batch_id")
				pack_row.use_serial_batch_fields = 1

		for child in children:
			child = frappe._dict(child)
			batch_no = child.get("batch_no")
			lot_id = child.get("lot_id")

			if not batch_no and lot_id:
				batch_no = get_batch_from_lot_id(lot_id)
				if not batch_no:
					frappe.throw(_(f"No finished goods batch found for lot_id {lot_id}"), frappe.ValidationError)

			if not batch_no:
				frappe.throw(_(f"Missing batch_no or lot_id for child item {child.get('item_code')}"), frappe.ValidationError)

			if not frappe.db.exists("Batch", batch_no):
				frappe.throw(_(f"Batch {batch_no} does not exist"), frappe.DoesNotExistError)

			child_warehouse = child.get("warehouse") or fg_warehouse
			row = se.append("items")
			row.item_code = child.item_code
			row.qty = flt(child.qty)
			row.uom = get_uom(child.get("uom") or "kg")
			row.s_warehouse = child_warehouse
			row.batch_no = batch_no
			row.use_serial_batch_fields = 1

		finished_row = se.append("items")
		finished_row.item_code = salad_item_code
		finished_row.qty = qty
		finished_row.uom = frappe.get_value("Item", salad_item_code, "stock_uom") or "Kg"
		finished_row.t_warehouse = fg_warehouse
		finished_row.is_finished_item = 1

		if not cint(frappe.get_value("Item", salad_item_code, "create_new_batch")):
			frappe.db.set_value("Item", salad_item_code, "create_new_batch", 1)

		batch_doc = frappe.new_doc("Batch")
		batch_doc.item = salad_item_code
		batch_doc.qty_to_produce = qty
		batch_doc.reference_doctype = "Stock Entry"
		batch_doc.expiry_date = expiry_date
		batch_doc.foms_lot_id = salad_lot_id
		# all repack batches add "R" at the end of batch no, same as make_batches()
		batch_doc.flags.add_last_symbol = "R"
		batch_doc.flags.ignore_permissions = 1
		batch_doc.insert()
		finished_row.batch_no = batch_doc.name
		finished_row.use_serial_batch_fields = 1

		se.flags.ignore_permissions = 1
		se.save()
		se.submit()
	except Exception:
		# do not commit/rollback here; the outer job owner (run_foms_job) rolls
		# back and marks the log Failed. Just surface the error.
		frappe.log_error(
			message=f"{data_name}\n{json.dumps(data, default=str)}\n\n{frappe.get_traceback()}",
			title="Failed submit_salad_finished_goods",
		)
		raise

	update_data_result(
		data_type="Stock Entry",
		data_name=data_name,
		result_name=se.name,
		result_doctype="Stock Entry",
		name_id=log.name,
	)

	return {"stock_entry": se.name, "batch": finished_row.batch_no}


def update_raw_material_status():
	sync_controller("Batch", _update_raw_material_status)
