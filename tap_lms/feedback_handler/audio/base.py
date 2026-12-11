"""Shared base classes and configuration validation for TTS providers."""

from abc import ABC, abstractmethod
import os
import frappe


def validate_voice_mappings(voices) -> None:
	"""Ensure at most one enabled mapping row exists per language."""
	seen = set()
	for row in voices or []:
		if not getattr(row, "enabled", 1):
			continue
		lang_key = (getattr(row, "language", "") or "").strip().lower()
		if not lang_key:
			continue
		if lang_key in seen:
			frappe.throw(f"Duplicate enabled voice mapping for language '{row.language}'.")
		seen.add(lang_key)


class BaseTTSProvider(ABC):
	"""Base adapter interface for Text-to-Speech providers."""

	provider_name: str = ""
	settings_doctype: str = ""
	default_language_fallback: str = "mr"
	default_language_codes: dict[str, str] = {}

	def __init__(self, settings=None):
		self._settings = settings

	def get_settings(self):
		if self._settings is not None:
			return self._settings
		return frappe.get_single(self.settings_doctype)

	def _settings_label(self, settings) -> str:
		doctype = getattr(settings, "doctype", None)
		name = getattr(settings, "name", None)
		if doctype == "TTS Provider" and name:
			return f"TTS Provider '{name}'"
		return self.settings_doctype

	@staticmethod
	def get_setting_str(settings, *fieldnames: str, fallback: str = "") -> str:
		for fieldname in fieldnames:
			value = (getattr(settings, fieldname, "") or "").strip()
			if value:
				return value
		return fallback

	def require_enabled_api_key(self, settings) -> str:
		label = self._settings_label(settings)
		if not getattr(settings, "enabled", 0):
			frappe.throw(
				f"{self.provider_name} TTS is not enabled. Enable it in {label}."
			)

		api_key = settings.get_password("api_key")
		if not api_key:
			frappe.throw(
				f"{self.provider_name} API key is not configured. Add it in {label}."
			)
		return api_key

	def resolve_voice_config(
		self,
		settings,
		language_name: str,
		default_voice: str,
		default_model: str,
	) -> tuple[str, str, str]:
		"""Resolve (language_code, voice_id, model_id) from settings overrides or defaults."""
		normalized = (language_name or "").strip().lower()
		matched_row = self._find_voice_row(settings, normalized)

		lang_code = ""
		if matched_row and (getattr(matched_row, "language_code", "") or "").strip():
			lang_code = matched_row.language_code.strip()
		elif normalized in self.default_language_codes:
			lang_code = self.default_language_codes[normalized]
		else:
			frappe.logger().warning(
				f"Language '{language_name}' not found in {self.provider_name} mapping, "
				f"defaulting to '{self.default_language_fallback}'"
			)
			lang_code = self.default_language_fallback

		voice = (
			matched_row.voice_id.strip()
			if matched_row and (getattr(matched_row, "voice_id", "") or "").strip()
			else default_voice
		)
		model = (
			matched_row.model_id.strip()
			if matched_row and (getattr(matched_row, "model_id", "") or "").strip()
			else default_model
		)
		return lang_code, voice, model

	@staticmethod
	def _find_voice_row(settings, normalized_language: str):
		if not normalized_language:
			return None

		voices = (
			settings.get("voices")
			if hasattr(settings, "get")
			else getattr(settings, "voices", None)
		) or []
		for row in voices:
			if not getattr(row, "enabled", 1):
				continue
			row_lang = (getattr(row, "language", "") or "").strip().lower()
			row_code = (getattr(row, "language_code", "") or "").strip().lower()
			if normalized_language in {row_lang, row_code}:
				return row
		return None

	@staticmethod
	def ensure_output_dir(output_path: str) -> None:
		output_dir = os.path.dirname(output_path)
		if output_dir:
			os.makedirs(output_dir, exist_ok=True)

	@abstractmethod
	def synthesize(
		self,
		text: str,
		language_name: str,
		output_dir: str,
		filename_stem: str,
		tone: str | None = None,
	) -> str:
		"""Synthesize text to an audio file inside output_dir and return its file path."""
