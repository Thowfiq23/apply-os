---
name: supabase-cli-operations
description: Headless Supabase CLI workflow, project linking, schema inspection, Alembic migration execution, Storage bucket setup, and safe DB verification for ApplyOS.
---

# Supabase CLI Operations

Use this skill for any Supabase project linking, remote schema inspection, Alembic migration, Storage bucket, or database verification task.

## Credential Handling

- Load `.env` values (`SUPABASE_ACCESS_TOKEN`, `SUPABASE_PROJECT_REF`, `DATABASE_DIRECT_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`) inside the subprocess environment only.
- Never print, echo, log, or commit any credential value.
- PowerShell loader pattern:

```powershell
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
    [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim(), 'Process')
  }
}
```

## Linking

- Always run the CLI through `npx --yes supabase@latest ...`.
- Export `SUPABASE_ACCESS_TOKEN` from the process environment so no interactive browser login is needed.
- Link with:

```powershell
npx --yes supabase@latest link --project-ref $env:SUPABASE_PROJECT_REF
```

- Never run `supabase db reset` against a remote cloud project.
- Set `SUPABASE_DB_PASSWORD` in the process environment only when the CLI needs the database password; never pass it as a visible argument.

## Migrations

- Manage schema migrations exclusively through Alembic:

```powershell
backend\.venv\Scripts\python -m alembic -c backend/alembic.ini upgrade head
```

- Alembic must use `DATABASE_DIRECT_URL` (port 5432 Session Pooler), never the 6543 transaction pooler.
- LangGraph owns `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, and `checkpoint_migrations`; never create, alter, or drop those tables through Alembic.

## Storage Bucket

- Use `supabase-py`:

```python
from supabase import create_client

client = create_client(supabase_url, service_role_key)
existing = {bucket.name for bucket in client.storage.list_buckets()}
if bucket_name not in existing:
    client.storage.create_bucket(bucket_name, options={"public": False})
```

- The `applyos-artifacts` bucket must be private (`public=False`) and creation must be idempotent.

## Verification

- Verify the 7 application tables (`user_vault`, `experience_chunks`, `qa_memory`, `jobs_catalog`, `application_logs`, `quota_ledger`, `ats_rate_limits`), the `vector` extension, and the `applyos-artifacts` bucket.
- Print only booleans, table names, and counts — never DSNs or keys.
