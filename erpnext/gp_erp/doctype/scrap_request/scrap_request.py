# Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import re

import frappe
from frappe.model.document import Document
from frappe.desk.reportview import get_filters_cond, get_match_cond
from frappe.utils import getdate, add_days, cint, flt
from erpnext.stock.doctype.batch.batch import get_batch_qty
from erpnext.stock.get_item_details import get_conversion_factor
from erpnext.controllers.foms import get_wip_warehouse
from erpnext.gp_erp.controllers.setup.company import switch_to_company_admin


def get_company_scrap_account(company, fieldname):
	# per-company scrap account (v14), Stock Settings value kept as fallback
	return frappe.db.get_value("Company", company, fieldname) or frappe.db.get_single_value(
		"Stock Settings", fieldname
	)


class ScrapRequest(Document):
	def validate(self):
		if self.docstatus == 0:
			self.stock_entry = ""

		self.set_current_batch_qty()
		self.set_scrap_account()

	def set_current_batch_qty(self):
		# drop rows whose batch has no stock left outside WIP, cap qty to stock on hand
		wip_warehouse = get_wip_warehouse()
		for row in list(self.items):
			qty = (
				sum(
					flt(d.get("qty"), 7)
					for d in get_batch_qty(row.batch)
					if d.get("warehouse") not in wip_warehouse
				)
				if row.batch
				else 0
			)
			if qty <= 0:
				self.remove(row)
			else:
				row.cur_qty = qty
				row.qty = min(flt(row.qty, 7), qty)

	def set_scrap_account(self):
		rm_account = get_company_scrap_account(self.company, "account_for_raw_material_scrap")
		pr_account = get_company_scrap_account(self.company, "account_for_product_scrap")
		rnd_account = frappe.db.get_value("Company", self.company, "account_for_rnd_item_scrap")
		for d in self.items:
			item = frappe.db.get_value("Item", d.item_code, ["rnd_item", "item_group"], as_dict=True)
			if item and item.rnd_item:
				d.expense_account = rnd_account or rm_account
			elif item and item.item_group == "Raw Material":
				d.expense_account = rm_account
			elif item and item.item_group == "Products":
				d.expense_account = pr_account
			
	def on_submit(self):
		name = create_material_issue(self, True)
		if name:
			self.db_set("stock_entry", name)

	def on_cancel(self):
		if self.stock_entry:
			doc = frappe.get_doc("Stock Entry", self.stock_entry)
			if doc.docstatus == 1:
				doc.cancel()
			elif doc.docstatus == 0:
				frappe.delete_doc("Stock Entry", doc.stock_entry)
				doc.db_set("stock_entry", "")

@frappe.whitelist()
def get_scrap_account(item_group, company=None, item_code=None):
	if item_code and company and frappe.db.get_value("Item", item_code, "rnd_item"):
		return frappe.db.get_value("Company", company, "account_for_rnd_item_scrap") or get_company_scrap_account(
			company, "account_for_raw_material_scrap"
		)

	account = ""
	if item_group == "Raw Material":
		account = get_company_scrap_account(company, "account_for_raw_material_scrap")
	elif item_group == "Products":
		account = get_company_scrap_account(company, "account_for_product_scrap")
	return account

def create_material_issue(doc, submit=False):
	stock_entry = frappe.new_doc("Stock Entry")
	stock_entry.stock_entry_type_view = "Scrap Materials"
	stock_entry.purpose = "Material Issue"
	stock_entry.remarks = "Expired items (system)"
	stock_entry.system_generated = doc.system_generated
	stock_entry.set_stock_entry_type()
	stock_entry.request_no = doc.name
	stock_entry.posting_date = doc.posting_date
	stock_entry.set_posting_time = 1


	# get warehouse and batch portion
	if doc.stock_entry:
		stock_entry = frappe.get_doc("Stock Entry", doc.stock_entry)
		if stock_entry.docstatus == 0:
			stock_entry.submit()
		return doc.stock_entry
	
	qty_all = 0
	wip_warehouse = get_wip_warehouse()
	for d in doc.get("items"):
		qty_map = get_batch_qty(d.batch)
		for dt in qty_map:
			if dt.get("warehouse") not in wip_warehouse and flt(dt.get("qty"), 7) > 0:
				row = stock_entry.append("items")
				row.item_code = d.item_code
				row.qty = flt(dt.get("qty"), 7)
				qty_all += row.qty
				row.uom = d.uom or frappe.get_cached_value("Item", d.item_code, "stock_uom")
				row.stock_uom = frappe.get_cached_value("Item", d.item_code, "stock_uom")
				row.batch_no = d.batch
				row.is_scrap_item = 1
				row.conversion_factor = get_conversion_factor(d.item_code, row.uom).get("conversion_factor", 1)
				row.s_warehouse = dt.get("warehouse")
				row.expense_account = d.expense_account

	if not qty_all:
		return 
	
	stock_entry.set_missing_values()
	rnd_account = frappe.db.get_value("Company", doc.company, "account_for_rnd_item_scrap")
	product_account = get_company_scrap_account(doc.company, "account_for_product_scrap")
	for row in stock_entry.items:
		item = frappe.db.get_value("Item", row.item_code, ["rnd_item", "item_group"], as_dict=True)
		if item.rnd_item:
			row.expense_account = rnd_account or get_company_scrap_account(
				doc.company, "account_for_raw_material_scrap"
			)
		elif item.item_group == "Products":
			row.expense_account = product_account
	stock_entry.insert(ignore_permissions=1)
	if submit:
		stock_entry.submit()

	return stock_entry.name



@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_warehouse(doctype, txt, searchfield, start, page_len, filters):
	return frappe.db.get_all("Warehouse", {"is_group":0},as_list=1)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_batch_numbers(doctype, txt, searchfield, start, page_len, filters):
	query = """select batch_id,  CONCAT("qty: ", round(batch_qty, 2)),  CONCAT("exp: ", expiry_date) from `tabBatch`
			where disabled = 0
			and name like {txt} """.format(
		txt=frappe.db.escape("%{0}%".format(txt))
	)

	if filters and filters.get("item"):
		query += " and item = {item}".format(item=frappe.db.escape(filters.get("item")))

	query += " order by expiry_date asc"
	return frappe.db.sql(query, filters)

@frappe.whitelist()
def get_current_batch_qty(batch):
	wip_warehouse = get_wip_warehouse()
	return sum(
		flt(d.get("qty"), 7)
		for d in get_batch_qty(batch)
		if d.get("warehouse") not in wip_warehouse
	)


def collect_expired_items():
	# v14: collect residual raw material (batch qty below 1) into a draft Scrap Request
	enable = frappe.db.get_single_value("Stock Settings", "enable_auto_collect_residual_raw_material")

	if not cint(enable):
		return
	
	wip_warehouse = get_wip_warehouse()

	# get data
	# only residual batch qty on non WIP warehouse
	data = frappe.db.sql("""
		SELECT 
			*
		FROM
			(SELECT 
				sle.batch_no AS batch,
					b.item,
					sle.warehouse,
					sle.company,
					SUM(sle.actual_qty) AS batch_qty,
					b.expiry_date,
					i.stock_uom AS uom,
					MAX(i.rnd_item) AS rnd_item
			FROM
				`tabStock Ledger Entry` sle
			LEFT JOIN `tabBatch` b ON b.name = sle.batch_no
			LEFT JOIN `tabItem` i ON i.name = b.item
			WHERE
				sle.is_cancelled = 0
					AND sle.batch_no IS NOT NULL
					AND sle.batch_no != ''
					AND sle.warehouse NOT IN %(wh)s
					AND i.item_group = 'Raw Material'
			GROUP BY sle.batch_no , sle.warehouse
			ORDER BY sle.modified ASC) a
		WHERE
			a.batch_qty > 0
			AND a.batch_qty < 1
	""", {"wh":wip_warehouse}, as_dict=1, debug=0)

	if not data:
		return

	companys = list(set([d.company for d in data]))
	result = {}
	
	for company in companys:
		try:
			switch_to_company_admin(company)
			sr_name = frappe.get_value("Scrap Request", {
				"system_generated":1, 
				"docstatus":0
			}, debug=0)

			if sr_name:
				doc = frappe.get_doc("Scrap Request", sr_name)
				# add tollerance approval on progress not more than 14 days ago
				if doc.status != "Pending" and getdate(doc.posting_date) > add_days(getdate(), -14):
					continue
			else:
				doc = frappe.new_doc("Scrap Request")

			# create scrap request
			for d in data:
				if d.company != company:
					continue

				temp = doc.get("items", {"batch":d.batch})
				if temp:
					row = temp[0]
				else:
					row = doc.append("items")
					row.item_code = d.item
					row.batch = d.batch
					row.rnd_item = d.rnd_item

				row.qty = flt(d.batch_qty, 7)
				row.uom = d.uom
			
			# validate drops rows without stock; skip instead of saving an empty request
			doc.set_current_batch_qty()
			if not doc.items:
				continue

			rm_account = get_company_scrap_account(company, "account_for_raw_material_scrap")
			doc.posting_date = getdate()
			doc.scrap_account = rm_account
			doc.reason = "Expired item (system)"
			doc.system_generated = 1
			doc.save(ignore_permissions=1)
			result[company] = doc.name
		except Exception:
			frappe.log_error(
				title="Scrap Request: failed to collect expired items",
				message=frappe.get_traceback(),
			)
			continue

	return result

def collect_expired_product(date=""):
	enable, default_within_days = frappe.db.get_value("Stock Settings","Stock Settings", ['enable_auto_collect_expired_products', 'expiry_days_product']) or (0,0)

	if not cint(enable):
		return

	base_date = getdate(date)
	default_within_days = flt(default_within_days)
	wip_warehouse = get_wip_warehouse()

	# v14: fetch everything expired as of the base date; the gap per
	# warehouse -> company -> stock settings is applied per row below
	use_date = base_date

	# get data
	# only get expired batch on batch qty non WIP warehouse
	data = frappe.db.sql("""
		SELECT 
			*
		FROM
			(SELECT 
				sle.batch_no AS batch, b.item,
					sle.warehouse,
					SUM(sle.actual_qty) AS batch_qty,
					b.expiry_date,
					sle.company,
					sle.stock_uom as uom
			FROM
				`tabStock Ledger Entry` sle
			LEFT JOIN `tabBatch` b ON b.name = sle.batch_no
			WHERE
				sle.is_cancelled = 0
					AND sle.batch_no IS NOT NULL
					AND sle.batch_no != ''
					AND sle.warehouse NOT IN %(wh)s
					AND b.expiry_date <= %(exp)s
					AND b.item_group = 'Products'
			GROUP BY sle.batch_no , sle.warehouse
			ORDER BY sle.company, b.expiry_date ASC) a
		WHERE
			a.batch_qty > 0
	""", {"wh":wip_warehouse, "exp":use_date}, as_dict=1, debug=0)

	# effective gap per row: warehouse -> company -> stock settings (0 falls through)
	warehouse_gaps = {}
	company_gaps = {}
	filtered = []
	for d in data:
		if d.warehouse not in warehouse_gaps:
			warehouse_gaps[d.warehouse] = flt(frappe.db.get_value("Warehouse", d.warehouse, "expiry_days_product"))
		if d.company not in company_gaps:
			company_gaps[d.company] = flt(frappe.db.get_value("Company", d.company, "expiry_days_product"))

		gap_value = warehouse_gaps[d.warehouse] or company_gaps[d.company] or default_within_days
		if getdate(d.expiry_date) <= add_days(base_date, gap_value):
			filtered.append(d)
	data = filtered

	if not data:
		return
	# guard against the same batch being scrapped twice by an overlapping/
	# repeated run (e.g. scheduler + a manual run close together)
	already_scrapped = set(
		frappe.db.sql(
			"""
			SELECT DISTINCT sed.item_code, sed.batch_no
			FROM `tabStock Entry Detail` sed
			JOIN `tabStock Entry` se ON se.name = sed.parent
			WHERE se.request_no = 'Expired Product' AND se.docstatus = 1
			"""
		)
	)

	max_items = cint(frappe.db.get_single_value("Stock Settings", "max_items_per_entry")) or 50
	companys = list(set([d.company for d in data]))
	result = {}
	for company in companys:
		try:
			switch_to_company_admin(company)
		except Exception:
			frappe.log_error(
				title="Scrap Request: failed to collect expired product",
				message=frappe.get_traceback(),
			)
			continue

		expense_account = get_company_scrap_account(company, "account_for_product_scrap")
		cost_center = frappe.db.get_value("Company", company, "cost_center")
		rnd_account = None
		# tracks remaining stock per item+warehouse as rows are picked, since
		# several expired batches of the same item/warehouse combination can
		# together exceed what's actually on hand (see batch-level negative
		# stock bug in Consignment Order)
		available_qty = {}
		skipped = []
		to_scrap = []

		# v14: natural sort by batch then warehouse
		company_data = sorted(
			[d for d in data if d.company == company],
			key=lambda d: (
				[int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", d.batch or "")],
				d.warehouse or "",
			),
		)

		for d in company_data:
			if (d.item, d.batch) in already_scrapped:
				continue

			key = (d.item, d.warehouse)
			if key not in available_qty:
				available_qty[key] = flt(
					frappe.db.get_value(
						"Bin", {"item_code": d.item, "warehouse": d.warehouse}, "actual_qty"
					)
				)

			if available_qty[key] < flt(d.batch_qty):
				skipped.append(d)
				continue
			available_qty[key] -= flt(d.batch_qty)
			to_scrap.append(d)

		if skipped:
			frappe.log_error(
				title="Scrap Request: expired product skipped (insufficient stock)",
				message="\n".join(
					f"{d.item} / batch {d.batch} / warehouse {d.warehouse}: needs {d.batch_qty}"
					for d in skipped
				),
			)

		entries = []
		for i in range(0, len(to_scrap), max_items):
			stock_entry = frappe.new_doc("Stock Entry")
			stock_entry.company = company
			stock_entry.stock_entry_type_view = "Waste Materials"
			stock_entry.purpose = "Material Issue"
			stock_entry.set_stock_entry_type()
			stock_entry.request_no = "Expired Product"

			for d in to_scrap[i : i + max_items]:
				row = stock_entry.append("items")
				row.item_code = d.item
				row.qty = flt(d.batch_qty, 7)
				row.uom = d.uom
				row.batch_no = d.batch
				row.is_scrap_item = 1
				row.conversion_factor = 1
				row.s_warehouse = d.get("warehouse")
				if frappe.db.get_value("Item", d.item, "rnd_item"):
					if rnd_account is None:
						rnd_account = frappe.db.get_value("Company", company, "account_for_rnd_item_scrap")
					row.expense_account = rnd_account or expense_account
				else:
					row.expense_account = expense_account
				row.cost_center = cost_center

			stock_entry.system_generated = 1
			stock_entry.remarks = "Expired products (system)"
			stock_entry.set_missing_values()
			try:
				stock_entry.insert(ignore_permissions=1)
				stock_entry.submit()
				entries.append(stock_entry.name)
			except Exception:
				frappe.log_error(
					title="Scrap Request: expired product chunk skipped",
					message=frappe.get_traceback(),
				)
				continue

		if entries:
			result[company] = entries

	return result
