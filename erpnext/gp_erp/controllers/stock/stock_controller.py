import frappe
from frappe import _
from frappe.utils import flt

from erpnext.accounts.general_ledger import process_gl_map
from erpnext.controllers.stock_controller import StockController
from erpnext.stock import get_item_account, get_warehouse_account_map


class StockControllerGP(StockController):
	"""GP stock GL logic ported from v14 (gpprod.v14.3.1 controllers/stock_controller.py).

	Mix in after the standard doctype class, e.g. ``class StockEntryGP(StockEntry, StockControllerGP)``,
	so the doctype's ``super().get_gl_entries()`` resolves here instead of StockController.

	Differences from standard:
	- stock account per item from Part Number Settings (``get_item_account``)
	- WIP warehouse posts to the per-operation WIP account (Company > Operation WIP Account)
	- Manufacture: values from item amount, offset to ``default_cost_expense_account``,
	  Harvesting WIP for consumed rows, and process-loss rows to attrition cost
	"""

	def get_gl_entries(self, warehouse_account=None, default_expense_account=None, default_cost_center=None):
		if not warehouse_account:
			warehouse_account = get_warehouse_account_map(self.company)

		sle_map = self.get_stock_ledger_details()
		voucher_details = self.get_voucher_details(default_expense_account, default_cost_center, sle_map)

		gl_list = []
		warehouse_with_no_account = []
		precision = self.get_debit_field_precision()
		is_manufacture = self.doctype == "Stock Entry" and self.get("purpose") == "Manufacture"
		operation = "Harvesting" if is_manufacture else self.get("operation")

		for item_row in voucher_details:
			sle_list = sle_map.get(item_row.name)
			sle_rounding_diff = 0.0
			if sle_list:
				for sle in sle_list:
					if warehouse_account.get(sle.warehouse):
						stock_value_difference = flt(sle.stock_value_difference)
						if is_manufacture:
							if item_row.s_warehouse:
								stock_value_difference = flt(item_row.amount, 2) * -1
							elif item_row.t_warehouse:
								stock_value_difference = flt(item_row.amount, 2)

						sle_rounding_diff += stock_value_difference

						self.check_expense_account(item_row)
						expense_account = item_row.expense_account
						if is_manufacture:
							expense_account = frappe.db.get_value(
								"Company", self.company, "default_cost_expense_account"
							)

						item_account = get_item_account(
							warehouse_account, sle.warehouse, item_row.item_code, operation=operation
						)
						item_account_currency = get_item_account(
							warehouse_account,
							sle.warehouse,
							item_row.item_code,
							"account_currency",
							operation=operation,
						)
						is_opening = item_row.get("is_opening") or self.get("is_opening") or "No"
						project = sle.get("project") or item_row.get("project") or self.get("project")

						gl_list.append(
							self.get_gl_dict(
								{
									"account": item_account,
									"against": expense_account,
									"cost_center": item_row.cost_center,
									"project": project,
									"remarks": self.get("remarks") or _("Accounting Entry for Stock"),
									"debit": flt(stock_value_difference, precision),
									"is_opening": is_opening,
								},
								item_account_currency,
								item=item_row,
							)
						)

						gl_list.append(
							self.get_gl_dict(
								{
									"account": expense_account,
									"against": item_account,
									"cost_center": item_row.cost_center,
									"project": project,
									"remarks": _("Accounting Entry for Stock"),
									"debit": -1 * flt(stock_value_difference, precision),
									"is_opening": is_opening,
								},
								item=item_row,
							)
						)

					elif sle.warehouse not in warehouse_with_no_account:
						warehouse_with_no_account.append(sle.warehouse)

			if abs(sle_rounding_diff) > (1.0 / (10**precision)) and self.is_internal_transfer():
				self.add_internal_transfer_rounding_gl(
					gl_list, warehouse_account, item_row, sle_list, sle_rounding_diff, operation
				)

		if is_manufacture:
			self.add_process_loss_gl(gl_list, precision)

		if warehouse_with_no_account:
			for wh in warehouse_with_no_account:
				if frappe.get_cached_value("Warehouse", wh, "company"):
					frappe.throw(
						_(
							"Warehouse {0} is not linked to any account, please mention the account in the warehouse record or set default inventory account in company {1}."
						).format(wh, self.company)
					)

		return process_gl_map(
			gl_list, precision=precision, from_repost=frappe.flags.through_repost_item_valuation
		)

	def get_voucher_details(self, default_expense_account, default_cost_center, sle_map):
		details = super().get_voucher_details(default_expense_account, default_cost_center, sle_map)
		if self.doctype == "Stock Reconciliation":
			# GP: item_code is needed to resolve the part number stock account
			for d in details:
				if not d.get("item_code") and sle_map.get(d.name):
					d.item_code = sle_map[d.name][0].get("item_code")
		return details

	def add_internal_transfer_rounding_gl(
		self, gl_list, warehouse_account, item_row, sle_list, sle_rounding_diff, operation
	):
		warehouse_asset_account = ""
		if self.get("is_internal_customer") or self.get("is_lazada_order"):
			warehouse_asset_account = get_item_account(
				warehouse_account, item_row.get("target_warehouse"), item_row.item_code, operation=operation
			)
		elif self.get("is_internal_supplier"):
			warehouse_asset_account = get_item_account(
				warehouse_account, item_row.get("warehouse"), item_row.item_code, operation=operation
			)

		expense_account = frappe.get_cached_value("Company", self.company, "default_expense_account")
		if not expense_account:
			frappe.throw(
				_(
					"Please set default cost of goods sold account in company {0} for booking rounding gain and loss during stock transfer"
				).format(frappe.bold(self.company))
			)

		is_opening = item_row.get("is_opening") or self.get("is_opening") or "No"
		gl_list.append(
			self.get_gl_dict(
				{
					"account": expense_account,
					"against": warehouse_asset_account,
					"cost_center": item_row.cost_center,
					"project": item_row.get("project") or self.get("project"),
					"remarks": _("Rounding gain/loss Entry for Stock Transfer"),
					"debit": sle_rounding_diff,
					"is_opening": is_opening,
				},
				get_item_account(
					warehouse_account,
					sle_list[-1].warehouse,
					item_row.item_code,
					"account_currency",
					operation=operation,
				),
				item=item_row,
			)
		)
		gl_list.append(
			self.get_gl_dict(
				{
					"account": warehouse_asset_account,
					"against": expense_account,
					"cost_center": item_row.cost_center,
					"remarks": _("Rounding gain/loss Entry for Stock Transfer"),
					"credit": sle_rounding_diff,
					"project": item_row.get("project") or self.get("project"),
					"is_opening": is_opening,
				},
				item=item_row,
			)
		)

	def add_process_loss_gl(self, gl_list, precision):
		attrition_account = frappe.db.get_value(
			"Company", self.company, "production_attrition_expense_account"
		)
		expense_account = frappe.db.get_value("Company", self.company, "default_cost_expense_account")
		for d in self.get("items", {"is_process_loss": 1}):
			stock_value = d.basic_amount
			gl_list.append(
				self.get_gl_dict(
					{
						"account": attrition_account,
						"against": expense_account,
						"cost_center": d.cost_center,
						"remarks": "Attrition cost",
						"debit": flt(stock_value, precision),
					},
					frappe.get_value("Account", attrition_account, "account_currency"),
					item=d,
				)
			)
			gl_list.append(
				self.get_gl_dict(
					{
						"account": expense_account,
						"against": attrition_account,
						"cost_center": d.cost_center,
						"remarks": "Attrition cost",
						"debit": -1 * flt(stock_value, precision),
					},
					item=d,
				)
			)
