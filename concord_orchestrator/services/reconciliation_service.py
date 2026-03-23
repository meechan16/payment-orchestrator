from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.time import utc_now
from concord_orchestrator.db.models import PaymentRequest, ReconciliationRun
from concord_orchestrator.services.audit_service import AuditService


class ReconciliationService:
    def __init__(self, audit_service: AuditService) -> None:
        self.audit_service = audit_service

    async def reconcile_gateway_report(
        self,
        *,
        session: AsyncSession,
        gateway_name: str,
        report_date: str,
        gateway_records: Iterable[dict],
    ) -> ReconciliationRun:
        mismatches: list[dict] = []
        for record in gateway_records:
            internal = await session.scalar(
                select(PaymentRequest).where(
                    PaymentRequest.gateway_payment_id == record["gateway_payment_id"]
                )
            )
            if not internal:
                mismatches.append({"reason": "MISSING_INTERNAL", "record": record})
                continue
            if internal.amount_minor != record["amount_minor"] or internal.current_state != record["state"]:
                mismatches.append(
                    {
                        "reason": "MISMATCHED",
                        "record": record,
                        "internal": {
                            "payment_id": internal.id,
                            "amount_minor": internal.amount_minor,
                            "state": internal.current_state,
                        },
                    }
                )

        audit_path = self.audit_service.upload_json(
            key=f"reconciliation/{gateway_name}/{report_date}.json",
            payload={
                "gateway_name": gateway_name,
                "report_date": report_date,
                "mismatch_count": len(mismatches),
                "mismatches": mismatches,
            },
        )
        run = ReconciliationRun(
            gateway_name=gateway_name,
            report_date=report_date,
            status="COMPLETED" if not mismatches else "MISMATCHES_FOUND",
            summary={"mismatch_count": len(mismatches)},
            s3_audit_path=audit_path,
            created_at=utc_now(),
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)
        return run
