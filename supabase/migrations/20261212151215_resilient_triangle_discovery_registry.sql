-- An invalid curated source must not roll back unrelated lead ingestion.
CREATE OR REPLACE FUNCTION public.btb_research_record_discovery_leads_v2(p_leads jsonb, p_sources jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
 entry jsonb; saved integer:=0; skipped integer:=0; cardinality_conflicts integer:=0;
 url text; source text; org text; town text; claimed_host text; stage text:='start';
 source_position integer; accepted jsonb:='{}'::jsonb; accepted_count integer:=0;
 rejected_positions integer[]:=array[]::integer[];
begin
 perform public.btb_research_authorize();
 if not coalesce((select enabled from public.btb_research_settings where id=true),false)
 then return jsonb_build_object('saved',0,'skipped',0,'paused',true);end if;
 if jsonb_typeof(p_sources) is distinct from 'array'
  or jsonb_array_length(p_sources) not between 1 and 75
  or octet_length(p_sources::text)>70000
  or jsonb_typeof(p_leads) is distinct from 'array'
  or jsonb_array_length(p_leads)>80
  or octet_length(p_leads::text)>100000
 then raise exception 'Invalid curated source or lead batch' using errcode='22023';end if;
 -- Validate before touching the registry. Report positions instead of echoing input.
 for entry,source_position in
  select value,ordinality from jsonb_array_elements(p_sources) with ordinality
 loop
  source:=entry->>'source_url';
  org:=entry->>'organizer';
  town:=entry->>'city';
  claimed_host:=split_part(coalesce(source,''),'/',3);
  if source is null or length(source)>1200
    or source !~ '^https://[A-Za-z0-9.-]+(/[^[:space:]<>@?#]*)?$'
    or (claimed_host !~ '^[A-Za-z0-9][A-Za-z0-9.-]{3,240}[.](com|org|net|gov|edu|us|co)$'
      and source<>'https://linktr.ee/hummingbirdmarketnc')
    or claimed_host ~* '(^|[.])(localhost|local|internal)$'
    or length(coalesce(org,'')) not between 2 and 120
    or length(coalesce(town,'')) not between 3 and 80
    or (source='https://linktr.ee/hummingbirdmarketnc'
      and (org is distinct from 'Hummingbird Market application links' or town is distinct from 'Raleigh'))
    or accepted ? source
  then
   rejected_positions:=array_append(rejected_positions,source_position);
   continue;
  end if;
  accepted:=accepted||jsonb_build_object(source,entry);
  accepted_count:=accepted_count+1;
 end loop;
 if accepted_count=0
 then raise exception 'Invalid code-defined official source' using errcode='22023';end if;

 -- Both scheduled discovery and manual source sync can run at the same time.
 perform pg_advisory_xact_lock(hashtextextended('btb:triangle-discovery-registry',0));
 perform set_config('btb.discovery_bulk_ingest','on',true);
 -- An incomplete batch cannot tell us which previously reviewed sources to retire.
 -- Preserve existing entries on partial sync, but only accept leads from the valid subset.
 if cardinality(rejected_positions)=0 then
  stage:='registry_reset';
  for source in select r.source_url from btb_private.triangle_research_sources r where r.active order by r.source_url loop
   update btb_private.triangle_research_sources r set active=false where r.source_url=source;
  end loop;
 end if;
 for source,entry in select key,value from jsonb_each(accepted) order by key loop
  org:=entry->>'organizer';
  town:=entry->>'city';
  stage:='source_upsert';
  insert into btb_private.triangle_research_sources(source_url,organizer,city,active)
  values(source,org,town,true)
  on conflict(source_url) do update set
   organizer=excluded.organizer,city=excluded.city,active=true,updated_at=now();
 end loop;
 for entry in select value from jsonb_array_elements(p_leads) loop
  url:=entry->>'target_url'; source:=entry->>'source_url';
  org:=entry->>'organizer';town:=entry->>'city';
  if url is null or length(url)>1200
    or url !~ '^https://[A-Za-z0-9.-]+(/[^[:space:]<>@]*)?([?][^[:space:]<>@]*)?$'
    or url ~* '^https://(localhost|127[.]|10[.]|192[.]168[.]|169[.]254[.]|172[.](1[6-9]|2[0-9]|3[01])[.])'
    or source is null
    or not (accepted ? source)
    or not exists(
      select 1 from btb_private.triangle_research_sources s
      where s.source_url=source and s.active and s.organizer=org and s.city=town)
    or length(coalesce(entry->>'title','')) not between 3 and 160
  then skipped:=skipped+1;continue;end if;
  begin
   stage:='lead_upsert';
   insert into btb_private.triangle_discovery_leads(
    target_url,source_url,title,organizer,city,notes,review_state)
   values(url,source,entry->>'title',org,town,left(coalesce(entry->>'notes',''),500),'monitoring')
   on conflict(target_url) do update set
    last_seen=now(),source_url=excluded.source_url
   where btb_private.triangle_discovery_leads.organizer=excluded.organizer
     and btb_private.triangle_discovery_leads.city=excluded.city;
   if found then saved:=saved+1;
   else skipped:=skipped+1;end if;
  exception when cardinality_violation then
   -- Skip only this URL, keep all other independent verified leads.
   -- Record the failure category without exposing source content.
   cardinality_conflicts:=cardinality_conflicts+1;
   skipped:=skipped+1;
  end;
 end loop;
 perform set_config('btb.discovery_bulk_ingest','off',true);
 -- Final reconciliation occurs in a second authenticated RPC after commit.
 stage:='return_summary';
 return jsonb_build_object('saved',saved,'skipped',skipped,
  'cardinality_conflicts',cardinality_conflicts,
  'accepted_sources',accepted_count,'rejected_source_positions',to_jsonb(rejected_positions),
  'approved_sources',(select count(*) from btb_private.triangle_research_sources where active));
exception when cardinality_violation then
 return jsonb_build_object('failed',true,'sqlstate','21000','stage',stage,'saved',0,'skipped',0);
end $function$
;
