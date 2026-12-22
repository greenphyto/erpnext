// Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Scrap Request', {
	refresh: function(frm) {
		frm.set_query("batch", "items", (doc, cdt,cdn)=>{
			var d = locals[cdt][cdn];

			if (!d.item_code){
				frappe.throw(__("Please select Item."))
			}
			return {
				filters:{
					item:d.item_code
				},
				query:"erpnext.gp_erp.doctype.scrap_request.scrap_request.get_batch_numbers"
			}
		})
		frm.set_query("item_code", "items", (doc, cdt,cdn)=>{
			return {
				filters:{
					is_stock_item:1,
					is_fixed_asset:0,
					item_group:['!=', "Products"]
				}
			}
		})

		frm.set_query("expense_account", "items", function (frm) {
			if (!frm.doc.company){
				frappe.throw("Please set company!")
			}

            return {
                filters: {
                    company: frm.doc.company,
                    is_group: 0
                }
            };
        });
	}
});

frappe.ui.form.on('Scrap Items', {
	item_code: function(frm,cdt,cdn){
		frappe.model.set_value(cdt,cdn, "batch", "");
		frappe.model.set_value(cdt,cdn, "cur_qty", "");
		frappe.model.set_value(cdt,cdn, "uom", "");
		frm.cscript.add_expense_account(frm, cdt, cdn);
	},
	batch: function(frm,cdt,cdn){
		var row = locals[cdt][cdn];
		if (row.batch) {
			frappe.call({
				method: "erpnext.gp_erp.doctype.scrap_request.scrap_request.get_current_batch_qty",
				args: {batch: row.batch},
				callback: function(r) {
					frappe.model.set_value(cdt, cdn, "cur_qty", r.message || 0);
				}
			});
		}
	}
})

$.extend(cur_frm.cscript, {
	add_expense_account: function(frm,cdt,cdn){
		var d = locals[cdt][cdn];
		if(d.item_code && frm.doc.company){
			frappe.call({
				method:"erpnext.gp_erp.doctype.scrap_request.scrap_request.get_scrap_account",
				args: {
					item_group: d.item_group,
					company: frm.doc.company,
					item_code: d.item_code
				},
				callback: (r)=>{
					frappe.model.set_value(cdt, cdn, "expense_account", r.message);
				}
			})
		}else{
			frappe.model.set_value(cdt, cdn, "expense_account", "");
		}
		
	}
})