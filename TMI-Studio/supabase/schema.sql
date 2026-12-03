-- Optional Supabase tables for Trend Mintt Studio.
-- The desktop app keeps SQLite as the database that must work offline.
-- Apply this in the Supabase SQL editor only if you turn sync or primary mode on.
-- Do not put API keys in this file.

create table if not exists public.app_records (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

alter table public.app_records enable row level security;

-- The desktop app uses the key you paste into Settings from this computer only.
-- If you later expose the table to a browser, do not use the service-role key there.
-- A signed-in user should see only their own rows. This policy is a starting point
-- for a future user_id column; until you add auth.uid(), keep the table private
-- and do not grant anon insert/select.

revoke all on table public.app_records from anon, authenticated;

-- Example once a user_id column exists:
-- create policy "own rows" on public.app_records
--   for all to authenticated
--   using (user_id = auth.uid())
--   with check (user_id = auth.uid());
