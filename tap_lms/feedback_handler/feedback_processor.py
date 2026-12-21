import json
import re
from datetime import datetime
from typing import Any, Dict, Optional, Tuple
import frappe
from tap_lms.utils.audio_stitcher import (
    build_stitched_audio_object_name,
    is_valid_audio_url,
    stitch_audio_urls,
)
from tap_lms.utils.greeting_audio import ensure_student_greeting_audio

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _strip_control_chars(value: Any) -> Any:
    if isinstance(value, str):
        return _CONTROL_CHARS.sub("", value)
    if isinstance(value, list):
        return [_strip_control_chars(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_control_chars(v) for k, v in value.items()}
    return value




class FeedbackProcessor:
    """
    Handles message parsing/validation and all DB updates for feedback processing.
    
    """

    def parse_and_validate(self, body: bytes) -> Tuple[Dict[str, Any], str]:
        try:
            message_data = json.loads(body)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON: {str(e)}") from e

        submission_id = message_data.get("submission_id")
        if not submission_id:
            raise ValueError("Missing submission_id in message")

        if not message_data.get("feedback"):
            raise ValueError("Missing feedback data in message")

        return message_data, submission_id

    def ensure_submission_exists(self, submission_id: str) -> None:
        # Preserve the existing (odd) behavior: commit and re-check in case another txn created it.
        if frappe.db.exists("Submission", submission_id):
            return

        frappe.logger().error(f"Submission {submission_id} not found. Commiting DB.")
        frappe.db.commit()

        if not frappe.db.exists("Submission", submission_id):
            raise ValueError(f"Submission {submission_id} not found")

    def mark_submission_failed(self, submission_id: str, error_message: str) -> None:
        # set_value skips validation, so bad feedback data cannot block marking the failure.
        frappe.db.set_value(
            "Submission",
            submission_id,
            {"status": "Failed", "failure_reason": error_message[:500]},
        )

    def _resolve_student_greeting_url(
        self, student_id: Optional[str], translation_language: str
    ) -> Optional[str]:
        return ensure_student_greeting_audio(student_id, translation_language)

    def _resolve_final_audio_url(
        self,
        submission_id: str,
        student_id: Optional[str],
        translation_language: str,
        rag_audio_url: Optional[str],
    ) -> str:
        if not is_valid_audio_url(rag_audio_url):
            return "Null"

        clean_rag_url = rag_audio_url.strip()
        greeting_url = self._resolve_student_greeting_url(student_id, translation_language)
        if not is_valid_audio_url(greeting_url):
            return clean_rag_url

        try:
            object_name = build_stitched_audio_object_name(
                "audio_feedback", submission_id, f"feedback_{submission_id}.mp3"
            )
            return stitch_audio_urls([greeting_url, clean_rag_url], object_name=object_name)
        except Exception as exc:
            frappe.logger().error(
                f"Failed to stitch greeting and feedback audio for submission {submission_id}: {exc}"
            )
            return clean_rag_url

    def update_submission(self, message_data: Dict[str, Any]) -> None:
        submission_id = message_data["submission_id"]
        feedback_data = _strip_control_chars(message_data.get("feedback", {}))
        plagiarism_data = feedback_data.get("plagiarism_output", {})

        submission = frappe.get_doc("Submission", submission_id)

        # Extract plagiarism data
        is_plagiarized = plagiarism_data.get("is_plagiarized", False)
        is_ai_generated = plagiarism_data.get("is_ai_generated", False)
        match_type = plagiarism_data.get("match_type", "original")
        plagiarism_source = plagiarism_data.get("plagiarism_source", "none")
        similarity_score = plagiarism_data.get("similarity_score", 0.0)
        ai_detection_source = plagiarism_data.get("ai_detection_source")
        ai_confidence = plagiarism_data.get("ai_confidence", 0.0)
        similar_sources = plagiarism_data.get("similar_sources", [])

        # if is_plagiarized:
        #     audio_feedback_url = 
        #     overall_feedback_translated = 


        plagiarism_status = self._determine_plagiarism_status(
            is_plagiarized, is_ai_generated, match_type, plagiarism_source
        )
        result_status = self._determine_result_status(is_plagiarized, is_ai_generated)
        grade = self._extract_grade(feedback_data, submission_id)

        rubric_evaluations = feedback_data.get("rubric_evaluations", [])
        rubric_evaluations_rows = []
        for rubric in rubric_evaluations:
            skill = rubric.get("Skill")
            if skill == "Content Knowledge" or skill == "Creativity":
                rubric_evaluations_rows.append(
                    {
                        "skill": rubric.get("Skill", ""),
                        "grade_value": float(rubric.get("grade_value", 0)),
                        "observation": rubric.get("observation", ""),
                    }
                )


        # Extract translated feedback, language, and pre-resolved feedback audio URL from RAG
        overall_feedback_translated = feedback_data.get("overall_feedback_translated", "")
        translation_language = feedback_data.get("translation_language", "English")
        rag_audio_url = (
            feedback_data.get("feedback_audio_url")
            or feedback_data.get("audio_feedback_url")
            or ""
        )
        student_id = message_data.get("student_id") or getattr(submission, "student", None)
        audio_feedback_url = self._resolve_final_audio_url(
            submission_id=submission_id,
            student_id=student_id,
            translation_language=translation_language,
            rag_audio_url=rag_audio_url,
        )

        update_data = {
            "status": "Completed",
            "result_status": result_status,
            "completed_at": datetime.now(),
            # Plagiarism fields
            "plagiarism_status": plagiarism_status,
            "is_plagiarized": is_plagiarized,
            "match_type": match_type,
            "plagiarism_source": plagiarism_source,
            "similarity_score": similarity_score * 100,
            "similar_sources": json.dumps(similar_sources),
            # AI detection fields
            "is_ai_generated": is_ai_generated,
            "ai_detection_source": ai_detection_source or "",
            "ai_confidence": ai_confidence * 100,
            # Feedback fields
            "grade": grade,
            # H-3 (2026-06-15): normalize at ingress so the routing-gate check
            # in feedback_consumer_hook.on_feedback_ready can use a single
            # case-sensitive comparison (== "Invalid") instead of defensive
            # title/lower dual-check. AI sources have been observed writing
            # both "Invalid" and "invalid"; canonicalize here.
            "submission_validity": (feedback_data.get("submission_validity") or "").strip().capitalize(),
            "overall_feedback": feedback_data.get("overall_feedback", ""),
            "overall_feedback_translated": overall_feedback_translated,
            "translation_language": translation_language,
            "audio_feedback_url": audio_feedback_url,
            "generated_feedback": json.dumps(feedback_data, indent=2, ensure_ascii=False),
            "plagiarism_result": message_data.get("plagiarism_score", 0),
        }
        # Only replace the child table when this result has rubric rows, so rows
        # saved by On Demand Evaluation jobs are kept.
        if rubric_evaluations_rows:
            update_data["rubric_evaluations"] = rubric_evaluations_rows

        submission.update(update_data)
        submission.save(ignore_permissions=True)

    def _determine_result_status(self, is_plagiarized: bool, is_ai_generated: bool) -> str:
        if is_plagiarized or is_ai_generated:
            return "Success - Flagged"
        return "Success - Original"

    def _determine_plagiarism_status(
        self,
        is_plagiarized: bool,
        is_ai_generated: bool,
        match_type: str,
        plagiarism_source: str,
    ) -> str:
        if is_ai_generated:
            return "Flagged - AI Generated"

        if is_plagiarized:
            if plagiarism_source in ["peer", "peer_collusion"]:
                return "Flagged - Peer Plagiarism"
            if plagiarism_source in ["self_cross_assignment", "self_late_resubmission"]:
                return "Flagged - Self Plagiarism"
            if plagiarism_source == "reference":
                return "Flagged - Reference Plagiarism"

        if not is_plagiarized:
            if match_type == "resubmission_allowed":
                return "Resubmission Allowed"
            return "Original"


    def _extract_grade(self, feedback_data: Dict[str, Any], submission_id: str) -> Optional[float]:
        grade_recommendation: Any = feedback_data.get("final_grade")
        if grade_recommendation is None:
            # Kaapi feedback runs return no grade.
            return None

        try:
            if isinstance(grade_recommendation, str):
                grade_clean = "".join(
                    c for c in grade_recommendation if c.isdigit() or c == "."
                )
                grade = float(grade_clean) if grade_clean else 0.0
            else:
                grade = float(grade_recommendation)
        except (ValueError, TypeError):
            grade = 0.0
            frappe.logger().warning(
                f"Could not parse grade '{grade_recommendation}' for submission {submission_id}, using 0.0"
            )

        return grade




# if plagiarism_source == "peer":
#     stock_message = "invalid_submission_peer_plagiarism"
# elif plagiarism_source == "self":
#     stock_message = "invalid_submission_self_plagiarism"
# elif plagiarism_source == "reference":
#     stock_message = "invalid_submission_reference_plagiarism"

# if match_type == "exact_duplicate":
#     pass
# elif match_type == "near_duplicate": semantic_match
#     pass
# elif match_type == "resubmission_allowed":
#     pass
# elif match_type == "original":
#     pass
# elif match_type == "stock_image": ## same as ai generated
