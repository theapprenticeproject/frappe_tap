"""
Audio creation module for generating feedback audio files.
Handles text-to-speech conversion and GCS upload for feedback audio.
"""
import os
import frappe
from tap_lms.feedback_handler.audio.audio_helpers import get_tts_settings, synthesize_speech
from tap_lms.utils.gcs_client import upload_audio_feedback_to_gcs

GCS_SETTINGS_NAME = "cloud-file-storage-481507-Public"


def _resolve_gcs_settings_name() -> str:
    configured = (getattr(get_tts_settings(), "gcs_settings_name", "") or "").strip()
    return configured or GCS_SETTINGS_NAME


def get_language_code(language_name: str) -> str:
    """
    Convert language name (Hindi, Punjabi, Marathi, etc.) to language code (hi, pa, mr, etc.)
    Returns the language code or defaults to 'mr' if not found.
    """
    language_mapping = {
        "English": "en",
        "Hindi": "hi",
        "Punjabi": "pa",
        "Marathi": "mr",
        "Kannada": "kn",
        "en": "en",
        "hi": "hi",
        "pa": "pa",
        "mr": "mr",
        "kn": "kn",
        "ka": "kn",
    }
    
    # Normalize the input (case-insensitive)
    normalized_lang = language_name.strip() if language_name else ""
    
    # Try exact match first
    if normalized_lang in language_mapping:
        return language_mapping[normalized_lang]
    
    # Try case-insensitive match
    for key, value in language_mapping.items():
        if key.lower() == normalized_lang.lower():
            return value
    
    # Default to Marathi if not found
    frappe.logger().warning(
        f"Language '{language_name}' not found in mapping, defaulting to 'mr'"
    )
    return "mr"


def generate_feedback_audio(
    text: str,
    language_name: str,
    submission_id: str,
    tone: str = None
) -> str:
    """
    Generate audio feedback from translated text and upload to GCS.
    
    Args:
        text: Translated feedback text to convert to speech
        language_name: Language name (Hindi, Punjabi, Marathi, etc.) or language code
        submission_id: Submission ID for file naming
        tone: Optional tone parameter (currently not used)
    
    Returns:
        Public URL of the uploaded audio file on GCS
    
    Raises:
        ValueError: If text is empty or invalid
        frappe.ValidationError: If audio generation or upload fails
    """
    if not text or not text.strip():
        raise ValueError("Text cannot be empty")
    
    if not submission_id:
        raise ValueError("Submission ID is required")
    
    filename_stem = f"feedback_{submission_id}"

    # Create temporary directory for audio file
    try:
        temp_dir = frappe.get_site_path("private", "tmp", "feedback_audio")
    except (AttributeError, RuntimeError):
        # Fallback for when running outside Frappe context
        temp_dir = os.path.join(os.path.expanduser("~"), ".frappe_tmp", "feedback_audio")
    os.makedirs(temp_dir, exist_ok=True)

    local_audio_path = None

    try:
        frappe.logger().info(
            f"Generating audio for submission {submission_id} in language {language_name}"
        )
        local_audio_path = synthesize_speech(
            text=text,
            language_name=language_name,
            output_dir=temp_dir,
            filename_stem=filename_stem,
            tone=tone,
        )
        uploaded_filename = os.path.basename(local_audio_path)

        # Upload to GCS
        frappe.logger().info(
            f"Uploading audio to GCS for submission {submission_id}"
        )
        public_url = upload_audio_feedback_to_gcs(
            local_audio_path,
            submission_id,
            uploaded_filename,
            _resolve_gcs_settings_name(),
        )

        return public_url

    except Exception as e:
        frappe.logger().error(
            f"Error generating feedback audio for submission {submission_id}: {str(e)}"
        )
        raise frappe.ValidationError(f"Failed to generate feedback audio: {str(e)}")

    finally:
        # Clean up local file after upload
        if local_audio_path and os.path.exists(local_audio_path):
            try:
                os.remove(local_audio_path)
                frappe.logger().info(
                    f"Cleaned up temporary audio file: {local_audio_path}"
                )
            except Exception as e:
                frappe.logger().warning(
                    f"Failed to delete temporary audio file {local_audio_path}: {str(e)}"
                )


def get_pre_generated_feedback_audio(feedback_type: str, language_name: str) -> str:
    if feedback_type == 'plagarised':
        pass

    elif feedback_type == 'ai-generated':
        pass

    elif feedback_type == 'system-error':
        pass

