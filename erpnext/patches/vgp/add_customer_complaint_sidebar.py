import frappe

SIDEBAR = "Request from 3rd Party"
TITLE = "Customer Complaint"
ROUTE = "/requests/customer-complaint"


def execute():
	frappe.reload_doc("smart_fm", "web_form", "customer_complaint")

	if not frappe.db.exists("Website Sidebar", SIDEBAR):
		return

	sidebar = frappe.get_doc("Website Sidebar", SIDEBAR)
	if any(item.route.strip("/") == ROUTE.strip("/") for item in sidebar.sidebar_items if item.route):
		return

	sidebar.append("sidebar_items", {"title": TITLE, "route": ROUTE})
	sidebar.save(ignore_permissions=True)
