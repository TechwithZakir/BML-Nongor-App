"""Bank limit headroom (Policy 8.4, A4): hard block, no override.

Utilisation = LCs in approval or open on the limit (current value incl. + tolerance, at today's rate)
less what has been retired. The request must fit its own limit and every parent (combined) limit.
Rows are locked FOR UPDATE so two submissions cannot both take the last headroom.
"""

import frappe

from nongor.domain import decide_headroom

OPEN_STATUSES = ("IN_APPROVAL", "APPROVED", "SUBMITTED_TO_BANK", "OPEN")


def _chain(limit_code: str) -> list[dict]:
	out, seen = [], set()
	code = limit_code
	while code and code not in seen:
		seen.add(code)
		row = frappe.db.sql("select name, limit_code, sanctioned_bdt, sanction_expiry, parent_limit from `tabNongor Bank Limit` where name=%s for update", code, as_dict=True)
		if not row:
			break
		out.append(row[0])
		code = row[0].parent_limit
	return out


def utilised_bdt(limit_code: str, exclude_lc: str | None = None) -> float:
	codes = [limit_code] + frappe.get_all("Nongor Bank Limit", filters={"parent_limit": limit_code}, pluck="name")
	rows = frappe.db.sql("""select lc.name, lc.lc_amount_fcy, lc.currency_code, lc.tolerance_plus_pct
		from `tabNongor LC` lc join `tabNongor Funding Plan` fp on fp.lc = lc.name
		where fp.opening_limit in %(codes)s and lc.status in %(st)s and lc.name != %(ex)s""",
		{"codes": tuple(codes), "st": OPEN_STATUSES, "ex": exclude_lc or ""}, as_dict=True)
	from nongor.services.actions import lc_amount_bdt

	return sum(lc_amount_bdt(frappe._dict(r)) for r in rows)


def headroom_for(lc, amount_bdt: float, exclude_lc: str | None = None) -> dict:
	plan = frappe.get_all("Nongor Funding Plan", filters={"lc": lc.name}, fields=["opening_limit"], limit=1)
	if not plan or not plan[0].opening_limit:
		return {"allowed": False, "breaches": [{"limit": "(none)", "headroom_bdt": 0, "short_bdt": amount_bdt}], "expired": [],
			"reason": "No funding plan with a bank limit (Principle 2)"}
	chain = [{"limit_code": l.limit_code, "headroom_bdt": float(l.sanctioned_bdt) - utilised_bdt(l.name, exclude_lc),
		"sanction_expiry": str(l.sanction_expiry)} for l in _chain(plan[0].opening_limit)]
	return decide_headroom(amount_bdt, chain, frappe.utils.today())
