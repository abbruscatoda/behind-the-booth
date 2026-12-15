-- Reconcile the same reviewed CCS event when its organizer page and live
-- application both confirm new dates. Keep the published opportunity ID.
DO $migration$
DECLARE definition text; original text; replacement text;
BEGIN
 SELECT pg_get_functiondef('public.btb_research_publish_community_call(jsonb)'::regprocedure) INTO definition;
 FOR original,replacement IN SELECT * FROM (VALUES
  ($old$inbox_id uuid;$old$,$new$inbox_id uuid; ccs_event boolean; rescheduled boolean:=false; same_event_count integer;$new$),
  ($old$ IF expected_id IS NOT NULL AND expected_id IS DISTINCT FROM old.id THEN$old$,$new$
 ccs_event:=p_result->>'source_key'='ccs-raleigh-sumner'
  AND event_url ~ '^https://ccs-raleigh[.]com/events/[a-z0-9-]+/$'
  AND cfg->'sources' ? (c->>'application_url')
  AND c->>'application_method'='form';
 IF ccs_event AND old.id IS NOT NULL AND (old.source_url IS DISTINCT FROM event_url OR old.title IS DISTINCT FROM c->>'title') THEN
  RETURN jsonb_build_object('action','skipped','reason','The shared application date belongs to another event.');
 END IF;
 IF ccs_event AND old.id IS NULL AND expected_id IS NULL AND m.id IS NOT NULL THEN
  SELECT count(*) INTO same_event_count FROM public.vendor_opportunities o
  WHERE o.market_id=m.id AND o.source_url=event_url AND o.title=c->>'title'
   AND o.application_url=c->>'application_url' AND o.starts_on>=(now() AT TIME ZONE 'America/New_York')::date;
  IF same_event_count>1 THEN
   RETURN jsonb_build_object('action','skipped','reason','More than one listing uses this CCS event page.');
  ELSIF same_event_count=1 THEN
   SELECT * INTO old FROM public.vendor_opportunities o
   WHERE o.market_id=m.id AND o.source_url=event_url AND o.title=c->>'title'
    AND o.application_url=c->>'application_url' AND o.starts_on>=(now() AT TIME ZONE 'America/New_York')::date
   FOR UPDATE;
   IF NOT FOUND OR (p_result->'ccs_calendar_match') IS DISTINCT FROM 'true'::jsonb
    OR c->>'availability'<>'open' OR old.availability='closed' OR old.updated_at>checked
    OR old.deadline IS NOT NULL OR old.deadline_date IS NOT NULL OR old.opens_on IS NOT NULL
    OR NOT EXISTS (SELECT 1 FROM jsonb_array_elements(p_result->'receipts') r
     WHERE r->>'role'='event' AND r->>'url'=event_url
      AND position(day::text IN r->>'text')>0 AND position(last_day::text IN r->>'text')>0)
    OR NOT EXISTS (SELECT 1 FROM jsonb_array_elements(p_result->'receipts') r
     WHERE r->>'role'='application' AND r->>'url'=c->>'application_url' AND r->>'form_state'='accepting')
   THEN RETURN jsonb_build_object('action','skipped','reason','A date change needs current calendar and form evidence.');END IF;
   rescheduled:=true;
  END IF;
 END IF;
 IF expected_id IS NOT NULL AND expected_id IS DISTINCT FROM old.id THEN$new$),
  ($old$   opens_on=CASE WHEN expected_id IS NOT NULL THEN coalesce(opening,old.opens_on) ELSE opening END,$old$,$new$
   starts_on=CASE WHEN rescheduled THEN day ELSE old.starts_on END,
   ends_on=CASE WHEN rescheduled THEN last_day ELSE old.ends_on END,
   occurrence_id=CASE WHEN rescheduled THEN occurrence ELSE old.occurrence_id END,
   opens_on=CASE WHEN expected_id IS NOT NULL THEN coalesce(opening,old.opens_on) ELSE opening END,$new$),
  ($old$ FOR inbox_id IN SELECT id FROM btb_private.community_discovery_inbox$old$,$new$
 IF rescheduled THEN
  UPDATE btb_private.community_discovery_inbox i
  SET proposal=i.proposal || jsonb_build_object('starts_on',day,'ends_on',last_day),
      last_checked_at=now(),reason='The organizer calendar and selectable vendor form agree on the new dates.'
  WHERE i.opportunity_id=opp AND i.state='published' AND i.proposal->>'application_url'=c->>'application_url'
   AND i.proposal->>'starts_on'=old.starts_on::text AND i.proposal->>'ends_on'=old.ends_on::text;
 END IF;
 FOR inbox_id IN SELECT id FROM btb_private.community_discovery_inbox$new$),
  ($old$'created',old.id IS NULL);$old$,$new$'created',old.id IS NULL,'rescheduled',rescheduled);$new$)
 ) AS changes(original,replacement)
 LOOP
  IF position(replacement IN definition)>0 THEN CONTINUE;END IF;
  IF length(definition)-length(replace(definition,original,''))<>length(original) THEN
   RAISE EXCEPTION 'Community publisher changed; apply the CCS reconciliation to its current guarded path';
  END IF;
  definition:=replace(definition,original,replacement);
 END LOOP;
 EXECUTE definition;
END; $migration$;
