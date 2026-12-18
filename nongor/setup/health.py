"""Checks after a restore or a release: the things that must work before users are let back in."""

import frappe
import requests


def after_restore() -> dict:
	checks = {}
	checks["database"] = bool(frappe.db.sql("select 1"))
	checks["sommoti_link"] = _ok(lambda: requests.get(f"{frappe.conf.sommoti_url}/api/method/ping", timeout=10).ok)
	checks["sap"] = _ok(lambda: bool(frappe.conf.get("sap")) and requests.get(frappe.conf.sap["base_url"] + "/health", timeout=10).ok)
	checks["data_lake_configured"] = bool(frappe.conf.get("datalake"))
	checks["locked_store_configured"] = bool(frappe.conf.get("audit_locked_store"))
	checks["microsoft_sign_in"] = bool(frappe.db.get_value("Social Login Key", {"social_login_provider": "Office 365", "enable_social_login": 1}))
	checks["production_locked"] = bool(frappe.conf.get("production_locked")) and not frappe.conf.get("server_script_enabled")
	print(frappe.as_json(checks))
	return checks


def _ok(fn):
	try:
		return bool(fn())
	except Exception:
		return False
