"""
Versioned trade pack validation and atomic import service (P26 X-20).

Design invariants:
- Reuses ``_parse_json_import`` / ``sanitize_spreadsheet_cell`` from
  ``qualifications/importer.py`` and ``_populate_version_tree`` from
  ``qualifications/service.py`` (no duplicated rubric/criterion rules).
- Canonical ``content_sha256`` is computed from recursively whitespace-normalised
  strings and sorted JSON object keys (UTF-8, compact separators).
- Pack import leaves the qualification version in ``DRAFT`` with
  ``embedding_status='PENDING'``. Activation stays an explicit separate admin
  action blocked until embeddings are ``DONE`` (and blocked in production when
  ``is_illustrative=True``).
- Training providers, modules, and competency mappings use stable codes inside
  the same atomic database transaction.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.skill_extraction.registry import normalize_trade
from app.core.config import settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.audit.service import AuditService
from app.modules.qualifications.importer import (
    ParsedQualificationImport,
    _decode_utf8,
    _parse_bool,
    _parse_json_import,
    sanitize_spreadsheet_cell,
)
from app.modules.qualifications.models import Qualification, QualificationVersion
from app.modules.qualifications.pack_models import SkillTaxonomy, TradePack
from app.modules.qualifications.pack_schemas import (
    SkillTaxonomyRead,
    TradePackImportResponse,
    TradePackRead,
)
from app.modules.qualifications.repository import QualificationRepository
from app.modules.qualifications.schemas import (
    EmbeddingStatus,
    ImportRowError,
    VersionStatus,
)
from app.modules.qualifications.service import (
    EmbeddingTaskDispatcher,
    _populate_version_tree,
    default_embedding_dispatcher,
)
from app.modules.training.models import (
    CompetencyTrainingMap,
    TrainingModule,
    TrainingProvider,
)
from app.modules.workers.service import RequestContext

_WHITESPACE_RE = re.compile(r"\s+")
_ALLOWED_TRAINING_MODES = {"CLASSROOM", "ONLINE", "BLENDED", "ON_THE_JOB"}


def _canonicalize_value(val: Any) -> Any:
    if isinstance(val, str):
        return _WHITESPACE_RE.sub(" ", val.strip())
    if isinstance(val, list):
        return [_canonicalize_value(item) for item in val]
    if isinstance(val, dict):
        return {str(k): _canonicalize_value(val[k]) for k in sorted(val.keys())}
    return val


def compute_pack_canonical_sha256(payload: dict[str, Any]) -> str:
    """
    Compute SHA-256 over a canonical trade-pack dictionary:
    recursively strip and collapse string whitespace and serialize with sorted keys.
    """
    canonical = _canonicalize_value(payload)
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ParsedTrainingProvider:
    name: str
    location: str
    region: str
    contact_email: str | None
    website: str | None
    active: bool
    is_illustrative: bool


@dataclass(frozen=True)
class ParsedTrainingModule:
    code: str
    title: str
    description: str
    duration_hours: Decimal
    mode: str
    languages: list[str]
    provider_name: str
    location: str
    prerequisites_text: str | None
    prerequisite_module_codes: list[str]
    seats_available: int | None
    next_start_date: date | None
    availability_note: str | None
    resource_url: str | None
    active: bool
    is_illustrative: bool


@dataclass(frozen=True)
class ParsedTrainingMapping:
    nos_code: str
    criterion_code: str | None
    module_code: str
    relevance_weight: int
    note: str | None
    active: bool


@dataclass(frozen=True)
class ParsedTradePack:
    trade: str
    title: str
    content_sha256: str
    qualification: ParsedQualificationImport
    taxonomy_version: str
    taxonomy_metadata: dict[str, Any]
    taxonomy_skills: list[dict[str, Any]]
    providers: list[ParsedTrainingProvider]
    modules: list[ParsedTrainingModule]
    mappings: list[ParsedTrainingMapping]


def _sanitize_str_list(
    raw: Any, *, field: str, row: int, errors: list[ImportRowError]
) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(ImportRowError(row=row, field=field, message=f"{field} must be a list."))
        return []
    out: list[str] = []
    for item in raw:
        text = sanitize_spreadsheet_cell(str(item).strip())
        if text:
            out.append(text)
    return out


def parse_and_validate_trade_pack(
    *,
    filename: str | None,
    content: bytes,
) -> tuple[ParsedTradePack | None, list[ImportRowError]]:
    """Decode UTF-8 JSON pack, compute canonical hash, neutralise formulas, and validate rows."""
    lower_name = (filename or "").strip().lower()
    if lower_name and not lower_name.endswith(".json"):
        raise BadRequestError("Trade packs must be UTF-8 encoded .json files.")

    raw_text = _decode_utf8(content)
    try:
        raw_data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise BadRequestError(f"Malformed trade pack JSON: {exc.msg}") from exc
    if not isinstance(raw_data, dict):
        raise BadRequestError("Trade pack root must be a JSON object.")

    content_sha256 = compute_pack_canonical_sha256(raw_data)
    errors: list[ImportRowError] = []

    schema_ver = str(raw_data.get("pack_schema_version") or "1.0").strip()
    if schema_ver != "1.0":
        errors.append(
            ImportRowError(
                row=1,
                field="pack_schema_version",
                message="Unsupported pack_schema_version (expected '1.0').",
            )
        )

    raw_trade = raw_data.get("trade")
    if not isinstance(raw_trade, str) or not raw_trade.strip():
        errors.append(
            ImportRowError(row=1, field="trade", message="trade key is required.")
        )
        norm_trade = ""
    else:
        norm_key, _ = normalize_trade(raw_trade)
        norm_trade = sanitize_spreadsheet_cell(norm_key or raw_trade.strip().lower())

    # 1. Qualification tree (delegate strictly to importer._parse_json_import)
    raw_qual = raw_data.get("qualification")
    parsed_qual: ParsedQualificationImport | None = None
    if not isinstance(raw_qual, dict):
        errors.append(
            ImportRowError(
                row=1,
                field="qualification",
                message="qualification section must be an object.",
            )
        )
    else:
        parsed_qual, qual_errors = _parse_json_import(
            json.dumps(raw_qual, ensure_ascii=False)
        )
        for q_err in qual_errors:
            errors.append(
                ImportRowError(
                    row=q_err.row,
                    field=f"qualification.{q_err.field}",
                    message=q_err.message,
                )
            )

    # 2. Skill taxonomy section
    raw_tax = raw_data.get("skill_taxonomy")
    taxonomy_version = ""
    taxonomy_metadata: dict[str, Any] = {}
    taxonomy_skills: list[dict[str, Any]] = []
    if not isinstance(raw_tax, dict):
        errors.append(
            ImportRowError(
                row=1,
                field="skill_taxonomy",
                message="skill_taxonomy section must be an object.",
            )
        )
    else:
        raw_meta = raw_tax.get("metadata") or {}
        if not isinstance(raw_meta, dict):
            errors.append(
                ImportRowError(
                    row=1,
                    field="skill_taxonomy.metadata",
                    message="metadata must be an object.",
                )
            )
            raw_meta = {}
        taxonomy_version = sanitize_spreadsheet_cell(
            str(raw_meta.get("version") or (parsed_qual.version if parsed_qual else "")).strip()
        )
        if not taxonomy_version:
            errors.append(
                ImportRowError(
                    row=1,
                    field="skill_taxonomy.metadata.version",
                    message="Taxonomy metadata.version is required.",
                )
            )
        taxonomy_metadata = {
            sanitize_spreadsheet_cell(str(k)): sanitize_spreadsheet_cell(str(v))
            if isinstance(v, str)
            else v
            for k, v in raw_meta.items()
        }
        taxonomy_metadata.setdefault("trade", norm_trade)
        taxonomy_metadata["version"] = taxonomy_version

        raw_skills = raw_tax.get("skills")
        if not isinstance(raw_skills, list) or not raw_skills:
            errors.append(
                ImportRowError(
                    row=1,
                    field="skill_taxonomy.skills",
                    message="skill_taxonomy.skills must be a non-empty list.",
                )
            )
        else:
            seen_skills: set[str] = set()
            for s_idx, raw_s in enumerate(raw_skills, start=1):
                if not isinstance(raw_s, dict):
                    errors.append(
                        ImportRowError(
                            row=s_idx,
                            field="skill_taxonomy.skills",
                            message="Each taxonomy skill must be an object.",
                        )
                    )
                    continue
                s_name = sanitize_spreadsheet_cell(str(raw_s.get("name") or "").strip())
                if not s_name:
                    errors.append(
                        ImportRowError(
                            row=s_idx,
                            field="skill_taxonomy.skills.name",
                            message="Skill name is required.",
                        )
                    )
                    continue
                if s_name.lower() in seen_skills:
                    errors.append(
                        ImportRowError(
                            row=s_idx,
                            field="skill_taxonomy.skills.name",
                            message=f"Duplicate taxonomy skill '{s_name}'.",
                        )
                    )
                    continue
                seen_skills.add(s_name.lower())
                s_cat = sanitize_spreadsheet_cell(str(raw_s.get("category") or "").strip())
                syn_en = _sanitize_str_list(
                    raw_s.get("synonyms_en"),
                    field="skill_taxonomy.skills.synonyms_en",
                    row=s_idx,
                    errors=errors,
                )
                syn_ta = _sanitize_str_list(
                    raw_s.get("synonyms_ta"),
                    field="skill_taxonomy.skills.synonyms_ta",
                    row=s_idx,
                    errors=errors,
                )
                taxonomy_skills.append(
                    {
                        "name": s_name,
                        "category": s_cat,
                        "synonyms_en": syn_en,
                        "synonyms_ta": syn_ta,
                    }
                )

    # 3. Optional training section
    providers: list[ParsedTrainingProvider] = []
    modules: list[ParsedTrainingModule] = []
    mappings: list[ParsedTrainingMapping] = []
    raw_training = raw_data.get("training")
    pack_illustrative = parsed_qual.is_illustrative if parsed_qual else False

    if raw_training is not None:
        if not isinstance(raw_training, dict):
            errors.append(
                ImportRowError(
                    row=1,
                    field="training",
                    message="training must be an object when present.",
                )
            )
        else:
            raw_providers = raw_training.get("providers") or []
            if not isinstance(raw_providers, list):
                errors.append(
                    ImportRowError(
                        row=1,
                        field="training.providers",
                        message="training.providers must be a list.",
                    )
                )
                raw_providers = []
            prov_names: set[str] = set()
            for p_idx, rp in enumerate(raw_providers, start=1):
                if not isinstance(rp, dict):
                    errors.append(
                        ImportRowError(
                            row=p_idx,
                            field="training.providers",
                            message="Each provider must be an object.",
                        )
                    )
                    continue
                p_name = sanitize_spreadsheet_cell(str(rp.get("name") or "").strip())
                p_loc = sanitize_spreadsheet_cell(str(rp.get("location") or "").strip())
                p_reg = sanitize_spreadsheet_cell(str(rp.get("region") or "").strip())
                if not p_name or not p_loc or not p_reg:
                    errors.append(
                        ImportRowError(
                            row=p_idx,
                            field="training.providers",
                            message="Provider requires name, location, and region.",
                        )
                    )
                    continue
                p_active, p_act_err = _parse_bool(
                    rp.get("active"),
                    row=p_idx,
                    field_name="training.providers.active",
                    default=True,
                )
                if p_act_err:
                    errors.append(p_act_err)
                p_ill, p_ill_err = _parse_bool(
                    rp.get("is_illustrative"),
                    row=p_idx,
                    field_name="training.providers.is_illustrative",
                    default=pack_illustrative,
                )
                if p_ill_err:
                    errors.append(p_ill_err)
                prov_names.add(p_name)
                providers.append(
                    ParsedTrainingProvider(
                        name=p_name,
                        location=p_loc,
                        region=p_reg,
                        contact_email=sanitize_spreadsheet_cell(str(rp["contact_email"]).strip())
                        if rp.get("contact_email")
                        else None,
                        website=sanitize_spreadsheet_cell(str(rp["website"]).strip())
                        if rp.get("website")
                        else None,
                        active=p_active,
                        is_illustrative=p_ill or pack_illustrative,
                    )
                )

            raw_modules = raw_training.get("modules") or []
            if not isinstance(raw_modules, list):
                errors.append(
                    ImportRowError(
                        row=1,
                        field="training.modules",
                        message="training.modules must be a list.",
                    )
                )
                raw_modules = []
            mod_codes: set[str] = set()
            for m_idx, rm in enumerate(raw_modules, start=1):
                if not isinstance(rm, dict):
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules",
                            message="Each module must be an object.",
                        )
                    )
                    continue
                m_code = sanitize_spreadsheet_cell(str(rm.get("code") or "").strip())
                m_title = sanitize_spreadsheet_cell(str(rm.get("title") or "").strip())
                m_desc = sanitize_spreadsheet_cell(str(rm.get("description") or "").strip())
                m_mode = str(rm.get("mode") or "").strip().upper()
                m_prov = sanitize_spreadsheet_cell(str(rm.get("provider_name") or "").strip())
                m_loc = sanitize_spreadsheet_cell(str(rm.get("location") or "").strip())
                if not m_code or not m_title or not m_desc or not m_prov or not m_loc:
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules",
                            message=(
                                "Module requires code, title, description, provider_name, "
                                "and location."
                            ),
                        )
                    )
                    continue
                if m_code in mod_codes:
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules.code",
                            message=f"Duplicate module code '{m_code}'.",
                        )
                    )
                    continue
                if m_mode not in _ALLOWED_TRAINING_MODES:
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules.mode",
                            message="mode must be CLASSROOM, ONLINE, BLENDED, or ON_THE_JOB.",
                        )
                    )
                    continue
                try:
                    dur_val = Decimal(str(rm.get("duration_hours")))
                    if not dur_val.is_finite() or dur_val <= 0:
                        raise ValueError("non-positive")
                    dur_val = dur_val.quantize(Decimal("0.01"))
                except (InvalidOperation, TypeError, ValueError):
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules.duration_hours",
                            message="duration_hours must be > 0.",
                        )
                    )
                    continue
                langs = _sanitize_str_list(
                    rm.get("languages") or ["en"],
                    field="training.modules.languages",
                    row=m_idx,
                    errors=errors,
                )
                if not langs:
                    errors.append(
                        ImportRowError(
                            row=m_idx,
                            field="training.modules.languages",
                            message="At least one language is required.",
                        )
                    )
                prereq_codes = _sanitize_str_list(
                    rm.get("prerequisite_module_codes"),
                    field="training.modules.prerequisite_module_codes",
                    row=m_idx,
                    errors=errors,
                )
                m_active, _ = _parse_bool(
                    rm.get("active"), row=m_idx, field_name="training.modules.active", default=True
                )
                m_ill, _ = _parse_bool(
                    rm.get("is_illustrative"),
                    row=m_idx,
                    field_name="training.modules.is_illustrative",
                    default=pack_illustrative,
                )
                mod_codes.add(m_code)
                modules.append(
                    ParsedTrainingModule(
                        code=m_code,
                        title=m_title,
                        description=m_desc,
                        duration_hours=dur_val,
                        mode=m_mode,
                        languages=langs,
                        provider_name=m_prov,
                        location=m_loc,
                        prerequisites_text=sanitize_spreadsheet_cell(
                            str(rm["prerequisites_text"]).strip()
                        )
                        if rm.get("prerequisites_text")
                        else None,
                        prerequisite_module_codes=prereq_codes,
                        seats_available=(
                            int(rm["seats_available"])
                            if rm.get("seats_available") is not None
                            else None
                        ),
                        next_start_date=None,
                        availability_note=sanitize_spreadsheet_cell(
                            str(rm["availability_note"]).strip()
                        )
                        if rm.get("availability_note")
                        else None,
                        resource_url=sanitize_spreadsheet_cell(
                            str(rm["resource_url"]).strip()
                        )
                        if rm.get("resource_url")
                        else None,
                        active=m_active,
                        is_illustrative=m_ill or pack_illustrative,
                    )
                )

            # Build criterion index from parsed qualification to validate mappings
            qual_nos_index: dict[str, set[str]] = {}
            if parsed_qual is not None:
                for n in parsed_qual.nos_items:
                    qual_nos_index[n.nos_code] = {c.criterion_code for c in n.criteria}

            raw_mappings = raw_training.get("mappings") or []
            if not isinstance(raw_mappings, list):
                errors.append(
                    ImportRowError(
                        row=1,
                        field="training.mappings",
                        message="training.mappings must be a list.",
                    )
                )
                raw_mappings = []
            seen_map_keys: set[tuple[str, str, str | None]] = set()
            for mp_idx, rmp in enumerate(raw_mappings, start=1):
                if not isinstance(rmp, dict):
                    errors.append(
                        ImportRowError(
                            row=mp_idx,
                            field="training.mappings",
                            message="Each mapping must be an object.",
                        )
                    )
                    continue
                mp_nos = sanitize_spreadsheet_cell(str(rmp.get("nos_code") or "").strip())
                mp_crit = (
                    sanitize_spreadsheet_cell(str(rmp["criterion_code"]).strip())
                    if rmp.get("criterion_code")
                    else None
                )
                mp_mod = sanitize_spreadsheet_cell(str(rmp.get("module_code") or "").strip())
                if not mp_nos or not mp_mod:
                    errors.append(
                        ImportRowError(
                            row=mp_idx,
                            field="training.mappings",
                            message="Mapping requires nos_code and module_code.",
                        )
                    )
                    continue
                if parsed_qual is not None:
                    crit_set = qual_nos_index.get(mp_nos)
                    if crit_set is None:
                        errors.append(
                            ImportRowError(
                                row=mp_idx,
                                field="training.mappings.nos_code",
                                message=f"nos_code '{mp_nos}' is not defined in qualification.",
                            )
                        )
                    elif mp_crit is not None and mp_crit not in crit_set:
                        errors.append(
                            ImportRowError(
                                row=mp_idx,
                                field="training.mappings.criterion_code",
                                message=(
                                    f"criterion_code '{mp_crit}' does not exist under "
                                    f"'{mp_nos}'."
                                ),
                            )
                        )
                try:
                    weight = int(rmp.get("relevance_weight", 3))
                    if not (1 <= weight <= 5):
                        raise ValueError("weight out of range")
                except (TypeError, ValueError):
                    errors.append(
                        ImportRowError(
                            row=mp_idx,
                            field="training.mappings.relevance_weight",
                            message="relevance_weight must be an integer between 1 and 5.",
                        )
                    )
                    continue
                mkey = (mp_mod, mp_nos, mp_crit)
                if mkey in seen_map_keys:
                    errors.append(
                        ImportRowError(
                            row=mp_idx,
                            field="training.mappings",
                            message=f"Duplicate mapping for ({mp_mod}, {mp_nos}, {mp_crit}).",
                        )
                    )
                    continue
                seen_map_keys.add(mkey)
                mp_active, _ = _parse_bool(
                    rmp.get("active"),
                    row=mp_idx,
                    field_name="training.mappings.active",
                    default=True,
                )
                mappings.append(
                    ParsedTrainingMapping(
                        nos_code=mp_nos,
                        criterion_code=mp_crit,
                        module_code=mp_mod,
                        relevance_weight=weight,
                        note=sanitize_spreadsheet_cell(str(rmp["note"]).strip())
                        if rmp.get("note")
                        else None,
                        active=mp_active,
                    )
                )

    if errors or parsed_qual is None:
        return None, errors

    return (
        ParsedTradePack(
            trade=norm_trade,
            title=parsed_qual.title,
            content_sha256=content_sha256,
            qualification=parsed_qual,
            taxonomy_version=taxonomy_version,
            taxonomy_metadata=taxonomy_metadata,
            taxonomy_skills=taxonomy_skills,
            providers=providers,
            modules=modules,
            mappings=mappings,
        ),
        [],
    )


class TradePackService:
    """Dry-run validation and atomic single-transaction import for trade packs (X-20)."""

    def __init__(
        self,
        db: Session,
        *,
        embedding_dispatcher: EmbeddingTaskDispatcher = default_embedding_dispatcher,
    ) -> None:
        self.db = db
        self.qual_repo = QualificationRepository(db)
        self.audit = AuditService(db)
        self.embedding_dispatcher = embedding_dispatcher

    def import_pack(
        self,
        ctx: RequestContext,
        *,
        filename: str | None,
        content: bytes,
        dry_run: bool = False,
    ) -> TradePackImportResponse:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only administrators can import trade packs.")

        parsed, errors = parse_and_validate_trade_pack(filename=filename, content=content)
        if errors or parsed is None:
            if dry_run:
                return TradePackImportResponse(
                    dry_run=True,
                    valid=False,
                    errors=errors,
                )
            raise AppError(
                status_code=422,
                code="TRADE_PACK_VALIDATION_ERROR",
                message="Trade pack validation failed.",
                details={"errors": [e.model_dump() for e in errors]},
            )

        qual_parsed = parsed.qualification
        summary: dict[str, Any] = {
            "packs": len(qual_parsed.packs),
            "nos": len(qual_parsed.nos_items),
            "criteria": sum(len(n.criteria) for n in qual_parsed.nos_items),
            "skills": len(parsed.taxonomy_skills),
            "providers": len(parsed.providers),
            "modules": len(parsed.modules),
            "mappings": len(parsed.mappings),
        }

        existing_pack = self.db.scalar(
            select(TradePack).where(
                TradePack.code == qual_parsed.code,
                TradePack.version == qual_parsed.version,
            )
        )
        if existing_pack is not None:
            if existing_pack.content_sha256 == parsed.content_sha256:
                linked_ver = (
                    self.db.get(QualificationVersion, existing_pack.qualification_version_id)
                    if existing_pack.qualification_version_id is not None
                    else None
                )
                return TradePackImportResponse(
                    dry_run=dry_run,
                    valid=True,
                    idempotent_replay=True,
                    code=existing_pack.code,
                    version=existing_pack.version,
                    trade=existing_pack.trade,
                    content_sha256=existing_pack.content_sha256,
                    trade_pack_id=existing_pack.id,
                    qualification_id=linked_ver.qualification_id if linked_ver else None,
                    qualification_version_id=existing_pack.qualification_version_id,
                    version_status=cast(VersionStatus, linked_ver.status)
                    if linked_ver
                    else None,
                    embedding_status=cast(EmbeddingStatus, linked_ver.embedding_status)
                    if linked_ver
                    else None,
                    taxonomy_id=existing_pack.taxonomy_id,
                    taxonomy_version=existing_pack.taxonomy_version,
                    summary=dict(existing_pack.summary_json or summary),
                    errors=[],
                )
            msg = (
                f"Trade pack '{qual_parsed.code}' version '{qual_parsed.version}' already exists "
                "with different contents."
            )
            if dry_run:
                return TradePackImportResponse(
                    dry_run=True,
                    valid=False,
                    code=qual_parsed.code,
                    version=qual_parsed.version,
                    trade=parsed.trade,
                    content_sha256=parsed.content_sha256,
                    summary=summary,
                    errors=[ImportRowError(row=1, field="version", message=msg)],
                )
            raise ConflictError(msg)

        # Check qualification/version uniqueness
        existing_qual = self.qual_repo.get_qualification_by_code(qual_parsed.code)
        if existing_qual is not None:
            existing_ver = self.qual_repo.get_version_by_number(
                existing_qual.id, qual_parsed.version
            )
            if existing_ver is not None:
                msg = (
                    f"Qualification '{qual_parsed.code}' already has version "
                    f"'{qual_parsed.version}'."
                )
                if dry_run:
                    return TradePackImportResponse(
                        dry_run=True,
                        valid=False,
                        code=qual_parsed.code,
                        version=qual_parsed.version,
                        trade=parsed.trade,
                        content_sha256=parsed.content_sha256,
                        summary=summary,
                        errors=[ImportRowError(row=1, field="version", message=msg)],
                    )
                raise ConflictError(msg)

        # Check taxonomy uniqueness if already present with different hash
        existing_tax = self.db.scalar(
            select(SkillTaxonomy).where(
                SkillTaxonomy.trade == parsed.trade,
                SkillTaxonomy.version == parsed.taxonomy_version,
            )
        )
        tax_sha = compute_pack_canonical_sha256(
            {"metadata": parsed.taxonomy_metadata, "skills": parsed.taxonomy_skills}
        )
        if existing_tax is not None and existing_tax.content_sha256 != tax_sha:
            msg = (
                f"Skill taxonomy for trade '{parsed.trade}' version "
                f"'{parsed.taxonomy_version}' already exists with different skills."
            )
            if dry_run:
                return TradePackImportResponse(
                    dry_run=True,
                    valid=False,
                    code=qual_parsed.code,
                    version=qual_parsed.version,
                    trade=parsed.trade,
                    content_sha256=parsed.content_sha256,
                    summary=summary,
                    errors=[ImportRowError(row=1, field="skill_taxonomy.version", message=msg)],
                )
            raise ConflictError(msg)

        # Validate module provider links (either in pack or already in DB) and mapping module codes
        pack_provider_names = {p.name for p in parsed.providers}
        for mod in parsed.modules:
            if mod.provider_name not in pack_provider_names:
                db_prov = self.db.scalar(
                    select(TrainingProvider).where(TrainingProvider.name == mod.provider_name)
                )
                if db_prov is None:
                    msg = (
                        f"Unknown provider_name '{mod.provider_name}' referenced by "
                        f"module '{mod.code}'."
                    )
                    if dry_run:
                        return TradePackImportResponse(
                            dry_run=True,
                            valid=False,
                            errors=[ImportRowError(row=1, field="training.modules", message=msg)],
                        )
                    raise AppError(
                        status_code=422,
                        code="TRADE_PACK_VALIDATION_ERROR",
                        message=msg,
                        details={
                            "errors": [{"row": 1, "field": "training.modules", "message": msg}]
                        },
                    )

        pack_mod_codes = {m.code for m in parsed.modules}
        for mp in parsed.mappings:
            if mp.module_code not in pack_mod_codes:
                db_mod = self.db.scalar(
                    select(TrainingModule.id).where(TrainingModule.code == mp.module_code).limit(1)
                )
                if db_mod is None:
                    msg = f"Unknown module_code '{mp.module_code}' referenced in training.mappings."
                    if dry_run:
                        return TradePackImportResponse(
                            dry_run=True,
                            valid=False,
                            errors=[ImportRowError(row=1, field="training.mappings", message=msg)],
                        )
                    raise AppError(
                        status_code=422,
                        code="TRADE_PACK_VALIDATION_ERROR",
                        message=msg,
                        details={
                            "errors": [{"row": 1, "field": "training.mappings", "message": msg}]
                        },
                    )

        if dry_run:
            return TradePackImportResponse(
                dry_run=True,
                valid=True,
                code=qual_parsed.code,
                version=qual_parsed.version,
                trade=parsed.trade,
                content_sha256=parsed.content_sha256,
                taxonomy_version=parsed.taxonomy_version,
                version_status="DRAFT",
                embedding_status="PENDING",
                summary=summary,
                errors=[],
            )

        # Atomic persistence inside one DB transaction
        now = datetime.now(UTC)
        if existing_qual is None:
            qual = Qualification(
                code=qual_parsed.code,
                title=qual_parsed.title,
                nsqf_level=qual_parsed.nsqf_level,
                sector=qual_parsed.sector,
                status="ACTIVE",
                is_illustrative=qual_parsed.is_illustrative,
            )
            self.qual_repo.add_qualification(qual)
        else:
            qual = existing_qual

        version_obj = QualificationVersion(
            qualification_id=qual.id,
            version=qual_parsed.version,
            status="DRAFT",
            is_active=False,
            embedding_status="PENDING",
            embedding_model=settings.SBERT_MODEL_NAME,
            embedding_error=None,
        )
        _populate_version_tree(
            version_obj,
            packs=qual_parsed.packs,
            nos_items=qual_parsed.nos_items,
        )
        self.qual_repo.add_version(version_obj)

        # Persist taxonomy without modifying any existing worker_skills
        if existing_tax is not None:
            taxonomy_obj = existing_tax
        else:
            # Deactivate older versions for the same trade only when inserting newer one
            prior_taxes = self.db.scalars(
                select(SkillTaxonomy).where(
                    SkillTaxonomy.trade == parsed.trade,
                    SkillTaxonomy.is_active.is_(True),
                )
            ).all()
            for pt in prior_taxes:
                pt.is_active = False
            taxonomy_obj = SkillTaxonomy(
                trade=parsed.trade,
                version=parsed.taxonomy_version,
                is_illustrative=qual_parsed.is_illustrative,
                is_active=True,
                metadata_json=parsed.taxonomy_metadata,
                skills_json=parsed.taxonomy_skills,
                content_sha256=tax_sha,
                imported_by=ctx.user.id,
                created_at=now,
            )
            self.db.add(taxonomy_obj)
            self.db.flush()

        # Persist training providers/modules/mappings by stable code
        provider_by_name: dict[str, TrainingProvider] = {}
        for p in parsed.providers:
            existing_prov = self.db.scalar(
                select(TrainingProvider).where(TrainingProvider.name == p.name)
            )
            if existing_prov is not None:
                provider_by_name[p.name] = existing_prov
            else:
                prov = TrainingProvider(
                    name=p.name,
                    contact_email=p.contact_email,
                    location=p.location,
                    region=p.region,
                    website=p.website,
                    active=p.active,
                    is_illustrative=p.is_illustrative,
                    created_at=now,
                    updated_at=now,
                )
                self.db.add(prov)
                self.db.flush()
                provider_by_name[p.name] = prov

        for mod in parsed.modules:
            existing_mod = self.db.scalar(
                select(TrainingModule).where(TrainingModule.code == mod.code).limit(1)
            )
            if existing_mod is not None:
                continue
            prov_obj = provider_by_name.get(mod.provider_name) or self.db.scalar(
                select(TrainingProvider).where(TrainingProvider.name == mod.provider_name)
            )
            assert prov_obj is not None
            mod_obj = TrainingModule(
                code=mod.code,
                revision=1,
                is_latest=True,
                title=mod.title,
                description=mod.description,
                duration_hours=mod.duration_hours,
                mode=mod.mode,
                languages=mod.languages,
                provider_id=prov_obj.id,
                location=mod.location,
                prerequisites_text=mod.prerequisites_text,
                prerequisite_module_codes=mod.prerequisite_module_codes,
                seats_available=mod.seats_available,
                next_start_date=mod.next_start_date,
                availability_note=mod.availability_note,
                resource_url=mod.resource_url,
                active=mod.active,
                is_illustrative=mod.is_illustrative,
                created_at=now,
                updated_at=now,
            )
            self.db.add(mod_obj)
            self.db.flush()

        for mp in parsed.mappings:
            existing_map = self.db.scalar(
                select(CompetencyTrainingMap).where(
                    CompetencyTrainingMap.module_code == mp.module_code,
                    CompetencyTrainingMap.qualification_code == qual_parsed.code,
                    CompetencyTrainingMap.nos_code == mp.nos_code,
                    CompetencyTrainingMap.criterion_code.is_(mp.criterion_code)
                    if mp.criterion_code is None
                    else CompetencyTrainingMap.criterion_code == mp.criterion_code,
                )
            )
            if existing_map is None:
                self.db.add(
                    CompetencyTrainingMap(
                        module_code=mp.module_code,
                        qualification_code=qual_parsed.code,
                        nos_code=mp.nos_code,
                        criterion_code=mp.criterion_code,
                        relevance_weight=mp.relevance_weight,
                        note=mp.note,
                        active=mp.active,
                        created_at=now,
                        updated_at=now,
                    )
                )

        clean_filename = sanitize_spreadsheet_cell(filename.strip()) if filename else None
        pack_row = TradePack(
            code=qual_parsed.code,
            version=qual_parsed.version,
            title=qual_parsed.title,
            trade=parsed.trade,
            sector=qual_parsed.sector,
            nsqf_level=qual_parsed.nsqf_level,
            status="IMPORTED",
            qualification_version_id=version_obj.id,
            taxonomy_id=taxonomy_obj.id,
            taxonomy_version=taxonomy_obj.version,
            is_illustrative=qual_parsed.is_illustrative,
            source_filename=clean_filename[:255] if clean_filename else None,
            content_sha256=parsed.content_sha256,
            summary_json=summary,
            imported_by=ctx.user.id,
            created_at=now,
        )
        self.db.add(pack_row)
        self.db.flush()

        self.audit.log(
            actor_id=ctx.user.id,
            action="TRADE_PACK_IMPORTED",
            entity="trade_pack",
            entity_id=pack_row.id,
            old=None,
            new={
                "code": pack_row.code,
                "version": pack_row.version,
                "trade": pack_row.trade,
                "content_sha256": pack_row.content_sha256,
                "qualification_version_id": version_obj.id,
                "taxonomy_id": taxonomy_obj.id,
                "is_illustrative": pack_row.is_illustrative,
                **summary,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(pack_row)
        self.db.refresh(version_obj)

        # Dispatch embedding computation strictly AFTER commit; activation stays gated until DONE.
        self.embedding_dispatcher(version_obj.id, False)

        return TradePackImportResponse(
            dry_run=False,
            valid=True,
            idempotent_replay=False,
            code=pack_row.code,
            version=pack_row.version,
            trade=pack_row.trade,
            content_sha256=pack_row.content_sha256,
            trade_pack_id=pack_row.id,
            qualification_id=qual.id,
            qualification_version_id=version_obj.id,
            version_status=cast(VersionStatus, version_obj.status),
            embedding_status=cast(EmbeddingStatus, version_obj.embedding_status),
            taxonomy_id=taxonomy_obj.id,
            taxonomy_version=taxonomy_obj.version,
            summary=summary,
            errors=[],
        )

    def list_packs(self, ctx: RequestContext) -> list[TradePackRead]:
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only administrators may list imported trade packs.")
        rows = self.db.scalars(
            select(TradePack).order_by(TradePack.created_at.desc(), TradePack.id.desc())
        ).all()
        return [TradePackRead.model_validate(r) for r in rows]

    def list_taxonomies(self, ctx: RequestContext) -> list[SkillTaxonomyRead]:
        if ctx.user.role not in {"ADMIN", "ASSESSOR"}:
            raise ForbiddenError("Not authorised to view skill taxonomies.")
        rows = self.db.scalars(
            select(SkillTaxonomy).order_by(SkillTaxonomy.trade.asc(), SkillTaxonomy.id.desc())
        ).all()
        return [
            SkillTaxonomyRead(
                id=r.id,
                trade=r.trade,
                version=r.version,
                is_illustrative=r.is_illustrative,
                is_active=r.is_active,
                metadata_json=dict(r.metadata_json or {}),
                skill_count=len(r.skills_json or []),
                content_sha256=r.content_sha256,
                created_at=r.created_at,
            )
            for r in rows
        ]

    def activate_taxonomy(self, ctx: RequestContext, taxonomy_id: int) -> SkillTaxonomyRead:
        """
        Switch active taxonomy version for a trade.
        Never mutates or rewrites skills already stored in ``worker_skills``.
        """
        if ctx.user.role != "ADMIN":
            raise ForbiddenError("Only administrators may activate a skill taxonomy version.")
        target = self.db.get(SkillTaxonomy, taxonomy_id)
        if target is None:
            raise NotFoundError("Skill taxonomy not found.")
        prior = self.db.scalars(
            select(SkillTaxonomy).where(
                SkillTaxonomy.trade == target.trade,
                SkillTaxonomy.is_active.is_(True),
            )
        ).all()
        prev_versions = [p.version for p in prior if p.id != target.id]
        for p in prior:
            p.is_active = False
        target.is_active = True
        self.audit.log(
            actor_id=ctx.user.id,
            action="SKILL_TAXONOMY_ACTIVATED",
            entity="skill_taxonomy",
            entity_id=target.id,
            old={"previous_active_versions": prev_versions},
            new={"trade": target.trade, "version": target.version, "is_active": True},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(target)
        return SkillTaxonomyRead(
            id=target.id,
            trade=target.trade,
            version=target.version,
            is_illustrative=target.is_illustrative,
            is_active=target.is_active,
            metadata_json=dict(target.metadata_json or {}),
            skill_count=len(target.skills_json or []),
            content_sha256=target.content_sha256,
            created_at=target.created_at,
        )
