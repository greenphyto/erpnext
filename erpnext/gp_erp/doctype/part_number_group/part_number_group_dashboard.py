from frappe import _


def get_data():
	return {
		"fieldname": "part_number_group",
		"transactions": [
			{"label": _("Item"), "items": ["Item"]},
			{"label": _("Request"), "items": ["Request"]},
		],
	}
