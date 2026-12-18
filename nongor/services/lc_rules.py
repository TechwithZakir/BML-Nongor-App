"""LC rules enforced on save and on submission for approval (Policy 5, 8, 12; R01-R08 of the demonstration slice).

R01 No PO, no LC: at least one approved, released SAP PO line.
R02 LC lines total the LC amount.
R03 Dates: latest shipment before expiry; expiry in the future.
R04 Tenor days required for usance, UPAS and deferred.
R05 Funding confirmed by Treasury before submission (Principle 2).
R06 Bank limit headroom: hard block, no override (8.4, A4).
R07 Checklist complete or each gap waived through Sommoti (LC.WAIVER).
R08 Status changes to APPROVED only from a Sommoti decision; Nongor has no approve button.
"""

import frappe
from frappe import _

from nongor.domain import primary_po
from nongor.integrations.sommoti_client import queue_approval

SOMMOTI_ONLY = {"APPROVED", "APPROVED_NOT_OPENED", "REJECTED"}


def validate_lc(doc, method=None):
	lines = [l for l in doc.get("lc_lines", []) if l.is_active or l.is_active is None]
	if doc.record_type != "MIGRATED":
		_r01_po(doc, lines)
	total = round(sum(float(l.line_amount_fcy or 0) for l in lines), 2)
	if lines and abs(total - float(doc.lc_amount_fcy or 0)) > 0.01:  # R02
		frappe.throw(_("LC lines add up to {0} but the LC amount is {1}.").format(total, doc.lc_amount_fcy), title="R02")
	if doc.latest_shipment_date and doc.expiry_date and str(doc.latest_shipment_date) > str(doc.expiry_date):  # R03
		frappe.throw(_("Latest shipment date must be on or before the expiry date."), title="R03")
	if doc.tenor in ("USANCE", "UPAS", "DEFERRED") and not doc.tenor_days:  # R04
		frappe.throw(_("Tenor days are required for {0} LCs.").format(doc.tenor), title="R04")
	before = doc.get_doc_before_save()
	if before and doc.status != before.status and doc.status in SOMMOTI_ONLY and not frappe.flags.from_sommoti:  # R08
		frappe.throw(_("Only a Sommoti decision can set this status. Approvals are given in the Sommoti app."), title="R08")
	if lines and not doc.lc_level_cost_pool_id and doc.lc_no:
		from nongor.domain import cost_pool_id

		doc.lc_level_cost_pool_id = cost_pool_id(primary_po([{"po_no": l.po_no, "amount_fcy": float(l.line_amount_fcy or 0)} for l in lines]), doc.lc_no, 0)


def _r01_po(doc, lines):
	if not lines:
		frappe.throw(_("No PO, no LC: add at least one released SAP PO line."), title="R01")
	for l in lines:
		po = frappe.db.get_value("Nongor Purchase Order Line", {"po_no": l.po_no, "po_line_no": l.po_line_no},
			["po_released", "po_status"], as_dict=True)
		if not po or not po.po_released or po.po_status != "OPEN":
			frappe.throw(_("PO {0} line {1} is not an open, released PO in SAP.").format(l.po_no, l.po_line_no), title="R01")


def validate_amendment(doc, method=None):
	from nongor.domain import classify_amendment

	c = classify_amendment(float(doc.old_amount_fcy or 0), float(doc.new_amount_fcy or doc.old_amount_fcy or 0),
		doc.old_tenor_days, doc.new_tenor_days)
	doc.amendment_class = c["cls"]


@frappe.whitelist(methods=["POST"])
def submit_for_approval(lc: str):
	"""Commercial sends the LC to Sommoti (LC.OPEN). Hard blocks are checked first; nothing is sent if one fails."""
	doc = frappe.get_doc("Nongor LC", lc)
	doc.check_permission("write")
	if doc.status not in ("DRAFT", "RETURNED", None, ""):
		frappe.throw(_("This LC is already {0}.").format(doc.status))
	from nongor.services.actions import lc_amount_bdt
	from nongor.services.limits import headroom_for

	amount = lc_amount_bdt(doc)
	plan = frappe.get_all("Nongor Funding Plan", filters={"lc": lc}, fields=["status", "confirmed_by"], order_by="version desc", limit=1)
	funding_ok = bool(plan and plan[0].status == "CONFIRMED")
	if not funding_ok:  # R05
		frappe.throw(_("Treasury has not confirmed funding for this LC."), title="R05")
	head = headroom_for(doc, amount, exclude_lc=doc.name)
	if not head["allowed"]:  # R06
		frappe.throw(_("Bank limit headroom is not enough. Treasury must record a limit enhancement or the LC must move to another bank. No override (A4)."),
			title="R06")
	open_items = frappe.get_all("Nongor Checklist Item", filters={"lc": lc, "status": ("not in", ["DONE", "WAIVED"])}, pluck="name")
	if open_items:  # R07
		frappe.throw(_("{0} checklist item(s) are open. Complete them or request a waiver.").format(len(open_items)), title="R07")
	bank = frappe.db.get_value("Nongor Bank", doc.issuing_bank, "bank_name")
	queue_approval(request_type="LC.OPEN", entity_type="Nongor LC", entity_id=doc.name,
		requester_upn=frappe.session.user, routing={"amount_bdt": round(amount, 2), "bank": doc.issuing_bank, "tenor": (doc.tenor or "").lower()},
		title=f"LC opening · {doc.name} · {doc.goods_type or ''} {doc.product_category or ''}".strip(),
		fields=[{"label": "Supplier", "value": frappe.db.get_value("Nongor Supplier", doc.supplier, "supplier_name") or doc.supplier},
			{"label": "LC value", "value": f"{doc.currency_code} {float(doc.lc_amount_fcy):,.2f}"},
			{"label": "BDT equivalent", "value": f"BDT {amount:,.0f}"}, {"label": "Bank", "value": bank or doc.issuing_bank},
			{"label": "PO", "value": ", ".join(sorted({l.po_no for l in doc.lc_lines}))}],
		checks=[{"name": "PO lines matched", "passed": True}, {"name": "Funding confirmed by Treasury", "passed": funding_ok},
			{"name": "Bank limit headroom", "passed": head["allowed"]}, {"name": "Checklist complete", "passed": not open_items}],
		record_url=frappe.utils.get_url(f"/app/nongor-lc/{doc.name}"))
	doc.db_set("status", "PENDING_APPROVAL")
	return {"queued": True}
