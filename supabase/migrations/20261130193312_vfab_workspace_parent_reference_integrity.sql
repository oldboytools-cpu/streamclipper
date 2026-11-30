-- Prevent cross-workspace parent references even when a caller belongs to multiple workspaces.
create or replace function private.validate_workspace_parent_refs()
returns trigger language plpgsql set search_path = ''
as $$
begin
  if tg_table_name = 'jobs' then
    if new.project_id is not null and not exists (
      select 1 from public.projects p
      where p.id = new.project_id and p.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Project must belong to the same workspace as the job';
    end if;

  elsif tg_table_name = 'clips' then
    if not exists (
      select 1 from public.jobs j
      where j.id = new.job_id and j.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Job must belong to the same workspace as the clip';
    end if;

  elsif tg_table_name = 'assets' then
    if new.project_id is not null and not exists (
      select 1 from public.projects p
      where p.id = new.project_id and p.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Project must belong to the same workspace as the asset';
    end if;
    if new.job_id is not null and not exists (
      select 1 from public.jobs j
      where j.id = new.job_id and j.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Job must belong to the same workspace as the asset';
    end if;
    if new.clip_id is not null and not exists (
      select 1 from public.clips c
      where c.id = new.clip_id and c.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Clip must belong to the same workspace as the asset';
    end if;

  elsif tg_table_name = 'publish_tasks' then
    if not exists (
      select 1 from public.clips c
      where c.id = new.clip_id and c.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Clip must belong to the same workspace as the publish task';
    end if;
    if new.publishing_account_id is not null and not exists (
      select 1 from public.publishing_accounts pa
      where pa.id = new.publishing_account_id and pa.workspace_id = new.workspace_id
    ) then
      raise exception using errcode = '23503',
        message = 'Publishing account must belong to the same workspace as the publish task';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists validate_job_workspace_refs on public.jobs;
create trigger validate_job_workspace_refs
before insert or update of project_id, workspace_id on public.jobs
for each row execute function private.validate_workspace_parent_refs();

drop trigger if exists validate_clip_workspace_refs on public.clips;
create trigger validate_clip_workspace_refs
before insert or update of job_id, workspace_id on public.clips
for each row execute function private.validate_workspace_parent_refs();

drop trigger if exists validate_asset_workspace_refs on public.assets;
create trigger validate_asset_workspace_refs
before insert or update of project_id, job_id, clip_id, workspace_id on public.assets
for each row execute function private.validate_workspace_parent_refs();

drop trigger if exists validate_publish_task_workspace_refs on public.publish_tasks;
create trigger validate_publish_task_workspace_refs
before insert or update of clip_id, publishing_account_id, workspace_id on public.publish_tasks
for each row execute function private.validate_workspace_parent_refs();

comment on function private.validate_workspace_parent_refs() is
'Rejects child rows that point to a project, job, clip or publishing account in another workspace.';
