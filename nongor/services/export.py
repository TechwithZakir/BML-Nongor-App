"""Nightly export to the Azure data lake at 21:30, finished by 22:00 (Policy 13; UTCM).

The only bulk copy of Nongor data. One folder per entity and business date, CSV with a manifest
(row counts and SHA-256), written to ADLS Gen2 with the server's managed identity. Power BI and the
UTCM engine read from the lake, never from MariaDB.

Site config: "datalake": {"account_url": "https://<acct>.dfs.core.windows.net", "filesystem": "nongor"}
"""

import csv
import hashlib
import io
import json

import frappe

ENTITIES = {
	"lc": ("Nongor LC", None), "lc_line": ("Nongor LC Line", "Nongor LC"), "amendment": ("Nongor Amendment", None),
	"shipment": ("Nongor Shipment", None), "cost_pool": ("Nongor Cost Pool", None), "cost_event": ("Nongor Cost Event", None),
	"cost_event_allocation": ("Nongor Cost Event Allocation", None), "bank_transaction": ("Nongor Bank Transaction", None),
	"drawdown": ("Nongor Drawdown Request", None), "payment_request": ("Nongor Payment Request", None),
	"bill_of_entry": ("Nongor Bill of Entry", None), "boe_line": ("Nongor BoE Line", "Nongor Bill of Entry"),
	"expected_serial": ("Nongor Expected Serial", None), "facility": ("Nongor Facility", None), "bank_limit": ("Nongor Bank Limit", None),
	"suspense": ("Nongor Suspense Item", None), "approval_link": ("Nongor Approval Link", None), "closure": ("Nongor Closure", None),
}


def _rows(doctype: str) -> list[dict]:
	return frappe.db.sql(f"select * from `tab{doctype}`", as_dict=True)


def _to_csv(rows: list[dict]) -> bytes:
	buf = io.StringIO()
	if rows:
		w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
		w.writeheader()
		for r in rows:
			w.writerow({k: ("" if v is None else v) for k, v in r.items()})
	return buf.getvalue().encode("utf-8")


def _put(path: str, data: bytes):
	conf = frappe.conf.get("datalake")
	if not conf:
		target = frappe.get_site_path("private", "datalake", path)
		import os

		os.makedirs(os.path.dirname(target), exist_ok=True)
		with open(target, "wb") as fh:
			fh.write(data)
		return
	from azure.identity import DefaultAzureCredential
	from azure.storage.filedatalake import DataLakeServiceClient

	fs = DataLakeServiceClient(conf["account_url"], credential=DefaultAzureCredential()).get_file_system_client(conf["filesystem"])
	fs.get_file_client(path).upload_data(data, overwrite=True)


def nightly_export(business_date: str | None = None) -> dict:
	day = business_date or frappe.utils.today()
	manifest = {"business_date": day, "site": frappe.local.site, "entities": {}}
	for key, (doctype, _parent) in ENTITIES.items():
		data = _to_csv(_rows(doctype))
		path = f"nongor/{key}/business_date={day}/{key}.csv"
		_put(path, data)
		manifest["entities"][key] = {"path": path, "rows": data.count(b"\n") - 1 if data else 0, "sha256": hashlib.sha256(data).hexdigest()}
	_put(f"nongor/_manifest/business_date={day}/manifest.json", json.dumps(manifest, indent=1).encode())
	cut = frappe.db.get_value("Nongor Daily Cutoff", {"business_date": day})
	if cut:
		frappe.db.set_value("Nongor Daily Cutoff", cut, "data_lake_exported_at", frappe.utils.now_datetime())
	return manifest
