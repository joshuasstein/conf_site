"""Download-URL access for abstract documents."""
import uuid

import pytest

from app.models.attachment import Attachment, FileType
from app.models.submission import Submission, SubmissionStatus
from tests.conftest import auth_header


async def _sub_with_doc(db, owner):
    sub = Submission(
        title="T", abstract_text="A", presenting_author_id=owner.id, status=SubmissionStatus.SUBMITTED,
    )
    db.add(sub)
    await db.flush()
    att = Attachment(
        submission_id=sub.id, file_type=FileType.ABSTRACT_DOCUMENT,
        storage_key=f"submissions/{sub.id}/abstract_document/{uuid.uuid4()}.pdf",
        original_filename="Full abstract – é.pdf", mime_type="application/pdf",
        size_bytes=1234, uploaded_by_id=owner.id,
    )
    db.add(att)
    await db.commit()
    return att


@pytest.mark.asyncio
async def test_admin_can_get_abstract_download_url(client, db, submitter, admin):
    att = await _sub_with_doc(db, submitter)
    r = await client.get(f"/api/v1/files/{att.id}/download-url", headers=auth_header(admin))
    assert r.status_code == 200, r.text
    assert r.json()["download_url"].startswith("https://")
