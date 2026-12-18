"""21:00 daily cut-off (Policy 13): the business day closes; later entries carry the next business date."""

import frappe


def close_day():
	day = frappe.utils.today()
	if not frappe.db.exists("Nongor Daily Cutoff", {"business_date": day}):
		frappe.get_doc({"doctype": "Nongor Daily Cutoff", "business_date": day, "closed_at": frappe.utils.now_datetime()}).insert(ignore_permissions=True)
