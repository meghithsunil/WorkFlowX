"""Phase 6 sequential workflow behavior under actual MySQL/InnoDB sessions."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError

pytestmark = pytest.mark.phase6_mysql_integration


def _submit(case, sessions):
    from app.modules.requests.lifecycle import submit_request

    with sessions() as db:
        organization, membership, actor = case.actor(db, "requester")
        return submit_request(
            db, organization=organization, membership=membership,
            actor=actor, request_id=case.request_id,
        )


def _task_and_state(sessions, case):
    from app.modules.workflows.models import ApprovalTask, WorkflowRun, WorkflowStep

    with sessions() as db:
        run = db.scalar(select(WorkflowRun).where(
            WorkflowRun.organization_id == case.organization_id,
            WorkflowRun.request_id == case.request_id,
        ))
        tasks = list(db.scalars(
            select(ApprovalTask)
            .join(
                WorkflowStep,
                (WorkflowStep.organization_id == ApprovalTask.organization_id)
                & (WorkflowStep.workflow_version_id == ApprovalTask.workflow_version_id)
                & (WorkflowStep.id == ApprovalTask.step_id),
            )
            .where(ApprovalTask.organization_id == case.organization_id,
                   ApprovalTask.workflow_run_id == run.id)
            .order_by(WorkflowStep.sequence_number, ApprovalTask.id)
        ).all())
        return run.id, run.state, [(task.id, task.status) for task in tasks]


def _approve_worker(case, sessions, connection_id, member, barrier=None):
    from app.modules.workflows.service import WorkflowServiceError, approve_task

    with sessions() as db:
        physical_id = connection_id(db)
        if barrier is not None:
            barrier.wait(timeout=30)
        organization, membership, actor = case.actor(db, member)
        task_id = _task_and_state(sessions, case)[2][0][0]
        try:
            task = approve_task(
                db, organization=organization, membership=membership,
                actor=actor, task_id=task_id,
            )
            return physical_id, ("ok", task.status)
        except WorkflowServiceError as exc:
            db.rollback()
            return physical_id, ("error", exc.status_code)


def test_mysql_sequential_approval_advances_and_completes_workflow(
    phase6_mysql_sessions, phase6_connection_id_checker, workflow_case_factory
):
    from app.modules.requests.models import BusinessRequest
    from app.modules.workflows.models import ApprovalDecision, WorkflowHistory, WorkflowRun

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db, two_steps=True)
    _submit(case, sessions)

    first_task_id = _task_and_state(sessions, case)[2][0][0]
    with sessions() as db:
        first_connection = phase6_connection_id_checker(db)
        organization, membership, actor = case.actor(db, "approver1")
        first = __import__("app.modules.workflows.service", fromlist=["approve_task"]).approve_task(
            db, organization=organization, membership=membership,
            actor=actor, task_id=first_task_id,
        )
        assert first.status == "APPROVED"

    _run_id, state, tasks = _task_and_state(sessions, case)
    assert state == "ACTIVE"
    assert len(tasks) == 2
    assert tasks[1][1] == "PENDING"
    with sessions() as _pinned_pool_conn, sessions() as db:
        _pinned_pool_conn.connection()
        second_connection = phase6_connection_id_checker(db)
        organization, membership, actor = case.actor(db, "finance")
        from app.modules.workflows.service import approve_task
        final = approve_task(
            db, organization=organization, membership=membership,
            actor=actor, task_id=tasks[1][0],
        )
        assert final.status == "APPROVED"
    assert first_connection != second_connection

    with sessions() as db:
        request = db.get(BusinessRequest, case.request_id)
        run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == case.request_id))
        decisions = list(db.scalars(
            select(ApprovalDecision).where(ApprovalDecision.organization_id == case.organization_id)
            .order_by(ApprovalDecision.decided_at)
        ).all())
        events = list(db.scalars(
            select(WorkflowHistory).where(WorkflowHistory.workflow_run_id == run.id)
            .order_by(WorkflowHistory.sequence_number)
        ).all())
        assert request.status == "APPROVED" and run.state == "APPROVED"
        assert [item.decision for item in decisions] == ["APPROVED", "APPROVED"]
        assert [item.sequence_number for item in events] == list(range(1, len(events) + 1))
        assert [item.event_type for item in events] == [
            "RUN_CREATED", "TASK_CREATED", "APPROVED", "TASK_CREATED", "APPROVED", "COMPLETED",
        ]


def test_mysql_two_concurrent_approval_decisions_create_one_decision(
    phase6_mysql_sessions, phase6_connection_id_checker, workflow_case_factory
):
    from app.modules.workflows.models import ApprovalDecision, ApprovalTask

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db, approver_count=2)
    _submit(case, sessions)
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_approve_worker, case, sessions, phase6_connection_id_checker,
                        f"approver{index}", barrier)
            for index in (1, 2)
        ]
        results = [future.result(timeout=90) for future in futures]
    assert results[0][0] != results[1][0], "Workers did not use separate MySQL connections."
    assert sum(status[0] == "ok" for _, status in results) == 1
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ApprovalDecision).where(
            ApprovalDecision.organization_id == case.organization_id
        )) == 1
        assert db.scalar(select(ApprovalTask.status).where(
            ApprovalTask.organization_id == case.organization_id
        )) == "APPROVED"


def test_mysql_approval_racing_with_withdrawal_serializes_request_and_task_state(
    phase6_mysql_sessions, phase6_connection_id_checker, workflow_case_factory
):
    from app.modules.requests.lifecycle import RequestLifecycleError, withdraw_request
    from app.modules.requests.models import BusinessRequest
    from app.modules.workflows.models import ApprovalDecision, ApprovalTask, WorkflowRun
    from app.modules.workflows.service import WorkflowServiceError, approve_task

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db, two_steps=True)
    _submit(case, sessions)
    task_id = _task_and_state(sessions, case)[2][0][0]
    barrier = threading.Barrier(2)

    def decide():
        with sessions() as db:
            connection_id = phase6_connection_id_checker(db)
            barrier.wait(timeout=30)
            organization, membership, actor = case.actor(db, "approver1")
            try:
                result = approve_task(db, organization=organization, membership=membership,
                                      actor=actor, task_id=task_id)
                return connection_id, ("ok", result.status)
            except WorkflowServiceError as exc:
                db.rollback()
                return connection_id, ("error", exc.status_code)

    def withdraw():
        with sessions() as db:
            connection_id = phase6_connection_id_checker(db)
            barrier.wait(timeout=30)
            organization, membership, actor = case.actor(db, "requester")
            try:
                result = withdraw_request(db, organization=organization, membership=membership,
                                          actor=actor, request_id=case.request_id)
                return connection_id, ("ok", result.status)
            except RequestLifecycleError as exc:
                db.rollback()
                return connection_id, ("error", exc.status_code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        approval_future = pool.submit(decide)
        withdrawal_future = pool.submit(withdraw)
        approval, withdrawal = approval_future.result(timeout=90), withdrawal_future.result(timeout=90)
    assert approval[0] != withdrawal[0], "Workers did not use separate MySQL connections."

    with sessions() as db:
        request = db.get(BusinessRequest, case.request_id)
        run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == case.request_id))
        statuses = list(db.scalars(select(ApprovalTask.status).where(
            ApprovalTask.workflow_run_id == run.id
        )).all())
        decisions = list(db.scalars(select(ApprovalDecision).where(
            ApprovalDecision.organization_id == case.organization_id
        )).all())
        assert withdrawal[1] == ("ok", "WITHDRAWN")
        assert request.status == "WITHDRAWN" and run.state == "CANCELLED"
        assert statuses.count("PENDING") == 0
        if approval[1][0] == "ok":
            assert len(decisions) == 1 and decisions[0].decision == "APPROVED"
            assert "APPROVED" in statuses and "CANCELLED" in statuses
        else:
            assert approval[1][0] == "error"
            assert decisions == []
            assert statuses == ["CANCELLED"]


def test_mysql_permission_revocation_committed_before_decision_read_denies_candidate(
    phase6_mysql_sessions, phase6_connection_id_checker, workflow_case_factory
):
    """Pause before the eligibility locking read, commit a revocation, then continue."""
    from sqlalchemy import event

    from app.modules.access.models import MembershipRole, Permission, role_permissions
    from app.modules.workflows.models import ApprovalDecision, ApprovalTask
    from app.modules.workflows.service import WorkflowServiceError, approve_task

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db)
    _submit(case, sessions)
    task_id = _task_and_state(sessions, case)[2][0][0]
    query_paused, revoke_committed = threading.Event(), threading.Event()
    worker_ids: dict[str, int] = {}
    listener_fired = threading.Event()

    def pause_approver_before_current_permission_read(connection, cursor, statement, parameters, context, executemany):
        if (
            connection.info.get("phase6_worker") == "approver"
            and "role_permissions" in statement.casefold()
            and not listener_fired.is_set()
        ):
            listener_fired.set()
            query_paused.set()
            if not revoke_committed.wait(timeout=30):
                raise TimeoutError("Timed out waiting for permission revocation commit.")

    event.listen(sessions.kw["bind"], "before_cursor_execute", pause_approver_before_current_permission_read)

    def approver():
        with sessions() as db:
            db.connection().info["phase6_worker"] = "approver"
            worker_ids["approver"] = phase6_connection_id_checker(db)
            organization, membership, actor = case.actor(db, "approver1")
            try:
                return approve_task(db, organization=organization, membership=membership,
                                    actor=actor, task_id=task_id)
            except WorkflowServiceError as exc:
                db.rollback()
                return exc.status_code

    def revoke():
        try:
            assert query_paused.wait(timeout=30), "Approval did not reach the permission revalidation read."
            with sessions() as db:
                worker_ids["revoker"] = phase6_connection_id_checker(db)
                role_id = db.scalar(select(MembershipRole.role_id).where(
                    MembershipRole.organization_id == case.organization_id,
                    MembershipRole.membership_id == case.department_approver_ids[0],
                ))
                permission_id = db.scalar(select(Permission.id).where(
                    Permission.code == "approvals.approve.department"
                ))
                db.execute(delete(role_permissions).where(
                    role_permissions.c.role_id == role_id,
                    role_permissions.c.permission_id == permission_id,
                ))
                db.commit()
        finally:
            revoke_committed.set()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            decision_future = pool.submit(approver)
            revoke_future = pool.submit(revoke)
            result = decision_future.result(timeout=90)
            revoke_future.result(timeout=90)
    finally:
        event.remove(sessions.kw["bind"], "before_cursor_execute", pause_approver_before_current_permission_read)

    assert worker_ids["approver"] != worker_ids["revoker"]
    assert result == 403
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ApprovalDecision).where(
            ApprovalDecision.organization_id == case.organization_id,
            ApprovalDecision.task_id == task_id,
        )) == 0
        assert db.scalar(select(ApprovalTask.status).where(
            ApprovalTask.organization_id == case.organization_id,
            ApprovalTask.id == task_id,
        )) == "PENDING"


def test_mysql_approval_transaction_failure_rolls_back_decision_and_status(
    phase6_mysql_sessions, workflow_case_factory, monkeypatch
):
    from app.modules.requests.models import BusinessRequest
    from app.modules.workflows import service as workflow_service
    from app.modules.workflows.models import ApprovalDecision, ApprovalTask, WorkflowRun

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db)
    _submit(case, sessions)
    task_id = _task_and_state(sessions, case)[2][0][0]

    def fail_audit(*args, **kwargs):
        raise RuntimeError("injected integration rollback")

    monkeypatch.setattr(workflow_service, "_record_audit", fail_audit)
    with sessions() as db:
        organization, membership, actor = case.actor(db, "approver1")
        with pytest.raises(RuntimeError, match="injected integration rollback"):
            workflow_service.approve_task(
                db, organization=organization, membership=membership,
                actor=actor, task_id=task_id,
            )
    with sessions() as db:
        task = db.get(ApprovalTask, task_id)
        request = db.get(BusinessRequest, case.request_id)
        run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == case.request_id))
        assert task.status == "PENDING"
        assert request.status == "SUBMITTED" and run.state == "ACTIVE"
        assert db.scalar(select(func.count()).select_from(ApprovalDecision).where(
            ApprovalDecision.organization_id == case.organization_id,
            ApprovalDecision.task_id == task_id,
        )) == 0


def test_mysql_workflow_constraints_reject_duplicate_run_and_requester_candidate(
    phase6_mysql_sessions, workflow_case_factory
):
    from app.database.types import utc_now
    from app.modules.workflows.models import (
        ApprovalTaskCandidate, WorkflowRun,
    )

    sessions = phase6_mysql_sessions
    with sessions() as db:
        case = workflow_case_factory.create(db)
    _submit(case, sessions)

    with sessions() as db:
        existing = db.scalar(select(WorkflowRun).where(
            WorkflowRun.organization_id == case.organization_id,
            WorkflowRun.request_id == case.request_id,
        ))
        duplicate = WorkflowRun(
            organization_id=existing.organization_id,
            request_id=existing.request_id,
            requester_membership_id=existing.requester_membership_id,
            workflow_version_id=existing.workflow_version_id,
            state="ACTIVE", current_step_number=existing.current_step_number,
            started_at=utc_now(),
        )
        db.add(duplicate)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

    with sessions() as db:
        from app.modules.workflows.models import ApprovalTask
        task = db.scalar(select(ApprovalTask).where(
            ApprovalTask.organization_id == case.organization_id,
        ))
        invalid_snapshot = ApprovalTaskCandidate(
            organization_id=case.organization_id,
            task_id=task.id,
            membership_id=case.requester_membership_id,
            requester_membership_id=case.requester_membership_id,
        )
        db.add(invalid_snapshot)
        with pytest.raises((IntegrityError, OperationalError)) as exc_info:
            db.flush()
        if isinstance(exc_info.value, OperationalError):
            orig_args = getattr(exc_info.value.orig, "args", ())
            assert orig_args and orig_args[0] == 3819
            assert "ck_approval_candidate_not_requester" in str(exc_info.value)
        db.rollback()
        assert db.scalar(select(func.count()).select_from(WorkflowRun).where(
            WorkflowRun.request_id == case.request_id
        )) == 1
        assert db.scalar(select(func.count()).select_from(ApprovalTaskCandidate).where(
            ApprovalTaskCandidate.requester_membership_id == case.requester_membership_id,
            ApprovalTaskCandidate.membership_id == case.requester_membership_id,
        )) == 0
