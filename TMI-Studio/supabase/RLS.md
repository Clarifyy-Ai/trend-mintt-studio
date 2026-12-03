# Supabase row security

Trend Mintt Studio does not require Supabase. SQLite under `%LOCALAPPDATA%\TrendMinttStudio\data` is the database that opens with no network.

If you set a Supabase URL and key in Settings:

- **Off** (default): the key is ignored.
- **Sync**: each copied record is written to SQLite first, then posted to `app_records`. A failed post leaves the local row in place.
- **Primary**: a read of those records tries Supabase and falls back to the local copy when the request fails.

Media files, episode renders, and the main `studio.db` tables are not uploaded. The SQL in `schema.sql` creates one JSON table and turns on row level security. It does not grant the anon or authenticated roles access. Add a policy that checks `auth.uid()` before you expose the table to a browser. Never commit a Supabase key, and do not put the service-role key in a website.
