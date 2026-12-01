import asyncio
import io
import uuid
from datetime import datetime, timedelta, timezone
from typing import List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api.chat import get_gemini_client
from app.core import clock
from app.core.config import settings
from app.core.database import async_session
from app.llm.client import FakeGeminiClient
from app.main import app
from app.models.company import Company
from app.models.evaluation import AnalysisJob, Document, Evaluation, Requirement, Vendor
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.repositories.company_repo import CompanyRepository
from app.repositories.user_repo import UserRepository
from app.schemas.user import UserRole
from app.services.evaluation_service import EvaluationService
from app.services.job_launcher import JobLauncher, get_job_launcher
from app.services.plan_service import format_ist_date, next_utc_month_start
from app.services.seed import run_seed
from app.services.worker import _run_analyse
from tests.unit.test_documents_api import make_valid_pdf_bytes

client = TestClient(app)


class _NoopLauncher(JobLauncher):
    def __init__(self) -> None:
        self.launched: List[uuid.UUID] = []

    async def launch(self, job_id: uuid.UUID) -> None:
        self.launched.append(job_id)


def _token(uid: str, email: str = "plan_user@vixenone.app", name: str = "Plan User") -> dict:
    return {"uid": uid, "email": email, "name": name}


async def _create_user_and_company(
    *,
    plan: str = "trial",
    trial_started_at: datetime | None = None,
    trial_ends_at: datetime | None = None,
    period_started_at: datetime | None = None,
    evaluation_limit: int | None = 5,
    evaluations_used: int = 0,
    evaluations_total: int = 0,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    uid = f"uid-plan-{uuid.uuid4().hex}"
    async with async_session() as s:
        comp = Company(
            id=uuid.uuid4(),
            name="Plan Co",
            plan=plan,
            plan_changed_at=clock.get_utc_now(),
            trial_started_at=trial_started_at,
            trial_ends_at=trial_ends_at,
            period_started_at=period_started_at,
            evaluation_limit=evaluation_limit,
            evaluations_used=evaluations_used,
            evaluations_total=evaluations_total,
        )
        s.add(comp)
        await s.flush()
        user = User(
            id=uuid.uuid4(),
            company_id=comp.id,
            firebase_uid=uid,
            email=f"{uid}@vixenone.app",
            display_name="Plan User",
            role=UserRole.FACILITIES_MANAGER,
        )
        s.add(user)
        await s.commit()
        return user.id, comp.id, uid


def test_company_creation_paths_and_demo_seed(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    async def _run() -> None:
        async with async_session() as s:
            # 1. UserRepository.get_or_create
            uid1 = f"uid-create-1-{uuid.uuid4().hex}"
            user1 = await UserRepository.get_or_create(
                s, firebase_uid=uid1, email=f"{uid1}@example.com", display_name="User One"
            )
            comp1 = await s.get(Company, user1.company_id)
            assert comp1 is not None
            assert comp1.plan == "trial"
            assert comp1.trial_started_at == fixed_now
            assert comp1.trial_ends_at == fixed_now + timedelta(days=settings.TRIAL_DAYS)
            assert comp1.evaluation_limit == settings.TRIAL_EVALUATION_LIMIT
            assert comp1.plan_changed_at == fixed_now
            assert comp1.evaluations_used == 0
            assert comp1.evaluations_total == 0

            # 2. CompanyRepository.get_or_create_for_user
            uid2 = f"uid-create-2-{uuid.uuid4().hex}"
            missing_cid = uuid.uuid4()
            user2 = User(
                id=uuid.uuid4(),
                company_id=missing_cid,
                firebase_uid=uid2,
                email=f"{uid2}@example.com",
                display_name="User Two",
                role=UserRole.FACILITIES_MANAGER,
            )
            comp2 = await CompanyRepository.get_or_create_for_user(s, user2)
            assert comp2.id == missing_cid
            assert comp2.plan == "trial"
            assert comp2.trial_started_at == fixed_now
            assert comp2.trial_ends_at == fixed_now + timedelta(days=settings.TRIAL_DAYS)
            assert comp2.evaluation_limit == settings.TRIAL_EVALUATION_LIMIT
            assert comp2.evaluations_used == 0
            assert comp2.evaluations_total == 0

            # 3. Demo seed company is internal with no limit
            class _FakeAdmin:
                def get_user_by_email(self, email: str):
                    return type("Rec", (), {"uid": "demo-uid-vixenone", "email": email, "display_name": "Priya Sharma"})()

            demo_user = await run_seed(session=s, auth_admin=_FakeAdmin())
            demo_comp = await s.get(Company, demo_user.company_id)
            assert demo_comp is not None
            assert demo_comp.plan == "internal"
            assert demo_comp.evaluation_limit is None

    asyncio.run(_run())


def test_trial_evaluation_limit_5_allowed_6_blocked_and_delete_preserves_counters(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    uid = f"uid-trial-limit-{uuid.uuid4().hex}"
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid)):
        created_ids = []
        for i in range(5):
            r = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": f"Eval {i+1}", "category": "Housekeeping", "vendor_names": ["A", "B"]},
            )
            assert r.status_code == 201, r.text
            created_ids.append(r.json()["id"])

        # 6th create is blocked
        r6 = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer tok"},
            json={"title": "Eval 6", "category": "Housekeeping", "vendor_names": ["A", "B"]},
        )
        assert r6.status_code == 403
        expected_msg = (
            f"Your free trial includes {settings.TRIAL_EVALUATION_LIMIT} evaluations, "
            f"and you have used all of them. To continue, email {settings.SUPPORT_EMAIL}."
        )
        assert r6.json()["detail"] == {"code": "trial_evaluation_limit", "message": expected_msg}

        # Delete one evaluation -> counters do NOT decrease
        del_r = client.delete(f"/api/evaluations/{created_ids[0]}", headers={"Authorization": "Bearer tok"})
        assert del_r.status_code == 204

        me_r = client.get("/api/me", headers={"Authorization": "Bearer tok"})
        assert me_r.status_code == 200
        assert me_r.json()["plan"]["evaluations_used"] == 5

        async def _check_total() -> None:
            async with async_session() as s:
                user = await UserRepository.get_by_firebase_uid(s, uid)
                assert user is not None
                comp = await s.get(Company, user.company_id)
                assert comp is not None
                assert comp.evaluations_used == 5
                assert comp.evaluations_total == 5

        asyncio.run(_check_total())


def test_trial_expiry_boundary_and_read_routes_stay_open(monkeypatch):
    start = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=14)
    before_end = end - timedelta(seconds=1)

    monkeypatch.setattr(clock, "get_utc_now", lambda: before_end)

    user_id, comp_id, uid = asyncio.run(
        _create_user_and_company(
            plan="trial",
            trial_started_at=start,
            trial_ends_at=end,
            evaluation_limit=5,
            evaluations_used=0,
        )
    )

    launcher = _NoopLauncher()
    app.dependency_overrides[get_job_launcher] = lambda: launcher

    try:
        with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid)):
            # 1 second before end: create works
            r_create = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": "Boundary Eval", "category": "Housekeeping", "vendor_names": ["V1", "V2"]},
            )
            assert r_create.status_code == 201
            eval_id = uuid.UUID(r_create.json()["id"])

            # Seed docs and requirements so extraction and analysis pass validation
            async def _prep_eval() -> None:
                async with async_session() as s:
                    ev = await s.get(Evaluation, eval_id)
                    assert ev is not None
                    vendors = (await s.execute(select(Vendor).where(Vendor.evaluation_id == eval_id))).scalars().all()
                    s.add(
                        Document(
                            id=uuid.uuid4(),
                            evaluation_id=eval_id,
                            vendor_id=None,
                            kind="requirements",
                            filename="req.pdf",
                            storage_key="req.pdf",
                            mime="application/pdf",
                            size_bytes=100,
                            status="ready",
                        )
                    )
                    for v in vendors:
                        s.add(
                            Document(
                                id=uuid.uuid4(),
                                evaluation_id=eval_id,
                                vendor_id=v.id,
                                kind="proposal",
                                filename=f"{v.name}.pdf",
                                storage_key=f"{v.name}.pdf",
                                mime="application/pdf",
                                size_bytes=100,
                                status="ready",
                            )
                        )
                    s.add(
                        Requirement(
                            id=uuid.uuid4(),
                            evaluation_id=eval_id,
                            code="REQ-1",
                            text="Clean daily",
                            acceptance="Clean daily",
                            mandatory=True,
                            category="Scope",
                            origin="extracted",
                            position=0,
                        )
                    )
                    await s.commit()

            asyncio.run(_prep_eval())

            # 1 second before end: extraction works
            r_ext = client.post(f"/api/evaluations/{eval_id}/extract", headers={"Authorization": "Bearer tok"})
            assert r_ext.status_code == 202

            # Clear job so analysis can start
            async def _clear_jobs() -> None:
                async with async_session() as s:
                    await s.execute(delete(AnalysisJob).where(AnalysisJob.evaluation_id == eval_id))
                    await s.commit()

            asyncio.run(_clear_jobs())

            # 1 second before end: analysis works
            r_ana = client.post(f"/api/evaluations/{eval_id}/analyse", headers={"Authorization": "Bearer tok"})
            assert r_ana.status_code == 202

            asyncio.run(_clear_jobs())

            # Move clock to exact end time -> all 3 blocked with trial_expired
            monkeypatch.setattr(clock, "get_utc_now", lambda: end)
            expected_msg = (
                f"Your free trial ended on {format_ist_date(end)}. "
                f"You can still view and print your evaluations. "
                f"To continue, email {settings.SUPPORT_EMAIL}."
            )

            r_c2 = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": "Blocked", "category": "Housekeeping", "vendor_names": ["V1", "V2"]},
            )
            assert r_c2.status_code == 403
            assert r_c2.json()["detail"] == {"code": "trial_expired", "message": expected_msg}

            r_e2 = client.post(f"/api/evaluations/{eval_id}/extract", headers={"Authorization": "Bearer tok"})
            assert r_e2.status_code == 403
            assert r_e2.json()["detail"] == {"code": "trial_expired", "message": expected_msg}

            r_a2 = client.post(f"/api/evaluations/{eval_id}/analyse", headers={"Authorization": "Bearer tok"})
            assert r_a2.status_code == 403
            assert r_a2.json()["detail"] == {"code": "trial_expired", "message": expected_msg}

            # View/list/results routes still return 200 after trial ends
            assert client.get("/api/evaluations", headers={"Authorization": "Bearer tok"}).status_code == 200
            assert client.get(f"/api/evaluations/{eval_id}", headers={"Authorization": "Bearer tok"}).status_code == 200
            assert client.get(f"/api/evaluations/{eval_id}/results", headers={"Authorization": "Bearer tok"}).status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_trial_ended_and_limit_reached_returns_trial_expired(monkeypatch):
    start = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=14)
    monkeypatch.setattr(clock, "get_utc_now", lambda: end)

    _, _, uid = asyncio.run(
        _create_user_and_company(
            plan="trial",
            trial_started_at=start,
            trial_ends_at=end,
            evaluation_limit=5,
            evaluations_used=5,
        )
    )
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid)):
        r = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer tok"},
            json={"title": "Eval", "category": "Housekeeping", "vendor_names": ["A", "B"]},
        )
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "trial_expired"


@pytest.mark.asyncio
async def test_concurrent_creates_at_4_used_only_one_succeeds(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    user_id, comp_id, _ = await _create_user_and_company(
        plan="trial",
        trial_started_at=fixed_now,
        trial_ends_at=fixed_now + timedelta(days=14),
        evaluation_limit=5,
        evaluations_used=4,
        evaluations_total=4,
    )

    async def _attempt_create(idx: int) -> str:
        async with async_session() as s:
            try:
                await EvaluationService.create_evaluation(
                    s,
                    user_id,
                    comp_id,
                    title=f"Race {idx}",
                    category="Housekeeping",
                    vendor_names=["A", "B"],
                )
                return "ok"
            except Exception as exc:  # noqa: BLE001
                return getattr(exc, "code", "err")

    res1, res2 = await asyncio.gather(_attempt_create(1), _attempt_create(2))
    assert sorted([res1, res2]) == ["ok", "trial_evaluation_limit"]

    async with async_session() as s:
        comp = await s.get(Company, comp_id)
        assert comp is not None
        assert comp.evaluations_used == 5
        assert comp.evaluations_total == 5


def test_paid_monthly_limit_and_next_month_reset(monkeypatch):
    dec_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    dec_start = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: dec_now)

    _, comp_id, uid = asyncio.run(
        _create_user_and_company(
            plan="paid",
            period_started_at=dec_start,
            evaluation_limit=3,
            evaluations_used=0,
        )
    )

    with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid)):
        for i in range(3):
            r = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": f"Paid {i+1}", "category": "Housekeeping", "vendor_names": ["A", "B"]},
            )
            assert r.status_code == 201

        r4 = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer tok"},
            json={"title": "Paid 4", "category": "Housekeeping", "vendor_names": ["A", "B"]},
        )
        assert r4.status_code == 403
        reset_str = format_ist_date(next_utc_month_start(dec_now))
        expected_msg = (
            f"Your plan includes 3 evaluations each month, and you have used all of them. "
            f"The count resets on {reset_str}. To add more, email {settings.SUPPORT_EMAIL}."
        )
        assert r4.json()["detail"] == {"code": "plan_evaluation_limit", "message": expected_msg}

        # Move clock to next month -> allowed and count becomes 1
        jan_now = datetime(2027, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(clock, "get_utc_now", lambda: jan_now)

        # /api/me shows 0 read-only before creating
        me_before = client.get("/api/me", headers={"Authorization": "Bearer tok"})
        assert me_before.status_code == 200
        assert me_before.json()["plan"]["evaluations_used"] == 0

        r_jan = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer tok"},
            json={"title": "Jan 1", "category": "Housekeeping", "vendor_names": ["A", "B"]},
        )
        assert r_jan.status_code == 201

        me_after = client.get("/api/me", headers={"Authorization": "Bearer tok"})
        assert me_after.json()["plan"]["evaluations_used"] == 1


def test_ended_and_internal_plans(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    # Ended plan blocks create, extraction, analysis
    ended_uid_data = asyncio.run(_create_user_and_company(plan="ended", evaluation_limit=None))
    user_id, comp_id, ended_uid = ended_uid_data

    async def _seed_eval() -> uuid.UUID:
        async with async_session() as s:
            ev = Evaluation(
                id=uuid.uuid4(),
                user_id=user_id,
                title="Old Eval",
                category="Housekeeping",
                status="draft",
            )
            s.add(ev)
            await s.commit()
            return ev.id

    ev_id = asyncio.run(_seed_eval())
    expected_ended = (
        f"Your plan has ended. You can still view and print your evaluations. "
        f"To continue, email {settings.SUPPORT_EMAIL}."
    )
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(ended_uid)):
        for resp in [
            client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": "X", "category": "Housekeeping", "vendor_names": ["A", "B"]},
            ),
            client.post(f"/api/evaluations/{ev_id}/extract", headers={"Authorization": "Bearer tok"}),
            client.post(f"/api/evaluations/{ev_id}/analyse", headers={"Authorization": "Bearer tok"}),
        ]:
            assert resp.status_code == 403
            assert resp.json()["detail"] == {"code": "plan_ended", "message": expected_ended}

    # Internal plan has no limit (>5 allowed)
    _, _, internal_uid = asyncio.run(_create_user_and_company(plan="internal", evaluation_limit=None))
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(internal_uid)):
        for i in range(6):
            r = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": f"Internal {i+1}", "category": "Housekeeping", "vendor_names": ["A", "B"]},
            )
            assert r.status_code == 201


def test_ask_vixen_blocked_create_and_blocked_auto_extraction(monkeypatch):
    start = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=14)
    monkeypatch.setattr(clock, "get_utc_now", lambda: start)

    # 1. Blocked create in Ask Vixen (trial limit reached)
    _, _, uid1 = asyncio.run(
        _create_user_and_company(
            plan="trial",
            trial_started_at=start,
            trial_ends_at=end,
            evaluation_limit=5,
            evaluations_used=5,
        )
    )
    app.dependency_overrides[get_gemini_client] = lambda: FakeGeminiClient()
    try:
        with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid1)):
            r = client.post(
                "/api/chat/turn",
                headers={"Authorization": "Bearer tok"},
                json={
                    "action": "create_evaluation",
                    "collected": {
                        "title": "New Eval",
                        "category": "Housekeeping",
                        "vendor_names": ["V1", "V2"],
                    },
                },
            )
            assert r.status_code == 200
            expected_limit_msg = (
                f"Your free trial includes {settings.TRIAL_EVALUATION_LIMIT} evaluations, "
                f"and you have used all of them. To continue, email {settings.SUPPORT_EMAIL}."
            )
            assert r.json()["reply"] == expected_limit_msg

        # 2. Blocked automatic extraction after upload succeeds
        _, _, uid2 = asyncio.run(
            _create_user_and_company(
                plan="trial",
                trial_started_at=start,
                trial_ends_at=end,
                evaluation_limit=5,
                evaluations_used=0,
            )
        )
        with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid2)):
            ev_r = client.post(
                "/api/evaluations",
                headers={"Authorization": "Bearer tok"},
                json={"title": "Upload Eval", "category": "Housekeeping", "vendor_names": ["V1", "V2"]},
            )
            assert ev_r.status_code == 201
            ev_data = ev_r.json()
            ev_id = ev_data["id"]
            v1_id = ev_data["vendors"][0]["id"]
            v2_id = ev_data["vendors"][1]["id"]

            # Expire trial after create, then upload docs -> uploads must succeed!
            monkeypatch.setattr(clock, "get_utc_now", lambda: end)
            fake_pdf = make_valid_pdf_bytes(page_count=1)
            for kind, vid in [("requirements", None), ("proposal", v1_id), ("proposal", v2_id)]:
                data = {"kind": kind}
                if vid:
                    data["vendor_id"] = vid
                up = client.post(
                    f"/api/evaluations/{ev_id}/documents",
                    headers={"Authorization": "Bearer tok"},
                    data=data,
                    files={"file": ("doc.pdf", io.BytesIO(fake_pdf), "application/pdf")},
                )
                assert up.status_code == 200, up.text

            # Chat turn triggers automatic extraction -> returns exact expired message
            chat_r = client.post(
                "/api/chat/turn",
                headers={"Authorization": "Bearer tok"},
                json={"evaluation_id": ev_id},
            )
            assert chat_r.status_code == 200
            expected_exp = (
                f"Your free trial ended on {format_ist_date(end)}. "
                f"You can still view and print your evaluations. "
                f"To continue, email {settings.SUPPORT_EMAIL}."
            )
            assert chat_r.json()["reply"] == expected_exp
    finally:
        app.dependency_overrides.clear()


def test_me_plan_object_edges(monkeypatch):
    start = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=14)

    _, _, trial_uid = asyncio.run(
        _create_user_and_company(
            plan="trial",
            trial_started_at=start,
            trial_ends_at=end,
            evaluation_limit=5,
            evaluations_used=2,
        )
    )
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(trial_uid)):
        monkeypatch.setattr(clock, "get_utc_now", lambda: start)
        p = client.get("/api/me", headers={"Authorization": "Bearer tok"}).json()["plan"]
        assert p["plan"] == "trial"
        assert p["days_left"] == 14
        assert p["evaluations_used"] == 2
        assert p["evaluation_limit"] == 5
        assert p["limit_resets_at"] is None

        monkeypatch.setattr(clock, "get_utc_now", lambda: end - timedelta(seconds=1))
        assert client.get("/api/me", headers={"Authorization": "Bearer tok"}).json()["plan"]["days_left"] == 1

        monkeypatch.setattr(clock, "get_utc_now", lambda: end)
        assert client.get("/api/me", headers={"Authorization": "Bearer tok"}).json()["plan"]["days_left"] == 0

        monkeypatch.setattr(clock, "get_utc_now", lambda: end + timedelta(days=2))
        assert client.get("/api/me", headers={"Authorization": "Bearer tok"}).json()["plan"]["days_left"] == 0

    _, _, internal_uid = asyncio.run(_create_user_and_company(plan="internal", evaluation_limit=None))
    with patch("firebase_admin.auth.verify_id_token", return_value=_token(internal_uid)):
        p_int = client.get("/api/me", headers={"Authorization": "Bearer tok"}).json()["plan"]
        assert p_int["plan"] == "internal"
        assert p_int["days_left"] is None
        assert p_int["trial_ends_at"] is None
        assert p_int["limit_resets_at"] is None


def test_claim_endpoint(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    # Unauthenticated -> 401
    assert client.post(f"/api/trial-enquiries/{uuid.uuid4()}/claim").status_code == 401

    user1_id, comp1_id, uid1 = asyncio.run(_create_user_and_company(plan="trial"))
    _, comp2_id, uid2 = asyncio.run(_create_user_and_company(plan="trial"))

    async def _create_lead() -> uuid.UUID:
        async with async_session() as s:
            lead = TrialLead(
                full_name="Test Lead",
                company_name="Lead Co",
                email="lead@example.com",
                phone="+91 9820012345",
                designation="Head",
                country="india",
                evaluation_area="housekeeping",
                consent_at=fixed_now,
                consent_version="2026-12-01",
            )
            s.add(lead)
            await s.commit()
            return lead.id

    lead_id = asyncio.run(_create_lead())

    with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid1)):
        # Not a UUID -> 204
        assert client.post("/api/trial-enquiries/not-a-uuid/claim", headers={"Authorization": "Bearer tok"}).status_code == 204
        # Valid lead -> 204, linked, 1 event
        assert client.post(f"/api/trial-enquiries/{lead_id}/claim", headers={"Authorization": "Bearer tok"}).status_code == 204
        # Same company again -> 204, no second event
        assert client.post(f"/api/trial-enquiries/{lead_id}/claim", headers={"Authorization": "Bearer tok"}).status_code == 204

    with patch("firebase_admin.auth.verify_id_token", return_value=_token(uid2)):
        # Other company -> 204, no change
        assert client.post(f"/api/trial-enquiries/{lead_id}/claim", headers={"Authorization": "Bearer tok"}).status_code == 204

    async def _verify() -> None:
        async with async_session() as s:
            lead = await s.get(TrialLead, lead_id)
            assert lead is not None
            assert lead.claimed_company_id == comp1_id
            assert lead.claimed_user_id == user1_id
            assert lead.claimed_at == fixed_now

            events = (
                await s.execute(
                    select(FunnelEvent).where(
                        FunnelEvent.lead_id == lead_id,
                        FunnelEvent.event_type == "signup_completed",
                    )
                )
            ).scalars().all()
            assert len(events) == 1
            assert events[0].company_id == comp1_id

    asyncio.run(_verify())


@pytest.mark.asyncio
async def test_first_evaluation_completed_recorded_once_per_company(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    user_id, comp_id, _ = await _create_user_and_company(plan="trial")

    async with async_session() as s:
        lead = TrialLead(
            full_name="Lead Name",
            company_name="Lead Co",
            email="lead2@example.com",
            phone="+91 9820012345",
            designation="Head",
            country="india",
            evaluation_area="housekeeping",
            consent_at=fixed_now,
            consent_version="2026-12-01",
            claimed_company_id=comp_id,
            claimed_user_id=user_id,
            claimed_at=fixed_now,
        )
        s.add(lead)
        await s.commit()
        lead_id = lead.id

        async def _setup_eval(title: str) -> tuple[uuid.UUID, uuid.UUID]:
            ev = Evaluation(
                id=uuid.uuid4(),
                user_id=user_id,
                title=title,
                category="Housekeeping",
                status="requirements_review",
                criteria_snapshot=[
                    {"key": "cost", "kind": "builtin", "name": "Cost", "guidance": "Cost", "weight": 100}
                ],
            )
            s.add(ev)
            await s.flush()
            v1 = Vendor(id=uuid.uuid4(), evaluation_id=ev.id, name="V1", position=0)
            v2 = Vendor(id=uuid.uuid4(), evaluation_id=ev.id, name="V2", position=1)
            s.add_all([v1, v2])
            await s.flush()
            req = Requirement(
                id=uuid.uuid4(),
                evaluation_id=ev.id,
                code="REQ-1",
                text="Daily cleaning of lobby",
                acceptance="Daily cleaning",
                mandatory=True,
                category="Scope",
                origin="extracted",
                position=0,
            )
            s.add(req)
            for v in (v1, v2):
                d = Document(
                    id=uuid.uuid4(),
                    evaluation_id=ev.id,
                    vendor_id=v.id,
                    kind="proposal",
                    filename=f"{v.name}.pdf",
                    storage_key=f"{v.name}.pdf",
                    mime="application/pdf",
                    size_bytes=100,
                    status="ready",
                )
                s.add(d)
                await s.flush()
                from app.models.evaluation import DocumentPage

                s.add(
                    DocumentPage(
                        id=uuid.uuid4(),
                        document_id=d.id,
                        page_number=1,
                        text="Daily cleaning of lobby included",
                    )
                )
            job = AnalysisJob(
                id=uuid.uuid4(),
                evaluation_id=ev.id,
                kind="analyse",
                status="queued",
                step_label="Queued",
            )
            s.add(job)
            await s.commit()
            return ev.id, job.id

        ev1_id, job1_id = await _setup_eval("Eval 1")
        ev2_id, job2_id = await _setup_eval("Eval 2")

    fake_gemini = FakeGeminiClient()
    await _run_analyse(job1_id, ev1_id, session_factory=async_session, gemini_client_factory=lambda: fake_gemini)
    await _run_analyse(job2_id, ev2_id, session_factory=async_session, gemini_client_factory=lambda: fake_gemini)

    async with async_session() as s:
        events = (
            await s.execute(
                select(FunnelEvent).where(
                    FunnelEvent.company_id == comp_id,
                    FunnelEvent.event_type == "first_evaluation_completed",
                )
            )
        ).scalars().all()
        assert len(events) == 1
        assert events[0].lead_id == lead_id
