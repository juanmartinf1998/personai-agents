"""Document Q&A agent with RAG (hybrid BM25 + embeddings search)."""

from .agent import RagAgent
from .index import DocStore, chunk_pages, extract_pages, get_embedder

__all__ = ["DocStore", "RagAgent", "chunk_pages", "extract_pages", "get_embedder"]
