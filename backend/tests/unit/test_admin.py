import asyncio
from datetime import datetime, timezone
import io
import logging
from unittest.mock import patch
import uuid

from fastapi import Depends
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.cli.set_admin import run_set_admin
from app.core import clock
from app.core.auth import require_admin
from app.core.config import settings
from app.core.database import async_session
from app.main import app
from app.models.company import Company
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.repositories.company_repo import CompanyRepository
from app.schemas.user import UserProfileUpdate, UserRole
from app.services.ops_export_service import (
    ACCOUNTS_CSV_HEADERS,
    LEADS_CSV_HEADERS,
    build_accounts_csv_rows,
    build_leads_csv_rows,
    write_csv,
)

client = TestClient(app)


def _run(coro):
    return asyncio.run(coro)


async def _create_company_and_user(
    *,
    email: str,
    display_name: str = "Test User",
    firebase_uid: str | None = None,
    is_admin: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    uid = firebase_uid or f"uid-admin-test-{uuid.uuid4().hex}"
    company_id = uuid.uuid4()
    user_id = uuid.uuid4()
    async with async_session() as session:
        company = Company(
            id=company_id,
            name="Admin Test Corp",
            **CompanyRepository.new_trial_company_values(),
        )
        user = User(
            id=user_id,
            company_id=company_id,
            firebase_uid=uid,
            email=email,
            display_name=display_name,
            role=UserRole.FACILITIES_MANAGER,
            is_admin=is_admin,
        )
        session.add(company)
        session.add(user)
        await session.commit()
    return company_id, user_id, uid


async def _get_user_by_id(user_id: uuid.UUID) -> User | None:
    async with async_session() as session:
        res = await session.execute(select(User).where(User.id == user_id))
        return res.scalar_one_or_none()


async def _get_user_by_uid(firebase_uid: str) -> User | None:
    async with async_session() as session:
        res = await session.execute(select(User).where(User.firebase_uid == firebase_uid))
        return res.scalar_one_or_none()


async def _count_users_and_companies() -> tuple[int, int]:
    async with async_session() as session:
        users_count = await session.scalar(select(func.count()).select_from(User))
        companies_count = await session.scalar(select(func.count()).select_from(Company))
        return int(users_count or 0), int(companies_count or 0)


async def _create_company_only() -> uuid.UUID:
    company_id = uuid.uuid4()
    async with async_session() as session:
        company = Company(
            id=company_id,
            name="Empty Admin Test Corp",
            **CompanyRepository.new_trial_company_values(),
        )
        session.add(company)
        await session.commit()
    return company_id


async def _create_user_in_company(
    *,
    company_id: uuid.UUID,
    email: str,
    display_name: str = "Test User",
    is_admin: bool = False,
) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with async_session() as session:
        user = User(
            id=user_id,
            company_id=company_id,
            firebase_uid=f"uid-admin-test-{uuid.uuid4().hex}",
            email=email,
            display_name=display_name,
            role=UserRole.FACILITIES_MANAGER,
            is_admin=is_admin,
        )
        session.add(user)
        await session.commit()
    return user_id


@pytest.fixture
def admin_only_route():
    route_path = f"/_test_admin_only_{uuid.uuid4().hex}"

    @app.get(route_path)
    async def _test_admin_endpoint(admin_user: User = Depends(require_admin)):
        return {"id": str(admin_user.id), "is_admin": admin_user.is_admin}

    try:
        yield route_path
    finally:
        app.router.routes[:] = [
            route for route in app.router.routes if getattr(route, "path", None) != route_path
        ]


@pytest.mark.asyncio
async def test_users_is_admin_column_schema_and_raw_insert_default():
    async with async_session() as session:
        col_res = await session.execute(
            text(
                """
                SELECT data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'users'
                  AND column_name = 'is_admin'
                """
            )
        )
        col = col_res.first()
        assert col is not None
        assert col.data_type == "boolean"
        assert col.is_nullable == "NO"
        assert col.column_default is not None
        assert "false" in str(col.column_default).lower()

        company_id = uuid.uuid4()
        user_id = uuid.uuid4()
        uid = f"uid-raw-sql-{uuid.uuid4().hex}"
        await session.execute(
            text(
                """
                INSERT INTO companies (id, plan, evaluations_used, evaluations_total)
                VALUES (:cid, 'trial', 0, 0)
                """
            ),
            {"cid": company_id},
        )
        insert_res = await session.execute(
            text(
                """
                INSERT INTO users (id, company_id, firebase_uid, email, display_name)
                VALUES (:uid, :cid, :fuid, :email, :name)
                RETURNING is_admin
                """
            ),
            {
                "uid": user_id,
                "cid": company_id,
                "fuid": uid,
                "email": f"raw-{user_id.hex[:8]}@vixenone.app",
                "name": "Raw SQL User",
            },
        )
        inserted_is_admin = insert_res.scalar_one()
        assert inserted_is_admin is False
        await session.commit()


def test_require_admin_unauthenticated_returns_401(admin_only_route):
    response = client.get(admin_only_route)
    assert response.status_code == 401


def test_require_admin_bad_token_returns_401(admin_only_route):
    with patch(
        "firebase_admin.auth.verify_id_token",
        side_effect=Exception("Invalid token"),
    ):
        response = client.get(
            admin_only_route,
            headers={"Authorization": "Bearer invalid_token"},
        )
    assert response.status_code == 401


def test_require_admin_missing_user_returns_404_and_creates_no_rows(admin_only_route):
    missing_uid = f"uid-missing-admin-{uuid.uuid4().hex}"
    token_payload = {
        "uid": missing_uid,
        "email": f"missing-{missing_uid[:8]}@vixenone.app",
        "name": "Missing User",
    }
    users_before, companies_before = _run(_count_users_and_companies())
    with patch("firebase_admin.auth.verify_id_token", return_value=token_payload):
        response = client.get(
            admin_only_route,
            headers={"Authorization": "Bearer valid_token"},
        )
    users_after, companies_after = _run(_count_users_and_companies())
    assert response.status_code == 404
    assert response.json()["detail"] == "Not Found"
    assert _run(_get_user_by_uid(missing_uid)) is None
    assert users_after == users_before
    assert companies_after == companies_before


def test_require_admin_non_admin_returns_404(admin_only_route):
    _, _, uid = _run(
        _create_company_and_user(
            email=f"nonadmin-{uuid.uuid4().hex[:8]}@vixenone.app",
            display_name="Regular User",
            is_admin=False,
        )
    )
    token_payload = {"uid": uid, "email": "ignored@vixenone.app", "name": "Regular User"}
    with patch("firebase_admin.auth.verify_id_token", return_value=token_payload):
        response = client.get(
            admin_only_route,
            headers={"Authorization": "Bearer valid_token"},
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "Not Found"


def test_require_admin_allows_admin_user(admin_only_route):
    _, user_id, uid = _run(
        _create_company_and_user(
            email=f"admin-{uuid.uuid4().hex[:8]}@vixenone.app",
            display_name="Admin User",
            is_admin=True,
        )
    )
    token_payload = {"uid": uid, "email": "ignored@vixenone.app", "name": "Admin User"}
    with patch("firebase_admin.auth.verify_id_token", return_value=token_payload):
        response = client.get(
            admin_only_route,
            headers={"Authorization": "Bearer valid_token"},
        )
    assert response.status_code == 200
    assert response.json() == {"id": str(user_id), "is_admin": True}


def test_me_returns_is_admin_and_update_schema_cannot_change_it():
    assert "is_admin" not in UserProfileUpdate.model_fields

    uid_regular = f"uid-me-reg-{uuid.uuid4().hex}"
    token_regular = {
        "uid": uid_regular,
        "email": f"me-reg-{uid_regular[:8]}@vixenone.app",
        "name": "Me Regular",
    }
    with patch("firebase_admin.auth.verify_id_token", return_value=token_regular):
        res_get = client.get("/api/me", headers={"Authorization": "Bearer valid_token"})
        assert res_get.status_code == 200
        assert res_get.json()["is_admin"] is False

        res_put = client.put(
            "/api/me",
            json={"display_name": "Updated Name", "is_admin": True},
            headers={"Authorization": "Bearer valid_token"},
        )
        assert res_put.status_code == 200
        assert res_put.json()["display_name"] == "Updated Name"
        assert res_put.json()["is_admin"] is False

    db_user = _run(_get_user_by_uid(uid_regular))
    assert db_user is not None
    assert db_user.is_admin is False

    _, _, uid_admin = _run(
        _create_company_and_user(
            email=f"me-admin-{uuid.uuid4().hex[:8]}@vixenone.app",
            display_name="Me Admin",
            is_admin=True,
        )
    )
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": uid_admin, "email": "ignored@vixenone.app", "name": "Me Admin"},
    ):
        res_admin = client.get("/api/me", headers={"Authorization": "Bearer valid_token"})
        assert res_admin.status_code == 200
        assert res_admin.json()["is_admin"] is True


def test_set_admin_dry_run_does_not_modify_and_logs_ids_only(capsys, caplog):
    email = f"dryrun-{uuid.uuid4().hex[:8]}@vixenone.app"
    display_name = f"SecretDisplayName-{uuid.uuid4().hex[:6]}"
    company_id, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name=display_name,
            is_admin=False,
        )
    )

    caplog.set_level(logging.INFO, logger="app.services.set_admin_service")
    exit_code = run_set_admin(["--email", f"  {email.upper()}  ", "--grant"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "dry_run" in captured.out
    assert str(user_id) in captured.out
    assert str(company_id) in captured.out

    user = _run(_get_user_by_id(user_id))
    assert user is not None
    assert user.is_admin is False

    matching_records = [
        rec
        for rec in caplog.records
        if str(user_id) in rec.getMessage()
        and str(company_id) in rec.getMessage()
        and "grant" in rec.getMessage()
    ]
    assert len(matching_records) >= 1

    assert email.lower() not in captured.out.lower()
    assert email.lower() not in captured.err.lower()
    assert email.lower() not in caplog.text.lower()
    assert display_name not in captured.out
    assert display_name not in captured.err
    assert display_name not in caplog.text


def test_set_admin_apply_grant_and_revoke_and_logs_ids_only(capsys, caplog):
    email = f"apply-{uuid.uuid4().hex[:8]}@vixenone.app"
    display_name = f"SensitiveName-{uuid.uuid4().hex[:6]}"
    company_id, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name=display_name,
            is_admin=False,
        )
    )

    caplog.set_level(logging.INFO, logger="app.services.set_admin_service")
    grant_code = run_set_admin(["--email", email, "--grant", "--apply"])
    grant_captured = capsys.readouterr()

    assert grant_code == 0
    assert "applied" in grant_captured.out
    assert str(user_id) in grant_captured.out
    assert str(company_id) in grant_captured.out

    user_after_grant = _run(_get_user_by_id(user_id))
    assert user_after_grant is not None
    assert user_after_grant.is_admin is True

    grant_records = [
        rec
        for rec in caplog.records
        if str(user_id) in rec.getMessage()
        and str(company_id) in rec.getMessage()
        and "action=grant" in rec.getMessage()
    ]
    assert len(grant_records) >= 1

    caplog.clear()
    revoke_code = run_set_admin(["--account-id", str(company_id), "--revoke", "--apply"])
    revoke_captured = capsys.readouterr()

    assert revoke_code == 0
    assert "applied" in revoke_captured.out
    assert str(user_id) in revoke_captured.out
    assert str(company_id) in revoke_captured.out

    user_after_revoke = _run(_get_user_by_id(user_id))
    assert user_after_revoke is not None
    assert user_after_revoke.is_admin is False

    revoke_records = [
        rec
        for rec in caplog.records
        if str(user_id) in rec.getMessage()
        and str(company_id) in rec.getMessage()
        and "action=revoke" in rec.getMessage()
    ]
    assert len(revoke_records) >= 1

    for text_blob in (
        grant_captured.out,
        grant_captured.err,
        revoke_captured.out,
        revoke_captured.err,
        caplog.text,
    ):
        assert email.lower() not in text_blob.lower()
        assert display_name not in text_blob


def test_set_admin_no_change_returns_0(capsys):
    email = f"nochange-{uuid.uuid4().hex[:8]}@vixenone.app"
    display_name = f"NoChangeUser-{uuid.uuid4().hex[:6]}"
    company_id, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name=display_name,
            is_admin=True,
        )
    )

    code = run_set_admin(["--email", email, "--grant", "--apply"])
    captured = capsys.readouterr()

    assert code == 0
    assert "no change" in captured.out
    assert str(user_id) in captured.out
    assert str(company_id) in captured.out
    assert email.lower() not in captured.out.lower()
    assert display_name not in captured.out


def test_set_admin_zero_matches_exits_2(capsys):
    missing_email = f"missing-{uuid.uuid4().hex[:8]}@vixenone.app"
    code_email = run_set_admin(["--email", missing_email, "--grant", "--apply"])
    cap_email = capsys.readouterr()
    assert code_email == 2
    assert missing_email.lower() not in cap_email.out.lower()
    assert missing_email.lower() not in cap_email.err.lower()

    code_id = run_set_admin(["--account-id", str(uuid.uuid4()), "--grant", "--apply"])
    assert code_id == 2


def test_set_admin_multiple_matches_exits_2_without_changes(capsys):
    shared_email = f"dup-{uuid.uuid4().hex[:8]}@vixenone.app"
    _, user1_id, _ = _run(
        _create_company_and_user(
            email=shared_email,
            display_name="Dup One",
            is_admin=False,
        )
    )
    _, user2_id, _ = _run(
        _create_company_and_user(
            email=shared_email,
            display_name="Dup Two",
            is_admin=False,
        )
    )

    code = run_set_admin(["--email", shared_email, "--grant", "--apply"])
    captured = capsys.readouterr()

    assert code == 2
    assert shared_email.lower() not in captured.out.lower()
    assert shared_email.lower() not in captured.err.lower()
    assert "Dup One" not in captured.out and "Dup One" not in captured.err
    assert "Dup Two" not in captured.out and "Dup Two" not in captured.err

    u1 = _run(_get_user_by_id(user1_id))
    u2 = _run(_get_user_by_id(user2_id))
    assert u1 is not None and u1.is_admin is False
    assert u2 is not None and u2.is_admin is False


def test_set_admin_grant_by_email_mixed_case_and_spaces_applies(capsys, caplog):
    email = f"mixed-{uuid.uuid4().hex[:8]}@vixenone.app"
    display_name = f"MixedName-{uuid.uuid4().hex[:6]}"
    company_id, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name=display_name,
            is_admin=False,
        )
    )

    caplog.set_level(logging.INFO, logger="app.services.set_admin_service")
    code = run_set_admin(["--email", f"  {email.upper()}  ", "--grant", "--apply"])
    captured = capsys.readouterr()

    assert code == 0
    assert "mode=applied" in captured.out
    assert str(company_id) in captured.out
    db_user = _run(_get_user_by_id(user_id))
    assert db_user is not None and db_user.is_admin is True
    assert email.lower() not in captured.out.lower()
    assert email.lower() not in caplog.text.lower()
    assert display_name not in captured.out
    assert display_name not in caplog.text


def test_set_admin_revoke_by_account_id_applies(capsys, caplog):
    email = f"revoke-acct-{uuid.uuid4().hex[:8]}@vixenone.app"
    display_name = f"RevokeAcct-{uuid.uuid4().hex[:6]}"
    company_id, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name=display_name,
            is_admin=True,
        )
    )

    caplog.set_level(logging.INFO, logger="app.services.set_admin_service")
    code = run_set_admin(["--account-id", str(company_id), "--revoke", "--apply"])
    captured = capsys.readouterr()

    assert code == 0
    assert "mode=applied" in captured.out
    assert str(company_id) in captured.out
    db_user = _run(_get_user_by_id(user_id))
    assert db_user is not None and db_user.is_admin is False
    assert email.lower() not in captured.out.lower()
    assert email.lower() not in caplog.text.lower()
    assert display_name not in captured.out
    assert display_name not in caplog.text


def test_set_admin_unknown_account_id_exits_2(capsys):
    _, user_id, _ = _run(
        _create_company_and_user(
            email=f"unrelated-{uuid.uuid4().hex[:8]}@vixenone.app",
            display_name="Unrelated User",
            is_admin=False,
        )
    )
    code = run_set_admin(["--account-id", str(uuid.uuid4()), "--grant", "--apply"])
    _ = capsys.readouterr()

    assert code == 2
    db_user = _run(_get_user_by_id(user_id))
    assert db_user is not None and db_user.is_admin is False


def test_set_admin_account_id_zero_users_exits_2(capsys):
    company_id = _run(_create_company_only())
    code = run_set_admin(["--account-id", str(company_id), "--grant", "--apply"])
    _ = capsys.readouterr()
    assert code == 2


def test_set_admin_account_id_two_users_exits_2_without_changes(capsys):
    company_id = _run(_create_company_only())
    email1 = f"two1-{uuid.uuid4().hex[:8]}@vixenone.app"
    email2 = f"two2-{uuid.uuid4().hex[:8]}@vixenone.app"
    user1_id = _run(
        _create_user_in_company(
            company_id=company_id,
            email=email1,
            display_name="Two User One",
            is_admin=False,
        )
    )
    user2_id = _run(
        _create_user_in_company(
            company_id=company_id,
            email=email2,
            display_name="Two User Two",
            is_admin=True,
        )
    )

    code = run_set_admin(["--account-id", str(company_id), "--grant", "--apply"])
    captured = capsys.readouterr()

    assert code == 2
    for text_blob in (captured.out, captured.err):
        assert email1.lower() not in text_blob.lower()
        assert email2.lower() not in text_blob.lower()
        assert "Two User One" not in text_blob
        assert "Two User Two" not in text_blob

    u1 = _run(_get_user_by_id(user1_id))
    u2 = _run(_get_user_by_id(user2_id))
    assert u1 is not None and u1.is_admin is False
    assert u2 is not None and u2.is_admin is True


def test_set_admin_both_email_and_account_id_exits_2(capsys):
    code = run_set_admin(
        [
            "--email",
            "both@vixenone.app",
            "--account-id",
            str(uuid.uuid4()),
            "--grant",
        ]
    )
    _ = capsys.readouterr()
    assert code == 2


def test_set_admin_neither_email_nor_account_id_exits_2(capsys):
    code = run_set_admin(["--grant"])
    _ = capsys.readouterr()
    assert code == 2


def test_set_admin_both_grant_and_revoke_exits_2_without_changes(capsys):
    email = f"both-act-{uuid.uuid4().hex[:8]}@vixenone.app"
    _, user_id, _ = _run(
        _create_company_and_user(
            email=email,
            display_name="Both Actions",
            is_admin=False,
        )
    )
    code = run_set_admin(["--email", email, "--grant", "--revoke", "--apply"])
    _ = capsys.readouterr()

    assert code == 2
    db_user = _run(_get_user_by_id(user_id))
    assert db_user is not None and db_user.is_admin is False


def test_set_admin_neither_grant_nor_revoke_exits_2(capsys):
    code = run_set_admin(["--email", "neither@vixenone.app"])
    _ = capsys.readouterr()
    assert code == 2


def test_set_admin_whitespace_email_exits_2(capsys):
    code = run_set_admin(["--email", "   ", "--grant"])
    _ = capsys.readouterr()
    assert code == 2


def test_set_admin_malformed_account_id_exits_2(capsys):
    code = run_set_admin(["--account-id", "not-a-uuid", "--grant"])
    _ = capsys.readouterr()
    assert code == 2


def test_golden_csv_exports(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    comp_internal_id = uuid.UUID("00000000-0000-0000-0000-000000000101")
    comp_paid_id = uuid.UUID("00000000-0000-0000-0000-000000000102")
    comp_trial_id = uuid.UUID("00000000-0000-0000-0000-000000000103")
    comp_empty_name_id = uuid.UUID("00000000-0000-0000-0000-000000000104")

    user_internal_id = uuid.UUID("00000000-0000-0000-0000-000000000201")
    user_paid_1_id = uuid.UUID("00000000-0000-0000-0000-000000000202")
    user_paid_2_id = uuid.UUID("00000000-0000-0000-0000-000000000203")
    user_trial_id = uuid.UUID("00000000-0000-0000-0000-000000000204")
    user_empty_name_id = uuid.UUID("00000000-0000-0000-0000-000000000205")

    lead_linked_id = uuid.UUID("00000000-0000-0000-0000-000000000301")
    lead_unclaimed_id = uuid.UUID("00000000-0000-0000-0000-000000000302")
    lead_repeat_id = uuid.UUID("00000000-0000-0000-0000-000000000303")
    lead_empty_name_id = uuid.UUID("00000000-0000-0000-0000-000000000304")
    lead_internal_id = uuid.UUID("00000000-0000-0000-0000-000000000305")

    async def _seed_and_export() -> tuple[str, str]:
        async with async_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE funnel_events, trial_leads, users, companies RESTART IDENTITY CASCADE"
                )
            )
            await s.execute(text("ALTER SEQUENCE trial_leads_reference_number_seq RESTART WITH 1"))

            comp_internal = Company(
                id=comp_internal_id,
                name="Internal Ops Co",
                plan="internal",
                plan_changed_at=None,
                trial_started_at=None,
                trial_ends_at=None,
                period_started_at=None,
                evaluation_limit=None,
                evaluations_used=4,
                evaluations_total=4,
                created_at=datetime(2026, 9, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            comp_paid = Company(
                id=comp_paid_id,
                name="Paid Earlier Month Co",
                plan="paid",
                plan_changed_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                trial_started_at=datetime(2026, 10, 10, 9, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 10, 24, 9, 0, 0, tzinfo=timezone.utc),
                period_started_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=20,
                evaluations_used=7,
                evaluations_total=15,
                created_at=datetime(2026, 10, 10, 9, 0, 0, tzinfo=timezone.utc),
            )
            comp_trial = Company(
                id=comp_trial_id,
                name="Trial Linked Co",
                plan="trial",
                plan_changed_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
                trial_started_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 12, 15, 8, 0, 0, tzinfo=timezone.utc),
                period_started_at=None,
                evaluation_limit=5,
                evaluations_used=2,
                evaluations_total=2,
                created_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
            )
            comp_empty_name = Company(
                id=comp_empty_name_id,
                name="",
                plan="trial",
                plan_changed_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
                trial_started_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc),
                period_started_at=None,
                evaluation_limit=5,
                evaluations_used=0,
                evaluations_total=0,
                created_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([comp_internal, comp_paid, comp_trial, comp_empty_name])
            await s.flush()

            u_internal = User(
                id=user_internal_id,
                company_id=comp_internal_id,
                firebase_uid="uid-golden-internal",
                email="internal@vixenone.app",
                display_name="Internal User",
                role=UserRole.APPROVER,
                is_admin=True,
                created_at=datetime(2026, 9, 1, 0, 5, 0, tzinfo=timezone.utc),
            )
            u_paid_1 = User(
                id=user_paid_1_id,
                company_id=comp_paid_id,
                firebase_uid="uid-golden-paid-1",
                email="alpha@paidco.in",
                display_name="Paid Alpha",
                role=UserRole.FACILITIES_MANAGER,
                created_at=datetime(2026, 10, 10, 9, 5, 0, tzinfo=timezone.utc),
            )
            u_paid_2 = User(
                id=user_paid_2_id,
                company_id=comp_paid_id,
                firebase_uid="uid-golden-paid-2",
                email="beta@paidco.in",
                display_name="Paid Beta",
                role=UserRole.PROCUREMENT,
                created_at=datetime(2026, 10, 10, 9, 10, 0, tzinfo=timezone.utc),
            )
            u_trial = User(
                id=user_trial_id,
                company_id=comp_trial_id,
                firebase_uid="uid-golden-trial",
                email="trial@trialco.in",
                display_name="Trial User",
                role=UserRole.FACILITIES_MANAGER,
                created_at=datetime(2026, 12, 1, 8, 2, 0, tzinfo=timezone.utc),
            )
            u_empty_name = User(
                id=user_empty_name_id,
                company_id=comp_empty_name_id,
                firebase_uid="uid-golden-empty",
                email="empty@emptyco.in",
                display_name="Empty Co User",
                role=UserRole.FACILITIES_MANAGER,
                created_at=datetime(2026, 12, 6, 10, 2, 0, tzinfo=timezone.utc),
            )
            s.add_all([u_internal, u_paid_1, u_paid_2, u_trial, u_empty_name])
            await s.flush()

            lead_linked = TrialLead(
                id=lead_linked_id,
                full_name="Asha Rao",
                company_name="Trial Linked Co",
                email="asha@trialco.in",
                phone="+919800000001",
                designation="Facilities Head",
                country="india",
                evaluation_area="housekeeping",
                client_ip="203.0.113.10",
                consent_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="sent",
                claimed_company_id=comp_trial_id,
                claimed_user_id=user_trial_id,
                claimed_at=datetime(2026, 12, 1, 8, 5, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
            )
            lead_unclaimed = TrialLead(
                id=lead_unclaimed_id,
                full_name="=SUM(A1:A2)",
                company_name="Unclaimed Co",
                email="unclaimed@example.com",
                phone="+919800000002",
                designation="Buyer",
                country="uae",
                evaluation_area="security",
                client_ip=None,
                consent_at=datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="failed",
                created_at=datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc),
            )
            lead_repeat = TrialLead(
                id=lead_repeat_id,
                full_name="Asha Rao",
                company_name="Trial Linked Co",
                email="asha@trialco.in",
                phone="+919800000001",
                designation="Facilities Head",
                country="india",
                evaluation_area="maintenance",
                client_ip="203.0.113.11",
                consent_at=datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                repeat_of_lead_id=lead_linked_id,
                notification_status="pending",
                created_at=datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc),
            )
            lead_empty_name = TrialLead(
                id=lead_empty_name_id,
                full_name="Empty Co Lead",
                company_name="=EVIL(1+1)",
                email="empty@emptyco.in",
                phone="+919800000003",
                designation="Manager",
                country="india",
                evaluation_area="housekeeping",
                client_ip=None,
                consent_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="sent",
                claimed_company_id=comp_empty_name_id,
                claimed_user_id=user_empty_name_id,
                claimed_at=datetime(2026, 12, 6, 10, 5, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
            )
            lead_internal = TrialLead(
                id=lead_internal_id,
                full_name="Staff Lead",
                company_name="=INTERNAL(1+1)",
                email="stafflead@vixenone.app",
                phone="+919800000004",
                designation="Staff",
                country="india",
                evaluation_area="housekeeping",
                client_ip=None,
                consent_at=datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="sent",
                claimed_company_id=comp_internal_id,
                claimed_user_id=user_internal_id,
                claimed_at=datetime(2026, 12, 7, 10, 5, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([lead_linked, lead_unclaimed, lead_repeat, lead_empty_name, lead_internal])
            await s.flush()

            s.add_all(
                [
                    FunnelEvent(
                        event_type="enquiry_submitted",
                        lead_id=lead_linked_id,
                        created_at=datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc),
                    ),
                    FunnelEvent(
                        event_type="signup_completed",
                        lead_id=lead_linked_id,
                        company_id=comp_trial_id,
                        created_at=datetime(2026, 12, 1, 8, 5, 0, tzinfo=timezone.utc),
                    ),
                    FunnelEvent(
                        event_type="enquiry_submitted",
                        lead_id=lead_unclaimed_id,
                        created_at=datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc),
                    ),
                    FunnelEvent(
                        event_type="enquiry_submitted",
                        lead_id=lead_repeat_id,
                        created_at=datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc),
                    ),
                    FunnelEvent(
                        event_type="enquiry_submitted",
                        lead_id=lead_empty_name_id,
                        created_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
                    ),
                    FunnelEvent(
                        event_type="signup_completed",
                        lead_id=lead_empty_name_id,
                        company_id=comp_empty_name_id,
                        created_at=datetime(2026, 12, 6, 10, 5, 0, tzinfo=timezone.utc),
                    ),
                ]
            )
            await s.commit()

            leads_rows = await build_leads_csv_rows(s)
            accounts_rows = await build_accounts_csv_rows(s)

            leads_buf = io.StringIO()
            write_csv(leads_buf, LEADS_CSV_HEADERS, leads_rows)

            accounts_buf = io.StringIO()
            write_csv(accounts_buf, ACCOUNTS_CSV_HEADERS, accounts_rows)

            return leads_buf.getvalue(), accounts_buf.getvalue()

    leads_csv, accounts_csv = _run(_seed_and_export())

    expected_leads_csv = "\n".join(
        [
            "reference,full_name,company_name,email,phone,designation,country,evaluation_area,ip,repeat_of_reference,created_at,email_status,last_funnel_stage,linked_account_id,linked_account_plan,linked_account_evaluations_total",
            "VXT-000001,Asha Rao,Trial Linked Co,asha@trialco.in,+919800000001,Facilities Head,india,housekeeping,203.0.113.10,,2026-12-01T08:00:00+00:00,sent,signup_completed,00000000-0000-0000-0000-000000000103,trial,2",
            "VXT-000002,'=SUM(A1:A2),Unclaimed Co,unclaimed@example.com,+919800000002,Buyer,uae,security,,,2026-12-02T09:00:00+00:00,failed,enquiry_submitted,,,",
            "VXT-000003,Asha Rao,Trial Linked Co,asha@trialco.in,+919800000001,Facilities Head,india,maintenance,203.0.113.11,VXT-000001,2026-12-05T11:00:00+00:00,pending,enquiry_submitted,,,",
            "VXT-000004,Empty Co Lead,'=EVIL(1+1),empty@emptyco.in,+919800000003,Manager,india,housekeeping,,,2026-12-06T10:00:00+00:00,sent,signup_completed,00000000-0000-0000-0000-000000000104,trial,0",
            "",
        ]
    )
    expected_accounts_csv = "\n".join(
        [
            "account_id,company_name,user_emails,plan,created_at,trial_ends_at,evaluations_used,evaluation_limit,evaluations_total,plan_changed_at,linked_lead_company_name",
            "00000000-0000-0000-0000-000000000101,Internal Ops Co,internal@vixenone.app,internal,2026-09-01T00:00:00+00:00,,4,,4,,",
            "00000000-0000-0000-0000-000000000102,Paid Earlier Month Co,alpha@paidco.in; beta@paidco.in,paid,2026-10-10T09:00:00+00:00,2026-10-24T09:00:00+00:00,0,20,15,2026-11-01T00:00:00+00:00,",
            "00000000-0000-0000-0000-000000000103,Trial Linked Co,trial@trialco.in,trial,2026-12-01T08:00:00+00:00,2026-12-15T08:00:00+00:00,2,5,2,2026-12-01T08:00:00+00:00,Trial Linked Co",
            "00000000-0000-0000-0000-000000000104,,empty@emptyco.in,trial,2026-12-06T10:00:00+00:00,2026-12-20T10:00:00+00:00,0,5,0,2026-12-06T10:00:00+00:00,'=EVIL(1+1)",
            "",
        ]
    )

    assert leads_csv == expected_leads_csv
    assert accounts_csv == expected_accounts_csv


def _collect_dep_calls(dependant) -> set:
    calls = set()
    for dep in getattr(dependant, "dependencies", []) or []:
        if dep.call is not None:
            calls.add(dep.call)
        calls.update(_collect_dep_calls(dep))
    return calls


def test_admin_router_guard_on_all_five_routes():
    admin_routes = [
        route
        for route in app.routes
        if getattr(route, "path", "").startswith("/api/admin")
    ]
    assert len(admin_routes) == 5
    for route in admin_routes:
        dep_calls = _collect_dep_calls(route.dependant)
        assert require_admin in dep_calls, f"Route {route.path} missing require_admin"


def test_admin_routes_require_auth_and_admin_role():
    non_admin_id, _, non_admin_uid = _run(
        _create_company_and_user(
            email=f"nonadmin-route-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=False,
        )
    )
    endpoints = [
        ("GET", "/api/admin/accounts", None),
        ("GET", "/api/admin/leads", None),
        ("GET", "/api/admin/accounts.csv", None),
        ("GET", "/api/admin/leads.csv", None),
        (
            "POST",
            f"/api/admin/accounts/{non_admin_id}/plan",
            {"action": "mark-paid", "limit": 10, "apply": False},
        ),
    ]
    for method, path, body in endpoints:
        unauth_resp = client.request(method, path, json=body)
        assert unauth_resp.status_code == 401

        with patch(
            "firebase_admin.auth.verify_id_token",
            return_value={"uid": non_admin_uid, "email": "x@vixenone.app"},
        ):
            non_admin_resp = client.request(
                method,
                path,
                json=body,
                headers={"Authorization": "Bearer valid_token"},
            )
        assert non_admin_resp.status_code == 404


def test_admin_json_lists_newest_first_and_csv_routes_match_builders(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    async def _seed_admin_and_data() -> str:
        async with async_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE funnel_events, trial_leads, users, companies RESTART IDENTITY CASCADE"
                )
            )
            await s.execute(text("ALTER SEQUENCE trial_leads_reference_number_seq RESTART WITH 1"))

            c_old = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000401"),
                name="Older Paid Co",
                plan="paid",
                period_started_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=10,
                evaluations_used=6,
                evaluations_total=12,
                created_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_new = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000402"),
                name="Newer Trial Co",
                plan="trial",
                trial_started_at=datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 12, 24, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=5,
                evaluations_used=1,
                evaluations_total=1,
                created_at=datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([c_old, c_new])
            await s.flush()

            admin_uid = "uid-admin-json-csv"
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=c_old.id,
                    firebase_uid=admin_uid,
                    email="admin@paid.in",
                    display_name="Admin",
                    role=UserRole.APPROVER,
                    is_admin=True,
                )
            )
            lead_old = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000501"),
                full_name="=Old Lead",
                company_name="Old Lead Co",
                email="old@lead.in",
                phone="+919800000010",
                designation="Mgr",
                country="india",
                evaluation_area="housekeeping",
                client_ip=None,
                consent_at=datetime(2026, 11, 2, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="sent",
                created_at=datetime(2026, 11, 2, 0, 0, 0, tzinfo=timezone.utc),
            )
            lead_new = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000502"),
                full_name="New Lead",
                company_name="Newer Trial Co",
                email="new@lead.in",
                phone="+919800000011",
                designation="Head",
                country="india",
                evaluation_area="security",
                client_ip="198.51.100.5",
                consent_at=datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                claimed_company_id=c_new.id,
                notification_status="sent",
                created_at=datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([lead_old, lead_new])
            await s.commit()
            return admin_uid

    admin_uid = _run(_seed_admin_and_data())

    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@paid.in"},
    ):
        headers = {"Authorization": "Bearer valid_token"}
        accounts_resp = client.get("/api/admin/accounts", headers=headers)
        leads_resp = client.get("/api/admin/leads", headers=headers)
        accounts_csv_resp = client.get("/api/admin/accounts.csv", headers=headers)
        leads_csv_resp = client.get("/api/admin/leads.csv", headers=headers)

    assert accounts_resp.status_code == 200
    accounts_data = accounts_resp.json()["accounts"]
    assert [a["account_id"] for a in accounts_data] == [
        "00000000-0000-0000-0000-000000000402",
        "00000000-0000-0000-0000-000000000401",
    ]
    assert accounts_data[1]["evaluations_used"] == 0  # reset view in JSON

    assert leads_resp.status_code == 200
    leads_data = leads_resp.json()["leads"]
    assert [item["lead_id"] for item in leads_data] == [
        "00000000-0000-0000-0000-000000000502",
        "00000000-0000-0000-0000-000000000501",
    ]
    assert leads_data[1]["full_name"] == "=Old Lead"

    async def _expected_csvs() -> tuple[str, str]:
        async with async_session() as s:
            acc_buf = io.StringIO()
            write_csv(acc_buf, ACCOUNTS_CSV_HEADERS, await build_accounts_csv_rows(s))
            lead_buf = io.StringIO()
            write_csv(lead_buf, LEADS_CSV_HEADERS, await build_leads_csv_rows(s))
            return acc_buf.getvalue(), lead_buf.getvalue()

    exp_acc_csv, exp_lead_csv = _run(_expected_csvs())

    assert accounts_csv_resp.status_code == 200
    assert accounts_csv_resp.headers["content-type"].startswith("text/csv")
    assert (
        accounts_csv_resp.headers["content-disposition"]
        == 'attachment; filename="vixenone-accounts-20261215T100000Z.csv"'
    )
    assert accounts_csv_resp.text == exp_acc_csv

    assert leads_csv_resp.status_code == 200
    assert leads_csv_resp.headers["content-type"].startswith("text/csv")
    assert (
        leads_csv_resp.headers["content-disposition"]
        == 'attachment; filename="vixenone-leads-20261215T100000Z.csv"'
    )
    assert leads_csv_resp.text == exp_lead_csv


async def _read_company_and_event_count_new_session(
    company_id: uuid.UUID,
) -> tuple[Company, int]:
    async with async_session() as new_session:
        comp = await new_session.get(Company, company_id)
        assert comp is not None
        cnt = await new_session.scalar(
            select(func.count()).select_from(FunnelEvent).where(FunnelEvent.company_id == company_id)
        )
        return comp, int(cnt or 0)


def test_admin_plan_change_apply_required_and_preview_does_not_write(monkeypatch, caplog):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-prev-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    trial_company_id, _, _ = _run(
        _create_company_and_user(
            email=f"trial-prev-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=False,
        )
    )

    async def _create_paid_company() -> uuid.UUID:
        cid = uuid.uuid4()
        async with async_session() as s:
            s.add(
                Company(
                    id=cid,
                    name="Paid Preview Co",
                    plan="paid",
                    period_started_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                    evaluation_limit=15,
                    evaluations_used=2,
                    evaluations_total=2,
                )
            )
            await s.commit()
        return cid

    paid_company_id = _run(_create_paid_company())

    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        headers = {"Authorization": "Bearer valid_token"}

        # apply is required with no default
        missing_apply = client.post(
            f"/api/admin/accounts/{trial_company_id}/plan",
            json={"action": "mark-paid", "limit": 10},
            headers=headers,
        )
        assert missing_apply.status_code == 422

        # Preview mark-paid on trial
        caplog.clear()
        caplog.set_level(logging.INFO, logger="app.api.admin")
        before_comp, before_events = _run(_read_company_and_event_count_new_session(trial_company_id))
        resp1 = client.post(
            f"/api/admin/accounts/{trial_company_id}/plan",
            json={"action": "mark-paid", "limit": 25, "apply": False},
            headers=headers,
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["applied"] is False
        assert data1["after"]["plan"] == "paid"
        assert data1["after"]["evaluation_limit"] == 25
        after_comp, after_events = _run(_read_company_and_event_count_new_session(trial_company_id))
        assert after_comp.plan == before_comp.plan == "trial"
        assert after_comp.evaluation_limit == before_comp.evaluation_limit
        assert after_events == before_events
        assert "admin_plan_change_applied" not in caplog.text

        # Preview extend-trial on trial
        resp2 = client.post(
            f"/api/admin/accounts/{trial_company_id}/plan",
            json={"action": "extend-trial", "days": 7, "apply": False},
            headers=headers,
        )
        assert resp2.status_code == 200
        assert resp2.json()["applied"] is False
        after_comp2, after_events2 = _run(_read_company_and_event_count_new_session(trial_company_id))
        assert after_comp2.trial_ends_at == before_comp.trial_ends_at
        assert after_events2 == before_events

        # Preview end-paid on paid
        before_paid, before_paid_events = _run(
            _read_company_and_event_count_new_session(paid_company_id)
        )
        resp3 = client.post(
            f"/api/admin/accounts/{paid_company_id}/plan",
            json={"action": "end-paid", "apply": False},
            headers=headers,
        )
        assert resp3.status_code == 200
        assert resp3.json()["applied"] is False
        assert resp3.json()["after"]["plan"] == "ended"
        after_paid, after_paid_events = _run(
            _read_company_and_event_count_new_session(paid_company_id)
        )
        assert after_paid.plan == before_paid.plan == "paid"
        assert after_paid_events == before_paid_events


def test_admin_plan_change_apply_logs_and_persists(monkeypatch, caplog):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    admin_email = f"admin-apply-{uuid.uuid4().hex[:8]}@vixenone.app"
    _, admin_user_id, admin_uid = _run(
        _create_company_and_user(
            email=admin_email,
            is_admin=True,
        )
    )
    target_email = f"target-apply-{uuid.uuid4().hex[:8]}@vixenone.app"
    target_company_id, _, _ = _run(
        _create_company_and_user(
            email=target_email,
            is_admin=False,
        )
    )

    caplog.set_level(logging.INFO, logger="app.api.admin")
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": admin_email},
    ):
        headers = {"Authorization": "Bearer valid_token"}
        resp = client.post(
            f"/api/admin/accounts/{target_company_id}/plan",
            json={"action": "mark-paid", "limit": 30, "apply": True},
            headers=headers,
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] is True
    assert body["event_type"] == "converted_to_paid"
    assert body["before"]["plan"] == "trial"
    assert body["after"]["plan"] == "paid"
    assert body["after"]["evaluation_limit"] == 30

    async def _read_company_and_events_new_session() -> tuple[Company, list[FunnelEvent]]:
        async with async_session() as new_session:
            comp = await new_session.get(Company, target_company_id)
            assert comp is not None
            ev_res = await new_session.execute(
                select(FunnelEvent).where(FunnelEvent.company_id == target_company_id)
            )
            return comp, list(ev_res.scalars().all())

    comp_db, events_list = _run(_read_company_and_events_new_session())
    assert comp_db.plan == "paid"
    assert comp_db.evaluation_limit == 30
    assert len(events_list) == 1
    assert events_list[0].event_type == "converted_to_paid"

    apply_logs = [r for r in caplog.records if "admin_plan_change_applied" in r.getMessage()]
    assert len(apply_logs) == 1
    msg = apply_logs[0].getMessage()
    assert str(admin_user_id) in msg
    assert str(target_company_id) in msg
    assert "mark-paid" in msg
    assert admin_email not in msg
    assert target_email not in msg


def test_admin_plan_change_error_mapping():
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-err-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )

    async def _seed_plan_accounts() -> dict[str, uuid.UUID]:
        ids = {
            "internal": uuid.uuid4(),
            "trial": uuid.uuid4(),
            "paid": uuid.uuid4(),
            "ended": uuid.uuid4(),
        }
        async with async_session() as s:
            s.add_all(
                [
                    Company(id=ids["internal"], name="Int Co", plan="internal"),
                    Company(id=ids["trial"], name="Tri Co", plan="trial", evaluation_limit=5),
                    Company(id=ids["paid"], name="Paid Co", plan="paid", evaluation_limit=10),
                    Company(id=ids["ended"], name="End Co", plan="ended"),
                ]
            )
            await s.commit()
        return ids

    ids = _run(_seed_plan_accounts())

    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        headers = {"Authorization": "Bearer valid_token"}

        # 1. account_not_found -> 404
        r_missing = client.post(
            f"/api/admin/accounts/{uuid.uuid4()}/plan",
            json={"action": "mark-paid", "limit": 10, "apply": False},
            headers=headers,
        )
        assert r_missing.status_code == 404
        assert r_missing.json()["detail"]["code"] == "account_not_found"
        assert r_missing.json()["detail"]["message"]

        # 2. internal_account -> 409
        r_internal = client.post(
            f"/api/admin/accounts/{ids['internal']}/plan",
            json={"action": "mark-paid", "limit": 10, "apply": False},
            headers=headers,
        )
        assert r_internal.status_code == 409
        assert r_internal.json()["detail"]["code"] == "internal_account"
        assert r_internal.json()["detail"]["message"]

        # 3. invalid_plan_for_action: extend-trial on paid and ended
        for bad_plan in ("paid", "ended"):
            r_ext = client.post(
                f"/api/admin/accounts/{ids[bad_plan]}/plan",
                json={"action": "extend-trial", "days": 5, "apply": False},
                headers=headers,
            )
            assert r_ext.status_code == 409
            assert r_ext.json()["detail"]["code"] == "invalid_plan_for_action"
            assert r_ext.json()["detail"]["message"]

        # 4. invalid_plan_for_action: end-paid on trial and ended
        for bad_plan in ("trial", "ended"):
            r_end = client.post(
                f"/api/admin/accounts/{ids[bad_plan]}/plan",
                json={"action": "end-paid", "apply": False},
                headers=headers,
            )
            assert r_end.status_code == 409
            assert r_end.json()["detail"]["code"] == "invalid_plan_for_action"
            assert r_end.json()["detail"]["message"]


def test_set_admin_cli_output_includes_current_new_and_status(capsys):
    email = f"cli-fields-{uuid.uuid4().hex[:8]}@vixenone.app"
    _run(_create_company_and_user(email=email, is_admin=False))

    code_dry = run_set_admin(["--email", email, "--grant"])
    out_dry = capsys.readouterr().out
    assert code_dry == 0
    assert "current_is_admin=false" in out_dry
    assert "new_is_admin=true" in out_dry
    assert "status=dry_run" in out_dry

    code_apply = run_set_admin(["--email", email, "--grant", "--apply"])
    out_apply = capsys.readouterr().out
    assert code_apply == 0
    assert "current_is_admin=false" in out_apply
    assert "new_is_admin=true" in out_apply
    assert "status=applied" in out_apply

    code_noop = run_set_admin(["--email", email, "--grant", "--apply"])
    out_noop = capsys.readouterr().out
    assert code_noop == 0
    assert "current_is_admin=true" in out_noop
    assert "new_is_admin=true" in out_noop
    assert "status=no_change" in out_noop


_ADMIN_ROUTE_CASES = [
    pytest.param("GET", "/api/admin/accounts", None, id="accounts_json"),
    pytest.param("GET", "/api/admin/leads", None, id="leads_json"),
    pytest.param("GET", "/api/admin/accounts.csv", None, id="accounts_csv"),
    pytest.param("GET", "/api/admin/leads.csv", None, id="leads_csv"),
    pytest.param(
        "POST",
        "/api/admin/accounts/{account_id}/plan",
        {"action": "mark-paid", "limit": 10, "apply": False},
        id="plan_change",
    ),
]


def _format_admin_path(path_template: str, account_id: uuid.UUID) -> str:
    return path_template.replace("{account_id}", str(account_id))


def _assert_no_store(response) -> None:
    assert "no-store" in response.headers.get("cache-control", "").lower()


@pytest.mark.parametrize("method,path_template,body", _ADMIN_ROUTE_CASES)
def test_admin_route_no_token_returns_401_with_no_store(method, path_template, body):
    path = _format_admin_path(path_template, uuid.uuid4())
    resp = client.request(method, path, json=body)
    assert resp.status_code == 401
    _assert_no_store(resp)


@pytest.mark.parametrize("method,path_template,body", _ADMIN_ROUTE_CASES)
def test_admin_route_non_admin_returns_404_not_found_with_no_store(method, path_template, body):
    company_id, _, non_admin_uid = _run(
        _create_company_and_user(
            email=f"nonadmin-p-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=False,
        )
    )
    path = _format_admin_path(path_template, company_id)
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": non_admin_uid, "email": "ignored@vixenone.app"},
    ):
        resp = client.request(
            method,
            path,
            json=body,
            headers={"Authorization": "Bearer valid_token"},
        )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Not Found"
    _assert_no_store(resp)


@pytest.mark.parametrize("method,path_template,body", _ADMIN_ROUTE_CASES)
def test_admin_route_unknown_uid_returns_404_and_creates_no_rows(method, path_template, body):
    unknown_uid = f"uid-unknown-admin-{uuid.uuid4().hex}"
    path = _format_admin_path(path_template, uuid.uuid4())
    users_before, companies_before = _run(_count_users_and_companies())
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": unknown_uid, "email": "unknown@vixenone.app", "name": "Unknown"},
    ):
        resp = client.request(
            method,
            path,
            json=body,
            headers={"Authorization": "Bearer valid_token"},
        )
    users_after, companies_after = _run(_count_users_and_companies())
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Not Found"
    assert users_after == users_before
    assert companies_after == companies_before
    _assert_no_store(resp)


@pytest.mark.parametrize("method,path_template,body", _ADMIN_ROUTE_CASES)
def test_admin_route_admin_success_with_no_store(method, path_template, body):
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-succ-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    target_id, _, _ = _run(
        _create_company_and_user(
            email=f"target-succ-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=False,
        )
    )
    path = _format_admin_path(path_template, target_id)
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.request(
            method,
            path,
            json=body,
            headers={"Authorization": "Bearer valid_token"},
        )
    assert resp.status_code == 200
    _assert_no_store(resp)


def _seed_accounts_list_fixture():
    async def _seed() -> dict:
        async with async_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE funnel_events, trial_leads, users, companies RESTART IDENTITY CASCADE"
                )
            )
            await s.execute(text("ALTER SEQUENCE trial_leads_reference_number_seq RESTART WITH 1"))

            c_internal = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000601"),
                name="Internal Account",
                plan="internal",
                evaluation_limit=None,
                evaluations_used=3,
                evaluations_total=3,
                created_at=datetime(2026, 9, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_paid = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000602"),
                name="Paid New Month Account",
                plan="paid",
                period_started_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=25,
                evaluations_used=9,
                evaluations_total=14,
                plan_changed_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 10, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_trial = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000603"),
                name="Trial Account",
                plan="trial",
                trial_started_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=5,
                evaluations_used=2,
                evaluations_total=2,
                created_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([c_internal, c_paid, c_trial])
            await s.flush()

            admin_uid = "uid-accounts-list-admin"
            paid_u1_id = uuid.uuid4()
            paid_u2_id = uuid.uuid4()
            s.add_all(
                [
                    User(
                        id=uuid.uuid4(),
                        company_id=c_internal.id,
                        firebase_uid=admin_uid,
                        email="ops-admin@vixenone.app",
                        display_name="Ops Admin",
                        role=UserRole.APPROVER,
                        is_admin=True,
                        created_at=datetime(2026, 9, 1, 0, 1, 0, tzinfo=timezone.utc),
                    ),
                    User(
                        id=paid_u1_id,
                        company_id=c_paid.id,
                        firebase_uid="uid-paid-u1",
                        email="first@paid.in",
                        display_name="Paid One",
                        role=UserRole.APPROVER,
                        is_admin=True,
                        created_at=datetime(2026, 10, 1, 0, 1, 0, tzinfo=timezone.utc),
                    ),
                    User(
                        id=paid_u2_id,
                        company_id=c_paid.id,
                        firebase_uid="uid-paid-u2",
                        email="second@paid.in",
                        display_name="Paid Two",
                        role=UserRole.PROCUREMENT,
                        is_admin=False,
                        created_at=datetime(2026, 10, 1, 0, 2, 0, tzinfo=timezone.utc),
                    ),
                    User(
                        id=uuid.uuid4(),
                        company_id=c_trial.id,
                        firebase_uid="uid-trial-u1",
                        email="owner@trial.in",
                        display_name="Trial Owner",
                        role=UserRole.FACILITIES_MANAGER,
                        is_admin=False,
                        created_at=datetime(2026, 12, 1, 0, 1, 0, tzinfo=timezone.utc),
                    ),
                ]
            )
            await s.flush()

            lead_older = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000701"),
                full_name="Old Lead",
                company_name="Older Lead Co",
                email="old@trial.in",
                phone="+919800000021",
                designation="Mgr",
                country="india",
                evaluation_area="housekeeping",
                consent_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                claimed_company_id=c_trial.id,
                created_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            lead_newer = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000702"),
                full_name="New Lead",
                company_name="Newest Lead Co",
                email="new@trial.in",
                phone="+919800000022",
                designation="Head",
                country="india",
                evaluation_area="security",
                consent_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                claimed_company_id=c_trial.id,
                created_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([lead_older, lead_newer])
            await s.commit()
            return {
                "admin_uid": admin_uid,
                "internal_id": str(c_internal.id),
                "paid_id": str(c_paid.id),
                "trial_id": str(c_trial.id),
                "paid_u1_id": str(paid_u1_id),
                "paid_u2_id": str(paid_u2_id),
            }

    return _run(_seed())


def _fetch_accounts_json(monkeypatch) -> tuple[dict, list[dict]]:
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)
    seeded = _seed_accounts_list_fixture()
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": seeded["admin_uid"], "email": "ops-admin@vixenone.app"},
    ):
        resp = client.get("/api/admin/accounts", headers={"Authorization": "Bearer valid_token"})
    assert resp.status_code == 200
    return seeded, resp.json()["accounts"]


def test_admin_accounts_list_trial_account_exact_values(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    trial_item = next(a for a in accounts if a["account_id"] == seeded["trial_id"])
    assert trial_item["plan"] == "trial"
    assert trial_item["trial_ends_at"] == "2026-12-15T00:00:00Z"
    assert trial_item["evaluations_used"] == 2
    assert trial_item["evaluation_limit"] == 5
    assert trial_item["limit_resets_at"] is None


def test_admin_accounts_list_paid_account_new_month_reset_and_resets_at(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    paid_item = next(a for a in accounts if a["account_id"] == seeded["paid_id"])
    assert paid_item["plan"] == "paid"
    assert paid_item["evaluations_used"] == 0
    assert paid_item["evaluation_limit"] == 25
    assert paid_item["limit_resets_at"] == "2027-01-01T00:00:00Z"


def test_admin_accounts_list_internal_account_limit_null(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    internal_item = next(a for a in accounts if a["account_id"] == seeded["internal_id"])
    assert internal_item["plan"] == "internal"
    assert internal_item["evaluation_limit"] is None
    assert internal_item["limit_resets_at"] is None


def test_admin_accounts_list_two_users_with_is_admin(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    paid_item = next(a for a in accounts if a["account_id"] == seeded["paid_id"])
    assert paid_item["user_emails"] == ["first@paid.in", "second@paid.in"]
    assert paid_item["users"] == [
        {
            "user_id": seeded["paid_u1_id"],
            "display_name": "Paid One",
            "email": "first@paid.in",
            "is_admin": True,
        },
        {
            "user_id": seeded["paid_u2_id"],
            "display_name": "Paid Two",
            "email": "second@paid.in",
            "is_admin": False,
        },
    ]
    assert paid_item["users"][0]["user_id"] == seeded["paid_u1_id"]
    assert paid_item["users"][0]["display_name"] == "Paid One"
    assert paid_item["users"][0]["email"] == "first@paid.in"
    assert paid_item["users"][0]["is_admin"] is True
    assert paid_item["users"][1]["user_id"] == seeded["paid_u2_id"]
    assert paid_item["users"][1]["display_name"] == "Paid Two"
    assert paid_item["users"][1]["email"] == "second@paid.in"
    assert paid_item["users"][1]["is_admin"] is False


def test_admin_accounts_list_linked_lead_most_recent(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    trial_item = next(a for a in accounts if a["account_id"] == seeded["trial_id"])
    assert trial_item["linked_lead_reference"] == "VXT-000002"
    assert trial_item["linked_lead_company_name"] == "Newest Lead Co"


def test_admin_accounts_list_without_lead_null(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    paid_item = next(a for a in accounts if a["account_id"] == seeded["paid_id"])
    assert paid_item["linked_lead_reference"] is None
    assert paid_item["linked_lead_company_name"] is None


def test_admin_accounts_list_newest_first(monkeypatch):
    seeded, accounts = _fetch_accounts_json(monkeypatch)
    assert [a["account_id"] for a in accounts] == [
        seeded["trial_id"],
        seeded["paid_id"],
        seeded["internal_id"],
    ]


def _seed_leads_list_fixture():
    async def _seed() -> dict:
        async with async_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE funnel_events, trial_leads, users, companies RESTART IDENTITY CASCADE"
                )
            )
            await s.execute(text("ALTER SEQUENCE trial_leads_reference_number_seq RESTART WITH 1"))

            comp = Company(
                id=uuid.UUID("00000000-0000-0000-0000-000000000801"),
                name="Claimed Lead Co",
                plan="paid",
                evaluation_limit=20,
                evaluations_used=3,
                evaluations_total=11,
                created_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add(comp)
            await s.flush()

            admin_uid = "uid-leads-list-admin"
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=admin_uid,
                    email="leads-admin@vixenone.app",
                    display_name="Leads Admin",
                    role=UserRole.APPROVER,
                    is_admin=True,
                )
            )

            lead_claimed = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000901"),
                full_name="Claimed Person",
                company_name="Claimed Lead Co",
                email="claimed@lead.in",
                phone="+919800000031",
                designation="Head",
                country="india",
                evaluation_area="housekeeping",
                client_ip="203.0.113.50",
                consent_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="sent",
                claimed_company_id=comp.id,
                created_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            lead_unclaimed = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000902"),
                full_name="=SUM(A1:A2)",
                company_name="Formula Co",
                email="formula@lead.in",
                phone="+919800000032",
                designation="Buyer",
                country="uae",
                evaluation_area="security",
                client_ip=None,
                consent_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                notification_status="failed",
                created_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
            )
            lead_repeat = TrialLead(
                id=uuid.UUID("00000000-0000-0000-0000-000000000903"),
                full_name="Repeat Person",
                company_name="Claimed Lead Co",
                email="claimed@lead.in",
                phone="+919800000031",
                designation="Head",
                country="india",
                evaluation_area="maintenance",
                client_ip="203.0.113.51",
                consent_at=datetime(2026, 12, 3, 0, 0, 0, tzinfo=timezone.utc),
                consent_version="v1",
                repeat_of_lead_id=lead_claimed.id,
                notification_status="pending",
                created_at=datetime(2026, 12, 3, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([lead_claimed, lead_unclaimed, lead_repeat])
            await s.commit()
            return {
                "admin_uid": admin_uid,
                "company_id": str(comp.id),
                "claimed_id": str(lead_claimed.id),
                "unclaimed_id": str(lead_unclaimed.id),
                "repeat_id": str(lead_repeat.id),
            }

    return _run(_seed())


def _fetch_leads_json() -> tuple[dict, list[dict]]:
    seeded = _seed_leads_list_fixture()
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": seeded["admin_uid"], "email": "leads-admin@vixenone.app"},
    ):
        resp = client.get("/api/admin/leads", headers={"Authorization": "Bearer valid_token"})
    assert resp.status_code == 200
    return seeded, resp.json()["leads"]


def test_admin_leads_list_claimed_lead_exact_values():
    seeded, leads = _fetch_leads_json()
    item = next(x for x in leads if x["lead_id"] == seeded["claimed_id"])
    assert item["linked_account_id"] == seeded["company_id"]
    assert item["linked_account_plan"] == "paid"
    assert item["linked_account_evaluations_total"] == 11


def test_admin_leads_list_unclaimed_lead_link_fields_null():
    seeded, leads = _fetch_leads_json()
    item = next(x for x in leads if x["lead_id"] == seeded["unclaimed_id"])
    assert item["linked_account_id"] is None
    assert item["linked_account_plan"] is None
    assert item["linked_account_evaluations_total"] is None


def test_admin_leads_list_repeat_lead_reference():
    seeded, leads = _fetch_leads_json()
    item = next(x for x in leads if x["lead_id"] == seeded["repeat_id"])
    assert item["repeat_of_reference"] == "VXT-000001"


def test_admin_leads_list_formula_prefix_returned_as_is():
    seeded, leads = _fetch_leads_json()
    item = next(x for x in leads if x["lead_id"] == seeded["unclaimed_id"])
    assert item["full_name"] == "=SUM(A1:A2)"


def test_admin_leads_list_null_ip():
    seeded, leads = _fetch_leads_json()
    item = next(x for x in leads if x["lead_id"] == seeded["unclaimed_id"])
    assert item["ip"] is None


def test_admin_leads_list_newest_first():
    seeded, leads = _fetch_leads_json()
    assert [x["lead_id"] for x in leads] == [
        seeded["repeat_id"],
        seeded["unclaimed_id"],
        seeded["claimed_id"],
    ]


@pytest.mark.parametrize(
    "initial_plan,payload,expected_before,expected_after",
    [
        pytest.param(
            "trial",
            {"action": "mark-paid", "limit": 25, "apply": False},
            {
                "plan": "trial",
                "evaluation_limit": 5,
                "trial_ends_at": "2026-12-20T10:00:00Z",
            },
            {
                "plan": "paid",
                "evaluation_limit": 25,
                "trial_ends_at": "2026-12-20T10:00:00Z",
            },
            id="mark_paid",
        ),
        pytest.param(
            "trial",
            {"action": "extend-trial", "days": 7, "apply": False},
            {
                "plan": "trial",
                "evaluation_limit": 5,
                "trial_ends_at": "2026-12-20T10:00:00Z",
            },
            {
                "plan": "trial",
                "evaluation_limit": 5,
                "trial_ends_at": "2026-12-27T10:00:00Z",
            },
            id="extend_trial",
        ),
        pytest.param(
            "paid",
            {"action": "end-paid", "apply": False},
            {
                "plan": "paid",
                "evaluation_limit": 15,
                "trial_ends_at": None,
            },
            {
                "plan": "ended",
                "evaluation_limit": 15,
                "trial_ends_at": None,
            },
            id="end_paid",
        ),
    ],
)
def test_admin_plan_change_preview_exact_before_after_and_no_db_writes(
    monkeypatch,
    initial_plan,
    payload,
    expected_before,
    expected_after,
):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-prev-exact-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )

    async def _create_target() -> uuid.UUID:
        cid = uuid.uuid4()
        async with async_session() as s:
            if initial_plan == "trial":
                s.add(
                    Company(
                        id=cid,
                        name="Preview Trial Co",
                        plan="trial",
                        trial_started_at=datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc),
                        trial_ends_at=datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc),
                        evaluation_limit=5,
                        evaluations_used=1,
                        evaluations_total=1,
                    )
                )
            else:
                s.add(
                    Company(
                        id=cid,
                        name="Preview Paid Co",
                        plan="paid",
                        period_started_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                        evaluation_limit=15,
                        evaluations_used=2,
                        evaluations_total=2,
                    )
                )
            await s.commit()
        return cid

    target_id = _run(_create_target())
    before_comp, before_events = _run(_read_company_and_event_count_new_session(target_id))

    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.post(
            f"/api/admin/accounts/{target_id}/plan",
            json=payload,
            headers={"Authorization": "Bearer valid_token"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] is False
    for key, val in expected_before.items():
        assert body["before"][key] == val
    for key, val in expected_after.items():
        assert body["after"][key] == val

    after_comp, after_events = _run(_read_company_and_event_count_new_session(target_id))
    assert after_comp.plan == before_comp.plan
    assert after_comp.evaluation_limit == before_comp.evaluation_limit
    assert after_comp.trial_ends_at == before_comp.trial_ends_at
    assert after_comp.plan_changed_at == before_comp.plan_changed_at
    assert after_events == before_events


def test_admin_plan_change_apply_extend_trial_persists_event_and_logs(monkeypatch, caplog):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    admin_email = f"admin-ext-{uuid.uuid4().hex[:8]}@vixenone.app"
    admin_name = f"AdminExtName-{uuid.uuid4().hex[:6]}"
    _, admin_user_id, admin_uid = _run(
        _create_company_and_user(
            email=admin_email,
            display_name=admin_name,
            is_admin=True,
        )
    )
    target_email = f"target-ext-{uuid.uuid4().hex[:8]}@vixenone.app"
    target_name = f"TargetExtName-{uuid.uuid4().hex[:6]}"
    target_id, _, _ = _run(
        _create_company_and_user(
            email=target_email,
            display_name=target_name,
            is_admin=False,
        )
    )

    async def _set_trial_end() -> None:
        async with async_session() as s:
            comp = await s.get(Company, target_id)
            assert comp is not None
            comp.trial_ends_at = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
            await s.commit()

    _run(_set_trial_end())

    caplog.clear()
    caplog.set_level(logging.INFO, logger="app.api.admin")
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": admin_email},
    ):
        resp = client.post(
            f"/api/admin/accounts/{target_id}/plan",
            json={"action": "extend-trial", "days": 10, "apply": True},
            headers={"Authorization": "Bearer valid_token"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] is True
    assert body["event_type"] == "trial_extended"
    assert body["after"]["trial_ends_at"] == "2026-12-30T10:00:00Z"

    async def _read_new() -> tuple[Company, list[FunnelEvent]]:
        async with async_session() as new_session:
            comp = await new_session.get(Company, target_id)
            assert comp is not None
            ev_res = await new_session.execute(
                select(FunnelEvent).where(FunnelEvent.company_id == target_id)
            )
            return comp, list(ev_res.scalars().all())

    comp_db, events_db = _run(_read_new())
    assert comp_db.plan == "trial"
    assert comp_db.trial_ends_at == datetime(2026, 12, 30, 10, 0, 0, tzinfo=timezone.utc)
    assert comp_db.plan_changed_at == fixed_now
    assert len(events_db) == 1
    assert events_db[0].event_type == "trial_extended"

    apply_logs = [r for r in caplog.records if "admin_plan_change_applied" in r.getMessage()]
    assert len(apply_logs) == 1
    msg = apply_logs[0].getMessage()
    assert str(admin_user_id) in msg
    assert str(target_id) in msg
    assert "extend-trial" in msg
    for sensitive in (admin_email, target_email, admin_name, target_name):
        assert sensitive not in msg


def test_admin_plan_change_apply_end_paid_persists_event_and_logs(monkeypatch, caplog):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    admin_email = f"admin-end-{uuid.uuid4().hex[:8]}@vixenone.app"
    admin_name = f"AdminEndName-{uuid.uuid4().hex[:6]}"
    _, admin_user_id, admin_uid = _run(
        _create_company_and_user(
            email=admin_email,
            display_name=admin_name,
            is_admin=True,
        )
    )
    target_email = f"target-end-{uuid.uuid4().hex[:8]}@vixenone.app"
    target_name = f"TargetEndName-{uuid.uuid4().hex[:6]}"
    target_id, _, _ = _run(
        _create_company_and_user(
            email=target_email,
            display_name=target_name,
            is_admin=False,
        )
    )

    async def _set_paid() -> None:
        async with async_session() as s:
            comp = await s.get(Company, target_id)
            assert comp is not None
            comp.plan = "paid"
            comp.evaluation_limit = 20
            comp.period_started_at = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
            await s.commit()

    _run(_set_paid())

    caplog.clear()
    caplog.set_level(logging.INFO, logger="app.api.admin")
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": admin_email},
    ):
        resp = client.post(
            f"/api/admin/accounts/{target_id}/plan",
            json={"action": "end-paid", "apply": True},
            headers={"Authorization": "Bearer valid_token"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] is True
    assert body["event_type"] == "paid_ended"
    assert body["after"]["plan"] == "ended"

    async def _read_new() -> tuple[Company, list[FunnelEvent]]:
        async with async_session() as new_session:
            comp = await new_session.get(Company, target_id)
            assert comp is not None
            ev_res = await new_session.execute(
                select(FunnelEvent).where(FunnelEvent.company_id == target_id)
            )
            return comp, list(ev_res.scalars().all())

    comp_db, events_db = _run(_read_new())
    assert comp_db.plan == "ended"
    assert comp_db.plan_changed_at == fixed_now
    assert len(events_db) == 1
    assert events_db[0].event_type == "paid_ended"

    apply_logs = [r for r in caplog.records if "admin_plan_change_applied" in r.getMessage()]
    assert len(apply_logs) == 1
    msg = apply_logs[0].getMessage()
    assert str(admin_user_id) in msg
    assert str(target_id) in msg
    assert "end-paid" in msg
    for sensitive in (admin_email, target_email, admin_name, target_name):
        assert sensitive not in msg


@pytest.mark.parametrize(
    "target_plan,payload,expected_status,expected_code",
    [
        pytest.param(
            None,
            {"action": "mark-paid", "limit": 10, "apply": True},
            404,
            "account_not_found",
            id="unknown_account_404",
        ),
        pytest.param(
            "internal",
            {"action": "mark-paid", "limit": 10, "apply": True},
            409,
            "internal_account",
            id="internal_account_409",
        ),
        pytest.param(
            "paid",
            {"action": "extend-trial", "days": 5, "apply": True},
            409,
            "invalid_plan_for_action",
            id="extend_trial_on_paid_409",
        ),
        pytest.param(
            "ended",
            {"action": "extend-trial", "days": 5, "apply": True},
            409,
            "invalid_plan_for_action",
            id="extend_trial_on_ended_409",
        ),
        pytest.param(
            "trial",
            {"action": "end-paid", "apply": True},
            409,
            "invalid_plan_for_action",
            id="end_paid_on_trial_409",
        ),
        pytest.param(
            "ended",
            {"action": "end-paid", "apply": True},
            409,
            "invalid_plan_for_action",
            id="end_paid_on_ended_409",
        ),
    ],
)
def test_admin_plan_change_refusals_with_apply_true_leave_db_unchanged(
    target_plan,
    payload,
    expected_status,
    expected_code,
):
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-refusal-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )

    if target_plan is None:
        target_id = uuid.uuid4()
        before_comp = None
        before_events = 0
    else:
        async def _create_target() -> uuid.UUID:
            cid = uuid.uuid4()
            async with async_session() as s:
                s.add(
                    Company(
                        id=cid,
                        name=f"Refusal {target_plan} Co",
                        plan=target_plan,
                        evaluation_limit=10 if target_plan in ("trial", "paid") else None,
                    )
                )
                await s.commit()
            return cid

        target_id = _run(_create_target())
        before_comp, before_events = _run(_read_company_and_event_count_new_session(target_id))

    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.post(
            f"/api/admin/accounts/{target_id}/plan",
            json=payload,
            headers={"Authorization": "Bearer valid_token"},
        )

    assert resp.status_code == expected_status
    assert resp.json()["detail"]["code"] == expected_code

    if target_plan is None:
        async def _check_absent() -> None:
            async with async_session() as new_session:
                assert await new_session.get(Company, target_id) is None
                cnt = await new_session.scalar(
                    select(func.count())
                    .select_from(FunnelEvent)
                    .where(FunnelEvent.company_id == target_id)
                )
                assert int(cnt or 0) == 0

        _run(_check_absent())
    else:
        assert before_comp is not None
        after_comp, after_events = _run(_read_company_and_event_count_new_session(target_id))
        assert after_comp.plan == before_comp.plan
        assert after_comp.evaluation_limit == before_comp.evaluation_limit
        assert after_comp.trial_ends_at == before_comp.trial_ends_at
        assert after_comp.plan_changed_at == before_comp.plan_changed_at
        assert after_events == before_events


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"action": "mark-paid", "limit": 10}, id="missing_apply"),
        pytest.param({"action": "mark-paid", "apply": False}, id="mark_paid_without_limit"),
        pytest.param({"action": "extend-trial", "days": 0, "apply": False}, id="extend_trial_days_0"),
        pytest.param({"action": "extend-trial", "days": 91, "apply": False}, id="extend_trial_days_91"),
        pytest.param(
            {"action": "extend-trial", "days": 5, "limit": 10, "apply": False},
            id="limit_on_extend_trial",
        ),
        pytest.param({"action": "upgrade", "apply": False}, id="unknown_action"),
        pytest.param({"action": "mark-internal", "apply": False}, id="mark_internal_rejected"),
        pytest.param(
            {"action": "end-paid", "apply": False, "extra_field": "nope"},
            id="extra_unknown_field",
        ),
    ],
)
def test_admin_plan_change_validation_422(payload):
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-val-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    target_id, _, _ = _run(
        _create_company_and_user(
            email=f"target-val-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=False,
        )
    )
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.post(
            f"/api/admin/accounts/{target_id}/plan",
            json=payload,
            headers={"Authorization": "Bearer valid_token"},
        )
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "path,expected_filename",
    [
        pytest.param("/api/admin/accounts.csv", "vixenone-accounts-20261215T100000Z.csv", id="accounts_csv"),
        pytest.param("/api/admin/leads.csv", "vixenone-leads-20261215T100000Z.csv", id="leads_csv"),
    ],
)
def test_admin_csv_filename_uses_utc_timestamp_from_clock(monkeypatch, path, expected_filename):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-csv-fn-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.get(path, headers={"Authorization": "Bearer valid_token"})

    assert resp.status_code == 200
    assert resp.headers["content-disposition"] == f'attachment; filename="{expected_filename}"'


def test_admin_accounts_csv_cors_allowed_origin_exposes_content_disposition():
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-cors-ok-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    allowed_origin = settings.CORS_ORIGINS[0]
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.get(
            "/api/admin/accounts.csv",
            headers={
                "Authorization": "Bearer valid_token",
                "Origin": allowed_origin,
            },
        )

    assert resp.status_code == 200
    exposed = [h.strip().lower() for h in resp.headers.get("access-control-expose-headers", "").split(",") if h.strip()]
    assert "content-disposition" in exposed
    assert "content-disposition" in resp.headers


def test_admin_accounts_csv_cors_disallowed_origin_omits_allow_origin():
    _, _, admin_uid = _run(
        _create_company_and_user(
            email=f"admin-cors-bad-{uuid.uuid4().hex[:8]}@vixenone.app",
            is_admin=True,
        )
    )
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin@vixenone.app"},
    ):
        resp = client.get(
            "/api/admin/accounts.csv",
            headers={
                "Authorization": "Bearer valid_token",
                "Origin": "https://not-allowed.example.com",
            },
        )

    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers


def test_admin_json_hides_internal_linked_leads(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    comp_internal_id = uuid.UUID("00000000-0000-0000-0000-000000000601")
    comp_trial_id = uuid.UUID("00000000-0000-0000-0000-000000000602")
    comp_paid_id = uuid.UUID("00000000-0000-0000-0000-000000000603")
    comp_ended_id = uuid.UUID("00000000-0000-0000-0000-000000000604")

    lead_unclaimed_id = uuid.UUID("00000000-0000-0000-0000-000000000701")
    lead_internal_id = uuid.UUID("00000000-0000-0000-0000-000000000702")
    lead_trial_id = uuid.UUID("00000000-0000-0000-0000-000000000703")
    lead_paid_id = uuid.UUID("00000000-0000-0000-0000-000000000704")
    lead_ended_id = uuid.UUID("00000000-0000-0000-0000-000000000705")

    async def _seed() -> str:
        async with async_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE funnel_events, trial_leads, users, companies RESTART IDENTITY CASCADE"
                )
            )
            await s.execute(text("ALTER SEQUENCE trial_leads_reference_number_seq RESTART WITH 1"))

            c_internal = Company(
                id=comp_internal_id,
                name="Internal Staff Co",
                plan="internal",
                created_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_trial = Company(
                id=comp_trial_id,
                name="Trial Filter Co",
                plan="trial",
                trial_started_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
                trial_ends_at=datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=5,
                created_at=datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_paid = Company(
                id=comp_paid_id,
                name="Paid Filter Co",
                plan="paid",
                period_started_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=10,
                created_at=datetime(2026, 12, 3, 0, 0, 0, tzinfo=timezone.utc),
            )
            c_ended = Company(
                id=comp_ended_id,
                name="Ended Filter Co",
                plan="ended",
                evaluation_limit=10,
                created_at=datetime(2026, 12, 4, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add_all([c_internal, c_trial, c_paid, c_ended])
            await s.flush()

            admin_uid = "uid-admin-filter-test"
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp_internal_id,
                    firebase_uid=admin_uid,
                    email="admin-filter@vixenone.app",
                    display_name="Admin Filter",
                    role=UserRole.APPROVER,
                    is_admin=True,
                )
            )

            s.add_all(
                [
                    TrialLead(
                        id=lead_unclaimed_id,
                        full_name="Unclaimed Lead",
                        company_name="Unclaimed Lead Co",
                        email="unclaimed-f@example.com",
                        phone="+919800000101",
                        designation="Mgr",
                        country="india",
                        evaluation_area="housekeeping",
                        consent_at=datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc),
                        consent_version="v1",
                        notification_status="sent",
                        created_at=datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                    TrialLead(
                        id=lead_internal_id,
                        full_name="Internal Claimed Lead",
                        company_name="Internal Lead Co",
                        email="internal-f@vixenone.app",
                        phone="+919800000102",
                        designation="Staff",
                        country="india",
                        evaluation_area="housekeeping",
                        consent_at=datetime(2026, 12, 2, 1, 0, 0, tzinfo=timezone.utc),
                        consent_version="v1",
                        notification_status="sent",
                        claimed_company_id=comp_internal_id,
                        created_at=datetime(2026, 12, 2, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                    TrialLead(
                        id=lead_trial_id,
                        full_name="Trial Claimed Lead",
                        company_name="Trial Lead Co",
                        email="trial-f@example.com",
                        phone="+919800000103",
                        designation="Head",
                        country="india",
                        evaluation_area="housekeeping",
                        consent_at=datetime(2026, 12, 3, 1, 0, 0, tzinfo=timezone.utc),
                        consent_version="v1",
                        notification_status="sent",
                        claimed_company_id=comp_trial_id,
                        created_at=datetime(2026, 12, 3, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                    TrialLead(
                        id=lead_paid_id,
                        full_name="Paid Claimed Lead",
                        company_name="Paid Lead Co",
                        email="paid-f@example.com",
                        phone="+919800000104",
                        designation="Director",
                        country="india",
                        evaluation_area="housekeeping",
                        consent_at=datetime(2026, 12, 4, 1, 0, 0, tzinfo=timezone.utc),
                        consent_version="v1",
                        notification_status="sent",
                        claimed_company_id=comp_paid_id,
                        created_at=datetime(2026, 12, 4, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                    TrialLead(
                        id=lead_ended_id,
                        full_name="Ended Claimed Lead",
                        company_name="Ended Lead Co",
                        email="ended-f@example.com",
                        phone="+919800000105",
                        designation="VP",
                        country="india",
                        evaluation_area="housekeeping",
                        consent_at=datetime(2026, 12, 5, 1, 0, 0, tzinfo=timezone.utc),
                        consent_version="v1",
                        notification_status="sent",
                        claimed_company_id=comp_ended_id,
                        created_at=datetime(2026, 12, 5, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                ]
            )
            await s.commit()
            return admin_uid

    admin_uid = _run(_seed())
    with patch(
        "firebase_admin.auth.verify_id_token",
        return_value={"uid": admin_uid, "email": "admin-filter@vixenone.app"},
    ):
        headers = {"Authorization": "Bearer valid_token"}
        leads_resp = client.get("/api/admin/leads", headers=headers)
        accounts_resp = client.get("/api/admin/accounts", headers=headers)

    assert leads_resp.status_code == 200
    leads_data = leads_resp.json()["leads"]
    assert len(leads_data) == 4
    assert [item["lead_id"] for item in leads_data] == [
        str(lead_ended_id),
        str(lead_paid_id),
        str(lead_trial_id),
        str(lead_unclaimed_id),
    ]

    assert accounts_resp.status_code == 200
    accounts_data = accounts_resp.json()["accounts"]
    assert len(accounts_data) == 4
    by_id = {item["account_id"]: item for item in accounts_data}
    assert by_id[str(comp_internal_id)]["linked_lead_reference"] is None
    assert by_id[str(comp_internal_id)]["linked_lead_company_name"] is None
    assert by_id[str(comp_trial_id)]["linked_lead_reference"] == "VXT-000003"
    assert by_id[str(comp_trial_id)]["linked_lead_company_name"] == "Trial Lead Co"
