app_name = "nongor"
app_title = "Nongor"
app_publisher = "Butterfly Group"
app_description = "Nongor (নোঙর): LC Management App, the first level of UTCM tracking"
app_email = "dev@butterfly.example"
app_license = "Proprietary"
required_apps = ["butterfly_core"]

app_home = "/desk/nongor"

# Shows the app on the /apps screen (and as an App icon on the Desktop Icons page).
add_to_apps_screen = [
	{
		"name": "nongor",
		"logo": "/assets/nongor/images/nongor-logo.svg",
		"title": "Nongor",
		"route": app_home,
		"sequence_id": 20,
	}
]

# Protected by butterfly_core (Nongor A19): triggers, hash chain, locked copy, replay.
insert_only_doctypes = ["Nongor Cost Event", "Nongor Cost Event Allocation", "Nongor Audit Log", "Nongor Approval Event"]

after_install = "nongor.setup.install.after_install"

doc_events = {
	"Nongor LC": {"validate": "nongor.services.lc_rules.validate_lc"},
	"Nongor Amendment": {"validate": "nongor.services.lc_rules.validate_amendment"},
	"*": {"on_update": "nongor.services.audit.log_change", "on_trash": "nongor.services.audit.refuse_delete_of_controlled"},
}

scheduler_events = {
	"cron": {
		"* * * * *": ["nongor.integrations.sommoti_client.push_outbox"],
		"*/15 * * * *": ["nongor.integrations.sap.refresh_po_cache"],
		"0 21 * * *": ["nongor.services.cutoff.close_day"],          # 21:00 daily cut-off (Asia/Dhaka)
		"30 21 * * *": ["nongor.services.export.nightly_export"],      # 21:30 data lake export, done by 22:00
		"0 23 * * *": ["nongor.integrations.sommoti_client.nightly_agreement_check"],
		"0 7 * * *": ["nongor.services.alerts.daily_alerts"],
	}
}
