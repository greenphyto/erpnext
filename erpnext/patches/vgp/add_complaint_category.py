import frappe


def execute():
	frappe.reload_doc("smart_fm", "doctype", "complaint_category")

	for category in ("Quality", "Delivery", "Service"):
		if not frappe.db.exists("Complaint Category", category):
			frappe.get_doc(
				{"doctype": "Complaint Category", "complaint_category": category}
			).insert(ignore_permissions=True)
