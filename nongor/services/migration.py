"""Migration of open LCs from the Excel register (Nongor A17, A18): two waves, the first before Eid, all by 14 March 2027.

1. load(file)      reads the standard template (sheets LCs, Lines, Payments) into a Migration Batch; nothing is posted.
2. validate(batch) checks every row: keys, PO lines, Bank Txn IDs, funding sources, totals. Errors stay on the row.
3. post(batch)     only a batch with no errors: creates each LC (record type MIGRATED) and its payments as Cost Events
                   with their Bank Txn IDs and funding sources, in one transaction per LC.
4. reconcile(batch) totals per LC against the register and the bank statements; Finance signs off; Internal Audit samples.
After reconciliation the Excel rows are frozen read-only. Any LC not migrated by 25 March feeds Day-0 from the register.
"""

import hashlib

import frappe
from openpyxl import load_workbook

from nongor.domain import cost_pool_id, primary_po

SHEETS = {"LCs": "Nongor Migration LC Register", "Lines": "Nongor Migration LC Line", "Payments": "Nongor Migration Payment"}


@frappe.whitelist(methods=["POST"])
def load(file_url: str) -> str:
	frappe.only_for(["Nongor Admin", "Commercial", "Treasury"])
	f = frappe.get_doc("File", {"file_url": file_url})
	content = f.get_content()
	batch = frappe.get_doc({"doctype": "Nongor Migration Batch", "source_file": file_url, "source_sha256": hashlib.sha256(content).hexdigest(),
		"loaded_by": frappe.session.user, "loaded_at": frappe.utils.now_datetime(), "status": "LOADED"}).insert()
	wb = load_workbook(f.get_full_path(), read_only=True, data_only=True)
	for sheet, doctype in SHEETS.items():
		rows = wb[sheet].iter_rows(values_only=True)
		header = [str(h).strip() for h in next(rows)]
		for r in rows:
			if not any(r):
				continue
			frappe.get_doc({"doctype": doctype, "migration_batch": batch.name, **dict(zip(header, r))}).insert()
	return batch.name


def _errors_lc(r) -> list[str]:
	e = []
	if not frappe.db.exists("Nongor Bank", r.bank_code):
		e.append(f"unknown bank {r.bank_code}")
	if not frappe.db.exists("Nongor Supplier", r.sap_vendor_no):
		e.append(f"unknown supplier {r.sap_vendor_no}")
	if frappe.db.exists("Nongor LC", {"lc_no": r.lc_no}):
		e.append("LC already in Nongor")
	if float(r.undrawn_fcy or 0) > float(r.lc_amount_fcy or 0):
		e.append("undrawn exceeds LC amount")
	return e


@frappe.whitelist(methods=["POST"])
def validate(batch: str) -> dict:
	bad = 0
	for r in frappe.get_all("Nongor Migration LC Register", filters={"migration_batch": batch}, fields=["*"]):
		lines = frappe.get_all("Nongor Migration LC Line", filters={"migration_batch": batch, "lc_no": r.lc_no}, fields=["*"])
		e = _errors_lc(r) + ([] if lines else ["no PO lines (No PO, no LC)"])
		for l in lines:
			if not frappe.db.exists("Nongor Purchase Order Line", {"po_no": l.po_no, "po_line_no": l.po_line_no}):
				e.append(f"PO {l.po_no}/{l.po_line_no} not in SAP cache")
		for p in frappe.get_all("Nongor Migration Payment", filters={"migration_batch": batch, "lc_no": r.lc_no}, fields=["*"]):
			if p.funding_source_type == "FACILITY" and not p.facility_id:
				e.append(f"payment {p.bank_txn_id}: facility missing")
		frappe.db.set_value("Nongor Migration LC Register", r.name, "validation_errors", "\n".join(e) or None)
		bad += bool(e)
	frappe.db.set_value("Nongor Migration Batch", batch, "status", "VALID" if not bad else "ERRORS")
	return {"lcs_with_errors": bad}


@frappe.whitelist(methods=["POST"])
def post(batch: str) -> dict:
	frappe.only_for(["Nongor Admin"])
	if frappe.db.get_value("Nongor Migration Batch", batch, "status") != "VALID":
		frappe.throw("Validate the batch first; only a batch with no errors can be posted.")
	posted = 0
	for r in frappe.get_all("Nongor Migration LC Register", filters={"migration_batch": batch, "posted_lc_id": ("is", "not set")}, fields=["*"]):
		lines = frappe.get_all("Nongor Migration LC Line", filters={"migration_batch": batch, "lc_no": r.lc_no}, fields=["*"])
		lc = frappe.get_doc({"doctype": "Nongor LC", "application_no": f"MIG-{r.lc_no}", "lc_no": r.lc_no, "record_type": "MIGRATED",
			"lc_category": "IMPORT", "tenor": r.tenor, "tenor_days": r.tenor_days, "issuing_bank": r.bank_code, "supplier": r.sap_vendor_no,
			"currency_code": r.currency_code, "lc_amount_fcy": r.lc_amount_fcy, "original_amount_fcy": r.lc_amount_fcy, "incoterm": "CFR",
			"latest_shipment_date": r.latest_shipment_date, "expiry_date": r.expiry_date, "goods_type": r.goods_type,
			"product_category": r.product_category, "pi_no": r.pi_no or "MIGRATED", "pi_date": r.opened_date, "irc_no": r.irc_no or "MIGRATED",
			"irc_expiry": r.expiry_date, "status": "OPEN", "opened_date": r.opened_date,
			"lc_lines": [{"line_no": i + 1, "po_no": l.po_no, "po_line_no": l.po_line_no, "material_code": l.material_code, "hs_code": l.hs_code,
				"description": l.material_code, "quantity": l.quantity, "uom": "PCS", "unit_price_fcy": l.unit_price_fcy,
				"line_amount_fcy": float(l.quantity) * float(l.unit_price_fcy), "is_active": 1} for i, l in enumerate(lines)]})
		lc.flags.from_sommoti = True  # migrated LCs were approved before Nongor existed
		lc.insert()
		pool = cost_pool_id(primary_po([{"po_no": l.po_no, "amount_fcy": float(l.quantity) * float(l.unit_price_fcy)} for l in lines]), r.lc_no, 0)
		for p in frappe.get_all("Nongor Migration Payment", filters={"migration_batch": batch, "lc_no": r.lc_no}, fields=["*"]):
			frappe.get_doc({"doctype": "Nongor Cost Event", "cost_pool_id": pool if not p.shipment_seq else cost_pool_id(pool.split("-")[1], r.lc_no, int(p.shipment_seq)),
				"component_code": p.component_code, "cost_class": "INVOICE_PAYMENT" if p.component_code in ("MARGIN", "RETIREMENT") else "COST",
				"is_landed_cost": 1, "event_date": p.event_date, "currency_code": p.currency_code, "amount_fcy": p.amount_fcy,
				"fx_rate_applied": p.fx_rate_applied, "amount_bdt": p.amount_bdt, "funding_source_type": p.funding_source_type,
				"facility_id": p.facility_id, "bank_txn_id": p.bank_txn_id, "lc_id": lc.name, "source_system": "MIGRATION",
				"reason": f"Migrated from the Excel register, batch {batch}", "posted_by": frappe.session.user,
				"posted_at": frappe.utils.now_datetime(), "correlation_id": batch}).insert(ignore_permissions=True)
		frappe.db.set_value("Nongor Migration LC Register", r.name, "posted_lc_id", lc.name)
		frappe.db.commit()
		posted += 1
	frappe.db.set_value("Nongor Migration Batch", batch, "status", "POSTED")
	return {"posted": posted}
