"""Submission service: CRUD and state machine transitions."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import InvalidOperation, NotFound, PermissionDenied
from app.models.attachment import FileType
from app.models.audit_log import AuditLog
from app.models.email_job import EmailJob, EmailTemplate
from app.models.session_slot import SessionSlot
from app.models.submission import Submission, SubmissionStatus
from app.models.user import User, UserRole
from app.permissions import can_view_all
from app.schemas.submission import PresenterEdit, SubmissionCreate, SubmissionUpdate
from app.services import abstract_state_machine
from app.services.abstract_state_machine import RejectionKind
from app.services.conference_settings import get_conference_settings


async def get_submission(submission_id: uuid.UUID, db: AsyncSession) -> Submission:
    result = await db.execute(
        select(Submission)
        .where(Submission.id == submission_id)
        .options(selectinload(Submission.presenting_author), selectinload(Submission.attachments))
    )
    sub = result.scalar_one_or_none()
    if not sub:
        raise NotFound("Submission not found")
    return sub


async def list_submissions(actor: User, db: AsyncSession) -> list[Submission]:
    """Chairs/admins see all; everyone else (submitters, reviewers) sees only
    their own submissions. Reviewers access the abstracts they must review via
    their review assignments (My Reviews), not this list."""
    q = select(Submission).options(
        selectinload(Submission.presenting_author), selectinload(Submission.attachments)
    )
    if not can_view_all(actor):
        q = q.where(Submission.presenting_author_id == actor.id)
    result = await db.execute(q)
    return list(result.scalars().all())


async def get_submission_for_actor(submission_id: uuid.UUID, actor: User, db: AsyncSession) -> Submission:
    """Fetch a submission with an access check. Admins/chairs see any; a submitter
    sees only their own; a reviewer sees only submissions assigned to them."""
    sub = await get_submission(submission_id, db)
    if can_view_all(actor):
        return sub
    if sub.presenting_author_id == actor.id:
        return sub
    if actor.role == UserRole.REVIEWER:
        from app.models.review import Review
        result = await db.execute(
            select(Review).where(
                Review.submission_id == submission_id, Review.reviewer_id == actor.id
            )
        )
        if result.scalar_one_or_none():
            return sub
    raise PermissionDenied("Not authorized to view this submission")


async def create_submission(payload: SubmissionCreate, actor: User, db: AsyncSession) -> Submission:
    """Create a draft. Admins may pass ``presenting_author_id`` to create it on
    another user's behalf (audit-logged); everyone else creates their own."""
    if actor.role not in (UserRole.SUBMITTER, UserRole.ADMIN):
        raise PermissionDenied("Only submitters can create submissions")

    author = actor
    on_behalf = payload.presenting_author_id is not None and payload.presenting_author_id != actor.id
    if on_behalf:
        if actor.role != UserRole.ADMIN:
            raise PermissionDenied("Only admins can create submissions on behalf of another user")
        author = await db.get(User, payload.presenting_author_id)
        if not author:
            raise NotFound("Presenting author not found")

    sub = Submission(
        title=payload.title,
        abstract_text=payload.abstract_text,
        presenting_author_id=author.id,
        co_authors=[a.model_dump() for a in payload.co_authors],
        keywords=payload.keywords,
        track=payload.track,
        submission_type_preference=payload.submission_type_preference,
        status=SubmissionStatus.DRAFT,
    )
    db.add(sub)
    if on_behalf:
        await db.flush()  # assign sub.id for the audit entry
        db.add(AuditLog(
            actor_id=actor.id,
            action="submission_created_on_behalf",
            target_type="submission",
            target_id=sub.id,
            detail={"presenting_author_id": str(author.id), "title": sub.title},
        ))
    await db.commit()
    return await get_submission(sub.id, db)


async def update_submission(
    submission_id: uuid.UUID, payload: SubmissionUpdate, actor: User, db: AsyncSession
) -> Submission:
    sub = await get_submission(submission_id, db)
    _assert_owner_or_admin(sub, actor)
    if sub.status != SubmissionStatus.DRAFT and actor.role != UserRole.ADMIN:
        raise InvalidOperation("Only draft submissions can be edited")
    changes = payload.model_dump(exclude_none=True)
    for field, value in changes.items():
        if field == "co_authors":
            setattr(sub, field, [a if isinstance(a, dict) else a.model_dump() for a in value])
        else:
            setattr(sub, field, value)
    sub.updated_at = datetime.now(timezone.utc)
    if sub.presenting_author_id != actor.id and changes:
        db.add(AuditLog(
            actor_id=actor.id,
            action="submission_edited_on_behalf",
            target_type="submission",
            target_id=submission_id,
            detail={"presenting_author_id": str(sub.presenting_author_id), "fields": sorted(changes)},
        ))
    await db.commit()
    return await get_submission(submission_id, db)


async def delete_submission(submission_id: uuid.UUID, actor: User, db: AsyncSession) -> None:
    sub = await get_submission(submission_id, db)
    _assert_owner_or_admin(sub, actor)
    if sub.status != SubmissionStatus.DRAFT and actor.role != UserRole.ADMIN:
        raise InvalidOperation("Only draft submissions can be deleted")

    # Capture file keys before deletion; related rows (attachments, reviews,
    # decision, session slot) are removed by ON DELETE CASCADE.
    storage_keys = [a.storage_key for a in sub.attachments]
    await db.delete(sub)
    await db.commit()

    # Best-effort R2 cleanup so deleting a submission doesn't orphan its files.
    if storage_keys:
        import asyncio

        from app.config import get_settings
        from app.services.files import _s3_client

        settings = get_settings()

        def _cleanup() -> None:
            s3 = _s3_client()
            for key in storage_keys:
                try:
                    s3.delete_object(Bucket=settings.s3_bucket_name, Key=key)
                except Exception:  # noqa: BLE001 — cleanup must not fail the delete
                    pass

        try:
            await asyncio.get_event_loop().run_in_executor(None, _cleanup)
        except Exception:  # noqa: BLE001
            pass


async def reassign_submission(
    submission_id: uuid.UUID, new_author_id: uuid.UUID, actor: User, db: AsyncSession
) -> Submission:
    """Admin-only: move a submission to a different presenting author. Audit-logged."""
    if actor.role != UserRole.ADMIN:
        raise PermissionDenied("Only admins can reassign submissions")
    sub = await get_submission(submission_id, db)
    new_author = await db.get(User, new_author_id)
    if not new_author:
        raise NotFound("Target user not found")
    if sub.presenting_author_id == new_author_id:
        raise InvalidOperation("Submission is already assigned to that user")

    old_author_id = sub.presenting_author_id
    # Assign the relationship (not just the FK) so the cached presenting_author
    # is refreshed — the session uses expire_on_commit=False.
    sub.presenting_author = new_author
    sub.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(
        actor_id=actor.id,
        action="submission_reassigned",
        target_type="submission",
        target_id=submission_id,
        detail={"from": str(old_author_id), "to": str(new_author_id)},
    ))
    await db.commit()
    return await get_submission(submission_id, db)


async def edit_presenter(
    submission_id: uuid.UUID, payload: PresenterEdit, actor: User, db: AsyncSession
) -> Submission:
    """Admin/chair edit of how a submission's presenter (and co-authors) appear in
    the program. Sets per-submission overrides without touching the user account,
    and is allowed at any status (program details are finalised after decisions).

    Blank override strings clear the override (fall back to the account value).
    Fields omitted from the payload are left unchanged.
    """
    if actor.role not in (UserRole.PROGRAM_CHAIR, UserRole.ADMIN):
        raise PermissionDenied("Only program chairs and admins can edit presenter details")

    sub = await get_submission(submission_id, db)
    data = payload.model_dump(exclude_unset=True)

    if "presenter_name_override" in data:
        val = (data["presenter_name_override"] or "").strip()
        sub.presenter_name_override = val or None
    if "presenter_institution_override" in data:
        val = (data["presenter_institution_override"] or "").strip()
        sub.presenter_institution_override = val or None
    if "co_authors" in data and data["co_authors"] is not None:
        sub.co_authors = [c.model_dump() for c in payload.co_authors]

    sub.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return await get_submission(submission_id, db)


# Statuses the presenter normally moves a submission into themselves.
_PRESENTER_TARGETS = {
    SubmissionStatus.SUBMITTED,
    SubmissionStatus.CONFIRMED,
    SubmissionStatus.WITHDRAWN,
    SubmissionStatus.FILES_SUBMITTED,
}


async def transition_submission(
    submission_id: uuid.UUID,
    target_status: str,
    actor: User,
    db: AsyncSession,
    *,
    admin_override: bool = False,
    override_reason: str | None = None,
) -> Submission:
    """Advance submission status through the state machine.

    Admin overrides bypass the machine and are always audit-logged.
    All other transitions are validated by abstract_state_machine.validate().
    """
    sub = await get_submission(submission_id, db)
    now = datetime.now(timezone.utc)

    if admin_override:
        if actor.role != UserRole.ADMIN:
            raise PermissionDenied("Only admins can override status")
        db.add(AuditLog(
            actor_id=actor.id,
            action="status_override",
            target_type="submission",
            target_id=submission_id,
            detail={"from": sub.status, "to": target_status, "reason": override_reason},
        ))
    else:
        if target_status == SubmissionStatus.SUBMITTED and not any(
            a.file_type == FileType.ABSTRACT_DOCUMENT for a in sub.attachments
        ):
            raise InvalidOperation("Attach your full abstract document before submitting for review")
        conf = await get_conference_settings(db)
        result = abstract_state_machine.validate(sub.status, target_status, actor.role, conf, now)
        if isinstance(result, abstract_state_machine.TransitionRejected):
            exc_class = PermissionDenied if result.kind == RejectionKind.FORBIDDEN else InvalidOperation
            raise exc_class(result.reason)

        if target_status in _PRESENTER_TARGETS and actor.id != sub.presenting_author_id:
            # Only admins get here (the state machine forbids other roles on
            # presenter edges); record that they acted for the presenter.
            db.add(AuditLog(
                actor_id=actor.id,
                action="transition_on_behalf",
                target_type="submission",
                target_id=submission_id,
                detail={
                    "from": sub.status,
                    "to": target_status,
                    "presenting_author_id": str(sub.presenting_author_id),
                },
            ))

        for email_spec in result.emails:
            db.add(EmailJob(
                recipient_email=sub.presenting_author.email,
                recipient_name=sub.presenting_author.full_name,
                template_alias=email_spec.template,
                template_model={
                    "full_name": sub.presenting_author.full_name,
                    "submission_title": sub.title,
                    "submission_id": str(sub.id),
                },
                created_by_id=actor.id,
            ))
        if result.release_slot:
            slot_result = await db.execute(
                select(SessionSlot).where(SessionSlot.submission_id == submission_id)
            )
            slot = slot_result.scalar_one_or_none()
            if slot:
                await db.delete(slot)

    sub.status = target_status
    if target_status == SubmissionStatus.SUBMITTED:
        sub.submitted_at = now
    sub.updated_at = now
    await db.commit()
    return await get_submission(sub.id, db)


async def request_file_replacement(
    submission_id: uuid.UUID, actor: User, db: AsyncSession
) -> Submission:
    """Program chair returns a files_submitted abstract to confirmed so the presenter can re-upload."""
    if actor.role not in (UserRole.PROGRAM_CHAIR, UserRole.ADMIN):
        raise PermissionDenied("Only program chairs can request file replacement")
    sub = await get_submission(submission_id, db)
    if sub.status != SubmissionStatus.FILES_SUBMITTED:
        raise InvalidOperation("Submission is not in files_submitted state")
    sub.status = SubmissionStatus.CONFIRMED
    sub.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(
        actor_id=actor.id,
        action="file_replacement_requested",
        target_type="submission",
        target_id=submission_id,
        detail={"from": SubmissionStatus.FILES_SUBMITTED, "to": SubmissionStatus.CONFIRMED},
    ))

    from app.models.session import Session  # noqa: PLC0415
    slot_result = await db.execute(
        select(SessionSlot)
        .where(SessionSlot.submission_id == submission_id)
        .options(selectinload(SessionSlot.session))
    )
    slot = slot_result.scalar_one_or_none()
    session: Session | None = slot.session if slot else None

    template_model: dict = {
        "full_name": sub.presenting_author.full_name,
        "submission_title": sub.title,
        "submission_id": str(sub.id),
    }
    if session:
        template_model["session_title"] = session.title
        template_model["session_date"] = session.session_date.strftime("%B %-d, %Y")
        template_model["session_start_time"] = session.start_time.strftime("%-I:%M %p")
        template_model["slot_order"] = slot.slot_order

    db.add(EmailJob(
        recipient_email=sub.presenting_author.email,
        recipient_name=sub.presenting_author.full_name,
        template_alias=EmailTemplate.FILE_SUBMISSION_REMINDER,
        template_model=template_model,
        created_by_id=actor.id,
    ))
    await db.commit()
    return await get_submission(sub.id, db)


def _assert_owner_or_admin(sub: Submission, actor: User) -> None:
    if actor.role == UserRole.ADMIN:
        return
    if sub.presenting_author_id != actor.id:
        raise PermissionDenied("Not the submission owner")
