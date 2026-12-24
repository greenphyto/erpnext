import os
import frappe
import unittest
from unittest.mock import MagicMock, patch

SITE_NAME = os.environ.get("FRAPPE_SITE", "test5-15")
SITES_PATH = "/workspace/development/gp-frappe-bench/sites"


def setUpModule():
	frappe.init(site=SITE_NAME, sites_path=SITES_PATH)
	frappe.connect()
	frappe.set_user("Administrator")


def tearDownModule():
	frappe.destroy()


class TestFomsIntegrationUOMMapping(unittest.TestCase):
	def setUp(self):
		try:
			from erpnext.controllers.foms import get_uom
			self.get_uom = get_uom
		except ImportError:
			self.skipTest("foms controller not importable")

	def test_known_uom_mapping(self):
		result = self.get_uom("kg")
		self.assertEqual(result, "Kg")

	def test_unknown_uom_throws(self):
		self.assertRaises(Exception, self.get_uom, "UNKNOWN_UOM_XYZ_99")


class TestFomsLogConflict(unittest.TestCase):
	METHOD = "erpnext.foms.doctype.foms_data_mapping.foms_data_mapping.update_data_result"

	def setUp(self):
		self.old_job = getattr(frappe.local, "job", None)

	def tearDown(self):
		frappe.local.job = self.old_job

	def run_with_conflict(self, method, error):
		from erpnext.foms.doctype.foms_data_mapping import foms_data_mapping as mapping

		frappe.local.job = frappe._dict(method=method) if method else None
		with patch.object(mapping, "_update_data_result", side_effect=error):
			mapping.update_data_result("Raw Material", "TEST", "TEST")

	def test_log_job_is_retried(self):
		for error in (frappe.QueryDeadlockError, frappe.TimestampMismatchError):
			self.assertRaises(frappe.RetryBackgroundJobError, self.run_with_conflict, self.METHOD, error)

	def test_other_jobs_and_requests_are_not_retried(self):
		for method in (None, "erpnext.controllers.erp_api.run_pending_harvesting_transfer"):
			self.assertRaises(frappe.QueryDeadlockError, self.run_with_conflict, method, frappe.QueryDeadlockError)

	def test_new_log_job_is_retried(self):
		from erpnext.foms.doctype.foms_data_mapping import foms_data_mapping as mapping

		frappe.local.job = frappe._dict(method=self.METHOD.replace("update_data_result", "create_foms_data"))
		with patch.object(mapping.FOMSDataMapping, "save", side_effect=frappe.QueryDeadlockError):
			self.assertRaises(
				frappe.RetryBackgroundJobError, mapping.create_foms_data, "Work Order", "TEST-CONFLICT", {}
			)

	def test_request_never_continues_without_a_log(self):
		from erpnext.controllers import erp_api
		from erpnext.foms.doctype.foms_data_mapping.foms_data_mapping import FOMSDataMapping

		frappe.local.job = None
		conflict = frappe.QueryDeadlockError
		with patch.object(frappe.db, "rollback") as rollback:
			with patch.object(FOMSDataMapping, "save", side_effect=[conflict, conflict, None]):
				log = erp_api.save_log("Work Order", "TEST-CONFLICT", {}, now=1)
			self.assertFalse(log.flags.save_conflict)
			self.assertEqual(rollback.call_count, 2)

			with patch.object(FOMSDataMapping, "save", side_effect=conflict):
				self.assertRaises(conflict, erp_api.save_log, "Work Order", "TEST-CONFLICT", {}, now=1)

	def post_operation(self, side_effect):
		from erpnext.controllers import erp_api

		with patch.object(erp_api, "_update_work_order_operation_status", side_effect=side_effect) as post, patch.object(
			erp_api, "mark_failed"
		) as failed, patch.object(erp_api.time, "sleep"), patch.object(frappe.db, "commit"), patch.object(
			frappe.db, "rollback"
		):
			try:
				result = erp_api.post_work_order_operation("LOG", "WO", 1, 100, [])
			except Exception as e:
				result = type(e)
		return result, post.call_count, failed.call_count

	def test_operation_is_posted_again_after_a_conflict(self):
		conflict = frappe.QueryDeadlockError
		posted = {"result": True}
		self.assertEqual(self.post_operation([conflict, conflict, posted]), (posted, 3, 0))
		self.assertEqual(self.post_operation(conflict), (conflict, 5, 1))

	def test_operation_error_is_not_left_in_progress(self):
		self.assertEqual(self.post_operation(frappe.ValidationError), (frappe.ValidationError, 1, 1))

	def test_work_order_creation_is_retried_on_conflict(self):
		from erpnext.controllers import erp_api

		with patch.object(erp_api.time, "sleep"), patch.object(frappe.db, "rollback") as rollback:
			method = MagicMock(side_effect=[frappe.QueryDeadlockError, "WO"])
			self.assertEqual(erp_api.retry_on_conflict(method, 1, submit=1), "WO")
			method.assert_called_with(1, submit=1)
			self.assertEqual(rollback.call_count, 1)

			with self.assertRaises(frappe.QueryDeadlockError):
				erp_api.retry_on_conflict(MagicMock(side_effect=frappe.QueryDeadlockError))

			method = MagicMock(side_effect=frappe.ValidationError)
			with self.assertRaises(frappe.ValidationError):
				erp_api.retry_on_conflict(method)
			self.assertEqual(method.call_count, 1)

	def test_turn_ends_after_the_transaction(self):
		"""the next lot must start reading after this one is committed or rolled back"""
		from erpnext.controllers import erp_api

		steps = []

		def sql(query, *args):
			steps.append("lock" if "get_lock" in query else "release")
			return [[1]]

		with patch.object(frappe.db, "sql", side_effect=sql), patch.object(
			frappe.db, "commit", side_effect=lambda: steps.append("commit")
		), patch.object(frappe.db, "rollback", side_effect=lambda: steps.append("rollback")):
			erp_api.retry_on_conflict(lambda: steps.append("post"))
			self.assertEqual(steps, ["commit", "lock", "post", "commit", "release"])

			steps.clear()
			with self.assertRaises(frappe.ValidationError):
				erp_api.retry_on_conflict(MagicMock(side_effect=frappe.ValidationError))
			self.assertEqual(steps, ["commit", "lock", "rollback", "release"])

	def test_operation_that_must_wait_is_retried_by_the_scheduler(self):
		wait = {"result": False, "error": "Operation 2 should be complete first."}
		self.assertEqual(self.post_operation([wait]), (wait, 1, 1))

	def test_reports_are_queued_at_once(self):
		"""as in v14: a worker posts at once, the scheduler only repeats what failed"""
		from erpnext.controllers import erp_api

		log = frappe._dict(name="LOG", status="Unknown")
		work_order = frappe.db.get_value("Work Order", {"docstatus": 1, "status": "Not Started"})
		if not work_order:
			self.skipTest("no open Work Order")
		with patch.object(erp_api, "save_log", return_value=log), patch.object(
			erp_api, "enqueue_foms_job"
		) as queued, patch.object(erp_api, "should_run_now", return_value=False), patch.object(
			erp_api, "is_in_progress", return_value=False
		), patch.object(erp_api, "get_foms_settings", return_value=0), patch.object(frappe.db, "commit"):
			for operation in (1, 2, 3):
				result = erp_api.update_work_order_operation_status(operation, 100, [], ERPWorkOrderID=work_order)
				self.assertEqual(result["message"], "Queued")
			result = erp_api.submit_work_order_finish_goods(work_order, packets=1, expiryDate="2027-01-01")
			self.assertEqual(result["message"], "Queued")
			for call in queued.call_args_list:
				self.assertTrue(callable(frappe.get_attr(call.kwargs["method"])))
		self.assertEqual(queued.call_count, 4)


class TestMaterialRequestRateCheck(unittest.TestCase):
	def test_item_without_rate_does_not_stop_the_check(self):
		from erpnext.controllers import erp

		rows = [frappe._dict(item_code=c, item_name=c, amount=100, stock_qty=1, name=c) for c in ("NO-RATE", "HIGH")]
		doc = MagicMock()
		doc.get.side_effect = {"items": rows, "workflow_state": "Pending"}.get
		doc.get_doc_before_save.return_value = frappe._dict(workflow_state="Draft")

		def rate(item_code, *args, **kwargs):
			if item_code == "NO-RATE":
				if kwargs.get("raise_error_if_no_rate", True):
					frappe.throw("Valuation Rate is required")
				return None
			return 10

		with (
			patch.object(erp, "get_valuation_rate", side_effect=rate),
			patch.object(erp.frappe, "get_value", return_value=1),
			patch.object(erp.frappe, "get_doc") as notification,
			patch.object(erp.frappe, "log_error") as log_error,
		):
			erp.detection_incoming_rate_not_logic(doc)
		log_error.assert_not_called()
		notification.return_value.send.assert_called_once_with(doc)
		self.assertEqual([d["item_code"] for d in doc.issues], ["HIGH"])


class TestFomsIsAllowedCompany(unittest.TestCase):
	def test_function_exists(self):
		try:
			from erpnext.controllers.foms import is_allowed_foms_company
			company = frappe.db.get_single_value("Global Defaults", "default_company")
			result = is_allowed_foms_company(company)
			self.assertIsInstance(result, bool)
		except (ImportError, AttributeError):
			self.skipTest("is_allowed_foms_company not available")


class TestFomsConvertData(unittest.TestCase):
	def setUp(self):
		try:
			from erpnext.controllers.foms import FomsAPI
			self.api = FomsAPI
		except ImportError:
			self.skipTest("FomsAPI not importable")

	def test_replaces_none_with_empty(self):
		import json
		api = self.api.__new__(self.api)
		data = {"key": None, "nested": {"val": None, "ok": "test"}}
		result = json.loads(api.convert_data(data))
		self.assertEqual(result["key"], "")
		self.assertEqual(result["nested"]["val"], "")
		self.assertEqual(result["nested"]["ok"], "test")

	def test_list_with_none(self):
		import json
		api = self.api.__new__(self.api)
		data = [None, "hello", {"x": None}]
		result = json.loads(api.convert_data(data))
		self.assertEqual(result[0], "")
		self.assertEqual(result[1], "hello")
		self.assertEqual(result[2]["x"], "")



class TestFomsWarehouseSync(unittest.TestCase):
	"""GP-093: every warehouse is sent on creation, keeps its FOMS ID, and has its own identifier."""

	def setUp(self):
		from erpnext.gp_erp.doctype.foms_integration_settings.foms_integration_settings import FomsAPI

		self.sent = []

		def update_warehouse(api, data):
			self.sent.append(data)
			return {"id": data.get("id") or 9000 + len(self.sent), "warehouseID": data["warehouseID"]}

		for target in (
			patch.object(FomsAPI, "update_warehouse", update_warehouse),
			patch("erpnext.controllers.foms.is_enable_integration", return_value=True),
		):
			target.start()
			self.addCleanup(target.stop)
		self.addCleanup(frappe.db.rollback)

	def make(self, name, company="Greenphyto Pte Ltd"):
		return frappe.get_doc(
			{"doctype": "Warehouse", "warehouse_name": name, "company": company}
		).insert()

	def test_create_and_update_two_warehouses(self):
		docs = [self.make("GP093-SameName One"), self.make("GP093-SameName Two")]
		self.assertEqual([d["warehouseName"] for d in self.sent], [d.warehouse_name for d in docs])
		self.assertNotEqual(self.sent[0]["warehouseID"], self.sent[1]["warehouseID"])
		self.assertTrue(all(len(d["warehouseID"]) <= 12 for d in self.sent))

		for doc in docs:
			foms_id, foms_name = doc.foms_id, doc.foms_name
			self.assertTrue(foms_id)

			# save what the form received, as a user would
			doc = frappe.get_doc(doc.as_dict())
			doc.lane_no = "7"
			doc.save()

			self.assertEqual(self.sent[-1]["id"], foms_id)
			self.assertEqual(self.sent[-1]["warehouseID"], foms_name)
			self.assertEqual(self.sent[-1]["noOfLane"], 7)
			self.assertEqual(str(frappe.db.get_value("Warehouse", doc.name, "foms_id")), str(foms_id))

	def test_other_company_is_not_sent(self):
		self.make("GP093 Other", company="Arber Pte Ltd")
		self.assertEqual(self.sent, [])


class TestFomsEnabled(unittest.TestCase):
	"""The optional `dont_sync_foms_site` blocks one FOMS site, and nothing when it is missing."""

	def is_enabled(self, forbidden_site, enable=1):
		from erpnext.gp_erp.doctype.foms_integration_settings import foms_integration_settings as module

		settings = {"enable": enable, "foms_url": "https://foms-candidate-api.greenphyto.com"}
		with (
			patch.object(frappe.db, "get_single_value", lambda doctype, field: settings[field]),
			patch.dict(frappe.local.conf, {"dont_sync_foms_site": forbidden_site}),
		):
			return module.is_enable_integration()

	def test_forbidden_site(self):
		self.assertTrue(self.is_enabled(None))
		self.assertTrue(self.is_enabled(""))
		self.assertTrue(self.is_enabled("foms-api.greenphyto.com"))
		self.assertFalse(self.is_enabled("foms-candidate-api.greenphyto.com"))
		self.assertFalse(self.is_enabled(None, enable=0))


class TestFomsCustomerSync(unittest.TestCase):
	def tearDown(self):
		frappe.db.rollback()

	def make_customer(self, company="Greenphyto Pte Ltd", **values):
		doc = frappe.get_doc({
			"doctype": "Customer",
			"customer_name": f"TEST-Customer {frappe.generate_hash(length=6)}",
			"customer_type": "Company",
			"company": company,
			**values,
		})
		doc.flags.ignore_syncing = True
		return doc.insert()

	def test_company_customer_with_email_creates_contact(self):
		"""Contact needs a First Name, so saving a company with an email or phone must set it."""
		customer = self.make_customer(email_id="test@example.com", mobile_no="+6591234567")
		contact = frappe.get_doc("Contact", customer.customer_primary_contact)

		self.assertEqual(contact.first_name, customer.customer_name)
		self.assertEqual(contact.company_name, customer.customer_name)
		self.assertEqual(contact.email_id, "test@example.com")

	def test_only_allowed_company_is_sent(self):
		from erpnext.controllers import foms

		for company, sent in (("Greenphyto Pte Ltd", 1), ("Arber Pte Ltd", 0)):
			customer = self.make_customer(company)
			api = MagicMock()
			api.create_or_update_customer.return_value = {"id": 1, "customerRefNo": customer.customer_code}
			foms._update_foms_customer(frappe._dict(docname=customer.name, update_type="Update"), api)
			self.assertEqual(api.create_or_update_customer.call_count, sent, company)


class TestFomsSupplierSync(unittest.TestCase):
	def tearDown(self):
		frappe.db.rollback()

	def make_supplier(self, company="Greenphyto Pte Ltd", **values):
		doc = frappe.get_doc({
			"doctype": "Supplier",
			"supplier_name": f"TEST-Supplier {frappe.generate_hash(length=6)}",
			"supplier_type": "Company",
			"company": company,
			**values,
		})
		doc.flags.ignore_syncing = True
		return doc.insert()

	def test_code_is_generated_and_series_moves_on(self):
		from erpnext.gp_erp.controllers.buying.supplier import get_exists_series

		self.assertNotEqual(self.make_supplier().supplier_code, self.make_supplier().supplier_code)

		# the form fills the next code, saving must use it up
		code = get_exists_series("S1.####")
		supplier = self.make_supplier(supplier_code_series="S1.####", supplier_code=code)
		self.assertEqual(supplier.supplier_code, code)
		self.assertNotEqual(get_exists_series("S1.####"), code)
		self.assertEqual(
			get_exists_series("S1.####", "Supplier", supplier.name, "supplier_code_series", "supplier_code"), code
		)

	def test_only_allowed_company_is_sent(self):
		from erpnext.controllers import foms

		for company, sent in (("Greenphyto Pte Ltd", 1), ("Arber Pte Ltd", 0)):
			supplier = self.make_supplier(company)
			self.assertTrue(supplier.supplier_code)
			api = MagicMock()
			api.create_or_update_supplier.return_value = {"id": 1, "supplierID": supplier.supplier_code}
			foms._update_foms_supplier(frappe._dict(docname=supplier.name, update_type="Update"), api)
			self.assertEqual(api.create_or_update_supplier.call_count, sent, company)


class TestFomsProductSync(unittest.TestCase):
	def setUp(self):
		from erpnext.controllers import foms

		self.foms = foms
		patcher = patch.object(foms, "get_product_storage_duration", return_value=30)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)

	def create(self, code, **values):
		return self.foms.create_products({"productID": code, "productName": code, "id": 990001, **values})

	def test_product_creates_item_and_workstations(self):
		name = self.create("TEST-FOMS-PR", isSaladProduct=True)

		self.assertEqual(frappe.db.get_value("Item", name, ["stock_uom", "salad_product"]), ("Kg", 1))
		self.assertEqual(frappe.db.count("Workstation", {"item_code": name}), 3)

		# the product list has no salad key and must keep the flag
		self.create("TEST-FOMS-PR", productDesc="Changed")
		self.assertEqual(frappe.db.get_value("Item", name, ["description", "salad_product"]), ("Changed", 1))
		self.assertEqual(frappe.db.count("Workstation", {"item_code": name}), 3)

	def test_changed_product_code_keeps_one_item(self):
		name = self.create("TEST-FOMS-PR")
		self.assertEqual(self.create("TEST-FOMS-PR-NEW"), name)
		self.assertEqual(frappe.db.count("Item", {"foms_product_id": 990001}), 1)

	def test_uom_spelling(self):
		for foms_uom, uom in {"kg": "Kg", "Kg": "Kg", "KG": "Kg", "unit": "Unit", "Unit": "Unit", "l": "Litre"}.items():
			self.assertEqual(self.foms.get_uom(foms_uom), uom)
		with self.assertRaises(frappe.DoesNotExistError):
			self.foms.get_uom("TEST-no-such-uom")

	def test_product_in_unit(self):
		name = self.create("TEST-FOMS-PR", unitOfMeasurement="Unit")
		self.assertEqual(frappe.db.get_value("Item", name, "stock_uom"), "Unit")


class TestFomsMaterialReturn(unittest.TestCase):
	"""GP-091: raw material rejected in FOMS creates a draft purchase return."""

	def setUp(self):
		from erpnext.controllers import erp_api

		self.erp_api = erp_api
		self.logs = MagicMock()
		for name in ("save_log", "update_log"):
			patcher = patch.object(erp_api, name, getattr(self.logs, name))
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)

		receipt = frappe.db.sql("""
			select p.name from `tabPurchase Receipt` p
			join `tabPurchase Receipt Item` i on i.parent = p.name
			where p.docstatus = 1 and p.is_return = 0 and ifnull(p.per_returned, 0) = 0
				and ifnull(i.batch_no, '') != ''
			group by p.name having count(distinct i.batch_no) >= 3
			order by p.creation desc limit 1
		""")
		if not receipt:
			self.skipTest("no submitted Purchase Receipt with three batches")
		self.receipt = frappe.get_doc("Purchase Receipt", receipt[0][0])
		self.rows = [d for d in self.receipt.items if d.batch_no]

	def reject(self, *lines):
		items = [
			{"item_code": row.item_code, "uom": row.uom, "batch_no": row.batch_no, "return_qty": qty, **other}
			for row, qty, other in lines
		]
		name = self.erp_api.create_material_return({"return_against": self.receipt.name, "items": items})
		return frappe.get_doc("Purchase Receipt", name["purchaseReturnNo"])

	def test_only_rejected_batches_are_returned(self):
		doc = self.reject((self.rows[0], 2, {}), (self.rows[2], 1, {}))
		self.assertEqual((doc.docstatus, doc.is_return, doc.return_against), (0, 1, self.receipt.name))
		self.assertEqual(
			{d.batch_no: d.qty for d in doc.items}, {self.rows[0].batch_no: -2, self.rows[2].batch_no: -1}
		)
		# the result must land on the same log that was opened
		self.assertEqual(self.logs.save_log.call_args[0][:2], self.logs.update_log.call_args[0][:2])

	def test_same_batch_in_two_lines_is_summed(self):
		doc = self.reject((self.rows[0], 2, {}), (self.rows[0], 1, {}))
		self.assertEqual([d.qty for d in doc.items], [-3])

	def test_wrong_request_is_rejected(self):
		row = self.rows[0]
		for line in ((row, 1, {"batch_no": "NOT-IN-ERP"}), (row, 0, {}), (row, -1, {})):
			with self.assertRaises(frappe.ValidationError):
				self.reject(line)
		with self.assertRaises(frappe.ValidationError):
			self.reject()

	def test_batch_only_in_bundle(self):
		row = frappe._dict(item_code="X", uom="Kg", batch_no=None, purchase_receipt_item="R1")
		doc = frappe._dict(items=[row])
		line = frappe._dict(item_code="X", uom="kg", batch_no="B1")
		with patch.object(self.erp_api, "get_source_bundle", return_value="BUNDLE"), patch.object(
			self.erp_api, "get_batch_nos", return_value={"B1": 1}
		):
			self.assertIsNone(self.erp_api.find_return_row(doc, frappe._dict(line, batch_no="")))
			self.assertIs(self.erp_api.find_return_row(doc, line), row)
		self.assertEqual((row.batch_no, row.use_serial_batch_fields), ("B1", 1))


class TestPackagingIssue(unittest.TestCase):
	def test_batch_balance_counts_bundles(self):
		"""v15 keeps batches in the Serial and Batch Bundle: the balance must include them"""
		from erpnext.stock.doctype.batch.batch import get_batch_qty
		from erpnext.stock.report.batch_wise_balance_history.batch_wise_balance_history import (
			get_item_warehouse_batch_map,
		)

		row = frappe.db.sql(
			"""select s.item_code, s.warehouse, s.company, e.batch_no
			from `tabStock Ledger Entry` s
			inner join `tabSerial and Batch Entry` e on e.parent = s.serial_and_batch_bundle
			where s.is_cancelled = 0 and s.actual_qty < 0 and ifnull(e.batch_no, '') != ''
			order by s.creation desc limit 1""",
			as_dict=True,
		)
		if not row:
			self.skipTest("no batch issued through a bundle")
		row = row[0]
		filters = frappe._dict(
			company=row.company, item_code=row.item_code, from_date="2000-01-01", to_date="2099-12-31"
		)
		balance = get_item_warehouse_batch_map(filters, 4)[row.item_code][row.warehouse][row.batch_no].bal_qty
		self.assertAlmostEqual(
			balance, get_batch_qty(row.batch_no, row.warehouse, for_stock_levels=True, ignore_reserved_stock=True), 3
		)

	def test_validate_replaces_packaging_rows(self):
		"""validate runs on save and on submit: the packaging must stay one row"""
		name = frappe.db.get_value("Work Order Item", {"is_packaging": 1, "docstatus": 1}, "parent")
		if not name:
			self.skipTest("no Work Order with packaging")
		doc = frappe.copy_doc(frappe.get_doc("Work Order", name))
		doc.sales_order_no = doc.request_no = ""
		doc.set("required_items", [d for d in doc.required_items if not d.is_packaging])

		def add_packaging():
			doc.append("required_items", {"item_code": "TEST-PACK", "required_qty": 1, "is_packaging": 1})

		skip = (
			"validate_production_item validate_sales_order set_default_warehouse validate_warehouse_belongs_to_company "
			"check_wip_warehouse_skip get_workstation_cost calculate_operating_cost validate_qty validate_transfer_against "
			"validate_operation_time get_status validate_workstation_type reset_use_multi_level_bom set_warehouses "
			"set_packet_size set_required_items validate_non_stock_items set_is_salad_item"
		).split()
		doc.bom_no = None
		for method in skip:
			setattr(doc, method, MagicMock())
		doc.get_packaging_from_order = add_packaging
		doc.validate()
		doc.validate()
		self.assertEqual(len([d for d in doc.required_items if d.is_packaging]), 1)


class TestProcessLossRow(unittest.TestCase):
	"""Finish goods with less than the Work Order qty adds a process loss row, as in v14"""

	def make_entry(self):
		return frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"purpose": "Manufacture",
				"items": [
					{"item_code": "RM", "bom_no": "BOM", "s_warehouse": "WIP", "transfer_qty": 1, "basic_rate": 10, "set_basic_rate_manually": 1},
					{"item_code": "FG", "t_warehouse": "FG", "transfer_qty": 8, "is_finished_item": 1},
					{"item_code": "FG", "t_warehouse": "Scrap", "transfer_qty": 2, "is_process_loss": 1},
				],
			}
		)

	def test_loss_row_needs_no_source_warehouse(self):
		entry = self.make_entry()
		entry.validate_warehouse()
		self.assertEqual((entry.items[2].s_warehouse, entry.items[2].t_warehouse), (None, "Scrap"))

	def test_loss_row_shares_the_cost(self):
		entry = self.make_entry()
		with patch.object(entry, "set_rate_for_outgoing_items", return_value=10):
			entry.set_basic_rate()
		self.assertEqual([d.basic_amount for d in entry.items[1:]], [8, 2])

	def test_loss_row_is_not_added_to_stock(self):
		entry, entries = self.make_entry(), []
		with patch.object(entry, "get_sl_entries", side_effect=lambda d, args: frappe._dict(args)):
			entry.get_sle_for_target_warehouse(entries, entry.items[1])
		self.assertEqual([d.warehouse for d in entries], ["FG"])


if __name__ == "__main__":
	unittest.main()
