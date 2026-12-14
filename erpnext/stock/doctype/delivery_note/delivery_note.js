// Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
// License: GNU General Public License v3. See license.txt

{% include 'erpnext/selling/sales_common.js' %};

cur_frm.add_fetch('customer', 'tax_id', 'tax_id');

frappe.provide("erpnext.stock");
frappe.provide("erpnext.stock.delivery_note");
frappe.provide("erpnext.accounts.dimensions");

frappe.ui.form.on("Delivery Note", {
	setup: function(frm) {
		frm.custom_make_buttons = {
			'Packing Slip': 'Packing Slip',
			'Installation Note': 'Installation Note',
			'Sales Invoice': 'Sales Invoice',
			'Stock Entry': 'Return',
			'Shipment': 'Shipment'
		},
		frm.set_indicator_formatter('item_code',
			function(doc) {
				return (doc.docstatus==1 || doc.qty<=doc.actual_qty) ? "green" : "orange"
			})

		erpnext.queries.setup_queries(frm, "Warehouse", function() {
			return erpnext.queries.warehouse(frm.doc);
		});
		erpnext.queries.setup_warehouse_query(frm);

		frm.set_query('project', function(doc) {
			return {
				query: "erpnext.controllers.queries.get_project_name",
				filters: {
					'customer': doc.customer
				}
			}
		})

		frm.set_query('transporter', function() {
			return {
				filters: {
					'is_transporter': 1
				}
			}
		});

		frm.set_query('driver', function(doc) {
			return {
				filters: {
					'transporter': doc.transporter
				}
			}
		});


		frm.set_query('expense_account', 'items', function(doc, cdt, cdn) {
			if (erpnext.is_perpetual_inventory_enabled(doc.company)) {
				return {
					filters: {
						"report_type": "Profit and Loss",
						"company": doc.company,
						"is_group": 0
					}
				}
			}
		});

		frm.set_query('cost_center', 'items', function(doc, cdt, cdn) {
			if (erpnext.is_perpetual_inventory_enabled(doc.company)) {
				return {
					filters: {
						'company': doc.company,
						"is_group": 0
					}
				}
			}
		});

		frm.set_query('batch_no', 'items', function(doc, cdt, cdn) {
			var row = locals[cdt][cdn];
			return {
				query: "erpnext.controllers.queries.get_batch_no",
				filters: {
					'item_code': row.item_code,
					'posting_date': doc.posting_date || frappe.datetime.nowdate(),
					'posting_time': doc.posting_time || frappe.datetime.now_time(),
					'warehouse': row.warehouse,
					'is_salad_batch': 0
				}
			}
		});

		frm.set_query("uom", "items", function(doc, cdt, cdn) {
			var row = locals[cdt][cdn];
			if (!row.item_code) frappe.throw(__("Please select Item"));
			var args =  erpnext.queries.uom({
				"parent": row.item_code,
				"is_packaging": doc.non_package_item? 0 : 1
			})

			return args;
		});

		frm.set_df_property('packed_items', 'cannot_add_rows', true);
		frm.set_df_property('packed_items', 'cannot_delete_rows', true);
	},
	onload: (frm)=>{
		if (frm.is_new() && !frm.doc.set_warehouse){
			frappe.db.get_value("Company", frm.doc.company, "default_warehouse").then(r=>{
				frm.set_value("set_warehouse", r.message.default_warehouse || frappe.sys_defaults.default_selling_warehouse)
			});
		}
	},

	is_donation: function(frm){
		if (cint(frm.doc.is_donation)==0) return;
		frm.set_value("naming_series", 'DON-.YYYY.-.###');
		frappe.db.get_value("Company", frm.doc.company, ["donation_customer", "donation_account", "donation_warehouse"]).then(r=>{
			frm.set_value("customer", r.message.donation_customer);
			frm.set_value("set_warehouse", r.message.donation_warehouse);
			set_donation_expense(frm, r.message.donation_account);
		});
	},
	
	is_giveaway: function(frm){
		if (cint(frm.doc.is_giveaway)==0) return;
		frm.set_value("naming_series", 'GPO-.YYYY.-.###');
		frappe.db.get_value("Company", frm.doc.company, ["internal_staff_customer", "giveaway_account"]).then(r=>{
			frm.set_value("customer", r.message.internal_staff_customer)
			set_donation_expense(frm, r.message.giveaway_account);
		});
	},

	is_replacement: function(frm){
		if (cint(frm.doc.is_replacement)==0) return;
		frm.set_value("naming_series", 'DO-RPL-.YYYY.-.#####');
		frappe.db.get_value("Company", frm.doc.company, ["sales_replacement_account"]).then(r=>{
			set_donation_expense(frm, r.message.sales_replacement_account);
		});
	},

	is_marketing: function(frm){
		if (cint(frm.doc.is_marketing)==0) return;
		frm.set_value("naming_series", 'GPM-.YYYY.-.#####');
		frappe.db.get_value("Company", frm.doc.company, ["marketing_customer", "marketing_delivery_account"]).then(r=>{
			frm.set_value("customer", r.message.marketing_customer);
			set_donation_expense(frm, r.message.marketing_delivery_account);
		});
	},

	is_production: function(frm){
		if (cint(frm.doc.is_production)==0) return;
		frm.set_value("naming_series", 'GPP-.YYYY.-.#####');
		frappe.db.get_value("Company", frm.doc.company, ["production_customer", "production_delivery_account"]).then(r=>{
			frm.set_value("customer", r.message.production_customer);
			set_donation_expense(frm, r.message.production_delivery_account);
		});
	},

	is_lazada_order: function(frm){
		if (cint(frm.doc.is_lazada_order)==0) return;
		frm.set_value("naming_series", "LAZ-.YYYY.-.#####");
		frappe.db.get_single_value("Lazada Settings", "lazada_customer").then(customer=>{
			if (customer) frm.set_value("customer", customer);
		});
		frappe.db.get_single_value("Lazada Settings", "default_warehouse").then(warehouse=>{
			if (warehouse) frm.set_value("set_target_warehouse", warehouse);
		});
	},

	is_pledge: function(frm){
		if (cint(frm.doc.is_pledge)==0) return;
		frm.set_value("naming_series", 'PON-.YYYY.-.#####');
		frappe.db.get_value("Company", frm.doc.company, ["donor_customer", "donor_delivery_account"]).then(r=>{
			frm.set_value("customer", r.message.donor_customer);
			set_donation_expense(frm, r.message.donor_delivery_account);
		});
	},

	print_without_amount: function(frm) {
		erpnext.stock.delivery_note.set_print_hide(frm.doc);
	},

	refresh: function(frm) {
		if (frm.doc.docstatus === 1 && frm.doc.is_return === 1 && frm.doc.doctype == "Delivery Note") {
			frm.add_custom_button(__('Credit Note'), function() {
				frappe.model.open_mapped_doc({
					method: "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_invoice",
					frm: cur_frm,
				})
			}, __('Create'));
			frm.page.set_inner_btn_group_as_primary(__('Create'));
		}

		if (frm.doc.docstatus == 1 && !frm.doc.inter_company_reference && frm.doc.doctype == "Delivery Note") {
			let internal = me.frm.doc.is_internal_customer;
			if (internal) {
				let button_label = (me.frm.doc.company === me.frm.doc.represents_company) ? "Internal Purchase Receipt" :
					"Inter Company Purchase Receipt";

				me.frm.add_custom_button(button_label, function() {
					frappe.model.open_mapped_doc({
						method: 'erpnext.stock.doctype.delivery_note.delivery_note.make_inter_company_purchase_receipt',
						frm: frm,
					});
				}, __('Create'));
			}
		}

		if(frm.doc.docstatus === 1 && frm.doc.status !== 'Closed' && flt(frm.doc.per_billed, 6) < 100) {
			frm.add_custom_button(__('Quantity'), () => {
				erpnext.utils.do_update_child_items({
					frm: frm,
					update: "qty"
				})
			}, __("Update Items"));

			frm.add_custom_button(__('Batch'), () => {
				erpnext.utils.do_update_child_items({
					frm: frm,
					update: "batch"
				})
			}, __("Update Items"));
		}
		
		erpnext.add_image_slide(frm)

		// if (!frm.is_new() && frm.doc.items && frm.doc.items.length) {
		// 	frm.events.render_salad_items(frm);
		// }
	},

	render_salad_items: function(frm) {
		frappe.call({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.get_dn_salad_items_with_availability",
			args: { delivery_note: frm.doc.name },
			callback: function(r) {
				if (!r.message || !r.message.length) {
					frm.fields_dict.salad_items.$wrapper.html("");
					return;
				}
				let rows = r.message;
				let html = `<table class="table table-bordered table-condensed" style="font-size:12px;">
					<thead>
						<tr style="background:#f7f7f7;">
							<th>Parent Item</th>
							<th>Child Item</th>
							<th>Item Name</th>
							<th>UOM</th>
							<th style="text-align:right;">Required Qty</th>
							<th style="text-align:right;">Available Qty</th>
							<th style="text-align:right;">Shortage</th>
							<th>Status</th>
						</tr>
					</thead><tbody>`;
				rows.forEach(function(d) {
					let is_short = d.shortage > 0;
					let row_style = is_short ? 'background:#fff0f0;' : '';
					let status = is_short
						? `<span class="text-danger"><b>Insufficient Stock</b></span>`
						: `<span class="text-success">OK</span>`;
					html += `<tr style="${row_style}">
						<td>${d.parent_item || ''}</td>
						<td>${d.item_code}</td>
						<td>${d.item_name}</td>
						<td>${d.uom}</td>
						<td style="text-align:right;">${d.required_qty}</td>
						<td style="text-align:right;">${d.available_qty}</td>
						<td style="text-align:right;color:${is_short ? 'red' : 'green'};">${is_short ? d.shortage : 0}</td>
						<td>${status}</td>
					</tr>`;
				});
				html += `</tbody></table>`;
				frm.fields_dict.salad_items.$wrapper.html(html);
			}
		});
	},
	is_return: function(frm){
		frm.set_value("naming_series", "DO-RET-.YYYY.-.###")
	}
});

erpnext.set_batch_no_readonly = function(frm) {
	if (!frappe.user.has_role('Logistic') || frappe.session.user == 'Administrator') {
		return;
	}

	if (frm.doc.docstatus!=0) return;

	Object.keys(frm.fields_dict).forEach(fieldname => {
		if (fieldname != 'items'){
			frm.set_df_property(fieldname, 'read_only', 1);
		} 
	});
    frm.refresh_field();

	$.each(frm.fields_dict.items.grid.docfields, function(i, field) {
		if (field.fieldname == 'batch_no') { 
			field.read_only = 0;
		}else{
			field.read_only = 1;
		}
	})
	frm.fields_dict.items.grid.cannot_add_rows = 1;
	frm.fields_dict.items.grid.reset_grid();
    frm.refresh_field('items');
}

frappe.ui.form.on("Delivery Note Item", {
	expense_account: function(frm, dt, dn) {
		var d = locals[dt][dn];
		frm.update_in_all_rows('items', 'expense_account', d.expense_account);
	},
	cost_center: function(frm, dt, dn) {
		var d = locals[dt][dn];
		frm.update_in_all_rows('items', 'cost_center', d.cost_center);
	}
});

frappe.ui.form.on("Delivery Note", {
    is_donation: (frm) => set_exclusive_logic(frm, "is_donation"),
    is_giveaway: (frm) => set_exclusive_logic(frm, "is_giveaway"),
    is_return: (frm) => set_exclusive_logic(frm, "is_return"),
    is_replacement: (frm) => set_exclusive_logic(frm, "is_replacement"),
    is_marketing: (frm) => set_exclusive_logic(frm, "is_marketing"),
    is_pledge: (frm) => set_exclusive_logic(frm, "is_pledge"),
});

function set_exclusive_logic(frm, changed_field) {
    const fields = [
        "is_donation",
        "is_giveaway",
        "is_return",
        "is_replacement",
        "is_marketing",
        "is_production",        
		"is_pledge",

    ];

	if (cint(frm.doc[changed_field])==0) return;

    fields.forEach(field => {
        if (field != changed_field && cint(frm.doc[field])==1) {
            frm.set_value(field, 0);
        }
    });
}

erpnext.stock.DeliveryNoteController = class DeliveryNoteController extends erpnext.selling.SellingController {
	setup(doc) {
		this.setup_posting_date_time_check();
		super.setup(doc);
		this.frm.make_methods = {
			'Delivery Trip': this.make_delivery_trip,
		};
	}
	mapping_selected_order(data){
		var me = this.frm;
		frappe.call({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_replacement",
			args: {
				source_list: data,
				target_doc: this.frm.doc
			},
			callback(r) {
				if (r.message) {
					// map ke frontend lagi kalau perlu
					frappe.model.sync(r.message);
					me.refresh()
					frappe.set_route("Form", "Delivery Note", r.message.name);
					frappe.show_alert("Done mapping");
				}
				frappe.dom.unfreeze();
			}
		});
		frappe.dom.unfreeze();
	}
	refresh(doc, dt, dn) {
		var me = this;
		super.refresh();
		if ((!doc.is_return) && (doc.status!="Closed" || this.frm.is_new())) {
			if (this.frm.doc.docstatus===0) {
				this.frm.add_custom_button(__('Sales Order'),
					function() {
						if (!me.frm.doc.customer) {
							frappe.throw({
								title: __("Mandatory"),
								message: __("Please Select a Customer")
							});
						}
						erpnext.utils.map_current_doc({
							method: "erpnext.selling.doctype.sales_order.sales_order.make_delivery_note",
							source_doctype: "Sales Order",
							target: me.frm,
							setters: {
								customer: me.frm.doc.customer,
							},
							get_query_filters: {
								docstatus: 1,
								status: ["not in", ["Closed", "On Hold"]],
								per_delivered: ["<", 99.99],
								company: me.frm.doc.company,
								project: me.frm.doc.project || undefined,
							},
							// Rows from the Sales Order that are already in this
							// draft (by their Sales Order Item row name) are
							// skipped on the server side, so re-selecting the
							// same Sales Order only brings in the rows that are
							// still missing instead of blocking everything or
							// duplicating rows already brought in.
							skip_already_selected_check: true,
							args: {
								existing_so_details: (me.frm.doc.items || [])
									.filter((d) => d.so_detail)
									.map((d) => d.so_detail),
							},
						})
					}, __("Get Items From"));
			}
		}

		if (!doc.is_return && doc.status!="Closed" && doc.doctype == "Delivery Note") {
			if(doc.docstatus == 1) {
				this.frm.add_custom_button(__('Shipment'), function() {
					me.make_shipment() }, __('Create'));
			}

			if(flt(doc.per_installed, 2) < 100 && doc.docstatus==1)
				this.frm.add_custom_button(__('Installation Note'), function() {
					me.make_installation_note() }, __('Create'));

			if (doc.docstatus==1) {
				this.frm.add_custom_button(__('Sales Return'), function() {
					me.make_sales_return() }, __('Create'));
			}

			if(doc.docstatus==0 && !doc.__islocal) {
				this.frm.add_custom_button(__('Packing Slip'), function() {
					frappe.model.open_mapped_doc({
						method: "erpnext.stock.doctype.delivery_note.delivery_note.make_packing_slip",
						frm: me.frm
					}) }, __('Create'));

				}
				
				if (doc.docstatus == 0) {
					this.frm.add_custom_button(__('Create Replacement Qty'), function () {
		
						// mapping_method: "erpnext.stock.doctype.delivery_note.delivery_note.make_replacement_qty",
						erpnext.utils.load_data_from_report({
							title: "Select Sales Order",
							method: "erpnext.stock.doctype.delivery_note.delivery_note.load_returned_data",
							filters:[
								{fieldname:"customer", label:"Customer", fieldtype:"Link", options:"Customer", 
									get_query:()=>{
										return {
											filters:{
												disabled:0
											}
										}
									},
									reqd:1,
									description: "Select customer for current Delivery Note",
									default: me.frm.doc.customer,
								},
								{fieldname: "column_break1",fieldtype: "Column Break",oldfieldtype: "Column Break"},
								{fieldname:"item_code", label:"Item Code", fieldtype:"Link", options:"Item", 
									get_query:()=>{
										return {
											filters:{
												is_stock_item:1,
												item_group:"Products"
											}
										}
									}},
							],
							columns: [
								{fieldname:"so_number", label:"Sales Order", fieldtype:"Link", options:"Sales Order", width:"20"},
								{fieldname:"customer", label:"Customer", fieldtype:"Link", options:"Customer", default: me.frm.doc.customer, width:"30"},
								{fieldname:"item_code", label:"Item Code", fieldtype:"Link", options:"Item", width:"20"},
								{fieldname:"qty", label:"Qty", fieldtype:"Float", options:"", width:"10"},
								{fieldname:"returned_qty", label:"Return Qty", fieldtype:"Float", options:"", width:"10"},
								{fieldname:"repl_qty", label:"Repl. Qty (Sent)", fieldtype:"Float", options:"", width:"10"},
								{fieldname:"repl_approx_qty", label:"Repl. Qty (Approx)", fieldtype:"Float", options:"", width:"10"},
							],
							size:"extra-large",
							action: (filters, data) => {
								return new Promise((resolve, reject) => {
									if (!filters.customer) {
										alert("Customer must be set");
										return resolve(false);
									}

									if (data.length==0) {
										frappe.show_alert("Not item selected")
									} else {
										frappe.show_alert("Load data..");
										frappe.dom.freeze();
										me.frm.cscript.mapping_selected_order(data)
									}
									return resolve(true);
								});
							}
						})
					});
				}

				if (!doc.__islocal && doc.docstatus==1) {
					this.frm.page.set_inner_btn_group_as_primary(__('Create'));
				}
		}

		if (doc.doctype == "Delivery Note") {
			if (doc.docstatus > 0) {
				this.show_stock_ledger();
				if (erpnext.is_perpetual_inventory_enabled(doc.company)) {
					this.show_general_ledger();
				}
				if (this.frm.has_perm("submit") && doc.status !== "Closed") {
					me.frm.add_custom_button(__("Close"), function() { me.close_delivery_note() },
						__("Status"))
				}
			}

			if(doc.docstatus==1 && !doc.is_return && doc.status!="Closed" && flt(doc.per_billed) < 100) {
				// show Make Invoice button only if Delivery Note is not created from Sales Invoice
				var from_sales_invoice = false;
				from_sales_invoice = me.frm.doc.items.some(function(item) {
					return item.against_sales_invoice ? true : false;
				});

				if(!from_sales_invoice) {
					this.frm.add_custom_button(__('Sales Invoice'), function() { me.make_sales_invoice() },
						__('Create'));
				}
			}

			if(doc.docstatus==1 && doc.status === "Closed" && this.frm.has_perm("submit")) {
				this.frm.add_custom_button(__('Reopen'), function() { me.reopen_delivery_note() },
					__("Status"))
			}
			// erpnext.stock.delivery_note.set_print_hide(doc, dt, dn);

			if(doc.docstatus==1 && !doc.is_return && !doc.auto_repeat && doc.status!="Closed" && doc.doctype == "Delivery Note") {
				cur_frm.add_custom_button(__('Subscription'), function() {
					erpnext.utils.make_subscription(doc.doctype, doc.name)
				}, __('Create'))
			}
			me.frm.cscript.show_billed_amt();

			me.frm.set_query("item_code", "items", function(doc, cdt, cdn) {
				var row = locals[cdt][cdn];
				var filters = {"is_fixed_asset": 0}
				if (!me.frm.doc.non_package_item){
					filters['is_package_item']=1;
					filters['is_stock_item']=1;
				}
				return erpnext.queries.item(filters);
			})
		}
	}
	
	show_billed_amt(){
		const item_table = "items";
		var change = cint(this.frm.doc.is_return)==1;
		var table = this.frm.fields_dict[item_table];
		if (!table) return;
		var amt = table.grid.fields_map.billed_amt;
		var wh = table.grid.fields_map.warehouse;
		if (!amt) return;
		if (change){
			amt.in_list_view = 1;
			amt.columns = 1;
			wh.columns = 1;
		}else{
			amt.in_list_view = 0;
			amt.columns = 0;
			wh.columns = 2;
		}

		table.grid.reset_grid();
	}

	make_shipment() {
		frappe.model.open_mapped_doc({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_shipment",
			frm: this.frm
		})
	}

	make_sales_invoice() {
		frappe.model.open_mapped_doc({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_invoice",
			frm: this.frm
		})
	}

	make_installation_note() {
		frappe.model.open_mapped_doc({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_installation_note",
			frm: this.frm
		});
	}

	make_sales_return() {
		frappe.model.open_mapped_doc({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return",
			frm: this.frm
		})
	}

	make_delivery_trip() {
		frappe.model.open_mapped_doc({
			method: "erpnext.stock.doctype.delivery_note.delivery_note.make_delivery_trip",
			frm: cur_frm
		})
	}

	tc_name() {
		this.get_terms();
	}

	items_on_form_rendered(doc, grid_row) {
		erpnext.setup_serial_or_batch_no();
	}

	packed_items_on_form_rendered(doc, grid_row) {
		erpnext.setup_serial_or_batch_no();
	}

	close_delivery_note(doc){
		this.update_status("Closed")
	}

	reopen_delivery_note() {
		this.update_status("Submitted")
	}

	update_status(status) {
		var me = this;
		frappe.ui.form.is_saving = true;
		frappe.call({
			method:"erpnext.stock.doctype.delivery_note.delivery_note.update_delivery_note_status",
			args: {docname: me.frm.doc.name, status: status},
			callback: function(r){
				if(!r.exc)
					me.frm.reload_doc();
			},
			always: function(){
				frappe.ui.form.is_saving = false;
			}
		})
	}
};

	erpnext.utils.load_data_from_report = function(opts) {
	// this tools is used to select data on report format
	// opts parameters mandatory:
	// method (to download data), filters, columns, action (function to receive the items list)
	// optional:
	// title, size

	let full_data = [];
	let selected_indexes = [];

	// Build filter fields
	const filter_fields = opts.filters.map(df => {
		df.onchange = (e)=>{
			load_table();
		}
		return df
	});

	// Create dialog
	const dialog = new frappe.ui.Dialog({
		title: __(opts.title || "Select the Data"),
		fields: [
			// Filter Section
			{ fieldtype: 'Section Break', label: "Filter"},
			{ fieldtype: 'Column Break' },
			...filter_fields,
			{ fieldtype: 'Section Break' },
			{ fieldtype: 'Button', label: __('Apply Filters'), fieldname: '__apply_filters' },
			// Report Section
			{ fieldtype: 'Section Break', label: "Select data"},
			{ fieldtype: 'HTML', fieldname: 'table_area' },
			{ fieldtype: 'Section Break'},
			{
				fieldtype: 'HTML',
				fieldname: 'button_footer',
				options: `
					<div class="flex justify-between items-center" style="margin-top: 10px;">
					<button class="btn btn-default btn-xs" data-action="refresh">${__('Refresh')}</button>
					<button class="btn btn-primary btn-xs" data-action="get_items">${__('Get Items')}</button>
					</div>
				`
			}

		],
		size: opts.size || 'large'
	});

	// helper: ensure required filters are complete; optionally handle UI
	function ensure_required_filters(options = {}) {
		const { onClick = false, wrapper = null } = options;
		const required = (opts.filters || []).filter(df => df && df.reqd && !["Column Break", "Section Break"].includes(df.fieldtype));
		const missing = required.filter(df => {
			const val = dialog.get_value(df.fieldname);
			return (val === undefined || val === null || val === "");
		});
		if (!missing.length) return true;
		const first = missing[0];
		const which = (first && (first.label || first.fieldname)) ? (first.label || first.fieldname) : "customer";
		if (onClick) {
			frappe.msgprint(__("Select filter ") + which);
		}
		if (wrapper) {
			wrapper.innerHTML = `<div class="text-muted text-center" style="padding: 12px;">Select filter ${which}</div>`;
		}
		full_data = [];
		return false;
	}

	// Load or reload table
	async function load_table() {
		const wrapper = dialog.get_field('table_area').$wrapper.empty()[0];

		// gate: ensure all reqd filters are filled
		if (!ensure_required_filters({ wrapper })) {
			return; // do not load data from server until required filters are complete
		}

		const filters = {};
		opts.filters.forEach(f => {
			if (f.fieldtype==="Column Break" || f.fieldtype==="Section Break") return;
			filters[f.fieldname] = dialog.get_value(f.fieldname);
		});
		const res = await frappe.call({ method: opts.method, args: {filters:filters} });
		full_data = res.message || [];

		// Define columns
		const columns = [
			...opts.columns.map(c => ({
				id: c.fieldname,
				field: c.fieldname,
				name: c.fieldname,
				content: c.label,
				label: __(c.label),
				docfield: c,
				editable: false,
				width:c.width
			}))
		];


		// Map data
		const data = full_data

		// Render datatable fresh
		dialog.datatable = new frappe.DataTable(wrapper, {
			columns: columns,
			data: data,
			language: frappe.boot.lang,
			translations: frappe.utils.datatable.get_translations(),
			checkboxColumn: true,
			inlineFilters: true,
			// cellHeight: 35,
			direction: frappe.utils.is_rtl() ? "rtl" : "ltr",
			layout: 'fluid',
			events: {
				onCheckRow: () => {
					// const checked_items = get_checked_items();
					// console.log(checked_items)
				},
			}
		})
	}

	function get_checked_items(){
		const indexes = dialog.datatable.rowmanager.getCheckedRows();
		const items = indexes.map((i) => full_data[i]).filter((i) => i != undefined);
		return items.map((d) => d.name);
	}

	// Button bindings
	dialog.get_field('__apply_filters').$input.on('click', () => {
		selected_indexes = [];
		if (!ensure_required_filters({ onClick: true })) {
			return;
		}
		load_table();
	});
	dialog.get_field('button_footer').$wrapper
	.on('click', 'button[data-action=refresh]', () => {
		if (!ensure_required_filters({ onClick: true })) {
			return;
		}
		load_table();
	})
	.on('click', 'button[data-action=get_items]', () => {
		// ensure required filters are present before proceeding
		if (!ensure_required_filters({ onClick: true })) {
			return;
		}
		var rows = get_checked_items();
		var filters = dialog.get_values();
		opts.action(filters, rows).then(r=>{
			if (r) dialog.hide();
		});
	});

	// Init
	dialog.show();
	// initial render (will show message if required filters missing)
	load_table();
};




extend_cscript(cur_frm.cscript, new erpnext.stock.DeliveryNoteController({frm: cur_frm}));

frappe.ui.form.on('Delivery Note', {
	setup: function(frm) {
		if(frm.doc.company) {
			frm.trigger("unhide_account_head");
		}
	},

	company: function(frm) {
		frm.trigger("unhide_account_head");
		erpnext.accounts.dimensions.update_dimension(frm, frm.doctype);
	},

	unhide_account_head: function(frm) {
		// unhide expense_account and cost_center if perpetual inventory is enabled in the company
		var aii_enabled = erpnext.is_perpetual_inventory_enabled(frm.doc.company)
		frm.fields_dict["items"].grid.set_column_disp(["expense_account", "cost_center"], aii_enabled);
	}
})


erpnext.stock.delivery_note.set_print_hide = function(doc, cdt, cdn){
	var dn_fields = frappe.meta.docfield_map['Delivery Note'];
	var dn_item_fields = frappe.meta.docfield_map['Delivery Note Item'];
	var dn_fields_copy = dn_fields;
	var dn_item_fields_copy = dn_item_fields;
	if (doc.print_without_amount) {
		dn_fields['currency'].print_hide = 1;
		dn_item_fields['rate'].print_hide = 1;
		dn_item_fields['discount_percentage'].print_hide = 1;
		dn_item_fields['price_list_rate'].print_hide = 1;
		dn_item_fields['amount'].print_hide = 1;
		dn_item_fields['discount_amount'].print_hide = 1;
		dn_fields['taxes'].print_hide = 1;
	} else {
		if (dn_fields_copy['currency'].print_hide != 1)
			dn_fields['currency'].print_hide = 0;
		if (dn_item_fields_copy['rate'].print_hide != 1)
			dn_item_fields['rate'].print_hide = 0;
		if (dn_item_fields_copy['amount'].print_hide != 1)
			dn_item_fields['amount'].print_hide = 0;
		if (dn_item_fields_copy['discount_amount'].print_hide != 1)
			dn_item_fields['discount_amount'].print_hide = 0;
		if (dn_fields_copy['taxes'].print_hide != 1)
			dn_fields['taxes'].print_hide = 0;
	}
}


frappe.tour['Delivery Note'] = [
	{
		fieldname: "customer",
		title: __("Customer"),
		description: __("This field is used to set the 'Customer'.")
	},
	{
		fieldname: "items",
		title: __("Items"),
		description: __("This table is used to set details about the 'Item', 'Qty', 'Basic Rate', etc.") + " " +
		__("Different 'Source Warehouse' and 'Target Warehouse' can be set for each row.")
	},
	{
		fieldname: "set_posting_time",
		title: __("Edit Posting Date and Time"),
		description: __("This option can be checked to edit the 'Posting Date' and 'Posting Time' fields.")
	}
]

cur_frm.cscript['set_cost_center'] = function(frm, cdt, cdn, field_account="expense_account"){
	if (frm.doc.doctype !== "Delivery Note") return Promise.resolve();
	var d = locals[cdt][cdn];
	return new Promise((resolve)=>{
		if (d[field_account]){
			erpnext.utils.get_cost_center(d[field_account], frm.doc.company).then(r=>{
				frappe.model.set_value(cdt,cdn,"cost_center", r.value);
			})
		}else{
			frappe.model.set_value(cdt,cdn,"cost_center", "");
			resolve()
		}
	})
}

frappe.ui.form.on("Delivery Note Item", {
	expense_account: function(frm,cdt,cdn){
		if (frm.doc.doctype !== "Delivery Note") return;
		frm.cscript.set_cost_center(frm, cdt,cdn);
	}
})

frappe.ui.form.on("Sales Taxes and Charges", {
	account_head: function(frm,cdt,cdn){
		if (frm.doc.doctype !== "Delivery Note") return;
		frm.cscript.set_cost_center(frm, cdt,cdn,"account_head");
	}
})

function set_donation_expense(frm, account){
	$.each(frm.doc.items, (i, r)=>{
		frappe.model.set_value(r.doctype, r.name, "expense_account", account);
	});
	frm.refresh_field("items");
}

erpnext.add_image_slide = function(frm){
	var content = $(`
	<div id="splide" class="splide">
        <div class="splide__track">
            <ul class="splide__list">
            </ul>
        </div>
    </div>
	<div class="custom-arrows">
        <button id="prev-slide">&#9665;</button>
        <button id="next-slide">&#9655;</button>
    </div>
	`)

	if (is_null(frm.doc.attachment)){
		return
	}

	$.each(frm.doc.attachment.split(";"), (i, v)=>{
		content.find(".splide__list").append(`
			<li class="splide__slide">
				<img src="${v}">
			</li>
		`)
	})

	var wrapper = frm.fields_dict.attachment_preview.$wrapper;
	wrapper.empty();
	wrapper.append(content);
	frm.slide_image = new erpnext.splide('#splide', {
		type: 'loop',
		autoplay: true,
		interval: 3000,
		perPage: 1,
		arrows: false
	}).mount();

	document.getElementById('prev-slide').addEventListener('click', function() {
		frm.slide_image.go('<');
	});
	
	document.getElementById('next-slide').addEventListener('click', function() {
		frm.slide_image.go('>');
	});
}

erpnext.utils.do_update_child_items = function(opts) {
	const frm = opts.frm;
	const cannot_add_row = 1
	const child_docname = "items";
	const child_meta = frappe.get_meta("Delivery Note Item");
	const get_precision = (fieldname) => child_meta.fields.find(f => f.fieldname == fieldname).precision;

	var item_query = function() {
		let filters;
		filters = {"is_stock_item": 0};
		return {
			query: "erpnext.controllers.queries.item_query",
			filters: filters
		};
	}

	if (opts.item_query){
		item_query = opts.item_query;
	}

	this.data = [];
	const fields = [{
		fieldtype:'Data',
		fieldname:"docname",
		read_only: 1,
		hidden: 1,
	}, {
		fieldtype:'Link',
		fieldname:"item_code",
		options: 'Item',
		in_list_view: 1,
		read_only: 1,
		disabled: 0,
		label: __('Item Code'),
		get_query: item_query,
		columns:2
	}, {
		fieldtype:'Link',
		fieldname:'uom',
		options: 'UOM',
		read_only: 1,
		label: __('UOM'),
		in_list_view: 1,
		columns:2
	}]
	
	if (opts.update == "qty"){
		var new_fields = [{
				fieldtype:'Float',
				fieldname:"qty",
				default: 0,
				read_only: 1,
				in_list_view: 1,
				label: __('Qty'),
				precision: get_precision("qty")
			}, {
				fieldtype:'Float',
				fieldname:"new_qty",
				default: 0,
				read_only: 0,
				in_list_view: 1,
				label: __('New Qty'),
				precision: get_precision("qty"),
				onchange: (el, grid)=>{
					grid.doc.return_qty = flt(grid.doc.qty) - flt(grid.doc.new_qty);
					grid.refresh();
				}
			}, {
				fieldtype:'Float',
				fieldname:"return_qty",
				options: "",
				default: 0,
				read_only: 1,
				in_list_view: 1,
				label: __('Qty Change'),
				precision: get_precision("qty")
			}] 
		fields.push(...new_fields);
	} else {
		var new_fields = [{
			fieldtype:'Link',
			fieldname:"warehouse",
			options: "Warehouse",
			default: 0,
			read_only: 1,
			in_list_view: 1,
			label: __('Warehouse'),
			columns:2
		},
		{
			fieldtype:'Link',
			fieldname:"batch_no",
			options: "Batch",
			default: 0,
			read_only: 0,
			in_list_view: 1,
			label: __('Batch'),
			columns:2,
			reqd:1,
			get_query:function(item){
				let filters = {
					'item_code': item.item_code,
					'posting_date': frm.doc.posting_date || frappe.datetime.nowdate(),
					'posting_time': frm.doc.posting_time || frappe.datetime.now_time(),
				}
	
				// if (doc.is_return) {
				// 	filters["is_return"] = 1;
				// }
	
				if (item.warehouse) filters["warehouse"] = item.warehouse;
	
				return {
					query : "erpnext.controllers.queries.get_batch_no",
					filters: filters
				}
			},
			change: function(){
				var grid = this.grid_row;
				frappe.db.get_value("Batch", this.value, "foms_lot_id").then(r=>{
					grid.doc.foms_lot_name = r.message.foms_lot_id;
					grid.refresh();
				})
			}
		},
		{
			fieldtype:'Data',
			fieldname:"foms_lot_name",
			default: 0,
			read_only: 1,
			fetch_from: "batch_no.foms_lot_id",
			in_list_view: 1,
			label: __('FOMS Lot Name'),
			columns:2
		}]
		fields.push(...new_fields);
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Update Items"),
		fields: [
			{
				fieldname: "trans_items",
				fieldtype: "Table",
				label: "Items",
				cannot_add_rows: cannot_add_row,
				in_place_edit: false,
				reqd: 1,
				data: this.data,
				get_data: () => {
					return this.data;
				},
				fields: fields
			},
		],
		primary_action: function() {
			const trans_items = this.get_values()["trans_items"].filter((item) => !!item.item_code);
			if (opts.update=="qty"){
				$.each(trans_items, (i, row)=>{
					if (row.new_qty < 0){
						frappe.throw(`Row ${row.idx + 1}, New Qty cannot be negative`)
						return
					}
				})
			}
			else{
				$.each(trans_items, (i, row)=>{
					if (!row.batch_no){
						frappe.throw(`Row ${row.idx}, <b>Batch</b> can't be empty.`)
						return
					}
				})
			}
			frappe.call({
				method: 'update_items',
				doc:frm.doc,
				freeze: true,
				args: {
					"types": opts.update,
					'data': trans_items,
				},
				callback: function() {
					frm.reload_doc();
				}
			});
			this.hide();
			refresh_field("items");
		},
		size:"extra-large",
		primary_action_label: __('Update')
	});

	// console.log(dialog)

	frm.doc[child_docname].forEach(d => {
		dialog.fields_dict.trans_items.df.data.push({
			"docname": d.name,
			"name": d.name,
			"item_code": d.item_code,
			"qty": d.qty,
			"new_qty": d.qty,
			"return_qty": 0,
			"rate": d.rate,
			"uom": d.uom,
			"warehouse": d.warehouse,
			"batch_no": d.batch_no,
			"foms_lot_name": d.foms_lot_name,
		});
		this.data = dialog.fields_dict.trans_items.df.data;
		dialog.fields_dict.trans_items.grid.refresh();
	})
	dialog.show();
}
