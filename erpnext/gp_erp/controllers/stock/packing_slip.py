import math

import frappe
from frappe import _
from frappe.contacts.doctype.address.address import get_address_display, get_default_address
from frappe.contacts.doctype.contact.contact import get_contact_details, get_default_contact
from frappe.utils import cint, cstr, flt, getdate

from erpnext.stock.doctype.packing_slip.packing_slip import PackingSlip


class PackingSlipGP(PackingSlip):
	def validate(self):
		from erpnext.utilities.transaction_base import validate_uom_is_integer

		self.validate_delivery_note()
		self.validate_case_nos()
		self.validate_items()

		validate_uom_is_integer(self, "stock_uom", "qty")
		validate_uom_is_integer(self, "weight_uom", "net_weight")

		self.set_missing_values()

	def validate_delivery_note(self):
		"""Raises an exception if the `Delivery Note` status is cancelled"""
		if cint(frappe.db.get_value("Delivery Note", self.delivery_note, "docstatus")) == 2:
			frappe.throw(
				_("A Packing Slip can only be created for Draft/Submitted Delivery Note.").format(self.delivery_note)
			)

	def validate_items(self):
		for item in self.items:
			if item.qty <= 0:
				frappe.throw(_("Row {0}: Qty must be greater than 0.").format(item.idx))

			if not item.dn_detail and not item.pi_detail:
				frappe.throw(
					_("Row {0}: Either Delivery Note Item or Packed Item reference is mandatory.").format(
						item.idx
					)
				)

			remaining_qty = frappe.db.get_value(
				"Delivery Note Item" if item.dn_detail else "Packed Item",
				{"name": item.dn_detail or item.pi_detail},
				"sum(qty - packed_qty)",
			)

			if remaining_qty is None:
				frappe.throw(
					_("Row {0}: Please provide a valid Delivery Note Item or Packed Item reference.").format(
						item.idx
					)
				)
			elif remaining_qty <= 0:
				frappe.throw(
					_("Row {0}: Packing Slip is already created for Item {1}.").format(
						item.idx, frappe.bold(item.item_code)
					)
				)
			elif item.qty > remaining_qty:
				frappe.throw(
					_("Row {0}: Qty cannot be greater than {1} for the Item {2}.").format(
						item.idx, frappe.bold(remaining_qty), frappe.bold(item.item_code)
					)
				)

	@frappe.whitelist()
	def fetch_delivery_note(self):
		"""Fetch items from Delivery Note"""
		if not self.delivery_note:
			frappe.throw(_("Please select a Delivery Note"))

		self.flags.first_fetch = True
		self.items = []
		dn = frappe.get_doc("Delivery Note", self.delivery_note)

		self.posting_date = getdate()

		if dn.letter_head:
			self.letter_head = dn.letter_head

		for item in dn.items:
			if frappe.db.exists("Product Bundle", {"new_item_code": item.item_code}):
				continue

			self.append(
				"items",
				{
					"item_code": item.item_code,
					"item_name": item.item_name,
					"description": item.description,
					"qty": item.qty,
					"stock_uom": item.uom,
					"unit_weight": item.weight_per_unit,
					"dn_detail": item.name,
				},
			)

		for packed_item in dn.packed_items:
			self.append(
				"items",
				{
					"item_code": packed_item.item_code,
					"item_name": packed_item.item_name,
					"batch_no": packed_item.batch_no,
					"description": packed_item.description,
					"qty": packed_item.qty,
					"pi_detail": packed_item.name,
				},
			)

		self.set_missing_values()

	def set_missing_values(self):
		if self.delivery_note:
			dn = frappe.get_doc("Delivery Note", self.delivery_note)

			if not self.shipper and dn.company:
				self.shipper = dn.company

			self.shipper_address_name = get_default_address("Company", dn.company)
			self.shipper_address = cstr(get_address_display(self.shipper_address_name)).replace("<br>", "\n")
			self.country_of_origin = frappe.db.get_value("Address", self.shipper_address_name, "country")

			self.shipper_contact_name = get_default_contact("Company", dn.company)
			if self.shipper_contact_name:
				self.shipper_contact = (get_contact_details(self.shipper_contact_name) or {}).get(
					"contact_display"
				)

			if not self.importer and dn.customer:
				self.importer = dn.customer

			self.importer_address_name = dn.shipping_address_name
			self.importer_address = cstr(get_address_display(dn.shipping_address_name)).replace("<br>", "\n")
			self.importer_contact_name = dn.contact_person
			if self.importer_contact_name:
				self.importer_contact = (get_contact_details(self.importer_contact_name) or {}).get(
					"contact_display"
				)
			self.destination = frappe.db.get_value("Address", dn.shipping_address_name, "country")

		for item in self.items:
			weight_per_unit, weight_uom = frappe.db.get_value(
				"Item", item.item_code, ["weight_per_unit", "weight_uom"]
			)
			if weight_uom and not item.weight_uom:
				item.weight_uom = weight_uom

		self.calculate_net_total_pkg()
		self.set_case()

	def set_case(self):
		self.from_case_no = self.get_recommended_case_no()
		carton_qty = self.get_to_case_no()
		if self.from_case_no == 1:
			self.to_case_no = carton_qty
		else:
			self.to_case_no = self.from_case_no + carton_qty

		if not carton_qty:
			frappe.throw(_("Please add carton quantity for at least one item."))

		if not self.to_case_no:
			self.to_case_no = self.from_case_no

	def get_to_case_no(self):
		return sum([d.cartons for d in self.get("items")])

	def calculate_net_total_pkg(self):
		if not flt(self.unit_per_carton):
			self.unit_per_carton = 12
		if not flt(self.carton_weight):
			self.carton_weight = 0.435

		self.net_weight_uom = self.items[0].weight_uom if self.items else None
		self.gross_weight_uom = self.net_weight_uom

		net_weight_pkg = 0
		total_qty = 0
		for item in self.items:
			if item.weight_uom != self.net_weight_uom:
				frappe.throw(
					_(
						"Different UOM for items will lead to incorrect (Total) Net Weight value. Make sure that Net Weight of each item is in the same UOM."
					)
				)

			item.cartons = math.ceil(flt(item.qty) / flt(self.unit_per_carton))
			item.net_weight = flt(item.unit_weight) * flt(item.qty)
			item.gross_weight = item.net_weight + (item.cartons * flt(self.carton_weight))

			weight_grams = flt(item.unit_weight) * 1000
			item.uom_view = "{0} Gr".format(cint(weight_grams))

			net_weight_pkg += item.net_weight
			total_qty += flt(item.qty)

		self.net_weight_pkg = round(net_weight_pkg, 2)
		self.total_qty = total_qty

		if not flt(self.gross_weight_pkg):
			self.gross_weight_pkg = self.net_weight_pkg
