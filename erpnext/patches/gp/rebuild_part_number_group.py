import frappe
from frappe.utils import cstr

from erpnext.gp_erp.doctype.part_number_group.part_number_group import build_description
from erpnext.stock.doctype.item.item import sync_material_group_series

"""
Rebuild Part Number Group from "Master SKU List New.xlsx" (sheet Master Data + ERP Mapping).

bench --site erp-prod execute erpnext.patches.gp.rebuild_part_number_group.execute

Convention:
- GROUPS order is the group number: index 1 -> 500001, index 2 -> 500002, and so on.
  Existing groups keep their name and get their content replaced, missing numbers are created.
- group_list order: Pack Material 1-3, Carton Box Type, Carton Label Type 1-4.
- Pack Material rows: qty 1, credit_factor 1.
- Carton Box and Carton Label rows: credit_factor = carton_packing, qty = 1 / carton_packing.
- ITEM_MAP key is the "Unique Name" of sheet ERP Mapping (stripped), value is the ERP item code.
- PRODUCT_MAP maps Product to the production item (item_default).
- NEW_ITEMS are created when missing: (item_code, item_name, material_group, material_number).
  An item is missing only when its code and its item_name are both absent.
- NAME_RESOLVED names are looked up by item_name, not by code, because the code differs per site.
  When several items share the name, the one with the smallest material_number wins.
  ITEM_MAP code of these names is only used when the item has to be created.
"""

ITEM_MAP = {
	"Ctn Label Coloured Kai Lan A x 2pc": "RM-LB-010",
	"Ctn Label Coloured Kai Lan B x 2pc": "RM-LB-033",
	"Ctn Label Coloured Koma A x 2pc": "RM-LB-001",
	"Ctn Label Coloured Koma B x 2pc": "RM-LB-034",
	"Ctn Label Coloured Nai Bai A x 2pc": "RM-LB-002",
	"Ctn Label Coloured Nai Bai B x 2pc": "RM-LB-035",
	"Ctn Label Coloured JTO A x 2pc": "RM-LB-003",
	"Ctn Label Coloured JTO B x 2pc": "RM-LB-036",
	"Ctn Label Coloured Coco A x 2pc": "RM-LB-004",
	"Ctn Label Coloured Coco B x 2pc": "RM-LB-037",
	"Ctn Label Coloured Mambo A x 2pc": "RM-LB-005",
	"Ctn Label Coloured Mambo B x 2pc": "RM-LB-038",
	"Ctn Label Coloured Kiki A x 2pc": "RM-LB-006",
	"Ctn Label Coloured Kiki B x 2pc": "RM-LB-039",
	"Ctn Label Coloured BS B x 2pc": "RM-LB-040",
	"Ctn Label Coloured BS A": "RM-LB-007",
	"Ctn Label Coloured RR B x 2pc": "RM-LB-041",
	"Ctn Label Coloured RR A": "RM-LB-008",
	"Ctn Label Coloured Mama B x 2pc": "RM-LB-042",
	"Ctn Label Coloured Mama S": "RM-LB-009",
	"Ctn IMPEX Label Kai Lan": "RM-LB-032",
	"Ctn IMPEX Label JTO": "RM-LB-026",
	"Ctn IMPEX Label RSPC": "RM-LB-027",
	"Ctn IMPEX Label Kiki": "RM-LB-028",
	"Ctn IMPEX Label BS": "RM-LB-030",
	"Ctn IMPEX Label RR": "RM-LB-031",
	"Ctn Box 1": "RM-ZOT-05",
	"3x11 A4 White Label": "RM-LB-043",
	"Thermal Printer Label": "RM-LB-044",
	"Label Little Farm Koma": "RM-LB-011",
	"Label Little Farm Nai Bai": "RM-LB-012",
	"Label Little Farm JTO": "RM-LB-013",
	"Label Little Farm Coco": "RM-LB-014",
	"Label Little Farm Mambo": "RM-LB-015",
	"Label Little Farm Kiki": "RM-LB-016",
	"Label Baby Spinach SG": "RM-LB-017",
	"Label Baby Spinach MY": "RM-LB-019",
	"Bulk Pack Label": "RM-LB-020",
	"Label Rocco Rocket SG": "RM-LB-021",
	"Label Rocco Rocket MY": "RM-LB-023",
	"Top Seal Film Mama Mesclun SG": "RM-LB-024",
	"Top Seal Film Mama Mesclun KL": "RM-LB-025",
	"Top Seal Film Blank": "RM-LB-029",
	"Film Pillow Pack Kai Lan SG": "RM-ZOT-26",
	"Film Pillow Pack Kai Lan MY": "RM-ZOT-27",
	"Film Pillow Pack Koma SG": "RM-ZOT-24",
	"Film Pillow Blank": "RM-ZOT-04",
	"Standing Pouch Nai Bai SG": "RM-ZOT-18",
	"Standing Pouch Blank": "RM-ZOT-06",
	"Standing Pouch JTO SG": "RM-ZOT-30",
	"Standing Pouch JTO MY": "RM-ZOT-31",
	"Film Pillow Pack RSPC MY": "RM-ZOT-32",
	"Standing Pouch Coco SG": "RM-ZOT-20",
	"Standing Pouch Mambo": "RM-ZOT-21",
	"Standing Pouch Mambo MY": "RM-ZOT-23",
	"Standing Pouch Kiki SG": "RM-ZOT-29",
	"Standing Pouch Kiki MY": "RM-ZOT-28",
	"Clear Box 1": "RM-ZOT-16",
	"PP Bag 1": "RM-ZOT-39",
	"Clear Box 2": "RM-ZOT-13",
	"Clear Tray 1": "RM-ZOT-33",
	"Ctn Box 2": "RM-ZOT-06",
	"Ctn IMPEX Label Mama": "RM-LB-050",
	"Ctn IMPEX Label Mambo": "RM-LB-051",
}

PRODUCT_MAP = {
	"Kai Lan": "PR-AV-KL",
	"Komatsuna": "PR-AV-DRE",
	"Nai Bai": "PR-AV-NB",
	"Japanese Tang Oh": "PR-AV-TA",
	"Red Summer Pak Choy": "PR-AV-PC",
	"Coco Lettuce": "PR-LV-CO",
	"Mambo Lettuce": "PR-LV-LI",
	"Kiki Crystal Lettuce": "PR-LV-CR",
	"Baby Spinach": "PR-LV-BLI",
	"Rocco Rocket": "PR-MX-MER",
	"Mama Mesclun": "PR-MX-MES",
}

NEW_ITEMS = [
	("RM-LB-004", "Ctn Label Coloured Coco A x 2pc", "Labels", 190003),
	("RM-LB-005", "Ctn Label Coloured Mambo A x 2pc", "Labels", 190004),
	("RM-LB-007", "Ctn Label Coloured BS A", "Labels", 190006),
	("RM-LB-021", "Label Rocco Rocket SG", "Labels", 190020),
	("RM-LB-023", "Label Rocco Rocket MY", "Labels", 190022),
	("RM-LB-026", "Ctn IMPEX Label JTO", "Labels", 190025),
	("RM-LB-027", "Ctn IMPEX Label RSPC", "Labels", 190026),
	("RM-LB-028", "Ctn IMPEX Label Kiki", "Labels", 190027),
	("RM-LB-030", "Ctn IMPEX Label BS", "Labels", 190029),
	("RM-LB-031", "Ctn IMPEX Label RR", "Labels", 190030),
	("RM-LB-048", "3x11 A4 White Label", "Labels", 190047),
	("RM-LB-049", "Thermal Printer Label", "Labels", 190048),
	("RM-LB-050", "Ctn IMPEX Label Mama", "Labels", 190049),
	("RM-LB-051", "Ctn IMPEX Label Mambo", "Labels", 190050),
	("RM-ZOT-39", "PP Bag 1", "Other Packaging", 130038),
	("RM-ZOT-40", "Ctn Box 2", "Other Packaging", 130039),
]

GROUPS = [
	{
		"product": "Kai Lan",
		"size": 200,
		"pack_type": "Generic",
		"pack_materials": ["Film Pillow Pack Kai Lan SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Kai Lan A x 2pc"],
	},
	{
		"product": "Kai Lan",
		"size": 200,
		"pack_type": "CSS",
		"pack_materials": ["Film Pillow Pack Kai Lan SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Kai Lan B x 2pc"],
	},
	{
		"product": "Kai Lan",
		"size": 200,
		"pack_type": "Msia",
		"pack_materials": ["Film Pillow Pack Kai Lan MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label Kai Lan", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Komatsuna",
		"size": 200,
		"pack_type": "Generic",
		"pack_materials": ["Film Pillow Pack Koma SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Koma A x 2pc"],
	},
	{
		"product": "Komatsuna",
		"size": 200,
		"pack_type": "CSS",
		"pack_materials": ["Film Pillow Pack Koma SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Koma B x 2pc"],
	},
	{
		"product": "Komatsuna",
		"size": 200,
		"pack_type": "Little Farms",
		"pack_materials": ["Film Pillow Blank", "Label Little Farm Koma"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Koma A x 2pc"],
	},
	{
		"product": "Nai Bai",
		"size": 200,
		"pack_type": "Generic",
		"pack_materials": ["Standing Pouch Nai Bai SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Nai Bai A x 2pc"],
	},
	{
		"product": "Nai Bai",
		"size": 200,
		"pack_type": "CSS",
		"pack_materials": ["Standing Pouch Nai Bai SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Nai Bai B x 2pc"],
	},
	{
		"product": "Nai Bai",
		"size": 200,
		"pack_type": "Little Farms",
		"pack_materials": ["Standing Pouch Blank", "Label Little Farm Nai Bai"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Nai Bai A x 2pc"],
	},
	{
		"product": "Japanese Tang Oh",
		"size": 150,
		"pack_type": "Generic",
		"pack_materials": ["Standing Pouch JTO SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured JTO A x 2pc"],
	},
	{
		"product": "Japanese Tang Oh",
		"size": 150,
		"pack_type": "CSS",
		"pack_materials": ["Standing Pouch JTO SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured JTO B x 2pc"],
	},
	{
		"product": "Japanese Tang Oh",
		"size": 150,
		"pack_type": "Little Farms",
		"pack_materials": ["Standing Pouch Blank", "Label Little Farm JTO"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured JTO A x 2pc"],
	},
	{
		"product": "Japanese Tang Oh",
		"size": 150,
		"pack_type": "Msia",
		"pack_materials": ["Standing Pouch JTO MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label JTO", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Red Summer Pak Choy",
		"size": 170,
		"pack_type": "Msia",
		"pack_materials": ["Film Pillow Pack RSPC MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label RSPC", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Coco Lettuce",
		"size": 100,
		"pack_type": "Generic",
		"pack_materials": ["Standing Pouch Coco SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Coco A x 2pc"],
	},
	{
		"product": "Coco Lettuce",
		"size": 100,
		"pack_type": "CSS",
		"pack_materials": ["Standing Pouch Coco SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Coco B x 2pc"],
	},
	{
		"product": "Coco Lettuce",
		"size": 100,
		"pack_type": "Little Farms",
		"pack_materials": ["Standing Pouch Blank", "Label Little Farm Coco"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Coco A x 2pc"],
	},
	{
		"product": "Mambo Lettuce",
		"size": 110,
		"pack_type": "Generic",
		"pack_materials": ["Standing Pouch Mambo"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mambo A x 2pc"],
	},
	{
		"product": "Mambo Lettuce",
		"size": 110,
		"pack_type": "CSS",
		"pack_materials": ["Standing Pouch Mambo"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mambo B x 2pc"],
	},
	{
		"product": "Mambo Lettuce",
		"size": 110,
		"pack_type": "Little Farms",
		"pack_materials": ["Standing Pouch Blank", "Label Little Farm Mambo"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mambo A x 2pc"],
	},
	{
		"product": "Mambo Lettuce",
		"size": 140,
		"pack_type": "Msia",
		"pack_materials": ["Standing Pouch Mambo MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label Mambo", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Kiki Crystal Lettuce",
		"size": 120,
		"pack_type": "Generic",
		"pack_materials": ["Standing Pouch Kiki SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Kiki A x 2pc"],
	},
	{
		"product": "Kiki Crystal Lettuce",
		"size": 120,
		"pack_type": "CSS",
		"pack_materials": ["Standing Pouch Kiki SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Kiki B x 2pc"],
	},
	{
		"product": "Kiki Crystal Lettuce",
		"size": 120,
		"pack_type": "Little Farms",
		"pack_materials": ["Standing Pouch Blank", "Label Little Farm Kiki"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Kiki A x 2pc"],
	},
	{
		"product": "Kiki Crystal Lettuce",
		"size": 150,
		"pack_type": "Msia",
		"pack_materials": ["Standing Pouch Kiki MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label Kiki", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Baby Spinach",
		"size": 100,
		"pack_type": "CSS",
		"pack_materials": ["Clear Box 1", "Label Baby Spinach SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured BS B x 2pc"],
	},
	{
		"product": "Baby Spinach",
		"size": 100,
		"pack_type": "Msia",
		"pack_materials": ["Clear Box 1", "Label Baby Spinach MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label BS", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Baby Spinach",
		"size": 100,
		"pack_type": "OEM",
		"pack_materials": ["Clear Box 1"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured BS A"],
	},
	{
		"product": "Baby Spinach",
		"size": 250,
		"pack_type": "FdSvc",
		"pack_materials": ["Standing Pouch Blank", "Bulk Pack Label"],
		"carton_packing": 3,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured BS A"],
	},
	{
		"product": "Baby Spinach",
		"size": 500,
		"pack_type": "FdSvc",
		"pack_materials": ["PP Bag 1", "Bulk Pack Label"],
		"carton_packing": 3,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured BS A"],
	},
	{
		"product": "Rocco Rocket",
		"size": 50,
		"pack_type": "CSS",
		"pack_materials": ["Clear Box 2", "Label Rocco Rocket SG"],
		"carton_packing": 24,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured RR B x 2pc"],
	},
	{
		"product": "Rocco Rocket",
		"size": 50,
		"pack_type": "Msia",
		"pack_materials": ["Clear Box 2", "Label Rocco Rocket MY"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 2",
		"carton_labels": ["Ctn IMPEX Label RR", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Rocco Rocket",
		"size": 50,
		"pack_type": "OEM",
		"pack_materials": ["Clear Box 2"],
		"carton_packing": 24,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured RR A"],
	},
	{
		"product": "Rocco Rocket",
		"size": 125,
		"pack_type": "FdSvc",
		"pack_materials": ["Standing Pouch Blank", "Bulk Pack Label"],
		"carton_packing": 9,
		"carton_box": "Ctn Box 1",
		"carton_labels": [],
	},
	{
		"product": "Rocco Rocket",
		"size": 250,
		"pack_type": "FdSvc",
		"pack_materials": ["Standing Pouch Blank", "Bulk Pack Label"],
		"carton_packing": 9,
		"carton_box": "Ctn Box 1",
		"carton_labels": [],
	},
	{
		"product": "Rocco Rocket",
		"size": 500,
		"pack_type": "FdSvc",
		"pack_materials": ["PP Bag 1", "Bulk Pack Label"],
		"carton_packing": 3,
		"carton_box": "Ctn Box 1",
		"carton_labels": [],
	},
	{
		"product": "Mama Mesclun",
		"size": 80,
		"pack_type": "CSS",
		"pack_materials": ["Clear Tray 1", "Top Seal Film Mama Mesclun SG"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mama B x 2pc"],
	},
	{
		"product": "Mama Mesclun",
		"size": 70,
		"pack_type": "Msia",
		"pack_materials": ["Clear Tray 1", "Top Seal Film Mama Mesclun KL"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn IMPEX Label Mama", "3x11 A4 White Label", "Thermal Printer Label"],
	},
	{
		"product": "Mama Mesclun",
		"size": 100,
		"pack_type": "OEM",
		"pack_materials": ["Clear Tray 1", "Top Seal Film Blank"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mama S"],
	},
	{
		"product": "Mama Mesclun",
		"size": 250,
		"pack_type": "FdSvc",
		"pack_materials": ["Standing Pouch Blank", "Bulk Pack Label"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mama S"],
	},
	{
		"product": "Mama Mesclun",
		"size": 500,
		"pack_type": "FdSvc",
		"pack_materials": ["PP Bag 1", "Bulk Pack Label"],
		"carton_packing": 12,
		"carton_box": "Ctn Box 1",
		"carton_labels": ["Ctn Label Coloured Mama S"],
	},
]

NAME_RESOLVED = {
	"3x11 A4 White Label",
	"Thermal Printer Label",
	"Ctn IMPEX Label Mambo",
	"Ctn IMPEX Label Mama",
	"Ctn Box 2",
}

NAMING_SERIES_PREFIX = "500"
ITEM_GROUP = "Raw Material"
STOCK_UOM = "Nos"
SHELF_LIFE_DAYS = 365


def execute():
	if not frappe.db.exists("DocType", "Part Number Group"):
		return

	validate_mapping()
	create_missing_items()
	codes = {name: resolve_item_code(name) for name in ITEM_MAP}
	for idx, spec in enumerate(GROUPS, 1):
		upsert_group("%s%03d" % (NAMING_SERIES_PREFIX, idx), spec, codes)
	frappe.db.commit()


def validate_mapping():
	errors = []
	for spec in GROUPS:
		if spec["product"] not in PRODUCT_MAP:
			errors.append("Product not mapped: %s" % spec["product"])
		for name in get_material_names(spec):
			if name not in ITEM_MAP:
				errors.append("Material not mapped: %s" % name)

	new_codes = {row[0] for row in NEW_ITEMS}
	for name, code in ITEM_MAP.items():
		if name in NAME_RESOLVED:
			continue
		if not frappe.db.exists("Item", code) and code not in new_codes:
			errors.append("Item not found: %s" % code)

	for code in PRODUCT_MAP.values():
		if not frappe.db.exists("Item", code):
			errors.append("Item not found: %s" % code)

	if errors:
		frappe.throw("<br>".join(sorted(set(errors))))


def get_material_names(spec):
	return spec["pack_materials"] + [spec["carton_box"]] + spec["carton_labels"]


def find_item_by_name(item_name):
	rows = frappe.get_all(
		"Item",
		filters={"item_name": item_name, "disabled": 0},
		fields=["name", "material_number"],
	)
	if not rows:
		return None

	def sort_key(row):
		number = cstr(row.material_number)
		return (0, int(number), row.name) if number.isdigit() else (1, 0, row.name)

	return sorted(rows, key=sort_key)[0].name


def resolve_item_code(name):
	if name in NAME_RESOLVED:
		return find_item_by_name(name) or ITEM_MAP[name]
	return ITEM_MAP[name]


def create_missing_items():
	for code, title, material_group, part_number in NEW_ITEMS:
		if frappe.db.exists("Item", code) or find_item_by_name(title):
			continue

		owner = frappe.db.get_value("Item", {"material_number": cstr(part_number)}, "name")
		if owner:
			frappe.throw("Part number %s of %s is already used by %s" % (part_number, code, owner))

		item = frappe.new_doc("Item")
		item.item_code = code
		item.item_name = title
		item.description = title
		item.item_group = ITEM_GROUP
		item.stock_uom = STOCK_UOM
		item.is_stock_item = 1
		item.has_batch_no = 1
		item.create_new_batch = 1
		item.batch_number_series = "%s-BN.#####" % code
		item.has_expiry_date = 1
		item.shelf_life_in_days = SHELF_LIFE_DAYS
		item.is_sales_item = 0
		item.material_group = material_group
		item.material_number = cstr(part_number)
		item.insert(ignore_permissions=True)
		sync_material_group_series(material_group, cstr(part_number))
		print("CREATE ITEM", code, title, part_number)


def build_rows(spec, codes):
	rows = []
	for name in spec["pack_materials"]:
		rows.append({"item_code": codes[name], "qty": 1, "credit_factor": 1})

	carton = [spec["carton_box"]] + spec["carton_labels"]
	for name in carton:
		rows.append(
			{
				"item_code": codes[name],
				"qty": 1 / spec["carton_packing"],
				"credit_factor": spec["carton_packing"],
			}
		)
	return rows


def upsert_group(name, spec, codes):
	if frappe.db.exists("Part Number Group", name):
		doc = frappe.get_doc("Part Number Group", name)
		doc.set("group_list", [])
	else:
		doc = frappe.new_doc("Part Number Group")

	doc.disabled = 0
	doc.item_default = PRODUCT_MAP[spec["product"]]
	doc.pack_type = spec["pack_type"]
	doc.weight = spec["size"]
	doc.item_name = frappe.db.get_value("Item", doc.item_default, "item_name")
	doc.description = build_description(doc.item_default, doc.weight, doc.pack_type)
	for row in build_rows(spec, codes):
		doc.append("group_list", row)

	if doc.is_new():
		doc.insert(ignore_permissions=True)
		if doc.name != name:
			frappe.throw("Expected name %s but got %s" % (name, doc.name))
		print("CREATE GROUP", name, doc.description)
	else:
		doc.save(ignore_permissions=True)
		print("UPDATE GROUP", name, doc.description)
