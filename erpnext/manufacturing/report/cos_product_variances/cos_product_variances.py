# Copyright (c) 2013, erfidner.id and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import flt, getdate
import datetime

def execute(filters=None):
	return Report(filters).execute()

class Report():
	def __init__(self, filters):
		self.filters = filters
		# (column label, column fieldname, [accepted additional-cost descriptions])
		# descriptions follow what is posted to Landed Cost Taxes and Charges by
		# the different cost paths:
		#   - erp_api.add_operation_additional_costs: "<Keyword> Cost"
		#   - erp_api.add_rate_card_additional_costs: "<Keyword> (Rate Card)"
		#   - legacy entries before the rate-card rename: "Electrical Cost"
		# electricity is tracked under the "Utilities"/"Electrical" keywords and
		# wages under "Wages"/"Manpower"
		self.cost_type = [
			("Electricity", "utilities", ["Utilities Cost", "Electrical Cost", "Utilities (Rate Card)"]),
			("Consumable", "consumable", ["Consumable Cost", "Consumable (Rate Card)"]),
			("Machinery", "machinery", ["Machinery Cost", "Machinery (Rate Card)"]),
			("Wages", "wages", ["Wages Cost", "Manpower (Rate Card)"]),
		]

	def setup_condition(self):
		self.cond = ""
		self.filters.from_date = getdate(self.filters.get("from_date") or "2000-01-01")
		self.filters.to_date = getdate(self.filters.get("to_date") or "2099-01-01")

		# Build optional conditions, prefixed with AND to attach after base filters
		if self.filters.get("work_order"):
			self.cond += " AND s.work_order = %(work_order)s"

		if self.filters.get("product"):
			self.cond += " AND w.production_item = %(product)s"

		# Normalize and apply Work Order status filter if provided
		status = self.filters.get("status")
		if status:
			if status in ['Not Started', 'Completed', 'Closed']:
				self.cond += " AND w.status = %(status)s"
			else:
				self.cond += " AND w.current_operation = %(status)s"
				
	def setup_column(self):
		self.columns = [
			{"fieldname": "posting_date", 		"label": "Posting Date", 	"fieldtype": "Date", 		"width":100, "options":""},
			{"fieldname": "stock_entry", 		"label": "Stock Entry", 	"fieldtype": "Link", 		"width":140, "options":"Stock Entry"},
			{"fieldname": "work_order", 		"label": "Work Order", 		"fieldtype": "Link", 		"width":140, "options":"Work Order"},
			{"fieldname": "product", 			"label": "Product", 		"fieldtype": "Link", 		"width":120, "options":"Item"},
			{"fieldname": "operation", 			"label": "Operation", 		"fieldtype": "Data", 		"width":120, "options":""},
			{"fieldname": "debit", 				"label": "Debit", 			"fieldtype": "Currency", 	"width":100, "options":""},
			{"fieldname": "credit", 			"label": "Credit", 			"fieldtype": "Currency", 	"width":100, "options":""},
			{"fieldname": "prev_value", 		"label": "Retrieved from Previous Step",	"fieldtype": "Currency", 	"width":210, "options":""},
			{"fieldname": "raw_material", 		"label": "Raw Material",	"fieldtype": "Currency", 	"width":110, "options":""},
			{"fieldname": "costs", 				"label": "Total Costs",	"fieldtype": "Currency", 	"width":110, "options":""}
		]
		# consumable & machinery are not used, keep the columns hidden
		hidden_fields = {"consumable", "machinery"}
		for label, field, _descriptions in self.cost_type:
			col = {
				"fieldname": field, 			
				"label": label, 		
				"fieldtype": "Currency",    
				"width":90, 
			}
			if field in hidden_fields:
				col["hidden"] = 1
			self.columns.append(col)
	
	def get_data(self):
		use_test= 0

		if not use_test:
			self.raw_data = frappe.db.sql("""
				SELECT 
					s.posting_date,
					s.name AS stock_entry,
					s.work_order,
					-- rate-card costs are posted on the Manufacture entry which
					-- carries no operation; treat them as Harvesting costs
					CASE
						WHEN s.purpose = 'Manufacture' THEN 'Harvesting'
						ELSE s.operation
					END AS operation,
					si.expense_account,
					si.description,
					w.production_item AS product,
					si.amount,
					si.cost_center,
					s.total_additional_costs,
					-- only the transfer entries represent material flow; the
					-- Manufacture entry must not overwrite Harvesting raw_mat
					CASE WHEN s.purpose = 'Manufacture' THEN NULL ELSE s.total_outgoing_value END AS total_outgoing_value,
					CASE
						WHEN s.purpose = 'Manufacture' THEN NULL
						ELSE s.total_outgoing_value - s.total_additional_costs
					END AS raw_mat
				FROM
					`tabWork Order` w
						LEFT JOIN
					`tabStock Entry` s ON s.work_order = w.name
						LEFT JOIN
					`tabLanded Cost Taxes and Charges` si ON si.parent = s.name
				WHERE
					s.docstatus = 1
						AND (
							(s.purpose = 'Material Transfer for Manufacture' AND s.operation IS NOT NULL)
							OR s.purpose = 'Manufacture'
						)
						AND w.planned_start_date between %(from_date)s and %(to_date)s
						{}
				ORDER BY s.work_order desc, s.creation asc
			""".format(self.cond), self.filters, as_dict=1)
		else:
			self.raw_data = get_test_data()
	
	def process_data(self):
		self.data = []

		temp_data = []
		data_mapping = {}
		wo_mapping = {}
		cur_key = ""
		for d in self.raw_data:
			if d.work_order not in data_mapping:
				data_mapping[d.work_order] = {
					"Seeding": {
						"costs":0,
						"rawmat":0,
						'row':{}
					},
					"Transplanting": {
						"costs":0,
						"rawmat":0,
						'row':{}
					},
					"Harvesting": {
						"costs":0,
						"rawmat":0,
						'row':{}
					},
					"total":{
						"debit":0,
						"credit":0,
						"prev_value":0,
						"row":None
					}
				}
			
			row = d
			# only the transfer entries carry material value; Manufacture
			# (rate-card) rows have raw_mat = None and must not clobber it
			if d.raw_mat is not None:
				data_mapping[d.work_order][d.operation]["rawmat"] = d.raw_mat
			if not data_mapping[d.work_order][d.operation]['row']:
				data_mapping[d.work_order][d.operation]['row'] = d

			for label, field, descriptions in self.cost_type:
				if d.description in descriptions:
					amount = flt(data_mapping[d.work_order][d.operation]['row'].get(field)) + flt(d.amount)
					data_mapping[d.work_order][d.operation]['row'][field] = amount
					# add this row only: "amount" is already the running sum of the column
					data_mapping[d.work_order][d.operation]["costs"] += flt(d.amount)
					data_mapping[d.work_order]["total"][field] = flt(data_mapping[d.work_order]["total"].get(field)) + flt(d.amount)

		cur_wo = ""
		for wo, values in data_mapping.items():
			for opr, dt in values.items():
				d = dt['row']
				if not d:
					continue
				
				d['raw_material'] = data_mapping[d.work_order][d.operation]["rawmat"]
				d['costs'] = data_mapping[d.work_order][d.operation]["costs"]
				d['debit'] = 0
				if d.operation == "Seeding":
					d['credit'] = data_mapping[d.work_order]['Seeding']["costs"]
					d['prev_value'] = 0
				elif d.operation == "Transplanting":
					d['credit'] = ( 
						data_mapping[d.work_order]['Seeding']["costs"] +
						data_mapping[d.work_order]['Seeding']["rawmat"] + 
						data_mapping[d.work_order]['Transplanting']["costs"] 
					)
					d['prev_value'] = ( 
						data_mapping[d.work_order]['Seeding']["costs"] +
						data_mapping[d.work_order]['Seeding']["rawmat"] 
					)
				elif d.operation == "Harvesting":
					d['credit'] = ( 
						data_mapping[d.work_order]['Seeding']["costs"] +
						data_mapping[d.work_order]['Seeding']["rawmat"] + 
						data_mapping[d.work_order]['Transplanting']["costs"] +
						data_mapping[d.work_order]['Transplanting']["rawmat"] +
						data_mapping[d.work_order]['Harvesting']["costs"] 
					)
					d['prev_value'] = ( 
						data_mapping[d.work_order]['Seeding']["costs"] +
						data_mapping[d.work_order]['Seeding']["rawmat"] + 
						data_mapping[d.work_order]['Transplanting']["costs"] +
						data_mapping[d.work_order]['Transplanting']["rawmat"]
					)
				
				values['total']['credit'] += d['credit']
				values['total']['prev_value'] += d['prev_value']
				self.data.append(d)
			values['total']['operation'] = "Total"
			self.data.append(values['total'])
			self.data.append({})
		
		if self.data:
			del self.data[-1]
	
	def get_cost_column_field(self, cost_type):
		return cost_type.lower()

	def execute(self):
		self.setup_condition()
		self.setup_column()
		self.get_data()
		self.process_data()

		return self.columns, self.data


TEST_DATA = [
{'posting_date': datetime.date(2024, 10, 23), 'stock_entry': 'SE-00009/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Seeding', 		'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Utilities Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 4, 'total_outgoing_value': 10, 'raw_mat': 6},
{'posting_date': datetime.date(2024, 10, 23), 'stock_entry': 'SE-00009/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Seeding', 		'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Machinery Cost', 	'amount': 2, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 4, 'total_outgoing_value': 10, 'raw_mat': 6},
{'posting_date': datetime.date(2024, 10, 23), 'stock_entry': 'SE-00009/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Seeding', 		'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Consumable Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 4, 'total_outgoing_value': 10, 'raw_mat': 6},
{'posting_date': datetime.date(2024, 10, 23), 'stock_entry': 'SE-00009/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Seeding', 		'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Wages Cost', 		'amount': 2, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 4, 'total_outgoing_value': 10, 'raw_mat': 6},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'TR-00005/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Transplanting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Utilities Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 2, 'total_outgoing_value': 6, 'raw_mat': 4},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'TR-00005/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Transplanting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Wages Cost', 		'amount': 1, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 2, 'total_outgoing_value': 6, 'raw_mat': 4},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'TR-00005/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Transplanting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Consumable Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 2, 'total_outgoing_value': 6, 'raw_mat': 4},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'TR-00005/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Transplanting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Machinery Cost', 	'amount': 1, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 2, 'total_outgoing_value': 6, 'raw_mat': 4},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'HR-00008/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Harvesting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Consumable Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 1, 'total_outgoing_value': 2, 'raw_mat': 1},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'HR-00008/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Harvesting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Machinery Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 1, 'total_outgoing_value': 2, 'raw_mat': 1},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'HR-00008/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Harvesting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Utilities Cost', 	'amount': 0, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 1, 'total_outgoing_value': 2, 'raw_mat': 1},
{'posting_date': datetime.date(2024, 10, 25), 'stock_entry': 'HR-00008/2024', 'work_order': '24-014156-004',"product":"PR-AV-SPC", 'operation': 'Harvesting', 	'expense_account': '540000 - COS Prod Variance - GPL', 'description': 'Wages Cost', 		'amount': 1, 'cost_center': '4020 - Packing - GPL', 'total_additional_costs': 1, 'total_outgoing_value': 2, 'raw_mat': 1}
]

def get_test_data():
	res = []
	for d in TEST_DATA:
		res.append(frappe._dict(d))
	
	return res
