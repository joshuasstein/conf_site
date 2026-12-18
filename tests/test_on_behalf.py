"""Admins creating, editing and submitting submissions on behalf of another user."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditLog
from app.models.email_job import EmailJob
from app.models.user import User
from tests.conftest import auth_header
from tests.test_submissions import _SUBMISSION_PAYLOAD, _attach_document


async def _audit(db: AsyncSession, action: str, target_id: str) -> list[AuditLog]:
    result = await db.execute(
        select(AuditLog).where(AuditLog.action == action, AuditLog.target_id == uuid.UUID(target_id))
    )
    return list(result.scalars().all())


async def _create_on_behalf(client: AsyncClient, admin: User, author: User) -> dict:
    resp = await client.post(
        "/api/v1/submissions/",
        json={**_SUBMISSION_PAYLOAD, "presenting_author_id": str(author.id)},
        headers=auth_header(admin),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_admin_creates_on_behalf(client: AsyncClient, admin: User, submitter: User, db: AsyncSession) -> None:
    data = await _create_on_behalf(client, admin, submitter)
    assert data["presenting_author_id"] == str(submitter.id)
    assert data["status"] == "draft"

    logs = await _audit(db, "submission_created_on_behalf", data["id"])
    assert len(logs) == 1
    assert logs[0].actor_id == admin.id
    assert logs[0].detail["presenting_author_id"] == str(submitter.id)

    # The presenter sees it in their own list.
    resp = await client.get("/api/v1/submissions/", headers=auth_header(submitter))
    assert [s["id"] for s in resp.json()] == [data["id"]]


@pytest.mark.asyncio
async def test_admin_creating_own_submission_is_not_logged(client: AsyncClient, admin: User, db: AsyncSession) -> None:
    resp = await client.post("/api/v1/submissions/", json=_SUBMISSION_PAYLOAD, headers=auth_header(admin))
    assert resp.status_code == 201
    assert resp.json()["presenting_author_id"] == str(admin.id)
    assert await _audit(db, "submission_created_on_behalf", resp.json()["id"]) == []


@pytest.mark.asyncio
async def test_submitter_cannot_create_on_behalf(client: AsyncClient, submitter: User, admin: User) -> None:
    resp = await client.post(
        "/api/v1/submissions/",
        json={**_SUBMISSION_PAYLOAD, "presenting_author_id": str(admin.id)},
        headers=auth_header(submitter),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_create_on_behalf_unknown_user(client: AsyncClient, admin: User) -> None:
    resp = await client.post(
        "/api/v1/submissions/",
        json={**_SUBMISSION_PAYLOAD, "presenting_author_id": str(uuid.uuid4())},
        headers=auth_header(admin),
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_admin_edit_on_behalf_is_logged(client: AsyncClient, admin: User, submitter: User, db: AsyncSession) -> None:
    data = await _create_on_behalf(client, admin, submitter)
    resp = await client.patch(
        f"/api/v1/submissions/{data['id']}", json={"title": "Fixed Title"}, headers=auth_header(admin)
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "Fixed Title"
    logs = await _audit(db, "submission_edited_on_behalf", data["id"])
    assert len(logs) == 1
    assert logs[0].detail["fields"] == ["title"]

    # The owner editing their own draft is not an on-behalf edit.
    await client.patch(f"/api/v1/submissions/{data['id']}", json={"title": "Mine"}, headers=auth_header(submitter))
    assert len(await _audit(db, "submission_edited_on_behalf", data["id"])) == 1


@pytest.mark.asyncio
async def test_admin_submits_on_behalf(client: AsyncClient, admin: User, submitter: User, db: AsyncSession) -> None:
    data = await _create_on_behalf(client, admin, submitter)
    await _attach_document(db, data["id"], admin)
    resp = await client.post(f"/api/v1/submissions/{data['id']}/submit", headers=auth_header(admin))
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "submitted"
    assert resp.json()["submitted_at"] is not None

    logs = await _audit(db, "transition_on_behalf", data["id"])
    assert len(logs) == 1
    assert logs[0].detail["to"] == "submitted"

    # Confirmation email goes to the presenter, not the admin.
    jobs = (await db.execute(select(EmailJob))).scalars().all()
    assert [j.recipient_email for j in jobs] == [submitter.email]


@pytest.mark.asyncio
async def test_admin_submit_still_requires_document(client: AsyncClient, admin: User, submitter: User) -> None:
    data = await _create_on_behalf(client, admin, submitter)
    resp = await client.post(f"/api/v1/submissions/{data['id']}/submit", headers=auth_header(admin))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_chair_cannot_submit_on_behalf(
    client: AsyncClient, admin: User, program_chair: User, submitter: User, db: AsyncSession
) -> None:
    data = await _create_on_behalf(client, admin, submitter)
    await _attach_document(db, data["id"], admin)
    resp = await client.post(f"/api/v1/submissions/{data['id']}/submit", headers=auth_header(program_chair))
    assert resp.status_code == 403


async def _notified_on_behalf(client: AsyncClient, admin: User, author: User) -> str:
    data = await _create_on_behalf(client, admin, author)
    resp = await client.post(
        f"/api/v1/admin/submissions/{data['id']}/status",
        json={"status": "notified", "reason": "test"},
        headers=auth_header(admin),
    )
    assert resp.status_code == 200
    return data["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("action,status", [("confirm", "confirmed"), ("withdraw", "withdrawn")])
async def test_admin_confirms_or_withdraws_on_behalf(
    client: AsyncClient, admin: User, submitter: User, db: AsyncSession, action: str, status: str
) -> None:
    sub_id = await _notified_on_behalf(client, admin, submitter)
    resp = await client.post(f"/api/v1/submissions/{sub_id}/{action}", headers=auth_header(admin))
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == status

    logs = await _audit(db, "transition_on_behalf", sub_id)
    assert len(logs) == 1
    assert logs[0].detail == {"from": "notified", "to": status, "presenting_author_id": str(submitter.id)}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["confirm", "withdraw"])
async def test_chair_cannot_confirm_or_withdraw_on_behalf(
    client: AsyncClient, admin: User, program_chair: User, submitter: User, action: str
) -> None:
    sub_id = await _notified_on_behalf(client, admin, submitter)
    resp = await client.post(f"/api/v1/submissions/{sub_id}/{action}", headers=auth_header(program_chair))
    assert resp.status_code == 403
