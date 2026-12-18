"""Nongor's side of the Sommoti interface (Sommoti policy 10, M22).

Nongor never approves anything itself and has no approve button. It:
1. queues an approval in the same transaction as the business change (Approval Link, PENDING_SUBMIT);
2. pushes it to the Sommoti site every minute until accepted (push_outbox);
3. receives each decision on a signed endpoint, once only (receive_event, Nongor Inbox dedupe);
4. on a final approval, re-checks its hard blocks, acts, and reports carried out or not;
5. checks every night that each LC and its approval agree (nightly_agreement_check).

Site config (values from Azure Key Vault at deploy):
  sommoti_url            https://sommoti.<domain>
  sommoti_api_key / sommoti_api_secret   Nongor's own identity on the Sommoti site
  sommoti_callback_secret               shared secret that signs deliveries (HMAC-SHA256)
"""

import hashlib
import hmac
import json
import uuid

import frappe
import requests

TIMEOUT = 15


def _conf(key):
	v = frappe.conf.get(key)
	if not v:
		frappe.throw(f"{key} is not configured for this site")
	return v


def _call(method: str, path: str, **data):
	url = f"{_conf('sommoti_url').rstrip('/')}/api/method/sommoti.api.{path}"
	headers = {"Authorization": f"token {_conf('sommoti_api_key')}:{_conf('sommoti_api_secret')}", "Accept": "application/json"}
	if method == "GET":
		r = requests.get(url, params=data, headers=headers, timeout=TIMEOUT)
	else:
		r = requests.post(url, json=data, headers=headers, timeout=TIMEOUT)
	body = r.json().get("message", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
	if r.status_code >= 500 or not isinstance(body, dict):
		raise RuntimeError(f"Sommoti {path} failed: HTTP {r.status_code}")
	return body  # {"ok": True, "data": ...} or {"ok": False, "error": {...}}


# ---------------- 1. queue, in the business transaction ----------------

def queue_approval(*, request_type: str, entity_type: str, entity_id: str, requester_upn: str, routing: dict,
		title: str, fields: list[dict], checks: list[dict], record_url: str, decide_by: str | None = None) -> str:
	prev = frappe.get_all("Nongor Approval Link", filters={"entity_type": entity_type, "entity_id": entity_id,
		"request_type_code": request_type}, fields=["revision", "sommoti_request_no", "status"], order_by="revision desc", limit=1)
	revision = (prev[0].revision if prev else 0) + 1
	key = str(uuid.uuid4())
	card = {"title": title, "fields": fields, "checks": [{"name": c["name"], "result": "pass" if c.get("passed") else "flag",
		"note": c.get("note")} for c in checks], "attachments": []}
	frappe.get_doc({"doctype": "Nongor Approval Link", "request_type_code": request_type, "entity_type": entity_type,
		"entity_id": entity_id, "revision": revision, "submission_key": key, "routing_fields_json": json.dumps(routing),
		"summary_card_json": json.dumps({**card, "record_url": record_url, "decide_by": decide_by, "requester": requester_upn,
			"resubmit_of": prev[0].sommoti_request_no if prev and prev[0].status == "RETURNED" else None}),
		"status": "PENDING_SUBMIT", "submitted_by": requester_upn}).insert(ignore_permissions=True)
	return key


# ---------------- 2. push ----------------

def push_outbox():
	for link in frappe.get_all("Nongor Approval Link", filters={"status": ("in", ["PENDING_SUBMIT", "SUBMIT_FAILED"])},
			fields=["name", "request_type_code", "entity_id", "revision", "routing_fields_json", "summary_card_json"], limit=50):
		card = json.loads(link.summary_card_json)
		req = {"type_code": link.request_type_code, "app_record_id": link.entity_id, "app_revision": link.revision,
			"requester": card.pop("requester"), "source": "person", "routing": json.loads(link.routing_fields_json),
			"card": {k: card[k] for k in ("title", "fields", "checks", "attachments")}, "deep_link": card.pop("record_url"),
			"decide_by": card.pop("decide_by"), "submission_key": link.name}
		resub = card.get("resubmit_of")
		try:
			res = _call("POST", "resubmit", request_no=resub, request=req) if resub else _call("POST", "submit", request=req)
			if res.get("ok"):
				no = res["data"]["request_no"]
				frappe.db.set_value("Nongor Approval Link", link.name, {"status": "SUBMITTED", "sommoti_request_no": no,
					"submitted_at": frappe.utils.now_datetime()})
				_set_entity_request(link, no)
			else:
				frappe.db.set_value("Nongor Approval Link", link.name, "status", "SUBMIT_FAILED")
				frappe.log_error(json.dumps(res.get("error")), f"Sommoti refused {link.name}")
		except Exception as e:
			frappe.db.set_value("Nongor Approval Link", link.name, "status", "SUBMIT_FAILED")
			frappe.log_error(str(e)[:500], "Sommoti unreachable")
		frappe.db.commit()


def _set_entity_request(link, request_no):
	if link.request_type_code == "LC.OPEN":
		frappe.db.set_value("Nongor LC", link.entity_id, {"sommoti_request_no": request_no, "status": "IN_APPROVAL"})


# ---------------- 3-4. receive, act, report ----------------

@frappe.whitelist(allow_guest=True, methods=["POST"])
def receive_event():
	"""Sommoti delivers each event here. Signed; processed once; a 200 tells Sommoti to stop retrying."""
	body = frappe.request.get_data()
	sig = frappe.get_request_header("X-Sommoti-Signature") or ""
	expected = hmac.new(_conf("sommoti_callback_secret").encode(), body, hashlib.sha256).hexdigest()
	if not hmac.compare_digest(sig, expected):
		frappe.local.response["http_status_code"] = 401
		return {"ok": False}
	ev = json.loads(body)
	frappe.set_user("Administrator")
	return process_event(ev)


def process_event(ev: dict) -> dict:
	if frappe.db.exists("Nongor Inbox", {"message_id": ev["event_id"]}):
		return {"ok": True, "duplicate": True}
	frappe.get_doc({"doctype": "Nongor Inbox", "message_id": ev["event_id"], "source": "SOMMOTI", "message_type": ev["event_type"],
		"received_at": frappe.utils.now_datetime()}).insert(ignore_permissions=True)
	payload = ev.get("payload") or {}
	frappe.get_doc({"doctype": "Nongor Approval Event", "event_id": ev["event_id"], "sommoti_request_no": ev["request_no"],
		"event_type": ev["event_type"], "outcome": payload.get("outcome") or payload.get("action"), "step_name": payload.get("role"),
		"decided_by": payload.get("actor"), "payload_json": json.dumps(payload), "received_at": frappe.utils.now_datetime(),
		"processed_at": frappe.utils.now_datetime()}).insert(ignore_permissions=True)
	link = frappe.get_all("Nongor Approval Link", filters={"sommoti_request_no": ev["request_no"]}, fields=["*"], order_by="revision desc", limit=1)
	if not link:
		return {"ok": True, "unknown_request": True}
	link = link[0]
	status = {"request.returned": "RETURNED", "request.withdrawn": "WITHDRAWN", "request.lapsed": "LAPSED", "step.opened": "IN_PROGRESS",
		"step.decided": "IN_PROGRESS"}.get(ev["event_type"])
	if ev["event_type"] == "request.final":
		status = {"approved": "APPROVED", "approved_lower": "APPROVED_LOWER", "rejected": "REJECTED"}[payload["outcome"]]
	if status:
		frappe.db.set_value("Nongor Approval Link", link.name, {"status": status, "last_event_at": frappe.utils.now_datetime(),
			"approved_amount": payload.get("amount_bdt_approved") or 0,
			"final_outcome_at": frappe.utils.now_datetime() if ev["event_type"] == "request.final" else None})
	if status in ("APPROVED", "APPROVED_LOWER"):
		from nongor.services.actions import carry_out

		done, reason = carry_out(link, payload)
		frappe.db.set_value("Nongor Approval Link", link.name, {"carried_out": int(done), "not_carried_out_reason": reason,
			"carried_out_reported_at": frappe.utils.now_datetime()})
		frappe.enqueue("nongor.integrations.sommoti_client.report_outcome", request_no=ev["request_no"], carried_out=done,
			reason=reason, enqueue_after_commit=True)
	elif status in ("REJECTED", "RETURNED", "WITHDRAWN", "LAPSED") and link.request_type_code == "LC.OPEN":
		frappe.db.set_value("Nongor LC", link.entity_id, "status", {"REJECTED": "REJECTED", "RETURNED": "RETURNED"}.get(status, "DRAFT"))
	return {"ok": True}


def report_outcome(request_no: str, carried_out: bool, reason: str | None = None):
	res = _call("POST", "report_outcome", request_no=request_no, carried_out=int(carried_out), reason=reason)
	if not res.get("ok"):
		frappe.log_error(json.dumps(res.get("error")), f"Outcome for {request_no} refused")


# ---------------- 5. nightly agreement ----------------

def nightly_agreement_check():
	"""Every LC and its approval agree: Nongor's link status must match Sommoti's request status."""
	links = frappe.get_all("Nongor Approval Link", filters={"sommoti_request_no": ("is", "set")},
		fields=["name", "sommoti_request_no", "status", "entity_id"], limit=10000)
	if not links:
		return []
	res = _call("POST", "statuses", request_nos=[l.sommoti_request_no for l in links])
	theirs = res.get("data") or {}
	mapping = {"approved": "APPROVED", "approved_lower": "APPROVED_LOWER", "rejected": "REJECTED", "returned": "RETURNED",
		"withdrawn": "WITHDRAWN", "lapsed": "LAPSED", "in_approval": ("SUBMITTED", "IN_PROGRESS")}
	gaps = []
	for l in links:
		t = theirs.get(l.sommoti_request_no)
		want = mapping.get(t["status"]) if t else None
		if not t or (l.status != want and l.status not in (want if isinstance(want, tuple) else (want,))):
			gaps.append({"link": l.name, "lc": l.entity_id, "nongor": l.status, "sommoti": t and t["status"]})
	if gaps:
		frappe.log_error(json.dumps(gaps, indent=1), "Nongor and Sommoti disagree")
		recipients = [u.parent for u in frappe.get_all("Has Role", filters={"role": "Internal Audit", "parenttype": "User"}, fields=["parent"])]
		if recipients:
			frappe.sendmail(recipients=recipients, subject="Nongor: approvals that do not agree with Sommoti", message=f"<pre>{json.dumps(gaps, indent=1)}</pre>")
	return gaps
