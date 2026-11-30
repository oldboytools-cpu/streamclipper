-- VFAB AI: baseline multi-tenant schema. Applied to project puasjdfyxtzqlynwulqp.
create extension if not exists pgcrypto;
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create or replace function private.touch_updated_at()
returns trigger language plpgsql set search_path = ''
as $$
begin new.updated_at = now(); return new; end;
$$;

create or replace function private.has_workspace_access(p_workspace_id uuid, p_user_id uuid default auth.uid())
returns boolean language sql stable security definer set search_path = ''
as $$
  select exists (
    select 1 from public.workspace_members wm
    where wm.workspace_id = p_workspace_id and wm.user_id = p_user_id
  );
$$;

create or replace function private.has_workspace_role(p_workspace_id uuid, p_user_id uuid, p_roles text[])
returns boolean language sql stable security definer set search_path = ''
as $$
  select exists (
    select 1 from public.workspace_members wm
    where wm.workspace_id = p_workspace_id and wm.user_id = p_user_id
      and wm.role = any(p_roles)
  );
$$;

create or replace function private.add_workspace_owner()
returns trigger language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.workspace_members(workspace_id,user_id,role)
  values (new.id,new.owner_id,'owner')
  on conflict (workspace_id,user_id) do nothing;
  return new;
end;
$$;

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  display_name text,
  avatar_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) between 1 and 120),
  owner_id uuid not null references auth.users(id) on delete restrict,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.workspace_members (
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null default 'member' check (role in ('owner','admin','editor','viewer','member')),
  created_at timestamptz not null default now(),
  primary key (workspace_id,user_id)
);

create trigger workspace_owner_membership after insert on public.workspaces
for each row execute function private.add_workspace_owner();

create table public.projects (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  created_by uuid not null references auth.users(id) on delete restrict,
  name text not null default 'Untitled project',
  source_url text,
  source_type text not null default 'unknown' check (source_type in ('youtube','twitch','kick','upload','live','unknown')),
  status text not null default 'draft' check (status in ('draft','queued','processing','completed','failed','archived')),
  settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.jobs (
  id text primary key,
  project_id uuid references public.projects(id) on delete set null,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  created_by uuid not null references auth.users(id) on delete restrict,
  kind text not null check (kind in ('vod','live','upload','render','export','other')),
  status text not null default 'queued' check (status in ('queued','running','completed','failed','cancelled','stopped','interrupted')),
  stage text not null default 'queued',
  progress jsonb not null default '{}'::jsonb,
  input jsonb not null default '{}'::jsonb,
  options jsonb not null default '{}'::jsonb,
  error_message text,
  created_at timestamptz not null default now(),
  started_at timestamptz,
  ended_at timestamptz,
  updated_at timestamptz not null default now()
);

create table public.clips (
  id uuid primary key default gen_random_uuid(),
  job_id text not null references public.jobs(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  rank integer not null check (rank > 0),
  clip_key text not null,
  title text,
  category text,
  score numeric(8,3),
  start_seconds numeric(12,3),
  end_seconds numeric(12,3),
  reason text,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique(job_id,clip_key)
);

create table public.assets (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  project_id uuid references public.projects(id) on delete set null,
  job_id text references public.jobs(id) on delete cascade,
  clip_id uuid references public.clips(id) on delete cascade,
  bucket_id text not null default 'vfab-private',
  object_path text not null,
  asset_type text not null check (asset_type in ('source','render','thumbnail','caption','draft','brand','other')),
  mime_type text,
  byte_size bigint check (byte_size is null or byte_size >= 0),
  checksum_sha256 text,
  created_at timestamptz not null default now(),
  unique(bucket_id,object_path)
);

create table public.brand_kits (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  name text not null default 'Default brand kit',
  config jsonb not null default '{}'::jsonb,
  is_default boolean not null default false,
  created_by uuid not null references auth.users(id) on delete restrict,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index brand_kits_one_default_per_workspace on public.brand_kits(workspace_id) where is_default;

create table public.publishing_accounts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  platform text not null check (platform in ('youtube','instagram','tiktok','twitch','other')),
  external_account_id text,
  display_label text,
  credential_ref text,
  scopes text[] not null default '{}',
  status text not null default 'disconnected' check (status in ('disconnected','connected','expired','revoked','error')),
  metadata jsonb not null default '{}'::jsonb,
  connected_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(workspace_id,platform,external_account_id)
);

create table public.publish_tasks (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  clip_id uuid not null references public.clips(id) on delete cascade,
  publishing_account_id uuid references public.publishing_accounts(id) on delete set null,
  platform text not null check (platform in ('youtube','instagram','tiktok','other')),
  status text not null default 'draft' check (status in ('draft','scheduled','uploading','published','failed','cancelled')),
  scheduled_at timestamptz,
  published_at timestamptz,
  request_metadata jsonb not null default '{}'::jsonb,
  result_metadata jsonb not null default '{}'::jsonb,
  error_message text,
  created_by uuid not null references auth.users(id) on delete restrict,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.usage_events (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  actor_id uuid references auth.users(id) on delete set null,
  event_type text not null,
  quantity numeric(16,3) not null default 1 check (quantity >= 0),
  unit text not null default 'event',
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table public.audit_logs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  actor_id uuid references auth.users(id) on delete set null,
  action text not null,
  resource_type text,
  resource_id text,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index projects_workspace_created_idx on public.projects(workspace_id,created_at desc);
create index jobs_workspace_created_idx on public.jobs(workspace_id,created_at desc);
create index jobs_status_created_idx on public.jobs(status,created_at);
create index clips_job_rank_idx on public.clips(job_id,rank);
create index assets_workspace_created_idx on public.assets(workspace_id,created_at desc);
create index publish_tasks_due_idx on public.publish_tasks(status,scheduled_at) where status='scheduled';
create index usage_workspace_created_idx on public.usage_events(workspace_id,created_at desc);
create index audit_workspace_created_idx on public.audit_logs(workspace_id,created_at desc);

do $$
declare t text;
begin
  foreach t in array array['profiles','workspaces','projects','jobs','brand_kits','publishing_accounts','publish_tasks'] loop
    execute format('create trigger touch_updated_at before update on public.%I for each row execute function private.touch_updated_at()',t);
  end loop;
end $$;

alter table public.profiles enable row level security;
alter table public.workspaces enable row level security;
alter table public.workspace_members enable row level security;
alter table public.projects enable row level security;
alter table public.jobs enable row level security;
alter table public.clips enable row level security;
alter table public.assets enable row level security;
alter table public.brand_kits enable row level security;
alter table public.publishing_accounts enable row level security;
alter table public.publish_tasks enable row level security;
alter table public.usage_events enable row level security;
alter table public.audit_logs enable row level security;

create policy "profile read own" on public.profiles for select to authenticated using (id=(select auth.uid()));
create policy "profile insert own" on public.profiles for insert to authenticated with check (id=(select auth.uid()));
create policy "profile update own" on public.profiles for update to authenticated using (id=(select auth.uid())) with check (id=(select auth.uid()));

create policy "workspace members can read workspace" on public.workspaces for select to authenticated using (private.has_workspace_access(id));
create policy "authenticated users can create owned workspace" on public.workspaces for insert to authenticated with check (owner_id=(select auth.uid()));
create policy "workspace admins can update" on public.workspaces for update to authenticated using (private.has_workspace_role(id,(select auth.uid()),array['owner','admin'])) with check (private.has_workspace_role(id,(select auth.uid()),array['owner','admin']));
create policy "workspace owners can delete" on public.workspaces for delete to authenticated using (private.has_workspace_role(id,(select auth.uid()),array['owner']));

create policy "members can read membership" on public.workspace_members for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "admins can add members" on public.workspace_members for insert to authenticated with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));
create policy "admins can update members" on public.workspace_members for update to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));
create policy "admins can remove members" on public.workspace_members for delete to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "workspace members can read projects" on public.projects for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors can create projects" on public.projects for insert to authenticated with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update projects" on public.projects for update to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "admins can delete projects" on public.projects for delete to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "workspace members can read jobs" on public.jobs for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors can create jobs" on public.jobs for insert to authenticated with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update jobs" on public.jobs for update to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "admins can delete jobs" on public.jobs for delete to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "workspace members can read clips" on public.clips for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors can create clips" on public.clips for insert to authenticated with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update clips" on public.clips for update to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "admins can delete clips" on public.clips for delete to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "workspace members can read assets" on public.assets for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors can create assets" on public.assets for insert to authenticated with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update assets" on public.assets for update to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "admins can delete assets" on public.assets for delete to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "members can read brand kits" on public.brand_kits for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors can manage brand kits" on public.brand_kits for all to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));

create policy "members can read publishing accounts" on public.publishing_accounts for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "admins manage publishing accounts" on public.publishing_accounts for all to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin'])) with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

create policy "members can read publish tasks" on public.publish_tasks for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "editors manage publish tasks" on public.publish_tasks for all to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor'])) with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));

create policy "members can read usage events" on public.usage_events for select to authenticated using (private.has_workspace_access(workspace_id));
create policy "members can add usage events" on public.usage_events for insert to authenticated with check (actor_id=(select auth.uid()) and private.has_workspace_access(workspace_id));

create policy "admins can read audit logs" on public.audit_logs for select to authenticated using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));
create policy "members can write audit logs" on public.audit_logs for insert to authenticated with check (actor_id=(select auth.uid()) and private.has_workspace_access(workspace_id));

insert into storage.buckets(id,name,public,file_size_limit)
values ('vfab-private','vfab-private',false,2147483648)
on conflict (id) do update set public=false;

create policy "workspace members read own assets" on storage.objects for select to authenticated
using (bucket_id='vfab-private'
  and (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  and private.has_workspace_access(((storage.foldername(name))[1])::uuid));

create policy "workspace editors upload own assets" on storage.objects for insert to authenticated
with check (bucket_id='vfab-private'
  and (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  and private.has_workspace_role(((storage.foldername(name))[1])::uuid,(select auth.uid()),array['owner','admin','editor']));

create policy "workspace editors update own assets" on storage.objects for update to authenticated
using (bucket_id='vfab-private'
  and (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  and private.has_workspace_role(((storage.foldername(name))[1])::uuid,(select auth.uid()),array['owner','admin','editor']))
with check (bucket_id='vfab-private'
  and (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  and private.has_workspace_role(((storage.foldername(name))[1])::uuid,(select auth.uid()),array['owner','admin','editor']));

create policy "workspace admins delete own assets" on storage.objects for delete to authenticated
using (bucket_id='vfab-private'
  and (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  and private.has_workspace_role(((storage.foldername(name))[1])::uuid,(select auth.uid()),array['owner','admin']));
