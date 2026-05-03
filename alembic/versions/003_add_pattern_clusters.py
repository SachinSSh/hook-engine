# alembic/versions/003_add_pattern_clusters.py
# ─────────────────────────────────────────────────────────────────────────────
# Migration 003: Add cluster analysis support columns and
#                performance-tuning indexes for week-based queries.
#
# Changes:
# 1. Adds cluster_representative boolean flag to hooks
#    (marks which hook represents its cluster in dashboard views)
# 2. Adds cluster_size to hooks (denormalized for query performance)
# 3. Adds composite BRIN index on crawled_at for time-range queries
# 4. Adds GIN index on engagement_metrics JSONB for flexible querying
# 5. Adds update trigger to automatically set updated_at on hooks
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str  = "003"
down_revision  = "002"
branch_labels  = None
depends_on     = None


def upgrade() -> None:
    """Add cluster support columns and performance indexes."""

    # ── Add cluster_representative column ─────────────────────────────────────
    # True if this hook is the "representative" of its cluster
    # (highest virality score within the cluster — shown in cluster previews)
    op.execute("""
        ALTER TABLE hooks
        ADD COLUMN IF NOT EXISTS cluster_representative BOOLEAN
        NOT NULL DEFAULT false
    """)

    op.execute("""
        COMMENT ON COLUMN hooks.cluster_representative IS
        'True if this hook is the highest-scoring representative of its semantic cluster.'
    """)

    # ── Add cluster_size column ───────────────────────────────────────────────
    # Denormalized count of how many hooks are in this hook's cluster.
    # Avoids expensive COUNT(*) GROUP BY cluster_id queries on the dashboard.
    op.execute("""
        ALTER TABLE hooks
        ADD COLUMN IF NOT EXISTS cluster_size INTEGER
        NOT NULL DEFAULT 0
    """)

    op.execute("""
        COMMENT ON COLUMN hooks.cluster_size IS
        'Number of hooks in this semantic cluster (denormalized for query performance).'
    """)

    # ── BRIN index on crawled_at ──────────────────────────────────────────────
    # BRIN (Block Range Index) is ideal for append-only time-series tables.
    # Much smaller than B-tree, fast for range scans on monotonically
    # increasing columns like crawled_at.
    # Perfect for "give me all hooks from this week" queries.
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_hooks_crawled_at_brin
        ON hooks
        USING BRIN (crawled_at)
        WITH (pages_per_range = 32)
    """)

    # ── GIN index on engagement_metrics JSONB ─────────────────────────────────
    # Enables fast querying on JSONB fields like:
    # WHERE engagement_metrics @> '{"primary_metric": 10000}'
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_hooks_engagement_gin
        ON hooks
        USING GIN (engagement_metrics)
    """)

    # ── Composite index for cluster dashboard queries ─────────────────────────
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_hooks_cluster_view
        ON hooks (cluster_id, virality_score DESC)
        WHERE cluster_id IS NOT NULL
          AND is_deleted = false
          AND cluster_representative = true
    """)

    # ── Auto-update updated_at trigger on hooks ───────────────────────────────
    # PostgreSQL trigger function: automatically sets updated_at = NOW()
    # on any UPDATE to the hooks table.
    # Eliminates the need for SQLAlchemy's onupdate= in application code.
    op.execute("""
        CREATE OR REPLACE FUNCTION fn_update_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)

    op.execute("""
        DROP TRIGGER IF EXISTS trg_hooks_updated_at ON hooks
    """)

    op.execute("""
        CREATE TRIGGER trg_hooks_updated_at
        BEFORE UPDATE ON hooks
        FOR EACH ROW
        EXECUTE FUNCTION fn_update_updated_at()
    """)

    # Apply the same trigger to raw_posts and crawl_runs
    op.execute("""
        DROP TRIGGER IF EXISTS trg_raw_posts_updated_at ON raw_posts
    """)
    op.execute("""
        CREATE TRIGGER trg_raw_posts_updated_at
        BEFORE UPDATE ON raw_posts
        FOR EACH ROW
        EXECUTE FUNCTION fn_update_updated_at()
    """)

    op.execute("""
        DROP TRIGGER IF EXISTS trg_crawl_runs_updated_at ON crawl_runs
    """)
    op.execute("""
        CREATE TRIGGER trg_crawl_runs_updated_at
        BEFORE UPDATE ON crawl_runs
        FOR EACH ROW
        EXECUTE FUNCTION fn_update_updated_at()
    """)

    # ── Add database-level comment on schema version ──────────────────────────
    op.execute("""
        COMMENT ON SCHEMA public IS
        'Hook Mining Engine v1.0 — schema revision 003'
    """)


def downgrade() -> None:
    """Remove all changes from migration 003."""
    # Drop triggers
    op.execute("DROP TRIGGER IF EXISTS trg_hooks_updated_at ON hooks")
    op.execute("DROP TRIGGER IF EXISTS trg_raw_posts_updated_at ON raw_posts")
    op.execute("DROP TRIGGER IF EXISTS trg_crawl_runs_updated_at ON crawl_runs")
    op.execute("DROP FUNCTION IF EXISTS fn_update_updated_at()")

    # Drop indexes
    op.execute("DROP INDEX IF EXISTS ix_hooks_cluster_view")
    op.execute("DROP INDEX IF EXISTS ix_hooks_engagement_gin")
    op.execute("DROP INDEX IF EXISTS ix_hooks_crawled_at_brin")

    # Drop columns
    op.execute("ALTER TABLE hooks DROP COLUMN IF EXISTS cluster_size")
    op.execute("ALTER TABLE hooks DROP COLUMN IF EXISTS cluster_representative")