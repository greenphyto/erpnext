import frappe

ROLES = ("Complaint CS", "Complaint Handler", "Complaint Reviewer")

STATES = (
	("Open", "Warning"),
	("Routed", "Info"),
	("In Progress", "Primary"),
	("Pending Verification", "Inverse"),
	("Completed", "Success"),
)

ACTIONS = ("Route", "Start Investigation", "Submit for Verification", "Reject", "Complete")

TRANSITIONS = (
	("Open", "Route", "Routed", "Complaint CS"),
	("Routed", "Start Investigation", "In Progress", "Complaint Handler"),
	("In Progress", "Submit for Verification", "Pending Verification", "Complaint Handler"),
	("Pending Verification", "Reject", "In Progress", "Complaint Reviewer"),
	("Pending Verification", "Complete", "Completed", "Complaint Reviewer"),
)

STATE_ROLE = {
	"Open": "Complaint CS",
	"Routed": "Complaint Handler",
	"In Progress": "Complaint Handler",
	"Pending Verification": "Complaint Reviewer",
	"Completed": "Complaint Reviewer",
}

WORKFLOW_NAME = "Customer Complaint Workflow"


def execute():
	frappe.reload_doc("smart_fm", "doctype", "complaint_category")
	frappe.reload_doc("smart_fm", "doctype", "customer_complaint")

	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)

	for state, style in STATES:
		if not frappe.db.exists("Workflow State", state):
			frappe.get_doc(
				{"doctype": "Workflow State", "workflow_state_name": state, "style": style}
			).insert(ignore_permissions=True)

	for action in ACTIONS:
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc(
				{"doctype": "Workflow Action Master", "workflow_action_name": action}
			).insert(ignore_permissions=True)

	if frappe.db.exists("Workflow", WORKFLOW_NAME):
		return

	frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": WORKFLOW_NAME,
			"document_type": "Customer Complaint",
			"workflow_state_field": "workflow_state",
			"is_active": 1,
			"send_email_alert": 0,
			"states": [
				{"state": state, "doc_status": "0", "allow_edit": STATE_ROLE[state]}
				for state, _style in STATES
			],
			"transitions": [
				{
					"state": state,
					"action": action,
					"next_state": next_state,
					"allowed": role,
					"allow_self_approval": 1,
				}
				for state, action, next_state, role in TRANSITIONS
			],
		}
	).insert(ignore_permissions=True)
