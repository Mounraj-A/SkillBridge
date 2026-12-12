from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.assessors.models import (
    AssessorAvailability,
    AssessorCredential,
    AssessorProfile,
)
from app.modules.assessors.repository import AssessorRepository
from app.modules.assessors.schemas import (
    AssessorAvailabilityRead,
    AssessorCreateRequest,
    AssessorCredentialRead,
    AssessorProfileRead,
    AssessorUpdateRequest,
    AvailabilityCreateRequest,
    CredentialCreateRequest,
    CredentialVerifyRequest,
)
from app.modules.audit.service import AuditService
from app.modules.workers.service import RequestContext


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_assessor_read(profile: AssessorProfile) -> AssessorProfileRead:
    return AssessorProfileRead(
        id=profile.id,
        user_id=profile.user_id,
        user_name=profile.user.name,
        user_email=profile.user.email,
        user_mobile=profile.user.mobile,
        user_status=profile.user.status,
        trade_specialisations=list(profile.trade_specialisations or []),
        region=profile.region,
        active=profile.active,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
        credentials=[
            AssessorCredentialRead.model_validate(c) for c in profile.credentials
        ],
        availability_slots=[
            AssessorAvailabilityRead.model_validate(s) for s in profile.availability_slots
        ],
    )


class AssessorService:
    """Service for onboarding and managing assessors, credentials, and availability."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AssessorRepository(db)
        self.audit = AuditService(db)

    def list_assessors(self) -> list[AssessorProfileRead]:
        return [_to_assessor_read(p) for p in self.repo.list_assessors()]

    def create_assessor(
        self, ctx: RequestContext, payload: AssessorCreateRequest
    ) -> AssessorProfileRead:
        user = self.repo.get_user_by_id(payload.user_id)
        if user is None:
            raise NotFoundError("Target user account not found")
        if user.role != "ASSESSOR":
            raise BadRequestError(
                "Target user must hold the ASSESSOR role before creating an assessor profile."
            )
        if user.status != "ACTIVE":
            raise ConflictError("Cannot create assessor profile for an inactive user.")
        if self.repo.get_by_user_id(user.id) is not None:
            raise ConflictError("Assessor profile already exists for this user.")

        cleaned_trades = [t.strip() for t in payload.trade_specialisations if t.strip()]
        if not cleaned_trades:
            raise BadRequestError("At least one trade specialisation is required.")

        profile = AssessorProfile(
            user_id=user.id,
            trade_specialisations=cleaned_trades,
            region=payload.region.strip() if payload.region else None,
            active=payload.active,
        )
        self.repo.add_profile(profile)
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_PROFILE_CREATED",
            entity="assessor_profile",
            entity_id=profile.id,
            old=None,
            new={
                "user_id": profile.user_id,
                "trade_specialisations": profile.trade_specialisations,
                "region": profile.region,
                "active": profile.active,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_by_id(profile.id)
        assert refreshed is not None
        return _to_assessor_read(refreshed)

    def update_assessor(
        self, ctx: RequestContext, assessor_id: int, payload: AssessorUpdateRequest
    ) -> AssessorProfileRead:
        profile = self.repo.get_by_id(assessor_id)
        if profile is None:
            raise NotFoundError("Assessor profile not found")

        if (
            payload.active is False
            and profile.active
            and self.repo.has_open_assignments(assessor_id)
        ):
            raise ConflictError(
                "Cannot deactivate an assessor who has open assessment assignments."
            )

        old_state = {
            "trade_specialisations": list(profile.trade_specialisations or []),
            "region": profile.region,
            "active": profile.active,
        }
        if payload.trade_specialisations is not None:
            cleaned = [t.strip() for t in payload.trade_specialisations if t.strip()]
            if not cleaned:
                raise BadRequestError("At least one trade specialisation is required.")
            profile.trade_specialisations = cleaned
        if payload.region is not None:
            profile.region = payload.region.strip() or None
        if payload.active is not None:
            profile.active = payload.active
        profile.updated_at = datetime.now(UTC)

        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_PROFILE_UPDATED",
            entity="assessor_profile",
            entity_id=profile.id,
            old=old_state,
            new={
                "trade_specialisations": list(profile.trade_specialisations or []),
                "region": profile.region,
                "active": profile.active,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        refreshed = self.repo.get_by_id(profile.id)
        assert refreshed is not None
        return _to_assessor_read(refreshed)

    def add_credential(
        self, ctx: RequestContext, assessor_id: int, payload: CredentialCreateRequest
    ) -> AssessorCredentialRead:
        profile = self.repo.get_by_id(assessor_id)
        if profile is None:
            raise NotFoundError("Assessor profile not found")

        valid_from = _to_utc(payload.valid_from)
        valid_until = _to_utc(payload.valid_until)
        if valid_until <= valid_from:
            raise BadRequestError("Credential valid_until must be after valid_from.")

        cred = AssessorCredential(
            assessor_id=profile.id,
            name=payload.name.strip(),
            credential_type=payload.credential_type.strip(),
            issuer=payload.issuer.strip(),
            valid_from=valid_from,
            valid_until=valid_until,
            status="PENDING",
        )
        self.repo.add_credential(cred)
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_CREDENTIAL_ADDED",
            entity="assessor_credential",
            entity_id=cred.id,
            old=None,
            new={
                "assessor_id": profile.id,
                "name": cred.name,
                "valid_from": cred.valid_from.isoformat(),
                "valid_until": cred.valid_until.isoformat(),
                "status": cred.status,
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(cred)
        return AssessorCredentialRead.model_validate(cred)

    def verify_credential(
        self,
        ctx: RequestContext,
        assessor_id: int,
        cred_id: int,
        payload: CredentialVerifyRequest,
    ) -> AssessorCredentialRead:
        profile = self.repo.get_by_id(assessor_id)
        if profile is None:
            raise NotFoundError("Assessor profile not found")
        cred = self.repo.get_credential(assessor_id, cred_id)
        if cred is None:
            raise NotFoundError("Assessor credential not found")

        now = datetime.now(UTC)
        old_status = cred.status
        cred.status = payload.status
        cred.verified_by = ctx.user.id
        cred.verified_at = now

        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_CREDENTIAL_VERIFIED"
            if payload.status == "VERIFIED"
            else "ASSESSOR_CREDENTIAL_REJECTED",
            entity="assessor_credential",
            entity_id=cred.id,
            old={"status": old_status},
            new={"status": cred.status, "verified_by": ctx.user.id},
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(cred)
        return AssessorCredentialRead.model_validate(cred)

    def list_availability(self, assessor_id: int) -> list[AssessorAvailabilityRead]:
        profile = self.repo.get_by_id(assessor_id)
        if profile is None:
            raise NotFoundError("Assessor profile not found")
        return [
            AssessorAvailabilityRead.model_validate(slot)
            for slot in profile.availability_slots
        ]

    def add_availability(
        self, ctx: RequestContext, assessor_id: int, payload: AvailabilityCreateRequest
    ) -> AssessorAvailabilityRead:
        profile = self.repo.get_by_id(assessor_id)
        if profile is None:
            raise NotFoundError("Assessor profile not found")

        start_at = _to_utc(payload.start_at)
        end_at = _to_utc(payload.end_at)
        if end_at <= start_at:
            raise BadRequestError("Availability end_at must be after start_at.")

        slot = AssessorAvailability(
            assessor_id=profile.id,
            start_at=start_at,
            end_at=end_at,
            notes=payload.notes.strip() if payload.notes else None,
        )
        self.repo.add_availability(slot)
        self.audit.log(
            actor_id=ctx.user.id,
            action="ASSESSOR_AVAILABILITY_ADDED",
            entity="assessor_availability",
            entity_id=slot.id,
            old=None,
            new={
                "assessor_id": profile.id,
                "start_at": slot.start_at.isoformat(),
                "end_at": slot.end_at.isoformat(),
            },
            ip=ctx.ip,
            device=ctx.device,
        )
        self.db.commit()
        self.db.refresh(slot)
        return AssessorAvailabilityRead.model_validate(slot)
