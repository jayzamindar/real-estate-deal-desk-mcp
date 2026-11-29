"""PostgreSQL 16 + pgvector hybrid cosine + tsvector RRF search engine."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.enums import normalize_identifier

DocType = Literal["seller_disclosure", "home_inspection", "hoa_bylaws", "property_comps"]

MAX_TOKENS_PER_CHUNK = 1000
MAX_CHUNKS_PER_BATCH = 4


class RAGChunk(BaseModel):
    """Bounded document chunk for Hybrid RAG indexing and citation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: str = Field(min_length=1)
    deal_id: str = Field(min_length=1)
    doc_type: DocType
    content: str = Field(min_length=1)
    token_estimate: int = Field(ge=1, le=MAX_TOKENS_PER_CHUNK)

    @field_validator("deal_id")
    @classmethod
    def _normalize_deal_id(cls, value: str) -> str:
        return normalize_identifier(value)


class RAGSearchResult(BaseModel):
    """Hybrid RRF search hit with citation metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: str
    deal_id: str
    doc_type: DocType
    content: str
    rrf_score: float = Field(ge=0.0)


def build_chunks_from_packet(packet: DealPacket) -> list[RAGChunk]:
    """Extract bounded document chunks from a DealPacket for hybrid indexing."""
    chunks: list[RAGChunk] = []
    sections: list[tuple[DocType, str]] = [
        ("seller_disclosure", packet.seller_disclosure.model_dump_json()),
        ("home_inspection", packet.home_inspection.model_dump_json()),
        ("hoa_bylaws", packet.hoa_bylaws.model_dump_json()),
        (
            "property_comps",
            " | ".join(comp.model_dump_json() for comp in packet.property_comps) or "no_comps",
        ),
    ]
    for idx, (doc_type, text) in enumerate(sections):
        bounded = text[: MAX_TOKENS_PER_CHUNK * 4]
        token_est = max(1, min(MAX_TOKENS_PER_CHUNK, len(bounded) // 4 or 1))
        chunks.append(
            RAGChunk(
                chunk_id=f"{packet.deal_id}:{doc_type}:{idx}",
                deal_id=packet.deal_id,
                doc_type=doc_type,
                content=bounded,
                token_estimate=token_est,
            )
        )
    return chunks


class HybridRAGStore:
    """Hybrid semantic (pgvector) + lexical (tsvector) RRF store."""

    HYBRID_RRF_SQL = """
    WITH semantic AS (
        SELECT chunk_id, deal_id, doc_type, content,
               ROW_NUMBER() OVER (ORDER BY embedding <=> %(query_vec)s::vector) AS rank
        FROM deal_document_chunks
        WHERE deal_id = %(deal_id)s
        LIMIT 20
    ),
    lexical AS (
        SELECT chunk_id, deal_id, doc_type, content,
               ROW_NUMBER() OVER (
                   ORDER BY ts_rank_cd(content_tsv, plainto_tsquery('english', %(query)s)) DESC
               ) AS rank
        FROM deal_document_chunks
        WHERE deal_id = %(deal_id)s
          AND content_tsv @@ plainto_tsquery('english', %(query)s)
        LIMIT 20
    )
    SELECT COALESCE(s.chunk_id, l.chunk_id) AS chunk_id,
           COALESCE(s.deal_id, l.deal_id) AS deal_id,
           COALESCE(s.doc_type, l.doc_type) AS doc_type,
           COALESCE(s.content, l.content) AS content,
           (COALESCE(1.0 / (60 + s.rank), 0.0) + COALESCE(1.0 / (60 + l.rank), 0.0)) AS rrf_score
    FROM semantic s
    FULL OUTER JOIN lexical l ON s.chunk_id = l.chunk_id
    ORDER BY rrf_score DESC
    LIMIT %(limit)s;
    """

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    @property
    def database_url(self) -> str:
        """Configured PostgreSQL connection string."""
        return self._database_url
