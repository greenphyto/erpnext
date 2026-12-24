import os
import unittest
from unittest.mock import patch

import frappe

from erpnext.gp_erp.controllers.stock import stock_reconciliation as reco

SITE_NAME = os.environ.get("FRAPPE_SITE", "test5-15")
SITES_PATH = "/workspace/development/gp-frappe-bench/sites"


def setUpModule():
	frappe.init(site=SITE_NAME, sites_path=SITES_PATH)
	frappe.connect()
	frappe.set_user("Administrator")


def tearDownModule():
	frappe.destroy()


def find_batch(finished):
	"""batch, item and Work Order from a submitted Manufacture entry"""
	rows = frappe.db.sql(
		"""select ifnull(nullif(d.batch_no, ''), e.batch_no), d.item_code, s.work_order
		from `tabStock Entry Detail` d
		join `tabStock Entry` s on s.name = d.parent
		join `tabWork Order` w on w.name = s.work_order
		left join `tabSerial and Batch Entry` e on e.parent = d.serial_and_batch_bundle
		where s.docstatus = 1 and s.purpose = 'Manufacture' and d.is_finished_item = %s
			and (d.item_code = w.production_item) = %s
			and ifnull(nullif(d.batch_no, ''), e.batch_no) is not null
		order by s.creation desc limit 1""",
		(finished, finished),
	)
	return rows[0] if rows else None


class TestRevisedQty(unittest.TestCase):
	def test_finished_batch_belongs_to_its_work_order(self):
		found = find_batch(1)
		if not found:
			self.skipTest("no finished goods batch")
		batch, item, work_order = found
		self.assertEqual(reco.get_work_order_of_batch(item, batch), work_order)

	def test_material_batch_has_no_work_order(self):
		"""a seed count was written to the Work Order that used the seeds"""
		found = find_batch(0)
		if not found:
			self.skipTest("no material batch")
		batch, item, _work_order = found
		self.assertIsNone(reco.get_work_order_of_batch(item, batch))

	def test_only_the_producing_work_order_is_updated(self):
		doc = frappe._dict(
			purpose="Stock Reconciliation",
			items=[
				frappe._dict(item_code="FG", batch_no="FG-1", qty=4.5),
				frappe._dict(item_code="SEED", batch_no="SEED-1", qty=92450),
			],
		)
		with patch.object(
			reco, "get_work_order_of_batch", side_effect=lambda item, batch: "WO-1" if item == "FG" else None
		), patch.object(frappe.db, "set_value") as set_value:
			reco.StockReconciliationGP.update_work_order_revised_qty(doc)
			set_value.assert_called_once_with("Work Order", "WO-1", "revised_qty", 4.5)
