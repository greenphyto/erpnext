// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and Contributors
// License: GNU General Public License v3. See license.txt
{% include 'erpnext/stock/doctype/delivery_note/delivery_note.js' %};


cur_frm.cscript.tax_table = "Sales Taxes and Charges";
cur_frm.email_field = "contact_email";

cur_frm.add_fetch("customer", "tax_id", "tax_id");

frappe.provide("erpnext.stock");
frappe.provide("erpnext.stock.consignment_order");
frappe.provide("erpnext.accounts.dimensions");

if (!window.__consignment_order_script_loaded) {
	window.__consignment_order_script_loaded = true;

	var CO_HIDDEN_FIELDS = [
	"is_return",
	"return_against",
	"issue_credit_note",
	"is_donation",
	"is_giveaway",
	"is_replacement",
	"replacement_reason_section",
	"replacement_reason",
	"is_marketing",
	"is_production",
	"is_pledge",
	"donor_name",
	"organization_name",
	"organization_address",
	"rpl_creator",
	"delivery_completed_at",
	"delivery_completed_by",
	"signature_details_section",
	"signature",
	"attachment",
	"attachment_preview",
	"signature_by",
	"taken_at",
	"authorized_signature_section",
	"is_internal_customer",
	"represents_company",
	"inter_company_reference",
	"shipping_method_section",
	"shipping_rule",
	"mode_of_transport",
	"port_of_discharge",
	"port_of_loading",
	"carton_weight",
	"total_cartons",
	"non_package_item",
	"is_carton_order",
	"work_order",
	"transporter_info",
	"transporter",
	"driver",
	"lr_no",
	"vehicle_no",
	"transporter_name",
	"driver_name",
	"lr_date"
	];

frappe.ui.form.on("Consignment Order", {
	setup(frm) {
		frm.set_indicator_formatter("item_code", function (doc) {
			return doc.docstatus === 1 || doc.qty <= doc.actual_qty ? "green" : "orange";
		});

		erpnext.queries.setup_queries(frm, "Warehouse", function () {
			return erpnext.queries.warehouse(frm.doc);
		});
		erpnext.queries.setup_warehouse_query(frm);

		frm.set_query("project", function (doc) {
			return {
				query: "erpnext.controllers.queries.get_project_name",
				filters: {
					customer: doc.customer
				}
			};
		});

		frm.set_query("target_warehouse", "items", function () {
			return erpnext.queries.warehouse(frm.doc);
		});

		frm.set_query("expense_account", "items", function (doc) {
			if (erpnext.is_perpetual_inventory_enabled(doc.company)) {
				return {
					filters: {
						report_type: "Profit and Loss",
						company: doc.company,
						is_group: 0
					}
				};
			}
		});

		frm.set_query("cost_center", "items", function (doc) {
			if (erpnext.is_perpetual_inventory_enabled(doc.company)) {
				return {
					filters: {
						company: doc.company,
						is_group: 0
					}
				};
			}
		});
	},

	onload(frm) {
		if (frm.is_new() && !frm.doc.set_target_warehouse) {
			frm.set_value("set_target_warehouse", frappe.sys_defaults.default_warehouse || "");
		}
	},

	refresh(frm) {
		erpnext.stock.consignment_order.hide_unused_fields(frm);
		erpnext.stock.consignment_order.sync_target_warehouse(frm, false);
		erpnext.stock.consignment_order.set_print_hide(frm.doc);
		erpnext.stock.consignment_order.remove_dn_buttons(frm);
		erpnext.stock.consignment_order.add_back_consignment_button(frm);
		erpnext.stock.consignment_order.add_update_qty_button(frm);

		if (frm.fields_dict.items && frm.fields_dict.items.grid) {
			frm.fields_dict.items.grid.set_column_disp(["warehouse"], false);
			frm.fields_dict.items.grid.set_column_disp(["target_warehouse"], true);
		}

		if (frm.doc.docstatus == 1){
			frm.cscript.show_stock_ledger();
		}
	},

	set_target_warehouse(frm) {
		erpnext.stock.consignment_order.sync_target_warehouse(frm, true);
	},

	get_batch(frm) {
		erpnext.stock.consignment_order.fetch_batches(frm);
	},

	company(frm) {
		erpnext.accounts.dimensions.update_dimension(frm, frm.doctype);
		if (frm.doc.company && frm.doc.tc_name == null) {
			frappe.db.get_value("Company", frm.doc.company, "default_selling_terms").then((r) => {
				if (r.message && r.message.default_selling_terms && !frm.doc.tc_name) {
					frm.set_value("tc_name", r.message.default_selling_terms);
				}
			});
		}
	}
});

frappe.ui.form.on("Delivery Note Item", {
	warehouse(frm, cdt, cdn) {
		if (frm.doctype !== "Consignment Order") return;
		frappe.model.set_value(cdt, cdn, "warehouse", "");
	},

	target_warehouse(frm, cdt, cdn) {
		if (frm.doctype !== "Consignment Order") return;
		frappe.model.set_value(cdt, cdn, "warehouse", "");
	},

	expense_account(frm, cdt, cdn) {
		if (frm.doctype !== "Consignment Order") return;
		const d = locals[cdt][cdn];
		frm.update_in_all_rows("items", "expense_account", d.expense_account);
	},

	cost_center(frm, cdt, cdn) {
		if (frm.doctype !== "Consignment Order") return;
		const d = locals[cdt][cdn];
		frm.update_in_all_rows("items", "cost_center", d.cost_center);
	}
});

erpnext.stock.consignment_order.sync_target_warehouse = function (frm, force_update) {
	if (!frm.is_dirty()) return;
	
	if (!frm.doc.items || !frm.doc.set_target_warehouse) return;

	(frm.doc.items || []).forEach((row) => {
		if (force_update || !row.target_warehouse) {
			frappe.model.set_value(row.doctype, row.name, "target_warehouse", frm.doc.set_target_warehouse);
		}

		if (row.warehouse) {
			frappe.model.set_value(row.doctype, row.name, "warehouse", "");
		}
	});
};

erpnext.stock.consignment_order.fetch_batches = function (frm) {
	if (frm.doc.docstatus !== 0) {
		frappe.msgprint(__("Batches can only be fetched for a draft Consignment Order."));
		return;
	}

	if (!(frm.doc.items || []).length) {
		frappe.msgprint(__("Please add items before fetching batches."));
		return;
	}

	frappe.dom.freeze(__("Fetching batches..."));
	frm.call({
		doc: frm.doc,
		method: "fetch_batches",
	})
		.then((r) => {
			if (r && r.message) {
				frm.doc.items = r.message.items || [];
				frm.refresh_field("items");
				frm.dirty();
				frappe.show_alert({
					message: __("Batches fetched. Review and save to apply."),
					indicator: "green",
				});
			}
		})
		.always(() => {
			frappe.dom.unfreeze();
		});
};

erpnext.stock.consignment_order.hide_unused_fields = function (frm) {
	CO_HIDDEN_FIELDS.forEach((fieldname) => {
		if (frm.get_field(fieldname)) {
			frm.set_df_property(fieldname, "hidden", 1);
		}
	});
};

erpnext.stock.consignment_order.set_print_hide = function (doc) {
	const parent_map = frappe.meta.docfield_map[doc.doctype] || {};
	const item_map = frappe.meta.docfield_map["Delivery Note Item"] || {};

	if (!doc.print_without_amount) {
		if (parent_map.currency) parent_map.currency.print_hide = 0;
		if (parent_map.taxes) parent_map.taxes.print_hide = 0;
		if (item_map.rate) item_map.rate.print_hide = 0;
		if (item_map.discount_percentage) item_map.discount_percentage.print_hide = 0;
		if (item_map.price_list_rate) item_map.price_list_rate.print_hide = 0;
		if (item_map.amount) item_map.amount.print_hide = 0;
		if (item_map.discount_amount) item_map.discount_amount.print_hide = 0;
		return;
	}

	if (parent_map.currency) parent_map.currency.print_hide = 1;
	if (parent_map.taxes) parent_map.taxes.print_hide = 1;
	if (item_map.rate) item_map.rate.print_hide = 1;
	if (item_map.discount_percentage) item_map.discount_percentage.print_hide = 1;
	if (item_map.price_list_rate) item_map.price_list_rate.print_hide = 1;
	if (item_map.amount) item_map.amount.print_hide = 1;
	if (item_map.discount_amount) item_map.discount_amount.print_hide = 1;
};

erpnext.stock.consignment_order.remove_dn_buttons = function (frm) {
	const button_groups = {
		Create: [
			"Credit Note",
			"Internal Purchase Receipt",
			"Inter Company Purchase Receipt",
			"Shipment",
			"Installation Note",
			"Sales Return",
			"Packing Slip",
			"Create Replacement Qty",
			"Sales Invoice",
			"Delivery Trip"
		],
		"Get Items From": ["Sales Order"],
		"Update Items": ["Quantity", "Batch"],
		Status: ["Close", "Reopen"]
	};

	Object.keys(button_groups).forEach((group) => {
		(button_groups[group] || []).forEach((label) => {
			frm.remove_custom_button(__(label), __(group));
		});
	});

	frm.remove_custom_button(__("Subscription"));
};

erpnext.stock.consignment_order.add_back_consignment_button = function (frm) {
	frm.remove_custom_button(__("Back to Consignment"));

	const consignment_request =
		frm.doc.consignment_request ||
		((frm.doc.items || []).find((row) => row.against_consignment_request) || {}).against_consignment_request;

	if (!consignment_request) return;

	const btn = frm.add_custom_button(__("Back to Consignment"), function () {
		const route_to_consignment = frappe.set_route(
			"Form",
			"Consignment Request",
			consignment_request
		);

		Promise.resolve(route_to_consignment).then(() => {
			frappe.show_alert({
				message: __("Opened Consignment Request {0}", [consignment_request]),
				indicator: "green",
			});

			if (
				cur_frm
				&& cur_frm.doc
				&& cur_frm.doc.doctype === "Consignment Request"
				&& cur_frm.doc.name === consignment_request
			) {
				cur_frm.reload_doc();
			}
		});
	});
	btn.removeClass("btn-default").addClass("btn-warning");
};

erpnext.stock.consignment_order.add_update_qty_button = function (frm) {
	frm.remove_custom_button(__("Update Qty"));

	if (frm.doc.docstatus !== 1) return;

	frm.add_custom_button(__("Update Qty"), function () {
		erpnext.stock.consignment_order.show_update_qty_dialog(frm);
	});
};

erpnext.stock.consignment_order.show_update_qty_dialog = function (frm) {
	const data = (frm.doc.items || []).map((row) => ({
		name: row.name,
		item_code: row.item_code,
		warehouse: row.warehouse,
		target_warehouse: row.target_warehouse,
		batch_no: row.batch_no,
		uom: row.uom,
		qty: row.qty
	}));

	const dialog = new frappe.ui.Dialog({
		title: __("Update Qty"),
		size: "extra-large",
		fields: [
			{
				fieldname: "items",
				fieldtype: "Table",
				label: __("Items"),
				cannot_add_rows: true,
				cannot_delete_rows: true,
				in_place_edit: false,
				data: data,
				get_data: () => data,
				fields: [
					{
						fieldname: "item_code",
						fieldtype: "Link",
						options: "Item",
						label: __("Item"),
						in_list_view: 1,
						read_only: 1,
						columns: 3
					},
					{
						fieldname: "warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("Source Warehouse"),
						in_list_view: 1,
						read_only: 1,
						columns: 2
					},
					{
						fieldname: "target_warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("Target Warehouse"),
						in_list_view: 1,
						read_only: 1,
						columns: 2
					},
					{
						fieldname: "batch_no",
						fieldtype: "Link",
						options: "Batch",
						label: __("Batch"),
						in_list_view: 1,
						read_only: 1,
						columns: 2
					},
					{
						fieldname: "uom",
						fieldtype: "Link",
						options: "UOM",
						label: __("UOM"),
						in_list_view: 1,
						read_only: 1,
						columns: 1
					},
					{
						fieldname: "qty",
						fieldtype: "Float",
						label: __("New Qty"),
						in_list_view: 1,
						columns: 2
					}
				]
			}
		],
		primary_action_label: __("Update"),
		primary_action() {
			const rows = dialog.get_values().items || [];
			const changed = rows.filter((row) => {
				const original = (frm.doc.items || []).find((d) => d.name === row.name);
				return original && flt(row.qty) !== flt(original.qty);
			});

			if (!changed.length) {
				frappe.show_alert({ message: __("No qty changes to update."), indicator: "orange" });
				dialog.hide();
				return;
			}

			for (const row of changed) {
				if (flt(row.qty) < 0) {
					frappe.throw(__("Row with Item {0}: Qty cannot be negative", [row.item_code]));
				}
			}

			frappe.confirm(
				__("This will post new Stock Ledger entries for the qty change on {0} item(s). Continue?", [changed.length]),
				() => {
					frm.call({
						doc: frm.doc,
						method: "update_item_qty",
						args: {
							items: changed.map((row) => ({ name: row.name, qty: row.qty }))
						},
						freeze: true,
						freeze_message: __("Updating Qty...")
					}).then(() => {
						dialog.hide();
						frm.reload_doc();
					});
				}
			);
		}
	});

	dialog.show();
};

delete erpnext.stock.delivery_note.set_print_hide;

function init_consignment_order_controller() {
	erpnext.stock.ConsignmentOrderController = class ConsignmentOrderController extends erpnext.stock.DeliveryNoteController {
		setup() {
			this.setup_posting_date_time_check();
			super.setup();

			this.frm.set_query("contact_person", erpnext.queries.contact_query);
			this.frm.set_query("customer_address", erpnext.queries.address_query);
			this.frm.set_query("shipping_address_name", erpnext.queries.address_query);
			this.frm.set_query("dispatch_address_name", erpnext.queries.dispatch_address_query);

			if (this.frm.fields_dict.tc_name) {
				this.frm.set_query("tc_name", function () {
					return { filters: { selling: 1 } };
				});
			}
		}

		onload() {
			super.onload();
		}

		refresh(doc, dt, dn) {
			super.refresh(doc, dt, dn);
			erpnext.stock.consignment_order.hide_unused_fields(this.frm);
			erpnext.stock.consignment_order.sync_target_warehouse(this.frm, false);
			erpnext.stock.consignment_order.set_print_hide(this.frm.doc);
			erpnext.stock.consignment_order.remove_dn_buttons(this.frm);
			erpnext.stock.consignment_order.add_back_consignment_button(this.frm);
			erpnext.stock.consignment_order.add_update_qty_button(this.frm);

			if (this.frm.fields_dict.items && this.frm.fields_dict.items.grid) {
				this.frm.fields_dict.items.grid.set_column_disp(["warehouse"], false);
				this.frm.fields_dict.items.grid.set_column_disp(["target_warehouse"], true);
			}
		}

		tc_name() {
			this.get_terms();
		}

		customer() {
			const me = this;
			erpnext.utils.get_party_details(this.frm, null, null, function () {
				me.apply_price_list();
			});
		}

		customer_address() {
			erpnext.utils.get_address_display(this.frm, "customer_address");
			erpnext.utils.set_taxes_from_address(
				this.frm,
				"customer_address",
				"customer_address",
				"shipping_address_name"
			);
		}

		shipping_address_name() {
			erpnext.utils.get_address_display(this.frm, "shipping_address_name", "shipping_address");
			erpnext.utils.set_taxes_from_address(
				this.frm,
				"shipping_address_name",
				"customer_address",
				"shipping_address_name"
			);
		}

		dispatch_address_name() {
			erpnext.utils.get_address_display(this.frm, "dispatch_address_name", "dispatch_address");
		}
	};

	extend_cscript(cur_frm.cscript, new erpnext.stock.ConsignmentOrderController({ frm: cur_frm }));
}

init_consignment_order_controller();

}


frappe.set_route = function () {
	return new Promise(resolve => {
	frappe.router.set_route.apply(frappe.router, arguments);
	resolve();
	});
};