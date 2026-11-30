-- Cover FK lookups used by workspace/project/job/clip deletion and joins.
create index if not exists assets_project_id_idx on public.assets(project_id);
create index if not exists assets_job_id_idx on public.assets(job_id);
create index if not exists assets_clip_id_idx on public.assets(clip_id);
create index if not exists audit_logs_actor_id_idx on public.audit_logs(actor_id);
create index if not exists brand_kits_created_by_idx on public.brand_kits(created_by);
create index if not exists clips_workspace_id_idx on public.clips(workspace_id);
create index if not exists jobs_created_by_idx on public.jobs(created_by);
create index if not exists jobs_project_id_idx on public.jobs(project_id);
create index if not exists projects_created_by_idx on public.projects(created_by);
create index if not exists publish_tasks_clip_id_idx on public.publish_tasks(clip_id);
create index if not exists publish_tasks_created_by_idx on public.publish_tasks(created_by);
create index if not exists publish_tasks_publishing_account_id_idx on public.publish_tasks(publishing_account_id);
create index if not exists publish_tasks_workspace_id_idx on public.publish_tasks(workspace_id);
create index if not exists publishing_accounts_connected_by_idx on public.publishing_accounts(connected_by);
create index if not exists usage_events_actor_id_idx on public.usage_events(actor_id);
create index if not exists workspace_members_user_id_idx on public.workspace_members(user_id);
create index if not exists workspaces_owner_id_idx on public.workspaces(owner_id);

-- Free-tier test workspace uses private files only. Increase after choosing an object-storage budget.
update storage.buckets set file_size_limit=52428800 where id='vfab-private';
