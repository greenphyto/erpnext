frappe.ui.form.on("Journal Entry", {
    setup: function(frm) {
        frm.add_fetch("bank_account", "account", "account");
        frm.set_query("tax_template_", function(doc) {
            return { filters: { company: doc.company, disabled: 0 } };
        });
    },

    refresh: function(frm) {
        toggle_account_columns(frm);
    },

    voucher_type: function(frm) {
        toggle_account_columns(frm);
    },

    multi_currency: function(frm) {
        toggle_account_columns(frm);
    },

    tax_type: function(frm) {
        frm.set_value("tax_template_", "");
        frm.set_value(
            "template_tax_based_on",
            frm.doc.tax_type == "Buying" ? "Purchase Taxes and Charges Template" : "Sales Taxes and Charges Template"
        );
    },

    tax_template_: function(frm) {
        frm.set_value("gst_entry", []);
        if (!frm.doc.tax_template_) {
            calculate_taxable_amount(frm);
            return;
        }
        frappe.db.get_doc(frm.doc.template_tax_based_on, frm.doc.tax_template_).then(template => {
            (template.taxes || []).forEach(tax => {
                const row = frm.add_child("gst_entry", { tax_rate: tax.rate, cost_center: tax.cost_center });
                frappe.model.set_value(row.doctype, row.name, "account", tax.account_head);
            });
            frm.refresh_field("gst_entry");
            calculate_taxable_amount(frm);
        });
    },

    is_debit_note: function(frm) {
        if (frm.doc.is_debit_note) {
            frm.set_df_property('return_against', 'reqd', 1);
            frm.set_df_property('update_stock', 'hidden', 1);
        } else {
            frm.set_df_property('update_stock', 'hidden', 0);
            frm.set_df_property('return_against', 'reqd', 0);
        }
    },

    company: function(frm) {
        erpnext.accounts.dimensions.update_dimension(frm, frm.doctype);
    }
});

cur_frm.cscript.update_totals = function(doc) {
    var td = 0.0; var tc = 0.0;
    var accounts = doc.accounts || [];
    for (var i in accounts) {
        td += flt(accounts[i].debit, precision("debit", accounts[i]));
        tc += flt(accounts[i].credit, precision("credit", accounts[i]));
    }
    var gst_entry = doc.gst_entry || [];
    for (var i in gst_entry) {
        td += flt(gst_entry[i].debit, precision("debit", gst_entry[i]));
        tc += flt(gst_entry[i].credit, precision("credit", gst_entry[i]));
    }
    var doc = locals[doc.doctype][doc.name];
    doc.total_debit = td;
    doc.total_credit = tc;
    doc.difference = flt((td - tc), precision("difference"));
    refresh_many(['total_debit', 'total_credit', 'difference']);
};

// GST on Journal Entry: the accounts rows ticked with GST Option are the taxable basis,
// and every row of the tax template gets rate % of that basis on the same side
function toggle_account_columns(frm) {
    const grid = frm.fields_dict.accounts.grid;
    const multi = cint(frm.doc.multi_currency);
    const gst = frm.doc.voucher_type == "Journal Entry with GST" ? 1 : 0;
    // as in v14 amounts are entered in Debit / Credit; a multi currency entry
    // is entered in the account currency instead
    ["debit", "credit"].forEach(f => {
        grid.update_docfield_property(f, "in_list_view", multi ? 0 : 1);
        grid.update_docfield_property(f, "read_only", multi);
        grid.update_docfield_property(`${f}_in_account_currency`, "in_list_view", multi);
    });
    grid.update_docfield_property("gst_option", "in_list_view", gst);
    grid.update_docfield_property("gst_option", "columns", 1);
    grid.reset_grid();
}

function set_amount_from_company_currency(frm, cdt, cdn, field) {
    const row = locals[cdt][cdn];
    const account_field = `${field}_in_account_currency`;
    if (!frm.doc.multi_currency && flt(row[account_field]) !== flt(row[field])) {
        row.exchange_rate = 1;
        row[account_field] = row[field];
        frm.refresh_field("accounts");
    }
    recalculate_for_row(frm, cdt, cdn);
}

function calculate_taxable_amount(frm) {
    let debit = 0;
    let credit = 0;
    (frm.doc.accounts || []).filter(d => cint(d.gst_option)).forEach(d => {
        debit += flt(d.debit);
        credit += flt(d.credit);
    });
    frm.set_value("total_taxable_amount_debit", debit);
    frm.set_value("total_taxable_amount_credit", credit);

    let tax_debit = 0;
    let tax_credit = 0;
    (frm.doc.gst_entry || []).forEach(d => {
        d.debit_in_account_currency = flt(d.tax_rate) / 100 * debit;
        d.credit_in_account_currency = flt(d.tax_rate) / 100 * credit;
        d.exchange_rate = flt(d.exchange_rate) || 1;
        erpnext.journal_entry.set_debit_credit_in_company_currency(frm, d.doctype, d.name);
        tax_debit += flt(d.debit_in_account_currency);
        tax_credit += flt(d.credit_in_account_currency);
    });
    frm.refresh_field("gst_entry");
    frm.set_value("total_tax_amount_debit", tax_debit);
    frm.set_value("total_tax_amount_credit", tax_credit);
    cur_frm.cscript.update_totals(frm.doc);
}

function recalculate_for_row(frm, cdt, cdn) {
    if (cint(locals[cdt][cdn].gst_option)) calculate_taxable_amount(frm);
}

frappe.ui.form.on("Journal Entry Account", {
    debit: (frm, cdt, cdn) => set_amount_from_company_currency(frm, cdt, cdn, "debit"),
    credit: (frm, cdt, cdn) => set_amount_from_company_currency(frm, cdt, cdn, "credit"),
    debit_in_account_currency: recalculate_for_row,
    credit_in_account_currency: recalculate_for_row,
    gst_option: calculate_taxable_amount,
    accounts_remove: calculate_taxable_amount
});

frappe.ui.form.on("GST for Journal Entry", {
    account: function(frm, cdt, cdn) {
        erpnext.journal_entry.set_exchange_rate(frm, cdt, cdn);
    },
    tax_rate: calculate_taxable_amount,
    debit_in_account_currency: function(frm, cdt, cdn) {
        erpnext.journal_entry.set_debit_credit_in_company_currency(frm, cdt, cdn);
    },
    credit_in_account_currency: function(frm, cdt, cdn) {
        erpnext.journal_entry.set_debit_credit_in_company_currency(frm, cdt, cdn);
    },
    gst_entry_remove: function(frm) {
        cur_frm.cscript.update_totals(frm.doc);
    }
});
