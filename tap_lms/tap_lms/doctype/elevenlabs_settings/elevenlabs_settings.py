# Copyright (c) 2026, Techt4dev and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from tap_lms.feedback_handler.audio.base import validate_voice_mappings


class ElevenLabsSettings(Document):
	def validate(self):
		validate_voice_mappings(self.get("voices") or [])

