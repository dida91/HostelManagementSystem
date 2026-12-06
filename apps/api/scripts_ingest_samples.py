"""Ingest synthetic sample policy documents into PostgreSQL + pgvector.

These files in `ai/sample_documents/` are synthetic test documents clearly
labelled `[SAMPLE]` so RAG indexing, hybrid retrieval, and citations can be
verified without fabricating official hostel policies.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from app.ai.providers.base import DocumentUnderstandingProvider
from app.ai.providers.registry import (
    ai_is_available,
    get_embedding_provider,
    get_llm_provider,
)
from app.ai.services.embeddings import EmbeddingService
from app.ai.services.ingestion import IngestionService
from app.core.db import AsyncSessionLocal
from app.models.document import ChunkEmbedding, Document, DocumentChunk
from app.models.enums import DocumentStatus, DocumentType
from app.models.user import User
from app.services.documents import DocumentService


@dataclass(frozen=True)
class SampleSpec:
    filename: str
    title: str
    doc_type: DocumentType
    language: str = "en"


SAMPLE_SPECS: tuple[SampleSpec, ...] = (
    SampleSpec(
        filename="sample_hostel_rules.md",
        title="[SAMPLE] Hostel Rules and General Guidelines",
        doc_type=DocumentType.HOSTEL_RULES,
    ),
    SampleSpec(
        filename="sample_mess_policy.md",
        title="[SAMPLE] Mess Policy and Dining Schedule",
        doc_type=DocumentType.MESS_POLICY,
    ),
    SampleSpec(
        filename="sample_leave_policy.md",
        title="[SAMPLE] Leave Policy",
        doc_type=DocumentType.LEAVE_POLICY,
    ),
    SampleSpec(
        filename="sample_fee_policy.md",
        title="[SAMPLE] Fee and Billing Policy",
        doc_type=DocumentType.FEE_POLICY,
    ),
)


async def ingest_samples(*, force: bool = False) -> dict[str, int]:
    """Idempotently ingest all sample Markdown policy documents."""
    if not ai_is_available():
        raise RuntimeError("AI provider is not configured; cannot generate embeddings.")

    api_dir = Path(__file__).resolve().parent
    repo_root = api_dir.parents[1]
    samples_dir = repo_root / "ai" / "sample_documents"
    os.chdir(api_dir)

    embeddings = EmbeddingService(get_embedding_provider())
    llm = get_llm_provider()
    reader = llm if isinstance(llm, DocumentUnderstandingProvider) else None
    ingestion = IngestionService(embeddings=embeddings, document_reader=reader)

    created = 0
    indexed = 0
    skipped = 0
    total_chunks = 0

    async with AsyncSessionLocal() as session:
        uploader = (
            await session.execute(select(User).where(User.email == "warden@kutumba.local"))
        ).scalar_one_or_none()
        uploader_id = uploader.id if uploader is not None else None

        doc_service = DocumentService(session)

        for spec in SAMPLE_SPECS:
            path = samples_dir / spec.filename
            if not path.is_file():
                raise FileNotFoundError(f"Sample document missing: {path}")

            content = path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            existing = (
                await session.execute(select(Document).where(Document.sha256 == digest))
            ).scalar_one_or_none()

            if existing is None:
                doc = await doc_service.create(
                    filename=spec.filename,
                    content=content,
                    declared_mime="text/markdown",
                    title=spec.title,
                    doc_type=spec.doc_type,
                    language=spec.language,
                    uploaded_by_user_id=uploader_id,
                )
                created += 1
            else:
                doc = existing

            if not force and doc.status is DocumentStatus.INDEXED:
                vec_count = (
                    await session.execute(
                        select(func.count(ChunkEmbedding.id))
                        .join(DocumentChunk, DocumentChunk.id == ChunkEmbedding.chunk_id)
                        .where(
                            DocumentChunk.document_id == doc.id,
                            ChunkEmbedding.model == embeddings.model_name,
                        )
                    )
                ).scalar_one()
                if vec_count > 0:
                    skipped += 1
                    total_chunks += int(vec_count)
                    print(f"skipped (already indexed): {doc.title} ({vec_count} chunks)")
                    continue

            chunks = await ingestion.ingest(
                session=session,
                document=doc,
                content=content,
                user_id=uploader_id,
            )
            indexed += 1
            total_chunks += chunks
            print(f"indexed: {doc.title} -> {chunks} chunks (model={embeddings.model_name})")

        await session.commit()

    return {
        "created": created,
        "indexed": indexed,
        "skipped": skipped,
        "total_chunks": total_chunks,
    }


if __name__ == "__main__":
    summary = asyncio.run(ingest_samples())
    print("SUMMARY:", summary)
