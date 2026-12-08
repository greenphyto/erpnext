# Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, cstr
from erpnext.accounts.utils import get_balance_on, get_account_number_map
from erpnext.stock.doctype.item.item import parse_material_group_series

class PartNumberSettings(Document):
	@frappe.whitelist()
	def load_items(self):
		self.set_parent_company()
		if self.is_parent:
			self.load_item_parent()
		else:
			self.load_item_child()

	@frappe.whitelist()
	def get_new_items(self):
		existing = {cstr(d.code).strip() for d in self.data_mapping if d.code}
		items = frappe.get_all(
			"Item",
			filters={
				"material_group": ["!=", ""],
				"material_number": ["!=", ""],
				"disabled": 0,
			},
			fields=["item_code", "item_name", "material_group", "material_number"],
		)
		used = {}
		for d in self.data_mapping:
			if d.part_number:
				used.setdefault(cint(d.part_number), d.code)
		new_items = [d for d in items if cstr(d.item_code).strip() not in existing]
		for d in new_items:
			d["conflict_with"] = used.get(cint(d.material_number)) or ""
		new_items.sort(key=lambda d: (d.material_group, cint(d.material_number)))
		return new_items

	@frappe.whitelist()
	def insert_new_items(self, items):
		items = frappe.parse_json(items)
		if not items:
			return

		groups = frappe.get_all(
			"Material Group",
			fields=["name", "number_start", "number_end", "price_control"],
			order_by="number_start",
		)
		group_map = {g.name: g for g in groups}
		group_order = [g.name for g in groups]

		rows = list(self.data_mapping)
		existing = {cstr(d.code).strip() for d in rows if d.code}

		for it in sorted(items, key=lambda d: (cstr(d.get("material_group")), cstr(d.get("item_code")))):
			code = cstr(it.get("item_code")).strip()
			group = it.get("material_group")
			if not code or code in existing or group not in group_map:
				continue

			pn = cint(it.get("material_number"))
			g = group_map[group]
			row = self.append("data_mapping")
			row.material_group = group
			row.code = code
			row.title = it.get("item_name")
			row.part_number = pn
			row.price = g.price_control
			row.start = g.number_start
			row.end = g.number_end
			row.company = self.company

			rows.insert(self._find_insert_position(rows, group, pn, group_order, code), row)
			existing.add(code)

		for i, d in enumerate(rows, 1):
			d.idx = i
		self.data_mapping = rows

	@frappe.whitelist()
	def resequence_part_number(self, material_group, start=None):
		group = frappe.db.get_value(
			"Material Group", material_group, ["number_start", "number_end"], as_dict=True
		)
		if not group:
			frappe.throw(_("Material Group {0} not found").format(material_group))

		rows = [d for d in self.data_mapping if d.material_group == material_group]
		if not rows:
			frappe.throw(_("No rows for Material Group {0}").format(material_group))

		start = cint(start) or cint(group.number_start)
		end = start + len(rows) - 1
		if start < cint(group.number_start) or end > cint(group.number_end):
			frappe.throw(
				_("Range {0} - {1} is outside Material Group range {2} - {3}").format(
					start, end, group.number_start, group.number_end
				)
			)

		changed = 0
		for i, d in enumerate(rows):
			if cint(d.part_number) != start + i:
				d.part_number = start + i
				changed += 1
		return {"total": len(rows), "changed": changed, "start": start, "end": end}

	def _find_insert_position(self, rows, group, pn, group_order, code):
		same = [i for i, d in enumerate(rows) if d.material_group == group]
		if same:
			conflict = any(cint(rows[i].part_number) == pn for i in same)
			pos = same[0]
			for i in same:
				if conflict:
					before = cstr(rows[i].code).strip() <= code
				else:
					before = cint(rows[i].part_number) < pn
				if before:
					pos = i + 1
			return pos

		cur = group_order.index(group)
		for name in reversed(group_order[:cur]):
			prev = [i for i, d in enumerate(rows) if d.material_group == name]
			if prev:
				return prev[-1] + 1
		for name in group_order[cur + 1:]:
			nxt = [i for i, d in enumerate(rows) if d.material_group == name]
			if nxt:
				return nxt[0]
		return len(rows)

	def load_item_child(self):
		# load from another settings
		parent_company = frappe.get_value("Company", self.company, "parent_company")
		items = frappe.db.sql("""
			SELECT
				pnd.material_group,
				pnd.code,
				pnd.title,
				pnd.description,
				pnd.part_number,
				pnd.price,
				pnd.account_code,
				acc.account_number AS account_number
			FROM `tabPart Number Details` pnd
			LEFT JOIN `tabAccount` acc
				ON acc.name = pnd.account_code
			WHERE pnd.parent = %s;
		""", (parent_company), as_dict=1)

		account_map = get_account_number_map(self.company)
		
		cur_mapping = {}
		for d in list(self.data_mapping):
			key = (d.part_number, d.code)
			cur_mapping.setdefault(key, {
				"account_code":d.account_code,
				"pic":d.pic,
			})
			self.remove(d)

		self.data_mapping = []
		for d in items:
			row = self.append("data_mapping")
			for f in ["material_group", "code", "title", "description", "part_number", "price"]:
				row.set(f, d.get(f))
			row.account_code = account_map.get(d.account_number)
			row.company = self.company


	def load_item_parent(self):
		items = frappe.db.sql('select * from `tabItem` where material_group is not null and material_group != "" order by material_group, material_number', as_dict=1)
		data_mapping = list(self.data_mapping)
		mat_groups = frappe.db.sql(' select * from `tabMaterial Group` order by number_start ', as_dict=1)

		cur_item = {}
		for d in items:
			cur_item[cstr(d.material_number)] = d
		
		set_item = {}
		for d in data_mapping:
			set_item[cstr(d.part_number)] = d

		limit = 200

		data = []
		self.data_mapping = []
		idx = 1
		for d in mat_groups:
			cur_index = 0
			start_index = cint(d.number_start)
			for i in range(limit):
				key = cstr(start_index + i)
				dt = set_item.get(key)
				if dt:
					# from settings
					dt.idx = idx
					row = self.append("data_mapping")
					row.update(dt.as_dict())
					idx += 1
					continue

				if not dt:
					dt = cur_item.get(key)

				if dt:
					# from items
					row = self.append("data_mapping")
					row.material_group = dt.material_group
					row.code = dt.item_code
					row.part_number = dt.material_number
					row.title = dt.item_name
					row.price = d.price_control
					row.start = d.number_start
					row.end = d.number_end
					row.idx = idx
					idx += 1

	def validate(self):
		self.set_parent_company()
		# self.validate_account_change()
		self.update_item_name()
		self.update_item_material_number()
		self.update_company_item()
		self.validate_account_currency()

	def validate_account_currency(self):
		account_codes = {d.account_code for d in self.data_mapping if d.account_code}
		if not account_codes:
			return

		account_currency_map = {
			row.name: row.account_currency
			for row in frappe.get_all(
				"Account",
				filters={"name": ["in", list(account_codes)]},
				fields=["name", "account_currency"],
			)
		}

		for d in self.data_mapping:
			d.account_currency = account_currency_map.get(d.account_code)

	def update_item_name(self):
		if self.is_parent and self.data_mapping:
			data = [ d.code.strip() for d in self.data_mapping ]
			item_exists = frappe.db.sql(" select name, item_name from `tabItem` where name in %s ", (data,), as_dict=1)
			item_map = {}
			for item in item_exists:
				item_map[item.name] = item.item_name
			
			for d in self.data_mapping:
				key = d.code.strip()
				cur_name = item_map.get(key)
				if d.title != cur_name:
					frappe.db.set_value("Item", key, "item_name", d.title)

	def set_parent_company(self):
		parent_company = frappe.get_value("Company", self.company, "parent_company")
		if not parent_company:
			self.is_parent = 1
		else:
			self.is_parent = 0
	
	def update_item_material_number(self):
		highest_by_group = {}
		for d in self.data_mapping:
			if not d.code:
				continue

			item = d.code.strip()
			current = frappe.db.get_value(
				"Item", item, ["material_number", "material_group"], as_dict=True
			)
			if current:
				new_part_number = cstr(d.part_number) if d.part_number else ""
				if cstr(current.material_number) != new_part_number:
					frappe.db.set_value("Item", item, "material_number", new_part_number)

				if d.material_group and cstr(current.material_group) != d.material_group:
					frappe.db.set_value("Item", item, "material_group", d.material_group)

			if d.material_group and d.part_number:
				highest_by_group[d.material_group] = max(
					highest_by_group.get(d.material_group, 0), cint(d.part_number)
				)

		for material_group, highest in highest_by_group.items():
			highest = highest or 0
			series = parse_material_group_series(material_group)
			prefix = series.split(".", 1)[0]
			current = frappe.db.sql(
				"select current from `tabSeries` where name = %s", (prefix,), as_dict=True
			)
			current = cint(current[0].current) if current else 0
			temp = cstr(highest)
			highest = cint(temp[-3:])
			if current < highest:
				frappe.db.sql(
					"update `tabSeries` set current = %s where name = %s", (highest, prefix)
				)


	def update_company_item(self):
		for d in self.data_mapping:
			d.company = d.company

	def validate_account_change(self):
		old_doc = self.get_doc_before_save()
		if not old_doc:
			return

		old_map = {}
		for d in old_doc.data_mapping:
			old_map[d.part_number] = d
		
		for d in self.data_mapping:
			old_data = old_map.get(d.part_number)
			if not old_data:
				continue

			if old_data.account_code and old_data.account_code != d.account_code:
				balance = get_balance_on(old_data.account_code)
				if balance:
					frappe.throw(f"Row {d.idx}, Cannot change account <b>{old_data.account_code}</b> to {d.account_code} becuase has existing balance")
					d.account_code = old_data.account_code

