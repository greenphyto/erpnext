frappe.ui.form.on("Journal Entry", {
    setup: function(frm) {
        frm.add_fetch("bank_account", "account", "account");
        frm.set_query("tax_template_", function(doc) {
            return { filters: { company: doc.company, disabled: 0 } };
        });
    },

    refresh: function(frm) {
        frm.set_query("cost_center", "accounts", function(doc) {
            return { filters: { company: doc.company, is_group: 0 } };
        });
        toggle_account_columns(frm);
    },

    currency_base: function(frm) {
        toggle_account_columns(frm);
        if (!frm.doc.currency_base) return frm.set_value("exchange_rate", 1);
        frappe.call({
            method: "erpnext.setup.utils.get_exchange_rate",
            args: {
                from_currency: frm.doc.currency_base,
                to_currency: company_currency(frm),
                transaction_date: frm.doc.posting_date
            },
            callback: function(r) {
                frm.set_value("exchange_rate", r.message || 1).then(() => {
                    apply_currency_base_to_all(frm);
                    check_account_currencies(frm);
                });
            }
        });
    },

    exchange_rate: function(frm) {
        apply_currency_base_to_all(frm);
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
    const sum = (rows, field) => (rows || []).reduce((total, d) => total + flt(d[field], precision(field, d)), 0);
    // GST rows are in company currency, turn them into currency base for the base totals
    const rate = (doc.multi_currency && flt(doc.exchange_rate)) || 1;
    doc = locals[doc.doctype][doc.name];
    doc.total_debit = sum(doc.accounts, "debit") + sum(doc.gst_entry, "debit");
    doc.total_credit = sum(doc.accounts, "credit") + sum(doc.gst_entry, "credit");
    doc.total_debit_in_currency_base = sum(doc.accounts, "debit_in_currency_base") + sum(doc.gst_entry, "debit_in_account_currency") / rate;
    doc.total_credit_in_currency_base = sum(doc.accounts, "credit_in_currency_base") + sum(doc.gst_entry, "credit_in_account_currency") / rate;
    doc.difference = flt(doc.total_debit - doc.total_credit, precision("difference"));
    doc.difference_in_currency_base = flt(doc.total_debit_in_currency_base - doc.total_credit_in_currency_base, precision("difference_in_currency_base"));
    refresh_many(["total_debit", "total_credit", "difference",
        "total_debit_in_currency_base", "total_credit_in_currency_base", "difference_in_currency_base"]);
};

// GST on Journal Entry: the accounts rows ticked with GST Option are the taxable basis,
// and every row of the tax template gets rate % of that basis on the same side
function toggle_account_columns(frm) {
    const grid = frm.fields_dict.accounts.grid;
    const multi = cint(frm.doc.multi_currency);
    const gst = frm.doc.voucher_type == "Journal Entry with GST" ? 1 : 0;
    // entries made without currency base (system, API) only have account currency amounts
    const account_currency = multi && !frm.doc.currency_base && frm.doc.docstatus ? 1 : 0;
    const base_label = frm.doc.currency_base || company_currency(frm);
    const show = (field, value) => grid.update_docfield_property(field, "in_list_view", value);

    ["debit", "credit"].forEach(f => {
        show(f, multi ? 0 : 1);
        grid.update_docfield_property(f, "read_only", multi);
        show(`${f}_in_account_currency`, account_currency);
        show(`${f}_in_currency_base`, multi && !account_currency ? 1 : 0);
        grid.update_docfield_property(`${f}_in_currency_base`, "label", `${frappe.model.unscrub(f)} (${base_label})`);
    });
    // columns v14 keeps out of the grid
    ["lock_cost_center", "reference_name"].forEach(f => show(f, 0));
    show("gst_option", gst);
    grid.update_docfield_property("gst_option", "columns", 1);
    grid.reset_grid();

    const totals = { total_debit: "Total Debit", total_credit: "Total Credit", difference: "Difference (Dr - Cr)" };
    Object.entries(totals).forEach(([field, label]) => {
        frm.set_df_property(field, "label", `${__(label)} (${company_currency(frm)})`);
        frm.set_df_property(`${field}_in_currency_base`, "label", `${__(label)} (${base_label})`);
    });
}

function company_currency(frm) {
    const company = frm.doc.company && frappe.get_doc(":Company", frm.doc.company);
    return (company && company.default_currency) || frappe.defaults.get_default("currency");
}

// amounts typed in currency base become the account currency and company currency amounts
function apply_currency_base(frm, cdt, cdn) {
    if (!frm.doc.multi_currency || !frm.doc.currency_base) return;
    const row = locals[cdt][cdn];
    const base_currency = frm.doc.currency_base;
    const in_base = row.account_currency === base_currency && base_currency !== company_currency(frm);
    const rate = flt(frm.doc.exchange_rate) || 1;

    // a third currency cannot be converted from the header rate, leave the row as it is
    if (row.account_currency && ![base_currency, company_currency(frm)].includes(row.account_currency)) return;

    row.exchange_rate = in_base ? rate : 1;
    ["debit", "credit"].forEach(f => {
        const amount = flt(row[`${f}_in_currency_base`]);
        row[`${f}_in_account_currency`] = in_base ? amount : flt(amount * rate, precision(`${f}_in_account_currency`, row));
        row[f] = flt(row[`${f}_in_account_currency`] * row.exchange_rate, precision(f, row));
    });
    frm.refresh_field("accounts");
    cur_frm.cscript.update_totals(frm.doc);
    recalculate_for_row(frm, cdt, cdn);
}

function has_currency_base_amount(row) {
    return flt(row.debit_in_currency_base) || flt(row.credit_in_currency_base);
}

function apply_currency_base_to_all(frm) {
    (frm.doc.accounts || []).filter(has_currency_base_amount).forEach(d => apply_currency_base(frm, d.doctype, d.name));
    cur_frm.cscript.update_totals(frm.doc);
}

function check_account_currencies(frm) {
    const allowed = [company_currency(frm), frm.doc.currency_base];
    const rows = (frm.doc.accounts || []).filter(d => d.account_currency && !allowed.includes(d.account_currency));
    if (rows.length) {
        frappe.msgprint(__("Row {0}: account currency must be {1} or {2}", [rows.map(d => d.idx).join(", "), allowed[0], allowed[1]]));
    }
}

// Cost Center of the account (or of Cost Center Mapping) is filled and locked
function set_cost_center(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    if (!row.account) {
        row.cost_center = "";
        row.lock_cost_center = 0;
        frm.refresh_field("accounts");
        return;
    }
    erpnext.utils.get_cost_center(row.account, frm.doc.company).then(r => {
        row.cost_center = r.value || "";
        row.lock_cost_center = r.lock;
        frm.refresh_field("accounts");
    });
}

// account details arrive after a while and bring the system rate, the header rate wins
if (!erpnext.journal_entry.gp_currency_base) {
    erpnext.journal_entry.gp_currency_base = true;
    const set_account_details = erpnext.journal_entry.set_account_details;
    erpnext.journal_entry.set_account_details = function(frm, cdt, cdn) {
        const request = set_account_details.apply(this, arguments);
        return request && request.then(() => {
            if (has_currency_base_amount(locals[cdt][cdn])) apply_currency_base(frm, cdt, cdn);
        });
    };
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
    account: set_cost_center,
    debit_in_currency_base: apply_currency_base,
    credit_in_currency_base: apply_currency_base,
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
