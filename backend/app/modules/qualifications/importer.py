import csv
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

from app.core.exceptions import BadRequestError, PayloadTooLargeError
from app.modules.qualifications.schemas import (
    CriterionInput,
    ImportRowError,
    NOSInput,
    QualificationPackInput,
    RubricInput,
    RubricLevelInput,
    ScoringType,
)

MAX_IMPORT_FILE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMPORT_ROWS = 5000

_FORMULA_PREFIXES = ("=", "+", "-", "@")
_ALLOWED_SCORING_TYPES: set[str] = {"NUMERIC", "CATEGORICAL", "PASS_FAIL"}

_REQUIRED_CSV_COLUMNS = {
    "qualification_code",
    "qualification_title",
    "sector",
    "version",
    "nos_code",
    "nos_title",
    "criterion_code",
    "criterion_description",
    "scoring_type",
}


def sanitize_spreadsheet_cell(value: str) -> str:
    """Neutralize spreadsheet formula prefixes (=, +, -, @) at cell start."""
    if value.lstrip().startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _sanitize_opt(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return sanitize_spreadsheet_cell(cleaned)


@dataclass
class ParsedQualificationImport:
    """Validated and sanitized qualification import payload ready for persistence."""

    fmt: Literal["json", "csv"]
    code: str
    title: str
    sector: str
    nsqf_level: int | None
    is_illustrative: bool
    version: str
    packs: list[QualificationPackInput] = field(default_factory=list)
    nos_items: list[NOSInput] = field(default_factory=list)


def _parse_bool(
    raw: Any, *, row: int, field_name: str, default: bool
) -> tuple[bool, ImportRowError | None]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default, None
    if isinstance(raw, bool):
        return raw, None
    text = str(raw).strip().lower()
    if text in {"true", "1", "yes"}:
        return True, None
    if text in {"false", "0", "no"}:
        return False, None
    return default, ImportRowError(
        row=row,
        field=field_name,
        message=f"Invalid boolean value '{raw}' (expected true/false).",
    )


def _parse_opt_decimal(
    raw: Any, *, row: int, field_name: str
) -> tuple[Decimal | None, ImportRowError | None]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, None
    try:
        val = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return None, ImportRowError(row=row, field=field_name, message="Must be a valid number.")
    if not val.is_finite() or val < Decimal("0"):
        return None, ImportRowError(row=row, field=field_name, message="Must be >= 0.")
    return val.quantize(Decimal("0.01")), None


def _parse_opt_int(
    raw: Any, *, row: int, field_name: str
) -> tuple[int | None, ImportRowError | None]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None, ImportRowError(row=row, field=field_name, message="Must be an integer.")
    return val, None


def validate_criterion_rules(
    *,
    criterion_code: str,
    description: str,
    scoring_type: str,
    max_score: Decimal | None,
    required_level: Decimal | None,
    mandatory: bool,
    safety_critical: bool,
    allowed_outcomes: list[str] | None,
    sort_order: int,
    rubric: RubricInput | None,
    row: int,
) -> tuple[CriterionInput | None, list[ImportRowError]]:
    errors: list[ImportRowError] = []
    if not criterion_code.strip():
        errors.append(
            ImportRowError(row=row, field="criterion_code", message="criterion_code is required.")
        )
    if not description.strip():
        errors.append(
            ImportRowError(
                row=row, field="criterion_description", message="description is required."
            )
        )
    if scoring_type not in _ALLOWED_SCORING_TYPES:
        errors.append(
            ImportRowError(
                row=row,
                field="scoring_type",
                message="scoring_type must be NUMERIC, CATEGORICAL, or PASS_FAIL.",
            )
        )
    if scoring_type == "NUMERIC":
        if max_score is None or max_score <= 0:
            errors.append(
                ImportRowError(
                    row=row,
                    field="max_score",
                    message="NUMERIC criteria require max_score > 0.",
                )
            )
        if required_level is not None and max_score is not None and required_level > max_score:
            errors.append(
                ImportRowError(
                    row=row,
                    field="required_level",
                    message="required_level cannot exceed max_score.",
                )
            )
    cleaned_outcomes: list[str] | None = None
    if scoring_type == "CATEGORICAL":
        cleaned_outcomes = [
            sanitize_spreadsheet_cell(o.strip())
            for o in (allowed_outcomes or [])
            if o.strip()
        ]
        if len(cleaned_outcomes) < 2:
            errors.append(
                ImportRowError(
                    row=row,
                    field="allowed_outcomes",
                    message="CATEGORICAL criteria require at least 2 allowed_outcomes.",
                )
            )
    elif allowed_outcomes:
        cleaned_outcomes = [
            sanitize_spreadsheet_cell(o.strip()) for o in allowed_outcomes if o.strip()
        ]

    if errors:
        return None, errors

    return (
        CriterionInput(
            criterion_code=sanitize_spreadsheet_cell(criterion_code.strip()),
            description=sanitize_spreadsheet_cell(description.strip()),
            max_score=max_score,
            required_level=required_level,
            mandatory=mandatory,
            safety_critical=safety_critical,
            scoring_type=cast(ScoringType, scoring_type),
            allowed_outcomes=cleaned_outcomes,
            sort_order=sort_order,
            rubric=rubric,
        ),
        [],
    )


def _decode_utf8(raw_bytes: bytes) -> str:
    if len(raw_bytes) > MAX_IMPORT_FILE_BYTES:
        raise PayloadTooLargeError(
            f"Import file exceeds maximum size of {MAX_IMPORT_FILE_BYTES // (1024 * 1024)} MB."
        )
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadRequestError(
            "Import file must be valid UTF-8 encoded text (with or without BOM)."
        ) from exc


def parse_qualification_import(
    *,
    filename: str | None,
    content: bytes,
) -> tuple[ParsedQualificationImport | None, list[ImportRowError]]:
    """Decode, size/row-limit check, validate, and sanitize CSV or JSON qualification files."""
    text = _decode_utf8(content)
    lower_name = (filename or "").strip().lower()
    if lower_name.endswith(".json") or (not lower_name and text.lstrip().startswith("{")):
        return _parse_json_import(text)
    if lower_name.endswith(".csv"):
        return _parse_csv_import(text)
    raise BadRequestError("Unsupported import file format. Allowed: .json or .csv.")


def _parse_rubric_dict(raw: Any, *, row: int) -> tuple[RubricInput | None, list[ImportRowError]]:
    if raw is None:
        return None, []
    if not isinstance(raw, dict):
        return None, [ImportRowError(row=row, field="rubric", message="rubric must be an object.")]
    title = str(raw.get("title") or "").strip()
    if not title:
        return None, [
            ImportRowError(row=row, field="rubric.title", message="rubric title is required.")
        ]
    levels_raw = raw.get("levels") or []
    if not isinstance(levels_raw, list):
        return None, [
            ImportRowError(row=row, field="rubric.levels", message="rubric levels must be a list.")
        ]
    levels: list[RubricLevelInput] = []
    errors: list[ImportRowError] = []
    for idx, lvl in enumerate(levels_raw):
        if not isinstance(lvl, dict):
            errors.append(
                ImportRowError(
                    row=row, field=f"rubric.levels[{idx}]", message="rubric level must be object."
                )
            )
            continue
        label = str(lvl.get("label") or "").strip()
        desc = str(lvl.get("description") or "").strip()
        if not label or not desc:
            errors.append(
                ImportRowError(
                    row=row,
                    field=f"rubric.levels[{idx}]",
                    message="rubric level requires non-empty label and description.",
                )
            )
            continue
        score_val, score_err = _parse_opt_decimal(
            lvl.get("score_value"), row=row, field_name=f"rubric.levels[{idx}].score_value"
        )
        if score_err:
            errors.append(score_err)
            continue
        levels.append(
            RubricLevelInput(
                label=sanitize_spreadsheet_cell(label),
                score_value=score_val,
                outcome_value=_sanitize_opt(
                    str(lvl["outcome_value"]) if lvl.get("outcome_value") is not None else None
                ),
                description=sanitize_spreadsheet_cell(desc),
                sort_order=int(lvl.get("sort_order", idx)),
            )
        )
    if errors:
        return None, errors
    return (
        RubricInput(
            title=sanitize_spreadsheet_cell(title),
            notes=_sanitize_opt(str(raw["notes"]) if raw.get("notes") is not None else None),
            levels=levels,
        ),
        [],
    )


def _parse_json_import(text: str) -> tuple[ParsedQualificationImport | None, list[ImportRowError]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadRequestError(f"Malformed JSON import file: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise BadRequestError("JSON import root must be an object.")

    errors: list[ImportRowError] = []
    code = str(data.get("code") or "").strip()
    title = str(data.get("title") or "").strip()
    sector = str(data.get("sector") or "").strip()
    version = str(data.get("version") or "").strip()
    if not code:
        errors.append(
            ImportRowError(row=1, field="code", message="Qualification code is required.")
        )
    if not title:
        errors.append(
            ImportRowError(row=1, field="title", message="Qualification title is required.")
        )
    if not sector:
        errors.append(ImportRowError(row=1, field="sector", message="Sector is required."))
    if not version:
        errors.append(ImportRowError(row=1, field="version", message="Version is required."))

    nsqf_level, nsqf_err = _parse_opt_int(data.get("nsqf_level"), row=1, field_name="nsqf_level")
    if nsqf_err:
        errors.append(nsqf_err)
    is_illustrative, ill_err = _parse_bool(
        data.get("is_illustrative"), row=1, field_name="is_illustrative", default=False
    )
    if ill_err:
        errors.append(ill_err)

    packs: list[QualificationPackInput] = []
    seen_qps: set[str] = set()
    raw_packs = data.get("packs") or []
    if not isinstance(raw_packs, list):
        errors.append(ImportRowError(row=1, field="packs", message="packs must be an array."))
        raw_packs = []
    for idx, p in enumerate(raw_packs, start=1):
        if not isinstance(p, dict):
            errors.append(
                ImportRowError(row=idx, field="packs", message="Each pack must be an object.")
            )
            continue
        qp_code = str(p.get("qp_code") or "").strip()
        qp_title = str(p.get("title") or "").strip()
        if not qp_code or not qp_title:
            errors.append(
                ImportRowError(row=idx, field="packs", message="Pack requires qp_code and title.")
            )
            continue
        if qp_code in seen_qps:
            errors.append(
                ImportRowError(row=idx, field="qp_code", message=f"Duplicate qp_code '{qp_code}'.")
            )
            continue
        seen_qps.add(qp_code)
        packs.append(
            QualificationPackInput(
                qp_code=sanitize_spreadsheet_cell(qp_code),
                title=sanitize_spreadsheet_cell(qp_title),
                description=_sanitize_opt(str(p["description"]) if p.get("description") else None),
            )
        )

    raw_nos = data.get("nos")
    if not isinstance(raw_nos, list) or len(raw_nos) == 0:
        errors.append(
            ImportRowError(row=1, field="nos", message="At least one NOS entry is required.")
        )
        return None, errors

    nos_items: list[NOSInput] = []
    seen_nos: set[str] = set()
    total_rows = 0
    for nos_idx, n in enumerate(raw_nos, start=1):
        if not isinstance(n, dict):
            errors.append(
                ImportRowError(row=nos_idx, field="nos", message="NOS entry must be an object.")
            )
            continue
        nos_code = str(n.get("nos_code") or "").strip()
        nos_title = str(n.get("title") or "").strip()
        qp_ref = _sanitize_opt(str(n["qp_code"]) if n.get("qp_code") else None)
        if not nos_code or not nos_title:
            errors.append(
                ImportRowError(row=nos_idx, field="nos", message="NOS requires nos_code and title.")
            )
            continue
        if nos_code in seen_nos:
            errors.append(
                ImportRowError(
                    row=nos_idx,
                    field="nos_code",
                    message=f"Duplicate nos_code '{nos_code}'.",
                )
            )
            continue
        seen_nos.add(nos_code)
        if qp_ref is not None and seen_qps and qp_ref not in {p.qp_code for p in packs}:
            errors.append(
                ImportRowError(
                    row=nos_idx, field="qp_code", message=f"Unknown qp_code reference '{qp_ref}'."
                )
            )
        raw_criteria = n.get("criteria")
        if not isinstance(raw_criteria, list) or len(raw_criteria) == 0:
            errors.append(
                ImportRowError(
                    row=nos_idx,
                    field="criteria",
                    message=f"NOS '{nos_code}' must contain at least one criterion.",
                )
            )
            continue

        criteria: list[CriterionInput] = []
        seen_criteria: set[str] = set()
        for c_idx, c in enumerate(raw_criteria, start=1):
            total_rows += 1
            if total_rows > MAX_IMPORT_ROWS:
                raise BadRequestError(
                    f"Import exceeds maximum row limit of {MAX_IMPORT_ROWS} criteria."
                )
            row_num = total_rows
            if not isinstance(c, dict):
                errors.append(
                    ImportRowError(
                        row=row_num, field="criteria", message="Criterion must be an object."
                    )
                )
                continue
            c_code = str(c.get("criterion_code") or "").strip()
            if c_code in seen_criteria:
                errors.append(
                    ImportRowError(
                        row=row_num,
                        field="criterion_code",
                        message=f"Duplicate criterion_code '{c_code}' in NOS '{nos_code}'.",
                    )
                )
                continue
            seen_criteria.add(c_code)

            max_score, max_err = _parse_opt_decimal(
                c.get("max_score"), row=row_num, field_name="max_score"
            )
            req_level, req_err = _parse_opt_decimal(
                c.get("required_level"), row=row_num, field_name="required_level"
            )
            mandatory, m_err = _parse_bool(
                c.get("mandatory"), row=row_num, field_name="mandatory", default=True
            )
            safety_critical, sc_err = _parse_bool(
                c.get("safety_critical"), row=row_num, field_name="safety_critical", default=False
            )
            for item_err in (max_err, req_err, m_err, sc_err):
                if item_err:
                    errors.append(item_err)

            rubric, rubric_errs = _parse_rubric_dict(c.get("rubric"), row=row_num)
            errors.extend(rubric_errs)

            raw_outcomes = c.get("allowed_outcomes")
            outcomes_list: list[str] | None = None
            if raw_outcomes is not None:
                if isinstance(raw_outcomes, list):
                    outcomes_list = [str(o) for o in raw_outcomes]
                else:
                    errors.append(
                        ImportRowError(
                            row=row_num,
                            field="allowed_outcomes",
                            message="allowed_outcomes must be an array of strings.",
                        )
                    )

            crit, crit_errs = validate_criterion_rules(
                criterion_code=c_code,
                description=str(c.get("description") or ""),
                scoring_type=str(c.get("scoring_type") or "").strip().upper(),
                max_score=max_score,
                required_level=req_level,
                mandatory=mandatory,
                safety_critical=safety_critical,
                allowed_outcomes=outcomes_list,
                sort_order=int(c.get("sort_order", c_idx)),
                rubric=rubric,
                row=row_num,
            )
            errors.extend(crit_errs)
            if crit is not None:
                criteria.append(crit)

        if criteria:
            nos_items.append(
                NOSInput(
                    nos_code=sanitize_spreadsheet_cell(nos_code),
                    qp_code=qp_ref,
                    title=sanitize_spreadsheet_cell(nos_title),
                    description=_sanitize_opt(
                        str(n["description"]) if n.get("description") is not None else None
                    ),
                    sort_order=int(n.get("sort_order", nos_idx)),
                    criteria=criteria,
                )
            )

    if errors:
        return None, errors

    return (
        ParsedQualificationImport(
            fmt="json",
            code=sanitize_spreadsheet_cell(code),
            title=sanitize_spreadsheet_cell(title),
            sector=sanitize_spreadsheet_cell(sector),
            nsqf_level=nsqf_level,
            is_illustrative=is_illustrative,
            version=sanitize_spreadsheet_cell(version),
            packs=packs,
            nos_items=nos_items,
        ),
        [],
    )


def _parse_csv_import(text: str) -> tuple[ParsedQualificationImport | None, list[ImportRowError]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise BadRequestError("CSV import file is empty or missing headers.")

    normalized_headers = {h.strip() for h in reader.fieldnames if h}
    missing_cols = sorted(_REQUIRED_CSV_COLUMNS - normalized_headers)
    if missing_cols:
        raise BadRequestError(f"Missing required CSV columns: {', '.join(missing_cols)}")

    rows = list(reader)
    if not rows:
        return None, [ImportRowError(row=1, field="file", message="CSV contains no data rows.")]
    if len(rows) > MAX_IMPORT_ROWS:
        raise BadRequestError(f"CSV exceeds maximum row limit of {MAX_IMPORT_ROWS} rows.")

    errors: list[ImportRowError] = []
    first = rows[0]
    code = (first.get("qualification_code") or "").strip()
    title = (first.get("qualification_title") or "").strip()
    sector = (first.get("sector") or "").strip()
    version = (first.get("version") or "").strip()
    nsqf_level, nsqf_err = _parse_opt_int(first.get("nsqf_level"), row=2, field_name="nsqf_level")
    if nsqf_err:
        errors.append(nsqf_err)
    is_illustrative, ill_err = _parse_bool(
        first.get("is_illustrative"), row=2, field_name="is_illustrative", default=False
    )
    if ill_err:
        errors.append(ill_err)

    packs_by_code: dict[str, QualificationPackInput] = {}
    nos_order: list[str] = []
    nos_meta: dict[str, tuple[str, str | None, str | None, int]] = {}
    nos_criteria: dict[str, list[CriterionInput]] = {}
    seen_criteria_per_nos: dict[str, set[str]] = {}

    for idx, raw_row in enumerate(rows, start=2):
        r_code = (raw_row.get("qualification_code") or "").strip()
        r_ver = (raw_row.get("version") or "").strip()
        if not r_code or not (raw_row.get("qualification_title") or "").strip():
            errors.append(
                ImportRowError(
                    row=idx,
                    field="qualification_code",
                    message="qualification_code and qualification_title are required.",
                )
            )
            continue
        if r_code != code or r_ver != version:
            errors.append(
                ImportRowError(
                    row=idx,
                    field="qualification_code",
                    message=(
                        "All rows in one CSV import must share the same "
                        "qualification_code and version."
                    ),
                )
            )
            continue

        qp_code = _sanitize_opt(raw_row.get("qp_code"))
        qp_title = _sanitize_opt(raw_row.get("qp_title"))
        if qp_code and qp_code not in packs_by_code:
            packs_by_code[qp_code] = QualificationPackInput(
                qp_code=qp_code,
                title=qp_title or qp_code,
                description=None,
            )

        nos_code = (raw_row.get("nos_code") or "").strip()
        nos_title = (raw_row.get("nos_title") or "").strip()
        if not nos_code or not nos_title:
            errors.append(
                ImportRowError(
                    row=idx, field="nos_code", message="nos_code and nos_title are required."
                )
            )
            continue
        sanitized_nos_code = sanitize_spreadsheet_cell(nos_code)
        if sanitized_nos_code not in nos_meta:
            nos_order.append(sanitized_nos_code)
            nos_meta[sanitized_nos_code] = (
                sanitize_spreadsheet_cell(nos_title),
                _sanitize_opt(raw_row.get("nos_description")),
                qp_code,
                len(nos_order),
            )
            nos_criteria[sanitized_nos_code] = []
            seen_criteria_per_nos[sanitized_nos_code] = set()

        c_code = (raw_row.get("criterion_code") or "").strip()
        if c_code in seen_criteria_per_nos[sanitized_nos_code]:
            errors.append(
                ImportRowError(
                    row=idx,
                    field="criterion_code",
                    message=f"Duplicate criterion_code '{c_code}' under NOS '{nos_code}'.",
                )
            )
            continue
        seen_criteria_per_nos[sanitized_nos_code].add(c_code)

        max_score, max_err = _parse_opt_decimal(
            raw_row.get("max_score"), row=idx, field_name="max_score"
        )
        req_level, req_err = _parse_opt_decimal(
            raw_row.get("required_level"), row=idx, field_name="required_level"
        )
        mandatory, m_err = _parse_bool(
            raw_row.get("mandatory"), row=idx, field_name="mandatory", default=True
        )
        safety_critical, sc_err = _parse_bool(
            raw_row.get("safety_critical"), row=idx, field_name="safety_critical", default=False
        )
        for item_err in (max_err, req_err, m_err, sc_err):
            if item_err:
                errors.append(item_err)

        raw_outcomes = (raw_row.get("allowed_outcomes") or "").strip()
        outcomes_list: list[str] | None = None
        if raw_outcomes:
            if raw_outcomes.startswith("["):
                try:
                    parsed_out = json.loads(raw_outcomes)
                    outcomes_list = [str(o) for o in parsed_out]
                except Exception:
                    errors.append(
                        ImportRowError(
                            row=idx,
                            field="allowed_outcomes",
                            message="Invalid JSON array in allowed_outcomes.",
                        )
                    )
            else:
                outcomes_list = [part.strip() for part in raw_outcomes.split("|") if part.strip()]

        rubric: RubricInput | None = None
        rubric_title = (raw_row.get("rubric_title") or "").strip()
        rubric_levels_raw = (raw_row.get("rubric_levels_json") or "").strip()
        if rubric_title or rubric_levels_raw:
            parsed_levels: Any = []
            if rubric_levels_raw:
                try:
                    parsed_levels = json.loads(rubric_levels_raw)
                except json.JSONDecodeError:
                    errors.append(
                        ImportRowError(
                            row=idx,
                            field="rubric_levels_json",
                            message="rubric_levels_json must be valid JSON.",
                        )
                    )
                    parsed_levels = None
            if parsed_levels is not None:
                rubric, r_errs = _parse_rubric_dict(
                    {"title": rubric_title or f"{c_code} Rubric", "levels": parsed_levels},
                    row=idx,
                )
                errors.extend(r_errs)

        crit, crit_errs = validate_criterion_rules(
            criterion_code=c_code,
            description=(raw_row.get("criterion_description") or ""),
            scoring_type=(raw_row.get("scoring_type") or "").strip().upper(),
            max_score=max_score,
            required_level=req_level,
            mandatory=mandatory,
            safety_critical=safety_critical,
            allowed_outcomes=outcomes_list,
            sort_order=len(nos_criteria[sanitized_nos_code]) + 1,
            rubric=rubric,
            row=idx,
        )
        errors.extend(crit_errs)
        if crit is not None:
            nos_criteria[sanitized_nos_code].append(crit)

    if not code:
        errors.append(
            ImportRowError(row=2, field="qualification_code", message="code is required.")
        )
    if not title:
        errors.append(
            ImportRowError(row=2, field="qualification_title", message="title is required.")
        )
    if not sector:
        errors.append(ImportRowError(row=2, field="sector", message="sector is required."))
    if not version:
        errors.append(ImportRowError(row=2, field="version", message="version is required."))

    if errors:
        return None, errors

    nos_items = [
        NOSInput(
            nos_code=n_code,
            title=nos_meta[n_code][0],
            description=nos_meta[n_code][1],
            qp_code=nos_meta[n_code][2],
            sort_order=nos_meta[n_code][3],
            criteria=nos_criteria[n_code],
        )
        for n_code in nos_order
    ]

    return (
        ParsedQualificationImport(
            fmt="csv",
            code=sanitize_spreadsheet_cell(code),
            title=sanitize_spreadsheet_cell(title),
            sector=sanitize_spreadsheet_cell(sector),
            nsqf_level=nsqf_level,
            is_illustrative=is_illustrative,
            version=sanitize_spreadsheet_cell(version),
            packs=list(packs_by_code.values()),
            nos_items=nos_items,
        ),
        [],
    )
