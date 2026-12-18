"""Two-site end-to-end helpers (Nongor side). Used by tools/e2e_two_sites.sh, never in production."""

import frappe


def _ins(doctype, **v):
	key = {"Nongor Currency": "currency_code", "Nongor Bank": "bank_code", "Nongor Supplier": "sap_vendor_no",
		"Nongor Bank Limit": "limit_code"}.get(doctype)
	if key and frappe.db.exists(doctype, v[key]):
		return frappe.get_doc(doctype, v[key])
	return frappe.get_doc({"doctype": doctype, **v}).insert(ignore_permissions=True)


def setup_masters():
	_ins("Nongor Currency", currency_code="USD", currency_name="US Dollar", minor_units=2, is_active=1)
	if not frappe.db.exists("Nongor FX Rate", {"currency_code": "USD"}):
		_ins("Nongor FX Rate", rate_date=frappe.utils.today(), currency_code="USD", rate_type="BC_SELLING", rate_to_bdt=123.145, source="TEST")
	_ins("Nongor Bank", bank_code="SBL", bank_name="Bank Alpha", is_active=1)
	_ins("Nongor Supplier", sap_vendor_no="V100045", supplier_name="Shenzhen Example Electronics Co.", country_code="CN", is_active=1)
	_ins("Nongor Bank Limit", bank="SBL", limit_code="SBL-SIGHT", limit_type="LC_SIGHT", sanctioned_bdt=500_000_000,
		sanction_date="2026-07-01", sanction_expiry="2027-12-31", is_active=1)
	for line in (1, 2):
		if not frappe.db.exists("Nongor Material", f"TV43-CKD-{line}"):
			frappe.get_doc({"doctype": "Nongor Material", "material_code": f"TV43-CKD-{line}", "description": '43" TV CKD kit',
				"product_category": "TV", "goods_type": "CKD", "base_uom": "SET", "is_active": 1}).insert(ignore_permissions=True)
		if not frappe.db.exists("Nongor Purchase Order Line", {"po_no": "4500012345", "po_line_no": line}):
			_ins("Nongor Purchase Order Line", po_no="4500012345", po_line_no=line, sap_vendor_no="V100045", material_code=f"TV43-CKD-{line}",
				order_qty=675, uom="SET", unit_price_fcy=252.5925926, currency_code="USD", po_released=1, po_status="OPEN", po_date="2026-12-10")
	frappe.db.commit()


def make_lc(key: str) -> str:
	lc = frappe.get_doc({"doctype": "Nongor LC", "application_no": key, "record_type": "NEW", "lc_category": "IMPORT", "tenor": "SIGHT",
		"issuing_bank": "SBL", "supplier": "V100045", "currency_code": "USD", "lc_amount_fcy": 341000, "original_amount_fcy": 341000,
		"incoterm": "CFR", "latest_shipment_date": "2027-03-15", "expiry_date": "2027-03-31", "goods_type": "CKD", "status": "DRAFT", "product_category": "TV", "pi_no": "PI-SZ-2026-118",
		"pi_date": "2026-12-08", "irc_no": "IRC-260001", "irc_expiry": "2027-06-30",
		"lc_lines": [{"line_no": i, "po_no": "4500012345", "po_line_no": i, "material_code": f"TV43-CKD-{i}", "description": '43" TV CKD kit', "hs_code": "8528.72.00", "quantity": 675, "uom": "SET",
			"unit_price_fcy": 252.5925926, "line_amount_fcy": 170500, "is_active": 1} for i in (1, 2)]}).insert(ignore_permissions=True)
	frappe.get_doc({"doctype": "Nongor Funding Plan", "lc": lc.name, "version": 1, "opening_limit": "SBL-SIGHT", "margin_pct": 20, "margin_amount_fcy": 68200, "margin_source_type": "OWN_FUND", "retirement_route": "LTR",
		"status": "CONFIRMED", "prepared_by": "Administrator", "confirmed_by": "Administrator"}).insert(ignore_permissions=True)
	frappe.db.commit()
	return lc.name


def submit(lc: str):
	from nongor.services.lc_rules import submit_for_approval

	upn = "r.karim@butterfly.example"  # the requester must also be an active person in Sommoti
	if not frappe.db.exists("User", upn):
		frappe.get_doc({"doctype": "User", "email": upn, "first_name": "Rashed Karim", "send_welcome_email": 0,
			"roles": [{"role": "Nongor User"}, {"role": "Commercial"}]}).insert(ignore_permissions=True)
	frappe.set_user(upn)
	out = submit_for_approval(lc)
	frappe.set_user("Administrator")
	frappe.db.commit()
	return out


def state(lc: str) -> dict:
	link = frappe.get_all("Nongor Approval Link", filters={"entity_id": lc}, fields=["status", "sommoti_request_no", "carried_out"], limit=1)
	return {"lc_status": frappe.db.get_value("Nongor LC", lc, "status"), "link": link[0] if link else None,
		"events": frappe.db.count("Nongor Approval Event", {"sommoti_request_no": link[0].sommoti_request_no}) if link else 0}
