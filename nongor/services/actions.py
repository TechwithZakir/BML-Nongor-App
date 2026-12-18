"""What Nongor does after Sommoti's final approval: re-check hard blocks, then act (Sommoti policy 8.4, 10.3)."""

import frappe

from nongor.services.limits import headroom_for


def carry_out(link, payload: dict) -> tuple[bool, str | None]:
	rt = link.request_type_code
	if rt == "LC.OPEN":
		lc = frappe.get_doc("Nongor LC", link.entity_id)
		amount_bdt = lc_amount_bdt(lc)
		check = headroom_for(lc, amount_bdt, exclude_lc=lc.name)
		if not check["allowed"]:
			lc.db_set("status", "APPROVED_NOT_OPENED")
			return False, "Bank limit headroom fell after approval: " + ", ".join(b["limit"] for b in check["breaches"])
		lc.db_set({"status": "APPROVED", "opened_date": None})
		lc.add_comment("Info", f"Approved in Sommoti {link.sommoti_request_no}; Commercial now submits it to the bank.")
		return True, None
	if rt in ("LC.AMEND.VALUE", "LC.AMEND.TERMS"):
		frappe.db.set_value("Nongor Amendment", link.entity_id, "status", "APPROVED")
		return True, None
	if rt == "LC.DRAWDOWN":
		frappe.db.set_value("Nongor Drawdown Request", link.entity_id, {"status": "APPROVED",
			"approved_amount_fcy": (payload.get("amount_bdt_approved") or 0) / float(frappe.db.get_value("Nongor Drawdown Request", link.entity_id, "fx_rate_on_day") or 1)})
		return True, None
	return True, None


def lc_amount_bdt(lc) -> float:
	rate = frappe.db.get_value("Nongor FX Rate", {"currency_code": lc.currency_code}, "rate_to_bdt", order_by="rate_date desc") or 0
	return float(lc.lc_amount_fcy or 0) * float(rate) * (1 + float(lc.tolerance_plus_pct or 0) / 100)
