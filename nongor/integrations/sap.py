"""SAP S/4HANA link, built and run by BergerTech (extracts by 10 January, live APIs by 1 February 2027).

Nongor reads: released PO lines, vendors, materials (every 15 minutes and on demand) and, at GRN,
whether a serial number already exists. Nongor writes nothing into SAP except the landed-cost
hand-over after the Bill of Entry (ZLC_HANDOVER), which goes through the outbox.

Site config "sap": {"base_url": "...", "client_id": "...", "client_secret": "..."} (secret from Key Vault).
Until the live APIs are up, refresh_po_cache() loads BergerTech's daily extract files from
private/files/sap_extract/ (CSV: po_lines.csv, vendors.csv, materials.csv).
"""

import csv
import os

import frappe
import requests


def _token(conf):
	r = requests.post(f"{conf['base_url']}/oauth/token", data={"grant_type": "client_credentials",
		"client_id": conf["client_id"], "client_secret": conf["client_secret"]}, timeout=15)
	r.raise_for_status()
	return r.json()["access_token"]


def _upsert_po_line(row: dict):
	key = {"po_no": row["po_no"], "po_line_no": int(row["po_line_no"])}
	name = frappe.db.get_value("Nongor Purchase Order Line", key)
	values = {**row, "po_line_no": int(row["po_line_no"]), "po_released": int(str(row.get("po_released")) in ("1", "true", "True")),
		"has_serial_clause": int(str(row.get("has_serial_clause")) in ("1", "true", "True")), "last_synced_at": frappe.utils.now_datetime()}
	if name:
		frappe.db.set_value("Nongor Purchase Order Line", name, values)
	else:
		frappe.get_doc({"doctype": "Nongor Purchase Order Line", **values}).insert(ignore_permissions=True)


def refresh_po_cache():
	conf = frappe.conf.get("sap")
	if conf:
		rows = requests.get(f"{conf['base_url']}/api/po-lines?changed_since=PT30M", timeout=30,
			headers={"Authorization": f"Bearer {_token(conf)}"}).json()["value"]
	else:
		path = frappe.get_site_path("private", "files", "sap_extract", "po_lines.csv")
		if not os.path.exists(path):
			return 0
		with open(path, newline="", encoding="utf-8-sig") as fh:
			rows = list(csv.DictReader(fh))
	for row in rows:
		_upsert_po_line(row)
	frappe.db.commit()
	return len(rows)


def serials_in_sap(material_serials: list[str]) -> set[str]:
	"""'MATERIAL|SERIAL' keys that already exist in SAP (Policy 7.4 step 2)."""
	conf = frappe.conf.get("sap")
	if not conf:
		return set()
	r = requests.post(f"{conf['base_url']}/api/serials/exists", json={"keys": material_serials}, timeout=60,
		headers={"Authorization": f"Bearer {_token(conf)}"})
	r.raise_for_status()
	return set(r.json()["existing"])
