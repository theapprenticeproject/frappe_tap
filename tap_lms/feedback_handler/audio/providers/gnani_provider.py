"""Gnani Vachana TTS provider implementation."""

import os
import frappe
import requests

from tap_lms.feedback_handler.audio.base import BaseTTSProvider

DEFAULT_GNANI_API_URL = "https://api.vachana.ai/api/v1/tts/inference"
DEFAULT_GNANI_MODEL = "timbre-v3.0"
DEFAULT_GNANI_VOICE = "Shivani"
DEFAULT_GNANI_CONTAINER = "mp3"
DEFAULT_GNANI_SAMPLE_RATE = 48000
DEFAULT_GNANI_TIMEOUT = 30


class GnaniTTSProvider(BaseTTSProvider):
	provider_name = "Gnani"
	settings_doctype = "Gnani Settings"
	default_language_fallback = "mr-IN"
	default_language_codes = {
		"english": "en-IN",
		"en": "en-IN",
		"en-in": "en-IN",
		"hindi": "hi-IN",
		"hi": "hi-IN",
		"hi-in": "hi-IN",
		"punjabi": "pa-IN",
		"pa": "pa-IN",
		"pa-in": "pa-IN",
		"marathi": "mr-IN",
		"mr": "mr-IN",
		"mr-in": "mr-IN",
		"kannada": "kn-IN",
		"kn": "kn-IN",
		"kn-in": "kn-IN",
		"ka": "kn-IN",
		"tamil": "ta-IN",
		"ta": "ta-IN",
		"ta-in": "ta-IN",
		"telugu": "te-IN",
		"te": "te-IN",
		"te-in": "te-IN",
		"bengali": "bn-IN",
		"bn": "bn-IN",
		"bn-in": "bn-IN",
		"gujarati": "gu-IN",
		"gu": "gu-IN",
		"gu-in": "gu-IN",
		"malayalam": "ml-IN",
		"ml": "ml-IN",
		"ml-in": "ml-IN",
	}

	def synthesize(
		self,
		text: str,
		language_name: str,
		output_dir: str,
		filename_stem: str,
		tone: str | None = None,
	) -> str:
		settings = self.get_settings()
		api_key = self.require_enabled_api_key(settings)

		api_url = (getattr(settings, "api_url", "") or "").strip() or DEFAULT_GNANI_API_URL
		default_voice = (getattr(settings, "default_voice", "") or "").strip() or DEFAULT_GNANI_VOICE
		default_model = (getattr(settings, "default_model", "") or "").strip() or DEFAULT_GNANI_MODEL
		container = (
			(getattr(settings, "audio_container", "") or "").strip().lower()
			or DEFAULT_GNANI_CONTAINER
		)
		sample_rate = int(getattr(settings, "sample_rate", None) or DEFAULT_GNANI_SAMPLE_RATE)
		encoding = (getattr(settings, "encoding", "") or "").strip()
		timeout = int(getattr(settings, "timeout_seconds", None) or DEFAULT_GNANI_TIMEOUT)

		langcode, voice, model = self.resolve_voice_config(
			settings=settings,
			language_name=language_name,
			default_voice=default_voice,
			default_model=default_model,
		)

		audio_config = {
			"sample_rate": sample_rate,
			"container": container,
		}
		if encoding:
			audio_config["encoding"] = encoding

		payload = {
			"text": text,
			"voice": voice,
			"model": model,
			"language": langcode,
			"audio_config": audio_config,
		}
		headers = {
			"Content-Type": "application/json",
			"X-API-Key-ID": api_key,
		}

		frappe.logger().info(
			f"Calling Gnani TTS (language={langcode}, voice={voice}, model={model}, container={container})"
		)

		response = requests.post(api_url, headers=headers, json=payload, timeout=timeout)
		content_type = (response.headers.get("Content-Type") or "").lower()

		if response.status_code >= 400 or "application/json" in content_type:
			error_detail = self._extract_error_detail(response)
			raise RuntimeError(
				f"Gnani TTS request failed (status={response.status_code}): {error_detail}"
			)

		if not response.content:
			raise RuntimeError("Gnani TTS returned an empty audio response")

		output_path = os.path.join(output_dir, f"{filename_stem}.{container}")
		self.ensure_output_dir(output_path)
		with open(output_path, "wb") as f:
			f.write(response.content)

		frappe.logger().info(f"Gnani audio file generated: {output_path}")
		return output_path

	@staticmethod
	def _extract_error_detail(response) -> str:
		try:
			data = response.json()
			if isinstance(data, dict):
				if data.get("message"):
					return str(data["message"])
				detail = data.get("detail")
				if isinstance(detail, dict) and detail.get("message"):
					return str(detail["message"])
				return str(data)
		except ValueError:
			pass
		return (response.text or "")[:500]
