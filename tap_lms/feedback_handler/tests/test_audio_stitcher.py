"""Unit tests for generic audio stitcher, lazy greeting generation, and FeedbackProcessor."""

import math
import os
import shutil
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch
import wave


def _ensure_fake_frappe_and_gcs():
	if "frappe" not in sys.modules:
		frappe_mod = types.ModuleType("frappe")
		frappe_mod.logger = lambda *args, **kwargs: MagicMock()
		frappe_mod.db = MagicMock()
		frappe_mod.conf = {}
		frappe_mod.get_doc = MagicMock()
		sys.modules["frappe"] = frappe_mod

	if "frappe.utils" not in sys.modules:
		sys.modules["frappe.utils"] = types.ModuleType("frappe.utils")
	if "frappe.utils.password" not in sys.modules:
		pw_mod = types.ModuleType("frappe.utils.password")
		pw_mod.get_decrypted_password = MagicMock(return_value=None)
		sys.modules["frappe.utils.password"] = pw_mod

	if "tap_lms.utils.gcs_client" not in sys.modules:
		gcs_stub = types.ModuleType("tap_lms.utils.gcs_client")
		gcs_stub.get_gcs_bucket = MagicMock()
		sys.modules["tap_lms.utils.gcs_client"] = gcs_stub


def _write_test_wav(path: str, sample_rate: int, duration_sec: float, freq_hz: float = 440.0) -> None:
	n_samples = int(sample_rate * duration_sec)
	with wave.open(path, "wb") as wf:
		wf.setnchannels(1)
		wf.setsampwidth(2)
		wf.setframerate(sample_rate)
		frames = bytearray()
		for i in range(n_samples):
			val = int(12000 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)))
			frames.extend(struct.pack("<h", val))
		wf.writeframes(bytes(frames))


class AudioStitcherTests(unittest.TestCase):
	def setUp(self):
		_ensure_fake_frappe_and_gcs()
		self.temp_dir = tempfile.mkdtemp(prefix="test_stitch_")

	def tearDown(self):
		shutil.rmtree(self.temp_dir, ignore_errors=True)

	def test_stitch_audio_files_normalizes_sample_rates_into_mp3(self):
		if not shutil.which("ffmpeg"):
			self.skipTest("ffmpeg is not installed in PATH")

		from tap_lms.utils.audio_stitcher import stitch_audio_files

		clip1 = os.path.join(self.temp_dir, "greeting_16k.wav")
		clip2 = os.path.join(self.temp_dir, "feedback_48k.wav")
		_write_test_wav(clip1, sample_rate=16000, duration_sec=0.3, freq_hz=440.0)
		_write_test_wav(clip2, sample_rate=48000, duration_sec=0.4, freq_hz=660.0)

		out_mp3 = os.path.join(self.temp_dir, "stitched.mp3")
		result_path = stitch_audio_files([clip1, clip2], out_mp3, pause_ms=250)

		self.assertEqual(result_path, out_mp3)
		self.assertTrue(os.path.exists(out_mp3))
		self.assertGreater(os.path.getsize(out_mp3), 1000)

	def test_stitch_audio_urls_downloads_stitches_uploads_and_cleans_up(self):
		from tap_lms.utils.audio_stitcher import stitch_audio_urls

		fake_blob = MagicMock()
		fake_bucket = MagicMock()
		fake_bucket.blob.return_value = fake_blob
		fake_bucket.public_url.return_value = "https://storage.googleapis.com/test-bucket/audio_feedback/SUB-1/stitched.mp3"

		def _fake_download(url, dest_path, **kwargs):
			with open(dest_path, "wb") as f:
				f.write(b"fake-audio-bytes")
			return dest_path

		def _fake_stitch(input_paths, output_path, **kwargs):
			self.assertEqual(len(input_paths), 2)
			with open(output_path, "wb") as f:
				f.write(b"fake-stitched-mp3")
			return output_path

		with patch("tap_lms.utils.audio_stitcher._download_audio_url", side_effect=_fake_download), patch(
			"tap_lms.utils.audio_stitcher.stitch_audio_files", side_effect=_fake_stitch
		), patch("tap_lms.utils.audio_stitcher.get_gcs_bucket", return_value=fake_bucket):
			url = stitch_audio_urls(
				[
					"https://storage.googleapis.com/b/greetings/aarav.mp3",
					"https://storage.googleapis.com/b/feedback/f1.mp3",
				],
				object_name="audio_feedback/SUB-1/stitched.mp3",
			)

		self.assertEqual(url, "https://storage.googleapis.com/test-bucket/audio_feedback/SUB-1/stitched.mp3")
		fake_bucket.blob.assert_called_once_with("audio_feedback/SUB-1/stitched.mp3")
		fake_blob.upload_from_filename.assert_called_once()


class LazyGreetingGenerationTests(unittest.TestCase):
	def setUp(self):
		_ensure_fake_frappe_and_gcs()
		import frappe

		frappe.db.reset_mock()

	def test_returns_existing_student_greeting_without_generating(self):
		import frappe
		from tap_lms.utils.greeting_audio import ensure_student_greeting_audio

		frappe.db.exists.return_value = True
		frappe.db.get_value.return_value = {
			"greeting_audio_url": "https://storage.googleapis.com/b/greetings/existing.mp3",
			"name1": "Aarav",
			"language": "Hindi",
		}

		with patch("tap_lms.utils.greeting_audio.generate_and_store_student_greeting") as mock_gen:
			url = ensure_student_greeting_audio("ST00000001", "Hindi")

		self.assertEqual(url, "https://storage.googleapis.com/b/greetings/existing.mp3")
		mock_gen.assert_not_called()

	def test_generates_and_persists_greeting_when_absent(self):
		import frappe
		from tap_lms.utils.greeting_audio import ensure_student_greeting_audio

		frappe.db.exists.return_value = True
		frappe.db.get_value.return_value = {
			"greeting_audio_url": "",
			"name1": "Rohan Kumar",
			"language": "Hindi",
		}

		with patch(
			"tap_lms.utils.greeting_audio.generate_and_store_student_greeting",
			return_value="https://storage.googleapis.com/b/student_greetings/ST00000002/greeting_hindi.mp3",
		) as mock_gen:
			url = ensure_student_greeting_audio("ST00000002", "Hindi")

		mock_gen.assert_called_once_with(
			student_id="ST00000002",
			student_name="Rohan Kumar",
			language_name="Hindi",
			gcs_settings_name=None,
		)
		self.assertEqual(
			url,
			"https://storage.googleapis.com/b/student_greetings/ST00000002/greeting_hindi.mp3",
		)

	def test_falls_back_to_stock_greeting_if_generation_fails(self):
		import frappe
		from tap_lms.utils.greeting_audio import ensure_student_greeting_audio

		frappe.db.exists.return_value = True
		frappe.db.get_value.return_value = {
			"greeting_audio_url": "",
			"name1": "Rohan",
			"language": "Hindi",
		}

		with patch(
			"tap_lms.utils.greeting_audio.generate_and_store_student_greeting",
			side_effect=RuntimeError("Gnani down"),
		), patch(
			"tap_lms.utils.greeting_audio.get_stock_greeting_audio_url",
			return_value="https://storage.googleapis.com/b/stock_greetings/greeting_champ_hindi.mp3",
		):
			url = ensure_student_greeting_audio("ST00000002", "Hindi")

		self.assertEqual(
			url,
			"https://storage.googleapis.com/b/stock_greetings/greeting_champ_hindi.mp3",
		)


class FeedbackProcessorStitchingTests(unittest.TestCase):
	def setUp(self):
		_ensure_fake_frappe_and_gcs()
		import frappe
		from tap_lms.feedback_handler.feedback_processor import FeedbackProcessor

		frappe.db.reset_mock()
		frappe.get_doc.reset_mock()
		self.processor = FeedbackProcessor()

	def _base_message(self, rag_audio_url: str, language: str = "Hindi") -> dict:
		return {
			"submission_id": "SUB-001",
			"student_id": "ST00000001",
			"feedback": {
				"overall_feedback": "Good job",
				"overall_feedback_translated": "अच्छा काम किया!",
				"translation_language": language,
				"feedback_audio_url": rag_audio_url,
				"submission_validity": "Valid",
				"final_grade": 4,
				"plagiarism_output": {
					"is_plagiarized": False,
					"is_ai_generated": False,
					"match_type": "original",
					"plagiarism_source": "none",
					"similarity_score": 0.0,
					"ai_confidence": 0.0,
					"similar_sources": [],
				},
			},
		}

	def test_stitches_resolved_greeting_and_rag_feedback_audio(self):
		import frappe

		mock_submission = MagicMock()
		mock_submission.student = "ST00000001"
		frappe.get_doc.return_value = mock_submission

		with patch(
			"tap_lms.feedback_handler.feedback_processor.ensure_student_greeting_audio",
			return_value="https://storage.googleapis.com/b/greetings/st1.mp3",
		), patch(
			"tap_lms.feedback_handler.feedback_processor.stitch_audio_urls",
			return_value="https://storage.googleapis.com/b/stitched/SUB-001.mp3",
		) as mock_stitch:
			self.processor.update_submission(
				self._base_message("https://storage.googleapis.com/b/rag/SUB-001.mp3")
			)

		self.assertEqual(
			mock_stitch.call_args.args[0],
			[
				"https://storage.googleapis.com/b/greetings/st1.mp3",
				"https://storage.googleapis.com/b/rag/SUB-001.mp3",
			],
		)
		self.assertEqual(
			mock_submission.update.call_args.args[0]["audio_feedback_url"],
			"https://storage.googleapis.com/b/stitched/SUB-001.mp3",
		)

	def test_falls_back_to_rag_url_directly_if_no_greeting_or_stitch_error(self):
		import frappe

		mock_submission = MagicMock()
		frappe.get_doc.return_value = mock_submission

		with patch(
			"tap_lms.feedback_handler.feedback_processor.ensure_student_greeting_audio",
			return_value=None,
		):
			self.processor.update_submission(
				self._base_message("https://storage.googleapis.com/b/rag/SUB-001.mp3", language="Telugu")
			)
		self.assertEqual(
			mock_submission.update.call_args.args[0]["audio_feedback_url"],
			"https://storage.googleapis.com/b/rag/SUB-001.mp3",
		)

		with patch(
			"tap_lms.feedback_handler.feedback_processor.ensure_student_greeting_audio",
			return_value="https://storage.googleapis.com/b/greetings/st1.mp3",
		), patch(
			"tap_lms.feedback_handler.feedback_processor.stitch_audio_urls",
			side_effect=RuntimeError("ffmpeg failure"),
		):
			self.processor.update_submission(
				self._base_message("https://storage.googleapis.com/b/rag/SUB-001.mp3")
			)
		self.assertEqual(
			mock_submission.update.call_args.args[0]["audio_feedback_url"],
			"https://storage.googleapis.com/b/rag/SUB-001.mp3",
		)

	def test_returns_null_sentinel_when_rag_audio_url_missing(self):
		import frappe

		mock_submission = MagicMock()
		frappe.get_doc.return_value = mock_submission
		self.processor.update_submission(self._base_message(""))
		self.assertEqual(mock_submission.update.call_args.args[0]["audio_feedback_url"], "Null")


if __name__ == "__main__":
	unittest.main()
