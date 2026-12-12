"""Canonical registry of content-free notification events and validators."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.core.config import settings

ALLOWED_PLACEHOLDERS = frozenset({"link", "date", "time"})
_PLACEHOLDER_PATTERN = re.compile(r"\{([A-Za-z0-9_]*)\}")
_URL_PATTERN = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_SMS_GSM_LIMIT = 160
_SMS_UCS2_WARN_LIMIT = 70
_MAX_EMAIL_SUBJECT_LEN = 160
_MAX_CHANNEL_BODY_LEN = 2000


@dataclass(frozen=True)
class EventTypeSpec:
    """Definition of one content-free platform notification event."""

    event_type: str
    mandatory: bool
    urgent: bool
    default_deep_link: str
    en_title: str
    en_body: str
    ta_title: str
    ta_body: str


# Every template strictly uses ONLY fixed content-free copy + whitelisted placeholders
# ({link}, {date}, {time}). ZERO outcomes, scores, names, reasons, documents, or comments.
NOTIFICATION_EVENT_SPECS: tuple[EventTypeSpec, ...] = (
    EventTypeSpec(
        event_type="SECURITY_ALERT",
        mandatory=True,
        urgent=True,
        default_deep_link="/notifications",
        en_title="Security alert on your account",
        en_body="Important security activity was recorded. Review your account at {link}",
        ta_title="கணக்கு பாதுகாப்பு எச்சரிக்கை (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் கணக்கில் பாதுகாப்பு செயல்பாடு பதிவானது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ACCOUNT_NOTICE",
        mandatory=True,
        urgent=True,
        default_deep_link="/notifications",
        en_title="Important account notice",
        en_body="There is an important notice regarding your account. View details at {link}",
        ta_title="முக்கிய கணக்கு அறிவிப்பு (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் கணக்கு குறித்த முக்கிய அறிவிப்பு உள்ளது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="REPORT_DECISION_RECORDED",
        mandatory=True,
        urgent=False,
        default_deep_link="/worker/reports",
        en_title="Assessment decision recorded",
        en_body="A decision on your assessment has been recorded. View details at {link}",
        ta_title="மதிப்பீட்டு முடிவு பதிவு செய்யப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் மதிப்பீட்டின் முடிவு பதிவு செய்யப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ASSESSMENT_ASSIGNED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/assessment",
        en_title="Assessment assigned",
        en_body="An assessment assignment has been updated. Open {link} for next steps.",
        ta_title="மதிப்பீடு ஒதுக்கப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="மதிப்பீடு ஒதுக்கப்பட்டுள்ளது. விவரங்களுக்கு பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ASSESSMENT_SCHEDULED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/assessment",
        en_title="Assessment scheduled",
        en_body="Your assessment is scheduled for {date} at {time}. View details at {link}",
        ta_title="மதிப்பீடு அட்டவணைப்படுத்தப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் மதிப்பீடு {date} {time} அன்று அமைக்கப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ASSESSMENT_RESCHEDULED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/assessment",
        en_title="Assessment rescheduled",
        en_body="Your assessment slot moved to {date} at {time}. View details at {link}",
        ta_title="மதிப்பீட்டு நேரம் மாற்றப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் மதிப்பீட்டு நேரம் {date} {time} என மாற்றப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ASSESSMENT_CANCELLED",
        mandatory=False,
        urgent=True,
        default_deep_link="/worker/assessment",
        en_title="Assessment cancelled",
        en_body="An assessment schedule update is available. Please open {link}",
        ta_title="மதிப்பீடு ரத்து செய்யப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="மதிப்பீட்டு அட்டவணை புதுப்பிப்பு உள்ளது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="ASSESSMENT_SUBMITTED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/assessment",
        en_title="Assessment submitted",
        en_body="A practical assessment submission was recorded. View status at {link}",
        ta_title="மதிப்பீடு சமர்ப்பிக்கப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="நடைமுறை மதிப்பீடு சமர்ப்பிக்கப்பட்டது. நிலையைப் பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="QUALIFICATION_CONFIRMED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/qualifications",
        en_title="Qualification confirmed",
        en_body="Your qualification selection has been updated. Open {link}",
        ta_title="தகுதி உறுதிப்படுத்தப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் தகுதித் தேர்வு புதுப்பிக்கப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="QUALIFICATION_MISMATCH_FLAGGED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/qualifications",
        en_title="Qualification update available",
        en_body="Your qualification selection requires attention. Open {link}",
        ta_title="தகுதி புதுப்பிப்பு உள்ளது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் தகுதித் தேர்வில் கவனம் தேவை. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="MORE_INFO_REQUESTED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/experience",
        en_title="More information requested",
        en_body="Additional profile details were requested. Open {link}",
        ta_title="கூடுதல் தகவல் கோரப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="கூடுதல் சுயவிவர விவரங்கள் கோரப்பட்டுள்ளன. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="SKILL_GAP_REPORT_READY",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/gaps",
        en_title="Skill-gap summary available",
        en_body="Your skill-gap summary is ready to view in your portal at {link}",
        ta_title="திறன் இடைவெளி சுருக்கம் தயார் (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் திறன் இடைவெளி சுருக்கம் தயாராக உள்ளது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_PLAN_AVAILABLE",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/training",
        en_title="Suggested training available",
        en_body="Your training plan update is ready to view at {link}",
        ta_title="பரிந்துரைக்கப்பட்ட பயிற்சி தயார் (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் பயிற்சித் திட்டம் புதுப்பிக்கப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_ENROLMENT_CONFIRMED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/training",
        en_title="Training enrolment updated",
        en_body="Your training enrolment has an update. View details at {link}",
        ta_title="பயிற்சி சேர்க்கை புதுப்பிக்கப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் பயிற்சி சேர்க்கையில் புதுப்பிப்பு உள்ளது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_ENROLMENT_DECLINED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/training",
        en_title="Training enrolment updated",
        en_body="Your training enrolment request was updated. View details at {link}",
        ta_title="பயிற்சி சேர்க்கை புதுப்பிப்பு (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் பயிற்சி கோரிக்கை புதுப்பிக்கப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_COMPLETION_NEEDS_REVIEW",
        mandatory=False,
        urgent=False,
        default_deep_link="/assessor/training/enrolments",
        en_title="Training completion review needed",
        en_body="A training completion submission is ready for review at {link}",
        ta_title="பயிற்சி நிறைவு ஆய்வு தேவை (NEEDS NATIVE REVIEW)",
        ta_body="பயிற்சி நிறைவு சமர்ப்பிப்பு ஆய்விற்குத் தயார். பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_COMPLETION_CONFIRMED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/training",
        en_title="Training completion confirmed",
        en_body="Your training completion update was recorded. View at {link}",
        ta_title="பயிற்சி நிறைவு உறுதி செய்யப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் பயிற்சி நிறைவு பதிவு செய்யப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_COMPLETION_REJECTED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/training",
        en_title="Training completion update",
        en_body="Your training completion claim needs attention. Open {link}",
        ta_title="பயிற்சி நிறைவு புதுப்பிப்பு (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் பயிற்சி நிறைவு கோரிக்கையில் கவனம் தேவை. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TRAINING_COMPLETED_REASSESSMENT_HINT",
        mandatory=False,
        urgent=False,
        default_deep_link="/assessor/candidates",
        en_title="Training completed; consider reassessment",
        en_body="A worker training update was confirmed. Review queue at {link}",
        ta_title="பயிற்சி முடிந்தது; மறுமதிப்பீட்டைப் பரிசீலிக்கவும் (NEEDS NATIVE REVIEW)",
        ta_body="பயிற்சி நிறைவு உறுதி செய்யப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="REPORT_AWAITING_REVIEW",
        mandatory=False,
        urgent=False,
        default_deep_link="/reviewer",
        en_title="Report awaiting review",
        en_body="A report is awaiting your review. Open {link}",
        ta_title="அறிக்கை மதிப்பாய்விற்காகக் காத்திருக்கிறது (NEEDS NATIVE REVIEW)",
        ta_body="ஒரு அறிக்கை உங்கள் ஆய்விற்காகக் காத்திருக்கிறது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="REPORT_WITHDRAWN",
        mandatory=False,
        urgent=False,
        default_deep_link="/reviewer",
        en_title="Report withdrawn before review",
        en_body="A submitted report was withdrawn before decision. Open {link}",
        ta_title="முடிவிற்கு முன் அறிக்கை திரும்பப் பெறப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="சமர்ப்பிக்கப்பட்ட அறிக்கை திரும்பப் பெறப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="EVIDENCE_MALWARE_QUARANTINED",
        mandatory=False,
        urgent=True,
        default_deep_link="/admin/evidence",
        en_title="Evidence upload quarantined",
        en_body="An evidence upload was quarantined during security scan. Inspect {link}",
        ta_title="சான்று பதிவேற்றம் தனிமைப்படுத்தப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="பாதுகாப்பு சோதனையில் சான்று தனிமைப்படுத்தப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="APPEAL_SUBMITTED",
        mandatory=False,
        urgent=False,
        default_deep_link="/appeals",
        en_title="Worker appeal submitted",
        en_body="An appeal item requires review in the appeals queue at {link}",
        ta_title="மேல்முறையீடு சமர்ப்பிக்கப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body=(
            "மேல்முறையீட்டு வரிசையில் ஒரு கோரிக்கை ஆய்விற்கு உள்ளது. "
            "பார்க்க: {link} (NEEDS NATIVE REVIEW)"
        ),
    ),
    EventTypeSpec(
        event_type="APPEAL_UPDATED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/appeals",
        en_title="Appeal status updated",
        en_body="There is a status update on your appeal. View details at {link}",
        ta_title="மேல்முறையீட்டு நிலை புதுப்பிக்கப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் மேல்முறையீட்டு நிலை புதுப்பிக்கப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="APPEAL_RESPONDED",
        mandatory=False,
        urgent=False,
        default_deep_link="/worker/appeals",
        en_title="Appeal response recorded",
        en_body="A response to your appeal has been recorded. View details at {link}",
        ta_title="மேல்முறையீட்டுப் பதில் பதிவு செய்யப்பட்டது (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் மேல்முறையீட்டிற்குப் பதில் பதிவு செய்யப்பட்டது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
    EventTypeSpec(
        event_type="TEST_NOTIFICATION",
        mandatory=False,
        urgent=True,
        default_deep_link="/notifications/preferences",
        en_title="SkillBridge notification test",
        en_body="Your notification delivery preferences are active. Manage settings at {link}",
        ta_title="அறிவிப்பு சோதனை (NEEDS NATIVE REVIEW)",
        ta_body="உங்கள் அறிவிப்பு சேவை செயலில் உள்ளது. பார்க்க: {link} (NEEDS NATIVE REVIEW)",
    ),
)

EVENT_SPEC_BY_TYPE: dict[str, EventTypeSpec] = {
    s.event_type: s for s in NOTIFICATION_EVENT_SPECS
}
MANDATORY_EVENT_TYPES: frozenset[str] = frozenset(
    s.event_type for s in NOTIFICATION_EVENT_SPECS if s.mandatory
)
URGENT_EVENT_TYPES: frozenset[str] = frozenset(
    s.event_type for s in NOTIFICATION_EVENT_SPECS if s.urgent
)


def is_mandatory_event(event_type: str) -> bool:
    """Return True if an event cannot be muted in-app."""
    return event_type in MANDATORY_EVENT_TYPES


def is_urgent_event(event_type: str) -> bool:
    """Return True if an event skips quiet hours (never skips opt-in)."""
    return event_type in URGENT_EVENT_TYPES


def validate_template_content(
    *,
    channel: str,
    language: str,
    subject: str | None,
    body: str,
) -> list[str]:
    """
    Validate template safety and return non-blocking warnings list.
    Raises ValueError for markup, disallowed placeholders, external URLs, or hard length limits.
    """
    if not body or not body.strip():
        raise ValueError("Template body cannot be empty.")

    fields_to_check = [body]
    if subject is not None:
        fields_to_check.append(subject)

    for text_val in fields_to_check:
        if "<" in text_val or ">" in text_val or "</" in text_val or "&lt;" in text_val.lower():
            raise ValueError("Templates must be plain text only without HTML or markup.")

        for match in _PLACEHOLDER_PATTERN.finditer(text_val):
            ph = match.group(1)
            if ph not in ALLOWED_PLACEHOLDERS:
                raise ValueError(
                    f"Unsupported placeholder '{{{ph}}}'. "
                    "Allowed placeholders: {link}, {date}, {time}."
                )

        # Reject unmatched braces
        stripped_valid = _PLACEHOLDER_PATTERN.sub("", text_val)
        if "{" in stripped_valid or "}" in stripped_valid:
            raise ValueError("Malformed placeholder braces in template.")

        allowed_host = urlparse(settings.PUBLIC_APP_BASE_URL).netloc.lower()
        for url_match in _URL_PATTERN.finditer(text_val):
            parsed = urlparse(url_match.group(0))
            if parsed.netloc.lower() != allowed_host:
                raise ValueError(
                    "External URLs are not permitted in templates; use {link} or platform domain."
                )

    if len(body) > _MAX_CHANNEL_BODY_LEN:
        raise ValueError(f"Template body cannot exceed {_MAX_CHANNEL_BODY_LEN} characters.")
    if subject is not None and len(subject) > _MAX_EMAIL_SUBJECT_LEN:
        raise ValueError(f"Template subject cannot exceed {_MAX_EMAIL_SUBJECT_LEN} characters.")

    warnings: list[str] = []
    if channel == "SMS":
        rendered_est = render_template_text(
            body,
            link="/worker/reports",
            date_str="2026-12-10",
            time_str="10:30 IST",
        )
        if len(rendered_est) > _SMS_GSM_LIMIT:
            raise ValueError(
                f"SMS template exceeds {_SMS_GSM_LIMIT} chars when rendered ({len(rendered_est)})."
            )
        has_unicode = any(ord(ch) > 127 for ch in body)
        if (has_unicode or language == "ta") and len(rendered_est) > _SMS_UCS2_WARN_LIMIT:
            warnings.append(
                f"Unicode/Tamil SMS messages over {_SMS_UCS2_WARN_LIMIT} chars split segments."
            )

    return warnings


def render_template_text(
    template_text: str,
    *,
    link: str,
    date_str: str,
    time_str: str,
) -> str:
    """Safely substitute ONLY whitelisted {link}, {date}, {time} placeholders."""
    replacements = {
        "link": link,
        "date": date_str,
        "time": time_str,
    }
    return _PLACEHOLDER_PATTERN.sub(
        lambda m: replacements.get(m.group(1), m.group(0)), template_text
    )
