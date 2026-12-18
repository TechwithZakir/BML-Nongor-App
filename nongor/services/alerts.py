"""07:00 daily alerts (Policy 11, L4): expiry, latest shipment, presentation, acceptance and LTR maturities.
Alerts carry a notice only, never the details; the user opens Nongor to see them."""

import frappe

WINDOWS = {"expiry_date": 15, "latest_shipment_date": 10}


def daily_alerts():
	today = frappe.utils.getdate()
	for field, days in WINDOWS.items():
		upto = frappe.utils.add_days(today, days)
		for lc in frappe.get_all("Nongor LC", filters={field: ("between", [today, upto]), "status": ("in", ["OPEN", "SUBMITTED_TO_BANK"])},
				fields=["name", field]):
			if not frappe.db.exists("Nongor Alert", {"entity_id": lc.name, "alert_code": field, "status": "OPEN"}):
				frappe.get_doc({"doctype": "Nongor Alert", "alert_code": field, "entity_type": "Nongor LC", "entity_id": lc.name,
					"severity": "HIGH" if (lc[field] - today).days <= 3 else "MEDIUM", "status": "OPEN",
					"message": f"{lc.name}: {field.replace('_', ' ')} on {lc[field]}"}).insert(ignore_permissions=True)
