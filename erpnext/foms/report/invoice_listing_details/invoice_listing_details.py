# Copyright (c) 2013, erfidner.id and contributors
# For license information, please see license.txt


import frappe
from frappe.utils import flt, cint
import datetime
import calendar

def execute(filters=None):
	return Report(filters).execute()

class Report():
	def __init__(self, filters):
		self.filters = filters

	def setup_condition(self):
		self.cond = ""
		self.cond_delete = ""
		self.cond_dn = ""

		if self.filters.get("customer"):
			self.cond += " and s.customer = %(customer)s "
		if self.filters.get("sales_invoice"):
			self.cond += " and s.name = %(sales_invoice)s "
		if self.filters.get("income_account"):
			self.cond += " AND si.income_account = %(income_account)s "

		today = datetime.date.today()
		first_day = today.replace(day=1)
		last_day = today.replace(day=calendar.monthrange(today.year, today.month)[1])
		self.filters.start_date = self.filters.get("start_date") or first_day
		self.filters.end_date = self.filters.get("end_date") or last_day
		self.cond += " and s.posting_date between %(start_date)s and %(end_date)s "
		self.cond_dn += " and dn.posting_date between %(start_date)s and %(end_date)s "
		self.cond_delete += " and dd.document_date between %(start_date)s and %(end_date)s "

		if cint(self.filters.get("show_credit_note")):
			self.cond += " and s.is_return = 1 "

	def setup_column(self):
		self.columns = [
			{"fieldname": "posting_date", 	"label": "Invoice Date", "fieldtype": "Date", 	"width":120, "options":""},
			{"fieldname": "sales_invoice", 	"label": "Invoice No", 	"fieldtype": "Link", 	"width":120, "options":"Sales Invoice"},
			{"fieldname": "status", 		"label": "Status", 		"fieldtype": "Data", 	"width":80, "options":""},
			{"fieldname": "customer", 		"label": "Customer", 	"fieldtype": "Link", 	"width":220, "options":"Customer"},
			{"fieldname": "outlet_name", 	"label": "Store Name", 	"fieldtype": "Data", 	"width":220, "options":""},
			{"fieldname": "po_no", 	"label": "Customer's PO", 	"fieldtype": "Data", 	"width":120, "options":""},
			{"fieldname": "delivery_note", 	"label": "Delivery Note","fieldtype": "Link", 	"width":140, "options":"Delivery Note"},
			{"fieldname": "delivery_date", 	"label": "Delivery Date","fieldtype": "Date", 	"width":120, "options":""},
			{"fieldname": "item_code", 		"label": "Item", 		"fieldtype": "Link", 	"width":100, "options":"Item"},
			{"fieldname": "qty", 			"label": "Qty", 		"fieldtype": "Float", 	"width":80, "options":""},
			{"fieldname": "uom", 			"label": "UOM", 		"fieldtype": "Link", 	"width":180, "options":"UOM"},
			{"fieldname": "weight", 		"label": "Weight (KG)", "fieldtype": "Float", 	"width":100, "options":""},
			{"fieldname": "total_weight", 		"label": "Total Weight (KG)", "fieldtype": "Float", 	"width":140, "options":""},
			{"fieldname": "cos", 			"label": "COS", 		"fieldtype": "Currency", "width":100, "options":""},
			{"fieldname": "rate", 			"label": "Price", 		"fieldtype": "Currency", "width":100, "options":""},
			{"fieldname": "amount", 		"label": "Amount", 		"fieldtype": "Currency", "width":120, "options":""},
			{"fieldname": "gst", 			"label": "GST", 		"fieldtype": "Percent", "width":100, "options":""},
			{"fieldname": "gst_amount", 	"label": "GST Amount", 	"fieldtype": "Currency", "width":120, "options":""},
			{"fieldname": "total_amount", 	"label": "Total Amount","fieldtype": "Currency", "width":120, "options":""},
		]
	
	def get_data(self):
		self.raw_data = frappe.db.sql("""
			SELECT 
				s.posting_date,
				s.name AS sales_invoice,
				s.customer,
				s.total,
				COALESCE(s.po_no, so.po_no) as po_no,
				"Submitted" as status,
				a.outlet_name,
				si.item_code,
				si.qty,
				si.item_tax_rate,
				si.rate,
				si.uom,
				p.total_weight as weight,
				si.stock_qty as total_weight,
				si.amount,
				si.net_amount,
				dn.name as delivery_note,
				dn.posting_date as delivery_date,
				si.net_amount,
				t.name AS tx_row,
				t.charge_type,
				t.rate as gst,
				t.tax_amount as gst_amount,
				sle_out.valuation_rate AS cos,
				ifnull(si.so_detail, si.name) as sod
			FROM
				`tabSales Invoice` s
					LEFT JOIN
				`tabSales Invoice Item` si ON si.parent = s.name 
					LEFT JOIN
				`tabSales Taxes and Charges` t ON t.parent = s.name
					left join
				`tabAddress` a on a.name = s.shipping_address_name
					LEFT JOIN
				`tabPackaging` p ON p.name = si.uom
					LEFT JOIN
				`tabDelivery Note Item` dni ON (si.so_detail = dni.so_detail or si.delivery_note = dni.parent)
					LEFT JOIN
				`tabDelivery Note` dn ON dn.name = dni.parent
					LEFT JOIN
				`tabSales Order` so ON (so.name = dni.against_sales_order
					OR so.name = si.sales_order)
					LEFT JOIN
				(SELECT 
					voucher_detail_no, item_code, batch_no, valuation_rate
				FROM
					`tabStock Ledger Entry`
				WHERE
					voucher_type = 'Delivery Note'
						AND actual_qty < 0
						AND is_cancelled = 0) sle_out ON sle_out.voucher_detail_no = dni.name
					AND sle_out.item_code = dni.item_code
					AND sle_out.batch_no = dni.batch_no
			WHERE 
				s.docstatus = 1
				{}
			group by s.name, si.name
			ORDER BY s.posting_date desc
		""".format(self.cond), self.filters, as_dict=1, debug=0)

		self.raw_data_single = frappe.db.sql("""
			SELECT 
				dn.customer,
				dni.item_code,
				dni.qty,
				dni.uom,
				dni.rate,
				dni.amount,
				dn.total,
				COALESCE(si.po_no, so.po_no) as po_no,
				t.name AS tx_row,
				t.charge_type,
				t.rate AS gst,
				t.tax_amount AS gst_amount,
				p.total_weight as weight,
				a.outlet_name,
				dn.name AS delivery_note,
				dni.stock_qty as total_weight,
				dn.posting_date AS delivery_date,
				sle_out.valuation_rate AS cos
			FROM
				`tabDelivery Note` dn
					LEFT JOIN
				`tabDelivery Note Item` dni ON dni.parent = dn.name
					LEFT JOIN
				`tabSales Taxes and Charges` t ON t.parent = dni.against_sales_order
					LEFT JOIN					
				`tabPackaging` p ON p.name = dni.uom
					LEFT JOIN
				`tabSales Invoice Item` sii ON (sii.so_detail = dni.so_detail or sii.delivery_note = dni.parent)
					LEFT JOIN		
				`tabSales Invoice` si ON sii.parent = si.name
					LEFT JOIN	
				`tabSales Order` so ON (so.name = dni.against_sales_order
					OR so.name = sii.sales_order)
					LEFT JOIN			
				`tabAddress` a on a.name = dn.shipping_address_name
					LEFT JOIN
				(SELECT 
					voucher_detail_no, item_code, batch_no, valuation_rate
				FROM
					`tabStock Ledger Entry`
				WHERE
					voucher_type = 'Delivery Note'
						AND actual_qty < 0
						AND is_cancelled = 0) sle_out ON sle_out.voucher_detail_no = dni.name
					AND sle_out.item_code = dni.item_code
					AND sle_out.batch_no = dni.batch_no
			WHERE
				dn.docstatus = 1
					AND dn.is_replacement = 0
					AND dn.is_donation = 0
					AND dn.is_marketing = 0
					AND dn.is_production = 0
					AND dn.is_pledge = 0
					AND dni.si_detail is null
					AND sii.name is null
					{}  
			ORDER BY dn.posting_date desc
		""".format(self.cond_dn), self.filters, as_dict=1, debug=0)

		self.raw_data_deleted = frappe.db.sql("""
			SELECT 
				dd.document_date AS posting_date,
					dd.deleted_name AS sales_invoice,
					'Deleted' AS status,
					NULL AS customer,
					NULL AS total,
					NULL AS outlet_name,
					NULL AS item_code,
					NULL AS qty,
					NULL AS item_tax_rate,
					NULL AS rate,
					NULL AS uom,
					NULL AS weight,
					NULL AS amount,
					NULL AS net_amount,
					NULL AS delivery_note,
					NULL AS delivery_date,
					NULL AS tx_row,
					NULL AS charge_type,
					NULL AS gst,
					NULL AS gst_amount,
					NULL AS cos
			FROM
				`tabDeleted Document` dd
			WHERE
				dd.deleted_doctype = 'Sales Invoice' 
				{}
			ORDER BY dd.document_date DESC			
		""".format(self.cond_delete), self.filters, as_dict=1)
	
		# cancelled invoices keep the numbering history visible, without amounts
		self.raw_data_cancelled = frappe.db.sql("""
			SELECT
				s.posting_date,
				s.name AS sales_invoice,
				'Cancelled' AS status,
				s.customer
			FROM
				`tabSales Invoice` s
					LEFT JOIN
				`tabSales Invoice Item` si ON si.parent = s.name
			WHERE
				s.docstatus = 2
				{}
			GROUP BY s.name
			ORDER BY s.posting_date DESC
		""".format(self.cond), self.filters, as_dict=1)

	def get_unbilled_remainder(self):
		"""Delivery Notes with an invoice on some lines only: list the quantity still not billed.

		The list above skips a Delivery Note once any invoice points to it or to its Sales Order line."""
		listed = {d.delivery_note for d in self.raw_data_single}
		candidates = frappe.db.sql("""
			SELECT dn.name
			FROM `tabDelivery Note` dn
			WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.per_billed < 99.99
				AND dn.is_replacement = 0 AND dn.is_donation = 0 AND dn.is_marketing = 0
				AND dn.is_production = 0 AND dn.is_pledge = 0
				{}
			ORDER BY dn.posting_date DESC, dn.name DESC
		""".format(self.cond_dn), self.filters, pluck="name")

		rows, groups = [], {}
		for name in candidates:
			if name in listed:
				continue

			orders = tuple(sorted(set(frappe.get_all(
				"Delivery Note Item", {"parent": name, "against_sales_order": ["is", "set"]}, pluck="against_sales_order"
			))))
			key = orders or name
			if key not in groups:
				groups[key] = get_unbilled_qty(name, orders)

			for line, qty in groups[key].get(name, []):
				rows.append(get_remainder_row(name, line, qty))

		return rows

	def process_data(self):
		self.data = []

		total_row = {
			"sales_invoice":"TOTAL",
			"amount":0,
			"total_weight":0,
			"gst_amount":0,
			"total_amount":0
		}
		if not self.filters.get("show_missing_invoice"):
			for d in self.raw_data:
				# calculate tax amount
				if d.total:
					d.gst_amount = flt(d.amount)/flt(d.total)*flt(d.gst_amount)
					d.total_amount = d.gst_amount + flt(d.amount)
				
				total_row["gst_amount"] += flt(d.gst_amount)
				total_row["total_weight"] += flt(d.total_weight)
				total_row["total_amount"] += flt(d.total_amount)
				total_row["amount"] += flt(d.amount)

				self.data.append(d)
			if self.raw_data:
				self.data.append(total_row)

		total_row_single = {
			"sales_invoice":"TOTAL",
			"amount":0,
			"total_weight":0,
			"gst_amount":0,
			"total_amount":0
		}
		self.raw_data_single += self.get_unbilled_remainder()
		if self.raw_data_single:
			self.data.append({})
			for d in self.raw_data_single:
				self.data.append(d)
				if d.total:
					d.gst_amount = flt(d.amount)/flt(d.total)*flt(d.gst_amount)
					d.total_amount = d.gst_amount + flt(d.amount)

				total_row_single["gst_amount"] += flt(d.gst_amount)
				total_row_single["total_weight"] += flt(d.total_weight)
				total_row_single["total_amount"] += flt(d.total_amount)
				total_row_single["amount"] += flt(d.amount)

			if self.raw_data_single:
				self.data.append(total_row_single)

		if not self.filters.get("show_missing_invoice"):
			if self.raw_data_cancelled or self.raw_data_deleted:
				self.data.append({})
				self.data += self.raw_data_cancelled
				self.data += self.raw_data_deleted

	def execute(self):
		self.setup_condition()
		self.setup_column()
		self.get_data()
		self.process_data()

		return self.columns, self.data

def get_unbilled_qty(delivery_note, orders):
	"""Unbilled stock quantity per Delivery Note line, compared over the whole Sales Order.

	One invoice line can bill several Delivery Note lines, or point to a return Delivery Note or to
	none, so billed quantity cannot be read from the link of a single line."""
	notes = {delivery_note}
	if orders:
		notes.update(frappe.get_all(
			"Delivery Note Item", {"against_sales_order": ["in", orders], "docstatus": 1}, pluck="parent"
		))
	values = {"notes": tuple(notes), "orders": orders or ("",)}

	lines = frappe.db.sql("""
		SELECT dni.name, dni.parent, dni.item_code, dni.stock_qty, dni.returned_qty, dn.per_billed
		FROM `tabDelivery Note Item` dni
			INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
		WHERE dn.name IN %(notes)s AND dn.docstatus = 1 AND dn.is_return = 0
			AND dn.is_replacement = 0 AND dn.is_donation = 0 AND dn.is_marketing = 0
			AND dn.is_production = 0 AND dn.is_pledge = 0
		ORDER BY dn.per_billed > 0, dn.posting_date DESC, dn.name DESC, dni.idx DESC
	""", values, as_dict=1)

	invoiced = frappe.db.sql("""
		SELECT si.item_code, si.delivery_note, si.stock_qty, s.is_return
		FROM `tabSales Invoice Item` si
			INNER JOIN `tabSales Invoice` s ON s.name = si.parent
		WHERE s.docstatus = 1 AND (si.sales_order IN %(orders)s OR si.delivery_note IN %(notes)s)
	""", values, as_dict=1)

	delivered, returned, billed, net_billed, linked = {}, {}, {}, {}, {}
	for d in lines:
		delivered[d.item_code] = delivered.get(d.item_code, 0) + flt(d.stock_qty)
		returned[d.item_code] = returned.get(d.item_code, 0) + flt(d.returned_qty)  # in stock UOM
	for d in invoiced:
		net_billed[d.item_code] = net_billed.get(d.item_code, 0) + flt(d.stock_qty)
		if not d.is_return:
			billed[d.item_code] = billed.get(d.item_code, 0) + flt(d.stock_qty)
			key = (d.delivery_note, d.item_code)
			linked[key] = linked.get(key, 0) + flt(d.stock_qty)

	short = {}
	for item, qty in delivered.items():
		# a return counts whether or not it was credited
		short[item] = min(qty - billed.get(item, 0), qty - returned.get(item, 0) - net_billed.get(item, 0))

	result = {}
	for d in lines:
		key = (d.parent, d.item_code)
		used = min(flt(d.stock_qty), linked.get(key, 0))
		linked[key] = linked.get(key, 0) - used
		qty = min(flt(d.stock_qty) - used, short[d.item_code])
		if flt(qty, 3) > 0:
			short[d.item_code] -= qty
			result.setdefault(d.parent, []).append((d.name, qty))

	return result


def get_remainder_row(delivery_note, line, stock_qty):
	row = frappe.db.sql("""
		SELECT
			dn.customer, dni.item_code, dni.uom, dni.rate, dni.conversion_factor, dn.total,
			so.po_no, t.name AS tx_row, t.charge_type, t.rate AS gst, t.tax_amount AS gst_amount,
			p.total_weight AS weight, a.outlet_name, dn.name AS delivery_note,
			dn.posting_date AS delivery_date
		FROM `tabDelivery Note` dn
			INNER JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
			LEFT JOIN `tabSales Order` so ON so.name = dni.against_sales_order
			LEFT JOIN `tabSales Taxes and Charges` t ON t.parent = dni.against_sales_order
			LEFT JOIN `tabPackaging` p ON p.name = dni.uom
			LEFT JOIN `tabAddress` a ON a.name = dn.shipping_address_name
		WHERE dn.name = %s AND dni.name = %s
		LIMIT 1
	""", (delivery_note, line), as_dict=1)[0]

	row.status = "Partly Billed"
	row.qty = flt(stock_qty / (flt(row.conversion_factor) or 1), 3)
	row.amount = flt(row.qty * flt(row.rate), 2)
	row.total_weight = stock_qty
	row.cos = frappe.db.get_value(
		"Stock Ledger Entry",
		{"voucher_type": "Delivery Note", "voucher_detail_no": line, "is_cancelled": 0, "actual_qty": ["<", 0]},
		"valuation_rate",
	)
	return row
