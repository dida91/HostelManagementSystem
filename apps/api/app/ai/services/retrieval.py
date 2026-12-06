"""Hybrid retrieval: dense (pgvector) + lexical (PostgreSQL FTS), fused with RRF.

Why hybrid rather than embeddings alone: hostel questions carry exact tokens --
room numbers, fine amounts, rule numbers, dates -- where lexical matching beats
embeddings, while paraphrased questions ("can I stay out late?") need dense
retrieval. Reciprocal Rank Fusion combines both without a tuned weight, which
matters because we have no labelled data to tune one against at the start.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import Float, func, select
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.document import ChunkEmbedding, Document, DocumentChunk
from app.models.enums import DocumentStatus, DocumentType

log = get_logger("ai.retrieval")

# Standard RRF damping constant. Keeps any single ranker from dominating.
RRF_K = 60

_LEXICAL_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "to",
        "us",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "के",
        "कति",
        "कहाँ",
        "कहिले",
        "कसरी",
        "को",
        "छ",
        "छन्",
        "हो",
        "हुन्",
        "र",
        "मा",
        "लाई",
        "ले",
        "का",
        "की",
        "त",
    }
)
_TOKEN_RE = re.compile(r"[0-9A-Za-z\u0900-\u097F]+")


def build_lexical_tsquery(query: str) -> str | None:
    """Build a safe OR-joined tsquery for the 'simple' FTS dictionary.

    Because the corpus mixes English and Nepali without language-specific
    stemming or stopword removal, websearch_to_tsquery('simple', ...) ANDs
    every question word ('what', 'are', 'the', 'of') and returns zero hits on
    natural-language questions. Stripping filler words, adding basic singular
    forms, and OR-joining lets ts_rank_cd score chunks by matched content terms.
    """
    raw_tokens = _TOKEN_RE.findall(query)
    filtered = [
        tok
        for tok in raw_tokens
        if tok.lower() not in _LEXICAL_STOPWORDS
        and (not tok.isascii() or tok.isdigit() or len(tok) > 1)
    ]
    tokens = filtered or raw_tokens
    if not tokens:
        return None

    expanded: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        variants = [tok]
        if low.isascii() and low.isalpha():
            if low.endswith("ies") and len(low) > 4:
                variants.append(low[:-3] + "y")
            elif low.endswith("s") and not low.endswith("ss") and len(low) > 3:
                variants.append(low[:-1])
        for variant in variants:
            key = variant.lower()
            if key not in seen:
                seen.add(key)
                expanded.append(variant)
    return " | ".join(expanded)


def _is_heading_only_chunk(text: str) -> bool:
    """True when a chunk carries only a title/heading or boilerplate without body rules."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return True
    if len(lines) == 1 and lines[0].startswith("#"):
        return True
    if lines[0].startswith("#") and all(line.startswith(">") for line in lines[1:]):
        return True
    return False


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    text: str
    page_number: int | None
    section_path: str | None
    dense_rank: int | None = None
    lexical_rank: int | None = None
    score: float = 0.0

    @property
    def source_label(self) -> str:
        parts = [self.document_title]
        if self.page_number is not None:
            parts.append(f"p.{self.page_number}")
        if self.section_path:
            parts.append(self.section_path)
        return " — ".join(parts)


class RetrievalService:
    def __init__(self, *, embedding_model: str) -> None:
        self._embedding_model = embedding_model

    async def _dense(
        self,
        session: AsyncSession,
        query_vector: list[float],
        *,
        limit: int,
        doc_types: list[DocumentType] | None,
    ) -> list[tuple[uuid.UUID, float]]:
        stmt = (
            select(
                DocumentChunk.id,
                ChunkEmbedding.embedding.cosine_distance(query_vector).label("distance"),
            )
            .join(ChunkEmbedding, ChunkEmbedding.chunk_id == DocumentChunk.id)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                ChunkEmbedding.model == self._embedding_model,
                Document.status == DocumentStatus.INDEXED,
            )
            .order_by(sql_text("distance"))
            .limit(limit)
        )
        if doc_types:
            stmt = stmt.where(Document.doc_type.in_(doc_types))
        rows = (await session.execute(stmt)).all()
        return [(r[0], float(r[1])) for r in rows]

    async def _lexical(
        self,
        session: AsyncSession,
        query: str,
        *,
        limit: int,
        doc_types: list[DocumentType] | None,
    ) -> list[tuple[uuid.UUID, float]]:
        # 'simple' config matches the generated tsv column: the corpus mixes
        # English and Nepali, and English stemming would mangle Devanagari.
        tsquery_expr = build_lexical_tsquery(query)
        if not tsquery_expr:
            return []
        tsquery = func.to_tsquery("simple", tsquery_expr)
        rank = func.ts_rank_cd(DocumentChunk.tsv, tsquery).cast(Float)
        stmt = (
            select(DocumentChunk.id, rank.label("rank"))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.tsv.op("@@")(tsquery),
                Document.status == DocumentStatus.INDEXED,
            )
            .order_by(sql_text("rank DESC"))
            .limit(limit)
        )
        if doc_types:
            stmt = stmt.where(Document.doc_type.in_(doc_types))
        rows = (await session.execute(stmt)).all()
        return [(r[0], float(r[1])) for r in rows]

    async def retrieve(
        self,
        *,
        session: AsyncSession,
        query: str,
        query_vector: list[float],
        top_k: int = 5,
        candidate_k: int = 20,
        doc_types: list[DocumentType] | None = None,
    ) -> list[RetrievedChunk]:
        """Run both rankers and fuse with RRF."""
        dense = await self._dense(session, query_vector, limit=candidate_k, doc_types=doc_types)
        lexical = await self._lexical(session, query, limit=candidate_k, doc_types=doc_types)

        scores: dict[uuid.UUID, float] = {}
        dense_rank: dict[uuid.UUID, int] = {}
        lexical_rank: dict[uuid.UUID, int] = {}

        for rank, (cid, _) in enumerate(dense, start=1):
            dense_rank[cid] = rank
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
        for rank, (cid, _) in enumerate(lexical, start=1):
            lexical_rank[cid] = rank
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)

        if not scores:
            return []

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        candidate_ids = [cid for cid, _ in ranked[: max(top_k * 3, candidate_k)]]

        rows = (
            await session.execute(
                select(DocumentChunk, Document.title)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(DocumentChunk.id.in_(candidate_ids))
            )
        ).all()
        by_id = {c.id: (c, title) for c, title in rows}

        substantive: list[RetrievedChunk] = []
        stubs: list[RetrievedChunk] = []
        for cid, score in ranked:
            if cid not in by_id:
                continue
            chunk, title = by_id[cid]
            item = RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=title,
                text=chunk.text,
                page_number=chunk.page_number,
                section_path=chunk.section_path,
                dense_rank=dense_rank.get(cid),
                lexical_rank=lexical_rank.get(cid),
                score=score,
            )
            if _is_heading_only_chunk(chunk.text):
                stubs.append(item)
            else:
                substantive.append(item)

        results = (substantive + stubs)[:top_k]

        log.info(
            "retrieval_complete",
            dense_hits=len(dense),
            lexical_hits=len(lexical),
            returned=len(results),
        )
        return results


def build_context(chunks: list[RetrievedChunk]) -> str:
    """Assemble numbered passages the model must cite by tag."""
    blocks = []
    for i, c in enumerate(chunks, start=1):
        blocks.append(f"[S{i}] (source: {c.source_label})\n{c.text}")
    return "\n\n---\n\n".join(blocks)


def format_citation(
    *,
    tag: str,
    document_id: str,
    document_title: str | None,
    page_number: int | None,
    section_path: str | None,
    chunk_id: str,
    text: str,
    quote: str | None = None,
) -> dict[str, object]:
    """Build a normalized citation payload from a retrieved chunk or passage."""
    snippet = (quote or "").strip() or " ".join(text.split())[:240]
    return {
        "tag": tag,
        "document_id": document_id,
        "document_title": document_title,
        "page_number": page_number,
        "section_path": section_path,
        "chunk_id": chunk_id,
        "quote": snippet,
    }


_SECTION_NUM_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+")


def citation_matches_text(citation: Mapping[str, object], answer_lower: str) -> bool:
    """Return True if an answer references a citation's [S#] tag, title, or section."""
    tag = str(citation.get("tag") or "").strip().lower()
    if tag and tag in answer_lower:
        return True
    title_clean = str(citation.get("document_title") or "").replace("[SAMPLE]", "").strip().lower()
    if title_clean and title_clean in answer_lower:
        return True
    section_clean = str(citation.get("section_path") or "").strip().lower()
    if section_clean:
        section_no_num = _SECTION_NUM_PREFIX_RE.sub("", section_clean).strip()
        if (len(section_clean) >= 6 and section_clean in answer_lower) or (
            len(section_no_num) >= 6 and section_no_num in answer_lower
        ):
            return True
    return False
