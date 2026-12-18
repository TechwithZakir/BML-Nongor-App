"""Nongor business rules as pure Python: keys, cost maths, serial lists, calendar, limits, amendments.

No Frappe imports, so these are unit-tested directly against the policy's worked examples
(tests/test_domain.py). Controllers and services call them.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal


def round2(x: float) -> float:
	return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ---------------- keys (Policy 7.1, A2, A12) ----------------

def lc_no(bank_code: str, bank_lc_number: str) -> str:
	clean = re.sub(r"[^A-Za-z0-9]", "", bank_lc_number).upper()
	if not clean:
		raise ValueError("Bank LC number is empty")
	return f"{bank_code.upper()}{clean}"


def amendment_no(lc: str, seq: int) -> str:
	return f"{lc}-A{seq:02d}"


def shipment_no(lc: str, seq: int) -> str:
	return f"{lc}-S{seq:02d}"


def esl_id(shipment: str) -> str:
	return f"ESL-{shipment}"


def cost_pool_id(po_no: str, lc: str, shipment_seq: int) -> str:
	"""S00 is the LC-level pool for charges paid before any shipment exists (A11)."""
	return f"CP-{po_no}-{lc}-S{shipment_seq:02d}"


def non_lc_cost_pool_id(po_no: str, kind: str, ref: str) -> str:
	return f"CP-{po_no}-TT-{ref}" if kind == "TT" else f"CP-{po_no}-LOCAL-{ref}"


def application_no(year: int, seq: int) -> str:
	return f"LCA-{year}-{seq:04d}"


def primary_po(lines: list[dict]) -> str:
	"""The PO with the largest value on the LC; ties go to the lowest PO number (A12)."""
	by_po: dict[str, float] = defaultdict(float)
	for line in lines:
		by_po[line["po_no"]] += line["amount_fcy"]
	if not by_po:
		raise ValueError("No PO, no LC (Principle 1)")
	return sorted(by_po.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


# ---------------- cost maths (Policy 7.5, 9.2, 10; UTCM D2, D3) ----------------

def allocate_by_invoice_value(total_bdt: float, lines: list[dict]) -> list[dict]:
	"""Largest-remainder rounding, so allocations always add up to the total exactly."""
	basis = sum(l["basis_fcy"] for l in lines)
	if basis <= 0:
		raise ValueError("Allocation basis is zero")
	total_paisa = round(total_bdt * 100)
	rows = []
	for l in lines:
		exact = total_paisa * l["basis_fcy"] / basis
		rows.append({"id": l["id"], "basis_fcy": l["basis_fcy"], "exact": exact, "paisa": int(exact // 1)})
	remainder = total_paisa - sum(r["paisa"] for r in rows)
	for r in sorted(rows, key=lambda r: (-(r["exact"] - r["paisa"]), r["id"])):
		if remainder <= 0:
			break
		r["paisa"] += 1
		remainder -= 1
	return [{"id": r["id"], "basis_fcy": r["basis_fcy"], "allocated_bdt": r["paisa"] / 100} for r in rows]


def fx_difference(paid_bdt: float, amount_fcy: float, boe_rate: float) -> dict:
	"""BDT paid minus FCY at the Bill of Entry rate: goes to the FX Difference Pool, never to unit cost."""
	at_boe = round2(amount_fcy * boe_rate)
	return {"at_boe_rate_bdt": at_boe, "fx_difference_bdt": round2(paid_bdt - at_boe)}


def per_unit_funding_mix(events: list[dict], units: int) -> dict:
	landed: dict[str, float] = defaultdict(float)
	tax = 0.0
	for e in events:
		if e["is_landed_cost"]:
			landed[e["funding_key"]] += e["amount_bdt"]
		elif e["cost_class"] in ("RECOVERABLE_TAX", "ADVANCE_TAX"):
			tax += e["amount_bdt"]
	total = sum(landed.values())
	return {"landed_cost_bdt": round2(total), "per_unit_landed_bdt": round2(total / units),
		"per_unit_by_funding": {k: round2(v / units) for k, v in landed.items()}, "per_unit_tax_bdt": round2(tax / units)}


def duty_variance(actual_bdt: float, estimate_bdt: float | None, tolerance_pct: float = 1) -> dict:
	if not estimate_bdt:
		return {"variance_pct": None, "flagged": True, "reason": "NO_ESTIMATE"}
	pct = round2((actual_bdt - estimate_bdt) / estimate_bdt * 100)
	over = abs(pct) > tolerance_pct
	return {"variance_pct": pct, "flagged": over, "reason": "ABOVE_TOLERANCE" if over else "OK"}


def estimate_duty(av: float, r: dict) -> dict:
	"""NBR cascade: CD and RD on AV; SD on AV+CD+RD; VAT and AT on AV+CD+RD+SD; AIT on AV."""
	cd, rd = av * r["cd"] / 100, av * r["rd"] / 100
	sd_base = av + cd + rd
	sd = sd_base * r["sd"] / 100
	vat_base = sd_base + sd
	vat, at, ait = vat_base * r["vat"] / 100, vat_base * r["at"] / 100, av * r["ait"] / 100
	out = {k: round2(v) for k, v in {"cd": cd, "rd": rd, "sd": sd, "vat": vat, "at": at, "ait": ait}.items()}
	out["total"] = round2(cd + rd + sd + vat + at + ait)
	return out


# ---------------- Expected Serial List (Policy 7.4) ----------------

GENERIC_SN = re.compile(r"^[A-Za-z0-9\-/]{6,40}$")


def parse_serial_csv(text: str) -> list[dict]:
	lines = [l for l in text.lstrip("﻿").splitlines() if l.strip()]
	header = [h.strip().lower() for h in lines.pop(0).split(",")] if lines else []
	if "serial_no" not in header or "material_code" not in header:
		raise ValueError("CSV must have columns serial_no, material_code (optional: container_no, carton_no)")
	ix = {h: i for i, h in enumerate(header)}
	out = []
	for l in lines:
		c = [x.strip() for x in l.split(",")]
		out.append({"serial_no": c[ix["serial_no"]].upper(), "material_code": c[ix["material_code"]],
			"container_no": c[ix["container_no"]] if "container_no" in ix and c[ix["container_no"]] else None,
			"carton_no": c[ix["carton_no"]] if "carton_no" in ix and c[ix["carton_no"]] else None})
	return out


def validate_serial_list(rows, invoice, in_sap: set, in_app: set, fmt=GENERIC_SN) -> dict:
	seen, dups, found, bad = set(), [], defaultdict(int), []
	for r in rows:
		key = f"{r['material_code']}|{r['serial_no']}"
		if key in seen and r["serial_no"] not in dups:
			dups.append(r["serial_no"])
		seen.add(key)
		found[r["material_code"]] += 1
		if not fmt.match(r["serial_no"]):
			bad.append(r["serial_no"])
	expected = defaultdict(int)
	for l in invoice:
		expected[l["material_code"]] += l["quantity"]
	models = list(dict.fromkeys(list(expected) + list(found)))
	by_model = [{"material_code": m, "expected": expected.get(m, 0), "found": found.get(m, 0),
		"ok": expected.get(m, 0) == found.get(m, 0)} for m in models]
	unknown = [m for m in found if m not in expected]
	sap = [r["serial_no"] for r in rows if f"{r['material_code']}|{r['serial_no']}" in in_sap]
	app = [r["serial_no"] for r in rows if f"{r['material_code']}|{r['serial_no']}" in in_app]
	ok = all(c["ok"] for c in by_model) and not dups and not sap and not app and not bad and not unknown
	return {"ok": ok, "total_units": len(rows), "count_by_model": by_model, "duplicates": dups, "already_in_sap": sap,
		"already_in_app": app, "bad_format": bad, "unknown_models": unknown}


def assign_serials_to_lines(rows, invoice) -> list[dict]:
	capacity = [{**l, "left": l["quantity"]} for l in invoice]
	out = []
	for r in rows:
		line = next((l for l in capacity if l["material_code"] == r["material_code"] and l["left"] > 0), None)
		if not line:
			raise ValueError(f"No invoice capacity for {r['material_code']} {r['serial_no']}")
		line["left"] -= 1
		out.append({**r, "shipment_line": line["shipment_line"], "unit_value_fcy": line["unit_price_fcy"]})
	return out


# ---------------- calendar and cut-off (Policy 13, 14.1) ----------------

BST = timezone(timedelta(hours=6))


def is_working_day(d: date, holidays: set[str]) -> bool:
	return d.weekday() != 4 and d.isoformat() not in holidays


def add_working_days(start: date, n: int, holidays: set[str]) -> date:
	d, step, left = start, (-1 if n < 0 else 1), abs(n)
	while left > 0:
		d += timedelta(days=step)
		if is_working_day(d, holidays):
			left -= 1
	return d


def business_date(at: datetime) -> str:
	return at.astimezone(BST).date().isoformat()


def past_cutoff(business_day: str, now: datetime, cutoff: str = "21:00") -> bool:
	hh, mm = (int(x) for x in cutoff.split(":"))
	d = date.fromisoformat(business_day)
	return now > datetime(d.year, d.month, d.day, hh, mm, tzinfo=BST)


def backdate_days(event_date: str, business_day: str) -> int:
	return (date.fromisoformat(business_day) - date.fromisoformat(event_date)).days


# ---------------- bank limits: hard block, no override (8.4, A4) ----------------

def decide_headroom(request_bdt: float, chain: list[dict], today: str) -> dict:
	breaches = [l for l in chain if request_bdt > float(l["headroom_bdt"])]
	expired = [l for l in chain if str(l["sanction_expiry"]) < today]
	return {"allowed": not breaches and not expired,
		"breaches": [{"limit": b["limit_code"], "headroom_bdt": float(b["headroom_bdt"]), "short_bdt": request_bdt - float(b["headroom_bdt"])} for b in breaches],
		"expired": [e["limit_code"] for e in expired]}


# ---------------- amendments (12.2) ----------------

def classify_amendment(old_amount_fcy: float, new_amount_fcy: float, old_tenor_days=None, new_tenor_days=None) -> dict:
	if new_amount_fcy > old_amount_fcy or (new_tenor_days or 0) > (old_tenor_days or 0):
		return {"cls": "VALUE_TENOR_UP", "request_type": "LC.AMEND.VALUE"}
	if new_amount_fcy < old_amount_fcy:
		return {"cls": "VALUE_DOWN", "request_type": "LC.AMEND.TERMS"}
	return {"cls": "TERMS_ONLY", "request_type": "LC.AMEND.TERMS"}
