# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext.gp_erp.doctype.lazada_delivery import lazada_delivery


class TestLazadaDelivery(FrappeTestCase):
	def test_gst_comes_from_the_sales_order(self):
		so = frappe.new_doc("Sales Order")
		so.taxes_and_charges = "_Test GST 9%"
		so.append("taxes", {"charge_type": "On Net Total", "account_head": "_Test GST", "rate": 9})

		def mapped(doctype, name, table_maps, target_doc, postprocess, **kwargs):
			target = frappe.new_doc("Lazada Delivery")
			postprocess(so, target)
			return target

		with patch.object(lazada_delivery, "get_mapped_doc", mapped):
			delivery = lazada_delivery.make_lazada_delivery("_Test SO")

		self.assertEqual(delivery.taxes_and_charges, "_Test GST 9%")
		self.assertEqual([(t.account_head, t.rate) for t in delivery.taxes], [("_Test GST", 9)])
