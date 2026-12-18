"""Every change to a controlled Nongor record is written to the insert-only Nongor Audit Log (Policy 14; A19)."""

import json

import frappe

CONTROLLED = {"Nongor LC", "Nongor Amendment", "Nongor Shipment", "Nongor Funding Plan", "Nongor Drawdown Request",
	"Nongor Payment Request", "Nongor Bill of Entry", "Nongor Clearing Bill", "Nongor Closure", "Nongor Bank Limit",
	"Nongor Facility", "Nongor Expected Serial List", "Nongor Cost Pool", "Nongor Checklist Item"}


def log_change(doc, method=None):
	if doc.doctype not in CONTROLLED or frappe.flags.in_install or frappe.flags.in_migrate:
		return
	before = doc.get_doc_before_save()
	changed = {}
	for f in doc.meta.fields:
		if f.fieldtype in ("Table", "Section Break", "Column Break"):
			continue
		old = before.get(f.fieldname) if before else None
		new = doc.get(f.fieldname)
		if str(old or "") != str(new or ""):
			changed[f.fieldname] = [old, new]
	if not changed:
		return
	frappe.get_doc({"doctype": "Nongor Audit Log", "entity_type": doc.doctype, "entity_id": doc.name,
		"action": "INSERT" if not before else "UPDATE", "before_json": json.dumps({k: v[0] for k, v in changed.items()}, default=str),
		"after_json": json.dumps({k: v[1] for k, v in changed.items()}, default=str), "user_upn": frappe.session.user,
		"user_roles": ",".join(frappe.get_roles())[:140], "client_ip": getattr(frappe.local, "request_ip", None),
		"correlation_id": getattr(frappe.local, "request_id", None) or frappe.generate_hash(length=12),
		"at": frappe.utils.now_datetime()}).insert(ignore_permissions=True)


def refuse_delete_of_controlled(doc, method=None):
	if doc.doctype in CONTROLLED and not frappe.flags.in_test:
		frappe.throw("Controlled records are never deleted. Cancel or close them instead.", frappe.PermissionError)
