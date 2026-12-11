# Copyright (c) 2026, Techt4dev and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from tap_lms.feedback_handler.audio.base import validate_voice_mappings
from tap_lms.feedback_handler.audio.providers.elevenlabs_provider import (
	DEFAULT_ELEVENLABS_MODEL_ID,
	DEFAULT_ELEVENLABS_OUTPUT_FORMAT,
	DEFAULT_ELEVENLABS_VOICE_ID,
)
from tap_lms.feedback_handler.audio.providers.gnani_provider import (
	DEFAULT_GNANI_API_URL,
	DEFAULT_GNANI_CONTAINER,
	DEFAULT_GNANI_MODEL,
	DEFAULT_GNANI_SAMPLE_RATE,
	DEFAULT_GNANI_TIMEOUT,
	DEFAULT_GNANI_VOICE,
)


class TTSProvider(Document):
	def validate(self):
		validate_voice_mappings(self.get("voices") or [])

		if self.provider_type == "ElevenLabs":
			self.default_model = (self.default_model or "").strip() or DEFAULT_ELEVENLABS_MODEL_ID
			self.default_voice = (self.default_voice or "").strip() or DEFAULT_ELEVENLABS_VOICE_ID
			self.output_format = (self.output_format or "").strip() or DEFAULT_ELEVENLABS_OUTPUT_FORMAT
		elif self.provider_type == "Gnani":
			self.api_url = (self.api_url or "").strip() or DEFAULT_GNANI_API_URL
			self.default_model = (self.default_model or "").strip() or DEFAULT_GNANI_MODEL
			self.default_voice = (self.default_voice or "").strip() or DEFAULT_GNANI_VOICE
			self.audio_container = (self.audio_container or "").strip() or DEFAULT_GNANI_CONTAINER
			self.sample_rate = str(self.sample_rate or DEFAULT_GNANI_SAMPLE_RATE)
			if not self.timeout_seconds:
				self.timeout_seconds = DEFAULT_GNANI_TIMEOUT
