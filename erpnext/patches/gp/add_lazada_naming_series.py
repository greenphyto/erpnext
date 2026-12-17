import frappe

NEW_SERIES = {
    "Sales Order": "LAZ.###./.YYYY",
    "Sales Invoice": "LAZ-INV.###./.YYYY",
    "Delivery Note": "LAZ-.YYYY.-.#####",
}


def execute():
    for doctype, series in NEW_SERIES.items():
        property_setter = frappe.db.exists(
            "Property Setter",
            {"doc_type": doctype, "field_name": "naming_series", "property": "options"},
        )
        if not property_setter:
            # no stale override, the DocType's own naming_series options already apply
            continue

        ps = frappe.get_doc("Property Setter", property_setter)
        options = [o for o in ps.value.split("\n") if o]
        if series in options:
            continue

        options.append(series)
        ps.value = "\n".join(options)
        ps.save()
