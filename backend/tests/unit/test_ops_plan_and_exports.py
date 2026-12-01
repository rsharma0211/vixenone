import asyncio
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import io
import logging
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.cli.change_plan import main as change_plan_main
from app.cli.export_accounts_csv import main as export_accounts_main
from app.cli.export_leads_csv import main as export_leads_main
from app.core import clock
from app.core.database import async_session
from app.main import app
from app.models.company import Company
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.repositories.trial_lead_repo import TrialLeadRepository
from app.schemas.trial import format_reference
from app.schemas.user import UserRole
from app.services.plan_change_service import PlanChangeError, mark_internal

client = TestClient(app)


async def _seed_account(
    *,
    email: str,
    company_name: str | None = "Test Ops Co",
    plan: str = "trial",
    trial_ends_at: datetime | None = None,
    period_started_at: datetime | None = None,
    evaluation_limit: int | None = 5,
    evaluations_used: int = 0,
    evaluations_total: int = 0,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    uid = f"uid-ops-{uuid.uuid4().hex}"
    async with async_session() as s:
        comp = Company(
            id=uuid.uuid4(),
            name=company_name,
            plan=plan,
            plan_changed_at=clock.get_utc_now(),
            trial_started_at=clock.get_utc_now(),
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
            email=email,
            display_name="Ops User",
            role=UserRole.FACILITIES_MANAGER,
        )
        s.add(user)
        await s.commit()
        return comp.id, user.id, uid


async def _get_company(company_id: uuid.UUID) -> Company:
    async with async_session() as s:
        comp = await s.get(Company, company_id)
        assert comp is not None
        return comp


async def _get_events(company_id: uuid.UUID) -> list[FunnelEvent]:
    async with async_session() as s:
        res = await s.execute(
            select(FunnelEvent)
            .where(FunnelEvent.company_id == company_id)
            .order_by(FunnelEvent.created_at.asc(), FunnelEvent.id.asc())
        )
        return list(res.scalars().all())


def test_dry_run_prints_change_and_saves_nothing(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"dryrun-{uuid.uuid4().hex}@example.com"
    comp_id, _, _ = asyncio.run(
        _seed_account(
            email=email,
            company_name="DryRun Corp",
            plan="trial",
            trial_ends_at=fixed_now + timedelta(days=5),
            evaluation_limit=5,
            evaluations_used=3,
            evaluations_total=3,
        )
    )

    change_plan_main(["--email", f"  {email.upper()}  ", "--action", "mark-paid", "--limit", "25"])
    out = capsys.readouterr().out
    assert str(comp_id) in out
    assert "DryRun Corp" in out
    assert "Dry run (no changes saved)" in out
    assert "converted_to_paid" in out
    assert "25" in out

    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "trial"
    assert comp.evaluation_limit == 5
    assert comp.evaluations_used == 3
    assert asyncio.run(_get_events(comp_id)) == []


def test_mark_paid_from_trial_and_unblocks_create(monkeypatch, capsys, caplog):
    fixed_now = datetime(2026, 12, 15, 10, 30, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"paid-trial-{uuid.uuid4().hex}@example.com"
    comp_id, user_id, uid = asyncio.run(
        _seed_account(
            email=email,
            company_name="Secret Name Corp",
            plan="trial",
            trial_ends_at=fixed_now + timedelta(days=3),
            evaluation_limit=5,
            evaluations_used=5,
            evaluations_total=5,
        )
    )

    # Link a lead to this company (and an older one) to verify most recent lead is used
    async def _seed_leads() -> uuid.UUID:
        async with async_session() as s:
            older = TrialLead(
                full_name="Old Lead",
                company_name="Secret Name Corp",
                email=email,
                phone="+919999999999",
                designation="Manager",
                country="india",
                evaluation_area="housekeeping",
                consent_at=fixed_now - timedelta(days=2),
                consent_version="v1",
                claimed_company_id=comp_id,
                claimed_user_id=user_id,
                created_at=fixed_now - timedelta(days=2),
            )
            newer = TrialLead(
                full_name="New Lead",
                company_name="Secret Name Corp",
                email=email,
                phone="+919999999999",
                designation="Manager",
                country="india",
                evaluation_area="housekeeping",
                consent_at=fixed_now - timedelta(days=1),
                consent_version="v1",
                claimed_company_id=comp_id,
                claimed_user_id=user_id,
                created_at=fixed_now - timedelta(days=1),
            )
            s.add_all([older, newer])
            await s.commit()
            return newer.id

    newer_lead_id = asyncio.run(_seed_leads())

    # Before mark-paid, create is blocked by trial_evaluation_limit
    with patch("firebase_admin.auth.verify_id_token", return_value={"uid": uid, "email": email, "name": "Ops User"}):
        blocked = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer fake-token"},
            json={"title": "Blocked Eval", "category": "Housekeeping"},
        )
        assert blocked.status_code == 403
        assert blocked.json()["detail"]["code"] == "trial_evaluation_limit"

    captured_logs: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured_logs.append(self.format(record))

    handler = _ListHandler()
    handler.setLevel(logging.INFO)
    svc_logger = logging.getLogger("app.services.plan_change_service")
    cli_logger = logging.getLogger("app.cli.change_plan")
    prev_svc_level = svc_logger.level
    prev_cli_level = cli_logger.level
    prev_svc_disabled = svc_logger.disabled
    prev_cli_disabled = cli_logger.disabled
    svc_logger.disabled = False
    cli_logger.disabled = False
    svc_logger.setLevel(logging.INFO)
    cli_logger.setLevel(logging.INFO)
    svc_logger.addHandler(handler)
    cli_logger.addHandler(handler)
    try:
        with caplog.at_level(logging.INFO):
            change_plan_main(["--email", email, "--action", "mark-paid", "--limit", "20", "--apply"])
    finally:
        svc_logger.removeHandler(handler)
        cli_logger.removeHandler(handler)
        svc_logger.setLevel(prev_svc_level)
        cli_logger.setLevel(prev_cli_level)
        svc_logger.disabled = prev_svc_disabled
        cli_logger.disabled = prev_cli_disabled

    out = capsys.readouterr().out
    assert "Before:" in out
    assert "After:" in out

    # Logs must never contain email or company name
    all_logs = "\n".join(captured_logs) + "\n" + caplog.text
    assert email not in all_logs
    assert "Secret Name Corp" not in all_logs
    assert str(comp_id) in all_logs
    assert "mark-paid" in all_logs

    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "paid"
    assert comp.evaluation_limit == 20
    assert comp.evaluations_used == 0
    assert comp.evaluations_total == 5
    assert comp.period_started_at == datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert comp.plan_changed_at == fixed_now

    events = asyncio.run(_get_events(comp_id))
    assert len(events) == 1
    assert events[0].event_type == "converted_to_paid"
    assert events[0].lead_id == newer_lead_id

    # After mark-paid, create works again
    with patch("firebase_admin.auth.verify_id_token", return_value={"uid": uid, "email": email, "name": "Ops User"}):
        allowed = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer fake-token"},
            json={"title": "Unblocked Eval", "category": "Housekeeping"},
        )
        assert allowed.status_code == 201


def test_mark_paid_from_ended_and_quota_change_on_paid(monkeypatch):
    fixed_now = datetime(2026, 12, 18, 9, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"ended-{uuid.uuid4().hex}@example.com"
    comp_id, _, _ = asyncio.run(
        _seed_account(
            email=email,
            plan="ended",
            evaluation_limit=10,
            evaluations_used=4,
            evaluations_total=12,
        )
    )

    change_plan_main(["--email", email, "--action", "mark-paid", "--limit", "30", "--apply"])
    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "paid"
    assert comp.evaluation_limit == 30
    assert comp.evaluations_used == 0
    assert comp.period_started_at == datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)

    # Now simulate some usage and change quota on paid
    async def _bump_used() -> None:
        async with async_session() as s:
            c = await s.get(Company, comp_id)
            assert c is not None
            c.evaluations_used = 7
            await s.commit()

    asyncio.run(_bump_used())

    later_now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: later_now)

    change_plan_main(["--email", email, "--action", "mark-paid", "--limit", "50", "--apply"])
    comp2 = asyncio.run(_get_company(comp_id))
    assert comp2.plan == "paid"
    assert comp2.evaluation_limit == 50
    assert comp2.evaluations_used == 7
    assert comp2.period_started_at == datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert comp2.plan_changed_at == later_now

    events = asyncio.run(_get_events(comp_id))
    assert [e.event_type for e in events] == ["converted_to_paid", "quota_changed"]


def test_extend_trial_active_and_expired(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    # Active trial: old end + N days
    active_email = f"active-trial-{uuid.uuid4().hex}@example.com"
    active_end = fixed_now + timedelta(days=5)
    active_id, _, _ = asyncio.run(
        _seed_account(
            email=active_email,
            plan="trial",
            trial_ends_at=active_end,
            evaluations_used=2,
        )
    )
    change_plan_main(["--email", active_email, "--action", "extend-trial", "--days", "10", "--apply"])
    active_comp = asyncio.run(_get_company(active_id))
    assert active_comp.trial_ends_at == active_end + timedelta(days=10)
    assert active_comp.evaluations_used == 2
    assert active_comp.plan_changed_at == fixed_now
    assert [e.event_type for e in asyncio.run(_get_events(active_id))] == ["trial_extended"]

    # Expired trial: now + N days
    expired_email = f"expired-trial-{uuid.uuid4().hex}@example.com"
    expired_end = fixed_now - timedelta(days=4)
    expired_id, _, _ = asyncio.run(
        _seed_account(
            email=expired_email,
            plan="trial",
            trial_ends_at=expired_end,
            evaluations_used=3,
        )
    )
    change_plan_main(["--email", expired_email, "--action", "extend-trial", "--days", "7", "--apply"])
    expired_comp = asyncio.run(_get_company(expired_id))
    assert expired_comp.trial_ends_at == fixed_now + timedelta(days=7)
    assert expired_comp.evaluations_used == 3
    assert [e.event_type for e in asyncio.run(_get_events(expired_id))] == ["trial_extended"]


def test_end_paid_blocks_create_with_plan_ended(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 14, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"end-paid-{uuid.uuid4().hex}@example.com"
    comp_id, _, uid = asyncio.run(
        _seed_account(
            email=email,
            plan="paid",
            period_started_at=datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc),
            evaluation_limit=15,
            evaluations_used=4,
            evaluations_total=9,
        )
    )

    change_plan_main(["--email", email, "--action", "end-paid", "--apply"])
    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "ended"
    assert comp.evaluation_limit == 15
    assert comp.evaluations_used == 4
    assert comp.evaluations_total == 9
    assert comp.plan_changed_at == fixed_now
    assert [e.event_type for e in asyncio.run(_get_events(comp_id))] == ["paid_ended"]

    with patch("firebase_admin.auth.verify_id_token", return_value={"uid": uid, "email": email, "name": "Ops User"}):
        res = client.post(
            "/api/evaluations",
            headers={"Authorization": "Bearer fake-token"},
            json={"title": "After End", "category": "Housekeeping"},
        )
        assert res.status_code == 403
        assert res.json()["detail"]["code"] == "plan_ended"


def test_refusals_exit_1_and_no_change(capsys):
    # Unknown email
    with pytest.raises(SystemExit) as exc1:
        change_plan_main(["--email", "nobody@example.com", "--action", "mark-paid", "--limit", "10", "--apply"])
    assert exc1.value.code == 1
    assert "Refused:" in capsys.readouterr().out

    # Internal account
    internal_email = f"internal-{uuid.uuid4().hex}@example.com"
    internal_id, _, _ = asyncio.run(_seed_account(email=internal_email, plan="internal"))
    with pytest.raises(SystemExit) as exc2:
        change_plan_main(["--email", internal_email, "--action", "mark-paid", "--limit", "10", "--apply"])
    assert exc2.value.code == 1
    assert asyncio.run(_get_company(internal_id)).plan == "internal"

    # extend-trial on paid
    paid_email = f"paid-refuse-{uuid.uuid4().hex}@example.com"
    paid_id, _, _ = asyncio.run(_seed_account(email=paid_email, plan="paid", evaluation_limit=10))
    with pytest.raises(SystemExit) as exc3:
        change_plan_main(["--email", paid_email, "--action", "extend-trial", "--days", "5", "--apply"])
    assert exc3.value.code == 1
    assert "extend-trial needs plan trial; this account is paid" in capsys.readouterr().out
    assert asyncio.run(_get_company(paid_id)).plan == "paid"

    # end-paid on trial
    trial_email = f"trial-refuse-{uuid.uuid4().hex}@example.com"
    trial_id, _, _ = asyncio.run(_seed_account(email=trial_email, plan="trial"))
    with pytest.raises(SystemExit) as exc4:
        change_plan_main(["--email", trial_email, "--action", "end-paid", "--apply"])
    assert exc4.value.code == 1
    assert "end-paid needs plan paid; this account is trial" in capsys.readouterr().out
    assert asyncio.run(_get_company(trial_id)).plan == "trial"


@pytest.mark.parametrize(
    "argv",
    [
        ["--email", "a@example.com", "--action", "mark-paid"],
        ["--email", "a@example.com", "--action", "mark-paid", "--limit", "0"],
        ["--email", "a@example.com", "--action", "extend-trial", "--days", "0"],
        ["--email", "a@example.com", "--action", "extend-trial", "--days", "91"],
    ],
)
def test_bad_arguments_exit_2(argv):
    with pytest.raises(SystemExit) as exc:
        change_plan_main(argv)
    assert exc.value.code == 2


def test_event_insert_failure_rolls_back_plan_change(monkeypatch):
    fixed_now = datetime(2026, 12, 15, 15, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"rollback-{uuid.uuid4().hex}@example.com"
    comp_id, _, _ = asyncio.run(
        _seed_account(email=email, plan="trial", evaluation_limit=5, evaluations_used=2)
    )

    async def _fail_event(*args, **kwargs):
        raise RuntimeError("Simulated DB event insert failure")

    monkeypatch.setattr(TrialLeadRepository, "add_funnel_event", _fail_event)

    with pytest.raises(RuntimeError, match="Simulated DB event insert failure"):
        change_plan_main(["--email", email, "--action", "mark-paid", "--limit", "20", "--apply"])

    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "trial"
    assert comp.evaluation_limit == 5
    assert comp.evaluations_used == 2
    assert asyncio.run(_get_events(comp_id)) == []


def test_export_leads_csv_and_safety(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    async def _seed() -> tuple[str, str, str, str]:
        async with async_session() as s:
            # 1. Unlinked lead with formula-like name and + phone
            lead_unlinked = TrialLead(
                full_name="=cmd|' /C calc'!A0",
                company_name="@EvilCorp",
                email=f"unlinked-{uuid.uuid4().hex}@example.com",
                phone="+919876543210",
                designation="-Admin",
                country="india",
                evaluation_area="housekeeping",
                client_ip="1.2.3.4",
                consent_at=fixed_now,
                consent_version="v1",
                notification_status="sent",
                created_at=fixed_now,
            )
            s.add(lead_unlinked)
            await s.flush()
            s.add(
                FunnelEvent(
                    event_type="enquiry_submitted",
                    lead_id=lead_unlinked.id,
                    created_at=fixed_now,
                )
            )

            # 2. Linked lead at first_evaluation_completed (highest stage rule: later timestamp has signup_completed, earlier has first_evaluation_completed)
            comp_eval = Company(
                id=uuid.uuid4(),
                name="Eval Co",
                plan="trial",
                evaluations_total=2,
            )
            s.add(comp_eval)
            await s.flush()
            lead_eval = TrialLead(
                full_name="Eval Lead",
                company_name="Eval Co",
                email=f"eval-{uuid.uuid4().hex}@example.com",
                phone="+919800000001",
                designation="Ops",
                country="india",
                evaluation_area="security",
                consent_at=fixed_now,
                consent_version="v1",
                notification_status="sent",
                claimed_company_id=comp_eval.id,
                created_at=fixed_now,
            )
            s.add(lead_eval)
            await s.flush()
            s.add_all(
                [
                    FunnelEvent(
                        event_type="first_evaluation_completed",
                        company_id=comp_eval.id,
                        created_at=fixed_now + timedelta(hours=1),
                    ),
                    FunnelEvent(
                        event_type="signup_completed",
                        lead_id=lead_eval.id,
                        company_id=comp_eval.id,
                        created_at=fixed_now + timedelta(hours=2),
                    ),
                ]
            )

            # 3. Linked lead at converted_to_paid
            comp_paid = Company(
                id=uuid.uuid4(),
                name="Paid Co",
                plan="paid",
                evaluations_total=7,
            )
            s.add(comp_paid)
            await s.flush()
            lead_paid = TrialLead(
                full_name="Paid Lead",
                company_name="Paid Co",
                email=f"paid-{uuid.uuid4().hex}@example.com",
                phone="+919800000002",
                designation="VP",
                country="uae",
                evaluation_area="maintenance",
                consent_at=fixed_now,
                consent_version="v1",
                notification_status="pending",
                claimed_company_id=comp_paid.id,
                created_at=fixed_now,
            )
            s.add(lead_paid)
            await s.flush()
            s.add_all(
                [
                    FunnelEvent(
                        event_type="converted_to_paid",
                        company_id=comp_paid.id,
                        created_at=fixed_now + timedelta(hours=1),
                    ),
                    FunnelEvent(
                        event_type="paid_ended",
                        company_id=comp_paid.id,
                        created_at=fixed_now + timedelta(hours=2),
                    ),
                ]
            )
            await s.commit()
            return (
                format_reference(lead_unlinked.reference_number),
                format_reference(lead_eval.reference_number),
                format_reference(lead_paid.reference_number),
                str(comp_paid.id),
            )

    ref_unlinked, ref_eval, ref_paid, comp_paid_id = asyncio.run(_seed())

    export_leads_main()
    raw_csv = capsys.readouterr().out
    parsed = list(csv.reader(io.StringIO(raw_csv)))

    assert parsed[0] == [
        "reference",
        "full_name",
        "company_name",
        "email",
        "phone",
        "designation",
        "country",
        "evaluation_area",
        "ip",
        "repeat_of_reference",
        "created_at",
        "email_status",
        "last_funnel_stage",
        "linked_account_id",
        "linked_account_plan",
        "linked_account_evaluations_total",
    ]

    by_ref = {row[0]: row for row in parsed[1:]}
    r1 = by_ref[ref_unlinked]
    assert r1[1] == "'=cmd|' /C calc'!A0"
    assert r1[2] == "'@EvilCorp"
    assert r1[4] == "+919876543210"
    assert r1[5] == "'-Admin"
    assert r1[12] == "enquiry_submitted"
    assert r1[13] == ""
    assert r1[14] == ""
    assert r1[15] == ""

    r2 = by_ref[ref_eval]
    assert r2[12] == "first_evaluation_completed"
    assert r2[14] == "trial"
    assert r2[15] == "2"

    r3 = by_ref[ref_paid]
    assert r3[12] == "converted_to_paid"
    assert r3[13] == comp_paid_id
    assert r3[14] == "paid"
    assert r3[15] == "7"


def test_export_accounts_csv_and_paid_reset_rule(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    async def _seed() -> uuid.UUID:
        async with async_session() as s:
            comp = Company(
                id=uuid.uuid4(),
                name="+FormulaCo",
                plan="paid",
                period_started_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
                evaluation_limit=20,
                evaluations_used=9,
                evaluations_total=14,
                plan_changed_at=datetime(2026, 11, 15, 0, 0, 0, tzinfo=timezone.utc),
            )
            s.add(comp)
            await s.flush()
            u1 = User(
                id=uuid.uuid4(),
                company_id=comp.id,
                firebase_uid=f"uid-csv-1-{uuid.uuid4().hex}",
                email="first@example.com",
                display_name="First",
                role=UserRole.FACILITIES_MANAGER,
                created_at=fixed_now - timedelta(days=2),
            )
            u2 = User(
                id=uuid.uuid4(),
                company_id=comp.id,
                firebase_uid=f"uid-csv-2-{uuid.uuid4().hex}",
                email="second@example.com",
                display_name="Second",
                role=UserRole.APPROVER,
                created_at=fixed_now - timedelta(days=1),
            )
            s.add_all([u1, u2])
            await s.commit()
            return comp.id

    comp_id = asyncio.run(_seed())

    export_accounts_main()
    raw_csv = capsys.readouterr().out
    parsed = list(csv.reader(io.StringIO(raw_csv)))

    assert parsed[0] == [
        "account_id",
        "company_name",
        "user_emails",
        "plan",
        "created_at",
        "trial_ends_at",
        "evaluations_used",
        "evaluation_limit",
        "evaluations_total",
        "plan_changed_at",
        "linked_lead_company_name",
    ]

    by_id = {row[0]: row for row in parsed[1:]}
    row = by_id[str(comp_id)]
    assert row[1] == "'+FormulaCo"
    assert row[2] == "first@example.com; second@example.com"
    assert row[3] == "paid"
    assert row[6] == "0"
    assert row[7] == "20"
    assert row[8] == "14"

    # Row remains untouched
    comp = asyncio.run(_get_company(comp_id))
    assert comp.evaluations_used == 9


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(
            ["--email", "a@example.com", "--action", "mark-internal", "--limit", "10"],
            id="mark_internal_with_limit",
        ),
        pytest.param(
            ["--email", "a@example.com", "--action", "mark-internal", "--days", "5"],
            id="mark_internal_with_days",
        ),
    ],
)
def test_mark_internal_bad_arguments_exit_2(argv):
    with pytest.raises(SystemExit) as exc:
        change_plan_main(argv)
    assert exc.value.code == 2


@contextmanager
def _capture_plan_change_logs(caplog):
    svc_logger = logging.getLogger("app.services.plan_change_service")
    prev_level = svc_logger.level
    prev_disabled = svc_logger.disabled
    prev_propagate = svc_logger.propagate
    svc_logger.disabled = False
    svc_logger.setLevel(logging.INFO)
    svc_logger.propagate = False
    svc_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger=svc_logger.name):
            yield
    finally:
        svc_logger.removeHandler(caplog.handler)
        svc_logger.propagate = prev_propagate
        svc_logger.setLevel(prev_level)
        svc_logger.disabled = prev_disabled


@pytest.mark.parametrize(
    "initial_plan,initial_limit,initial_trial_offset_days,initial_period_offset_days",
    [
        pytest.param("trial", 5, 10, None, id="from_trial"),
        pytest.param("paid", 25, -5, 0, id="from_paid"),
        pytest.param("ended", 25, -20, -35, id="from_ended"),
    ],
)
def test_mark_internal_from_allowed_plans(
    monkeypatch,
    caplog,
    initial_plan,
    initial_limit,
    initial_trial_offset_days,
    initial_period_offset_days,
):
    fixed_now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"mark-int-{initial_plan}-{uuid.uuid4().hex}@example.com"
    company_name = f"Staff Target {initial_plan} Co"
    trial_end = fixed_now + timedelta(days=initial_trial_offset_days)
    period_start = (
        fixed_now + timedelta(days=initial_period_offset_days)
        if initial_period_offset_days is not None
        else None
    )
    comp_id, _, _ = asyncio.run(
        _seed_account(
            email=email,
            company_name=company_name,
            plan=initial_plan,
            trial_ends_at=trial_end,
            period_started_at=period_start,
            evaluation_limit=initial_limit,
            evaluations_used=3,
            evaluations_total=7,
        )
    )
    before_comp = asyncio.run(_get_company(comp_id))

    async def _run_mark_internal():
        async with async_session() as s:
            return await mark_internal(s, email=email, apply=True)

    with _capture_plan_change_logs(caplog):
        result = asyncio.run(_run_mark_internal())

    assert result.applied is True
    assert result.action == "mark-internal"
    assert result.event_type is None

    after_comp = asyncio.run(_get_company(comp_id))
    assert after_comp.plan == "internal"
    assert after_comp.evaluation_limit is None
    assert after_comp.trial_ends_at is None
    assert after_comp.period_started_at is None
    assert after_comp.evaluations_used == 0
    assert after_comp.plan_changed_at == fixed_now
    assert after_comp.trial_started_at == before_comp.trial_started_at
    assert after_comp.evaluations_total == 7
    assert asyncio.run(_get_events(comp_id)) == []

    if initial_plan == "trial":
        applied_logs = [
            rec.getMessage()
            for rec in caplog.records
            if "plan_change_applied" in rec.getMessage()
        ]
        assert len(applied_logs) == 1
        assert "action=mark-internal" in applied_logs[0]
        assert str(comp_id) in applied_logs[0]
        all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert email not in all_logs
        assert company_name not in all_logs


def test_mark_internal_refuses_internal_account():
    email = f"already-int-{uuid.uuid4().hex}@example.com"
    comp_id, _, _ = asyncio.run(
        _seed_account(
            email=email,
            company_name="Already Internal Co",
            plan="internal",
            evaluation_limit=None,
            evaluations_used=1,
            evaluations_total=1,
        )
    )

    async def _run_mark_internal():
        async with async_session() as s:
            return await mark_internal(s, email=email, apply=True)

    with pytest.raises(PlanChangeError) as exc_info:
        asyncio.run(_run_mark_internal())
    assert exc_info.value.code == "internal_account"
    assert exc_info.value.status_code == 409

    comp = asyncio.run(_get_company(comp_id))
    assert comp.plan == "internal"
    assert comp.evaluations_used == 1
    assert asyncio.run(_get_events(comp_id)) == []


def test_mark_internal_preview_writes_nothing_and_logs(monkeypatch, caplog):
    fixed_now = datetime(2026, 12, 15, 13, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"preview-int-{uuid.uuid4().hex}@example.com"
    company_name = "Preview Staff Co"
    trial_end = fixed_now + timedelta(days=10)
    comp_id, _, _ = asyncio.run(
        _seed_account(
            email=email,
            company_name=company_name,
            plan="trial",
            trial_ends_at=trial_end,
            evaluation_limit=5,
            evaluations_used=2,
            evaluations_total=4,
        )
    )
    before_comp = asyncio.run(_get_company(comp_id))

    async def _run_preview():
        async with async_session() as s:
            return await mark_internal(s, email=email, apply=False)

    with _capture_plan_change_logs(caplog):
        result = asyncio.run(_run_preview())

    assert result.applied is False
    assert result.action == "mark-internal"
    assert result.event_type is None
    assert result.before.plan == "trial"
    assert result.before.evaluation_limit == 5
    assert result.after.plan == "internal"
    assert result.after.evaluation_limit is None
    assert result.after.trial_ends_at is None
    assert result.after.period_started_at is None
    assert result.after.evaluations_used == 0
    assert result.after.plan_changed_at == fixed_now
    assert result.after.evaluations_total == 4

    after_comp = asyncio.run(_get_company(comp_id))
    assert after_comp.plan == "trial"
    assert after_comp.evaluation_limit == 5
    assert after_comp.trial_ends_at == before_comp.trial_ends_at
    assert after_comp.evaluations_used == 2
    assert asyncio.run(_get_events(comp_id)) == []

    preview_logs = [
        rec.getMessage()
        for rec in caplog.records
        if "plan_change_preview" in rec.getMessage()
    ]
    assert len(preview_logs) == 1
    assert "action=mark-internal" in preview_logs[0]
    assert str(comp_id) in preview_logs[0]
    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert email not in all_logs
    assert company_name not in all_logs
