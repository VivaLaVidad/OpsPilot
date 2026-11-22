"""Create tenant-safe persisted service desk intake requests."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_service_desk_request"
down_revision: str | None = "0002_core_business_models"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.create_unique_constraint("uq_users_id_tenant", ["id", "tenant_id"])
    op.create_table(
        "service_desk_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("submitted_text", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("workflow_execution_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(submitted_text) BETWEEN 1 AND 4000 AND length(trim(submitted_text)) > 0",
            name=op.f("ck_service_desk_requests_submitted_text_length"),
        ),
        sa.CheckConstraint(
            "length(request_hash) = 64",
            name=op.f("ck_service_desk_requests_request_hash_sha256_length"),
        ),
        sa.ForeignKeyConstraint(
            ["requester_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name=op.f("fk_service_desk_requests_requester_tenant_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_execution_id", "tenant_id"],
            ["workflow_executions.id", "workflow_executions.tenant_id"],
            name=op.f("fk_service_desk_requests_workflow_tenant_executions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_desk_requests")),
        sa.UniqueConstraint(
            "tenant_id", "workflow_execution_id", name="uq_service_desk_request_workflow"
        ),
    )
    op.create_index(
        "ix_service_desk_requests_tenant_created",
        "service_desk_requests",
        ["tenant_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_service_desk_requests_tenant_created", table_name="service_desk_requests")
    op.drop_table("service_desk_requests")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("uq_users_id_tenant", type_="unique")
