"""ElevenLabs TTS provider implementation."""

import os
import frappe

from tap_lms.feedback_handler.audio.base import BaseTTSProvider

DEFAULT_ELEVENLABS_MODEL_ID = "eleven_v3"
DEFAULT_ELEVENLABS_VOICE_ID = "Y8AULI9gwzMzFX41r7IP"
DEFAULT_ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"


def _extension_for_output_format(output_format: str) -> str:
	fmt = (output_format or "").strip().lower()
	if fmt.startswith("pcm_"):
		return ".pcm"
	if fmt.startswith("opus_"):
		return ".ogg"
	if fmt.startswith("ulaw_"):
		return ".ulaw"
	return ".mp3"


class ElevenLabsTTSProvider(BaseTTSProvider):
	provider_name = "ElevenLabs"
	settings_doctype = "ElevenLabs Settings"
	default_language_fallback = "mr"
	default_language_codes = {
		"english": "en",
		"en": "en",
		"hindi": "hi",
		"hi": "hi",
		"punjabi": "pa",
		"pa": "pa",
		"marathi": "mr",
		"mr": "mr",
		"kannada": "kn",
		"kn": "kn",
		"ka": "kn",
	}

	def get_client(self, settings=None):
		from elevenlabs import ElevenLabs

		settings = settings or self.get_settings()
		api_key = self.require_enabled_api_key(settings)
		return ElevenLabs(api_key=api_key)

	def resolve_settings_config(self, settings, language_name: str) -> tuple[str, str, str, str]:
		default_voice = self.get_setting_str(
			settings, "default_voice", "default_voice_id", fallback=DEFAULT_ELEVENLABS_VOICE_ID
		)
		default_model = self.get_setting_str(
			settings, "default_model", "default_model_id", fallback=DEFAULT_ELEVENLABS_MODEL_ID
		)
		output_format = self.get_setting_str(
			settings, "output_format", fallback=DEFAULT_ELEVENLABS_OUTPUT_FORMAT
		)
		langcode, voice_id, model_id = self.resolve_voice_config(
			settings=settings,
			language_name=language_name,
			default_voice=default_voice,
			default_model=default_model,
		)
		return langcode, voice_id, model_id, output_format

	def synthesize(
		self,
		text: str,
		language_name: str,
		output_dir: str,
		filename_stem: str,
		tone: str | None = None,
	) -> str:
		settings = self.get_settings()
		client = self.get_client(settings)
		langcode, voice_id, model_id, output_format = self.resolve_settings_config(
			settings, language_name
		)

		ext = _extension_for_output_format(output_format)
		output_path = os.path.join(output_dir, f"{filename_stem}{ext}")
		self.synthesize_to_path(
			text=text,
			output_path=output_path,
			voice_id=voice_id,
			model_id=model_id,
			output_format=output_format,
			langcode=langcode,
			client=client,
		)
		return output_path

	def synthesize_to_path(
		self,
		text: str,
		output_path: str,
		voice_id: str,
		model_id: str,
		output_format: str = DEFAULT_ELEVENLABS_OUTPUT_FORMAT,
		langcode: str = "",
		client=None,
	) -> None:
		client = client or self.get_client()

		frappe.logger().info(
			f"Calling ElevenLabs TTS (langcode={langcode}, voice_id={voice_id}, "
			f"model_id={model_id}, output_format={output_format})"
		)

		kwargs = {
			"text": text,
			"voice_id": voice_id,
			"model_id": model_id,
		}
		if output_format:
			kwargs["output_format"] = output_format

		response = client.text_to_speech.convert(**kwargs)

		# Open output_path only after the first non-empty chunk arrives so
		# lazy generator failures (e.g. HTTP 402) never leave a 0-byte file.
		f = None
		try:
			for chunk in response:
				if not chunk:
					continue
				if f is None:
					self.ensure_output_dir(output_path)
					f = open(output_path, "wb")
				f.write(chunk)
			if f is None:
				raise RuntimeError("ElevenLabs TTS returned an empty audio response")
		except Exception:
			if f is not None:
				f.close()
				f = None
				if os.path.exists(output_path):
					os.remove(output_path)
			raise
		finally:
			if f is not None:
				f.close()

		frappe.logger().info(f"ElevenLabs audio file generated: {output_path}")
