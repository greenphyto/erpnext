# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt


import json
from math import ceil

import frappe
from frappe import _
from frappe.core.doctype.role.role import get_info_based_on_role
from frappe.utils import add_days, cint, flt, getdate, nowdate, validate_email_address
from frappe.utils.user import get_system_managers

import erpnext
from erpnext.gp_erp.controllers.setup.company import switch_to_company_admin


def reorder_item():
	"""Reorder item if stock reaches reorder level"""
	# if initial setup not completed, return
	if not (frappe.db.a_row_exists("Company") and frappe.db.a_row_exists("Fiscal Year")):
		return

	if cint(frappe.db.get_value("Stock Settings", None, "auto_indent")):
		return _reorder_item()


def _reorder_item():
	material_requests = {"Purchase": {}, "Transfer": {}, "Material Issue": {}, "Manufacture": {}}
	warehouse_company = frappe._dict(
		frappe.db.sql(
			"""select name, company from `tabWarehouse`
		where disabled=0"""
		)
	)
	default_company = (
		erpnext.get_default_company() or frappe.db.sql("""select name from tabCompany limit 1""")[0][0]
	)

	items_to_consider = get_items_for_reorder()

	if not items_to_consider:
		return

	item_warehouse_projected_qty = get_item_warehouse_projected_qty(items_to_consider)

	def add_to_material_request(**kwargs):
		if isinstance(kwargs, dict):
			kwargs = frappe._dict(kwargs)

		if kwargs.warehouse not in warehouse_company:
			# a disabled warehouse
			return

		reorder_level = flt(kwargs.reorder_level)
		reorder_qty = flt(kwargs.reorder_qty)

		# projected_qty will be 0 if Bin does not exist
		if kwargs.warehouse_group:
			projected_qty = flt(
				item_warehouse_projected_qty.get(kwargs.item_code, {}).get(kwargs.warehouse_group)
			)
		else:
			projected_qty = flt(item_warehouse_projected_qty.get(kwargs.item_code, {}).get(kwargs.warehouse))

		if (reorder_level or reorder_qty) and projected_qty < reorder_level:
			deficiency = reorder_level - projected_qty
			if deficiency > reorder_qty:
				reorder_qty = deficiency

			company = warehouse_company.get(kwargs.warehouse) or default_company

			material_requests[kwargs.material_request_type].setdefault(company, {}).setdefault(kwargs.pic, []).append(
				{
					"safety_stock": reorder_level,
					"item_code": kwargs.item_code,
					"warehouse": kwargs.warehouse,
					"reorder_qty": reorder_qty,
					"item_details": kwargs.item_details,
				}
			)

	for item_code, reorder_levels in items_to_consider.items():
		for d in reorder_levels:
			if d.has_variants:
				continue

			add_to_material_request(
				item_code=item_code,
				warehouse=d.warehouse,
				reorder_level=d.warehouse_reorder_level,
				reorder_qty=d.warehouse_reorder_qty,
				material_request_type=d.material_request_type,
				warehouse_group=d.warehouse_group,
				pic=d.pic,
				item_details=frappe._dict(
					{
						"item_code": item_code,
						"name": item_code,
						"item_name": d.item_name,
						"item_group": d.item_group,
						"brand": d.brand,
						"description": d.description,
						"stock_uom": d.stock_uom,
						"purchase_uom": d.purchase_uom,
						"lead_time_days": d.lead_time_days,
					}
				),
			)

	if material_requests:
		return create_material_request(material_requests)


def get_items_for_reorder() -> dict[str, list]:
	reorder_table = frappe.qb.DocType("Item Reorder")
	item_table = frappe.qb.DocType("Item")

	query = (
		frappe.qb.from_(reorder_table)
		.inner_join(item_table)
		.on(reorder_table.parent == item_table.name)
		.select(
			reorder_table.warehouse,
			reorder_table.warehouse_group,
			reorder_table.material_request_type,
			reorder_table.warehouse_reorder_level,
			reorder_table.warehouse_reorder_qty,
			reorder_table.pic,
			item_table.name,
			item_table.stock_uom,
			item_table.purchase_uom,
			item_table.description,
			item_table.item_name,
			item_table.item_group,
			item_table.brand,
			item_table.variant_of,
			item_table.has_variants,
			item_table.lead_time_days,
		)
		.where(
			(item_table.disabled == 0)
			& (item_table.is_stock_item == 1)
			& (
				(item_table.end_of_life.isnull())
				| (item_table.end_of_life > nowdate())
				| (item_table.end_of_life == "0000-00-00")
			)
		)
	)

	data = query.run(as_dict=True)
	itemwise_reorder = frappe._dict({})
	for d in data:
		itemwise_reorder.setdefault(d.name, []).append(d)

	itemwise_reorder = get_reorder_levels_for_variants(itemwise_reorder)

	return itemwise_reorder


def get_reorder_levels_for_variants(itemwise_reorder):
	item_table = frappe.qb.DocType("Item")

	query = (
		frappe.qb.from_(item_table)
		.select(
			item_table.name,
			item_table.variant_of,
		)
		.where(
			(item_table.disabled == 0)
			& (item_table.is_stock_item == 1)
			& (
				(item_table.end_of_life.isnull())
				| (item_table.end_of_life > nowdate())
				| (item_table.end_of_life == "0000-00-00")
			)
			& (item_table.variant_of.notnull())
		)
	)

	variants_item = query.run(as_dict=True)
	for row in variants_item:
		if not itemwise_reorder.get(row.name) and itemwise_reorder.get(row.variant_of):
			itemwise_reorder.setdefault(row.name, []).extend(itemwise_reorder.get(row.variant_of, []))

	return itemwise_reorder


def get_item_warehouse_projected_qty(items_to_consider):
	item_warehouse_projected_qty = {}
	items_to_consider = list(items_to_consider.keys())

	for item_code, warehouse, projected_qty in frappe.db.sql(
		"""select item_code, warehouse, projected_qty
		from tabBin where item_code in ({})
			and (warehouse != '' and warehouse is not null)""".format(
			", ".join(["%s"] * len(items_to_consider))
		),
		items_to_consider,
	):
		if item_code not in item_warehouse_projected_qty:
			item_warehouse_projected_qty.setdefault(item_code, {})

		if warehouse not in item_warehouse_projected_qty.get(item_code):
			item_warehouse_projected_qty[item_code][warehouse] = flt(projected_qty)

		warehouse_doc = frappe.get_doc("Warehouse", warehouse)

		while warehouse_doc.parent_warehouse:
			if not item_warehouse_projected_qty.get(item_code, {}).get(warehouse_doc.parent_warehouse):
				item_warehouse_projected_qty.setdefault(item_code, {})[warehouse_doc.parent_warehouse] = flt(
					projected_qty
				)
			else:
				item_warehouse_projected_qty[item_code][warehouse_doc.parent_warehouse] += flt(projected_qty)
			warehouse_doc = frappe.get_doc("Warehouse", warehouse_doc.parent_warehouse)

	return item_warehouse_projected_qty


def create_material_request(material_requests):
	"""Keep one draft Material Request per PIC for items below their reorder level (v14)"""
	mr_list = []
	exceptions_list = []
	failed_pics = set()

	def _log_exception(mr, pic, items):
		# v15 keeps messages as dicts, not JSON strings; a crash leaves no message at all
		messages = [
			(json.loads(m) if isinstance(m, str) else m).get("message") for m in frappe.local.message_log
		] or [frappe.utils.escape_html(frappe.get_traceback().strip().splitlines()[-1])]
		frappe.local.message_log = []

		item_codes = ", ".join(d["item_code"] for d in items)
		exceptions_list.extend(f"{item_codes}: {message}" for message in messages)
		if pic:
			failed_pics.add(pic)

		if mr:
			mr.log_error("Unable to create material request")

	for request_type in material_requests:
		mr_type = "Material Transfer" if request_type == "Transfer" else request_type
		for company in material_requests[request_type]:
			switch_to_company_admin(company)
			requested = get_requested_reorder_items(company, mr_type)

			for pic, items in material_requests[request_type][company].items():
				mr = None
				try:
					# only what is not waiting in an unsubmitted request yet
					items = [frappe._dict(d) for d in items if (d["item_code"], d["warehouse"]) not in requested]
					if not items:
						continue

					mr = get_draft_reorder_request(company, mr_type, pic)
					for d in items:
						item = d.item_details
						uom = item.stock_uom
						conversion_factor = 1.0

						if request_type == "Purchase":
							uom = item.purchase_uom or item.stock_uom
							if uom != item.stock_uom:
								conversion_factor = (
									frappe.db.get_value(
										"UOM Conversion Detail",
										{"parent": item.name, "uom": uom},
										"conversion_factor",
									)
									or 1.0
								)

						must_be_whole_number = frappe.db.get_value("UOM", uom, "must_be_whole_number", cache=True)
						qty = d.reorder_qty / conversion_factor
						if must_be_whole_number:
							qty = ceil(qty)

						row = mr.append(
							"items",
							{
								"item_code": d.item_code,
								"schedule_date": getdate(add_days(nowdate(), cint(item.lead_time_days))),
								"qty": qty,
								"conversion_factor": conversion_factor,
								"uom": uom,
								"stock_uom": item.stock_uom,
								"warehouse": d.warehouse,
								"item_name": item.item_name,
								"description": item.description,
								"item_group": item.item_group,
								"brand": item.brand,
								"safety_stock": d.safety_stock,
								"from_reorder_level": 1,
								"notif": 1,
							},
						)
						row.flags.is_new_reorder_row = True

					mr.flags.ignore_mandatory = True
					mr.save()
					mr_list.append(mr)

				except Exception:
					_log_exception(mr, pic, items)

	if mr_list:
		if getattr(frappe.local, "reorder_email_notify", None) is None:
			frappe.local.reorder_email_notify = cint(
				frappe.db.get_value("Stock Settings", None, "reorder_email_notify")
			)

		if frappe.local.reorder_email_notify:
			send_email_notification(mr_list)

	if exceptions_list:
		notify_errors(exceptions_list, failed_pics)

	return mr_list


def get_requested_reorder_items(company, material_request_type):
	mr = frappe.qb.DocType("Material Request")
	item = frappe.qb.DocType("Material Request Item")
	return set(
		frappe.qb.from_(mr)
		.join(item).on(item.parent == mr.name)
		.select(item.item_code, item.warehouse)
		.where(
			(mr.docstatus == 0)
			& (mr.from_reorder_level == 1)
			& (mr.company == company)
			& (mr.material_request_type == material_request_type)
		)
		.run()
	)


def get_draft_reorder_request(company, material_request_type, pic):
	filters = {
		"from_reorder_level": 1,
		"docstatus": 0,
		"company": company,
		"material_request_type": material_request_type,
		"pic": pic or ["is", "not set"],
	}
	if frappe.db.has_column("Material Request", "workflow_state"):
		# a request already sent for approval is left alone
		filters["workflow_state"] = ["in", ["Draft", ""]]

	name = frappe.db.get_value("Material Request", filters, "name", order_by="creation desc")
	if name:
		return frappe.get_doc("Material Request", name)

	mr = frappe.new_doc("Material Request")
	mr.update(
		{
			"company": company,
			"transaction_date": nowdate(),
			"material_request_type": material_request_type,
			"from_reorder_level": 1,
			"pic": pic,
		}
	)
	return mr


def send_email_notification(mr_list):
	"""Mail each request to its PIC with the Purchase Managers in copy, newly requested rows only"""
	notification = frappe.get_doc("Notification", "Auto-Generated Material Request")
	if not notification.enabled:
		return

	manager_emails = {
		email
		for email in get_info_based_on_role("Purchase Manager", "email", ignore_permissions=True)
		if email and validate_email_address(email)
	}

	for mr in mr_list:
		rows = [d for d in mr.get("items") if d.flags.get("is_new_reorder_row")]
		if not rows:
			continue

		# without a PIC the Purchase Managers are the receivers
		recipients = [mr.pic] if mr.pic and validate_email_address(mr.pic) else sorted(manager_emails)
		if not recipients:
			continue

		context = {"doc": frappe._dict(name=mr.name, items=rows)}
		frappe.sendmail(
			recipients=recipients,
			cc=sorted(manager_emails - set(recipients)),
			subject=frappe.render_template(notification.subject, context),
			message=frappe.render_template(notification.message, context),
			reference_doctype=mr.doctype,
			reference_name=mr.name,
			expose_recipients="header",
		)


def get_email_list(company):
	users = get_comapny_wise_users(company)
	user_table = frappe.qb.DocType("User")
	role_table = frappe.qb.DocType("Has Role")

	query = (
		frappe.qb.from_(user_table)
		.inner_join(role_table)
		.on(user_table.name == role_table.parent)
		.select(user_table.email)
		.where(
			(role_table.role.isin(["Purchase Manager", "Stock Manager"]))
			& (user_table.name.notin(["Administrator", "All", "Guest"]))
			& (user_table.enabled == 1)
			& (user_table.docstatus < 2)
		)
	)

	if users:
		query = query.where(user_table.name.isin(users))

	emails = query.run(as_dict=True)

	return list(set([email.email for email in emails]))


def get_comapny_wise_users(company):
	companies = [company]

	if parent_company := frappe.db.get_value("Company", company, "parent_company"):
		companies.append(parent_company)

	users = frappe.get_all(
		"User Permission",
		filters={"allow": "Company", "for_value": ("in", companies), "apply_to_all_doctypes": 1},
		fields=["user"],
	)

	return [user.user for user in users]


def notify_errors(exceptions_list, pics=None):
	"""Mail the errors to the PIC of each failed request and the System Managers"""
	subject = _("[Important] [ERPNext] Auto Reorder Errors")
	content = (
		_("Dear PIC and System Manager,")
		+ "<br>"
		+ _(
			"An error occured for certain Items while creating Material Requests based on Re-order level. Please rectify these issues :"
		)
		+ "<br>"
	)

	for exception in exceptions_list:
		content += f"<div class='small text-muted'>{exception}</div><br>"

	content += _("Regards,") + "<br>" + _("Administrator")

	recipients = {
		email
		for email in set(get_system_managers(only_name=True)) | set(pics or [])
		if validate_email_address(email)
	}
	frappe.sendmail(recipients=sorted(recipients), subject=subject, message=content)
