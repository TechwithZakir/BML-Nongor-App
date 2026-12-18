"""Nongor site tests: rules on save, the hard block, insert-only cost events and the nightly export.
Run: bench --site nongor.test run-tests --module nongor.tests.test_nongor_site (needs nongor.tests.e2e.setup_masters)."""

import os

import frappe
from frappe.tests import IntegrationTestCase

from nongor.tests import e2e


class TestNongorSite(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		e2e.setup_masters()

	def _lc(self, **over):
		key = "LCA-T-" + frappe.generate_hash(length=6)
		name = e2e.make_lc(key)
		lc = frappe.get_doc("Nongor LC", name)
		lc.update(over)
		return lc

	def test_n01_no_po_no_lc(self):
		lc = self._lc()
		lc.lc_lines[0].po_no = "4599999999"
		with self.assertRaisesRegex(frappe.ValidationError, "PO 4599999999"):
			lc.save()

	def test_n02_lines_must_total_the_lc_amount(self):
		lc = self._lc(lc_amount_fcy=400000)
		with self.assertRaisesRegex(frappe.ValidationError, "add up"):
			lc.save()

	def test_n03_only_sommoti_can_approve(self):
		lc = self._lc(status="APPROVED")
		with self.assertRaisesRegex(frappe.ValidationError, "Only a Sommoti decision"):
			lc.save()

	def test_n04_hard_block_when_headroom_is_short(self):
		from nongor.services.limits import headroom_for

		lc = self._lc()
		self.assertTrue(headroom_for(lc, 1_000_000)["allowed"])
		d = headroom_for(lc, 900_000_000)
		self.assertFalse(d["allowed"])
		self.assertEqual(d["breaches"][0]["limit"], "SBL-SIGHT")

	def test_n05_cost_events_are_insert_only(self):
		ev = frappe.get_doc({"doctype": "Nongor Cost Event", "cost_pool_id": "CP-4500012345-SBL0456-S00", "component_code": "LC_COMMISSION",
			"cost_class": "COST", "is_landed_cost": 1, "event_date": frappe.utils.today(), "currency_code": "USD", "amount_bdt": 75000,
			"funding_source_type": "OWN_FUND", "bank_txn_id": "BT-" + frappe.generate_hash(length=8), "source_system": "TEST",
			"posted_by": "Administrator", "posted_at": frappe.utils.now_datetime(), "correlation_id": "t"}).insert(ignore_permissions=True)
		frappe.db.commit()
		with self.assertRaises(Exception) as e:
			frappe.db.sql("update `tabNongor Cost Event` set amount_bdt=1 where name=%s", ev.name)
		self.assertIn("BFX-INSERT-ONLY", str(e.exception))
		from butterfly_core.audit import chain

		self.assertTrue(chain.verify("nongor_cost_event")["ok"])

	def test_n06_nightly_export_writes_a_manifest(self):
		from nongor.services.export import nightly_export

		m = nightly_export("2027-01-26")
		self.assertIn("lc", m["entities"])
		self.assertTrue(os.path.exists(frappe.get_site_path("private", "datalake", m["entities"]["lc"]["path"])))
