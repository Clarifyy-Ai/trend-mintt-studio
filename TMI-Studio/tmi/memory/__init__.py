"""Layered memory: profile, facts, journal, workstreams and transcripts (spec section 8.2).

Everything is redacted with tmi.redact (plus the memory_store secret shapes) before it is
written. LLM work (extraction, journal summaries, embeddings) uses injected callables with
offline mock defaults, so nothing here makes a paid call.
"""

from .store import MemoryStore, redact_secrets, default_store
from .api import create_router

__all__ = ["MemoryStore", "redact_secrets", "default_store", "create_router"]
