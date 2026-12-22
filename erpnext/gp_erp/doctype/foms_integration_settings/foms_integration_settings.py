# Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe, requests, json, copy
from urllib.parse import urljoin
from six import string_types
from frappe.model.document import Document
from frappe.utils import cint, flt
from frappe.core.doctype.sync_log.sync_log import update_success, update_error

# (connect, read) in seconds. Sync runs while a document is being saved, so an unreachable FOMS must fail
# fast. Reads stay unlimited, some lists are slow.
TIMEOUT = (10, None)

class FOMSIntegrationSettings(Document):
	@frappe.whitelist()
	def get_raw_material(self):
		frappe.msgprint("Get raw material running..")
		frappe.enqueue("erpnext.controllers.foms.get_raw_material", show_progress=True)
	
	@frappe.whitelist()
	def get_products(self):
		frappe.msgprint("Get products running..")
		frappe.enqueue("erpnext.controllers.foms.get_products", show_progress=True)

	@frappe.whitelist()
	def get_recipe(self):
		frappe.msgprint("Get recipe running..")
		frappe.enqueue("erpnext.controllers.foms.get_recipe", show_progress=True)

	@frappe.whitelist()
	def sync_supplier(self):
		frappe.msgprint("Sync supplier running..")
		frappe.enqueue("erpnext.controllers.foms.sync_all_supplier", show_progress=True)

	@frappe.whitelist()
	def sync_customer(self):
		frappe.msgprint("Sync customer running..")
		frappe.enqueue("erpnext.controllers.foms.sync_all_customer", show_progress=True)

	@frappe.whitelist()
	def sync_warehouse(self):
		frappe.msgprint("Sync warehouse running..")
		frappe.enqueue("erpnext.controllers.foms.sync_all_warehouse", show_progress=True)

	@frappe.whitelist()
	def get_packaging(self):
		frappe.msgprint("Get packaging running..")
		frappe.enqueue("erpnext.controllers.foms.get_packaging", show_progress=True)

	@frappe.whitelist()
	def get_batch(self):
		frappe.msgprint("Get batch running..")
		frappe.enqueue("erpnext.controllers.foms.get_batch", show_progress=True)

	@frappe.whitelist()
	def update_batch(self):
		frappe.msgprint("Get batch running..")
		frappe.enqueue("erpnext.controllers.foms.push_batch", show_progress=True)

	def validate(self):
		self.update_uom_reference()
		self.update_item_reference()

	def clear_reff_row(self, source):
		old_doc = self.get_doc_before_save()
		if not old_doc:
			return
		
		cur_list = [d.name for d in self.get(source)]
		for d in old_doc.get(source):
			if d.name not in cur_list:
				name = frappe.get_value("UOM Conversion Detail",{"reff_id":d.name})
				frappe.delete_doc("UOM Conversion Detail", name)
	
	def update_uom_reference(self):
		# delete reference
		self.clear_reff_row("uom_conversion")

		for d in self.get("uom_conversion"):
			if not cint(d.enable):
				continue

			item = frappe.get_doc("Item", d.item_code)
			row = None
			for r in item.get("uoms"):
				if r.reff_id == d.name:
					row = r

			if not row:
				for r in item.get("uoms"):
					if r.uom == d.to_uom:
						row = r

			if not row:
				row = item.append("uoms")
			cf_value = 1 / flt(d.conversion_factor)
			row.uom = d.to_uom
			row.cf_view = d.conversion_factor
			row.conversion_factor = cf_value
			row.reverse = 1
			row.reff_id = d.name
			
			item.save()

	def update_item_reference(self):
		# delete reference
		self.clear_reff_row("item_conversion")

		for d in self.get("item_conversion"):
			if not cint(d.enable):
				continue

			item = frappe.get_doc("Item", d.to_item)
			row = None
			for r in item.get("uoms"):
				if r.reff_id == d.name:
					row = r

			if not row:
				for r in item.get("uoms"):
					if r.uom == d.from_uom:
						row = r

			if not row:
				row = item.append("uoms")

			cf_value = d.conversion_factor
			row.uom = d.from_uom
			row.cf_view = cf_value
			row.conversion_factor = cf_value
			row.reverse = 0
			row.reff_id = d.name
			item.save()

def is_enable_integration():
	enable = cint(frappe.db.get_single_value('FOMS Integration Settings', "enable"))
	api_site = frappe.db.get_single_value('FOMS Integration Settings', "foms_url") or ""
	forbidden_site = frappe.local.conf.dont_sync_foms_site or ""

	# an empty string is part of every URL, so only compare when the setting is filled
	if forbidden_site and forbidden_site in api_site:
		return False

	return bool(enable)


def get_farm_id():
	farm_id = cint(frappe.db.get_single_value('FOMS Integration Settings', "farm_id"))
	return farm_id

class FomsAPI():
	# API
	def __init__(self, settings=None):
		self.settings = settings or frappe.get_single("FOMS Integration Settings")
		self.token = ""
		self.init_request()

	def init_request(self):
		self.session = requests.Session()
		self.update_header({
			'accept': 'application/json',
			'Content-Type': 'application/json',
		})

	def update_header(self, header):
		self.session.headers.update(header)

	def get_url(self, method=""):
		url = urljoin(self.settings.foms_url, "api"+method)
		return url
	
	def get_login(self):
		if self.token:
			return
		
		url = self.get_url("/TokenAuth/Authenticate")

		res = self.session.post(url, data=json.dumps({
			"userNameOrEmailAddress": self.settings.user,
			"password": self.settings.get_password("password"),
			"rememberClient":True
		}), timeout=TIMEOUT)
		if res.status_code == 200:
			data = res.json()
			if data.get("result") and data['result'].get("accessToken"):
				self.token = f"Bearer {data['result']['accessToken']}"
				self.update_header({
					"Authorization": self.token
				})

			return data

	def convert_data(self, data):
		def fix_data(data):
			if type(data) is list:
				for i, e in enumerate(data):
					if e is None:
						data[i] = ''
					else:
						fix_data(e)

			elif type(data) is dict:
				for k, v in data.items():
					if v is None:
						data[k] = ''
					else:
						fix_data(v)
		fix_data(data)
		res = json.dumps(data, default=str)
		return res
	
	def req(self, req="POST", method="", data={}, params={}):
		url = self.get_url(method)
		self.get_login()
		if req == "POST":
			res = self.session.post(url, data=data, params=params, timeout=TIMEOUT)
		elif req == "DELETE":
			res = self.session.delete(url, data=data, params=params, timeout=TIMEOUT)
		else:
			res = self.session.get(url, data=data, params=params, timeout=TIMEOUT)

		self.last_result = res
		self.request_detail = {
			"host":self.settings.foms_url,
			"url":url,
			"method":req
		}

		try:
			self.request_detail['data'] = json.loads(data)
		except:
			pass

		self.update_log()

		if frappe.flags.in_test:
			print(data)
			print(res.status_code)
			print(res.text)

		try:
			result =  res.json()
			if "error" in result and result['error']:
				print("ERROR: ", result['error'])

			return result.get("result") or {}
		except:
			result =  res.text
			return False

	
	def update_log(self, set_success=False, message=""):
		if not hasattr(self, "log") or not self.log:
			return
		
		if set_success:
			update_success([{
				"log":self.log.name,
				"save_log": self.log.save_log,
				"status_code":200,
				"request":{"result":message}
			}])
			return
		
		if self.last_result.status_code == 200:
			update_success([{
				"log":self.log.name,
				"save_log": self.log.save_log,
				"status_code":self.last_result.status_code,
				"request":self.request_detail
			}])
		else:
			update_error([{
				"log":self.log.name,
				"error":self.last_result.text,
				"status_code":self.last_result.status_code,
				"request":self.request_detail
			}])
	
	def get_all_customer(self):
		res = self.req("GET", "/Customer/GetAllCustomer", params={
			"MaxResultCount":999
		})

		return res
	
	def create_or_update_supplier(self, data={}):
		data['isFromERP'] = True

		data = self.convert_data(data)
		res = self.req("POST", "/Supplier/CreateOrUpdateSupplier", data= data )

		return res
	

	def create_or_update_customer(self, data={}):
		data['isFromERP'] = True

		data = self.convert_data(data)
		res = self.req("POST", "/Customer/CreateOrUpdateCustomer", data= data )

		return res
	
	def get_raw_material(self, farm_id, reff_no=""):
		params = {
			"FarmId":farm_id,
			"MaxResultCount":99999,
			"RawMaterialRefNo": reff_no
		}
		res = self.req("GET", "/RawMaterial/GetAllRawMaterial", params=params )
		return res.get("rawMaterialFinishList") or {}
	
	def get_products(self, farm_id):
		params = {
			"FarmId":farm_id,
			"MaxResultCount":99999
		}
		res = self.req("GET", "/Product/GetAllProducts", params=params )
		return res.get("productFinishedList") or {}
	
	def get_packaging(self, product_id):
		params = {
			"ProductId":product_id,
			"MaxResultCount":99999
		}
		res = self.req("GET", "/userportal/CustomerOrder/GetPackageList", params=params )
		return res

	def get_recipe(self, farm_id, product_id):
		params = {
			"FarmId":farm_id,
			"ProductId": product_id,
		}
		res = self.req("GET", "/Recipe/GetRecipeByProductId", params=params )
		return res
	
	def get_product_process(self, farm_id, product_id):
		params = {
			"FarmId":farm_id,
			"ProductId": product_id,
		}
		res = self.req("GET", "/Product/GetProductProcessByProductID", params=params )
		return res
	
	def get_product_list_for_recipe(self, farm_id):
		params = {
			"FarmId":farm_id,
		}
		res = self.req("GET", "/Recipe/GetProductList", params=params )
		return res

	def get_work_order_list(self, farm_id, work_order=""):
		params = {
			"FarmId":farm_id,
			"workOrderNo":work_order
		}
		res = self.req("GET", "/userportal/CommonLookup/GetWorkOrderList", params=params )
		return res

	def get_work_order_detail(self, farm_id, work_order=""):
		params = {
			"FarmId":farm_id,
			"workOrderId":work_order
		}
		res = self.req("GET", "/userportal/Operation/GetOperationTimeLineByWorkOrderId", params=params)
		return res

	def update_warehouse(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/Warehouse/CreateOrUpdateWarehouse", data=data )
		return res

	def update_raw_material_receipt(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/ERPNextIntegration/RawMaterialReceipt", data=data )
		return res

	def get_all_warehouse(self, farm_id):
		params = {
			"FarmId":farm_id,
			"MaxResultCount":9999
		}
		res = self.req("GET", "/Warehouse/GetAllWarehouses", params=params )
		return res
	
	def get_all_supplier(self, farm_id):
		params = {
			"FarmId":farm_id,
			"MaxResultCount":9999
		}
		res = self.req("GET", "/Supplier/GetAll", params=params )
		return res

	def get_all_batch(self, active_batch_only=False):
		params = {
			"MaxResultCount":9999,
			"GetActiveBatchesOnly":"true" if active_batch_only else "false"
		}
		res = self.req("GET", "/userportal/RawMaterialUP/GetAllRawMaterialBatch", params=params )
		return res
	
	def get_all_customer(self, farm_id):
		params = {
			"FarmId":farm_id,
			"MaxResultCount":9999
		}
		res = self.req("GET", "/Customer/GetAllCustomer", params=params )
		return res
	
	def create_customer_order(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/CustomerOrder/CreateOrUpdateCustomerOrder", data=data)

		return res
	
	def update_raw_material_batch_qty(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/RawMaterialUP/CreateOrUpdateRawMaterialBatch", data=data)

		return res
	
	def post_scrap_issue(self, data):
		res = self.req("POST", "/userportal/RawMaterialUP/UpdateRawMaterialStatusToExpired", params=data)
		return res

	def get_workorder_detail(self, lot_id):
		params = {
			"workOrderId":lot_id
		}
		res = self.req("GET", "/userportal/Planning/GetWorkOrderPlanningOutcomeList", params=params)
		return res

	def update_foms_department(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/CustomerOrder/CreateOrUpdateDepartment", data=data)

		return res
	
	def create_delivery_note(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/ERPNextIntegration/CreateOrUpdateDeliveryOrder", data=data)

		return res

	def cancel_delivery_note(self, do_ids):
		data = self.convert_data({
			"id": do_ids
		})
		res = self.req("POST", "/userportal/ERPNextIntegration/DeleteDeliveryOrder", data=data)

		return res
	
	def get_all_delivery_order(self):
		res = self.req("GET", "/userportal/Delivery/GetAllDeliveryOrder?skipCount=0&maxResultCount=1000")

		return res
	
	def delete_customer(self, id):
		params = {
			"id": cint(id)
		}
		res = self.req("DELETE", "/Customer/DeleteCustomer", params=params)
		return res
	
	def delete_supplier(self, id):
		params = {
			"id": cint(id)
		}
		res = self.req("DELETE", "/Supplier/Delete", params=params)
		return res
	
	def delete_warehouse(self, id):
		params = {
			"id": cint(id)
		}
		res = self.req("DELETE", "/Warehouse/DeleteWarehouse", params=params)
		return res

	def cancel_sales_order(self, id):
		id = cint(id)
		res = self.req("DELETE", f"/userportal/CustomerOrder/CancelSaleOrder?SaleOrderId={id}&IsOnlyThisOne=true")
		return res

	def create_forecast_order(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/CustomerOrder/CreateOrUpdateCustomerOrder", data=data)

		return res

	def update_material_transfer(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/ERPNextIntegration/UpdateRawMaterialWarehouse", data=data)

		return res
	
	def update_raw_material_status(self, data):
		data = self.convert_data(data)
		res = self.req("POST", "/userportal/RawMaterialUP/UpdateRawMaterialStatus", data=data)
		return res

	def delete_batch_no(self, id):
		id = cint(id)
		res = self.req("DELETE", f"/userportal/RawMaterialUP/DeleteRawMaterialBatch?id={id}")
		return res

	def update_batch_recon(self, item_id, batch_id, qty_adjust, reason="Stock Recon from ERP"):
		data = self.convert_data({
			"rawMaterialId": cint(item_id),
			"rawMaterialBatchId": cint(batch_id),
			"adjustment": flt(qty_adjust),
			"reason": reason
		})
		res =  self.req("POST", "/userportal/RawMaterialUP/CreateOrUpdateRawMaterialReconcilliation", data=data)
		return res

	def get_detail_product(self, product_id):
		versions = self.req("GET", f"/Product/GetProductVersionsByProductId?productID={product_id}")
		versionID = 0
		if not versions:
			return {}

		for d in versions:
			if d.get("id") > versionID:
				versionID = d.get("id")

		res = self.req("GET", f"/Product/GetProductById?id={product_id}&versionID={versionID}")
		return res

	def get_max_cage_and_tray(self, product_id):
		"""Get tray configuration for a product from FOMS"""
		params = {
			"productId": product_id,
			"farmId": self.settings.farm_id
		}
		res = self.req("GET", "/userportal/Planning/GetMaxCageAndTrayByProduct", params=params)
		return res

	def get_opeartion_tasks(self, product_id, foms_lot_id, farm_id):
		res = self.req("GET", f"/userportal/Operation/GetOperationTaskDetail?FarmId={farm_id}&workOrderId={foms_lot_id}&productId={product_id}")
		return res
	
	def get_item_category(self, farm_id, category_name=""):
		"""
		# Return like 
			[{
                "rawMaterialTypeName": "Water",
                "rawMaterialTypeShortForm": "IN",
                "rawMaterialVariantTypes": [
                    {
                        "rawMaterialTypeId": 16,
                        "variantTypeName": "Water",
                        "variantTypeShortForm": "WW",
                        "id": 41
                    }
                ],
                "id": 16
            }]
		"""
		res = self.req("GET", f"/RawMaterial/GetAllRawMaterialType?FarmId={farm_id}")
		result = []
		if not res:
			return result

		for d in res.get("items") or []:
			if category_name and d.get("rawMaterialTypeName") != category_name:
				continue

			result.append(d)
		return result

	def get_product_variant(self, farm_id, foms_category_id=""):
		"""
		Return Like:
			[{
                "rawMaterialTypeId": 19,
                "variantTypeName": "Nai Bai",
                "variantTypeShortForm": "NB",
                "id": 45
            },
            {
                "rawMaterialTypeId": 19,
                "variantTypeName": "White Crown",
                "variantTypeShortForm": "WC",
                "id": 47
            }]
		"""
		res = self.req("GET", f"/RawMaterial/GetAllRawMaterialVariantType?FarmId={farm_id}&rawMaterialTypeId={foms_category_id}&maxResultCount=999")
		result = []
		if not res:
			return result
		
		return res.get("items", [])
	
	def create_item_category(self, farm_id, category_name, category_shortform):
		"""
		example data
			{
				"rawMaterialTypeName": "Other Packaging",
				"rawMaterialTypeShortForm": "ZOT",
				"id": 0,
				"FarmId": 15
			}
		
		Return data:
			{
				"rawMaterialTypeName": "Other Packaging",
				"rawMaterialTypeShortForm": "ZOT",
				"rawMaterialVariantTypes": [],
				"id": 23
			}
		"""

		data = self.convert_data({
			"rawMaterialTypeName": category_name,
			"rawMaterialTypeShortForm": category_shortform,
			"id": 0,
			"FarmId": farm_id
		})
		res = self.req("POST", "/RawMaterial/CreateOrUpdateRawMaterialType", data=data)

		return res
	
	def create_product_variant(self, ids, foms_category_id, variant_name, shortform):
		"""
		example data
			{
				"rawMaterialTypeId": 23,
				"variantTypeName": "Basic",
				"variantTypeShortForm": "BSI",
				"id": 83
			}	

		Return data:
			{
				"rawMaterialTypeId": 23,
				"variantTypeName": "Basic",
				"variantTypeShortForm": "BS",
				"id": 83
			}
		"""
		data = self.convert_data({
			"rawMaterialTypeId": foms_category_id,
			"variantTypeName": variant_name,
			"variantTypeShortForm": shortform,
			"id": ids
		})
		res = self.req("POST", "/RawMaterial/CreateOrUpdateRawMaterialVariantType", data=data )
		return res

	def create_raw_material_on_foms(self, data):
		"""
		 example data 
			{
				"isDraft": false,
				"isSeed": false,
				"isNutrient": false,
				"rawMaterialMapping": {},
				"maximumLevel": 99999,
				"minimumOrderQuantity": 10,
				"batches": [
					{
						"dateOfCreation": "2026-05-08",
						"expiryDate": "2027-05-08",
						"quantityUOM": "unit",
						"qtyAdd": "1000",
						"totalCost": "10",
						"warehouseId": 2,
						"rackNumbers": []
					}
				],
				"rawMaterialRefNo": "RM-HV-EML",
				"rawMaterialName": "(R&D) Basil Genovese (Emily)-2",
				"rawMaterialDescription": "(R&D) Basil Genovese (Emily)-2",
				"rawMaterialTypeId": 25,
				"rawMaterialVariantTypeId": 88,
				"unitOfMeasurement": "unit",
				"safetyLevel": 100,
				"requestLeadTime": 3,
				"FarmId": 15
			}
		
		Return like:
			{
				"farmId": 15,
				"rawMaterialType": {
					"rawMaterialTypeName": "Herbs",
					"rawMaterialTypeShortForm": "HV",
					"rawMaterialVariantTypes": null,
					"id": 25
				},
				"rawMaterialVariantType": {
					"rawMaterialTypeId": 25,
					"variantTypeName": "(R&D) Basil Genovese (Emily)-2",
					"variantTypeShortForm": "EML",
					"id": 88
				},
				"rawMaterialRefNo": "RM-HV-EML",
				"rawMaterialName": "(R&D) Basil Genovese (Emily)-2",
				"rawMaterialDescription": "(R&D) Basil Genovese (Emily)-2",
				"unitOfMeasurement": "unit",
				"safetyLevel": 100,
				"maximumLevel": 99999,
				"requestLeadTime": 3,
				"currentQty": 0,
				"isDraft": false,
				"isInfinityQty": false,
				"isSeed": false,
				"minimumOrderQuantity": 10,
				"isNutrient": false,
				"rawMaterialMapping": null,
				"batches": [],
				"id": 82
			}
		"""
		data = self.convert_data(data)
		res = self.req("POST", "/RawMaterial/CreateOrUpdateRawMaterial", data=data )
		return res


	
"""
TODO:
update batch qty to userportal/RawMaterialUP/CreateOrUpdateRawMaterialBatch
{
  "rawMaterialId": 72,
  "batchRefNo": "RM-SD-KOM-BN00001",
  "quantityUOM": "g",
  "warehouseName": "Warehouse",
  "warehouseId": 4,
  "warehouseRefId": "WH-SG-00001",
  "id": 236,
  "quantity": 7,
  "FarmId": 15
}
"""

from erpnext.controllers import foms
# erpnext.foms.doctype.foms_integration_settings.foms_integration_settings.pull_foms_data
def pull_foms_data(reset=1):
	if reset:
		frappe.db.sql('update `tabItem` set foms_raw_id = 0, foms_product_id = 0;')
		frappe.db.sql('update `tabWarehouse` set foms_id = "";')
		frappe.db.sql('update `tabPackaging` set foms_id = "";')
		frappe.db.sql('update `tabCustomer` set foms_id = "";')
		frappe.db.sql('update `tabSupplier` set foms_id = "";')
		frappe.db.sql('update `tabBatch` set foms_id = "";')

	# pull all FOMS data
	print("Get raw material running..")
	foms.get_raw_material()

	print("\nGet products running..")
	foms.get_products()

	print("\nGet recipe running..")
	foms.get_recipe()
		
	print("\nSync supplier running..")
	foms.sync_all_supplier()

	print("\nSync customer running..")
	foms.sync_all_customer()

	print("\nSync warehouse running..")
	foms.sync_all_warehouse()

	print("\nGet packaging running..")
	foms.get_packaging()

	print("\nGet batch running..")
	foms.get_batch()