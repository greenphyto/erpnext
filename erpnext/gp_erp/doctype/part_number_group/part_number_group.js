// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Part Number Group', {
	item_default(frm) {
		frm.trigger('set_description');
	},
	packaging_size(frm) {
		frm.trigger('set_description');
	},
	pack_type(frm) {
		frm.trigger('set_description');
	},
	async set_description(frm) {
		let item_name = null;
		if (frm.doc.item_default) {
			const r = await frappe.db.get_value('Item', frm.doc.item_default, 'item_name');
			item_name = (r.message && r.message.item_name) || frm.doc.item_default;
		}
		const size = flt(frm.doc.packaging_size);
		const parts = [item_name, size ? String(size) + "g" : null, frm.doc.pack_type];
		frm.set_value('description', parts.filter(Boolean).join(' - '));
	},
});
