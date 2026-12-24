import os
import unittest
from unittest.mock import patch

import frappe

from erpnext.stock.page import batch_foms_details as page

SITE_NAME = os.environ.get("FRAPPE_SITE", "test5-15")
SITES_PATH = "/workspace/development/gp-frappe-bench/sites"


def setUpModule():
	frappe.init(site=SITE_NAME, sites_path=SITES_PATH)
	frappe.connect()
	frappe.set_user("Administrator")


def tearDownModule():
	frappe.destroy()


class TestBatchFomsButtons(unittest.TestCase):
	"""Buttons on the FOMS Batch Syncing page. "" is a missing quantity, 0 is a real one."""

	def state(self, erp_qty, foms_qty):
		state = page.get_button_state(erp_qty, foms_qty)
		return state["can_update_foms"], state["can_update_erp"]

	def test_missing_quantity_disables_the_button_that_would_send_it(self):
		self.assertEqual(self.state("", 5), (False, True))
		self.assertEqual(self.state(5, ""), (True, False))
		self.assertEqual(self.state("", ""), (False, False))

	def test_equal_quantities_disable_both(self):
		self.assertEqual(self.state(5, 5), (False, False))
		self.assertEqual(self.state(0, 0), (False, False))
		self.assertEqual(self.state(40.493, 40.49297), (False, False))

	def test_zero_is_not_missing(self):
		self.assertEqual(self.state(0, 5), (True, True))
		self.assertEqual(self.state(5, 0), (True, True))

	def test_nothing_to_copy_when_the_other_side_has_no_stock(self):
		self.assertEqual(self.state("", 0), (False, False))
		self.assertEqual(self.state(0, ""), (False, False))


class TestUpdateFomsBatch(unittest.TestCase):
	def update(self, stock, sync_sle=1):
		with patch.object(page.frappe, "get_value", side_effect=lambda dt, *a: "ITEM" if dt == "Batch" else 7), patch.object(
			page.frappe.db, "get_single_value", return_value=sync_sle
		), patch.object(page, "get_wip_warehouse", return_value=["WIP"]), patch.object(
			page, "get_batch_qty_all", return_value=stock
		), patch.object(page, "_update_foms_batch", return_value={"id": 1}) as send:
			return page.update_foms_batch("B", 1, 2, 10), send

	def test_warehouse_follows_the_stock_in_erp(self):
		stock = [frappe._dict(warehouse="Stores", batch_qty=10)]
		self.assertEqual(self.update(stock)[1].call_args.args[2], 7)
		# used up in ERP: keep the warehouse known by FOMS
		self.assertEqual(self.update([])[1].call_args.args[2], 2)

	def test_reports_why_nothing_was_sent(self):
		stock = [frappe._dict(warehouse=w, batch_qty=1) for w in ("A", "B")]
		for args in ((stock,), ([], 0)):
			result, send = self.update(*args)
			self.assertTrue(result["error"])
			send.assert_not_called()


class TestBatchQty(unittest.TestCase):
	def test_quantity_includes_serial_and_batch_bundles(self):
		"""v15 stores the batch in the bundle only, not in the ledger entry"""
		row = frappe.db.sql(
			"""select e.batch_no, s.warehouse from `tabStock Ledger Entry` s
			join `tabSerial and Batch Entry` e on e.parent = s.serial_and_batch_bundle
			where s.is_cancelled = 0 and ifnull(s.batch_no, '') = '' group by 1, 2 having abs(sum(e.qty)) > 0.01 limit 1"""
		)
		if not row:
			self.skipTest("no stock posted with a bundle")
		batch, warehouse = row[0]
		expected = frappe.db.sql(
			"""select ifnull((select sum(actual_qty) from `tabStock Ledger Entry`
				where is_cancelled = 0 and batch_no = %(b)s and warehouse = %(w)s), 0)
			+ (select sum(e.qty) from `tabStock Ledger Entry` s join `tabSerial and Batch Entry` e on e.parent = s.serial_and_batch_bundle
				where s.is_cancelled = 0 and ifnull(s.batch_no, '') = '' and e.batch_no = %(b)s and s.warehouse = %(w)s)""",
			{"b": batch, "w": warehouse},
		)[0][0]
		found = {d.warehouse: d.batch_qty for d in page.get_batch_qty_all(batch_no=batch)}
		self.assertAlmostEqual(found.get(warehouse, 0), expected, 4)
