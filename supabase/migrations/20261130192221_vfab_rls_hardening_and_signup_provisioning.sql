-- Harden membership/publishing/usage/audit policies and provision a personal workspace on signup.
grant usage on schema private to authenticated;
revoke all on function private.has_workspace_access(uuid,uuid) from public,anon;
revoke all on function private.has_workspace_role(uuid,uuid,text[]) from public,anon;
grant execute on function private.has_workspace_access(uuid,uuid) to authenticated;
grant execute on function private.has_workspace_role(uuid,uuid,text[]) to authenticated;

drop policy if exists "admins can add members" on public.workspace_members;
drop policy if exists "admins can update members" on public.workspace_members;
drop policy if exists "admins can remove members" on public.workspace_members;

drop policy if exists "editors can manage brand kits" on public.brand_kits;
create policy "editors can create brand kits" on public.brand_kits for insert to authenticated
with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update brand kits" on public.brand_kits for update to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']))
with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "admins can delete brand kits" on public.brand_kits for delete to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

drop policy if exists "admins manage publishing accounts" on public.publishing_accounts;
create policy "admins can create publishing accounts" on public.publishing_accounts for insert to authenticated
with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));
create policy "admins can update publishing accounts" on public.publishing_accounts for update to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']))
with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));
create policy "admins can delete publishing accounts" on public.publishing_accounts for delete to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin']));

drop policy if exists "editors manage publish tasks" on public.publish_tasks;
create policy "editors can create publish tasks" on public.publish_tasks for insert to authenticated
with check (created_by=(select auth.uid()) and private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can update publish tasks" on public.publish_tasks for update to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']))
with check (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));
create policy "editors can delete publish tasks" on public.publish_tasks for delete to authenticated
using (private.has_workspace_role(workspace_id,(select auth.uid()),array['owner','admin','editor']));

drop policy if exists "members can add usage events" on public.usage_events;
drop policy if exists "members can write audit logs" on public.audit_logs;

create or replace function private.provision_new_user()
returns trigger language plpgsql security definer set search_path = ''
as $$
declare v_name text;
begin
  v_name := coalesce(
    nullif(trim(new.raw_user_meta_data ->> 'name'),''),
    nullif(trim(new.raw_user_meta_data ->> 'full_name'),''),
    nullif(split_part(coalesce(new.email,'creator'),'@',1),''),
    'Creator'
  );
  insert into public.profiles(id,display_name) values (new.id,v_name)
  on conflict (id) do nothing;
  insert into public.workspaces(name,owner_id) values ('My Workspace',new.id);
  return new;
end;
$$;

drop trigger if exists on_auth_user_created_vfab on auth.users;
create trigger on_auth_user_created_vfab after insert on auth.users
for each row execute function private.provision_new_user();

comment on table public.usage_events is 'Usage metering records; writes are server-side only so clients cannot forge quota or billing events.';
comment on table public.audit_logs is 'Audit trail; writes are server-side only to preserve integrity.';
comment on table public.publishing_accounts is 'Store credential references only; never store raw OAuth access or refresh tokens in this table.';
