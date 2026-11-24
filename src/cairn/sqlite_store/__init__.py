"""
Cairn SQLite Store -- SQLite-backed storage with sqlite-vec for vector search.

Replaces the in-memory graph system (CairnMemory) with a single SQLite database.
All nodes, embeddings, and edges live on disk. Queries use SQL + vector similarity.

RAM impact: ~5-10 MB (SQLite overhead) vs 372 MB (in-memory graphs at 3,716 nodes).

Usage:
    store = SQLiteStore()
    node_id = store.store(content="Hello world", session_id="s1")
    results = store.query("hello", limit=5)
"""

from .manager import SQLiteStore
from ._types import (
    SurfacingContext,
    QueryIntent,
    MemoryResult,
    EMBEDDING_DIM,
    SCHEMA_VERSION,
    _cosine_similarity,
    _serialize_f32,
    _deserialize_f32,
    _canonicalize,
    _SURFACING_THRESHOLDS,
    _INTENT_WEIGHTS,
)

__all__ = [
    "SQLiteStore",
    "MemoryResult",
    "SurfacingContext",
    "QueryIntent",
    "EMBEDDING_DIM",
    "SCHEMA_VERSION",
    "_cosine_similarity",
    "_serialize_f32",
    "_deserialize_f32",
    "_canonicalize",
    "_SURFACING_THRESHOLDS",
    "_INTENT_WEIGHTS",
]
