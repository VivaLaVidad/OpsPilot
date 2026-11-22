"""Persist service-desk outcomes and enforce tenant-scoped ticket links."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_service_desk_outcomes_and_ticket_scope"
down_revision: str | None = "0003_service_desk_request"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("departments") as batch_op:
        batch_op.create_unique_constraint("uq_departments_id_tenant", ["id", "tenant_id"])

    with op.batch_alter_table("tickets") as batch_op:
        batch_op.create_unique_constraint("uq_tickets_id_tenant", ["id", "tenant_id"])
        batch_op.drop_constraint("fk_tickets_requester_id_users", type_="foreignkey")
        batch_op.drop_constraint("fk_tickets_department_id_departments", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_tickets_requester_tenant_users",
            "users",
            ["requester_id", "tenant_id"],
            ["id", "tenant_id"],
            ondelete="RESTRICT",
        )
        batch_op.create_foreign_key(
            "fk_tickets_department_tenant_departments",
            "departments",
            ["department_id", "tenant_id"],
            ["id", "tenant_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("workflow_executions") as batch_op:
        batch_op.drop_constraint("fk_workflow_executions_ticket_id_tickets", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_workflow_executions_ticket_tenant_tickets",
            "tickets",
            ["ticket_id", "tenant_id"],
            ["id", "tenant_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("service_desk_requests") as batch_op:
        batch_op.add_column(sa.Column("outcome", sa.String(length=40)))
        batch_op.add_column(sa.Column("result_text", sa.Text()))
        batch_op.add_column(sa.Column("ticket_id", sa.Uuid()))
        batch_op.add_column(sa.Column("completed_at", sa.DateTime(timezone=True)))

    # An earlier workflow may have completed before durable response storage existed.
    # Do not invent an answer or rerun its tools; mark it for explicit reconciliation.
    op.execute(
        sa.text(
            "UPDATE service_desk_requests "
            "SET outcome = 'NEEDS_RECONCILIATION', "
            "result_text = '历史请求缺少可恢复的业务答复，请由 IT 支持人员对账。' "
            "WHERE outcome IS NULL"
        )
    )

    with op.batch_alter_table("service_desk_requests") as batch_op:
        batch_op.create_check_constraint(
            "ck_service_desk_requests_result_fields_consistent",
            "(outcome IS NULL AND result_text IS NULL) OR "
            "(outcome IS NOT NULL AND result_text IS NOT NULL)",
        )
        batch_op.create_check_constraint(
            "ck_service_desk_requests_outcome_allowed",
            "outcome IS NULL OR outcome IN "
            "('ANSWERED', 'NEEDS_CLARIFICATION', 'TICKET_CREATED', 'PROCESSING', "
            "'NEEDS_RECONCILIATION', 'FAILED')",
        )
        batch_op.create_check_constraint(
            "ck_service_desk_requests_completion_time_matches_outcome",
            "(outcome IN ('PROCESSING', 'NEEDS_RECONCILIATION') AND completed_at IS NULL) OR "
            "(outcome NOT IN ('PROCESSING', 'NEEDS_RECONCILIATION') AND completed_at IS NOT NULL) "
            "OR outcome IS NULL",
        )
        batch_op.create_foreign_key(
            "fk_service_desk_requests_ticket_tenant_tickets",
            "tickets",
            ["ticket_id", "tenant_id"],
            ["id", "tenant_id"],
            ondelete="RESTRICT",
        )
        batch_op.create_index(
            "ix_service_desk_requests_tenant_outcome_created",
            ["tenant_id", "outcome", "created_at"],
        )


def downgrade() -> None:
    with op.batch_alter_table("service_desk_requests") as batch_op:
        batch_op.drop_index("ix_service_desk_requests_tenant_outcome_created")
        batch_op.drop_constraint(
            "fk_service_desk_requests_ticket_tenant_tickets", type_="foreignkey"
        )
        batch_op.drop_constraint(
            "ck_service_desk_requests_completion_time_matches_outcome", type_="check"
        )
        batch_op.drop_constraint("ck_service_desk_requests_outcome_allowed", type_="check")
        batch_op.drop_constraint("ck_service_desk_requests_result_fields_consistent", type_="check")
        batch_op.drop_column("completed_at")
        batch_op.drop_column("ticket_id")
        batch_op.drop_column("result_text")
        batch_op.drop_column("outcome")

    with op.batch_alter_table("workflow_executions") as batch_op:
        batch_op.drop_constraint("fk_workflow_executions_ticket_tenant_tickets", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_workflow_executions_ticket_id_tickets",
            "tickets",
            ["ticket_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    with op.batch_alter_table("tickets") as batch_op:
        batch_op.drop_constraint("fk_tickets_department_tenant_departments", type_="foreignkey")
        batch_op.drop_constraint("fk_tickets_requester_tenant_users", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_tickets_department_id_departments",
            "departments",
            ["department_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_foreign_key(
            "fk_tickets_requester_id_users",
            "users",
            ["requester_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.drop_constraint("uq_tickets_id_tenant", type_="unique")
    with op.batch_alter_table("departments") as batch_op:
        batch_op.drop_constraint("uq_departments_id_tenant", type_="unique")
