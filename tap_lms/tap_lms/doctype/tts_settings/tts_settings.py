# Copyright (c) 2026, Techt4dev and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class TTSSettings(Document):
	def validate(self):
		if self.fallback_provider and self.fallback_provider == self.provider:
			frappe.throw("Fallback TTS Provider must be different from Active TTS Provider.")
