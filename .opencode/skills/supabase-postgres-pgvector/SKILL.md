---
name: supabase-postgres-pgvector
description: Supabase PostgreSQL 16, PgBouncer pooler rules, Alembic async migrations, pgvector HNSW search, and Storage uploads for ApplyOS.
---

# Supabase PostgreSQL & pgvector

Use this skill whenever touching SQLAlchemy engines, Alembic, pgvector search, atomic job claiming, or artifact uploads.

## Connection Rules

- Port `6543` is the PgBouncer transaction pooler. When creating an asyncpg engine against it, pass:

```python
connect_args={"statement_cache_size": 0}
```

This prevents `DuplicatePreparedStatementError` under transaction pooling.

- Port `5432` (Session Pooler / direct) is required for Alembic migrations and `AsyncPostgresSaver`.
- LangGraph checkpointer connection:

```python
AsyncConnection.connect(conninfo, autocommit=True, row_factory=dict_row)
```

with `LANGGRAPH_STRICT_MSGPACK=true` always set.

- Never block the FastAPI event loop with synchronous database calls; use `sqlalchemy.ext.asyncio` and `asyncpg`.

## Embeddings & Hybrid Search

- `BAAI/bge-small-en-v1.5` produces 384-dimensional vectors.
- L2-normalize every embedding before insertion so cosine distance (`<=>`) is exact:

```python
vector = vector / numpy.linalg.norm(vector)
```

- Combine full-text and vector signals in one query:

```sql
SELECT id,
       ts_rank_cd(jd_tsv, plainto_tsquery('english', :q)) AS text_score,
       1 - (jd_embedding <=> :vec) AS vector_score
FROM jobs_catalog
ORDER BY (0.4 * ts_rank_cd(jd_tsv, plainto_tsquery('english', :q))
          + 0.6 * (1 - (jd_embedding <=> :vec))) DESC
LIMIT :limit;
```

- Keep HNSW indexes on `experience_chunks.embedding`, `qa_memory.embedding`, and `jobs_catalog.jd_embedding` using `vector_cosine_ops`.

## Atomic Queue Claim

- Claim queued jobs inside an explicit transaction with row locks:

```sql
SELECT id
FROM jobs_catalog
WHERE status = 'queued'
ORDER BY is_starred DESC, apply_deadline ASC NULLS LAST, priority_score DESC
FOR UPDATE SKIP LOCKED
LIMIT 1;
```

Then update the claimed row to `running` before committing.

## Storage Uploads

- Compress screenshots with Pillow to WebP before upload:
  - `quality=80`
  - final size `< 80 KB`
- Upload to the private `applyos-artifacts` bucket and store only the object path in the database.
