# Copyright (c) 2013, erfidner.id and contributors
# For license information, please see license.txt

"""
Report for daily accumulation broker vs stock
"""

import itertools

import frappe
from frappe.utils import flt, cint
from frappe import _

def execute(filters=None):
	return Report(filters).execute()

CARTON_FACTOR = 15

class Report():
	def __init__(self, filters):
		self.dn_key = {}
		self.data = []
		self.filters = filters
		self.outlets = []
		# List to store technical names of outlets
		self.outlet_names = []
		self.row_map ={
			"pic":{
				"outlets":"PIC"
			},
			"dn":{
				"outlets":"Delivery No",
			},
			"total_packs":{
				  	"outlets":"Total Packs",
					'po':0,
					'return':0,
					'delivery':0
			},
			"total_cartons":{
					"outlets":"Total Cartons", 
					'po':0,
					'return':0,
					'delivery':0
			}
		}

	def set_condition(self):
		self.cond_dn = ""
		self.cond_so = ""
		if self.filters.company:
			self.cond_dn += " and dn.company = %(company)s "
			self.cond_so += " and so.company = %(company)s "
		if self.filters.date:
			self.cond_dn += " and dn.delivery_date = %(date)s "
			self.cond_so += " and so.delivery_date = %(date)s "
		if self.filters.status and self.filters.status != "All":
			if self.filters.status == "Draft":
				self.cond_dn += " and dn.docstatus = 0 "
				self.cond_so += " and so.docstatus = 0 "
			elif self.filters.status == "Submitted":
				self.cond_dn += " and dn.docstatus = 1 "
				self.cond_so += " and so.docstatus = 1 "

		if self.filters.view_type == "Delivery Note":
			self.row_map['pic'] = {"outlets":"Outlets"}
			
	
	def get_data(self):
		dn_data = []
		so_data = []

		# DO (normal), DON (Donation) and Employee (giveaway) are all Delivery Note rows,
		# distinguished by the header-level is_donation/is_giveaway flags
		# Note: an unticked Check filter is dropped entirely by the client (falsy values
		# are not sent), so a missing key here always means "off", never "on".
		kind_cond = []
		if cint(self.filters.get("show_do", 0)):
			kind_cond.append("(dn.is_donation = 0 AND dn.is_giveaway = 0)")
		if cint(self.filters.get("show_don", 0)):
			kind_cond.append("(dn.is_donation = 1)")
		if cint(self.filters.get("show_employee", 0)):
			kind_cond.append("(dn.is_giveaway = 1)")

		if kind_cond:
			# Fetch transaction data from Delivery Note (normal, Donation and Employee/giveaway)
			# dn.outlet_name is fetched from the shipping address already, so no Address join is needed
			dn_data = frappe.db.sql("""
				SELECT t.* from (SELECT 
					dni.item_code,
					dn.docstatus,
					dn.customer,
					dn.contact_display,
					dn.name as delivery_note,
					'delivery-note' as source_route,
					dn.is_marketing,
					IFNULL(dn.outlet_name, dn.customer) AS outlet_name,
					SUM(CASE WHEN dn.is_return = 0 THEN dni.qty ELSE 0 END) AS total_qty,
					ABS(SUM(CASE WHEN dn.is_return = 1 THEN dni.qty ELSE 0 END)) AS total_qty_return,
					b.actual_qty / p.total_weight AS stock_qty
				FROM
					`tabDelivery Note Item` dni
						INNER JOIN
					`tabDelivery Note` dn ON dni.parent = dn.name
						INNER JOIN
					`tabItem` i ON i.name = dni.item_code
						INNER JOIN
					`tabBin` b ON b.item_code = dni.item_code
						AND b.warehouse = 'Finished Goods - GPL'
						INNER JOIN
					`tabPackaging` p ON p.name = i.default_packaging
				WHERE
					dn.docstatus != 2 
						AND dn.is_production = 0					
						AND dn.is_pledge = 0
						AND dn.customer != 'Marketing'
						AND ({})
						{}
				GROUP BY dni.item_code , dn.name) t
			""".format(" OR ".join(kind_cond), self.cond_dn), self.filters, as_dict=1, debug=0)

		if cint(self.filters.get("show_so", 0)):
			# Fetch transaction data from Sales Order (draft and submitted, not yet split into a DN)
			so_data = frappe.db.sql("""
				SELECT t.* from (SELECT 
					soi.item_code,
					so.docstatus,
					so.customer,
					so.contact_display,
					so.name as delivery_note,
					'sales-order' as source_route,
					0 as is_marketing,
					IFNULL(so.outlet_name, so.customer) AS outlet_name,
					SUM(soi.qty) AS total_qty,
					0 AS total_qty_return,
					b.actual_qty / p.total_weight AS stock_qty
				FROM
					`tabSales Order Item` soi
						INNER JOIN
					`tabSales Order` so ON soi.parent = so.name
						INNER JOIN
					`tabItem` i ON i.name = soi.item_code
						INNER JOIN
					`tabBin` b ON b.item_code = soi.item_code
						AND b.warehouse = 'Finished Goods - GPL'
						INNER JOIN
					`tabPackaging` p ON p.name = i.default_packaging
				WHERE
					so.docstatus != 2
						AND so.customer != 'Marketing'
						{}
				GROUP BY soi.item_code , so.name) t
			""".format(self.cond_so), self.filters, as_dict=1, debug=0)

		self.raw_data = sorted(dn_data + so_data, key=lambda d: d.outlet_name or "")

	def setup_columns(self):
		# Define static (fixed) columns first
		label = "Outlets"
		if self.filters.view_type == "Delivery Note":
			label = "Delivery Note"

		self.columns = [
			{"fieldname": "outlets",   "label": _(label),    "fieldtype": "Data", "width": 120, "options": ""},
			{"fieldname": "part_number_group",   "label": _("Part Number Group"),    "fieldtype": "Data", "width": 150, "options": ""},
		]
		
		# Dynamically append columns based on the list of outlets
		self.outlet_names = []
		self.key_total = {}
		for d in self.raw_data:
			key, label = self.get_outlet_name(d.outlet_name, d.delivery_note)
			if self.filters.view_type == "All Outlets":
				width = 220
			else:
				width = 180

			
			if key not in self.outlet_names:
				self.columns.append({
					"fieldname": key,           # Unique fieldname (technical outlet name)
					"label": _(label),            # Column label (can be customized)
					"fieldtype": "Data",                 # Data type
					"width": width,                        # Column width
				})
				self.row_map["total_packs"][key] = 0
				self.row_map["total_cartons"][key] = 0
				if self.filters.view_type == "Delivery Note":
					self.row_map['pic'][key] = d.outlet_name
				else:
					self.row_map['pic'][key] = d.contact_display
					self.row_map['dn'][key] = d.delivery_note
					key_status = f"{key}_status"
					self.row_map['dn'][key_status] = d.docstatus
					key_route = f"{key}_route"
					self.row_map['dn'][key_route] = d.source_route
				self.outlet_names.append(key)			
				

			# Item code
			if d.item_code not in self.row_map:
				self.row_map[d.item_code] = {
					key: d.total_qty, 
					'outlets':d.item_code, 
					'po':0,
					'return':0,
					'delivery':0
				}
			elif key not in self.row_map[d.item_code]:
				self.row_map[d.item_code][key] = flt(d.total_qty)
			else:
				self.row_map[d.item_code][key] += flt(d.total_qty)
			self.key_total.setdefault(d.item_code, )

			# Total
			if key not in self.row_map["total_packs"]:
				self.row_map["total_packs"][key] = flt(d.total_qty)
			else:
				self.row_map["total_packs"][key] += flt(d.total_qty)

			self.row_map["total_cartons"][key] = flt(flt(self.row_map["total_packs"].get(key)) / CARTON_FACTOR,0) or 1


			self.row_map[d.item_code]['po'] += (d.total_qty - d.total_qty_return)
			self.row_map[d.item_code]['return'] += d.total_qty_return
			self.row_map[d.item_code]['delivery'] += d.total_qty

		self.columns += [
			{"fieldname": "po",   		"label": _("PO"),    		"fieldtype": "Float", "width": 100, "options": ""},
			{"fieldname": "return",   	"label": _("Return"),    	"fieldtype": "Float", "width": 100, "options": ""},
			{"fieldname": "delivery",   "label": _("Delivery"),     "fieldtype": "Float", "width": 100, "options": ""},
		]

		for key, val in self.row_map.items():
			if key not in ['total_packs', 'pic', 'total_cartons', 'dn']:
				self.row_map["total_packs"]['po'] += val['po']
				self.row_map["total_packs"]['return'] += val['return']
				self.row_map["total_packs"]['delivery'] += val['delivery']
			
		
		self.row_map["total_cartons"]['po'] = flt(self.row_map["total_packs"]['po'] / CARTON_FACTOR,0)
		self.row_map["total_cartons"]['return'] = flt(self.row_map["total_packs"]['return'] / CARTON_FACTOR,0)
		self.row_map["total_cartons"]['delivery'] = flt(self.row_map["total_packs"]['delivery'] / CARTON_FACTOR,0)


	def get_outlet_name(self, outlet_name, dn_name):
		if self.filters.view_type == "All Outlets":
			text = outlet_name
		else:
			text = dn_name
		
		key = frappe.scrub(text)
		if dn_name not in self.dn_key:
			if key in self.outlet_names:
				for d in itertools.count(2):
					temp = text + f" #{d}"
					key = frappe.scrub(temp)
					if key not in self.outlet_names:
						self.dn_key[dn_name] = {"key":key, "text":temp}
						return key, temp
			else:
				self.dn_key[dn_name] = {"key":key, "text":text}
				return key, text
		else:
			return self.dn_key[dn_name]['key'], self.dn_key[dn_name]['text']
	
	def get_item_name(self, text):
		return text
	
	def prepare_data(self):
		self.data = []
		self.data.append(self.row_map['pic'])
		for key, val in self.row_map.items():
			if key not in ['pic', 'total_packs', 'total_cartons']:
				self.data.append(val)
		self.data.append(self.row_map['total_packs'])
		self.data.append(self.row_map['total_cartons'])

	def execute(self):
		self.set_condition()
		self.get_data()         # Fetch and process the transaction data
		self.setup_columns()    # Set up the dynamic columns for the report
		self.prepare_data()

		# Return the columns and data back to the Frappe framework
		return self.columns, self.data
