"""Persist multi-project missions and interactive project subagents."""

from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "missions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("goal", sa.Text, nullable=False, server_default=""),
        sa.Column("contract", sa.Text, nullable=False, server_default=""),
        sa.Column("shared_notes", sa.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("created_at", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.Integer, nullable=False),
    )
    op.create_index("ix_missions_status", "missions", ["status"])

    op.create_table(
        "mission_agents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "mission_id",
            sa.String(36),
            sa.ForeignKey("missions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project", sa.String(200), nullable=False),
        sa.Column("role", sa.String(24), nullable=False, server_default="implementer"),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("instruction", sa.Text, nullable=False, server_default=""),
        sa.Column("workflow_id", sa.String(36), nullable=True),
        sa.Column("conversation_id", sa.String(36), nullable=True),
        sa.Column("verify_conversation_id", sa.String(36), nullable=True),
        sa.Column("last_verify", sa.JSON, nullable=True),
        sa.Column("created_at", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.Integer, nullable=False),
    )
    op.create_index("ix_mission_agents_mission_id", "mission_agents", ["mission_id"])
    op.create_index("ix_mission_agents_project", "mission_agents", ["project"])


def downgrade() -> None:
    op.drop_index("ix_mission_agents_project", table_name="mission_agents")
    op.drop_index("ix_mission_agents_mission_id", table_name="mission_agents")
    op.drop_table("mission_agents")
    op.drop_index("ix_missions_status", table_name="missions")
    op.drop_table("missions")
