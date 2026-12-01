import asyncio
import logging
from unittest.mock import patch
import uuid

from fastapi import Depends
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.cli.set_admin import run_set_admin
from app.core.auth import require_admin
from app.core.database import async_session
from app.main import app
from app.models.company import Company
from app.models.user import User
from app.repositories.company_repo import CompanyRepository
from app.schemas.user import UserProfileUpdate, UserRole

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
