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

function add_back_consignment_button(frm) {
    frm.remove_custom_button(__("Back to Consignment"));

    const consignment_request = frm.doc.consignment_request
        || ((frm.doc.items || []).find(row => row.consignment_request) || {}).consignment_request;
    if (!consignment_request) return;

    frm.add_custom_button(__("Back to Consignment"), () => {
        frappe.set_route("Form", "Consignment Request", consignment_request);
    }).removeClass("btn-default").addClass("btn-warning");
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
    },

    refresh: function(frm) {
        frm.set_query("customer", () => {
            const query = erpnext.queries.customer();
            if (frm.doc.debit_note_transaction) {
                query.filters = { debit_note_enable: 1 };
            }
            return query;
        });
        frm.set_df_property("return_against", "reqd", frm.doc.is_debit_note ? 1 : 0);
        frm.set_df_property("update_stock", "hidden", frm.doc.is_debit_note ? 1 : 0);
        add_back_consignment_button(frm);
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

// Replace delivery_note_btn (not additive: see gp_erp/controllers/README.md).
// Adds back "Group same item and UOM" (group_same_item_uom) support, and
// stops the customer filter from being clobbered by MultiSelectDialog's
// setter-field re-read (frappe.ui.form.MultiSelectDialog#get_filters_from_setters
// overwrites the filter from get_query() with the setter field's live value,
// which is still empty on first render) by not exposing customer as an
// editable setter field — it's already fixed via get_query() below.
frappe.after_ajax(() => {
    if (erpnext.accounts && erpnext.accounts.SalesInvoiceController) {
        erpnext.accounts.SalesInvoiceController.prototype.delivery_note_btn = function () {
            var me = this;
            this.$delivery_note_btn = this.frm.add_custom_button(__("Delivery Note"), function () {
                erpnext.utils.map_current_doc({
                    method: "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_invoice",
                    source_doctype: "Delivery Note",
                    target: me.frm,
                    date_field: "posting_date",
                    setters: [{
                        fieldtype: "Link",
                        label: __("Customer"),
                        options: "Customer",
                        fieldname: "customer",
                        default: me.frm.doc.customer || undefined,
                        read_only: 1,
                        no_filter: true,
                    }],
                    get_query: function () {
                        var filters = {
                            docstatus: 1,
                            company: me.frm.doc.company,
                            is_return: 0,
                        };
                        if (me.frm.doc.customer) filters["customer"] = me.frm.doc.customer;
                        return {
                            query: "erpnext.controllers.queries.get_delivery_notes_to_be_billed",
                            filters: filters,
                        };
                    },
                    allow_child_item_selection: true,
                    child_fieldname: "items",
                    child_columns: ["item_code", "item_name", "qty", "amount", "billed_amt"],
                });
            }, __("Get Items From"));
        };
    }

    // erpnext.utils.map_current_doc (erpnext/public/js/utils.js) builds its
    // MultiSelectDialog's extra "data_fields" internally (the same way it
    // injects its own "merge_taxes" checkbox) and does not read a
    // dialog_fields option from the caller, so "Group same item and UOM"
    // has to be injected at the MultiSelectDialog level instead. `target`
    // here is the form passed as map_current_doc's `target` option (the
    // Sales Invoice form), so this only applies to this specific flow.
    if (frappe.ui.form.MultiSelectDialog && !frappe.ui.form.MultiSelectDialog.prototype.__gp_patched_get_data_fields) {
        const _std_get_data_fields = frappe.ui.form.MultiSelectDialog.prototype.get_data_fields;
        frappe.ui.form.MultiSelectDialog.prototype.get_data_fields = function () {
            const fields = _std_get_data_fields.call(this) || [];
            if (this.doctype === "Delivery Note" && this.target && this.target.doc && this.target.doc.doctype === "Sales Invoice") {
                if (!fields.length) fields.push({ fieldtype: "Section Break" });
                fields.push({
                    fieldname: "group_same_item_uom",
                    label: __("Group same item and UOM"),
                    fieldtype: "Check",
                    default: this.target.doc.is_lazada_order ? 1 : 0,
                });
            }
            return fields;
        };
        frappe.ui.form.MultiSelectDialog.prototype.__gp_patched_get_data_fields = true;
    }
});
