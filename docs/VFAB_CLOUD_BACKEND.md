# VFAB cloud backend foundation

This change adds the first reusable cloud layer without changing the existing local-first clipper.

## Infrastructure already provisioned

- Supabase project: `vfab-ai-platform`
- Region: Mumbai (`ap-south-1`)
- Project ref: `puasjdfyxtzqlynwulqp`
- Supabase organization: `VFAB` (Free plan at time of setup)
- Cost quote returned by Supabase for project creation: **$0/month**

The database migrations were applied to the live project and checked with Supabase's project linter. Security, performance and health checks returned no current warnings.

## Data model

The database includes profiles, workspaces and workspace roles, projects, jobs, ranked clips, media asset metadata, brand kits, publishing-account references, publish tasks, usage events and audit logs.

Row Level Security is enabled on all application tables. Database triggers also reject child records that reference parent projects, jobs, clips or publishing accounts from a different workspace. A new Auth user receives a profile and a personal workspace. Usage metering and audit-log writes are not allowed from end-user sessions. OAuth credentials must be held in a server-side secret store; `publishing_accounts.credential_ref` is only a reference, never a raw token.

The private Storage bucket is `vfab-private`; object paths must be rooted at the workspace UUID. Storage policies use workspace membership and role checks. The Free-tier test bucket has a 50 MiB per-object ceiling; the Python client enforces the same limit.

## Python client

`streamclipper.cloud.SupabaseClient` uses Python's standard library; it does not add a runtime dependency. It supports:
- Supabase email/password sign-up and sign-in, refresh, and current-user lookup.
- Workspace list/create.
- Project, job and ranked-clip reads; project and job creation, job status updates, clip upserts, and sign-out.
- Private Storage upload and expiring signed download URLs.

It uses a publishable/anon key plus the signed-in user's access token. Do not put a Supabase service-role key in the desktop, Android, browser, or a distributed client.

## Optional AI provider

The existing story-analysis pipeline also supports OpenAI Chat Completions through the standard-library HTTP transport. Set `OPENAI_API_KEY` in the trusted process environment and select `openai` in Advanced options. The default model is `gpt-6.2-sol` for strong clip analysis at lower cost; set `OPENAI_MODEL=gpt-6.2-astra` for the flagship reasoning model. Both support the Chat Completions endpoint used by this adapter. The request uses JSON mode and `store: false`. API usage is billed separately by OpenAI; check the live model pricing before processing long recordings. Keys are never stored in source control or sent to browsers.

## Configuration

Set these server-side or in a local environment before creating a client. On Windows PowerShell, use:

```powershell
$env:SUPABASE_URL = "https://puasjdfyxtzqlynwulqp.supabase.co"
$env:SUPABASE_PUBLISHABLE_KEY = "<your Supabase publishable key>"
$env:OPENAI_API_KEY = "<optional OpenAI API key>"\n$env:OPENAI_MODEL = "gpt-6.2-sol"
```

The OpenAI key is optional. Without it, Ollama and Gemini remain selectable only when their services/credentials are available. These values belong in environment settings, not in source code or screenshots.

```text
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
```

For older projects, `SUPABASE_ANON_KEY` is accepted as a compatibility fallback. The client rejects non-HTTPS project URLs.

## Important product boundary

This is a backend foundation, not yet a complete cloud SaaS release. The current dashboard and local `JobStore` still run on a single workspace and are not yet wired to Supabase sign-in, per-user job isolation, cloud queue workers, or cloud object-storage playback. Those integrations need to be built and tested before enabling multi-user cloud mode.

The existing Render blueprint remains a paid, private, single-owner configuration. No Render service has been deployed by this change. Do not expose the current dashboard as a multi-user app.

## Tests

`tests/test_cloud.py` exercises request construction, bearer-token propagation, scoped reads, sign-out, object-path validation, upload-size limits and password checks with a fake HTTP transport. It requires no real credentials or network.
