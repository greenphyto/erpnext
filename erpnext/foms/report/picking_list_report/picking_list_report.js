frappe.query_reports["Picking List Report"] = {
    "filters": [
        {
            "fieldname": "company",
            "label": __("Company"),
            "fieldtype": "Link",
            "options": "Company",
            "default": frappe.defaults.get_user_default("Company"),
            "reqd": 1,
            "width": 100
        },
        {
            "fieldname": "date",
            "label": __("Delivery Date"),
            "fieldtype": "Date",
            "reqd": 1,
            "default": frappe.datetime.get_today()
        },
        {
            "fieldname": "view_type",
            "label": __("View Type"),
            "fieldtype": "Select",
            "reqd": 1,
            "hidden": 1,
            "default": "All Outlets",
			"options":"All Outlets\nDelivery Note"
        },
		{
            "fieldname": "status",
            "label": __("Document Status"),
            "fieldtype": "Select",
            "reqd": 1,
            "default": "All",
			"options":"All\nDraft\nSubmitted"
        },
		{
            "fieldname": "show_so",
            "label": __("SO"),
            "fieldtype": "Check",
            "default": 0
        },
		{
            "fieldname": "show_do",
            "label": __("DO"),
            "fieldtype": "Check",
            "default": 1
        },
		{
            "fieldname": "show_don",
            "label": __("DON"),
            "fieldtype": "Check",
            "default": 0
        },
		{
            "fieldname": "show_employee",
            "label": __("Employee"),
            "fieldtype": "Check",
            "default": 0
        }
    ],
    "onload": function(report) {
        ["show_so", "show_do", "show_don", "show_employee"].forEach((fieldname) => {
            report.page.wrapper
                .find(`.page-form .frappe-control[data-fieldname="${fieldname}"]`)
                .removeClass("col-md-2")
                .addClass("col-md-1");

            report.page.wrapper
                .find(`.page-form input[data-fieldname="${fieldname}"]`)
                .each(function () {
                    this.style.setProperty("min-width", "14px", "important");
                });
        });
    },
    "formatter": function(value, row, column, data, default_formatter) {
        value = default_formatter(value, row, column, data);
        if (column.fieldname != "outlets" && column.fieldname != "part_number_group" && row && row[0].rowIndex==1 && !value.includes("div")) {
            var indi = data[column.fieldname+"_status"] == 0 ? 'red' : 'blue';
            var route = data[column.fieldname+"_route"] || "delivery-note";
            value = `<a class="indicator ${indi}" href="/app/${route}/${value}" target="_blank" rel="noopener noreferrer">${value}</a>`;
        }
        
        return value;
    }
};
