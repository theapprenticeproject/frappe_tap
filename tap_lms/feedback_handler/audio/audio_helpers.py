"""TTS provider factory and speech synthesis helpers."""

import frappe

from tap_lms.feedback_handler.audio.providers.elevenlabs_provider import ElevenLabsTTSProvider
from tap_lms.feedback_handler.audio.providers.gnani_provider import GnaniTTSProvider

DEFAULT_TTS_PROVIDER = "ElevenLabs"

PROVIDER_REGISTRY = {
	"ElevenLabs": ElevenLabsTTSProvider,
	"Gnani": GnaniTTSProvider,
}


def get_tts_settings():
	"""Return TTS Settings, falling back to ElevenLabs default if not yet seeded."""
	try:
		return frappe.get_single("TTS Settings")
	except frappe.DoesNotExistError:
		return frappe._dict(
			{
				"enabled": 1,
				"provider": DEFAULT_TTS_PROVIDER,
				"fallback_provider": "",
			}
		)


def get_tts_provider(provider_name: str | None = None):
	"""Instantiate a TTS provider adapter from a TTS Provider record or legacy settings."""
	if not provider_name:
		provider_name = getattr(get_tts_settings(), "provider", None) or DEFAULT_TTS_PROVIDER

	if hasattr(frappe, "db") and frappe.db.exists("TTS Provider", provider_name):
		provider_doc = frappe.get_doc("TTS Provider", provider_name)
		provider_cls = PROVIDER_REGISTRY.get(provider_doc.provider_type)
		if not provider_cls:
			supported = ", ".join(sorted(PROVIDER_REGISTRY))
			frappe.throw(
				f"Unsupported TTS provider type '{provider_doc.provider_type}'. Supported: {supported}"
			)
		return provider_cls(settings=provider_doc)

	provider_cls = PROVIDER_REGISTRY.get(provider_name)
	if not provider_cls:
		supported = ", ".join(sorted(PROVIDER_REGISTRY))
		frappe.throw(f"Unsupported TTS provider '{provider_name}'. Supported: {supported}")
	return provider_cls()


def synthesize_speech(
	text: str,
	language_name: str,
	output_dir: str,
	filename_stem: str,
	tone: str | None = None,
	provider_name: str | None = None,
) -> str:
	"""Synthesize speech using the configured TTS provider (with optional fallback)."""
	settings = get_tts_settings()
	if not getattr(settings, "enabled", 0):
		frappe.throw("TTS is not enabled. Enable it in TTS Settings.")

	primary_name = provider_name or getattr(settings, "provider", None) or DEFAULT_TTS_PROVIDER
	fallback_name = "" if provider_name else (getattr(settings, "fallback_provider", "") or "").strip()

	try:
		return get_tts_provider(primary_name).synthesize(
			text=text,
			language_name=language_name,
			output_dir=output_dir,
			filename_stem=filename_stem,
			tone=tone,
		)
	except Exception as primary_exc:
		if not fallback_name or fallback_name == primary_name:
			raise
		frappe.logger().warning(
			f"Primary TTS provider '{primary_name}' failed ({primary_exc}); "
			f"falling back to '{fallback_name}'"
		)
		return get_tts_provider(fallback_name).synthesize(
			text=text,
			language_name=language_name,
			output_dir=output_dir,
			filename_stem=filename_stem,
			tone=tone,
		)


def get_elevenlabs_client():
	"""Backward-compatible helper returning a configured ElevenLabs client."""
	return ElevenLabsTTSProvider().get_client()


def generate_speech_file(text: str, langcode: str, output_path: str, tone: str = None) -> None:
	"""Backward-compatible helper that generates speech via ElevenLabs to output_path."""
	provider = ElevenLabsTTSProvider()
	settings = provider.get_settings()
	client = provider.get_client(settings)
	resolved_code, voice_id, model_id, output_format = provider.resolve_settings_config(
		settings, langcode
	)
	provider.synthesize_to_path(
		text=text,
		output_path=output_path,
		voice_id=voice_id,
		model_id=model_id,
		output_format=output_format,
		langcode=resolved_code,
		client=client,
	)
