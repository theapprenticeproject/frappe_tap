"""On-demand personalized student greeting generation (Gnani TTS) and GCS persistence."""

import os
import re
import shutil
import tempfile
from typing import Mapping, Optional

import frappe
from frappe.utils.password import get_decrypted_password
import requests

from tap_lms.utils.audio_stitcher import (
	get_stock_greeting_audio_url,
	is_valid_audio_url,
	resolve_gcs_settings_name,
)
from tap_lms.utils.gcs_client import get_gcs_bucket

DEFAULT_GNANI_API_URL = "https://api.vachana.ai/api/v1/tts/inference"
DEFAULT_GNANI_MODEL = "timbre-v3.0"
DEFAULT_GNANI_VOICE = "Shivani"
DEFAULT_GNANI_CONTAINER = "mp3"
DEFAULT_GNANI_SAMPLE_RATE = 48000
DEFAULT_GNANI_TIMEOUT = 30

GNANI_LANGUAGE_CODES: dict[str, str] = {
	"english": "en-IN",
	"en": "en-IN",
	"en-in": "en-IN",
	"hindi": "hi-IN",
	"hi": "hi-IN",
	"hi-in": "hi-IN",
	"hinglish": "hi-IN",
	"marathi": "mr-IN",
	"mr": "mr-IN",
	"mr-in": "mr-IN",
	"punjabi": "pa-IN",
	"pa": "pa-IN",
	"pa-in": "pa-IN",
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
}

GREETING_TEMPLATES: dict[str, str] = {
	"english": "Hi {name}",
	"hindi": "नमस्ते {name}",
	"hinglish": "नमस्ते {name}",
	"marathi": "नमस्कार {name}",
	"punjabi": "ਹੈਲੋ {name}",
	"kannada": "ಹಾಯ್ {name}",
	"telugu": "హాయ್ {name}",
	"tamil": "வணக்கம் {name}",
}


def normalize_greeting_language(language_name: Optional[str]) -> str:
	normalized = (language_name or "").strip().lower()
	if not normalized:
		return "english"
	if normalized == "hinglish":
		return "hindi"
	return normalized


def build_greeting_text(student_name: str, language_name: Optional[str]) -> str:
	"""Build a short personalized greeting phrase using the student's first name."""
	clean_name = re.sub(r"\s+", " ", (student_name or "").strip())
	if not clean_name:
		raise ValueError("Student name is required to build personalized greeting text")
	first_name = clean_name.split(" ")[0]
	lang_key = normalize_greeting_language(language_name)
	template = GREETING_TEMPLATES.get(lang_key, "Hi {name}")
	return template.format(name=first_name)


def _get_conf_value(key: str, default=None):
	site_conf = getattr(frappe, "conf", None)
	if isinstance(site_conf, Mapping):
		return site_conf.get(key, default)
	if site_conf is not None:
		return getattr(site_conf, key, default)
	return default


def _resolve_gnani_config(language_name: str) -> Optional[dict]:
	"""Resolve active Gnani TTS settings from Frappe site config or TTS Provider DB."""
	lang_key = normalize_greeting_language(language_name)
	conf_api_key = (_get_conf_value("gnani_tts_api_key") or "").strip()

	api_url = (_get_conf_value("gnani_tts_api_url") or DEFAULT_GNANI_API_URL).strip()
	model = (_get_conf_value("gnani_tts_model") or DEFAULT_GNANI_MODEL).strip()
	voice = (_get_conf_value("gnani_tts_voice") or DEFAULT_GNANI_VOICE).strip()
	container = (_get_conf_value("gnani_tts_container") or DEFAULT_GNANI_CONTAINER).strip().lower()
	sample_rate = int(_get_conf_value("gnani_tts_sample_rate") or DEFAULT_GNANI_SAMPLE_RATE)
	timeout = int(_get_conf_value("gnani_tts_timeout") or DEFAULT_GNANI_TIMEOUT)
	lang_code = GNANI_LANGUAGE_CODES.get(lang_key, "en-IN")
	api_key = conf_api_key

	if not api_key and hasattr(frappe, "db") and frappe.db.exists("TTS Provider", "Gnani"):
		provider_row = frappe.db.get_value(
			"TTS Provider",
			"Gnani",
			[
				"enabled",
				"api_url",
				"default_model",
				"default_voice",
				"audio_container",
				"sample_rate",
				"timeout_seconds",
			],
			as_dict=True,
		)
		if not provider_row or not provider_row.get("enabled"):
			return None

		api_key = (get_decrypted_password("TTS Provider", "Gnani", "api_key", raise_exception=False) or "").strip()
		if not api_key:
			return None

		api_url = (provider_row.get("api_url") or api_url).strip()
		model = (provider_row.get("default_model") or model).strip()
		voice = (provider_row.get("default_voice") or voice).strip()
		container = (provider_row.get("audio_container") or container).strip().lower()
		sample_rate = int(provider_row.get("sample_rate") or sample_rate)
		timeout = int(provider_row.get("timeout_seconds") or timeout)

		voice_rows = frappe.db.get_all(
			"TTS Voice Mapping",
			filters={"parent": "Gnani", "enabled": 1},
			fields=["language", "language_code", "voice_id", "model_id"],
		)
		for row in voice_rows or []:
			if normalize_greeting_language(row.get("language")) == lang_key:
				lang_code = (row.get("language_code") or "").strip() or lang_code
				voice = (row.get("voice_id") or "").strip() or voice
				model = (row.get("model_id") or "").strip() or model
				break

	if not api_key:
		return None

	return {
		"api_key": api_key,
		"api_url": api_url,
		"model": model,
		"voice": voice,
		"container": container,
		"sample_rate": sample_rate,
		"timeout": timeout,
		"language_code": lang_code,
	}


def synthesize_student_greeting_file(
	student_name: str,
	language_name: str,
	output_path: str,
) -> Optional[str]:
	"""Synthesize a student greeting clip using Gnani TTS and write it to output_path."""
	cfg = _resolve_gnani_config(language_name)
	if not cfg:
		return None

	greeting_text = build_greeting_text(student_name, language_name)
	payload = {
		"text": greeting_text,
		"voice": cfg["voice"],
		"model": cfg["model"],
		"language": cfg["language_code"],
		"audio_config": {
			"sample_rate": cfg["sample_rate"],
			"container": cfg["container"],
		},
	}
	headers = {
		"Content-Type": "application/json",
		"X-API-Key-ID": cfg["api_key"],
	}

	response = requests.post(cfg["api_url"], headers=headers, json=payload, timeout=cfg["timeout"])
	content_type = (response.headers.get("Content-Type") or "").lower()
	if response.status_code >= 400 or "application/json" in content_type or not response.content:
		raise RuntimeError(
			f"Gnani greeting TTS failed (status={response.status_code}, type={content_type}): "
			f"{(response.text or '')[:300]}"
		)

	out_dir = os.path.dirname(output_path)
	if out_dir:
		os.makedirs(out_dir, exist_ok=True)
	with open(output_path, "wb") as f:
		f.write(response.content)
	return output_path


def generate_and_store_student_greeting(
	student_id: str,
	student_name: str,
	language_name: str,
	gcs_settings_name: Optional[str] = None,
) -> Optional[str]:
	"""Generate a student greeting audio clip, upload to GCS, save on Student, and return URL."""
	lang_slug = re.sub(r"[^a-z0-9]+", "_", normalize_greeting_language(language_name)).strip("_") or "english"
	temp_dir = tempfile.mkdtemp(prefix="tap_greeting_")
	try:
		local_path = os.path.join(temp_dir, f"greeting_{lang_slug}.mp3")
		synthesized = synthesize_student_greeting_file(student_name, language_name, local_path)
		if not synthesized:
			return None

		resolved_gcs = resolve_gcs_settings_name(gcs_settings_name)
		gcs = get_gcs_bucket(resolved_gcs)
		if not gcs:
			raise RuntimeError(f"GCS bucket '{resolved_gcs}' could not be initialized")

		object_name = f"student_greetings/{student_id}/greeting_{lang_slug}.mp3"
		blob = gcs.blob(object_name)
		blob.upload_from_filename(local_path, content_type="audio/mpeg")
		public_url = gcs.public_url(object_name)

		if hasattr(frappe, "db") and frappe.db.exists("Student", student_id):
			frappe.db.set_value(
				"Student",
				student_id,
				"greeting_audio_url",
				public_url,
				update_modified=False,
			)
		return public_url
	finally:
		shutil.rmtree(temp_dir, ignore_errors=True)


def ensure_student_greeting_audio(
	student_id: Optional[str],
	language_name: Optional[str],
	gcs_settings_name: Optional[str] = None,
) -> Optional[str]:
	"""Return Student.greeting_audio_url, generating & caching it if absent, else stock fallback."""
	resolved_lang = (language_name or "").strip() or "English"
	student_name = ""

	if student_id and hasattr(frappe, "db") and frappe.db.exists("Student", student_id):
		row = frappe.db.get_value(
			"Student",
			student_id,
			["greeting_audio_url", "name1", "language"],
			as_dict=True,
		) or {}
		existing_url = row.get("greeting_audio_url")
		if is_valid_audio_url(existing_url):
			return existing_url.strip()

		student_name = (row.get("name1") or "").strip()
		if not (language_name or "").strip() and row.get("language"):
			resolved_lang = str(row.get("language")).strip()

		if student_name:
			try:
				generated_url = generate_and_store_student_greeting(
					student_id=student_id,
					student_name=student_name,
					language_name=resolved_lang,
					gcs_settings_name=gcs_settings_name,
				)
				if is_valid_audio_url(generated_url):
					return generated_url.strip()
			except Exception as exc:
				frappe.logger().warning(
					f"Lazy greeting generation failed for student {student_id}, falling back to stock greeting: {exc}"
				)

	return get_stock_greeting_audio_url(resolved_lang)
