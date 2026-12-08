// Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Part Number Settings', {
	refresh: function(frm) {
		frm.add_custom_button(__('Get Items'), () => {
			if (!frm.doc.company){
				frappe.throw("Company must be set!")
			}
			frappe.call({
				method:"load_items",
				doc:frm.doc,
				callback: function(r){
					frm.refresh();
					frm.dirty();
				}
			})
		})
		frm.add_custom_button(__('Get New Items'), () => {
			if (!frm.doc.company) {
				frappe.throw(__("Company must be set!"));
			}
			frappe.call({
				method: "get_new_items",
				doc: frm.doc,
				freeze: true,
				callback: function(r) {
					const items = r.message || [];
					if (!items.length) {
						frappe.msgprint(__("No new items found."));
						return;
					}
					show_new_items_dialog(frm, items);
				}
			});
		});
		frm.add_custom_button(__('Reordering Part Number'), () => {
			frappe.prompt([
				{fieldname: 'material_group', fieldtype: 'Link', label: __('Material Group'), reqd: 1, options: 'Material Group',
					onchange: function() {
						const d = this.layout;
						const mg = d.get_value('material_group');
						if (mg) {
							frappe.db.get_value('Material Group', mg, 'number_start').then(r => {
								d.set_value('start', r.message.number_start);
							});
						}
					}},
				{fieldname: 'start', fieldtype: 'Int', label: __('Start From'), description: __('Defaults to Material Group number start')}
			],
			function(v) {
				frappe.call({
					method: 'resequence_part_number',
					doc: frm.doc,
					args: {material_group: v.material_group, start: v.start},
					freeze: true,
					callback: function(r) {
						if (!r.message) return;
						frm.refresh();
						frm.dirty();
						frappe.show_alert({
							message: __('{0} rows in {1}, {2} changed ({3} - {4}). Save to apply.',
								[r.message.total, v.material_group, r.message.changed, r.message.start, r.message.end]),
							indicator: 'green'
						});
					}
				});
			},
			__('Resequence Part Number by Row Order'),
			__('Resequence')
			);
		});
		frm.add_custom_button(__('Edit All'), () => {
			frappe.prompt([
				{'fieldname': 'material_group', 'fieldtype': 'Link', 'label': 'Material Group', 'reqd': 1, "options":"Material Group"},
				{'fieldname': 'account_code', 'fieldtype': 'Link', 'label': 'Account Code', 'reqd': 1, "options":"Account"}
			],
			function(r){
				$.each(frm.doc.data_mapping, (i, d)=>{
					if (r.material_group==d.material_group){
						frappe.model.set_value(d.doctype, d.name, "account_code", r.account_code);
					}
				})
			},
			'Update all account code',
			'Submit'
			)
		})

		frm.set_query("account_code", "data_mapping", (doc)=>{
			return {
				filters:{
					company: doc.company
				}
			}
		})
	}
});

function show_new_items_dialog(frm, items) {
	const d = new frappe.ui.Dialog({
		title: __("New Items Not In Settings"),
		size: "extra-large",
		fields: [
			{
				fieldname: "items",
				fieldtype: "Table",
				cannot_add_rows: true,
				in_place_edit: false,
				data: items,
				get_data: () => items,
				fields: [
					{fieldname: "item_code", fieldtype: "Data", label: __("Item Code"), in_list_view: 1, read_only: 1, columns: 2},
					{fieldname: "item_name", fieldtype: "Data", label: __("Item Name"), in_list_view: 1, read_only: 1, columns: 3},
					{fieldname: "material_group", fieldtype: "Data", label: __("Material Group"), in_list_view: 1, read_only: 1, columns: 3},
					{fieldname: "material_number", fieldtype: "Data", label: __("Part Number"), in_list_view: 1, read_only: 1, columns: 1},
					{fieldname: "conflict_with", fieldtype: "Data", label: __("Same Part No. As"), in_list_view: 1, read_only: 1, columns: 2},
				],
			},
		],
		primary_action_label: __("Insert Selected"),
		primary_action: () => {
			const grid = d.fields_dict.items.grid;
			const selected = grid.get_selected_children();
			if (!selected.length) {
				frappe.msgprint(__("Select at least one item."));
				return;
			}
			frappe.call({
				method: "insert_new_items",
				doc: frm.doc,
				args: {items: selected.map(r => ({
					item_code: r.item_code,
					item_name: r.item_name,
					material_group: r.material_group,
					material_number: r.material_number,
				}))},
				freeze: true,
				callback: function() {
					d.hide();
					frm.refresh();
					frm.dirty();
				}
			});
		},
	});
	d.show();
	d.fields_dict.items.grid.df.data = items;
	d.fields_dict.items.grid.refresh();
}
