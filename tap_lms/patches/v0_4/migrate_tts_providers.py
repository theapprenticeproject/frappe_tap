import frappe


def _get_password_safe(doc, fieldname: str) -> str:
	try:
		return doc.get_password(fieldname, raise_exception=False) or ""
	except TypeError:
		try:
			return doc.get_password(fieldname) or ""
		except Exception:
			return ""
	except Exception:
		return ""


def _migrate_single_to_provider(provider_name: str, source_doctype: str, tts_settings, extra_fields) -> None:
	if not frappe.db.exists("DocType", source_doctype):
		return
	if frappe.db.exists("TTS Provider", provider_name):
		return

	source_doc = frappe.get_single(source_doctype)
	api_key = _get_password_safe(source_doc, "api_key")
	referenced = provider_name in {
		getattr(tts_settings, "provider", None),
		getattr(tts_settings, "fallback_provider", None),
	}
	if not (source_doc.enabled or api_key or referenced):
		return

	doc = frappe.new_doc("TTS Provider")
	doc.provider_name = provider_name
	doc.provider_type = provider_name
	doc.enabled = 1 if (source_doc.enabled and api_key) else 0
	if api_key:
		doc.api_key = api_key

	for fieldname, value in extra_fields(source_doc).items():
		setattr(doc, fieldname, value)

	for row in source_doc.get("voices") or []:
		doc.append(
			"voices",
			{
				"language": row.language,
				"language_code": row.language_code,
				"voice_id": row.voice_id,
				"model_id": row.model_id,
				"enabled": row.enabled,
			},
		)

	doc.insert(ignore_permissions=True)


def execute():
	"""Migrate ElevenLabs Settings and Gnani Settings into TTS Provider records."""
	frappe.reload_doc("tap_lms", "doctype", "tts_voice_mapping")
	frappe.reload_doc("tap_lms", "doctype", "tts_provider")
	frappe.reload_doc("tap_lms", "doctype", "tts_settings")

	tts_settings = frappe.get_single("TTS Settings")
	_migrate_single_to_provider(
		"ElevenLabs",
		"ElevenLabs Settings",
		tts_settings,
		lambda el: {
			"default_model": getattr(el, "default_model_id", None) or "",
			"default_voice": getattr(el, "default_voice_id", None) or "",
			"output_format": getattr(el, "output_format", None) or "",
		},
	)
	_migrate_single_to_provider(
		"Gnani",
		"Gnani Settings",
		tts_settings,
		lambda gn: {
			"api_url": getattr(gn, "api_url", None) or "",
			"default_model": getattr(gn, "default_model", None) or "",
			"default_voice": getattr(gn, "default_voice", None) or "",
			"audio_container": getattr(gn, "audio_container", None) or "",
			"sample_rate": str(getattr(gn, "sample_rate", "") or ""),
			"encoding": getattr(gn, "encoding", None) or "",
			"timeout_seconds": getattr(gn, "timeout_seconds", None) or 30,
		},
	)
	tts_settings.save(ignore_permissions=True)
