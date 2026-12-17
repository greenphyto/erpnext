frappe.ui.form.on("Sales Order", {
    is_pledge: function(frm) {
        if (cint(frm.doc.is_pledge) == 0) return;
        frm.set_value("naming_series", 'PLN.###./.YYYY');
        frm.set_value("po_no", "For Pledge");
        frm.set_value("po_date", "");
        frappe.db.get_value("Company", frm.doc.company, ["donor_customer"]).then(r => {
            frm.set_value("customer", r.message.donor_customer);
        });
    },

    is_lazada_order: function(frm) {
        if (cint(frm.doc.is_lazada_order) == 0) return;
        frm.set_value("naming_series", "LAZ.###./.YYYY");
        frappe.db.get_single_value("Lazada Settings", "lazada_customer").then(r => {
            if (r) {
                frm.set_value("customer", r);
            }
        });
    },

    refresh: function(frm) {
        if (frm.doc.docstatus === 1 && frm.doc.is_lazada_order && flt(frm.doc.per_delivered, 6) < 100) {
            frm.add_custom_button(__("Lazada Delivery"), () => {
                frappe.model.open_mapped_doc({
                    method: "erpnext.gp_erp.doctype.lazada_delivery.lazada_delivery.LazadaDelivery.make_lazada_delivery",
                    frm: frm,
                });
            }, __("Create"));
        }
    }
});

frappe.ui.form.on("Sales Order Item", {
    uom: function(frm, cdt, cdn) {
        var d = locals[cdt][cdn];
        frappe.db.get_value("Packaging", d.uom, "total_weight").then(r => {
            frappe.model.set_value(cdt, cdn, "weight_in_unit", r.message.total_weight);
        });
    }
});
