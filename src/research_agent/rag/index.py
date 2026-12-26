"""RAG: text extraction, chunking, embeddings and hybrid search (BM25 + vectors).

Embeddings (EMBEDDINGS=auto|voyage|ollama|local|none, default auto):
- voyage: Voyage AI API (VOYAGE_API_KEY; model VOYAGE_MODEL, default voyage-4-lite).
- ollama: local Ollama model (OLLAMA_EMBED_MODEL, e.g. nomic-embed-text).
- local: fastembed on the server itself (pip install fastembed), a small multilingual model.
- none: BM25 only (keyword search). Works with nothing extra.
"""

from __future__ import annotations

import io
import math
import os
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import numpy as np

from ..storage import Database, new_id

MAX_DOC_BYTES = 15 * 1024 * 1024
MAX_DOCS_PER_WORKSPACE = 30
CHUNK_CHARS = 900
CHUNK_OVERLAP = 150

# ---------- Text ----------


def extract_pages(filename: str, data: bytes) -> list[tuple[int, str]]:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    if name.endswith(".docx"):
        import docx

        doc = docx.Document(io.BytesIO(data))
        text = "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return [(1, text)]
    if name.endswith((".txt", ".md", ".markdown", ".csv")):
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return [(1, data.decode(enc))]
            except UnicodeDecodeError:
                continue
    raise ValueError("Unsupported format. Use PDF, DOCX, TXT or MD.")


def chunk_pages(pages: list[tuple[int, str]], size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[
        tuple[int, str]]:
    """Splits the text into ~size-character chunks, respecting paragraphs and sentences."""
    chunks: list[tuple[int, str]] = []
    for page, text in pages:
        text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)  # PDFs break lines mid-sentence
        text = re.sub(r"[ \t]+", " ", text).strip()
        if not text:
            continue
        pieces = re.split(r"(?<=[.!?…:])\s+|\n{2,}", text)
        current = ""
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            while len(piece) > size:  # very long sentences (tables, lists without periods)
                chunks.append((page, (current + " " + piece[:size]).strip()))
                current, piece = "", piece[size - overlap:]
            if len(current) + len(piece) + 1 > size and current:
                chunks.append((page, current.strip()))
                current = current[-overlap:].split(" ", 1)[-1] + " " + piece
            else:
                current = f"{current} {piece}".strip()
        if current.strip():
            chunks.append((page, current.strip()))
    return chunks


# ---------- BM25 ----------

# English and Spanish stopwords (documents can be in either language)
_STOP = """
what which who how when where why does do did was were have has had will would can could should about
into than then there their them they you your our we he she his her its not no yes
a al algo ante antes como con contra cual cuando de del desde donde e el ella ellas ellos en entre
era es esa ese eso esta este esto fue ha hay la las le les lo los mas me mi muy no nos o otra otro
para pero por que se sea ser si sin sobre son su sus tambien te tiene tu un una uno unos y ya the of
and to in is are for on with as by an be this that it or at from
"""
STOPWORDS = frozenset(_STOP.split())


def tokenize(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [t for t in re.findall(r"[a-z0-9]+", text) if t not in STOPWORDS and len(t) > 1]


def bm25_scores(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    tokenized = [tokenize(d) for d in docs]
    n = len(tokenized)
    if not n:
        return []
    avgdl = sum(len(t) for t in tokenized) / n or 1
    df: Counter[str] = Counter()
    for toks in tokenized:
        df.update(set(toks))
    q = tokenize(query)
    scores = []
    for toks in tokenized:
        tf = Counter(toks)
        dl = len(toks) or 1
        s = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * dl / avgdl))
        scores.append(s)
    return scores


# ---------- Embeddings ----------


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str], kind: str) -> np.ndarray: ...


def _normalize(vectors: list[list[float]]) -> np.ndarray:
    arr = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    return arr / np.maximum(norms, 1e-9)


class VoyageEmbedder:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self.model = os.environ.get("VOYAGE_MODEL", "voyage-4-lite")
        self.name = f"voyage/{self.model}"
        self.http = http or httpx.Client(timeout=60)

    def embed(self, texts: list[str], kind: str) -> np.ndarray:
        out: list[list[float]] = []
        for i in range(0, len(texts), 128):
            resp = self.http.post(
                "https://api.voyageai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {os.environ['VOYAGE_API_KEY']}"},
                json={"input": texts[i:i + 128], "model": self.model,
                      "input_type": "query" if kind == "query" else "document"},
            )
            resp.raise_for_status()
            out.extend(d["embedding"] for d in sorted(resp.json()["data"], key=lambda d: d["index"]))
        return _normalize(out)


class OllamaEmbedder:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self.model = os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text")
        self.name = f"ollama/{self.model}"
        self.base = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        self.http = http or httpx.Client(timeout=120)

    def embed(self, texts: list[str], kind: str) -> np.ndarray:
        resp = self.http.post(f"{self.base}/api/embed", json={"model": self.model, "input": texts})
        resp.raise_for_status()
        return _normalize(resp.json()["embeddings"])


class LocalEmbedder:
    MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    def __init__(self) -> None:
        from fastembed import TextEmbedding

        self.name = f"local/{self.MODEL.split('/')[-1]}"
        self._model = TextEmbedding(self.MODEL)

    def embed(self, texts: list[str], kind: str) -> np.ndarray:
        return _normalize([list(v) for v in self._model.embed(texts)])


def get_embedder() -> Embedder | None:
    choice = os.environ.get("EMBEDDINGS", "auto").lower()
    if choice == "none":
        return None
    if choice in {"voyage", "auto"} and os.environ.get("VOYAGE_API_KEY"):
        return VoyageEmbedder()
    if choice == "ollama" or (choice == "auto" and os.environ.get("OLLAMA_EMBED_MODEL")):
        return OllamaEmbedder()
    if choice in {"local", "auto"}:
        try:
            return LocalEmbedder()
        except Exception:
            if choice == "local":
                raise
    return None


# ---------- Index ----------


@dataclass
class Hit:
    chunk_id: int
    doc_id: str
    doc_name: str
    page: int
    text: str
    score: float


class DocStore:
    def __init__(self, db: Database, embedder: Embedder | None = None) -> None:
        self.db = db
        self.embedder = embedder

    @property
    def mode(self) -> str:
        return f"hybrid (BM25 + {self.embedder.name})" if self.embedder else "BM25 (keywords)"

    def add(self, workspace: str, filename: str, data: bytes) -> dict[str, Any]:
        if len(data) > MAX_DOC_BYTES:
            raise ValueError("The file is larger than 15 MB.")
        count = self.db.one("SELECT COUNT(*) n FROM rag_docs WHERE workspace=?", (workspace,))
        if count and count["n"] >= MAX_DOCS_PER_WORKSPACE:
            raise ValueError(f"You reached the limit of {MAX_DOCS_PER_WORKSPACE} documents.")
        pages = extract_pages(filename, data)
        chunks = chunk_pages(pages)
        if not chunks:
            raise ValueError("No text found in the document (is it a scanned PDF without text?).")
        vectors = None
        embedder_name = None
        if self.embedder is not None:
            vectors = self.embedder.embed([c[1] for c in chunks], "document")
            embedder_name = self.embedder.name
        doc_id = new_id()
        self.db.execute("INSERT INTO rag_docs VALUES (?,?,?,?,?,?,?,?)",
                        (doc_id, workspace, filename[:120], time.time(), len(pages), len(chunks),
                         sum(len(c[1]) for c in chunks), embedder_name))
        self.db.executemany(
            "INSERT INTO rag_chunks (doc_id, workspace, idx, page, text, embedding) VALUES (?,?,?,?,?,?)",
            [(doc_id, workspace, i, page, text, vectors[i].tobytes() if vectors is not None else None)
             for i, (page, text) in enumerate(chunks)],
        )
        return self.get(workspace, doc_id) or {}

    def get(self, workspace: str, doc_id: str) -> dict[str, Any] | None:
        return self.db.one("SELECT * FROM rag_docs WHERE workspace=? AND id=?", (workspace, doc_id))

    def list(self, workspace: str) -> list[dict[str, Any]]:
        return self.db.query("SELECT * FROM rag_docs WHERE workspace=? ORDER BY ts DESC", (workspace,))

    def delete(self, workspace: str, doc_id: str) -> bool:
        cur = self.db.execute("DELETE FROM rag_docs WHERE workspace=? AND id=?", (workspace, doc_id))
        self.db.execute("DELETE FROM rag_chunks WHERE workspace=? AND doc_id=?", (workspace, doc_id))
        return cur.rowcount > 0

    def delete_workspace(self, workspace: str) -> None:
        self.db.execute("DELETE FROM rag_docs WHERE workspace=?", (workspace,))
        self.db.execute("DELETE FROM rag_chunks WHERE workspace=?", (workspace,))

    def search(self, workspace: str, query: str, k: int = 6, doc_ids: list[str] | None = None) -> list[Hit]:
        sql = ("SELECT c.id, c.doc_id, d.name, c.page, c.text, c.embedding, d.embedder FROM rag_chunks c "
               "JOIN rag_docs d ON d.id = c.doc_id WHERE c.workspace=?")
        params: list[Any] = [workspace]
        if doc_ids:
            sql += f" AND c.doc_id IN ({','.join('?' * len(doc_ids))})"
            params += doc_ids
        rows = self.db.query(sql, params)
        if not rows:
            return []
        # 1) BM25 by keywords
        lexical = bm25_scores(query, [r["text"] for r in rows])
        rankings = [sorted(range(len(rows)), key=lambda i: -lexical[i])]
        rankings[0] = [i for i in rankings[0] if lexical[i] > 0]
        # 2) Vectors by meaning (only chunks indexed with the current embedder)
        semantic: dict[int, float] = {}
        if self.embedder is not None:
            usable = [i for i, r in enumerate(rows) if r["embedding"] and r["embedder"] == self.embedder.name]
            if usable:
                q = self.embedder.embed([query], "query")[0]
                matrix = np.stack([np.frombuffer(rows[i]["embedding"], dtype=np.float32) for i in usable])
                sims = matrix @ q
                semantic = {usable[j]: float(sims[j]) for j in range(len(usable))}
                rankings.append(sorted(semantic, key=lambda i: -semantic[i]))
        # 3) Reciprocal Rank Fusion (RRF): rewards what ranks high in either list
        fused: dict[int, float] = {}
        for ranking in rankings:
            for rank, i in enumerate(ranking[:50]):
                fused[i] = fused.get(i, 0) + 1 / (60 + rank)
        best = sorted(fused, key=lambda i: -fused[i])[:k]
        return [Hit(rows[i]["id"], rows[i]["doc_id"], rows[i]["name"], rows[i]["page"], rows[i]["text"],
                    round(fused[i], 5)) for i in best]
