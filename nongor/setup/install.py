import frappe

ROLES = ["Nongor Admin", "Nongor User", "Commercial", "Treasury", "Finance", "Procurement", "SCM", "DC & Logistics",
	"Factory", "Internal Audit"]


def after_install():
	frappe.db.set_single_value("System Settings", "time_zone", "Asia/Dhaka")
	for r in ROLES:
		if not frappe.db.exists("Role", r):
			frappe.get_doc({"doctype": "Role", "role_name": r, "desk_access": 1}).insert(ignore_permissions=True)
	frappe.db.commit()
