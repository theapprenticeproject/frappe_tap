"""Generic audio stitching and GCS upload helpers for greetings, feedback, and nudges."""

from datetime import datetime
import os
import shutil
import subprocess
import tempfile
from typing import Mapping, Optional, Sequence
from urllib.parse import unquote, urlparse

import frappe
import requests

from tap_lms.utils.gcs_client import get_gcs_bucket

DEFAULT_GCS_SETTINGS_NAME = "cloud-file-storage-481507-Public"
DEFAULT_AUDIO_STITCH_SAMPLE_RATE = 44100
DEFAULT_AUDIO_STITCH_CHANNELS = 1
DEFAULT_AUDIO_STITCH_BITRATE = "128k"
DEFAULT_AUDIO_STITCH_PAUSE_MS = 250

DEFAULT_STOCK_GREETING_URLS: dict[str, str] = {
	"english": "https://storage.googleapis.com/tap-lms-tts-test-anmol/stock_greetings/greeting_champ_english.mp3",
	"hindi": "https://storage.googleapis.com/tap-lms-tts-test-anmol/stock_greetings/greeting_champ_hindi.mp3",
	"marathi": "https://storage.googleapis.com/tap-lms-tts-test-anmol/stock_greetings/greeting_champ_marathi.mp3",
	"punjabi": "https://storage.googleapis.com/tap-lms-tts-test-anmol/stock_greetings/greeting_champ_punjabi.mp3",
	"kannada": "https://storage.googleapis.com/tap-lms-tts-test-anmol/stock_greetings/greeting_champ_kannada.mp3",
}


def resolve_gcs_settings_name(gcs_settings_name: Optional[str] = None) -> str:
	"""Resolve GCS Settings record name from argument, site_config, or default."""
	if gcs_settings_name and gcs_settings_name.strip():
		return gcs_settings_name.strip()

	site_conf = getattr(frappe, "conf", None)
	configured = ""
	if isinstance(site_conf, Mapping):
		configured = (site_conf.get("audio_gcs_settings_name") or "").strip()
	elif site_conf is not None:
		configured = (getattr(site_conf, "audio_gcs_settings_name", "") or "").strip()
	return configured or DEFAULT_GCS_SETTINGS_NAME


def get_stock_greeting_audio_url(language_name: Optional[str]) -> Optional[str]:
	"""Return fallback stock greeting URL ('Hi Champ') for a language if available."""
	normalized = (language_name or "").strip().lower()
	if not normalized:
		return None
	if normalized == "hinglish":
		normalized = "hindi"

	site_conf = getattr(frappe, "conf", None)
	configured_map = (
		site_conf.get("stock_greeting_audio_urls")
		if isinstance(site_conf, Mapping)
		else getattr(site_conf, "stock_greeting_audio_urls", None)
	)
	if isinstance(configured_map, Mapping):
		for key, url in configured_map.items():
			if key.strip().lower() == normalized and (url or "").strip():
				return url.strip()

	return DEFAULT_STOCK_GREETING_URLS.get(normalized)


def is_valid_audio_url(value: Optional[str]) -> bool:
	"""Return True if value is a usable non-placeholder URL."""
	if not value or not isinstance(value, str):
		return False
	stripped = value.strip()
	return bool(stripped) and stripped.lower() not in {"null", "none"}


def stitch_audio_files(
	input_paths: Sequence[str],
	output_path: str,
	pause_ms: int = DEFAULT_AUDIO_STITCH_PAUSE_MS,
	sample_rate: int = DEFAULT_AUDIO_STITCH_SAMPLE_RATE,
	channels: int = DEFAULT_AUDIO_STITCH_CHANNELS,
	bitrate: str = DEFAULT_AUDIO_STITCH_BITRATE,
) -> str:
	"""Normalize and stitch local audio files sequentially into a single MP3 via ffmpeg."""
	valid_paths = [p for p in input_paths if p]
	if not valid_paths:
		raise ValueError("At least one input audio path is required for stitching")

	for path in valid_paths:
		if not os.path.exists(path) or os.path.getsize(path) == 0:
			raise FileNotFoundError(f"Input audio file is missing or empty: {path}")

	ffmpeg_bin = shutil.which("ffmpeg")
	if not ffmpeg_bin:
		raise RuntimeError("ffmpeg binary not found in PATH; install ffmpeg to stitch audio")

	output_dir = os.path.dirname(output_path)
	if output_dir:
		os.makedirs(output_dir, exist_ok=True)

	channel_layout = "mono" if channels == 1 else "stereo"
	cmd = [ffmpeg_bin, "-y"]
	for path in valid_paths:
		cmd.extend(["-i", path])

	filter_parts = []
	concat_inputs = []
	include_pause = pause_ms > 0 and len(valid_paths) > 1
	pause_sec = pause_ms / 1000.0

	for idx in range(len(valid_paths)):
		label = f"a{idx}"
		filter_parts.append(
			f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates={sample_rate}:channel_layouts={channel_layout}[{label}]"
		)
		concat_inputs.append(f"[{label}]")
		if include_pause and idx < len(valid_paths) - 1:
			sil_label = f"s{idx}"
			filter_parts.append(
				f"aevalsrc=0:channel_layout={channel_layout}:sample_rate={sample_rate}:duration={pause_sec}[{sil_label}]"
			)
			concat_inputs.append(f"[{sil_label}]")

	total_segments = len(concat_inputs)
	filter_parts.append(f"{''.join(concat_inputs)}concat=n={total_segments}:v=0:a=1[outa]")

	cmd.extend(
		[
			"-filter_complex",
			";".join(filter_parts),
			"-map",
			"[outa]",
			"-c:a",
			"libmp3lame",
			"-b:a",
			bitrate,
			output_path,
		]
	)

	result = subprocess.run(cmd, check=False, capture_output=True, text=True)
	if result.returncode != 0:
		raise RuntimeError(
			f"ffmpeg audio stitching failed (code={result.returncode}): {result.stderr[-500:]}"
		)

	if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
		raise RuntimeError(f"ffmpeg produced an empty stitched file at {output_path}")

	return output_path


def _parse_gcs_bucket_and_object(audio_url: str) -> Optional[tuple[str, str]]:
	parsed = urlparse(audio_url)
	if parsed.scheme == "gs":
		return parsed.netloc, unquote(parsed.path.lstrip("/"))

	host = parsed.netloc.lower()
	path = parsed.path.lstrip("/")
	if host in {"storage.googleapis.com", "storage.cloud.google.com"} and "/" in path:
		bucket_name, object_name = path.split("/", 1)
		return bucket_name, unquote(object_name)
	if host.endswith(".storage.googleapis.com") and path:
		return host[: -len(".storage.googleapis.com")], unquote(path)
	return None


def _download_audio_url(
	audio_url: str,
	dest_path: str,
	gcs_settings_name: Optional[str] = None,
	timeout: int = 30,
) -> str:
	parsed = urlparse(audio_url)
	if parsed.scheme == "gs":
		bucket_and_obj = _parse_gcs_bucket_and_object(audio_url)
		if not bucket_and_obj:
			raise ValueError(f"Invalid gs:// URL: {audio_url}")
		bucket_name, object_name = bucket_and_obj
		gcs = get_gcs_bucket(resolve_gcs_settings_name(gcs_settings_name))
		if not gcs:
			raise RuntimeError("GCS bucket client could not be initialized")
		bucket = gcs.client.bucket(bucket_name)
		bucket.blob(object_name).download_to_filename(dest_path)
		return dest_path

	response = requests.get(audio_url, timeout=timeout)
	if response.status_code == 200 and response.content:
		with open(dest_path, "wb") as f:
			f.write(response.content)
		return dest_path

	# Fall back to authenticated GCS download if public HTTP fetch is denied
	if response.status_code in {401, 403}:
		bucket_and_obj = _parse_gcs_bucket_and_object(audio_url)
		if bucket_and_obj:
			bucket_name, object_name = bucket_and_obj
			gcs = get_gcs_bucket(resolve_gcs_settings_name(gcs_settings_name))
			if gcs:
				bucket = gcs.client.bucket(bucket_name)
				bucket.blob(object_name).download_to_filename(dest_path)
				return dest_path

	raise RuntimeError(
		f"Failed to download audio URL '{audio_url}' (status={response.status_code})"
	)


def _upload_stitched_file_to_gcs(
	local_path: str,
	object_name: str,
	gcs_settings_name: Optional[str] = None,
) -> str:
	resolved_settings = resolve_gcs_settings_name(gcs_settings_name)
	gcs = get_gcs_bucket(resolved_settings)
	if not gcs:
		raise RuntimeError(f"GCS bucket '{resolved_settings}' could not be initialized")

	normalized_object = object_name.lstrip("/")
	blob = gcs.blob(normalized_object)
	blob.upload_from_filename(local_path, content_type="audio/mpeg")
	return gcs.public_url(normalized_object)


def stitch_audio_urls(
	audio_urls: Sequence[str],
	object_name: str,
	pause_ms: int = DEFAULT_AUDIO_STITCH_PAUSE_MS,
	gcs_settings_name: Optional[str] = None,
	timeout: int = 30,
) -> str:
	"""Download audio URLs, stitch them in order into one MP3, upload to GCS, and return public URL."""
	clean_urls = [url.strip() for url in audio_urls if is_valid_audio_url(url)]
	if not clean_urls:
		raise ValueError("At least one valid audio URL is required for stitching")

	temp_dir = tempfile.mkdtemp(prefix="tap_audio_stitch_")
	try:
		local_inputs: list[str] = []
		for idx, url in enumerate(clean_urls):
			path_part = urlparse(url).path
			_, ext = os.path.splitext(path_part)
			ext = ext if ext and len(ext) <= 6 else ".mp3"
			local_clip = os.path.join(temp_dir, f"clip_{idx}{ext}")
			_download_audio_url(url, local_clip, gcs_settings_name=gcs_settings_name, timeout=timeout)
			local_inputs.append(local_clip)

		stitched_local_path = os.path.join(temp_dir, "stitched.mp3")
		stitch_audio_files(
			input_paths=local_inputs,
			output_path=stitched_local_path,
			pause_ms=pause_ms,
		)

		return _upload_stitched_file_to_gcs(
			local_path=stitched_local_path,
			object_name=object_name,
			gcs_settings_name=gcs_settings_name,
		)
	finally:
		shutil.rmtree(temp_dir, ignore_errors=True)


def build_stitched_audio_object_name(
	category: str,
	entity_id: str,
	filename: str = "stitched.mp3",
) -> str:
	"""Build a deterministic-prefixed timestamped GCS object path for stitched audio."""
	safe_category = (category or "stitched_audio").strip().strip("/")
	safe_entity = (entity_id or "unknown").strip().strip("/")
	timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
	return f"{safe_category}/{safe_entity}/{timestamp}_{filename}"
