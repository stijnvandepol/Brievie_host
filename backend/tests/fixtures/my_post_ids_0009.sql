CREATE OR REPLACE FUNCTION public.brievie_my_post_ids(uid uuid) RETURNS uuid[]
LANGUAGE sql STABLE PARALLEL SAFE SECURITY INVOKER SET search_path = ''
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{}') FROM (
    SELECT p.id FROM public.people_person p
     WHERE p.user_id = uid AND p.kind = 'person'
    UNION ALL
    SELECT p.id FROM public.people_person p
     WHERE p.managed_by_id = uid AND p.user_id IS NULL AND p.kind = 'person'
    UNION ALL
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE dm.user_id = uid AND w.departments_enabled) s
$$
