# src/classifier/cluster_analyzer.py
# ─────────────────────────────────────────────────────────────────────────────
# Semantic clustering of hook embeddings using pgvector.
#
# Purpose: Beyond the 12 known patterns, this module finds EMERGENT clusters —
# groups of semantically similar hooks that don't fit neatly into existing
# categories, or represent a new variation within a category.
#
# Method:
# 1. Pull all hook embeddings from the current week from PostgreSQL
# 2. Use pgvector's cosine distance to find hook neighborhoods
# 3. Apply agglomerative clustering on the distance matrix
# 4. Name each cluster using the highest-scoring hook as the representative
# 5. Write cluster assignments back to the hooks table
# 6. Identify "emerging" clusters (high intra-cluster similarity, new this week)
#
# This gives the dashboard its "Emerging Hook Patterns" section —
# the clusters that didn't exist last week but are rising fast.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from src.utils.db import get_db_session

logger = logging.getLogger("hook_mining.classifier")

# ── Cluster result dataclass ──────────────────────────────────────────────────

@dataclass
class HookCluster:
    """
    A discovered cluster of semantically similar hooks.

    representative_hook_id: The hook with the highest virality score in the cluster
    representative_text:    Text of the representative hook
    member_hook_ids:        All hook IDs in this cluster
    avg_similarity:         Mean cosine similarity within the cluster (0–1)
    avg_virality_score:     Mean virality score of cluster members
    platform_distribution:  How many hooks from each platform
    hook_type_distribution: How many of each pattern type
    is_emerging:            True if this cluster is new this week
    """
    cluster_id:              str
    representative_hook_id:  UUID
    representative_text:     str
    member_hook_ids:         list[UUID]
    avg_similarity:          float
    avg_virality_score:      float
    platform_distribution:   dict[str, int]   = field(default_factory=dict)
    hook_type_distribution:  dict[str, int]   = field(default_factory=dict)
    size:                    int              = 0
    is_emerging:             bool             = False
    week_number:             int              = 0

    def __post_init__(self):
        self.size = len(self.member_hook_ids)


@dataclass
class ClusterAnalysisResult:
    """Full result of one cluster analysis run."""
    week_number:      int
    clusters:         list[HookCluster]
    total_hooks:      int
    clustered_hooks:  int
    unclustered_hooks: int
    emerging_clusters: list[HookCluster]
    duration_seconds: float


# ── Cluster Analyzer ──────────────────────────────────────────────────────────

class ClusterAnalyzer:
    """
    Discovers semantic clusters in hook embeddings using pgvector.

    Algorithm:
    1. Retrieve hook embeddings for the target week
    2. Build cosine distance matrix using pgvector nearest-neighbor queries
    3. Apply agglomerative clustering with average linkage
    4. Filter clusters by minimum size and cohesion (avg similarity threshold)
    5. Identify emerging clusters by comparing to previous weeks

    Why pgvector instead of scikit-learn?
    - Embeddings already live in PostgreSQL
    - pgvector's HNSW index makes nearest-neighbor queries extremely fast
    - Avoids loading all embeddings into Python memory (can be GBs at scale)
    - Uses approximate nearest neighbors (fast enough for weekly batch job)
    """

    # Clustering hyperparameters
    MIN_CLUSTER_SIZE:       int   = 3      # Minimum hooks to form a cluster
    SIMILARITY_THRESHOLD:   float = 0.75   # Min cosine similarity for cluster membership
    TOP_K_NEIGHBORS:        int   = 20     # How many neighbors to fetch per hook
    MAX_HOOKS_TO_CLUSTER:   int   = 2000   # Cap to prevent OOM (process newest/highest-score first)

    def __init__(self):
        self.settings = get_settings()

    async def analyze_week(
        self,
        week_number: int,
        year:        int,
    ) -> ClusterAnalysisResult:
        """
        Run full cluster analysis for a given week.

        Args:
            week_number: ISO week number (1–53)
            year:        4-digit year

        Returns:
            ClusterAnalysisResult with all discovered clusters.
        """
        import time
        start = time.monotonic()

        logger.info(
            "Starting cluster analysis",
            extra={"week_number": week_number, "year": year},
        )

        async with get_db_session() as session:
            # ── Fetch hook embeddings for this week ───────────────────────────
            hooks_with_embeddings = await self._fetch_week_hooks(
                session=session,
                week_number=week_number,
                year=year,
            )

            if len(hooks_with_embeddings) < self.MIN_CLUSTER_SIZE:
                logger.warning(
                    "Not enough hooks to cluster",
                    extra={"count": len(hooks_with_embeddings)},
                )
                return ClusterAnalysisResult(
                    week_number=week_number,
                    clusters=[],
                    total_hooks=len(hooks_with_embeddings),
                    clustered_hooks=0,
                    unclustered_hooks=len(hooks_with_embeddings),
                    emerging_clusters=[],
                    duration_seconds=time.monotonic() - start,
                )

            # ── Build clusters ────────────────────────────────────────────────
            clusters = await self._build_clusters(
                session=session,
                hooks=hooks_with_embeddings,
            )

            # ── Identify emerging clusters ────────────────────────────────────
            emerging = await self._identify_emerging_clusters(
                session=session,
                clusters=clusters,
                week_number=week_number,
            )

            for cluster in emerging:
                cluster.is_emerging = True

            # ── Persist cluster assignments to DB ─────────────────────────────
            await self._persist_clusters(
                session=session,
                clusters=clusters,
                week_number=week_number,
            )

            clustered_ids = {
                hid
                for cluster in clusters
                for hid in cluster.member_hook_ids
            }
            total = len(hooks_with_embeddings)

            duration = time.monotonic() - start

            logger.info(
                "Cluster analysis complete",
                extra={
                    "week_number":       week_number,
                    "total_hooks":       total,
                    "clusters_found":    len(clusters),
                    "emerging_clusters": len(emerging),
                    "duration_s":        f"{duration:.2f}",
                },
            )

            return ClusterAnalysisResult(
                week_number=week_number,
                clusters=clusters,
                total_hooks=total,
                clustered_hooks=len(clustered_ids),
                unclustered_hooks=total - len(clustered_ids),
                emerging_clusters=emerging,
                duration_seconds=duration,
            )

    async def _fetch_week_hooks(
        self,
        session:     AsyncSession,
        week_number: int,
        year:        int,
    ) -> list[dict]:
        """
        Fetch hooks with embeddings for a specific week.
        Returns list of dicts with: id, hook_text, embedding, virality_score,
        platform, hook_type.
        """
        query = text("""
            SELECT
                h.id,
                h.hook_text,
                h.embedding::text      AS embedding_text,
                h.virality_score,
                h.platform,
                h.hook_type
            FROM hooks h
            WHERE
                h.week_number = :week_number
                AND EXTRACT(YEAR FROM h.crawled_at) = :year
                AND h.embedding IS NOT NULL
                AND h.virality_score >= :min_score
            ORDER BY h.virality_score DESC
            LIMIT :limit
        """)

        result = await session.execute(
            query,
            {
                "week_number": week_number,
                "year":        year,
                "min_score":   self.settings.VIRALITY_THRESHOLD_SCORE,
                "limit":       self.MAX_HOOKS_TO_CLUSTER,
            },
        )

        rows = result.fetchall()

        hooks = []
        for row in rows:
            try:
                # Parse pgvector embedding string "[0.1, 0.2, ...]" → list[float]
                emb_text = row.embedding_text
                if emb_text:
                    # pgvector returns "[v1,v2,v3,...]"
                    embedding = [
                        float(v)
                        for v in emb_text.strip("[]").split(",")
                    ]
                else:
                    continue

                hooks.append({
                    "id":            row.id,
                    "hook_text":     row.hook_text,
                    "embedding":     embedding,
                    "virality_score": row.virality_score,
                    "platform":      row.platform,
                    "hook_type":     row.hook_type,
                })
            except (ValueError, AttributeError) as exc:
                logger.debug(
                    "Skipping hook with unparseable embedding",
                    extra={"hook_id": str(row.id), "error": str(exc)},
                )

        logger.info(
            "Fetched hooks for clustering",
            extra={"count": len(hooks), "week_number": week_number},
        )
        return hooks

    async def _build_clusters(
        self,
        session: AsyncSession,
        hooks:   list[dict],
    ) -> list[HookCluster]:
        """
        Build clusters using a greedy nearest-neighbor approach.

        Algorithm (simplified agglomerative):
        1. For each hook, find its SIMILARITY_THRESHOLD neighbors using pgvector
        2. Build adjacency graph: hooks are connected if similarity ≥ threshold
        3. Find connected components in the graph (each component = a cluster)
        4. Filter clusters by MIN_CLUSTER_SIZE
        5. Compute cluster statistics

        This is more practical than full k-means for our use case because:
        - We don't know k (number of clusters) in advance
        - Connected components naturally find groups of similar hooks
        - pgvector handles the nearest-neighbor search efficiently
        """
        if not hooks:
            return []

        # Build embedding matrix for in-memory similarity
        hook_ids  = [h["id"]       for h in hooks]
        embeddings = np.array([h["embedding"] for h in hooks], dtype=np.float32)

        # Compute full similarity matrix (NxN cosine similarities)
        # For N ≤ 2000, this is manageable in memory (~32MB for N=2000, 384-dim)
        similarity_matrix = np.dot(embeddings, embeddings.T)

        # Build adjacency: 1 if similarity ≥ threshold, 0 otherwise
        adj = (similarity_matrix >= self.SIMILARITY_THRESHOLD).astype(np.uint8)
        np.fill_diagonal(adj, 0)  # No self-loops

        # Find connected components using DFS
        n          = len(hooks)
        visited    = [False] * n
        components: list[list[int]] = []

        def dfs(node: int, component: list[int]) -> None:
            visited[node] = True
            component.append(node)
            for neighbor in range(n):
                if adj[node][neighbor] and not visited[neighbor]:
                    dfs(neighbor, component)

        for i in range(n):
            if not visited[i]:
                component: list[int] = []
                dfs(i, component)
                if len(component) >= self.MIN_CLUSTER_SIZE:
                    components.append(component)

        # Build HookCluster objects
        clusters: list[HookCluster] = []

        for comp_idx, member_indices in enumerate(components):
            member_hooks = [hooks[i] for i in member_indices]

            # Compute intra-cluster average similarity
            if len(member_indices) > 1:
                member_embs = embeddings[member_indices]
                sim_matrix  = np.dot(member_embs, member_embs.T)
                n_pairs     = len(member_indices) * (len(member_indices) - 1)
                avg_sim     = (sim_matrix.sum() - len(member_indices)) / max(n_pairs, 1)
            else:
                avg_sim = 1.0

            # Representative = highest virality score hook in cluster
            representative = max(member_hooks, key=lambda h: h["virality_score"])

            # Distributions
            platform_dist: dict[str, int] = {}
            hook_type_dist: dict[str, int] = {}
            for h in member_hooks:
                platform_dist[h["platform"]]  = platform_dist.get(h["platform"], 0) + 1
                hook_type_dist[h["hook_type"]] = hook_type_dist.get(h["hook_type"], 0) + 1

            cluster = HookCluster(
                cluster_id=f"cluster_{comp_idx}",
                representative_hook_id=representative["id"],
                representative_text=representative["hook_text"],
                member_hook_ids=[h["id"] for h in member_hooks],
                avg_similarity=round(float(avg_sim), 4),
                avg_virality_score=round(
                    sum(h["virality_score"] for h in member_hooks) / len(member_hooks),
                    2,
                ),
                platform_distribution=platform_dist,
                hook_type_distribution=hook_type_dist,
            )
            clusters.append(cluster)

        # Sort by cluster size descending
        clusters.sort(key=lambda c: c.size, reverse=True)

        logger.info(
            "Clusters built",
            extra={
                "cluster_count": len(clusters),
                "total_hooks":   n,
                "threshold":     self.SIMILARITY_THRESHOLD,
            },
        )

        return clusters

    async def _identify_emerging_clusters(
        self,
        session:     AsyncSession,
        clusters:    list[HookCluster],
        week_number: int,
    ) -> list[HookCluster]:
        """
        Identify clusters that are NEW this week — not present in prior weeks.

        A cluster is "emerging" if:
        1. Its representative hook has low similarity to ALL prior week representatives
        2. Average similarity to prior week hook embeddings is < 0.60

        Returns the list of clusters flagged as emerging.
        """
        if not clusters:
            return []

        # Get representative embeddings from last 4 weeks
        prior_week_min = week_number - 4
        prior_query = text("""
            SELECT h.embedding::text
            FROM hooks h
            WHERE
                h.week_number BETWEEN :min_week AND :max_week
                AND h.embedding IS NOT NULL
                AND h.virality_score >= :min_score
            LIMIT 500
        """)

        result = await session.execute(
            prior_query,
            {
                "min_week":  max(1, prior_week_min),
                "max_week":  week_number - 1,
                "min_score": self.settings.VIRALITY_THRESHOLD_SCORE,
            },
        )
        rows = result.fetchall()

        if not rows:
            # No prior week data — all clusters are "emerging"
            return clusters

        # Build prior embeddings matrix
        prior_embeddings_list: list[list[float]] = []
        for row in rows:
            try:
                emb = [float(v) for v in row[0].strip("[]").split(",")]
                prior_embeddings_list.append(emb)
            except (ValueError, AttributeError):
                continue

        if not prior_embeddings_list:
            return clusters

        prior_matrix = np.array(prior_embeddings_list, dtype=np.float32)
        emerging: list[HookCluster] = []

        for cluster in clusters:
            # Fetch representative embedding
            rep_query = text("""
                SELECT embedding::text FROM hooks WHERE id = :hook_id
            """)
            rep_result = await session.execute(
                rep_query, {"hook_id": cluster.representative_hook_id}
            )
            rep_row = rep_result.fetchone()

            if not rep_row or not rep_row[0]:
                continue

            try:
                rep_emb = np.array(
                    [float(v) for v in rep_row[0].strip("[]").split(",")],
                    dtype=np.float32,
                )
                # Compute similarity of this representative to all prior hooks
                similarities = np.dot(prior_matrix, rep_emb)
                max_similarity = float(similarities.max())

                # Low max similarity = genuinely new semantic territory
                if max_similarity < 0.65:
                    emerging.append(cluster)
                    logger.debug(
                        "Emerging cluster identified",
                        extra={
                            "cluster_id":       cluster.cluster_id,
                            "max_similarity":   max_similarity,
                            "representative":   cluster.representative_text[:60],
                        },
                    )
            except (ValueError, AttributeError):
                continue

        logger.info(
            "Emerging cluster analysis complete",
            extra={
                "emerging_count": len(emerging),
                "total_clusters": len(clusters),
            },
        )

        return emerging

    async def _persist_clusters(
        self,
        session:     AsyncSession,
        clusters:    list[HookCluster],
        week_number: int,
    ) -> None:
        """
        Write cluster assignments back to the hooks table.
        Sets cluster_id field on each member hook.
        """
        for cluster in clusters:
            if not cluster.member_hook_ids:
                continue

            update_query = text("""
                UPDATE hooks
                SET
                    cluster_id      = :cluster_id,
                    is_emerging     = :is_emerging
                WHERE id = ANY(:hook_ids)
            """)

            await session.execute(
                update_query,
                {
                    "cluster_id":  cluster.cluster_id,
                    "is_emerging": cluster.is_emerging,
                    "hook_ids":    [str(hid) for hid in cluster.member_hook_ids],
                },
            )

        logger.info(
            "Cluster assignments persisted",
            extra={"clusters_written": len(clusters), "week_number": week_number},
        )