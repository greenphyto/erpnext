frappe.provide("erpnext.accounts");

function get_lazada_info(frm) {
    const onload = frm.doc.__onload || {};
    if (onload.lazada_customer !== undefined) {
        return Promise.resolve({ customer: onload.lazada_customer, warehouse: onload.lazada_warehouse });
    }
    if (!erpnext.accounts.__lazada_info) {
        erpnext.accounts.__lazada_info = Promise.all([
            frappe.db.get_single_value("Lazada Settings", "lazada_customer"),
            frappe.db.get_single_value("Lazada Settings", "default_warehouse"),
        ]).then(([customer, warehouse]) => ({ customer, warehouse }));
    }
    return erpnext.accounts.__lazada_info;
}

frappe.ui.form.on("Sales Invoice", {
    is_return: function(frm) {
        frm.set_value("naming_series", "CN.###./.YYYY");
    },

    customer: function(frm) {
        if (!frm.__setting_lazada && frm.doc.customer && !frm.doc.is_lazada_order) {
            get_lazada_info(frm).then(({ customer }) => {
                if (customer && customer === frm.doc.customer && !frm.doc.is_lazada_order) {
                    frm.set_value("is_lazada_order", 1);
                }
            });
        }
    },

    is_lazada_order: function(frm) {
        if (!frm.doc.is_lazada_order) return;
        frm.__setting_lazada = true;
        get_lazada_info(frm).then(({ customer, warehouse }) => {
            const tasks = [];
            if (customer && frm.doc.customer !== customer) {
                tasks.push(frm.set_value("customer", customer));
            }
            tasks.push(frm.set_value("naming_series", "LAZ-INV.###./.YYYY"));
            if (warehouse) {
                tasks.push(frm.set_value("set_warehouse", warehouse));
                (frm.doc.items || []).forEach(item => {
                    tasks.push(frappe.model.set_value(item.doctype, item.name, "warehouse", warehouse));
                });
            }
            return Promise.all(tasks);
        }).finally(() => frm.__setting_lazada = false);
    },

    debit_note_transaction: function(frm) {
        if (frm.doc.debit_note_transaction) {
            if (frm.doc.customer) {
                frappe.db.get_value("Customer", frm.doc.customer, ["debit_note_enable", "name"]).then(r => {
                    if (!r.message.debit_note_enable) {
                        frm.set_value("customer", "");
                        frappe.throw(__(`Customer <b>${r.message.name}</b> is not enable for debit note transaction`));
                    }
                });
            }
            frm.set_value("items", []);
        }
    },

    onload: function(frm) {
        frm.redemption_conversion_factor = null;
    }
});

cur_frm.cscript["set_cost_center"] = function(frm, cdt, cdn, field_account = "expense_account") {
    var d = locals[cdt][cdn];
    return new Promise((resolve) => {
        if (d[field_account]) {
            erpnext.utils.get_cost_center(d[field_account], frm.doc.company).then(r => {
                frappe.model.set_value(cdt, cdn, "cost_center", r.value);
                frappe.model.set_value(cdt, cdn, "lock_cost_center", r.lock);
            });
        } else {
            frappe.model.set_value(cdt, cdn, "cost_center", "");
            frappe.model.set_value(cdt, cdn, "lock_cost_center", 0);
            resolve();
        }
    });
};

frappe.ui.form.on("Sales Invoice Item", {
    income_account: function(frm, cdt, cdn) {
        frm.cscript.set_cost_center(frm, cdt, cdn, "income_account");
    },
    expense_account: function(frm, cdt, cdn) {
        frm.cscript.set_cost_center(frm, cdt, cdn);
    }
});

frappe.ui.form.on("Sales Taxes and Charges", {
    account_head: function(frm, cdt, cdn) {
        frm.cscript.set_cost_center(frm, cdt, cdn, "account_head");
    }
});
