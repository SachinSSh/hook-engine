# alembic/versions/002_add_hook_embeddings.py
# ─────────────────────────────────────────────────────────────────────────────
# Migration 002: Add pgvector embedding column to hooks table.
#
# This is a separate migration from 001 because:
# 1. The Vector type requires pgvector to be installed AND the extension
#    to be created (done in 001) before the column can be declared.
# 2. Separating this migration allows the hooks table to be used for
#    basic operations while embeddings are being backfilled.
# 3. The HNSW index creation is expensive and should not block
#    the initial table setup.
#
# HNSW index parameters:
# - m=16:             Number of bi-directional links per node (higher = better recall, more memory)
# - ef_construction=64: Size of candidate list during index build (higher = better recall, slower build)
# These values are good defaults for 384-dim embeddings at <10M rows.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str  = "002"
down_revision  = "001"
branch_labels  = None
depends_on     = None


def upgrade() -> None:
    """
    Add embedding column to hooks table and create HNSW vector index.

    The HNSW index uses 'vector_cosine_ops' because:
    - All embeddings are L2-normalized (unit vectors)
    - For unit vectors, cosine similarity = dot product
    - pgvector's cosine distance operator (<=> ) works with this index
    - This enables fast approximate nearest-neighbor search for semantic search
    """

    # ── Add embedding column ──────────────────────────────────────────────────
    # Using raw SQL because SQLAlchemy's op.add_column doesn't natively
    # support pgvector's VECTOR type syntax
    op.execute("""
        ALTER TABLE hooks
        ADD COLUMN IF NOT EXISTS embedding vector(384)
    """)

    op.execute("""
        COMMENT ON COLUMN hooks.embedding IS
        '384-dimensional sentence embedding from all-MiniLM-L6-v2. 
         L2-normalized unit vector for cosine similarity search via pgvector.'
    """)

    # ── Create HNSW index for fast approximate nearest-neighbor search ─────────
    # CONCURRENTLY allows the index to be built without locking the table
    # This is critical for production — the hooks table may have active reads
    op.execute("""
        CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_hooks_embedding_hnsw
        ON hooks
        USING hnsw (embedding vector_cosine_ops)
        WITH (
            m = 16,
            ef_construction = 64
        )
    """)

    # ── Add index on is_embedded (for backfill queries) ───────────────────────
    # This partial index speeds up "find hooks without embeddings" queries
    op.execute("""
        CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_hooks_no_embedding
        ON hooks (virality_score DESC)
        WHERE embedding IS NULL
          AND hook_type IS NOT NULL
          AND is_deleted = false
    """)

    # ── Add composite index for semantic search with filters ──────────────────
    # The semantic search query filters on: is_deleted, embedding IS NOT NULL,
    # virality_score. This index supports those filters efficiently.
    op.create_index(
        "ix_hooks_searchable",
        "hooks",
        ["virality_score", "platform", "hook_type"],
        postgresql_where=sa.text(
            "embedding IS NOT NULL AND is_deleted = false"
        ),
    )


def downgrade() -> None:
    """Remove embedding column and associated indexes."""
    op.drop_index("ix_hooks_searchable",   table_name="hooks")
    op.drop_index("ix_hooks_no_embedding", table_name="hooks")
    op.drop_index("ix_hooks_embedding_hnsw", table_name="hooks")
    op.execute("ALTER TABLE hooks DROP COLUMN IF EXISTS embedding")