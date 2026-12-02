# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


class PartNumberGroup(Document):
	def validate(self):
		if not self.description:
			self.description = build_description(self.item_default, self.packaging_size, self.pack_type)


def build_description(item_default, packaging_size, pack_type):
	item_name = None
	if item_default:
		item_name = frappe.db.get_value("Item", item_default, "item_name") or item_default
	size = flt(packaging_size)
	parts = [item_name, f"{size:g}g" if size else None, pack_type]
	return " - ".join(p for p in parts if p)
