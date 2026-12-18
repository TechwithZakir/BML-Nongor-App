"""Nongor business rules against the policy's worked examples. Pure Python: `pytest`."""

from datetime import date, datetime, timezone

import pytest

from nongor.domain import (add_working_days, allocate_by_invoice_value, amendment_no, assign_serials_to_lines,
	backdate_days, classify_amendment, cost_pool_id, decide_headroom, duty_variance, esl_id, estimate_duty,
	fx_difference, is_working_day, lc_no, non_lc_cost_pool_id, parse_serial_csv, past_cutoff, per_unit_funding_mix,
	primary_po, shipment_no, validate_serial_list)


def test_keys_follow_the_worked_example():
	lc = lc_no("SBL", "0456")
	assert lc == "SBL0456"
	assert shipment_no(lc, 1) == "SBL0456-S01" and amendment_no(lc, 2) == "SBL0456-A02"
	assert cost_pool_id("4500012345", lc, 1) == "CP-4500012345-SBL0456-S01"
	assert cost_pool_id("4500012345", lc, 0) == "CP-4500012345-SBL0456-S00"
	assert esl_id("SBL0456-S01") == "ESL-SBL0456-S01"
	assert non_lc_cost_pool_id("4500099999", "TT", "TT-2027-0001") == "CP-4500099999-TT-TT-2027-0001"


def test_primary_po_largest_value_ties_lowest():
	assert primary_po([{"po_no": "B", "amount_fcy": 10}, {"po_no": "A", "amount_fcy": 10}, {"po_no": "C", "amount_fcy": 5}]) == "A"
	with pytest.raises(ValueError, match="No PO, no LC"):
		primary_po([])


RATE = 123.145
EVENTS = [
	{"amount_bdt": 20000 * RATE, "is_landed_cost": True, "cost_class": "INVOICE_PAYMENT", "funding_key": "OWN_FUND"},
	{"amount_bdt": 80000 * RATE, "is_landed_cost": True, "cost_class": "INVOICE_PAYMENT", "funding_key": "LTR-0123"},
	{"amount_bdt": 75000, "is_landed_cost": True, "cost_class": "COST", "funding_key": "OWN_FUND"},
	{"amount_bdt": 3000000, "is_landed_cost": True, "cost_class": "COST", "funding_key": "OD-0007"},
	{"amount_bdt": 120000, "is_landed_cost": True, "cost_class": "COST", "funding_key": "OWN_FUND"},
	{"amount_bdt": 2400000, "is_landed_cost": False, "cost_class": "RECOVERABLE_TAX", "funding_key": "OD-0007"},
]


def test_worked_example_landed_cost_31019_per_tv():
	r = per_unit_funding_mix(EVENTS, 500)
	assert r["landed_cost_bdt"] == 15509500 and r["per_unit_landed_bdt"] == 31019
	assert r["per_unit_by_funding"] == {"OWN_FUND": 5315.8, "LTR-0123": 19703.2, "OD-0007": 6000}
	assert r["per_unit_tax_bdt"] == 4800


def test_fx_difference_kept_out_of_unit_cost():
	assert fx_difference(80000 * RATE + 28400, 80000, RATE) == {"at_boe_rate_bdt": 9851600, "fx_difference_bdt": 28400}
	assert fx_difference(20000 * RATE - 4900, 20000, RATE)["fx_difference_bdt"] == -4900


def test_allocation_sums_exactly_and_weights_by_value():
	a = allocate_by_invoice_value(100, [{"id": 1, "basis_fcy": 1}, {"id": 2, "basis_fcy": 1}, {"id": 3, "basis_fcy": 1}])
	assert [x["allocated_bdt"] for x in a] == [33.34, 33.33, 33.33] and round(sum(x["allocated_bdt"] for x in a), 6) == 100
	b = allocate_by_invoice_value(75000, [{"id": 1, "basis_fcy": 60000}, {"id": 2, "basis_fcy": 40000}])
	assert [x["allocated_bdt"] for x in b] == [45000, 30000]


def test_duty_variance_and_nbr_cascade():
	assert duty_variance(101.5, 100)["flagged"] and not duty_variance(100.9, 100)["flagged"]
	assert duty_variance(100, None)["reason"] == "NO_ESTIMATE"
	e = estimate_duty(1000, {"cd": 25, "sd": 20, "rd": 3, "vat": 15, "at": 5, "ait": 5})
	assert {k: e[k] for k in ("cd", "rd", "sd", "vat", "at", "ait")} == {"cd": 250, "rd": 30, "sd": 256, "vat": 230.4, "at": 76.8, "ait": 50}


INVOICE = [{"shipment_line": 11, "material_code": "TV55", "quantity": 2, "unit_price_fcy": 200},
	{"shipment_line": 12, "material_code": "TV43", "quantity": 1, "unit_price_fcy": 150}]


def test_serial_list_clean_and_assigned():
	rows = parse_serial_csv("serial_no,material_code\nSN0000001,TV55\nSN0000002,TV55\nSN0000003,TV43")
	assert validate_serial_list(rows, INVOICE, set(), set())["ok"]
	assert [r["shipment_line"] for r in assign_serials_to_lines(rows, INVOICE)] == [11, 11, 12]


def test_serial_list_rejects_mismatch_duplicates_and_sap_serials():
	rows = parse_serial_csv("serial_no,material_code\nSN0000001,TV55\nSN0000001,TV55\nSN0000009,TV43")
	v = validate_serial_list(rows, INVOICE, {"TV43|SN0000009"}, set())
	assert not v["ok"] and v["duplicates"] == ["SN0000001"] and v["already_in_sap"] == ["SN0000009"]


def test_calendar_and_cutoff():
	thu = date(2027, 1, 7)
	assert not is_working_day(date(2027, 1, 8), set())
	assert add_working_days(thu, 1, set()) == date(2027, 1, 9)
	assert add_working_days(thu, 1, {"2027-01-09"}) == date(2027, 1, 10)
	assert not past_cutoff("2027-01-10", datetime(2027, 1, 10, 14, 59, tzinfo=timezone.utc))
	assert past_cutoff("2027-01-10", datetime(2027, 1, 10, 15, 1, tzinfo=timezone.utc))
	assert backdate_days("2027-01-07", "2027-01-10") == 3


def test_limit_hard_block_no_override():
	chain = [{"limit_code": "SBL-SIGHT", "headroom_bdt": 50_000_000, "sanction_expiry": "2027-12-31"},
		{"limit_code": "SBL-COMBINED", "headroom_bdt": 10_000_000, "sanction_expiry": "2027-12-31"}]
	d = decide_headroom(12_000_000, chain, "2027-01-10")
	assert not d["allowed"] and d["breaches"][0]["limit"] == "SBL-COMBINED" and d["breaches"][0]["short_bdt"] == 2_000_000
	assert decide_headroom(5_000_000, chain, "2027-01-10")["allowed"]
	assert not decide_headroom(1, [{"limit_code": "X", "headroom_bdt": 9e9, "sanction_expiry": "2026-12-31"}], "2027-01-10")["allowed"]


def test_amendment_routing():
	assert classify_amendment(100, 120)["request_type"] == "LC.AMEND.VALUE"
	assert classify_amendment(100, 100, 90, 120)["request_type"] == "LC.AMEND.VALUE"
	assert classify_amendment(100, 100)["request_type"] == "LC.AMEND.TERMS"
	assert classify_amendment(100, 80)["cls"] == "VALUE_DOWN"
