from frappe import _, local

app_name = "erpnext"
app_title = "ERPNext"
app_publisher = "Frappe Technologies Pvt. Ltd."
app_description = """ERP made simple"""
app_icon = "fa fa-th"
app_color = "#e74c3c"
app_email = "info@erpnext.com"
app_license = "GNU General Public License (v3)"
source_link = "https://github.com/frappe/erpnext"
app_logo_url = "/assets/erpnext/images/erpnext-logo.svg"
required_apps = ["payments"]


develop_version = "14.x.x-develop"

app_include_js = ["erpnext.bundle.js", "/assets/erpnext/js/company_view.js"]
app_include_css = "erpnext.bundle.css"
web_include_js = "erpnext-web.bundle.js"
web_include_css = "erpnext-web.bundle.css"
email_css = "email_erpnext.bundle.css"

css_include_custom = ["erpnext.startup.boot.get_css_custom"] 

doctype_js = {
	"Address": "public/js/address.js",
	"Communication": "public/js/communication.js",
	"Event": "public/js/event.js",
	"Newsletter": "public/js/newsletter.js",
	"Contact": "public/js/contact.js",
}

override_doctype_class = {"Address": "erpnext.accounts.custom.address.ERPNextAddress"}

welcome_email = "erpnext.setup.utils.welcome_email"

# setup wizard
setup_wizard_requires = "assets/erpnext/js/setup_wizard.js"
setup_wizard_stages = "erpnext.setup.setup_wizard.setup_wizard.get_setup_stages"
setup_wizard_test = "erpnext.setup.setup_wizard.test_setup_wizard.run_setup_wizard_test"

before_install = "erpnext.setup.install.check_setup_wizard_not_completed"
after_install = "erpnext.setup.install.after_install"

boot_session = "erpnext.startup.boot.boot_session"
notification_config = "erpnext.startup.notifications.get_notification_config"
get_help_messages = "erpnext.utilities.activation.get_help_messages"
leaderboards = "erpnext.startup.leaderboard.get_leaderboards"
filters_config = "erpnext.startup.filters.get_filters_config"
additional_print_settings = "erpnext.controllers.print_settings.get_print_settings"

on_session_creation = [
	"erpnext.portal.utils.create_customer_or_supplier",
	"erpnext.e_commerce.shopping_cart.utils.set_cart_count",
]
on_logout = "erpnext.e_commerce.shopping_cart.utils.clear_cart_count"

treeviews = [
	"Account",
	"Cost Center",
	"Warehouse",
	"Item Group",
	"Customer Group",
	"Supplier Group",
	"Sales Person",
	"Territory",
	"Department",
]

# website
update_website_context = [
	"erpnext.e_commerce.shopping_cart.utils.update_website_context",
]
my_account_context = "erpnext.e_commerce.shopping_cart.utils.update_my_account_context"
webform_list_context = "erpnext.controllers.website_list_for_contact.get_webform_list_context"

calendars = [
	"Task",
	"Work Order",
	"Leave Application",
	"Sales Order",
	"Holiday List",
]

website_generators = ["Item Group", "Website Item", "BOM", "Sales Partner"]

website_context = {
	"favicon": "/assets/erpnext/images/erpnext-favicon.svg",
	"splash_image": "/assets/erpnext/images/erpnext-logo.svg",
}

# nosemgrep
website_route_rules = [
	{"from_route": "/orders", "to_route": "Sales Order"},
	{"from_route": "/qrcode_preview/<hash>", "to_route": "/qrcode_preview"},
	{
		"from_route": "/orders/<path:name>",
		"to_route": "order",
		"defaults": {"doctype": "Sales Order", "parents": [{"label": _("Orders"), "route": "orders"}]},
	},
	{"from_route": "/invoices", "to_route": "Sales Invoice"},
	{
		"from_route": "/invoices/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Sales Invoice",
			"parents": [{"label": _("Invoices"), "route": "invoices"}],
		},
	},
	{"from_route": "/supplier-quotations", "to_route": "Supplier Quotation"},
	{
		"from_route": "/supplier-quotations/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Supplier Quotation",
			"parents": [{"label": _("Supplier Quotation"), "route": "supplier-quotations"}],
		},
	},
	{"from_route": "/purchase-orders", "to_route": "Purchase Order"},
	{
		"from_route": "/purchase-orders/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Purchase Order",
			"parents": [{"label": _("Purchase Order"), "route": "purchase-orders"}],
		},
	},
	{"from_route": "/purchase-invoices", "to_route": "Purchase Invoice"},
	{
		"from_route": "/purchase-invoices/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Purchase Invoice",
			"parents": [{"label": _("Purchase Invoice"), "route": "purchase-invoices"}],
		},
	},
	{"from_route": "/quotations", "to_route": "Quotation"},
	{
		"from_route": "/quotations/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Quotation",
			"parents": [{"label": _("Quotations"), "route": "quotations"}],
		},
	},
	{"from_route": "/shipments", "to_route": "Delivery Note"},
	{
		"from_route": "/shipments/<path:name>",
		"to_route": "order",
		"defaults": {
			"doctype": "Delivery Note",
			"parents": [{"label": _("Shipments"), "route": "shipments"}],
		},
	},
	{"from_route": "/rfq", "to_route": "Request for Quotation"},
	{
		"from_route": "/rfq/<path:name>",
		"to_route": "rfq",
		"defaults": {
			"doctype": "Request for Quotation",
			"parents": [{"label": _("Request for Quotation"), "route": "rfq"}],
		},
	},
	{"from_route": "/addresses", "to_route": "Address"},
	{
		"from_route": "/addresses/<path:name>",
		"to_route": "addresses",
		"defaults": {"doctype": "Address", "parents": [{"label": _("Addresses"), "route": "addresses"}]},
	},
	{"from_route": "/boms", "to_route": "BOM"},
	{"from_route": "/timesheets", "to_route": "Timesheet"},
	{"from_route": "/material-requests", "to_route": "Material Request"},
	{
		"from_route": "/material-requests/<path:name>",
		"to_route": "material_request_info",
		"defaults": {
			"doctype": "Material Request",
			"parents": [{"label": _("Material Request"), "route": "material-requests"}],
		},
	},
	{"from_route": "/project", "to_route": "Project"},
]

standard_portal_menu_items = [
	{"title": _("Projects"), "route": "/project", "reference_doctype": "Project"},
	{
		"title": _("Request for Quotations"),
		"route": "/rfq",
		"reference_doctype": "Request for Quotation",
		"role": "Supplier",
	},
	{
		"title": _("Supplier Quotation"),
		"route": "/supplier-quotations",
		"reference_doctype": "Supplier Quotation",
		"role": "Supplier",
	},
	{
		"title": _("Purchase Orders"),
		"route": "/purchase-orders",
		"reference_doctype": "Purchase Order",
		"role": "Supplier",
	},
	{
		"title": _("Purchase Invoices"),
		"route": "/purchase-invoices",
		"reference_doctype": "Purchase Invoice",
		"role": "Supplier",
	},
	{
		"title": _("Quotations"),
		"route": "/quotations",
		"reference_doctype": "Quotation",
		"role": "Customer",
	},
	{
		"title": _("Orders"),
		"route": "/orders",
		"reference_doctype": "Sales Order",
		"role": "Customer",
	},
	{
		"title": _("Invoices"),
		"route": "/invoices",
		"reference_doctype": "Sales Invoice",
		"role": "Customer",
	},
	{
		"title": _("Shipments"),
		"route": "/shipments",
		"reference_doctype": "Delivery Note",
		"role": "Customer",
	},
	{"title": _("Issues"), "route": "/issues", "reference_doctype": "Issue", "role": "Customer"},
	{"title": _("Addresses"), "route": "/addresses", "reference_doctype": "Address"},
	{
		"title": _("Timesheets"),
		"route": "/timesheets",
		"reference_doctype": "Timesheet",
		"role": "Customer",
	},
	{"title": _("Newsletter"), "route": "/newsletters", "reference_doctype": "Newsletter"},
	{
		"title": _("Material Request"),
		"route": "/material-requests",
		"reference_doctype": "Material Request",
		"role": "Customer",
	},
	{"title": _("Appointment Booking"), "route": "/book_appointment"},
]

default_roles = [
	{"role": "Customer", "doctype": "Contact", "email_field": "email_id"},
	{"role": "Supplier", "doctype": "Contact", "email_field": "email_id"},
]

sounds = [
	{"name": "incoming-call", "src": "/assets/erpnext/sounds/incoming-call.mp3", "volume": 0.2},
	{"name": "call-disconnect", "src": "/assets/erpnext/sounds/call-disconnect.mp3", "volume": 0.2},
]

has_upload_permission = {
	"Employee": "erpnext.setup.doctype.employee.employee.has_upload_permission"
}

has_website_permission = {
	"Sales Order": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Quotation": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Sales Invoice": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Supplier Quotation": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Purchase Order": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Purchase Invoice": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Material Request": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Delivery Note": "erpnext.controllers.website_list_for_contact.has_website_permission",
	"Issue": "erpnext.support.doctype.issue.issue.has_website_permission",
	"Timesheet": "erpnext.controllers.website_list_for_contact.has_website_permission",
}

before_tests = "erpnext.setup.utils.before_tests"

standard_queries = {
	"Customer": "erpnext.selling.doctype.customer.customer.get_customer_list",
    "Supplier": "erpnext.controllers.queries.supplier_query",
}

permission_query_conditions = {
    "Material Request": "erpnext.stock.doctype.material_request.material_request.get_permission_query_conditions",
}

doc_events = {
	"*": {
		"validate": [
			"erpnext.support.doctype.service_level_agreement.service_level_agreement.apply",
            "erpnext.controllers.erp.validate_company_selected",
		],
        "before_naming": "erpnext.controllers.erp.change_naming_series"
	},
	"User": {
		"after_insert": "frappe.contacts.doctype.contact.contact.update_contact",
		"validate": [
            "erpnext.controllers.erp.set_permanent_company",
			"erpnext.setup.doctype.employee.employee.validate_employee_role",
		],
		"on_update": [
			"erpnext.setup.doctype.employee.employee.update_user_permissions",
			"erpnext.portal.utils.set_default_role",
		],
	},
	"Communication": {
		"on_update": [
			"erpnext.support.doctype.service_level_agreement.service_level_agreement.on_communication_update",
			"erpnext.support.doctype.issue.issue.set_first_response_time",
		],
		"after_insert": "erpnext.crm.utils.link_communications_with_prospect",
	},
	"Event": {
		"after_insert": "erpnext.crm.utils.link_events_with_prospect",
	},
	"Sales Taxes and Charges Template": {
		"on_update": "erpnext.e_commerce.doctype.e_commerce_settings.e_commerce_settings.validate_cart_settings"
	},
	"Sales Invoice": {
		"on_submit": [
			"erpnext.regional.create_transaction_log",
			"erpnext.regional.italy.utils.sales_invoice_on_submit",
			"erpnext.regional.saudi_arabia.utils.create_qr_code",
			"erpnext.erpnext_integrations.taxjar_integration.create_transaction",
            "erpnext.gp_erp.doctype.consignment_request.consignment_request.billing_consignment_controller",
            "erpnext.stock.rate_alert.notify_negative_sle_rate"
		],
		"on_cancel": [
			"erpnext.regional.italy.utils.sales_invoice_on_cancel",
			"erpnext.erpnext_integrations.taxjar_integration.delete_transaction",
			"erpnext.regional.saudi_arabia.utils.delete_qr_code_file",
            "erpnext.gp_erp.doctype.consignment_request.consignment_request.billing_consignment_controller"
		],
		"on_trash": "erpnext.regional.check_deletion_permission",
	},
	"POS Invoice": {"on_submit": ["erpnext.regional.saudi_arabia.utils.create_qr_code"]},
	"Purchase Invoice": {
		"validate": [
			"erpnext.regional.united_arab_emirates.utils.update_grand_total_for_rcm",
			"erpnext.regional.united_arab_emirates.utils.validate_returns",
            # "erpnext.ai_agent.doctype.email_invoice.email_invoice.create_bank_number"
		],
        "on_submit": [
            "erpnext.ai_agent.doctype.email_invoice.email_invoice.change_temporary_invoice",
            "erpnext.gp_erp.doctype.ai_agent_memory.ai_agent_memory.update_memory_on_submit"
		],
        "onload": [
            "erpnext.ai_agent.doctype.email_invoice.email_invoice.setup_onload",
		]
	},
	"Payment Entry": {
		"on_submit": [
			"erpnext.regional.create_transaction_log",
			"erpnext.accounts.doctype.payment_request.payment_request.update_payment_req_status",
			"erpnext.accounts.doctype.dunning.dunning.resolve_dunning",
		],
		"on_trash": "erpnext.regional.check_deletion_permission",
	},
	"Address": {
		"validate": [
			"erpnext.regional.italy.utils.set_state_code",
            "erpnext.controllers.erp.add_donor_address"
		],
	},
	"Contact": {
		"on_trash": "erpnext.support.doctype.issue.issue.update_issue",
		"after_insert": "erpnext.telephony.doctype.call_log.call_log.link_existing_conversations",
		"validate": ["erpnext.crm.utils.update_lead_phone_numbers"],
	},
	"Email Unsubscribe": {
		"after_insert": "erpnext.crm.doctype.email_campaign.email_campaign.unsubscribe_recipient"
	},
	("Quotation", "Sales Order", "Sales Invoice"): {
		"validate": ["erpnext.erpnext_integrations.taxjar_integration.set_sales_tax"]
	},
	"Company": {
        "on_trash": ["erpnext.regional.saudi_arabia.utils.delete_vat_settings_for_company"],
        "validate": ["erpnext.controllers.erp.create_ai_user"]
    },
	"Integration Request": {
		"validate": "erpnext.accounts.doctype.payment_request.payment_request.validate_payment"
	},
    "Asset":{
        "on_submit":"erpnext.assets.doctype.asset.asset.asset_trigger",
        "on_cancel": "erpnext.assets.doctype.asset.asset.asset_trigger",
        "on_update_after_submit": "erpnext.assets.doctype.asset.asset.asset_trigger",
        "validate": "erpnext.assets.doctype.asset.asset.asset_trigger",
        "on_trash": "erpnext.assets.doctype.asset.asset.asset_trigger",
	},
	"Supplier":{
        "on_update":"erpnext.controllers.foms.sync_log",
        "after_delete":"erpnext.controllers.foms.sync_log",
	},
    "Customer":{
        "on_update":[
			"erpnext.controllers.foms.sync_log",
			"erpnext.controllers.erp.update_item_packaging_and_uom",
		],
        "after_delete":"erpnext.controllers.foms.sync_log",
	},
    "Warehouse":{
        "validate":"erpnext.controllers.foms.sync_log",
        "after_delete":"erpnext.controllers.foms.sync_log",
	},
	"Stock Reconciliation":{
        "on_submit":"erpnext.controllers.foms.sync_log",
        "on_cancel":"erpnext.controllers.foms.sync_log",
	},
    "Purchase Receipt": {
        "on_submit":"erpnext.controllers.foms.sync_log",
        "on_cancel":"erpnext.controllers.foms.sync_log",
	},
    "Sales Order": {
        "on_submit":"erpnext.controllers.foms.sync_log",
        "on_update_after_submit":"erpnext.controllers.foms.sync_log",
        "on_cancel":"erpnext.controllers.foms.sync_log",
	},
    "Item": {
        "after_insert":"erpnext.controllers.foms.sync_new_raw_material_item",
        "validate":[
			"erpnext.stock.doctype.item.item.update_item_pic",
            "erpnext.foms.doctype.rate_card.rate_card.update_bom_item"
		]
	},
    "Part Number Settings":{
        "validate":"erpnext.stock.doctype.item.item.update_item_pic"
	},
    "Scrap Request": {
        "on_submit":"erpnext.controllers.foms.sync_log",
        "on_cancel":"erpnext.controllers.foms.sync_log",
	},
	"Delivery Note": {
        "on_submit":[
        	"erpnext.controllers.foms.sync_log",
            "erpnext.stock.rate_alert.check_rate_anomaly",
            "erpnext.stock.rate_alert.notify_negative_sle_rate",
		],
        "on_cancel":[
            "erpnext.controllers.foms.sync_log",
		],
    },
    "Department": {
        "validate":"erpnext.controllers.foms.sync_log",
	},
    "Request": {
        "on_submit":"erpnext.controllers.foms.sync_log",
        "on_cancel":"erpnext.controllers.foms.sync_log",
	},
    "Stock Entry": {
        "on_submit":[
			"erpnext.controllers.foms.sync_log",
            "erpnext.controllers.foms.detect_salad_items",
            "erpnext.controllers.foms.check_missing_se_rate",
            "erpnext.controllers.erp.create_sample_after_work_order",
            "erpnext.controllers.erp.detect_work_order_different",
			"erpnext.stock.doctype.material_request.material_request.update_completed_and_requested_qty",
			"erpnext.controllers.foms.create_prod_variance_entry",
            "erpnext.gp_erp.doctype.consignment_request.consignment_request.stock_entry_controller",
            "erpnext.stock.rate_alert.check_rate_anomaly",
            "erpnext.stock.rate_alert.notify_negative_sle_rate",
            "erpnext.controllers.foms.create_item_change_repack",
		],
        "before_cancel":[
            "erpnext.controllers.foms.detect_salad_items",
            "erpnext.controllers.foms.cancel_repack_se",
            "erpnext.controllers.erp.cancel_sample_on_work_order",
            "erpnext.controllers.foms.cancel_item_change_repack"
		],
		"on_cancel": [
			"erpnext.stock.doctype.material_request.material_request.update_completed_and_requested_qty",
            "erpnext.gp_erp.doctype.consignment_request.consignment_request.stock_entry_controller"
		]
	},
    "Stock Ledger Entry": {
        "on_submit":"erpnext.controllers.foms.sync_sle",
	},
    "Email Queue": {
        "validate":"erpnext.controllers.erp.check_email_status"
	},
    "Scheduled Job Log": {
        "after_insert":"erpnext.ai_agent.doctype.ai_agent_settings.ai_agent_settings.read_log"
	},
    "Purchase Order":{
        "on_submit":"erpnext.controllers.erp.auto_create_selling_from_internal"
	},
    "Material Request":{
        "validate": "erpnext.controllers.erp.detection_incoming_rate_not_logic"
	},
    "Work Order":{
        "on_submit":[
            "erpnext.controllers.foms.check_missing_wo_rate",
            "erpnext.stock.rate_alert.notify_missing_part_number",
		]
	},
    "Batch":{
        "on_update":"erpnext.controllers.foms.sync_log",
        "after_insert":"erpnext.controllers.erp_api.retry_batch_distribution_on_new_batch"
	}
}

# On cancel event Payment Entry will be exempted and all linked submittable doctype will get cancelled.
# to maintain data integrity we exempted payment entry. it will un-link when sales invoice get cancelled.
# if payment entry not in auto cancel exempted doctypes it will cancel payment entry.
auto_cancel_exempted_doctypes = [
	"Payment Entry",
	"Delivery Note",
]

scheduler_events = {
	"cron": {
		"5 0 * * *": [
			"erpnext.stock.doctype.batch.batch.update_batch_status"
		],
		"*/5 * * * *": [
			"erpnext.manufacturing.doctype.bom_update_log.bom_update_log.resume_bom_cost_update_jobs",
            "erpnext.controllers.erp_api.run_pending_harvesting_transfer",
            "erpnext.controllers.erp_api.run_pending_harvesting",
            "erpnext.controllers.erp_api.run_pending_mix_product",
            "erpnext.controllers.erp_api.run_pending_batch_distribution",
            "erpnext.controllers.erp.read_email_inbox"
		],
		"0/30 * * * *": [
			"erpnext.utilities.doctype.video.video.update_youtube_data",
		],
        "0 5 * * *": [
			"erpnext.foms.doctype.minio_backup_settings.minio_backup_settings.upload_backup",
		],
        "40 20 * * *": [
			"erpnext.foms.doctype.minio_backup_settings.minio_backup_settings.upload_backup2",
		],
		# Hourly but offset by 30 minutes
		"30 * * * *": [
			"erpnext.accounts.doctype.gl_entry.gl_entry.rename_gle_sle_docs",
		],
		# Daily but offset by 45 minutes
		"45 0 * * *": [
			"erpnext.stock.reorder_item.reorder_item",
		],
        "0 23 * * *": [
			"erpnext.accounts.utils.auto_create_exchange_rate_revaluation_last_day",
		],
        "0 6 * * *": [
            "erpnext.controllers.erp.reminder_submit_invoice",
			"erpnext.controllers.erp.reminder_submit_purchase_invoice"
		],
        "0 */4 * * *":[
            "erpnext.controllers.erp.read_email_inbox",
            "erpnext.controllers.foms.notify_unsynced_requests"
		],
        "*/30 * * * *": [
            "erpnext.controllers.uob.sync_uob_file"
		]
	},
	"all": [
		"erpnext.projects.doctype.project.project.project_status_update_reminder",
		"erpnext.crm.doctype.social_media_post.social_media_post.process_scheduled_social_media_posts",
	],
	"hourly": [
		"erpnext.erpnext_integrations.doctype.plaid_settings.plaid_settings.automatic_synchronization",
		"erpnext.projects.doctype.project.project.hourly_reminder",
		"erpnext.projects.doctype.project.project.collect_project_status",
        "erpnext.controllers.foms.update_stock_receipt",
	],
	"hourly_long": [
		"erpnext.stock.doctype.repost_item_valuation.repost_item_valuation.repost_entries",
		"erpnext.bulk_transaction.doctype.bulk_transaction_log.bulk_transaction_log.retry_failing_transaction",
	],
	"daily": [
		"erpnext.support.doctype.issue.issue.auto_close_tickets",
		"erpnext.crm.doctype.opportunity.opportunity.auto_close_opportunity",
		"erpnext.controllers.accounts_controller.update_invoice_status",
		"erpnext.accounts.doctype.fiscal_year.fiscal_year.auto_create_fiscal_year",
		"erpnext.projects.doctype.task.task.set_tasks_as_overdue",
		# "erpnext.assets.doctype.asset.depreciation.post_depreciation_entries",
		"erpnext.stock.doctype.serial_no.serial_no.update_maintenance_status",
		"erpnext.buying.doctype.supplier_scorecard.supplier_scorecard.refresh_scorecards",
		"erpnext.setup.doctype.company.company.cache_companies_monthly_sales_history",
		"erpnext.assets.doctype.asset.asset.update_maintenance_status",
		"erpnext.assets.doctype.asset.asset.make_post_gl_entry",
		"erpnext.crm.doctype.contract.contract.update_status_for_contracts",
		"erpnext.projects.doctype.project.project.update_project_sales_billing",
		"erpnext.projects.doctype.project.project.send_project_status_email_to_users",
		"erpnext.quality_management.doctype.quality_review.quality_review.review",
		"erpnext.support.doctype.service_level_agreement.service_level_agreement.check_agreement_status",
		"erpnext.crm.doctype.email_campaign.email_campaign.send_email_to_leads_or_contacts",
		"erpnext.crm.doctype.email_campaign.email_campaign.set_email_campaign_status",
		"erpnext.selling.doctype.quotation.quotation.set_expired_status",
		"erpnext.buying.doctype.supplier_quotation.supplier_quotation.set_expired_status",
		"erpnext.accounts.doctype.process_statement_of_accounts.process_statement_of_accounts.send_auto_email",
		"erpnext.accounts.utils.auto_create_exchange_rate_revaluation_daily",
        "erpnext.setup.doctype.currency_exchange.currency_exchange.fetch_month_rate",
        "erpnext.controllers.foms.update_foms_supplier",
        "erpnext.controllers.foms.update_foms_customer",
        "erpnext.controllers.foms.update_foms_sales_order",
        "erpnext.controllers.foms.get_raw_material",
        "erpnext.controllers.foms.get_products",
        "erpnext.controllers.foms.get_recipe",
        "erpnext.controllers.foms.get_packaging",
		"erpnext.stock.doctype.scrap_request.scrap_request.collect_expired_items",
		"erpnext.stock.doctype.scrap_request.scrap_request.collect_expired_product",
        "erpnext.ai_agent.doctype.email_invoice.email_invoice.pull_erp_po",
        "erpnext.controllers.foms.daily_update_batch_status",
        "erpnext.controllers.foms.notify_late_sync_foms_and_work_order"
	],
	"weekly": [
		"erpnext.accounts.utils.auto_create_exchange_rate_revaluation_weekly",
	],
	"daily_long": [
		"erpnext.gp_erp.doctype.account_balance_snapshot.account_balance_snapshot.rebuild_account_balance_snapshots",
		"erpnext.accounts.doctype.subscription.subscription.process_all",
		"erpnext.setup.doctype.email_digest.email_digest.send",
		"erpnext.manufacturing.doctype.bom_update_tool.bom_update_tool.auto_update_latest_price_in_all_boms",
		"erpnext.loan_management.doctype.process_loan_security_shortfall.process_loan_security_shortfall.create_process_loan_security_shortfall",
		"erpnext.loan_management.doctype.process_loan_interest_accrual.process_loan_interest_accrual.process_loan_interest_accrual_for_term_loans",
		"erpnext.crm.utils.open_leads_opportunities_based_on_todays_event",
	],
	"monthly_long": [
		"erpnext.accounts.deferred_revenue.process_deferred_accounting",
		"erpnext.loan_management.doctype.process_loan_interest_accrual.process_loan_interest_accrual.process_loan_interest_accrual_for_demand_loans",
	],
    "monthly": [
		"erpnext.assets.doctype.asset.depreciation.post_depreciation_entries",
        "erpnext.controllers.erp.trial_balance_different_issue",
        "erpnext.gp_erp.notification.raw_material_more_than_1_year.raw_material_more_than_1_year.notify_raw_material_more_than_1_year",
	]
}

email_brand_image = "assets/erpnext/images/erpnext-logo.jpg"

default_mail_footer = f"""
	<span>
		Sent via
		<a class="text-muted" href="{local.conf.siteurl or "https://erp.greenphyto.com"}" target="_blank">
			{local.conf.hostname or "erp.greenphyto.com"} 
		</a>
	</span>
"""

get_translated_dict = {
	("doctype", "Global Defaults"): "frappe.geo.country_info.get_translated_dict"
}

bot_parsers = [
	"erpnext.utilities.bot.FindItemBot",
]

get_site_info = "erpnext.utilities.get_site_info"

payment_gateway_enabled = "erpnext.accounts.utils.create_payment_gateway_account"

communication_doctypes = ["Customer", "Supplier"]

advance_payment_doctypes = ["Sales Order", "Purchase Order"]

invoice_doctypes = ["Sales Invoice", "Purchase Invoice"]

period_closing_doctypes = [
	"Sales Invoice",
	"Purchase Invoice",
	"Journal Entry",
	"Bank Clearance",
	"Asset",
	"Stock Entry",
]

bank_reconciliation_doctypes = [
	"Payment Entry",
	"Journal Entry",
	"Purchase Invoice",
	"Sales Invoice",
	"Loan Repayment",
	"Loan Disbursement",
]

accounting_dimension_doctypes = [
	"GL Entry",
	"Payment Ledger Entry",
	"Sales Invoice",
	"Purchase Invoice",
	"Payment Entry",
	"Asset",
	"Stock Entry",
	"Budget",
	"Delivery Note",
	"Sales Invoice Item",
	"Purchase Invoice Item",
	"Purchase Order Item",
	"Journal Entry Account",
	"Material Request Item",
	"Delivery Note Item",
	"Purchase Receipt Item",
	"Stock Entry Detail",
	"Payment Entry Deduction",
	"Sales Taxes and Charges",
	"Purchase Taxes and Charges",
	"Shipping Rule",
	"Landed Cost Item",
	"Asset Value Adjustment",
	"Asset Repair",
	"Asset Capitalization",
	"Loyalty Program",
	"Stock Reconciliation",
	"POS Profile",
	"Opening Invoice Creation Tool",
	"Opening Invoice Creation Tool Item",
	"Subscription",
	"Subscription Plan",
	"POS Invoice",
	"POS Invoice Item",
	"Purchase Order",
	"Purchase Receipt",
	"Sales Order",
	"Subcontracting Order",
	"Subcontracting Order Item",
	"Subcontracting Receipt",
	"Subcontracting Receipt Item",
]

# get matching queries for Bank Reconciliation
get_matching_queries = (
	"erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.get_matching_queries"
)

regional_overrides = {
	"France": {
		"erpnext.tests.test_regional.test_method": "erpnext.regional.france.utils.test_method"
	},
	"United Arab Emirates": {
		"erpnext.controllers.taxes_and_totals.update_itemised_tax_data": "erpnext.regional.united_arab_emirates.utils.update_itemised_tax_data",
		"erpnext.accounts.doctype.purchase_invoice.purchase_invoice.make_regional_gl_entries": "erpnext.regional.united_arab_emirates.utils.make_regional_gl_entries",
	},
	"Saudi Arabia": {
		"erpnext.controllers.taxes_and_totals.update_itemised_tax_data": "erpnext.regional.united_arab_emirates.utils.update_itemised_tax_data"
	},
	"Italy": {
		"erpnext.controllers.taxes_and_totals.update_itemised_tax_data": "erpnext.regional.italy.utils.update_itemised_tax_data",
		"erpnext.controllers.accounts_controller.validate_regional": "erpnext.regional.italy.utils.sales_invoice_validate",
	},
}
user_privacy_documents = [
	{
		"doctype": "Lead",
		"match_field": "email_id",
		"personal_fields": ["phone", "mobile_no", "fax", "website", "lead_name"],
	},
	{
		"doctype": "Opportunity",
		"match_field": "contact_email",
		"personal_fields": ["contact_mobile", "contact_display", "customer_name"],
	},
]

# ERPNext doctypes for Global Search
global_search_doctypes = {
	"Default": [
		{"doctype": "Customer", "index": 0},
		{"doctype": "Supplier", "index": 1},
		{"doctype": "Item", "index": 2},
		{"doctype": "Warehouse", "index": 3},
		{"doctype": "Account", "index": 4},
		{"doctype": "Employee", "index": 5},
		{"doctype": "BOM", "index": 6},
		{"doctype": "Sales Invoice", "index": 7},
		{"doctype": "Sales Order", "index": 8},
		{"doctype": "Quotation", "index": 9},
		{"doctype": "Work Order", "index": 10},
		{"doctype": "Purchase Order", "index": 11},
		{"doctype": "Purchase Receipt", "index": 12},
		{"doctype": "Purchase Invoice", "index": 13},
		{"doctype": "Delivery Note", "index": 14},
		{"doctype": "Stock Entry", "index": 15},
		{"doctype": "Material Request", "index": 16},
		{"doctype": "Delivery Trip", "index": 17},
		{"doctype": "Pick List", "index": 18},
        {"doctype": "Journal Entry", "index": 19},
		{"doctype": "Payment Entry", "index": 22},
		{"doctype": "Lead", "index": 23},
		{"doctype": "Opportunity", "index": 24},
		{"doctype": "Item Price", "index": 25},
		{"doctype": "Purchase Taxes and Charges Template", "index": 26},
		{"doctype": "Sales Taxes and Charges", "index": 27},
		{"doctype": "Asset", "index": 28},
		{"doctype": "Project", "index": 29},
		{"doctype": "Task", "index": 30},
		{"doctype": "Timesheet", "index": 31},
		{"doctype": "Issue", "index": 32},
		{"doctype": "Serial No", "index": 33},
		{"doctype": "Batch", "index": 34},
		{"doctype": "Branch", "index": 35},
		{"doctype": "Department", "index": 36},
		{"doctype": "Designation", "index": 38},
		{"doctype": "Loan", "index": 44},
		{"doctype": "Maintenance Schedule", "index": 45},
		{"doctype": "Maintenance Visit", "index": 46},
		{"doctype": "Warranty Claim", "index": 47},
	],
}

additional_timeline_content = {
	"*": ["erpnext.telephony.doctype.call_log.call_log.get_linked_call_logs"]
}

jinja = {
	"methods": [
        "erpnext.assets.utils.get_qrcode",
        "erpnext.accounts.utils.get_barcode"
	]
}

quick_entry_js = {
    "Item": [
        "assets/erpnext/js/quick_entry/item_quick_entry.js"
	]
}

validate_workflow = {
    "Material Request": "erpnext.stock.doctype.material_request.material_request.validate_purchase_request"
}

sync_log_method = {
    1:"erpnext.controllers.foms._update_foms_supplier",
    2:"erpnext.controllers.foms._update_foms_customer",
    3:"erpnext.controllers.foms._update_warehouse",
    4:"erpnext.controllers.foms._update_stock_receipt",
    5:"erpnext.controllers.foms._update_foms_sales_order",
    6:"erpnext.controllers.foms._update_foms_stock_recon",
    7:"erpnext.controllers.foms._update_foms_scrap_request",
    8:"erpnext.controllers.foms._update_foms_department",
    9:"erpnext.controllers.foms._sync_delivery_note2",
    10:"erpnext.controllers.foms._update_foms_forecast",
    11:"erpnext.controllers.foms.update_stock_entry",
    12:"erpnext.controllers.foms._update_raw_material_status",
    13:"erpnext.controllers.foms._update_foms_item"
}

get_email_default = "erpnext.controllers.email.get_last_email_default"

override_whitelisted_methods = {
    "frappe.utils.print_format.download_pdf": "erpnext.controllers.pdf_utils.download_pdf_with_pagenum"
}

custom_export_report = {
    "Balance Sheet": "erpnext.accounts.report.balance_sheet_v2.balance_sheet_v2.add_formulas",
    "Profit and Loss Statement": "erpnext.accounts.report.balance_sheet_v2.balance_sheet_v2.add_formulas",
    "Consolidated Financial Statement": "erpnext.accounts.report.balance_sheet_v2.balance_sheet_v2.add_formulas",
    "Balance Sheet Greenphyto": "erpnext.accounts.report.balance_sheet_v2.balance_sheet_v2.add_formulas",
    "P&L Performance Review": "erpnext.gp_erp.report.p&l_performance_review.p&l_performance_review.add_borders",
}

has_permission = {
	"Supplier": "erpnext.buying.doctype.supplier.supplier.has_permission",
	"Customer": "erpnext.selling.doctype.customer.customer.has_permission",
    # "Material Request":"erpnext.stock.doctype.material_request.material_request.has_permission"
}

bypass_workflow_permission = {
    "Material Request": "erpnext.controllers.erp.control_bypass_workflow"
}

confirm_workflow_action_page = {
    "Material Request": "erpnext.stock.doctype.material_request.material_request.confirm_workflow_action_page"
}