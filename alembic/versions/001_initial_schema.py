# alembic/versions/001_initial_schema.py
# ─────────────────────────────────────────────────────────────────────────────
# Initial database schema migration.
#
# Creates all core tables:
# - raw_posts:     Crawled post storage (append-only)
# - hooks:         Extracted + classified hooks (core library)
# - hook_patterns: Weekly aggregated pattern statistics
# - crawl_runs:    Pipeline execution audit log
# - failed_crawls: Failed crawl attempt diagnostics
#
# Also enables the pgvector extension (required before hooks table creation).
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

# Alembic migration identifiers
revision: str  = "001"
down_revision  = None          # First migration — no parent
branch_labels  = None
depends_on     = None


def upgrade() -> None:
    """Apply the initial schema — creates all tables and indexes."""

    # ── Enable PostgreSQL extensions ──────────────────────────────────────────
    # pgvector: vector similarity search for hook embeddings
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # uuid-ossp: gen_random_uuid() for UUID primary keys
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')

    # ── raw_posts table ───────────────────────────────────────────────────────
    op.create_table(
        "raw_posts",

        # Primary key
        sa.Column("id",             UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()"), nullable=False),

        # Identity
        sa.Column("source_id",      sa.String(256),  nullable=False),
        sa.Column("platform",       sa.String(32),   nullable=False),
        sa.Column("url",            sa.String(2048), nullable=False),
        sa.Column("url_fingerprint", sa.String(64),  nullable=False, unique=True),

        # Content
        sa.Column("title",          sa.String(512),  nullable=False, server_default=""),
        sa.Column("body",           sa.Text(),       nullable=False, server_default=""),
        sa.Column("raw_html",       sa.Text(),       nullable=True),
        sa.Column("language",       sa.String(8),    nullable=False, server_default="en"),

        # Author
        sa.Column("author",         sa.String(256),  nullable=False, server_default=""),
        sa.Column("author_url",     sa.String(1024), nullable=True),

        # Engagement (flat columns)
        sa.Column("primary_metric",  sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("comment_count",   sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("share_count",     sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("view_count",      sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("engagement_ratio", sa.Float(),    nullable=False, server_default="0.0"),
        sa.Column("engagement_metrics", JSONB(),     nullable=False, server_default="{}"),

        # Timing
        sa.Column("published_at",   sa.DateTime(timezone=True), nullable=False),
        sa.Column("crawled_at",     sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        # Classification
        sa.Column("is_self_post",   sa.Boolean(),   nullable=False, server_default="true"),
        sa.Column("subreddit",      sa.String(128), nullable=True),
        sa.Column("tags",           JSONB(),         nullable=False, server_default="[]"),

        # Pipeline state
        sa.Column("processing_state", sa.String(32), nullable=False,
                  server_default="raw", index=True),
        sa.Column("crawl_run_id",   UUID(as_uuid=True), nullable=True),

        # Timestamps
        sa.Column("created_at",     sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at",     sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        comment=(
            "Stores all raw crawled posts. "
            "Append-only — never updated after initial write."
        ),
    )

    # raw_posts indexes
    op.create_index("ix_raw_posts_platform",
                    "raw_posts", ["platform"])
    op.create_index("ix_raw_posts_platform_state",
                    "raw_posts", ["platform", "processing_state"])
    op.create_index("ix_raw_posts_platform_crawled",
                    "raw_posts", ["platform", "crawled_at"])
    op.create_index("ix_raw_posts_primary_metric",
                    "raw_posts", ["primary_metric"])
    op.create_index(
        "ix_raw_posts_unprocessed",
        "raw_posts",
        ["processing_state", "crawled_at"],
        postgresql_where=sa.text("processing_state = 'raw'"),
    )

    # ── hooks table ───────────────────────────────────────────────────────────
    # NOTE: embedding column added in migration 002 (pgvector Vector type)
    op.create_table(
        "hooks",

        sa.Column("id",             UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()"), nullable=False),

        # Source reference
        sa.Column("raw_post_id",    UUID(as_uuid=True), nullable=False),
        sa.Column("crawl_run_id",   UUID(as_uuid=True), nullable=True),

        # Platform context
        sa.Column("platform",       sa.String(32),   nullable=False),
        sa.Column("post_url",       sa.String(2048), nullable=False),
        sa.Column("post_title",     sa.String(512),  nullable=False, server_default=""),
        sa.Column("author",         sa.String(256),  nullable=False, server_default=""),

        # Hook content
        sa.Column("hook_text",           sa.Text(),    nullable=False),
        sa.Column("hook_hash",           sa.String(64), nullable=False, unique=True),
        sa.Column("extraction_source",   sa.String(64), nullable=False,
                  server_default="body_sentence_1"),
        sa.Column("hook_signal_score",   sa.Float(),   nullable=False, server_default="0.0"),
        sa.Column("char_count",          sa.Integer(), nullable=False, server_default="0"),
        sa.Column("word_count",          sa.Integer(), nullable=False, server_default="0"),

        # Classification
        sa.Column("hook_type",             sa.String(64), nullable=True),
        sa.Column("emotional_trigger",     sa.String(64), nullable=True),
        sa.Column("value_promise",         sa.String(64), nullable=True),
        sa.Column("classifier_confidence", sa.Float(),    nullable=False, server_default="0.0"),
        sa.Column("classifier_reasoning",  sa.Text(),     nullable=True),

        # Virality
        sa.Column("virality_score",     sa.Float(), nullable=False,
                  server_default="0.0"),
        sa.Column("engagement_metrics", JSONB(),    nullable=False, server_default="{}"),

        # Timing
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("crawled_at",   sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("week_number",  sa.Integer(), nullable=False, server_default="0"),
        sa.Column("crawl_year",   sa.Integer(), nullable=False, server_default="0"),

        # Trend / cluster flags
        sa.Column("is_trending",  sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_emerging",  sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("cluster_id",   sa.String(64), nullable=True),

        # Soft delete
        sa.Column("is_deleted",   sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("deleted_at",   sa.DateTime(timezone=True), nullable=True),

        # Timestamps
        sa.Column("created_at",   sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at",   sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        comment=(
            "Core hook library table. "
            "One record per unique hook text. "
            "embedding column added in migration 002."
        ),
    )

    # hooks indexes
    op.create_index("ix_hooks_platform",        "hooks", ["platform"])
    op.create_index("ix_hooks_hook_type",        "hooks", ["hook_type"])
    op.create_index("ix_hooks_virality_score",   "hooks", ["virality_score"])
    op.create_index("ix_hooks_week_number",      "hooks", ["week_number"])
    op.create_index("ix_hooks_raw_post_id",      "hooks", ["raw_post_id"])
    op.create_index("ix_hooks_crawl_run_id",     "hooks", ["crawl_run_id"])
    op.create_index("ix_hooks_is_trending",      "hooks", ["is_trending"])
    op.create_index("ix_hooks_is_deleted",       "hooks", ["is_deleted"])
    op.create_index(
        "ix_hooks_platform_type_score",
        "hooks",
        ["platform", "hook_type", "virality_score"],
    )
    op.create_index(
        "ix_hooks_week_type",
        "hooks",
        ["week_number", "crawl_year", "hook_type"],
    )
    op.create_index(
        "ix_hooks_active",
        "hooks",
        ["platform", "hook_type", "virality_score"],
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_hooks_trending",
        "hooks",
        ["is_trending", "virality_score"],
        postgresql_where=sa.text("is_trending = true"),
    )

    # ── hook_patterns table ───────────────────────────────────────────────────
    op.create_table(
        "hook_patterns",

        sa.Column("id",          UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("hook_type",   sa.String(64), nullable=False),
        sa.Column("week_number", sa.Integer(),  nullable=False),
        sa.Column("year",        sa.Integer(),  nullable=False),

        # Volume stats
        sa.Column("hook_count",          sa.Integer(), nullable=False, server_default="0"),
        sa.Column("percentage_share",    sa.Float(),   nullable=False, server_default="0.0"),

        # Quality stats
        sa.Column("avg_virality_score",  sa.Float(),   nullable=False, server_default="0.0"),
        sa.Column("max_virality_score",  sa.Float(),   nullable=False, server_default="0.0"),
        sa.Column("avg_confidence",      sa.Float(),   nullable=False, server_default="0.0"),

        # Trend stats
        sa.Column("prev_avg_share",      sa.Float(),   nullable=False, server_default="0.0"),
        sa.Column("change_pct",          sa.Float(),   nullable=False, server_default="0.0"),
        sa.Column("trend_direction",     sa.String(16), nullable=False, server_default="stable"),
        sa.Column("is_trending",         sa.Boolean(),  nullable=False, server_default="false"),

        # JSONB columns
        sa.Column("platform_breakdown",  JSONB(), nullable=False, server_default="{}"),
        sa.Column("top_hook_ids",        JSONB(), nullable=False, server_default="[]"),
        sa.Column("trend_summary",       sa.Text(), nullable=True),

        # Timestamps
        sa.Column("created_at",  sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at",  sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        sa.UniqueConstraint("hook_type", "week_number", "year",
                            name="uq_hook_patterns_type_week_year"),

        comment=(
            "Pre-computed weekly statistics for each hook pattern type. "
            "Written by TrendDetector every Monday."
        ),
    )

    op.create_index("ix_hook_patterns_type_time", "hook_patterns",
                    ["hook_type", "year", "week_number"])
    op.create_index(
        "ix_hook_patterns_trending",
        "hook_patterns",
        ["is_trending", "year", "week_number"],
        postgresql_where=sa.text("is_trending = true"),
    )

    # ── crawl_runs table ──────────────────────────────────────────────────────
    op.create_table(
        "crawl_runs",

        sa.Column("id",             UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()"), nullable=False),

        sa.Column("platform",       sa.String(32),  nullable=False),
        sa.Column("week_number",    sa.Integer(),   nullable=False),
        sa.Column("year",           sa.Integer(),   nullable=False),
        sa.Column("celery_task_id", sa.String(256), nullable=True),
        sa.Column("triggered_by",   sa.String(64),  nullable=False,
                  server_default="celery_beat"),
        sa.Column("status",         sa.String(32),  nullable=False,
                  server_default="pending"),
        sa.Column("error_message",  sa.Text(),      nullable=True),

        # Timing
        sa.Column("started_at",       sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at",     sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Float(),   nullable=False, server_default="0.0"),

        # Volume counters
        sa.Column("posts_discovered",       sa.Integer(), nullable=False, server_default="0"),
        sa.Column("posts_attempted",        sa.Integer(), nullable=False, server_default="0"),
        sa.Column("posts_crawled",          sa.Integer(), nullable=False, server_default="0"),
        sa.Column("posts_skipped_dedup",    sa.Integer(), nullable=False, server_default="0"),
        sa.Column("posts_failed",           sa.Integer(), nullable=False, server_default="0"),
        sa.Column("hooks_extracted",        sa.Integer(), nullable=False, server_default="0"),
        sa.Column("hooks_classified",       sa.Integer(), nullable=False, server_default="0"),
        sa.Column("hooks_below_threshold",  sa.Integer(), nullable=False, server_default="0"),
        sa.Column("hooks_embedded",         sa.Integer(), nullable=False, server_default="0"),

        # Cost tracking
        sa.Column("openai_tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("openai_cost_usd",    sa.Float(),   nullable=False, server_default="0.0"),

        # JSONB
        sa.Column("stage_durations",  JSONB(), nullable=False, server_default="{}"),
        sa.Column("config_snapshot",  JSONB(), nullable=False, server_default="{}"),

        # Timestamps
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        comment="Pipeline execution audit log. One record per platform per weekly crawl.",
    )

    op.create_index("ix_crawl_runs_platform_started",
                    "crawl_runs", ["platform", "started_at"])
    op.create_index("ix_crawl_runs_status_started",
                    "crawl_runs", ["status", "started_at"])
    op.create_index("ix_crawl_runs_week",
                    "crawl_runs", ["year", "week_number", "platform"])

    # ── failed_crawls table ───────────────────────────────────────────────────
    op.create_table(
        "failed_crawls",

        sa.Column("id",            UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("url",           sa.String(2048), nullable=False),
        sa.Column("platform",      sa.String(32),   nullable=False),
        sa.Column("crawl_run_id",  UUID(as_uuid=True), nullable=True),
        sa.Column("error_type",    sa.String(64),   nullable=False),
        sa.Column("error_message", sa.Text(),       nullable=True),
        sa.Column("http_status",   sa.Integer(),    nullable=True),
        sa.Column("attempt_count", sa.Integer(),    nullable=False, server_default="1"),
        sa.Column("failed_at",     sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),

        sa.UniqueConstraint("url", "crawl_run_id",
                            name="uq_failed_crawls_url_run"),

        comment="Records failed crawl attempts for diagnostics and retry logic.",
    )

    op.create_index("ix_failed_crawls_platform",
                    "failed_crawls", ["platform"])
    op.create_index("ix_failed_crawls_crawl_run_id",
                    "failed_crawls", ["crawl_run_id"])


def downgrade() -> None:
    """Drop all tables and extensions created in this migration."""
    op.drop_table("failed_crawls")
    op.drop_table("crawl_runs")
    op.drop_table("hook_patterns")
    op.drop_table("hooks")
    op.drop_table("raw_posts")
    op.execute("DROP EXTENSION IF EXISTS vector")
    op.execute('DROP EXTENSION IF EXISTS "pgcrypto"')