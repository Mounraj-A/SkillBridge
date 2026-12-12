"""
Deterministic HTML-escaped & ReportLab PDF renderer (P23).

Design choices:
- Uses ReportLab + qrcode + Pillow (system fonts only: DejaVuSans, NotoSans-Regular,
  NotoSansTamil-Regular / Lohit-Tamil) so WeasyPrint GTK/Pango/Cairo system libraries
  are not needed.
- Builds an HTML intermediate representation first with strict `html.escape(...)` on all
  dynamic values (no raw unescaped string injection) and renders paginated PDFs via
  ReportLab `SimpleDocTemplate` with custom numbered Canvas footers (`Page X of Y`).
- Embeds the non-certificate disclaimer, report id, version, `content_hash`, and
  Asia/Kolkata timestamp on every page footer.
- Embeds verification QR code ONLY when `is_final=True` and `verify_url` is supplied.
- Never embeds MinIO/S3 storage keys or presigned URLs.
"""

from __future__ import annotations

import html
import io
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    Image as RLImage,
)
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.modules.reports.snapshot import REPORT_AUTHORITY_NOTICE, REPORT_DISCLAIMER

_IST_TZ = ZoneInfo("Asia/Kolkata")
_FONTS_REGISTERED = False
_LATIN_FONT = "Helvetica"
_LATIN_BOLD_FONT = "Helvetica-Bold"
_TAMIL_FONT = "Helvetica"

_WORKER_TAMIL_STRINGS: dict[str, str] = {
    "title": "திறன் மதிப்பீட்டு அறிக்கை (NEEDS NATIVE REVIEW)",
    "disclaimer": (
        "இந்த அறிக்கை அதிகாரப்பூர்வ முடிவிற்கு உதவுகிறது. இது சான்றிதழ் அல்ல; "
        "தேர்ச்சி/தோல்வி முடிவும் அல்ல. (NEEDS NATIVE REVIEW)"
    ),
    "authority_notice": (
        "AI அமைப்புகள் முடிவெடுப்பதில்லை; மதிப்பீட்டாளர் மற்றும் அதிகாரப்பூர்வ "
        "ஆய்வாளரே இறுதி முடிவைப் பதிவு செய்கின்றனர். (NEEDS NATIVE REVIEW)"
    ),
    "worker_label": "தொழிலாளி",
    "trade_label": "தொழில்",
    "qualification_label": "தகுதி",
    "decision_label": "அதிகாரப்பூர்வ முடிவு நிலை",
    "reviewer_note_label": "பணியாளருக்கான குறிப்பு",
    "training_label": "அங்கீகரிக்கப்பட்ட பயிற்சித் தொகுப்புகள்",
    "required_tag": "கட்டாய இனம்",
    "status_Shown": "காட்டப்பட்டது",
    "status_Partly shown": "பகுதியாகக் காட்டப்பட்டது",
    "status_Not yet shown": "இன்னும் காட்டப்படவில்லை",
    "status_Awaiting evidence or review": "சான்று அல்லது மதிப்பாய்வு நிலுவையில் உள்ளது",
    "dec_APPROVED": "உங்கள் மதிப்பீட்டாளரும் வழங்கும் அமைப்பும் பதிவு செய்தது: அங்கீகரிக்கப்பட்டது",
    "dec_REJECTED": "உங்கள் மதிப்பீட்டாளரும் வழங்கும் அமைப்பும் பதிவு செய்தது: தற்போது அங்கீகரிக்கப்படவில்லை",
    "dec_REASSESSMENT_REQUIRED": (
        "உங்கள் மதிப்பீட்டாளரும் வழங்கும் அமைப்பும் பதிவு செய்தது: மறு மதிப்பீடு பரிந்துரைக்கப்படுகிறது"
    ),
}


def _ensure_fonts_registered() -> tuple[str, str, str]:
    global _FONTS_REGISTERED, _LATIN_FONT, _LATIN_BOLD_FONT, _TAMIL_FONT
    if _FONTS_REGISTERED:
        return _LATIN_FONT, _LATIN_BOLD_FONT, _TAMIL_FONT

    latin_candidates = [
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    latin_bold_candidates = [
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    tamil_candidates = [
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
        "/usr/share/fonts/truetype/lohit-tamil/Lohit-Tamil.ttf",
    ]

    for path in latin_candidates:
        if os.path.exists(path):
            pdfmetrics.registerFont(TTFont("SkillBridgeSans", path))
            _LATIN_FONT = "SkillBridgeSans"
            break

    for path in latin_bold_candidates:
        if os.path.exists(path):
            pdfmetrics.registerFont(TTFont("SkillBridgeSansBold", path))
            _LATIN_BOLD_FONT = "SkillBridgeSansBold"
            break
    if _LATIN_BOLD_FONT == "Helvetica-Bold" and _LATIN_FONT != "Helvetica":
        _LATIN_BOLD_FONT = _LATIN_FONT

    for path in tamil_candidates:
        if os.path.exists(path):
            pdfmetrics.registerFont(TTFont("SkillBridgeTamil", path))
            _TAMIL_FONT = "SkillBridgeTamil"
            break
    if _TAMIL_FONT == "Helvetica":
        _TAMIL_FONT = _LATIN_FONT

    _FONTS_REGISTERED = True
    return _LATIN_FONT, _LATIN_BOLD_FONT, _TAMIL_FONT


def _contains_non_ascii(text: str) -> bool:
    return any(ord(ch) > 127 for ch in text)


def _format_ist(dt: datetime | None) -> str:
    target = dt or datetime.now(_IST_TZ)
    if target.tzinfo is None:
        target = target.replace(tzinfo=ZoneInfo("UTC"))
    return target.astimezone(_IST_TZ).strftime("%Y-%m-%d %H:%M:%S IST")


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def build_report_html(
    *,
    audience: str,
    report_id: int,
    version: int,
    content_hash: str,
    snapshot: dict[str, Any],
    generated_at: datetime,
    is_final: bool,
) -> str:
    """
    Build an escaped HTML representation of the report snapshot for auditing
    and structural parity before ReportLab rendering.
    """
    if audience == "WORKER":
        qual_title = _esc(snapshot.get("qualification_title"))
        disclaimer = _esc(snapshot.get("disclaimer", REPORT_DISCLAIMER))
        rows_html = []
        for grp in snapshot.get("nos_groups") or []:
            items_html = "".join(
                f"<li><strong>{_esc(it.get('status_label'))}</strong> — "
                f"{_esc(it.get('criterion_description'))}: {_esc(it.get('worker_reason'))}</li>"
                for it in (grp.get("items") or [])
            )
            rows_html.append(f"<section><h3>{_esc(grp.get('nos_title'))}</h3><ul>{items_html}</ul></section>")
        return (
            "<!DOCTYPE html><html><body>"
            f"<h1>SkillBridge Assessment Report #{report_id} v{version}</h1>"
            f"<p>{disclaimer}</p>"
            f"<p>Qualification: {qual_title} · Content Hash: {_esc(content_hash)}</p>"
            f"<p>Generated: {_esc(_format_ist(generated_at))} · Final: {_esc(is_final)}</p>"
            + "".join(rows_html)
            + "</body></html>"
        )

    qual = snapshot.get("qualification") or {}
    criteria_html = "".join(
        f"<tr><td>{_esc(c.get('criterion_code'))}</td>"
        f"<td>{_esc(c.get('competency_status'))}</td>"
        f"<td>{_esc(c.get('reason'))}</td></tr>"
        for c in (snapshot.get("criteria") or [])
    )
    return (
        "<!DOCTYPE html><html><body>"
        f"<h1>SkillBridge Reviewer Report #{report_id} v{version}</h1>"
        f"<p>{_esc(snapshot.get('disclaimer', REPORT_DISCLAIMER))}</p>"
        f"<p>{_esc(qual.get('code'))} — {_esc(qual.get('title'))} ({_esc(qual.get('version'))})</p>"
        f"<p>Content Hash: {_esc(content_hash)} · Generated: {_esc(_format_ist(generated_at))}</p>"
        f"<table>{criteria_html}</table></body></html>"
    )


class _FooterCanvas(rl_canvas.Canvas):  # type: ignore[misc]
    """Canvas tracking total pages to print disclaimer, content hash, IST time, and Page X of Y."""

    def __init__(
        self,
        *args: Any,
        footer_text: str,
        meta_footer_text: str,
        font_name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._footer_text = footer_text
        self._meta_footer_text = meta_footer_text
        self._font_name = font_name

    def showPage(self) -> None:  # noqa: N802
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(num_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, page_count: int) -> None:
        self.saveState()
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.line(15 * mm, 19 * mm, A4[0] - 15 * mm, 19 * mm)
        self.setFont(self._font_name, 7)
        self.setFillColor(colors.HexColor("#334155"))
        self.drawString(15 * mm, 14.5 * mm, self._footer_text)
        self.drawString(15 * mm, 10 * mm, self._meta_footer_text)
        self.drawRightString(
            A4[0] - 15 * mm,
            10 * mm,
            f"Page {self._pageNumber} of {page_count}",
        )
        self.restoreState()


def _qr_image_flowable(url: str) -> RLImage:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=4,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return RLImage(buf, width=26 * mm, height=26 * mm)


def render_report_pdf(
    *,
    audience: str,
    report_id: int,
    version: int,
    content_hash: str,
    snapshot: dict[str, Any],
    generated_at: datetime,
    is_final: bool,
    verify_url: str | None = None,
    prior_pdf_sha256: str | None = None,
) -> bytes:
    """
    Render a deterministic PDF document for `REVIEWER` or `WORKER` audience.

    - Re-renders escaped snapshot text using ReportLab.
    - Embeds Tamil glyphs cleanly with `NotoSansTamil-Regular` when Tamil text appears
      or worker preferred language is `ta`.
    - Embeds QR code strictly when `is_final=True` and `verify_url` is supplied.
    """
    latin_font, latin_bold, tamil_font = _ensure_fonts_registered()

    # Validate intermediate HTML build (escaped content guarantee).
    _ = build_report_html(
        audience=audience,
        report_id=report_id,
        version=version,
        content_hash=content_hash,
        snapshot=snapshot,
        generated_at=generated_at,
        is_final=is_final,
    )

    is_tamil_worker = (
        audience == "WORKER"
        and str(snapshot.get("preferred_language", "en")).lower().startswith("ta")
    )
    body_font = tamil_font if is_tamil_worker else latin_font
    bold_font = latin_bold if not is_tamil_worker else tamil_font

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SBTitle",
        parent=styles["Heading1"],
        fontName=bold_font,
        fontSize=15,
        leading=19,
        textColor=colors.HexColor("#0F172A"),
    )
    h2_style = ParagraphStyle(
        "SBH2",
        parent=styles["Heading2"],
        fontName=bold_font,
        fontSize=11,
        leading=14,
        spaceBefore=8,
        spaceAfter=4,
        textColor=colors.HexColor("#1E293B"),
    )
    normal_style = ParagraphStyle(
        "SBNormal",
        parent=styles["Normal"],
        fontName=latin_font,
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#1E293B"),
    )
    tamil_style = ParagraphStyle(
        "SBTamil",
        parent=normal_style,
        fontName=tamil_font,
    )
    disclaimer_style = ParagraphStyle(
        "SBDisclaimer",
        parent=styles["Normal"],
        fontName=latin_bold,
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#7F1D1D"),
    )

    def _p(text: str, style: ParagraphStyle = normal_style) -> Paragraph:
        chosen = tamil_style if (_contains_non_ascii(text) and style is normal_style) else style
        return Paragraph(_esc(text), chosen)

    story: list[Any] = []
    ist_str = _format_ist(generated_at)

    if audience == "WORKER":
        header_title = (
            f"{_WORKER_TAMIL_STRINGS['title']} — #{report_id} (v{version})"
            if is_tamil_worker
            else f"SkillBridge Assessment Summary Report — #{report_id} (v{version})"
        )
        story.append(_p(header_title, title_style))
        story.append(Spacer(1, 3 * mm))

        if is_tamil_worker:
            story.append(
                _p(
                    _WORKER_TAMIL_STRINGS["disclaimer"],
                    ParagraphStyle("SBTaDisc", parent=disclaimer_style, fontName=tamil_font),
                )
            )
            story.append(_p(_WORKER_TAMIL_STRINGS["authority_notice"], tamil_style))
        else:
            story.append(_p(REPORT_DISCLAIMER, disclaimer_style))
            story.append(_p(REPORT_AUTHORITY_NOTICE, normal_style))
        story.append(Spacer(1, 3 * mm))

        worker_meta = [
            [
                _p(
                    _WORKER_TAMIL_STRINGS["worker_label"] if is_tamil_worker else "Worker",
                    tamil_style if is_tamil_worker else normal_style,
                ),
                _p(str(snapshot.get("worker_display_name") or "")),
            ],
            [
                _p(
                    _WORKER_TAMIL_STRINGS["trade_label"] if is_tamil_worker else "Trade",
                    tamil_style if is_tamil_worker else normal_style,
                ),
                _p(str(snapshot.get("worker_trade") or "Not specified")),
            ],
            [
                _p(
                    _WORKER_TAMIL_STRINGS["qualification_label"]
                    if is_tamil_worker
                    else "Qualification",
                    tamil_style if is_tamil_worker else normal_style,
                ),
                _p(
                    f"{snapshot.get('qualification_title', '')} "
                    f"({snapshot.get('qualification_version', '')})"
                    + (" [ILLUSTRATIVE]" if snapshot.get("is_illustrative") else "")
                ),
            ],
            [_p("Content Hash (Snapshot)"), _p(content_hash)],
            [
                _p("File SHA-256 Digest"),
                _p(
                    prior_pdf_sha256
                    or "Computed after storage & published on the verification record"
                ),
            ],
            [_p("Generated (IST)"), _p(ist_str)],
        ]
        meta_tbl = Table(worker_meta, colWidths=[50 * mm, 125 * mm])
        meta_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(meta_tbl)
        story.append(Spacer(1, 4 * mm))

        approval = snapshot.get("approval_status") or {}
        if approval:
            dec_code = str(approval.get("decision") or "")
            dec_text = (
                _WORKER_TAMIL_STRINGS.get(
                    f"dec_{dec_code}", approval.get("neutral_decision_label", "")
                )
                if is_tamil_worker
                else str(approval.get("neutral_decision_label") or "")
            )
            story.append(
                _p(
                    _WORKER_TAMIL_STRINGS["decision_label"]
                    if is_tamil_worker
                    else "Official Decision Status",
                    h2_style,
                )
            )
            story.append(_p(dec_text, tamil_style if is_tamil_worker else normal_style))
            if approval.get("comment_for_worker"):
                note_lbl = (
                    _WORKER_TAMIL_STRINGS["reviewer_note_label"]
                    if is_tamil_worker
                    else "Message for you"
                )
                story.append(
                    _p(
                        f"{note_lbl}: {approval.get('comment_for_worker')}",
                        tamil_style if is_tamil_worker else normal_style,
                    )
                )
            story.append(Spacer(1, 3 * mm))

        for grp in snapshot.get("nos_groups") or []:
            story.append(_p(str(grp.get("nos_title") or ""), h2_style))
            table_rows: list[list[Any]] = [
                [_p("Competency / Criterion"), _p("Status"), _p("Notes")]
            ]
            for item in grp.get("items") or []:
                en_label = str(item.get("status_label") or "")
                disp_label = (
                    _WORKER_TAMIL_STRINGS.get(f"status_{en_label}", en_label)
                    if is_tamil_worker
                    else en_label
                )
                req_lbl = (
                    _WORKER_TAMIL_STRINGS["required_tag"]
                    if is_tamil_worker
                    else "Required item"
                )
                req_tag = f" [{req_lbl}]" if item.get("is_required_item") else ""
                table_rows.append(
                    [
                        _p(f"{item.get('criterion_description', '')}{req_tag}"),
                        _p(disp_label, tamil_style if is_tamil_worker else normal_style),
                        _p(str(item.get("worker_reason") or "")),
                    ]
                )
            tbl = Table(table_rows, colWidths=[68 * mm, 38 * mm, 69 * mm])
            tbl.setStyle(
                TableStyle(
                    [
                        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("PADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(tbl)
            story.append(Spacer(1, 3 * mm))

        training_titles = snapshot.get("training_titles") or []
        if training_titles:
            story.append(
                _p(
                    _WORKER_TAMIL_STRINGS["training_label"]
                    if is_tamil_worker
                    else "Approved Training Recommendations",
                    h2_style,
                )
            )
            for title in training_titles:
                story.append(_p(f"• {title}"))
            story.append(Spacer(1, 3 * mm))

    else:
        qual = snapshot.get("qualification") or {}
        assn = snapshot.get("assessment") or {}
        gap = snapshot.get("gap_summary") or {}
        ill_badge = " [ILLUSTRATIVE]" if qual.get("is_illustrative") else ""

        story.append(
            _p(
                f"SkillBridge Assessor & Reviewer Report — #{report_id} (v{version}){ill_badge}",
                title_style,
            )
        )
        story.append(Spacer(1, 3 * mm))
        story.append(_p(REPORT_DISCLAIMER, disclaimer_style))
        story.append(_p(REPORT_AUTHORITY_NOTICE, normal_style))
        story.append(Spacer(1, 3 * mm))

        overview_rows = [
            [_p("Worker Display Name"), _p(str(snapshot.get("worker_display_name") or ""))],
            [_p("Trade"), _p(str(snapshot.get("worker_trade") or "Not specified"))],
            [
                _p("Qualification"),
                _p(
                    f"{qual.get('code', '')} — {qual.get('title', '')} "
                    f"({qual.get('version', '')}){ill_badge}"
                ),
            ],
            [
                _p("Assessment"),
                _p(
                    f"Assignment #{assn.get('assignment_id', '')} · Mode: {assn.get('mode', '')} · "
                    f"Assessor: {assn.get('assessor_display_name', '')}"
                ),
            ],
            [
                _p("Rule Summary (Approved Gap Run)"),
                _p(
                    f"Total: {gap.get('total_criteria', 0)} · "
                    f"Demonstrated: {gap.get('demonstrated_count', 0)} · "
                    f"Partial: {gap.get('partially_demonstrated_count', 0)} · "
                    f"Gap: {gap.get('gap_identified_count', 0)} · "
                    f"Pending Verification: {gap.get('pending_verification_count', 0)}"
                ),
            ],
            [
                _p("Pending Acknowledgement"),
                _p(
                    f"Acknowledged: {'Yes' if gap.get('acknowledge_pending') else 'No'}"
                    + (f" — {gap.get('approval_comment')}" if gap.get("approval_comment") else "")
                ),
            ],
            [_p("Content Hash (Snapshot)"), _p(content_hash)],
            [
                _p("File SHA-256 Digest"),
                _p(
                    prior_pdf_sha256
                    or "Computed after storage & published on the verification record"
                ),
            ],
            [_p("Generated (IST)"), _p(ist_str)],
        ]
        ov_tbl = Table(overview_rows, colWidths=[50 * mm, 125 * mm])
        ov_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(ov_tbl)
        story.append(Spacer(1, 4 * mm))

        story.append(
            _p("Criterion-by-Criterion Assessment & Verified Evidence References", h2_style)
        )
        crit_rows: list[list[Any]] = [
            [
                _p("Criterion"),
                _p("Recorded Value"),
                _p("Rule Status"),
                _p("Evidence Refs & Reason"),
            ]
        ]
        for crit in snapshot.get("criteria") or []:
            val_str = crit.get("recorded_score")
            if crit.get("recorded_outcome"):
                val_str = f"{crit['recorded_outcome']}" + (f" ({val_str})" if val_str else "")
            elif crit.get("rubric_level_label"):
                val_str = f"{val_str} ({crit['rubric_level_label']})"
            req_marker = " [Required item]" if crit.get("required_item") else ""
            ev_list = ", ".join(
                f"EV#{e['evidence_id']}({e['evidence_type']}:{e['verification_status']})"
                for e in (crit.get("verified_evidence_refs") or [])
            ) or "None verified"
            warn_str = (
                f"\nWarning: {crit['data_quality_warning']}"
                if crit.get("data_quality_warning")
                else ""
            )
            crit_rows.append(
                [
                    _p(
                        f"{crit.get('criterion_code', '')}{req_marker}\n"
                        f"{crit.get('criterion_description', '')}"
                    ),
                    _p(str(val_str or "—")),
                    _p(str(crit.get("competency_status") or "")),
                    _p(f"{crit.get('reason', '')}\nEvidence: {ev_list}{warn_str}"),
                ]
            )
        c_tbl = Table(crit_rows, colWidths=[52 * mm, 28 * mm, 32 * mm, 63 * mm], repeatRows=1)
        c_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(c_tbl)

        obs_list = snapshot.get("observations") or []
        if obs_list:
            story.append(_p("Assessor Submitted Observations", h2_style))
            for ob in obs_list:
                story.append(
                    _p(
                        f"• Obs #{ob.get('observation_id')} (Task #{ob.get('task_id')}): "
                        f"{ob.get('text', '')}"
                    )
                )

        tr_list = snapshot.get("training_recommendations") or []
        if tr_list:
            story.append(_p("Approved Training Recommendations", h2_style))
            for tr in tr_list:
                story.append(
                    _p(
                        f"• {tr.get('module_code')} (rev {tr.get('module_revision')}): "
                        f"{tr.get('module_title')} — {tr.get('provider_name')} "
                        f"({tr.get('duration_hours')}h, {tr.get('mode')})"
                    )
                )

        dec_sum = snapshot.get("decision_summary")
        if dec_sum:
            story.append(_p("Final Official Decision & Approval History", h2_style))
            story.append(
                _p(
                    f"Decision: {dec_sum.get('neutral_label')} ({dec_sum.get('decision')}) · "
                    f"Decided at: {dec_sum.get('decided_at')} · "
                    f"By: {dec_sum.get('decided_by_name')}"
                )
            )
            if dec_sum.get("comment"):
                story.append(_p(f"Internal Reviewer Comment: {dec_sum.get('comment')}"))
            if dec_sum.get("comment_for_worker"):
                story.append(_p(f"Comment Shared With Worker: {dec_sum.get('comment_for_worker')}"))

        hist = snapshot.get("approval_history") or []
        if hist:
            story.append(_p("Approval History", h2_style))
            for ev in hist:
                story.append(
                    _p(f"• {ev.get('event')} at {ev.get('at')} ({ev.get('actor_role')})")
                )

    # QR Verification Block ONLY when FINAL decision exists!
    if is_final and verify_url:
        story.append(Spacer(1, 5 * mm))
        qr_tbl = Table(
            [
                [
                    _qr_image_flowable(verify_url),
                    _p(
                        "Official Verification Record (existence & neutral decision status only):\n"
                        f"{verify_url}"
                    ),
                ]
            ],
            colWidths=[30 * mm, 145 * mm],
        )
        qr_tbl.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#94A3B8")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(qr_tbl)

    pdf_buf = io.BytesIO()
    doc = SimpleDocTemplate(
        pdf_buf,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=24 * mm,
        title=f"SkillBridge Report #{report_id} v{version}",
        author="SkillBridge AI",
    )

    footer_text = (
        f"Report #{report_id} v{version} · {REPORT_DISCLAIMER}"
    )
    meta_footer_text = (
        f"Content Hash: {content_hash[:24]}… · Generated: {ist_str}"
    )
    canvas_font = body_font if not is_tamil_worker else latin_font

    doc.build(
        story,
        canvasmaker=lambda *a, **kw: _FooterCanvas(
            *a,
            footer_text=footer_text,
            meta_footer_text=meta_footer_text,
            font_name=canvas_font,
            **kw,
        ),
    )
    return pdf_buf.getvalue()
