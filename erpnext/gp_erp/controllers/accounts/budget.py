import frappe
from frappe import _
from frappe.utils import flt, getdate, add_months, get_last_day

from erpnext.accounts.doctype.budget.budget import Budget


class BudgetGP(Budget):
    def validate(self):
        if not self.get(frappe.scrub(self.budget_against)):
            frappe.throw(_("{0} is mandatory").format(self.budget_against))
        if self.accounts:
            self.validate_duplicate()
            self.validate_accounts()
            self.calculate_total_budget_amount()
            self.set_null_value()
            self.validate_applicable_for()
        else:
            if self.docstatus == 1:
                frappe.throw(_("At least one budget account is required to submit the document"))

    def calculate_total_budget_amount(self):
        month_name = ["january", "february", "march", "april", "may", "june",
                      "july", "august", "september", "october", "november", "december"]
        for d in self.get("accounts"):
            d.budget_amount = 0
            for month in month_name:
                d.budget_amount += flt(d.get(month, 0))


def _read_template_rows(file_path):
    """Return the rows of the uploaded file as a list of lists, supporting .csv and Excel formats."""
    if file_path.lower().endswith(".csv"):
        import csv

        with open(file_path, newline="", encoding="utf-8-sig") as f:
            return list(csv.reader(f))

    import openpyxl

    workbook = openpyxl.load_workbook(file_path, data_only=True)
    sheet = workbook.active
    return [list(row) for row in sheet.iter_rows(values_only=True)]


@frappe.whitelist()
def upload_budget_template(docname, file_url):
    """
    Upload and process Excel/CSV template to populate budget accounts
    Format: Cost Center | Account | January | February | ... | December
    """
    from frappe.utils.file_manager import get_file_path

    if not docname or not file_url:
        frappe.throw(_("Document name and file URL are required"))

    budget_doc = frappe.get_doc("Budget", docname)

    if not budget_doc.has_permission("write"):
        frappe.throw(_("You don't have permission to modify this Budget"))

    try:
        file_path = get_file_path(file_url)
    except Exception as e:
        frappe.throw(_("Error getting file: {0}").format(str(e)))

    try:
        rows = _read_template_rows(file_path)
    except Exception as e:
        frappe.throw(_("Error reading template file: {0}").format(str(e)))

    if not rows:
        frappe.throw(_("Template file is empty"))

    header_row = [str(value).strip().lower() if value else "" for value in rows[0]]

    months = ["january", "february", "march", "april", "may", "june",
              "july", "august", "september", "october", "november", "december"]

    try:
        cost_center_col = header_row.index("cost center") if "cost center" in header_row else header_row.index("cost_center")
        account_col = header_row.index("account")
    except ValueError:
        frappe.throw(_("Template file must contain 'Cost Center' and 'Account' columns"))

    month_cols = {}
    for month in months:
        try:
            month_cols[month] = header_row.index(month)
        except ValueError:
            pass

    if not month_cols:
        frappe.throw(_("Template file must contain at least one month column (January, February, etc.)"))

    budget_doc.accounts = []

    processed_count = 0
    for row_idx, row in enumerate(rows[1:], start=2):
        if not row or not any(row):
            continue

        cost_center = row[cost_center_col] if len(row) > cost_center_col else None
        account = row[account_col] if len(row) > account_col else None

        if isinstance(cost_center, str):
            cost_center = cost_center.strip() or None
        if isinstance(account, str):
            account = account.strip() or None

        if not account:
            continue

        if budget_doc.budget_against == "Cost Center":
            if not cost_center:
                frappe.msgprint(_("Row {0}: Cost Center is required. Skipping.").format(row_idx))
                continue

            if not frappe.db.exists("Cost Center", cost_center):
                frappe.msgprint(_("Row {0}: Cost Center '{1}' does not exist. Skipping.").format(row_idx, cost_center))
                continue

        if not frappe.db.exists("Account", account):
            frappe.msgprint(_("Row {0}: Account '{1}' does not exist. Skipping.").format(row_idx, account))
            continue

        account_details = frappe.db.get_value(
            "Account", account, ["company", "is_group", "report_type"], as_dict=1
        )

        if account_details.company != budget_doc.company:
            frappe.msgprint(_("Row {0}: Account '{1}' does not belong to company {2}. Skipping.").format(
                row_idx, account, budget_doc.company
            ))
            continue

        if account_details.is_group:
            frappe.msgprint(_("Row {0}: Account '{1}' is a group account. Skipping.").format(row_idx, account))
            continue

        if account_details.report_type != "Profit and Loss":
            frappe.msgprint(_("Row {0}: Account '{1}' is not a Profit and Loss account. Skipping.").format(row_idx, account))
            continue

        budget_amount = 0
        monthly_distribution = {}

        budget_account = {
            "account": account,
            "budget_amount": budget_amount,
        }
        for month, col_idx in month_cols.items():
            if len(row) > col_idx:
                monthly_value = flt(row[col_idx])
                budget_account[month] = monthly_value
                budget_amount += monthly_value
                monthly_distribution[month] = monthly_value

        budget_account["budget_amount"] = budget_amount

        for month in months:
            if month in monthly_distribution:
                budget_account[month] = monthly_distribution[month]

        budget_doc.append("accounts", budget_account)
        processed_count += 1

    if processed_count == 0:
        frappe.throw(_("No valid budget accounts found in the Excel file"))

    budget_doc.save()

    frappe.msgprint(_("Successfully imported {0} budget account(s)").format(processed_count))

    return {
        "success": True,
        "processed_count": processed_count,
        "message": _("Budget template uploaded successfully"),
    }
