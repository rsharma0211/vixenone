import asyncio
from datetime import datetime, timedelta, timezone
import re
import uuid

import pytest
from sqlalchemy import select

from app.cli.change_plan import main as change_plan_main
from app.cli.export_accounts_csv import main as export_accounts_main
from app.cli.export_leads_csv import main as export_leads_main
from app.core import clock
from app.core.database import async_session
from app.models.company import Company
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.schemas.user import UserRole
from app.services import ops_output
from app.services.ops_output import BucketOutputError, write_ops_text_to_bucket
from app.services.storage import CloudStorageService, LocalStorageService


class _FakeBlob:
    def __init__(self, name: str, bucket: "_FakeBucket"):
        self.name = name
        self.bucket = bucket

    def upload_from_string(self, data: bytes, content_type: str | None = None) -> None:
        self.bucket.objects[self.name] = data
        self.bucket.content_types[self.name] = content_type


class _FakeBucket:
    def __init__(self, name: str):
        self.name = name
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str | None] = {}

    def blob(self, name: str) -> _FakeBlob:
        return _FakeBlob(name, self)


class _FakeStorageClient:
    def __init__(self) -> None:
        self.buckets: dict[str, _FakeBucket] = {}

    def bucket(self, name: str) -> _FakeBucket:
        if name not in self.buckets:
            self.buckets[name] = _FakeBucket(name)
        return self.buckets[name]


def _patch_fake_cloud_storage(monkeypatch, bucket_name: str = "ops-private-bucket") -> _FakeBucket:
    fake_client = _FakeStorageClient()
    storage = CloudStorageService(bucket_name=bucket_name, client=fake_client)
    monkeypatch.setattr(ops_output, "get_storage", lambda: storage)
    return fake_client.bucket(bucket_name)


class _FailingBlob:
    def __init__(self, exc: Exception):
        self._exc = exc

    def upload_from_string(self, data: bytes, content_type: str | None = None) -> None:
        raise self._exc


class _FailingBucket:
    def __init__(self, name: str, exc: Exception):
        self.name = name
        self._exc = exc

    def blob(self, name: str) -> _FailingBlob:
        return _FailingBlob(self._exc)


class _FailingStorageClient:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def bucket(self, name: str) -> _FailingBucket:
        return _FailingBucket(name, self._exc)


def _patch_failing_cloud_storage(
    monkeypatch,
    exc: Exception,
    bucket_name: str = "ops-private-bucket",
) -> None:
    fake_client = _FailingStorageClient(exc)
    storage = CloudStorageService(bucket_name=bucket_name, client=fake_client)
    monkeypatch.setattr(ops_output, "get_storage", lambda: storage)


def test_ops_output_helper_formats_and_content_types(monkeypatch):
    fixed_now = datetime(2026, 12, 1, 10, 20, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)
    bucket = _patch_fake_cloud_storage(monkeypatch, "vixenone-private")

    csv_res = asyncio.run(
        write_ops_text_to_bucket("export-leads", "a,b\n1,2\n", extension="csv")
    )
    assert csv_res.bucket_name == "vixenone-private"
    assert csv_res.content_type == "text/csv; charset=utf-8"
    assert re.fullmatch(
        r"ops-exports/export-leads/20261201T102030Z-[0-9a-f]{8}\.csv",
        csv_res.object_name,
    )
    assert bucket.objects[csv_res.object_name] == b"a,b\n1,2\n"
    assert bucket.content_types[csv_res.object_name] == "text/csv; charset=utf-8"

    txt_res = asyncio.run(
        write_ops_text_to_bucket("change-plan", "hello\n", extension="txt")
    )
    assert txt_res.content_type == "text/plain; charset=utf-8"
    assert re.fullmatch(
        r"ops-exports/change-plan/20261201T102030Z-[0-9a-f]{8}\.txt",
        txt_res.object_name,
    )
    assert bucket.objects[txt_res.object_name] == b"hello\n"
    assert bucket.content_types[txt_res.object_name] == "text/plain; charset=utf-8"


def test_ops_output_helper_refuses_non_cloud_storage(monkeypatch):
    monkeypatch.setattr(ops_output, "get_storage", lambda: LocalStorageService("/tmp/vixen_local_ops"))
    with pytest.raises(BucketOutputError, match=r"Bucket output needs cloud storage \(STORAGE_BACKEND=gcs\)\."):
        asyncio.run(write_ops_text_to_bucket("export-leads", "a,b\n", extension="csv"))


def test_export_leads_to_bucket_writes_csv_and_prints_one_line(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 1, 11, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    lead_email = f"bucket-lead-{uuid.uuid4().hex}@example.com"

    async def _seed() -> None:
        async with async_session() as s:
            s.add(
                TrialLead(
                    id=uuid.uuid4(),
                    full_name="Bucket Lead",
                    company_name="Bucket Lead Co",
                    email=lead_email,
                    phone="+919876543210",
                    designation="Admin",
                    country="india",
                    evaluation_area="housekeeping",
                    consent_at=fixed_now,
                    consent_version="v1",
                    notification_status="sent",
                )
            )
            await s.commit()

    asyncio.run(_seed())

    # Capture stdout baseline without --to-bucket
    export_leads_main([])
    expected_csv = capsys.readouterr().out.encode("utf-8")

    bucket = _patch_fake_cloud_storage(monkeypatch, "vixenone-private")
    export_leads_main(["--to-bucket"])
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line]
    assert len(lines) == 1
    match = re.fullmatch(
        r"Wrote (\d+) rows to gs://vixenone-private/(ops-exports/export-leads/20261201T110000Z-[0-9a-f]{8}\.csv)",
        lines[0],
    )
    assert match is not None
    row_count = int(match.group(1))
    assert row_count >= 1
    obj_name = match.group(2)
    assert bucket.objects[obj_name] == expected_csv
    assert bucket.content_types[obj_name] == "text/csv; charset=utf-8"
    assert lead_email not in captured.out
    assert "Bucket Lead Co" not in captured.out


def test_export_accounts_to_bucket_writes_csv_and_prints_one_line(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 1, 11, 5, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    acct_email = f"bucket-acct-{uuid.uuid4().hex}@example.com"

    async def _seed() -> None:
        async with async_session() as s:
            comp = Company(
                id=uuid.uuid4(),
                name="Bucket Account Co",
                plan="trial",
            )
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=acct_email,
                    display_name="Acct User",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()

    asyncio.run(_seed())

    export_accounts_main([])
    expected_csv = capsys.readouterr().out.encode("utf-8")

    bucket = _patch_fake_cloud_storage(monkeypatch, "vixenone-private")
    export_accounts_main(["--to-bucket"])
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line]
    assert len(lines) == 1
    match = re.fullmatch(
        r"Wrote (\d+) rows to gs://vixenone-private/(ops-exports/export-accounts/20261201T110500Z-[0-9a-f]{8}\.csv)",
        lines[0],
    )
    assert match is not None
    assert int(match.group(1)) >= 1
    obj_name = match.group(2)
    assert bucket.objects[obj_name] == expected_csv
    assert bucket.content_types[obj_name] == "text/csv; charset=utf-8"
    assert acct_email not in captured.out
    assert "Bucket Account Co" not in captured.out


def test_exports_to_bucket_refuse_local_backend_with_exit_2(monkeypatch, capsys):
    monkeypatch.setattr(ops_output, "get_storage", lambda: LocalStorageService("/tmp/vixen_local_ops"))

    for cli_main in (export_leads_main, export_accounts_main):
        with pytest.raises(SystemExit) as exc:
            cli_main(["--to-bucket"])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "Bucket output needs cloud storage (STORAGE_BACKEND=gcs)." in err


def test_change_plan_by_account_id_and_to_bucket(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email = f"acct-id-user-{uuid.uuid4().hex}@example.com"
    company_name = "Secret Housekeeping Pvt Ltd"

    async def _seed() -> uuid.UUID:
        async with async_session() as s:
            comp = Company(
                id=uuid.uuid4(),
                name=company_name,
                plan="trial",
                evaluation_limit=5,
                evaluations_used=1,
                evaluations_total=1,
            )
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=email,
                    display_name="User",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()
            return comp.id

    comp_id = asyncio.run(_seed())
    bucket = _patch_fake_cloud_storage(monkeypatch, "vixenone-private")

    # Dry run by account ID with --to-bucket
    change_plan_main(
        ["--account-id", str(comp_id), "--action", "mark-paid", "--limit", "30", "--to-bucket"]
    )
    out = capsys.readouterr().out
    assert str(comp_id) in out
    assert "mark-paid" in out
    assert "dry run" in out
    assert "converted_to_paid" in out
    assert email not in out
    assert company_name not in out
    match = re.search(
        r"Report written to gs://vixenone-private/(ops-exports/change-plan/20261201T120000Z-[0-9a-f]{8}\.txt)",
        out,
    )
    assert match is not None
    report_text = bucket.objects[match.group(1)].decode("utf-8")
    assert company_name in report_text
    assert str(comp_id) in report_text
    assert bucket.content_types[match.group(1)] == "text/plain; charset=utf-8"

    # Apply by account ID with --to-bucket
    change_plan_main(
        [
            "--account-id",
            str(comp_id),
            "--action",
            "mark-paid",
            "--limit",
            "30",
            "--apply",
            "--to-bucket",
        ]
    )
    applied_out = capsys.readouterr().out
    assert str(comp_id) in applied_out
    assert "mark-paid" in applied_out
    assert "applied" in applied_out
    assert "converted_to_paid" in applied_out
    assert email not in applied_out
    assert company_name not in applied_out


def test_change_plan_account_id_argument_validation():
    # Both --email and --account-id -> exit 2
    with pytest.raises(SystemExit) as exc_both:
        change_plan_main(
            [
                "--email",
                "a@example.com",
                "--account-id",
                str(uuid.uuid4()),
                "--action",
                "end-paid",
            ]
        )
    assert exc_both.value.code == 2

    # Neither --email nor --account-id -> exit 2
    with pytest.raises(SystemExit) as exc_neither:
        change_plan_main(["--action", "end-paid"])
    assert exc_neither.value.code == 2

    # Invalid UUID -> exit 2
    with pytest.raises(SystemExit) as exc_bad_uuid:
        change_plan_main(["--account-id", "not-a-uuid", "--action", "end-paid"])
    assert exc_bad_uuid.value.code == 2


def test_change_plan_to_bucket_refusal_hides_email_and_company(monkeypatch, capsys):
    _patch_fake_cloud_storage(monkeypatch, "vixenone-private")

    missing_email = "missing-person@example.com"
    with pytest.raises(SystemExit) as exc1:
        change_plan_main(
            ["--email", missing_email, "--action", "mark-paid", "--limit", "10", "--to-bucket"]
        )
    assert exc1.value.code == 1
    out1 = capsys.readouterr().out
    assert out1.startswith("Refused:")
    assert missing_email not in out1

    # Refusal by unknown account ID
    unknown_id = uuid.uuid4()
    with pytest.raises(SystemExit) as exc2:
        change_plan_main(
            ["--account-id", str(unknown_id), "--action", "mark-paid", "--limit", "10", "--to-bucket"]
        )
    assert exc2.value.code == 1
    out2 = capsys.readouterr().out
    assert out2.startswith("Refused:")
    assert str(unknown_id) in out2

    # Refusal for internal account and wrong plan by account ID
    internal_email = f"internal-id-{uuid.uuid4().hex}@example.com"
    internal_name = "Internal Secret Corp"

    async def _seed_internal() -> uuid.UUID:
        async with async_session() as s:
            comp = Company(id=uuid.uuid4(), name=internal_name, plan="internal")
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=internal_email,
                    display_name="Internal",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()
            return comp.id

    internal_id = asyncio.run(_seed_internal())
    with pytest.raises(SystemExit) as exc3:
        change_plan_main(
            ["--account-id", str(internal_id), "--action", "mark-paid", "--limit", "10", "--to-bucket"]
        )
    assert exc3.value.code == 1
    out3 = capsys.readouterr().out
    assert out3.startswith("Refused:")
    assert internal_email not in out3
    assert internal_name not in out3


def test_change_plan_apply_to_bucket_upload_failure(monkeypatch, capsys):
    email = f"apply-fail-{uuid.uuid4().hex}@example.com"
    company_name = "Apply Fail Facilities Pvt Ltd"

    async def _seed() -> uuid.UUID:
        async with async_session() as s:
            comp = Company(
                id=uuid.uuid4(),
                name=company_name,
                plan="trial",
                evaluation_limit=5,
                evaluations_used=0,
                evaluations_total=0,
            )
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=email,
                    display_name="Apply Fail User",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()
            return comp.id

    comp_id = asyncio.run(_seed())
    _patch_failing_cloud_storage(
        monkeypatch,
        RuntimeError(f"gcs timeout for {email} {company_name}"),
        bucket_name="vixenone-private",
    )

    with pytest.raises(SystemExit) as exc:
        change_plan_main(
            [
                "--account-id",
                str(comp_id),
                "--action",
                "mark-paid",
                "--limit",
                "30",
                "--apply",
                "--to-bucket",
            ]
        )
    assert exc.value.code == 3
    captured = capsys.readouterr()
    assert str(comp_id) in captured.out
    assert "mark-paid" in captured.out
    assert "applied" in captured.out
    assert "converted_to_paid" in captured.out
    assert "Report written to" not in captured.out
    assert (
        captured.err.strip()
        == "Report upload failed (RuntimeError). The change is applied. Do not run it again."
    )
    assert email not in captured.out
    assert email not in captured.err
    assert company_name not in captured.out
    assert company_name not in captured.err
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err

    async def _fetch_company() -> Company | None:
        async with async_session() as s:
            return await s.get(Company, comp_id)

    saved = asyncio.run(_fetch_company())
    assert saved is not None
    assert saved.plan == "paid"
    assert saved.evaluation_limit == 30


def test_change_plan_dry_run_to_bucket_upload_failure(monkeypatch, capsys):
    email = f"dry-fail-{uuid.uuid4().hex}@example.com"
    company_name = "Dry Run Fail Services Pvt Ltd"

    async def _seed() -> uuid.UUID:
        async with async_session() as s:
            comp = Company(
                id=uuid.uuid4(),
                name=company_name,
                plan="trial",
                evaluation_limit=5,
                evaluations_used=0,
                evaluations_total=0,
            )
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=email,
                    display_name="Dry Fail User",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()
            return comp.id

    comp_id = asyncio.run(_seed())
    _patch_failing_cloud_storage(
        monkeypatch,
        OSError(f"network down for {email}"),
        bucket_name="vixenone-private",
    )

    with pytest.raises(SystemExit) as exc:
        change_plan_main(
            [
                "--account-id",
                str(comp_id),
                "--action",
                "mark-paid",
                "--limit",
                "30",
                "--to-bucket",
            ]
        )
    assert exc.value.code == 3
    captured = capsys.readouterr()
    assert str(comp_id) in captured.out
    assert "mark-paid" in captured.out
    assert "dry run" in captured.out
    assert "Report written to" not in captured.out
    assert (
        captured.err.strip()
        == "Report upload failed (OSError). Dry run, nothing changed."
    )
    assert email not in captured.out
    assert email not in captured.err
    assert company_name not in captured.out
    assert company_name not in captured.err
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err

    async def _fetch_company() -> Company | None:
        async with async_session() as s:
            return await s.get(Company, comp_id)

    saved = asyncio.run(_fetch_company())
    assert saved is not None
    assert saved.plan == "trial"
    assert saved.evaluation_limit == 5


def test_exports_to_bucket_upload_failure_exit_2_no_csv_on_stdout(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 1, 12, 30, 0, tzinfo=timezone.utc)
    lead_email = f"fail-lead-{uuid.uuid4().hex}@example.com"
    lead_company = "Fail Export Lead Co"
    acct_email = f"fail-acct-{uuid.uuid4().hex}@example.com"
    acct_company = "Fail Export Account Co"

    async def _seed() -> None:
        async with async_session() as s:
            s.add(
                TrialLead(
                    id=uuid.uuid4(),
                    full_name="Fail Lead",
                    company_name=lead_company,
                    email=lead_email,
                    phone="+919876543210",
                    designation="Admin",
                    country="india",
                    evaluation_area="housekeeping",
                    consent_at=fixed_now,
                    consent_version="v1",
                    notification_status="sent",
                )
            )
            comp = Company(
                id=uuid.uuid4(),
                name=acct_company,
                plan="trial",
            )
            s.add(comp)
            await s.flush()
            s.add(
                User(
                    id=uuid.uuid4(),
                    company_id=comp.id,
                    firebase_uid=f"uid-{uuid.uuid4().hex}",
                    email=acct_email,
                    display_name="Fail Acct User",
                    role=UserRole.FACILITIES_MANAGER,
                )
            )
            await s.commit()

    asyncio.run(_seed())
    _patch_failing_cloud_storage(
        monkeypatch,
        RuntimeError("upload failed: secret-detail@example.com"),
        bucket_name="vixenone-private",
    )

    for cli_main, marker_email, marker_company in (
        (export_leads_main, lead_email, lead_company),
        (export_accounts_main, acct_email, acct_company),
    ):
        with pytest.raises(SystemExit) as exc:
            cli_main(["--to-bucket"])
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.strip() == "Bucket upload failed (RuntimeError)."
        assert "secret-detail@example.com" not in captured.err
        assert marker_email not in captured.out
        assert marker_company not in captured.out
        assert "Traceback" not in captured.err


def test_change_plan_mark_internal_cli_and_bucket(monkeypatch, capsys):
    fixed_now = datetime(2026, 12, 1, 12, 30, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "get_utc_now", lambda: fixed_now)

    email_1 = f"cli-int-1-{uuid.uuid4().hex}@example.com"
    email_2 = f"cli-int-2-{uuid.uuid4().hex}@example.com"
    company_1 = "CLI Internal One"
    company_2 = "CLI Internal Two"

    async def _seed() -> tuple[uuid.UUID, uuid.UUID]:
        async with async_session() as s:
            c1 = Company(
                id=uuid.uuid4(),
                name=company_1,
                plan="trial",
                trial_started_at=fixed_now - timedelta(days=2),
                trial_ends_at=fixed_now + timedelta(days=12),
                evaluation_limit=5,
                evaluations_used=1,
                evaluations_total=1,
            )
            c2 = Company(
                id=uuid.uuid4(),
                name=company_2,
                plan="paid",
                period_started_at=fixed_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
                evaluation_limit=20,
                evaluations_used=4,
                evaluations_total=9,
            )
            s.add_all([c1, c2])
            await s.flush()
            s.add_all(
                [
                    User(
                        id=uuid.uuid4(),
                        company_id=c1.id,
                        firebase_uid=f"uid-{uuid.uuid4().hex}",
                        email=email_1,
                        display_name="User One",
                        role=UserRole.FACILITIES_MANAGER,
                    ),
                    User(
                        id=uuid.uuid4(),
                        company_id=c2.id,
                        firebase_uid=f"uid-{uuid.uuid4().hex}",
                        email=email_2,
                        display_name="User Two",
                        role=UserRole.FACILITIES_MANAGER,
                    ),
                ]
            )
            await s.commit()
            return c1.id, c2.id

    comp_1_id, comp_2_id = asyncio.run(_seed())
    bucket = _patch_fake_cloud_storage(monkeypatch, "vixenone-private")

    # Dry run by email to stdout
    change_plan_main(["--email", email_1, "--action", "mark-internal"])
    dry_out = capsys.readouterr().out
    assert "action=mark-internal" in dry_out
    assert "event=-" in dry_out
    assert "trial end: -" in dry_out
    assert "evaluation limit: -" in dry_out

    # Apply by account ID with --to-bucket
    change_plan_main(
        [
            "--account-id",
            str(comp_2_id),
            "--action",
            "mark-internal",
            "--apply",
            "--to-bucket",
        ]
    )
    applied_out = capsys.readouterr().out
    assert str(comp_2_id) in applied_out
    assert "action=mark-internal" in applied_out
    assert "mode=applied" in applied_out
    assert "event=-" in applied_out
    assert email_2 not in applied_out
    assert company_2 not in applied_out

    match = re.search(
        r"Report written to gs://vixenone-private/(ops-exports/change-plan/[0-9TZ]+-[0-9a-f]{8}\.txt)",
        applied_out,
    )
    assert match is not None
    report_text = bucket.objects[match.group(1)].decode("utf-8")
    assert "action=mark-internal" in report_text
    assert "event=-" in report_text
    assert "trial end: -" in report_text
    assert "evaluation limit: -" in report_text

    async def _verify_db() -> tuple[Company, Company, int]:
        async with async_session() as s:
            c1_db = await s.get(Company, comp_1_id)
            c2_db = await s.get(Company, comp_2_id)
            assert c1_db is not None and c2_db is not None
            ev_res = await s.execute(
                select(FunnelEvent).where(FunnelEvent.company_id == comp_2_id)
            )
            return c1_db, c2_db, len(list(ev_res.scalars().all()))

    c1_db, c2_db, c2_events = asyncio.run(_verify_db())
    assert c1_db.plan == "trial"
    assert c2_db.plan == "internal"
    assert c2_db.evaluation_limit is None
    assert c2_db.evaluations_used == 0
    assert c2_db.evaluations_total == 9
    assert c2_events == 0
