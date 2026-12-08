# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import cint, flt


class PartNumberGroup(Document):
	def validate(self):
		self.set_credit_factor()
		if not self.description:
			self.description = build_description(self.item_default, self.packaging_size, self.pack_type)

	def set_credit_factor(self):
		for row in self.group_list:
			qty = flt(row.qty)
			if 0 < qty < 1:
				row.credit_factor = max(1, cint(round(1 / qty)))
			elif qty == 1:
				row.credit_factor = 1


def build_description(item_default, packaging_size, pack_type):
	item_name = None
	if item_default:
		item_name = frappe.db.get_value("Item", item_default, "item_name") or item_default
	size = flt(packaging_size)
	parts = [item_name, f"{size:g}g" if size else None, pack_type]
	return " - ".join(p for p in parts if p)
