// Replaces the standard "fetch items via map_current_doc" handler on
// `delivery_note` change with the GP whitelisted `fetch_delivery_note`
// method (also pulls shipper/importer/address details, not just items).
frappe.ui.form.handlers["Packing Slip"] = frappe.ui.form.handlers["Packing Slip"] || {};
frappe.ui.form.handlers["Packing Slip"]["delivery_note"] = [];

frappe.ui.form.on("Packing Slip", {
	delivery_note: (frm) => {
		frm.set_value("items", null);

		if (frm.doc.delivery_note) {
			frappe.call({
				method: "fetch_delivery_note",
				doc: frm.doc,
				freeze: true,
				freeze_message: __("Fetching items from Delivery Note..."),
				callback: function () {
					frm.refresh();
				},
			});
		}
	},

	handling_instruction_template: (frm) => {
		if (frm.doc.handling_instruction_template) {
			frappe.db.get_value(
				"Terms and Conditions",
				frm.doc.handling_instruction_template,
				"terms",
				(r) => {
					if (r && r.terms) {
						frm.set_value("handling_instruction", r.terms);
					}
				}
			);
		}
	},
});
