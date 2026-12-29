# Copyright (c) 2021, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

import json

import frappe
from dateutil.relativedelta import relativedelta
from frappe import _
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe.query_builder import Case
from frappe.query_builder.functions import Sum
from frappe.utils import (
	cint,
	date_diff,
	flt,
	get_datetime,
	get_link_to_form,
	getdate,
	nowdate,
	time_diff_in_hours,cstr
)
from frappe.utils import safe_abs as abs

from erpnext.stock.stock_ledger import get_valuation_rate
from pypika import functions as fn

from erpnext.manufacturing.doctype.bom.bom import (
	get_bom_item_rate,
	get_bom_items_as_dict,
	validate_bom_no,
)
from erpnext.manufacturing.doctype.manufacturing_settings.manufacturing_settings import (
	get_mins_between_operations,
)
from erpnext.stock.doctype.batch.batch import make_batch
from erpnext.stock.doctype.item.item import get_item_defaults, validate_end_of_life
from erpnext.stock.doctype.serial_no.serial_no import (
	auto_make_serial_nos,
	clean_serial_no_string,
	get_auto_serial_nos,
	get_serial_nos,
)
from erpnext.stock.stock_balance import get_planned_qty, update_bin_qty
from erpnext.stock.utils import get_bin, get_latest_stock_qty, validate_warehouse_company
from erpnext.utilities.transaction_base import validate_uom_is_integer
from frappe.model.naming import set_name_by_naming_series, set_name_from_naming_options, parse_naming_series, getseries
from erpnext.accounts.utils import get_company_default

class OverProductionError(frappe.ValidationError):
	pass


class CapacityError(frappe.ValidationError):
	pass


class StockOverProductionError(frappe.ValidationError):
	pass


class OperationTooLongError(frappe.ValidationError):
	pass


class ItemHasVariantError(frappe.ValidationError):
	pass


class SerialNoQtyError(frappe.ValidationError):
	pass


class WorkOrder(Document):
	def onload(self):
		ms = frappe.get_doc("Manufacturing Settings")
		self.set_onload("material_consumption", ms.material_consumption)
		self.set_onload("backflush_raw_materials_based_on", ms.backflush_raw_materials_based_on)
		self.set_onload("overproduction_percentage", ms.overproduction_percentage_for_work_order)

	def validate(self):
		self.validate_production_item()
		if self.bom_no:
			validate_bom_no(self.production_item, self.bom_no)

		self.validate_sales_order()
		self.set_default_warehouse()
		self.validate_warehouse_belongs_to_company()
		self.get_workstation_cost()
		self.calculate_operating_cost()
		self.validate_qty()
		self.validate_transfer_against()
		self.validate_operation_time()
		self.status = self.get_status()
		self.validate_workstation_type()

		validate_uom_is_integer(self, "stock_uom", ["qty", "produced_qty"])

		self.set_packet_size()
		self.set_required_items()
		self.validate_non_stock_items()
		self.set_is_salad_item()

	def on_update_after_submit(self):
		self.validate_cost_editing()
		self.calculate_operating_cost()
		self.write_opr_version()
		self.db_update()

	def autoname(self):
		if cint(self.operation_no):
			alpha_map = ["A", "B", "C", "D", "E", "F"]
			alpha = alpha_map[cint(self.operation_no)-1]
			if self.foms_lot_name:
				series = self.foms_lot_name + "-.###.-{}".format( alpha )
			else:
				series = self.naming_series + ".###.-{}".format( alpha )
		else:
			if self.foms_lot_name:
				series = self.foms_lot_name + "-.###"
			else:
				series = self.naming_series + ".###"

		self.name = parse_naming_series(series, doc=self)

	def validate_workstation_type(self):
		for row in self.operations:
			if not row.workstation and not row.workstation_type:
				msg = f"Row {row.idx}: Workstation or Workstation Type is mandatory for an operation {row.operation}"
				frappe.throw(_(msg))

	def validate_non_stock_items(self):
		is_stock_item = {}
		remove_list = []
		for d in self.get("required_items"):
			stock_item = 0
			if not d.item_code in is_stock_item:
				stock_item = frappe.get_value("Item", d.item_code, "is_stock_item")
				is_stock_item[d.item_code] = stock_item
			else:
				stock_item = is_stock_item[d.item_code]
			

			if not stock_item:
				remove_list.append(d)
		
		for d in remove_list:
			self.remove(d)

	def validate_sales_order(self):
		if self.sales_order:
			self.check_sales_order_on_hold_or_close()
			so = frappe.db.sql(
				"""
				select so.name, so_item.delivery_date, so.project
				from `tabSales Order` so
				inner join `tabSales Order Item` so_item on so_item.parent = so.name
				left join `tabProduct Bundle Item` pk_item on so_item.item_code = pk_item.parent
				where so.name=%s and so.docstatus = 1
					and so.skip_delivery_note  = 0 and (
					so_item.item_code=%s or
					pk_item.item_code=%s )
			""",
				(self.sales_order, self.production_item, self.production_item),
				as_dict=1,
			)

			if not so:
				so = frappe.db.sql(
					"""
					select
						so.name, so_item.delivery_date, so.project
					from
						`tabSales Order` so, `tabSales Order Item` so_item, `tabPacked Item` packed_item
					where so.name=%s
						and so.name=so_item.parent
						and so.name=packed_item.parent
						and so.skip_delivery_note = 0
						and so_item.item_code = packed_item.parent_item
						and so.docstatus = 1 and packed_item.item_code=%s
				""",
					(self.sales_order, self.production_item),
					as_dict=1,
				)

			if len(so):
				if not self.expected_delivery_date:
					self.expected_delivery_date = so[0].delivery_date

				if so[0].project:
					self.project = so[0].project

				if not self.material_request:
					self.validate_work_order_against_so()
			else:
				frappe.throw(_("Sales Order {0} is not valid").format(self.sales_order))

	def validate_cost_editing(self):
		old_doc = self.get_doc_before_save()
		if not old_doc:
			return
		
		cost_fields = ['electrical_cost', 'consumable_cost', 'machinery_cost', 'wages_cost', 'rent_cost']
		for d in self.get("operations"):
			total_rate = 0
			edit = False
			row = old_doc.get("operations", {"name":d.name})
			if row:
				row = row[0]
			else:
				continue

			for field in cost_fields:
				if d.get(field) != row.get(field):
					edit = True
				total_rate += flt(d.get(field))
			
			if edit and flt(d.completed_qty) != 0:
				frappe.throw(_(f"Cannot editing cost for completed operation <b>{d.operation}</b>"))

			d.operation_rate = total_rate		
	
	def write_opr_version(self):
		for d in self.get("operations"):
			if d.enable_cost_editing:
				d.version = "Custom"
			else:
				d.version = frappe.get_value("Workstation", d.workstation, "version") or 1

	def update_sales_order(self, state="Start"):
		# temporary only update the sales order no, not from request

		if not self.sales_order_no:
			return
		
		def get_sales_order():
			data = [ cstr(x).strip() for x in self.sales_order_no.split(",") ]
			return data
		
		so_list = get_sales_order()
		for d in so_list:
			doc = frappe.get_doc("Sales Order", d)
			if state == "Start":
				doc.update_work_order_reference(self.name, self.production_item)
			elif state == "Finish":
				doc.update_work_progress(self.production_item, self.qty)
				# create draft for single good

			doc.db_update()

	def check_sales_order_on_hold_or_close(self):
		status = frappe.db.get_value("Sales Order", self.sales_order, "status")
		if status in ("Closed", "On Hold"):
			frappe.throw(_("Sales Order {0} is {1}").format(self.sales_order, status))

	def set_default_warehouse(self):
		if not self.wip_warehouse and not self.skip_transfer:
			self.wip_warehouse = frappe.db.get_single_value(
				"Manufacturing Settings", "default_wip_warehouse"
			)
		if not self.fg_warehouse:
			self.fg_warehouse = frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse")

		if not self.source_warehouse:
			self.source_warehouse = frappe.db.get_single_value("Manufacturing Settings", "default_source_warehouse")

	def validate_warehouse_belongs_to_company(self):
		warehouses = [self.fg_warehouse, self.wip_warehouse]
		for d in self.get("required_items"):
			if d.source_warehouse not in warehouses:
				warehouses.append(d.source_warehouse)

		for wh in warehouses:
			validate_warehouse_company(wh, self.company)

	def get_workstation_cost(self):
		for d in self.get("operations"):
			if d.workstation:
				doc = frappe.get_doc("Workstation", d.workstation)
				if doc.calculation_type in ("Per KG", "Per Qty"):
					d.electrical_cost = doc.per_qty_rate_electricity
					d.consumable_cost = doc.per_qty_rate_consumable
					d.machinery_cost = doc.per_qty_rate_machinery
					d.wages_cost = doc.per_qty_rate_wages
					d.rent_cost = 0
				else:
					d.electrical_cost = doc.hour_rate_electricity
					d.consumable_cost = doc.hour_rate_consumable
					d.machinery_cost = 0
					d.wages_cost = doc.hour_rate_labour
					d.rent_cost = doc.hour_rate_rent

	def calculate_operating_cost(self):
		self.planned_operating_cost, self.actual_operating_cost = 0.0, 0.0
		planned_qty = self.gross_weight
		actual_qty = self.gross_weight
		for d in self.get("operations"):
			if d.calculation_type == "Per Hour":
				d.planned_operating_cost = flt(d.operation_rate) * (flt(d.time_in_mins) / 60.0)
				d.actual_operating_cost = flt(d.operation_rate) * (flt(d.actual_operation_time) / 60.0)
			else:
				d.planned_operating_cost = flt(d.operation_rate) * (flt(planned_qty))
				d.actual_operating_cost = flt(d.operation_rate) * (flt(actual_qty))

			self.planned_operating_cost += flt(d.planned_operating_cost)
			self.actual_operating_cost += flt(d.actual_operating_cost)

		variable_cost = (
			self.actual_operating_cost if self.actual_operating_cost else self.planned_operating_cost
		)

		self.total_operating_cost = (
			flt(self.additional_operating_cost) + flt(variable_cost) + flt(self.corrective_operation_cost)
		)

	def validate_work_order_against_so(self):
		# already ordered qty
		ordered_qty_against_so = frappe.db.sql(
			"""select sum(qty) from `tabWork Order`
			where production_item = %s and sales_order = %s and docstatus < 2 and name != %s""",
			(self.production_item, self.sales_order, self.name),
		)[0][0]

		total_qty = flt(ordered_qty_against_so) + flt(self.qty)

		# get qty from Sales Order Item table
		so_item_qty = frappe.db.sql(
			"""select sum(stock_qty) from `tabSales Order Item`
			where parent = %s and item_code = %s""",
			(self.sales_order, self.production_item),
		)[0][0]
		# get qty from Packing Item table
		dnpi_qty = frappe.db.sql(
			"""select sum(qty) from `tabPacked Item`
			where parent = %s and parenttype = 'Sales Order' and item_code = %s""",
			(self.sales_order, self.production_item),
		)[0][0]
		# total qty in SO
		so_qty = flt(so_item_qty) + flt(dnpi_qty)

		allowance_percentage = flt(
			frappe.db.get_single_value(
				"Manufacturing Settings", "overproduction_percentage_for_sales_order"
			)
		)

		if total_qty > so_qty + (allowance_percentage / 100 * so_qty):
			frappe.throw(
				_("Cannot produce more Item {0} than Sales Order quantity {1}").format(
					self.production_item, so_qty
				),
				OverProductionError,
			)

	def update_status(self, status=None):
		"""Update status of work order if unknown"""
		if status != "Stopped" and status != "Closed":
			status = self.get_status(status)

		if status != self.status:
			self.db_set("status", status)

		self.update_required_items()

		return status

	def get_status(self, status=None):
		from erpnext.controllers.foms import OPERATION_MAP_NAME
		single_complete = frappe.db.get_single_value(
			"Manufacturing Settings", "allow_single_completed_work_order"
		)
		"""Return the status based on stock entries against this work order"""
		if not status:
			status = self.status

		if self.docstatus == 0:
			status = "Draft"
		elif self.docstatus == 1:
			if status != "Stopped":
				stock_entries = frappe.db.sql(
						"""select purpose, sum(fg_completed_qty) as qty, is_return
					from `tabStock Entry` where work_order=%s and docstatus=1 and is_return = 0
					group by purpose""",
						self.name, as_dict=1
					)
				
				return_qty = frappe.db.sql("""
					SELECT 
						purpose, SUM(fg_completed_qty) AS qty, is_return, operation
					FROM
						`tabStock Entry`
					WHERE
						work_order = %s
							AND docstatus = 1
							AND is_return = 1
					GROUP BY operation
				""", self.name, as_dict=1)
				is_closed = 0
				for d in return_qty:
					if d.qty >= self.qty:
						status = 'Closed'
						is_closed = 1

				
				if not is_closed:
					if not stock_entries:
						status = "Not Started"
					else:
						status = "In Process"

					got_manufacture = False
					for d in stock_entries:
						if d.purpose == "Manufacture":
							got_manufacture = True
							produced_qty = d.qty
							if flt(produced_qty) >= flt(self.qty) or (flt(produced_qty) and single_complete):
								status = "Completed"

							self.db_set("produced_qty", flt(produced_qty))
							
					if not got_manufacture:
						self.db_set("produced_qty", 0)

		else:
			status = "Cancelled"

		if status == "Completed":
			self.update_sales_order(state="Finish")

		return status

	def update_work_order_qty(self):
		"""Update **Manufactured Qty** and **Material Transferred for Qty** in Work Order
		based on Stock Entry"""

		allowance_percentage = flt(
			frappe.db.get_single_value("Manufacturing Settings", "overproduction_percentage_for_work_order")
		)
		if not allowance_percentage:
			return

		for purpose, fieldname in (
			("Manufacture", "produced_qty"),
			("Material Transfer for Manufacture", "material_transferred_for_manufacturing"),
		):
			if (
				purpose == "Material Transfer for Manufacture"
				and self.operations
				and self.transfer_material_against == "Job Card"
			):
				continue

			qty = flt(
				frappe.db.sql(
					"""select sum(fg_completed_qty)
				from `tabStock Entry` where work_order=%s and docstatus=1
				and purpose=%s""",
					(self.name, purpose),
				)[0][0]
			)

			completed_qty = self.qty + (allowance_percentage / 100 * self.qty)
			if qty > completed_qty:
				frappe.throw(
					_("{0} ({1}) cannot be greater than planned quantity ({2}) in Work Order {3}").format(
						self.meta.get_label(fieldname), qty, completed_qty, self.name
					),
					StockOverProductionError,
				)

			self.db_set(fieldname, qty)
			self.set_process_loss_qty()

			from erpnext.selling.doctype.sales_order.sales_order import update_produced_qty_in_so_item

			if self.sales_order and self.sales_order_item:
				update_produced_qty_in_so_item(self.sales_order, self.sales_order_item)

		if self.production_plan:
			self.update_production_plan_status()

	def set_process_loss_qty(self):
		process_loss_qty = flt(
			frappe.db.sql(
				"""
				SELECT sum(qty) FROM `tabStock Entry Detail`
				WHERE
					is_process_loss=1
					AND parent IN (
						SELECT name FROM `tabStock Entry`
						WHERE
							work_order=%s
							AND purpose='Manufacture'
							AND docstatus=1
					)
			""",
				(self.name,),
			)[0][0]
		)
		if process_loss_qty is not None:
			self.db_set("process_loss_qty", process_loss_qty)

	def update_production_plan_status(self):
		production_plan = frappe.get_doc("Production Plan", self.production_plan)
		produced_qty = 0
		if self.production_plan_item:
			total_qty = frappe.get_all(
				"Work Order",
				fields="sum(produced_qty) as produced_qty",
				filters={
					"docstatus": 1,
					"production_plan": self.production_plan,
					"production_plan_item": self.production_plan_item,
				},
				as_list=1,
			)

			produced_qty = total_qty[0][0] if total_qty else 0

		production_plan.run_method(
			"update_produced_pending_qty", produced_qty, self.production_plan_item
		)

	def after_insert(self):
		self.notify_missing_packaging_uom()

	def notify_rate_anomaly(self, min_rate=10, multiplier=2):
		items = {d.item_code for d in self.get("required_items") or [] if d.item_code}
		if not items:
			return

		averages = dict(
			frappe.db.sql(
				"""
				SELECT woi.item_code, AVG(woi.rate)
				FROM `tabWork Order Item` woi
				JOIN `tabWork Order` wo ON wo.name = woi.parent
				WHERE woi.item_code IN %(items)s
					AND woi.parent != %(name)s
					AND woi.rate > 0
					AND wo.docstatus < 2
				GROUP BY woi.item_code
				""",
				{"items": tuple(items), "name": self.name},
			)
		)

		anomalies = []
		for d in self.required_items:
			avg_rate = flt(averages.get(d.item_code))
			if avg_rate and flt(d.rate) > min_rate and flt(d.rate) > avg_rate * multiplier:
				anomalies.append((d.item_code, flt(d.rate), avg_rate))

		if not anomalies:
			return

		recipients = frappe.local.conf.email_support
		if isinstance(recipients, str):
			try:
				recipients = json.loads(recipients)
			except (ValueError, TypeError):
				recipients = [recipients]
		if isinstance(recipients, str):
			recipients = [recipients]
		if not recipients:
			return

		rows = "".join(
			"<tr><td>{0}</td><td>{1}</td><td>{2}</td></tr>".format(
				get_link_to_form("Item", item_code), frappe.format(rate, "Currency"), frappe.format(avg, "Currency")
			)
			for item_code, rate, avg in anomalies
		)
		message = (
			_("Hi,")
			+ "<br><br>"
			+ _("Work Order {0} has raw material rates far above the average of previous Work Orders.").format(
				get_link_to_form(self.doctype, self.name)
			)
			+ "<br><br><table border='1' cellpadding='4' cellspacing='0'>"
			+ "<tr><th>{0}</th><th>{1}</th><th>{2}</th></tr>".format(_("Item"), _("Rate"), _("Average Rate"))
			+ rows
			+ "</table>"
		)
		frappe.sendmail(
			recipients=recipients,
			subject=_("Rate anomaly in Work Order {0}").format(self.name),
			message=message,
			reference_doctype=self.doctype,
			reference_name=self.name,
			now=False,
		)

	def notify_missing_packaging_uom(self):
		if not self.packet_size or not self.production_item:
			print(10000)
			return

		existing_uoms = frappe.get_all(
			"UOM Conversion Detail",
			filters={
				"parent": self.production_item,
				"parenttype": "Item",
				"uom": self.packet_size,
			},
			limit=1,
		)
		if existing_uoms:
			return

		recipients = frappe.local.conf.email_support
		if isinstance(recipients, str):
			try:
				recipients = json.loads(recipients)
			except (ValueError, TypeError):
				recipients = [recipients]
		if isinstance(recipients, str):
			recipients = [recipients]
		if not recipients:
			print(444444)
			return

		subject = _("New Work Order {0} uses undefined packaging size {1}").format(
			self.name, self.packet_size
		)
		message = (
			_("Hi,")
			+ "<br><br>"
			+ _(
				"A new Work Order {0} was created using packaging size {1}, "
				"but this UOM is not present in the UOM Conversion Detail of Item {2}."
			).format(
				get_link_to_form(self.doctype, self.name),
				frappe.bold(self.packet_size),
				get_link_to_form("Item", self.production_item),
			)
			+ "<br><br>"
			+ _("Please add the packaging UOM to the item's UOM conversion table.")
		)
		frappe.sendmail(
			recipients=recipients,
			subject=subject,
			message=message,
			reference_doctype=self.doctype,
			reference_name=self.name,
			now=False,
		)

	def before_submit(self):
		self.create_serial_no_batch_no()

	def on_submit(self):
		if not self.wip_warehouse and not self.skip_transfer:
			frappe.throw(_("Work-in-Progress Warehouse is required before Submit"))
		if not self.fg_warehouse:
			frappe.throw(_("For Warehouse is required before Submit"))

		if self.production_plan and frappe.db.exists(
			"Production Plan Item Reference", {"parent": self.production_plan}
		):
			self.update_work_order_qty_in_combined_so()
		else:
			self.update_work_order_qty_in_so()

		self.update_reserved_qty_for_production()
		self.update_completed_qty_in_material_request()
		self.update_planned_qty()
		self.update_ordered_qty()
		self.create_job_card()
		self.update_sales_order(state="Start")
		self.notify_rate_anomaly()

	def on_cancel(self):
		self.validate_cancel()
		self.db_set("status", "Cancelled")

		if self.production_plan and frappe.db.exists(
			"Production Plan Item Reference", {"parent": self.production_plan}
		):
			self.update_work_order_qty_in_combined_so()
		else:
			self.update_work_order_qty_in_so()

		self.delete_job_card()
		self.update_completed_qty_in_material_request()
		self.update_planned_qty()
		self.update_ordered_qty()
		self.update_reserved_qty_for_production()
		self.delete_auto_created_batch_and_serial_no()

	def create_serial_no_batch_no(self):
		if not (self.has_serial_no or self.has_batch_no):
			return

		if not cint(
			frappe.db.get_single_value("Manufacturing Settings", "make_serial_no_batch_from_work_order")
		):
			return

		if self.has_batch_no:
			self.create_batch_for_finished_good()

		args = {"item_code": self.production_item, "work_order": self.name}

		if self.has_serial_no:
			self.make_serial_nos(args)

	def create_batch_for_finished_good(self):
		total_qty = self.qty
		if not self.batch_size:
			self.batch_size = total_qty

		batch_auto_creation = frappe.get_cached_value("Item", self.production_item, "create_new_batch")
		if not batch_auto_creation:
			frappe.msgprint(
				_("Batch not created for item {} since it does not have a batch series.").format(
					frappe.bold(self.production_item)
				),
				alert=True,
				indicator="orange",
			)
			return

		while total_qty > 0:
			qty = self.batch_size
			if self.batch_size >= total_qty:
				qty = total_qty

			if total_qty > self.batch_size:
				total_qty -= self.batch_size
			else:
				qty = total_qty
				total_qty = 0

			make_batch(
				frappe._dict(
					{
						"item": self.production_item,
						"qty_to_produce": qty,
						"reference_doctype": self.doctype,
						"reference_name": self.name,
					}
				)
			)

	def delete_auto_created_batch_and_serial_no(self):
		for row in frappe.get_all("Serial No", filters={"work_order": self.name}):
			frappe.delete_doc("Serial No", row.name)
			self.db_set("serial_no", "")

		for row in frappe.get_all("Batch", filters={"reference_name": self.name}):
			frappe.delete_doc("Batch", row.name)

	def make_serial_nos(self, args):
		self.serial_no = clean_serial_no_string(self.serial_no)
		serial_no_series = frappe.get_cached_value("Item", self.production_item, "serial_no_series")
		if serial_no_series:
			self.serial_no = get_auto_serial_nos(serial_no_series, self.qty)

		if self.serial_no:
			args.update({"serial_no": self.serial_no, "actual_qty": self.qty})
			auto_make_serial_nos(args)

		serial_nos_length = len(get_serial_nos(self.serial_no))
		if serial_nos_length != self.qty:
			frappe.throw(
				_("{0} Serial Numbers required for Item {1}. You have provided {2}.").format(
					self.qty, self.production_item, serial_nos_length
				),
				SerialNoQtyError,
			)

	def create_job_card(self):
		manufacturing_settings_doc = frappe.get_doc("Manufacturing Settings")

		enable_capacity_planning = not cint(manufacturing_settings_doc.disable_capacity_planning)
		plan_days = cint(manufacturing_settings_doc.capacity_planning_for_days) or 30

		for index, row in enumerate(self.operations):
			qty = self.qty
			while qty > 0:
				qty = split_qty_based_on_batch_size(self, row, qty)
				if row.job_card_qty > 0:
					self.prepare_data_for_job_card(row, index, plan_days, enable_capacity_planning)

		planned_end_date = self.operations and self.operations[-1].planned_end_time
		if planned_end_date:
			self.db_set("planned_end_date", planned_end_date)

	def prepare_data_for_job_card(self, row, index, plan_days, enable_capacity_planning):
		self.set_operation_start_end_time(index, row)

		original_start_time = row.planned_start_time
		job_card_doc = create_job_card(
			self, row, auto_create=True, enable_capacity_planning=enable_capacity_planning
		)

		if enable_capacity_planning and job_card_doc:
			row.planned_start_time = job_card_doc.time_logs[-1].from_time
			row.planned_end_time = job_card_doc.time_logs[-1].to_time

			if date_diff(row.planned_start_time, original_start_time) > plan_days:
				frappe.message_log.pop()
				frappe.throw(
					_("Unable to find the time slot in the next {0} days for the operation {1}.").format(
						plan_days, row.operation
					),
					CapacityError,
				)

			row.db_update()

	def set_operation_start_end_time(self, idx, row):
		"""Set start and end time for given operation. If first operation, set start as
		`planned_start_date`, else add time diff to end time of earlier operation."""
		if idx == 0:
			# first operation at planned_start date
			row.planned_start_time = self.planned_start_date
		else:
			row.planned_start_time = (
				get_datetime(self.operations[idx - 1].planned_end_time) + get_mins_between_operations()
			)

		row.planned_end_time = get_datetime(row.planned_start_time) + relativedelta(
			minutes=row.time_in_mins
		)

		if row.planned_start_time == row.planned_end_time:
			frappe.throw(_("Capacity Planning Error, planned start time can not be same as end time"))

	def validate_cancel(self):
		if self.status == "Stopped":
			frappe.throw(_("Stopped Work Order cannot be cancelled, Unstop it first to cancel"))

		# Check whether any stock entry exists against this Work Order
		stock_entry = frappe.db.sql(
			"""select name from `tabStock Entry`
			where work_order = %s and docstatus = 1""",
			self.name,
		)
		if stock_entry:
			frappe.throw(
				_("Cannot cancel because submitted Stock Entry {0} exists").format(
					frappe.utils.get_link_to_form("Stock Entry", stock_entry[0][0])
				)
			)

	def update_planned_qty(self):
		update_bin_qty(
			self.production_item,
			self.fg_warehouse,
			{"planned_qty": get_planned_qty(self.production_item, self.fg_warehouse)},
		)

		if self.material_request:
			mr_obj = frappe.get_doc("Material Request", self.material_request)
			mr_obj.update_requested_qty([self.material_request_item])

	def update_ordered_qty(self):
		if (
			self.production_plan
			and self.production_plan_item
			and not self.production_plan_sub_assembly_item
		):
			qty = frappe.get_value("Production Plan Item", self.production_plan_item, "ordered_qty") or 0.0

			if self.docstatus == 1:
				qty += self.qty
			elif self.docstatus == 2:
				qty -= self.qty

			frappe.db.set_value("Production Plan Item", self.production_plan_item, "ordered_qty", qty)

			doc = frappe.get_doc("Production Plan", self.production_plan)
			doc.set_status()
			doc.db_set("status", doc.status)

	def update_work_order_qty_in_so(self):
		if not self.sales_order and not self.sales_order_item:
			return

		total_bundle_qty = 1
		if self.product_bundle_item:
			total_bundle_qty = frappe.db.sql(
				""" select sum(qty) from
				`tabProduct Bundle Item` where parent = %s""",
				(frappe.db.escape(self.product_bundle_item)),
			)[0][0]

			if not total_bundle_qty:
				# product bundle is 0 (product bundle allows 0 qty for items)
				total_bundle_qty = 1

		cond = "product_bundle_item = %s" if self.product_bundle_item else "production_item = %s"

		qty = frappe.db.sql(
			""" select sum(qty) from
			`tabWork Order` where sales_order = %s and docstatus = 1 and {0}
			""".format(
				cond
			),
			(self.sales_order, (self.product_bundle_item or self.production_item)),
			as_list=1,
		)

		work_order_qty = qty[0][0] if qty and qty[0][0] else 0
		frappe.db.set_value(
			"Sales Order Item",
			self.sales_order_item,
			"work_order_qty",
			flt(work_order_qty / total_bundle_qty, 2),
		)

	def update_work_order_qty_in_combined_so(self):
		total_bundle_qty = 1
		if self.product_bundle_item:
			total_bundle_qty = frappe.db.sql(
				""" select sum(qty) from
				`tabProduct Bundle Item` where parent = %s""",
				(frappe.db.escape(self.product_bundle_item)),
			)[0][0]

			if not total_bundle_qty:
				# product bundle is 0 (product bundle allows 0 qty for items)
				total_bundle_qty = 1

		prod_plan = frappe.get_doc("Production Plan", self.production_plan)
		item_reference = frappe.get_value(
			"Production Plan Item", self.production_plan_item, "sales_order_item"
		)

		for plan_reference in prod_plan.prod_plan_references:
			work_order_qty = 0.0
			if plan_reference.item_reference == item_reference:
				if self.docstatus == 1:
					work_order_qty = flt(plan_reference.qty) / total_bundle_qty
				frappe.db.set_value(
					"Sales Order Item", plan_reference.sales_order_item, "work_order_qty", work_order_qty
				)

	def update_completed_qty_in_material_request(self):
		if self.material_request:
			frappe.get_doc("Material Request", self.material_request).update_completed_qty(
				[self.material_request_item]
			)

	def set_work_order_operations(self):
		"""Fetch operations from BOM and set in 'Work Order'"""

		def _get_operations(bom_no, qty=1):
			data = frappe.get_all(
				"BOM Operation",
				filters={"parent": bom_no},
				fields=[
					"operation",
					"description",
					"workstation",
					"idx",
					"workstation_type",
					"base_operation_rate as operation_rate",
					"time_in_mins",
					"parent as bom",
					"batch_size",
					"sequence_id",
					"fixed_time",
				],
				order_by="idx",
			)

			for d in data:
				if not d.fixed_time:
					d.time_in_mins = flt(d.time_in_mins) * flt(qty)
				d.status = "Pending"

			return data

		self.set("operations", [])
		if not self.bom_no or not frappe.get_cached_value("BOM", self.bom_no, "with_operations"):
			return

		operations = []

		if self.use_multi_level_bom:
			bom_tree = frappe.get_doc("BOM", self.bom_no).get_tree_representation()
			bom_traversal = reversed(bom_tree.level_order_traversal())

			for node in bom_traversal:
				if node.is_bom:
					operations.extend(_get_operations(node.name, qty=node.exploded_qty))

		bom_qty = frappe.get_cached_value("BOM", self.bom_no, "quantity")
		operations.extend(_get_operations(self.bom_no, qty=1.0 / bom_qty))

		for correct_index, operation in enumerate(operations, start=1):
			operation.idx = correct_index

		self.set("operations", operations)
		self.calculate_time()

	def calculate_time(self):
		for d in self.get("operations"):
			if not d.fixed_time:
				d.time_in_mins = flt(d.time_in_mins) * (flt(self.qty) / flt(d.batch_size))

		self.calculate_operating_cost()

	def get_holidays(self, workstation):
		holiday_list = frappe.db.get_value("Workstation", workstation, "holiday_list")

		holidays = {}

		if holiday_list not in holidays:
			holiday_list_days = [
				getdate(d[0])
				for d in frappe.get_all(
					"Holiday",
					fields=["holiday_date"],
					filters={"parent": holiday_list},
					order_by="holiday_date",
					limit_page_length=0,
					as_list=1,
				)
			]

			holidays[holiday_list] = holiday_list_days

		return holidays[holiday_list]

	def update_operation_status(self):
		allowance_percentage = flt(
			frappe.db.get_single_value("Manufacturing Settings", "overproduction_percentage_for_work_order")
		)
		max_allowed_qty_for_wo = flt(self.qty) + (allowance_percentage / 100 * flt(self.qty))

		single_complete = frappe.db.get_single_value(
			"Manufacturing Settings", "allow_single_completed_work_order"
		)

		for d in self.get("operations"):
			if single_complete:
				if not d.completed_qty:
					d.status = "Pending"
				else:
					d.status = "Completed"
			else:
				if not d.completed_qty:
					d.status = "Pending"
				elif flt(d.completed_qty) < flt(self.qty):
					d.status = "Work in Progress"
				elif flt(d.completed_qty) == flt(self.qty):
					d.status = "Completed"
				elif flt(d.completed_qty) <= max_allowed_qty_for_wo:
					d.status = "Completed"
				else:
					frappe.throw(_("Completed Qty cannot be greater than 'Qty to Manufacture'"))

	def set_actual_dates(self):
		if self.get("operations"):
			actual_start_dates = [
				d.actual_start_time for d in self.get("operations") if d.actual_start_time
			]
			if actual_start_dates:
				self.actual_start_date = min(actual_start_dates)

			actual_end_dates = [d.actual_end_time for d in self.get("operations") if d.actual_end_time]
			if actual_end_dates:
				self.actual_end_date = max(actual_end_dates)
		else:
			data = frappe.get_all(
				"Stock Entry",
				fields=["timestamp(posting_date, posting_time) as posting_datetime"],
				filters={
					"work_order": self.name,
					"purpose": ("in", ["Material Transfer for Manufacture", "Manufacture"]),
				},
			)

			if data and len(data):
				dates = [d.posting_datetime for d in data]
				self.db_set("actual_start_date", min(dates))

				if self.status == "Completed":
					self.db_set("actual_end_date", max(dates))

		self.set_lead_time()

	def set_lead_time(self):
		if self.actual_start_date and self.actual_end_date:
			self.lead_time = flt(time_diff_in_hours(self.actual_end_date, self.actual_start_date) * 60)

	def delete_job_card(self):
		for d in frappe.get_all("Job Card", ["name"], {"work_order": self.name}):
			frappe.delete_doc("Job Card", d.name)

	def validate_production_item(self):
		if frappe.get_cached_value("Item", self.production_item, "has_variants"):
			frappe.throw(_("Work Order cannot be raised against a Item Template"), ItemHasVariantError)

		if self.production_item:
			validate_end_of_life(self.production_item)

	def validate_qty(self):
		if not self.qty > 0:
			frappe.throw(_("Quantity to Manufacture must be greater than 0."))

		if (
			self.production_plan
			and self.production_plan_item
			and not self.production_plan_sub_assembly_item
		):
			qty_dict = frappe.db.get_value(
				"Production Plan Item", self.production_plan_item, ["planned_qty", "ordered_qty"], as_dict=1
			)

			if not qty_dict:
				return

			allowance_qty = (
				flt(
					frappe.db.get_single_value(
						"Manufacturing Settings", "overproduction_percentage_for_work_order"
					)
				)
				/ 100
				* qty_dict.get("planned_qty", 0)
			)

			max_qty = qty_dict.get("planned_qty", 0) + allowance_qty - qty_dict.get("ordered_qty", 0)

			if not max_qty > 0:
				frappe.throw(
					_("Cannot produce more item for {0}").format(self.production_item), OverProductionError
				)
			elif self.qty > max_qty:
				frappe.throw(
					_("Cannot produce more than {0} items for {1}").format(max_qty, self.production_item),
					OverProductionError,
				)

	def validate_transfer_against(self):
		if not self.docstatus == 1:
			# let user configure operations until they're ready to submit
			return
		if not self.operations:
			self.transfer_material_against = "Work Order"
		if not self.transfer_material_against:
			frappe.throw(
				_("Setting {} is required").format(self.meta.get_label("transfer_material_against")),
				title=_("Missing value"),
			)

	def validate_operation_time(self):
		for d in self.operations:
			if d.calculation_type == "Per Hour" and not d.time_in_mins > 0:
				frappe.throw(_("Operation Time must be greater than 0 for Operation {0}").format(d.operation))

	def update_required_items(self):
		"""
		update bin reserved_qty_for_production
		called from Stock Entry for production, after submit, cancel
		"""
		# calculate consumed qty based on submitted stock entries
		self.update_consumed_qty_for_required_items()

		if self.docstatus == 1:
			# calculate transferred qty based on submitted stock entries
			self.update_transferred_qty_for_required_items()
			self.update_returned_qty()

			# update in bin
			self.update_reserved_qty_for_production()

	def update_reserved_qty_for_production(self, items=None):
		"""update reserved_qty_for_production in bins"""
		for d in self.required_items:
			if d.source_warehouse:
				stock_bin = get_bin(d.item_code, d.source_warehouse)
				stock_bin.update_reserved_qty_for_production()

	@frappe.whitelist()
	def get_items_and_operations_from_bom(self):
		self.set_required_items()
		self.set_work_order_operations()

		return check_if_scrap_warehouse_mandatory(self.bom_no)

	def set_available_qty(self):
		for d in self.get("required_items"):
			if d.source_warehouse:
				d.available_qty_at_source_warehouse = get_latest_stock_qty(d.item_code, d.source_warehouse)

			if self.wip_warehouse:
				d.available_qty_at_wip_warehouse = get_latest_stock_qty(d.item_code, self.wip_warehouse)

	def set_required_items(self, reset_only_qty=False):
		"""set required_items for production to keep track of reserved qty"""
		if not reset_only_qty:
			self.required_items = []

		operation = None
		if self.get("operations") and len(self.operations) == 1:
			operation = self.operations[0].operation



		if self.bom_no and self.qty:
			use_qty = self.gross_weight
			item_dict = get_bom_items_as_dict(
				self.bom_no, self.company, qty=use_qty , fetch_exploded=self.use_multi_level_bom
			)
			bom = frappe.get_doc("BOM", self.bom_no)

			if reset_only_qty:
				for d in self.get("required_items"):
					if item_dict.get(d.item_code):
						d.required_qty = item_dict.get(d.item_code).get("qty")

					if not d.operation:
						d.operation = operation
			else:
				for item in sorted(item_dict.values(), key=lambda d: d["idx"] or float("inf")):
					source_warehouse = self.source_warehouse or item.source_warehouse or item.default_warehouse
					if self.use_rate_from_bom:
						rate = item.rate
					else:
						rate = get_valuation_rate(item.item_code, source_warehouse, "", "") or item.rate

					self.append(
						"required_items",
						{
							"rate": rate,
							"amount": rate * item.qty,
							"operation": item.operation or operation,
							"item_code": item.item_code,
							"item_name": item.item_name,
							"description": item.description,
							"allow_alternative_item": item.allow_alternative_item,
							"required_qty": item.qty,
							"source_warehouse": source_warehouse,
							"include_item_in_manufacturing": item.include_item_in_manufacturing,
						},
					)

					if not self.project:
						self.project = item.get("project")

			# add packaging from sales order
			self.get_packaging_from_order()
			self.set_available_qty()

	def set_packet_size(self):
		
		data = []
		if self.sales_order_no:
			doc_name = self.sales_order_no.replace(" ","").split(",")
			temp = frappe.db.sql("select uom, conversion_factor from `tabSales Order Item` where parent in %(parent)s and item_code = %(item_code)s", 
						{"parent":doc_name, "item_code":self.production_item}, as_dict=1)
			if temp:
				data += temp
		
		if self.request_no:
			doc_name = self.request_no.replace(" ", "").split(",")
			temp = frappe.db.sql(
				"select uom, unit_weight as conversion_factor from `tabRequest Items` where parent in %(parent)s and item_code = %(item_code)s",
				{"parent": doc_name, "item_code": self.production_item},
				as_dict=1,
			)
			if len({row.uom for row in temp}) > 1:
				default_size = frappe.db.get_value(
					"Packaging List Available",
					{"parent": self.production_item, "parentfield": "packaging", "default": 1},
					["packaging", "weight"],
					as_dict=True,
				)
				if default_size:
					temp = [default_size]
			if temp:
				data += temp

		customer = None
		if self.request_no:
			request_name = self.request_no.replace(" ", "").split(",")[0]
			customer = frappe.db.get_value("Request", request_name, "proposed_customer")

		res = None
		if customer and self.packet_size:
			res = frappe.db.get_value(
				"Packaging List Available",
				{
					"parent": self.production_item,
					"parentfield": "packaging",
					"customer": customer,
					"packaging": self.packet_size,
				},
				["packaging", "weight", "package_item", "part_number_group"],
				as_dict=True,
			)

		if not res:
			res = frappe.db.get_value(
				"Packaging List Available",
				{"parent": self.production_item, "parentfield": "packaging", "packaging": self.packet_size},
				["packaging", "weight", "package_item", "part_number_group"],
				as_dict=True,
			)

		if not res:
			res = frappe.db.get_value(
				"Packaging List Available",
				{"parent": self.production_item, "parentfield": "packaging", "default": 1},
				["packaging", "weight", "package_item", "part_number_group"],
				as_dict=True,
			)

		if res:
			self.packet_size = res.packaging
			self.conversion_factor = res.weight
			self.flags.package_item = res.package_item
			self.flags.part_number_group = res.part_number_group
		else:
			self.packet_size = frappe.db.get_value("Item", self.production_item, "stock_uom")
			self.conversion_factor = 1

		if len(data) > 1:
			default_size = frappe.db.get_value(
				"Packaging List Available",
				{"parent": self.production_item, "parentfield": "packaging", "default": 1},
				["packaging", "weight", "package_item", "part_number_group"],
				as_dict=True,
			)
			if default_size:
				self.packet_size = default_size.packaging
				self.conversion_factor = default_size.weight
				self.flags.package_item = default_size.package_item
				self.flags.part_number_group = default_size.part_number_group
		else:
			for d in data:
				if d.uom:
					self.packet_size = d.uom
					self.conversion_factor = d.conversion_factor

	def get_packaging_from_order(self, packaging_item_code=None):
		packaging_item_code = packaging_item_code or self.get("parent_product_item") or self.production_item
		use_png = cint(
			frappe.db.get_single_value("Manufacturing Settings", "enable_part_number_group_packaging")
		)
		if self.request_no:
			self.required_items = [item for item in self.required_items if not item.is_packaging]
			doc_name = self.request_no.replace(" ", "").split(",")
			request_items = frappe.get_all(
				"Request Items",
				filters={"parent": ["in", doc_name], "item_code": self.production_item},
				fields=["parent", "qty", "unit_weight", "uom", "packaging_item", "part_number_group"],
				order_by="idx asc",
			)
			default_packaging = frappe.db.get_value(
				"Packaging List Available",
				{"parent": self.production_item, "parentfield": "packaging", "default": 1},
				["packaging", "package_item", "weight", "part_number_group"],
				as_dict=True,
			)
			packaging_list = frappe.get_all(
				"Packaging List Available",
				filters={"parent": self.production_item, "parentfield": "packaging"},
				fields=["packaging", "package_item", "weight", "customer", "idx", "part_number_group"],
				order_by="idx asc",
			)
			request_customers = {
				d.name: d.proposed_customer
				for d in frappe.get_all(
					"Request", filters={"name": ["in", doc_name]}, fields=["name", "proposed_customer"]
				)
			}
			for item in request_items:
				customer = request_customers.get(item.parent)
				matching = [
					p for p in packaging_list if p.packaging == item.uom and p.customer == customer
				]
				if not matching:
					matching = [
						p
						for p in packaging_list
						if p.packaging == item.uom and not p.customer and not customer
					]
				if not matching:
					matching = [p for p in packaging_list if p.packaging == item.uom and not p.customer]
				matched_row = matching[0] if matching else None
				if not item.packaging_item and matched_row:
					item.packaging_item = matched_row.package_item
				if not item.part_number_group:
					if matched_row:
						item.part_number_group = matched_row.part_number_group
					elif default_packaging:
						item.part_number_group = default_packaging.part_number_group
				if not item.packaging_item and default_packaging:
					item.packaging_item = default_packaging.package_item
				if not item.packaging_item:
					item.packaging_item = frappe.db.get_single_value(
						"Manufacturing Settings", "default_packaging"
					)

			if not use_png:
				for item in request_items:
					item.part_number_group = None

			request_items = [
				item
				for item in request_items
				if item.unit_weight and (item.packaging_item or item.part_number_group)
			]
			stock_qty = sum(flt(item.qty) * flt(item.unit_weight) for item in request_items)
			if stock_qty:
				packaging = {}
				for item in request_items:
					key = (item.part_number_group, item.packaging_item, item.unit_weight, item.uom)
					packaging[key] = packaging.get(key, 0) + flt(item.qty) * flt(item.unit_weight)

				for (part_number_group, pack_item, conversion_factor, packet_size), quantity in packaging.items():
					total_pcs = frappe.utils.ceil(self.qty * quantity / stock_qty / flt(conversion_factor))
					if part_number_group:
						self.append_part_number_group(part_number_group, total_pcs, packet_size)
						continue
					item = frappe.get_doc("Item", pack_item)
					rate = flt(get_valuation_rate(item.item_code, self.source_warehouse, "", "", raise_error_if_no_rate=False))
					self.append(
						"required_items",
						{
							"rate": rate,
							"amount": rate * total_pcs,
							"operation": "Harvesting",
							"item_code": item.item_code,
							"item_name": item.item_name,
							"description": f"{item.description or ''} ({packet_size})",
							"allow_alternative_item": 0,
							"required_qty": total_pcs,
							"source_warehouse": self.source_warehouse,
							"is_packaging": 1,
						}
					)
				return

		# packaging flags are lost when called outside validate (eg. from the form)
		if not self.packet_size or not (self.flags.package_item or self.flags.part_number_group):
			self.set_packet_size()

		total_pcs = self.qty / flt(self.conversion_factor or 1)
		if not total_pcs:
			return

		if use_png and self.flags.part_number_group:
			self.append_part_number_group(self.flags.part_number_group, total_pcs, self.packet_size)
			return

		default_packaging = frappe.db.get_single_value("Manufacturing Settings", "default_packaging")
		pack_item = self.flags.package_item or default_packaging
		if not pack_item or not self.packet_size:
			return

		item = frappe.get_doc("Item", pack_item)
		rate = flt(get_valuation_rate(item.item_code, self.source_warehouse, "", "", raise_error_if_no_rate=False))
		self.append(
			"required_items",
			{
				"rate": rate,
				"amount": rate * total_pcs,
				"operation": "Harvesting",
				"item_code": item.item_code,
				"item_name": item.item_name,
				"description": item.description,
				"allow_alternative_item": 0,
				"required_qty": total_pcs,
				"source_warehouse": self.source_warehouse,
				"is_packaging": 1,
			}
		)

	def append_part_number_group(self, part_number_group, pack_qty, packet_size=None):
		group = frappe.get_cached_doc("Part Number Group", part_number_group)
		if group.disabled:
			return
		for row in group.group_list:
			credit_factor = cint(row.credit_factor) or 1
			required_qty = frappe.utils.ceil(flt(pack_qty) / credit_factor)
			if not required_qty:
				continue
			item = frappe.get_doc("Item", row.item_code)
			rate = flt(get_valuation_rate(item.item_code, self.source_warehouse, "", "", raise_error_if_no_rate=False))
			description = item.description or ""
			if packet_size:
				description = f"{description} ({packet_size})"
			self.append(
				"required_items",
				{
					"rate": rate,
					"amount": rate * required_qty,
					"operation": "Harvesting",
					"item_code": item.item_code,
					"item_name": item.item_name,
					"description": description,
					"allow_alternative_item": 0,
					"required_qty": required_qty,
					"source_warehouse": self.source_warehouse,
					"is_packaging": 1,
				}
			)

	def update_transferred_qty_for_required_items(self):
		ste = frappe.qb.DocType("Stock Entry")
		ste_child = frappe.qb.DocType("Stock Entry Detail")

		query = (
			frappe.qb.from_(ste)
			.inner_join(ste_child)
			.on((ste_child.parent == ste.name))
			.select(
				ste_child.item_code,
				ste_child.original_item,
				fn.Sum(ste_child.qty).as_("qty"),
				ste.operation
			)
			.where(
				(ste.docstatus == 1)
				& (ste.work_order == self.name)
				& (ste.purpose == "Material Transfer for Manufacture")
				& (ste.is_return == 0)
			)
			.groupby(ste_child.item_code, ste.operation)
		)

		data = query.run(as_dict=1) or []
		transferred_items = frappe._dict({(d.original_item or d.item_code, d.operation): d.qty for d in data})

		for row in self.required_items:
			row.db_set(
				"transferred_qty", (transferred_items.get((row.item_code, row.operation)) or 0.0), update_modified=False
			)

	def update_returned_qty(self):
		ste = frappe.qb.DocType("Stock Entry")
		ste_child = frappe.qb.DocType("Stock Entry Detail")

		query = (
			frappe.qb.from_(ste)
			.inner_join(ste_child)
			.on((ste_child.parent == ste.name))
			.select(
				ste_child.item_code,
				ste_child.original_item,
				fn.Sum(ste_child.qty).as_("qty"),
			)
			.where(
				(ste.docstatus == 1)
				& (ste.work_order == self.name)
				& (ste.purpose == "Material Transfer for Manufacture")
				& (ste.is_return == 1)
			)
			.groupby(ste_child.item_code)
		)

		data = query.run(as_dict=1) or []
		returned_dict = frappe._dict({d.original_item or d.item_code: d.qty for d in data})

		for row in self.required_items:
			row.db_set("returned_qty", (returned_dict.get(row.item_code) or 0.0), update_modified=False)

	def update_consumed_qty_for_required_items(self):
		"""
		Update consumed qty from submitted stock entries
		against a work order for each stock item
		"""
		qty_map = {}
		
		for item in self.required_items:
			if not item.item_code in qty_map:
				consumed_qty = frappe.db.sql(
					"""
					SELECT
						SUM(qty)
					FROM
						`tabStock Entry` entry,
						`tabStock Entry Detail` detail
					WHERE
						entry.work_order = %(name)s
							AND (entry.purpose = "Material Consumption for Manufacture"
								OR entry.purpose = "Manufacture")
							AND entry.docstatus = 1
							AND detail.parent = entry.name
							AND detail.s_warehouse IS NOT null
							AND (detail.item_code = %(item)s
								OR detail.original_item = %(item)s)
					""",
					{"name": self.name, "item": item.item_code},
				)[0][0]
				qty_map[item.item_code] = consumed_qty
			else:
				consumed_qty = qty_map[item.item_code]

			update_qty = 0
			if consumed_qty:
				if item.transferred_qty >= consumed_qty:
					update_qty = consumed_qty
					qty_map[item.item_code] = 0
				else:
					update_qty = item.transferred_qty
					qty_map[item.item_code] = consumed_qty - item.transferred_qty

			item.db_set("consumed_qty", flt(update_qty), update_modified=False)

	@frappe.whitelist()
	def make_bom(self):
		data = frappe.db.sql(
			""" select sed.item_code, sed.qty, sed.s_warehouse
			from `tabStock Entry Detail` sed, `tabStock Entry` se
			where se.name = sed.parent and se.purpose = 'Manufacture'
			and (sed.t_warehouse is null or sed.t_warehouse = '') and se.docstatus = 1
			and se.work_order = %s""",
			(self.name),
			as_dict=1,
		)

		bom = frappe.new_doc("BOM")
		bom.item = self.production_item
		bom.conversion_rate = 1

		for d in data:
			bom.append("items", {"item_code": d.item_code, "qty": d.qty, "source_warehouse": d.s_warehouse})

		if self.operations:
			bom.set("operations", self.operations)
			bom.with_operations = 1

		bom.set_bom_material_details()
		return bom

	def update_batch_produced_qty(self, stock_entry_doc):
		if not cint(
			frappe.db.get_single_value("Manufacturing Settings", "make_serial_no_batch_from_work_order")
		):
			return

		for row in stock_entry_doc.items:
			if row.batch_no and (row.is_finished_item or row.is_scrap_item):
				qty = frappe.get_all(
					"Stock Entry Detail",
					filters={"batch_no": row.batch_no, "docstatus": 1},
					or_filters={"is_finished_item": 1, "is_scrap_item": 1},
					fields=["sum(qty)"],
					as_list=1,
				)[0][0]

				frappe.db.set_value("Batch", row.batch_no, "produced_qty", flt(qty))

	def set_is_salad_item(self):
		req_list = []
		so_list = []
		if self.request_no:
			req_list = self.request_no.split(", ")
		if self.sales_order_no:
			so_list = self.sales_order_no.split(", ")

		def valid_order(doctype, req_name):
			temp = frappe.db.sql("""
				SELECT 
					parent
				FROM
					`tabBOM Item`
				WHERE
					parenttype = %s
						AND parent = %s
						AND docstatus = 1
						""", (doctype, req_name), as_dict=1 )
			
			return temp
		
		for req in req_list:
			if valid_order("Request", req):
				self.is_salad_item = 1

		for req in so_list:
			if valid_order("Sales Order", req):
				self.is_salad_item = 1


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_bom_operations(doctype, txt, searchfield, start, page_len, filters):
	if txt:
		filters["operation"] = ("like", "%%%s%%" % txt)

	return frappe.get_all("BOM Operation", filters=filters, fields=["operation"], as_list=1)


@frappe.whitelist()
def fix_required_item_rates(work_order):
	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("write")
	if doc.docstatus == 2:
		frappe.throw(_("Cannot fix rates of a cancelled Work Order"))

	posting_date = getdate(doc.creation)
	changed = []
	for d in doc.get("required_items"):
		if flt(d.transferred_qty) > 0:
			continue

		warehouse = d.source_warehouse or doc.source_warehouse
		rate = get_valuation_rate_as_of(d.item_code, warehouse, posting_date)
		if rate is None or flt(rate) == flt(d.rate):
			continue

		amount = flt(rate) * flt(d.required_qty)
		frappe.db.set_value(
			"Work Order Item", d.name, {"rate": rate, "amount": amount}, update_modified=False
		)
		changed.append({"item_code": d.item_code, "old_rate": d.rate, "new_rate": rate})

	return changed


def get_valuation_rate_as_of(item_code, warehouse, posting_date):
	if warehouse:
		rate = frappe.db.sql(
			"""
			SELECT valuation_rate FROM `tabStock Ledger Entry`
			WHERE item_code = %(item_code)s AND warehouse = %(warehouse)s
				AND posting_date <= %(posting_date)s AND is_cancelled = 0 AND valuation_rate >= 0
			ORDER BY posting_date DESC, posting_time DESC, creation DESC LIMIT 1
			""",
			{"item_code": item_code, "warehouse": warehouse, "posting_date": posting_date},
		)
		if rate:
			return flt(rate[0][0])

	rate = frappe.db.sql(
		"""
		SELECT valuation_rate FROM `tabStock Ledger Entry`
		WHERE item_code = %(item_code)s AND posting_date <= %(posting_date)s
			AND is_cancelled = 0 AND valuation_rate > 0
		ORDER BY posting_date DESC, posting_time DESC, creation DESC LIMIT 1
		""",
		{"item_code": item_code, "posting_date": posting_date},
	)
	if rate:
		return flt(rate[0][0])

	return flt(
		frappe.db.get_value("Item", item_code, "valuation_rate")
		or frappe.db.get_value("Item", item_code, "standard_rate")
	) or None


@frappe.whitelist()
def get_item_details(item, project=None, skip_bom_info=False):
	res = frappe.db.sql(
		"""
		select stock_uom, description, item_name, allow_alternative_item,
			include_item_in_manufacturing
		from `tabItem`
		where disabled=0
			and (end_of_life is null or end_of_life='0000-00-00' or end_of_life > %s)
			and name=%s
	""",
		(nowdate(), item),
		as_dict=1,
	)

	if not res:
		return {}

	res = res[0]
	if skip_bom_info:
		return res

	filters = {"item": item, "is_default": 1, "docstatus": 1}

	if project:
		filters = {"item": item, "project": project}

	res["bom_no"] = frappe.db.get_value("BOM", filters=filters)

	if not res["bom_no"]:
		variant_of = frappe.db.get_value("Item", item, "variant_of")

		if variant_of:
			res["bom_no"] = frappe.db.get_value("BOM", filters={"item": variant_of, "is_default": 1})

	if not res["bom_no"]:
		if project:
			res = get_item_details(item)
			frappe.msgprint(
				_("Default BOM not found for Item {0} and Project {1}").format(item, project), alert=1
			)
		else:
			frappe.throw(_("Default BOM for {0} not found").format(item))

	bom_data = frappe.db.get_value(
		"BOM",
		res["bom_no"],
		["project", "allow_alternative_item", "transfer_material_against", "item_name"],
		as_dict=1,
	)

	res["project"] = project or bom_data.pop("project")
	res.update(bom_data)
	res.update(check_if_scrap_warehouse_mandatory(res["bom_no"]))

	return res


@frappe.whitelist()
def make_work_order(bom_no, item, qty=0, gross_weight=0, project=None, variant_items=None, args={}):
	if not frappe.has_permission("Work Order", "write"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	item_details = get_item_details(item, project)

	wo_doc = frappe.new_doc("Work Order")
	wo_doc.gross_weight = flt(gross_weight or qty)
	wo_doc.production_item = item
	wo_doc.update(args)
	wo_doc.update(item_details)
	wo_doc.bom_no = bom_no

	if flt(qty) > 0:
		wo_doc.qty = flt(qty)
		wo_doc.get_items_and_operations_from_bom()

	if variant_items:
		add_variant_item(variant_items, wo_doc, bom_no, "required_items")

	return wo_doc


def add_variant_item(variant_items, wo_doc, bom_no, table_name="items"):
	if isinstance(variant_items, str):
		variant_items = json.loads(variant_items)

	for item in variant_items:
		args = frappe._dict(
			{
				"item_code": item.get("variant_item_code"),
				"required_qty": item.get("qty"),
				"qty": item.get("qty"),  # for bom
				"source_warehouse": item.get("source_warehouse"),
				"operation": item.get("operation"),
			}
		)

		bom_doc = frappe.get_cached_doc("BOM", bom_no)
		item_data = get_item_details(args.item_code, skip_bom_info=True)
		args.update(item_data)

		args["rate"] = get_bom_item_rate(
			{
				"company": wo_doc.company,
				"item_code": args.get("item_code"),
				"qty": args.get("required_qty"),
				"uom": args.get("stock_uom"),
				"stock_uom": args.get("stock_uom"),
				"conversion_factor": 1,
			},
			bom_doc,
		)

		if not args.source_warehouse:
			args["source_warehouse"] = get_item_defaults(
				item.get("variant_item_code"), wo_doc.company
			).default_warehouse

		args["amount"] = flt(args.get("required_qty")) * flt(args.get("rate"))
		args["uom"] = item_data.stock_uom
		wo_doc.append(table_name, args)


@frappe.whitelist()
def check_if_scrap_warehouse_mandatory(bom_no):
	res = {"set_scrap_wh_mandatory": False}
	if bom_no:
		bom = frappe.get_doc("BOM", bom_no)

		if len(bom.scrap_items) > 0:
			res["set_scrap_wh_mandatory"] = True

	return res


@frappe.whitelist()
def set_work_order_ops(name):
	po = frappe.get_doc("Work Order", name)
	po.set_work_order_operations()
	po.save()


@frappe.whitelist()
def make_stock_entry(work_order_id, purpose, qty=None, return_doc=False):
	work_order = frappe.get_doc("Work Order", work_order_id)
	if not frappe.db.get_value("Warehouse", work_order.wip_warehouse, "is_group"):
		wip_warehouse = work_order.wip_warehouse
	else:
		wip_warehouse = None

	stock_entry = frappe.new_doc("Stock Entry")
	stock_entry.purpose = purpose
	stock_entry.work_order = work_order_id
	stock_entry.company = work_order.company
	stock_entry.from_bom = 1
	stock_entry.bom_no = work_order.bom_no
	stock_entry.use_multi_level_bom = work_order.use_multi_level_bom
	# accept 0 qty as well
	stock_entry.fg_completed_qty = (
		qty if qty is not None else (flt(work_order.qty) - flt(work_order.produced_qty))
	)

	if work_order.bom_no:
		stock_entry.inspection_required = frappe.db.get_value(
			"BOM", work_order.bom_no, "inspection_required"
		)

	if purpose == "Material Transfer for Manufacture":
		stock_entry.to_warehouse = wip_warehouse
		stock_entry.project = work_order.project
	else:
		stock_entry.from_warehouse = wip_warehouse
		stock_entry.to_warehouse = work_order.fg_warehouse
		stock_entry.project = work_order.project

	stock_entry.set_stock_entry_type()
	stock_entry.get_items()
	stock_entry.set_serial_no_batch_for_finished_good()
	if return_doc:
		return stock_entry
	return stock_entry.as_dict()


@frappe.whitelist()
def get_default_warehouse():
	doc = frappe.get_cached_doc("Manufacturing Settings")

	return {
		"source_warehouse": doc.default_source_warehouse,
		"wip_warehouse": doc.default_wip_warehouse,
		"fg_warehouse": doc.default_fg_warehouse,
		"scrap_warehouse": doc.default_scrap_warehouse,
	}


@frappe.whitelist()
def stop_unstop(work_order, status):
	"""Called from client side on Stop/Unstop event"""

	if not frappe.has_permission("Work Order", "write"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	pro_order = frappe.get_doc("Work Order", work_order)

	if pro_order.status == "Closed":
		frappe.throw(_("Closed Work Order can not be stopped or Re-opened"))

	pro_order.update_status(status)
	pro_order.update_planned_qty()
	frappe.msgprint(_("Work Order has been {0}").format(status))
	pro_order.notify_update()

	return pro_order.status


@frappe.whitelist()
def query_sales_order(production_item):
	out = frappe.db.sql_list(
		"""
		select distinct so.name from `tabSales Order` so, `tabSales Order Item` so_item
		where so_item.parent=so.name and so_item.item_code=%s and so.docstatus=1
	union
		select distinct so.name from `tabSales Order` so, `tabPacked Item` pi_item
		where pi_item.parent=so.name and pi_item.item_code=%s and so.docstatus=1
	""",
		(production_item, production_item),
	)

	return out


@frappe.whitelist()
def make_job_card(work_order, operations):
	if isinstance(operations, str):
		operations = json.loads(operations)

	work_order = frappe.get_doc("Work Order", work_order)
	for row in operations:
		row = frappe._dict(row)
		validate_operation_data(row)
		qty = row.get("qty")
		while qty > 0:
			qty = split_qty_based_on_batch_size(work_order, row, qty)
			if row.job_card_qty > 0:
				create_job_card(work_order, row, auto_create=True)


@frappe.whitelist()
def close_work_order(work_order, status):
	if not frappe.has_permission("Work Order", "write"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	work_order = frappe.get_doc("Work Order", work_order)
	if work_order.get("operations"):
		job_cards = frappe.get_list(
			"Job Card", filters={"work_order": work_order.name, "status": "Work In Progress"}, pluck="name"
		)

		if job_cards:
			job_cards = ", ".join(job_cards)
			frappe.throw(
				_("Can not close Work Order. Since {0} Job Cards are in Work In Progress state.").format(
					job_cards
				)
			)

	work_order.update_status(status)
	work_order.update_planned_qty()
	frappe.msgprint(_("Work Order has been {0}").format(status))
	work_order.notify_update()
	return work_order.status


def split_qty_based_on_batch_size(wo_doc, row, qty):
	if not cint(
		frappe.db.get_value("Operation", row.operation, "create_job_card_based_on_batch_size")
	):
		row.batch_size = row.get("qty") or wo_doc.qty

	row.job_card_qty = row.batch_size
	if row.batch_size and qty >= row.batch_size:
		qty -= row.batch_size
	elif qty > 0:
		row.job_card_qty = qty
		qty = 0

	get_serial_nos_for_job_card(row, wo_doc)

	return qty


def get_serial_nos_for_job_card(row, wo_doc):
	if not wo_doc.serial_no:
		return

	serial_nos = get_serial_nos(wo_doc.serial_no)
	used_serial_nos = []
	for d in frappe.get_all(
		"Job Card",
		fields=["serial_no"],
		filters={"docstatus": ("<", 2), "work_order": wo_doc.name, "operation_id": row.name},
	):
		used_serial_nos.extend(get_serial_nos(d.serial_no))

	serial_nos = sorted(list(set(serial_nos) - set(used_serial_nos)))
	row.serial_no = "\n".join(serial_nos[0 : cint(row.job_card_qty)])


def validate_operation_data(row):
	if row.get("qty") <= 0:
		frappe.throw(
			_("Quantity to Manufacture can not be zero for the operation {0}").format(
				frappe.bold(row.get("operation"))
			)
		)

	if row.get("qty") > row.get("pending_qty"):
		frappe.throw(
			_("For operation {0}: Quantity ({1}) can not be greter than pending quantity({2})").format(
				frappe.bold(row.get("operation")),
				frappe.bold(row.get("qty")),
				frappe.bold(row.get("pending_qty")),
			)
		)


def create_job_card(work_order, row, enable_capacity_planning=False, auto_create=False):
	doc = frappe.new_doc("Job Card")
	doc.update(
		{
			"work_order": work_order.name,
			"workstation_type": row.get("workstation_type"),
			"operation": row.get("operation"),
			"workstation": row.get("workstation"),
			"posting_date": nowdate(),
			"for_quantity": row.job_card_qty or work_order.get("qty", 0),
			"operation_id": row.get("name"),
			"bom_no": work_order.bom_no,
			"project": work_order.project,
			"company": work_order.company,
			"sequence_id": row.get("sequence_id"),
			"wip_warehouse": work_order.wip_warehouse,
			"operation_rate": row.get("operation_rate"),
			"serial_no": row.get("serial_no"),
		}
	)

	if work_order.transfer_material_against == "Job Card" and not work_order.skip_transfer:
		doc.get_required_items()

	if auto_create:
		doc.flags.ignore_mandatory = True
		if enable_capacity_planning:
			doc.schedule_time_logs(row)

		doc.insert()
		frappe.msgprint(
			_("Job card {0} created").format(get_link_to_form("Job Card", doc.name)), alert=True
		)

	if enable_capacity_planning:
		# automatically added scheduling rows shouldn't change status to WIP
		doc.db_set("status", "Open")

	return doc


def get_work_order_operation_data(work_order, operation, workstation):
	for d in work_order.operations:
		if d.operation == operation and d.workstation == workstation:
			return d


@frappe.whitelist()
def create_pick_list(source_name, target_doc=None, for_qty=None):
	for_qty = for_qty or json.loads(target_doc).get("for_qty")
	max_finished_goods_qty = frappe.db.get_value("Work Order", source_name, "qty")

	def update_item_quantity(source, target, source_parent):
		pending_to_issue = flt(source.required_qty) - flt(source.transferred_qty)
		desire_to_transfer = flt(source.required_qty) / max_finished_goods_qty * flt(for_qty)

		qty = 0
		if desire_to_transfer <= pending_to_issue:
			qty = desire_to_transfer
		elif pending_to_issue > 0:
			qty = pending_to_issue

		if qty:
			target.qty = qty
			target.stock_qty = qty
			target.uom = frappe.get_value("Item", source.item_code, "stock_uom")
			target.stock_uom = target.uom
			target.conversion_factor = 1
		else:
			target.delete()

	doc = get_mapped_doc(
		"Work Order",
		source_name,
		{
			"Work Order": {"doctype": "Pick List", "validation": {"docstatus": ["=", 1]}},
			"Work Order Item": {
				"doctype": "Pick List Item",
				"postprocess": update_item_quantity,
				"condition": lambda doc: abs(doc.transferred_qty) < abs(doc.required_qty),
			},
		},
		target_doc,
	)

	doc.for_qty = for_qty

	doc.set_item_locations()

	return doc


def get_reserved_qty_for_production(item_code: str, warehouse: str) -> float:
	"""Get total reserved quantity for any item in specified warehouse"""
	wo = frappe.qb.DocType("Work Order")
	wo_item = frappe.qb.DocType("Work Order Item")

	return (
		frappe.qb.from_(wo)
		.from_(wo_item)
		.select(
			Sum(
				Case()
				.when(wo.skip_transfer == 0, wo_item.required_qty - wo_item.transferred_qty)
				.else_(wo_item.required_qty - wo_item.consumed_qty)
			)
		)
		.where(
			(wo_item.item_code == item_code)
			& (wo_item.parent == wo.name)
			& (wo.docstatus == 1)
			& (wo_item.source_warehouse == warehouse)
			& (wo.status.notin(["Stopped", "Completed", "Closed"]))
			& (
				(wo_item.required_qty > wo_item.transferred_qty)
				| (wo_item.required_qty > wo_item.consumed_qty)
			)
		)
	).run()[0][0] or 0.0


@frappe.whitelist()
def make_stock_return_entry(work_order, percentage=100):
	from erpnext.stock.doctype.stock_entry.stock_entry import get_available_materials

	non_consumed_items = get_available_materials(work_order, percentage)
	if not non_consumed_items:
		return

	wo_doc = frappe.get_cached_doc("Work Order", work_order)

	stock_entry = frappe.new_doc("Stock Entry")
	stock_entry.from_bom = 1
	stock_entry.is_return = 1
	stock_entry.work_order = work_order
	stock_entry.purpose = "Material Transfer for Manufacture"
	stock_entry.bom_no = wo_doc.bom_no
	stock_entry.add_transfered_raw_materials_in_items()
	stock_entry.set_stock_entry_type()

	return stock_entry

@frappe.whitelist()
def make_scrap_materials(work_order, percentage=100):
	from erpnext.controllers.foms import get_wip_warehouse
	from erpnext.stock.doctype.stock_entry.stock_entry import get_available_materials
	
	wip_warehouse = get_wip_warehouse()
	if wip_warehouse:
		wip_warehouse = wip_warehouse[0]
	else:
		wip_warehouse=""

	non_consumed_items = get_available_materials(work_order, percentage)
	if not non_consumed_items:
		return

	wo_doc = frappe.get_cached_doc("Work Order", work_order)

	stock_entry = frappe.new_doc("Stock Entry")
	stock_entry.from_bom = 1
	stock_entry.fg_completed_qty = wo_doc.qty * flt(percentage)/100
	stock_entry.is_return = 1
	stock_entry.work_order = work_order
	stock_entry.purpose = "Material Transfer for Manufacture"
	stock_entry.bom_no = wo_doc.bom_no
	stock_entry.add_transfered_raw_materials_in_items(percentage=percentage)

	stock_entry.stock_entry_type_view = "Waste Materials"
	stock_entry.purpose = "Material Issue"
	stock_entry.operation = get_current_operation(work_order)
	stock_entry.set_stock_entry_type()
	stock_entry.request_no = "Scrap Item from Stoped Work Order"
	expense_account = get_company_default(stock_entry.company, "production_attrition_expense_account")

	for row in stock_entry.items:
		# # get rate
		# rate_map = stock_entry.get_previous_rate()
		# for row in stock_entry.get("items"):
		# 	if row.s_warehouse:
		# 		row.basic_rate = flt(rate_map.get(row.batch_no), 8)
		# 		row.rate_map = row.basic_rate
		# 		row.valuation_rate = row.basic_rate
		# 		row.set_basic_rate_manually = 1

		row.is_scrap_item = 1
		row.conversion_factor = 1
		row.expense_account = expense_account
		must_be_whole_number = frappe.get_value("UOM", row.stock_uom, "must_be_whole_number")
		if must_be_whole_number:
			row.qty = round(row.qty)

	stock_entry.remarks = f"Waste materials from Work Order {work_order}"
	stock_entry.set_missing_values()

	return stock_entry

def get_current_operation(work_order):
	temp = frappe.db.sql("""
		SELECT 
			operation
		FROM
			`tabStock Entry`
		WHERE
			purpose = 'Material Transfer for Manufacture'
				AND docstatus = 1
				AND work_order = %s
		ORDER BY creation desc
	""", work_order)
	return temp[0][0]

@frappe.whitelist()
def get_foms_task_status(work_order, item_code, foms_work_order):
	"""Return status of each FOMS operation (Seeding, Transplanting, Harvesting)
	for the lot associated with the given work order."""
	from erpnext.controllers.foms import OPERATION_MAP_NAME, get_operation_no
	from erpnext.foms.doctype.foms_integration_settings.foms_integration_settings import FomsAPI

	api = FomsAPI()
	prodict_id = frappe.get_value("Item", item_code, "foms_product_id")
	farm_id = frappe.db.get_single_value("FOMS Integration Settings", "farm_id")
	foms_data = api.get_opeartion_tasks(prodict_id, foms_work_order, farm_id) 
	tasks = []
			
	for op_no, op_name in OPERATION_MAP_NAME.items():
		task = frappe._dict(
			operation_no=op_no,
			operation=op_name,
			completed=0,
			pending=0,
			inprogress=0,
			foms_status=0,
			erp_status=0,
		)

		if foms_data:
			for dt in foms_data.get("operationProcessList"):
				foms_op_no = get_operation_no(dt.get("productGrowthProcessName"))
				if foms_op_no == op_no:
					complete_list = []
					for x in dt.get("operationTaskList"):
						status = x.get("operationTaskStatus")
						if status == "Complete":
							complete_list.append(1)
					if complete_list:
						per_complete = cint(sum(complete_list)/len(complete_list)*100)
					else:
						per_complete = 0

					if per_complete == 100:
						task.foms_status = 1
		
		se_name = frappe.db.get_value("Stock Entry", {"work_order":work_order, "docstatus":1, "operation":op_name}, "name")
		if se_name:
			task.erp_status = 1

		if task.foms_status == 1 and task.erp_status == 1:
			task.completed = 1
		elif task.foms_status == 1 and task.erp_status == 0:
			task.pending = 1
		else:
			task.inprogress = 1

		tasks.append(task)

	return tasks