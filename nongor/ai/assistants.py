"""The six AI assistants (Nongor A22; Sommoti M14, M23), run on Butterfly's own GPU server shared with Kisti.

Each assistant reads, suggests and stops. None can approve, pay, post or change a rule; every output
is shown to a person, who accepts, edits or dismisses it, and that review is recorded on the
Nongor Agent Run. No LC data leaves Butterfly's infrastructure.

The GPU server exposes an OpenAI-compatible chat endpoint (for example vLLM) on the private network.
Site config "ai_gateway": {"base_url": "http://gpu-01.internal:8000/v1", "model": "<served model>", "api_key": "..."}
ReckonTech builds and tunes the prompts; Kothok AI runs the server; both deploy only through change control.
"""

import hashlib
import json
import time

import frappe
import requests

PROMPT_VERSION = "2027-01-15"

ASSISTANTS = {
	"document_checker": {
		"purpose": "Reads shipping documents and flags discrepancies against the LC terms (UCP 600).",
		"system": "You check trade documents against LC terms. List each discrepancy with the document, the field, what the LC "
			"requires, what the document shows and the UCP 600 article. Never say documents are acceptable; a person decides.",
		"schema": {"discrepancies": [{"document": "str", "field": "str", "lc_requires": "str", "document_shows": "str", "ucp_article": "str", "severity": "high|medium|low"}]},
		"live_with": "shipments, 15 February 2027"},
	"lc_application_drafter": {
		"purpose": "Pre-fills the LC application from the supplier's proforma invoice.",
		"system": "Extract LC application fields from the proforma invoice. Use only what the document states; leave a field empty if unsure.",
		"schema": {"fields": {"supplier": "str", "currency": "str", "amount": "number", "incoterm": "str", "port_of_loading": "str",
			"latest_shipment_date": "date", "goods": [{"description": "str", "hs_code": "str", "quantity": "number", "unit_price": "number"}]}},
		"live_with": "Phase 1, 26 January 2027"},
	"approval_brief": {
		"purpose": "A short summary for each Sommoti approver: amount, headroom, checks, risks.",
		"system": "Write a brief for an approver in at most 80 words: what is asked, the amount, bank headroom after, checks that passed "
			"or were flagged, and any risk. Do not recommend approve or reject.",
		"schema": {"brief": "str", "risks": ["str"]},
		"live_with": "Phase 1, 26 January 2027"},
	"lc_questions": {
		"purpose": "Answers questions on LCs, limits and maturities; read-only and filtered by the asker's role.",
		"system": "Answer only from the records provided. If they do not hold the answer, say so. Give LC numbers for every fact.",
		"schema": {"answer": "str", "sources": ["str"]},
		"live_with": "Phase 1, 26 January 2027"},
	"cost_anomaly_check": {
		"purpose": "Flags unusual bank charges, clearing bills and duties against history.",
		"system": "Compare the new cost with the history given. Flag it if it is outside the usual range and say why in one sentence.",
		"schema": {"flagged": "bool", "reason": "str", "z_score": "number"},
		"live_with": "full Nongor, 28 February 2027"},
	"policy_assistant": {
		"purpose": "Answers policy questions; drafts the impact note for a rule change.",
		"system": "Answer from the policy extracts given, citing section numbers. For a rule change, describe who would approve differently.",
		"schema": {"answer": "str", "sections": ["str"]},
		"live_with": "Phase 1, 26 January 2027"},
}


def run(assistant: str, entity_type: str, entity_id: str, content: str) -> dict:
	spec = ASSISTANTS[assistant]
	conf = frappe.conf.get("ai_gateway") or {}
	if not conf:
		frappe.throw("ai_gateway is not configured for this site")
	body = {"model": conf["model"], "temperature": 0, "response_format": {"type": "json_object"},
		"messages": [{"role": "system", "content": spec["system"] + " Reply only with JSON shaped like: " + json.dumps(spec["schema"])},
			{"role": "user", "content": content}]}
	started = time.time()
	run_doc = frappe.get_doc({"doctype": "Nongor Agent Run", "agent_name": assistant, "entity_type": entity_type, "entity_id": entity_id,
		"model": conf["model"], "prompt_version": PROMPT_VERSION, "input_hash": hashlib.sha256(content.encode()).hexdigest()})
	try:
		r = requests.post(f"{conf['base_url'].rstrip('/')}/chat/completions", json=body, timeout=120,
			headers={"Authorization": f"Bearer {conf.get('api_key', '')}"})
		r.raise_for_status()
		out = r.json()
		text = out["choices"][0]["message"]["content"]
		parsed = json.loads(text)
		run_doc.update({"status": "OK", "output_json": json.dumps(parsed), "input_tokens": out.get("usage", {}).get("prompt_tokens"),
			"output_tokens": out.get("usage", {}).get("completion_tokens")})
	except json.JSONDecodeError:
		run_doc.update({"status": "REJECTED_SCHEMA", "error": "Output was not valid JSON"})
		parsed = None
	except Exception as e:
		run_doc.update({"status": "FAILED", "error": str(e)[:500]})
		parsed = None
	run_doc.latency_ms = int((time.time() - started) * 1000)
	run_doc.insert(ignore_permissions=True)
	return {"run": run_doc.name, "status": run_doc.status, "output": parsed}


@frappe.whitelist(methods=["POST"])
def review(run: str, outcome: str, note: str | None = None):
	"""A person accepts, edits or dismisses the suggestion. Nothing is applied without this."""
	if outcome not in ("ACCEPTED", "PARTIAL", "OVERRIDDEN", "DISMISSED"):
		frappe.throw("Unknown outcome")
	frappe.db.set_value("Nongor Agent Run", run, {"review_outcome": outcome, "reviewed_by": frappe.session.user,
		"reviewed_at": frappe.utils.now_datetime(), "review_note": note})
