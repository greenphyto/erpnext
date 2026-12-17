import frappe

from erpnext.stock.report.stock_ledger import stock_ledger as _original_module


def get_items(filters):
	"""Fixes upstream bug where item_code (a MultiSelectList, i.e. a list)
	is compared with `==` instead of `isin`, producing invalid SQL."""
	item = frappe.qb.DocType("Item")
	query = frappe.qb.from_(item).select(item.name)
	conditions = []

	if item_code := filters.get("item_code"):
		if isinstance(item_code, (list, tuple)):
			conditions.append(item.name.isin(item_code))
		else:
			conditions.append(item.name == item_code)
	else:
		if brand := filters.get("brand"):
			conditions.append(item.brand == brand)
		if item_group := filters.get("item_group"):
			if condition := _original_module.get_item_group_condition(item_group, item):
				conditions.append(condition)

	items = []
	if conditions:
		for condition in conditions:
			query = query.where(condition)
		items = [r[0] for r in query.run()]

	return items


def execute(filters=None):
	_original_module.get_items = get_items
	return _original_module.execute(filters)
