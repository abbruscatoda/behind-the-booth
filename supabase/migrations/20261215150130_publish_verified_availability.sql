-- Staging defaults to needs_recheck for drafts. The guarded publishers must
-- set the verified intake status when they promote a draft to the public board.
DO $migration$
DECLARE
 target regprocedure;
 definition text;
 old_fragment text;
 new_fragment text;
BEGIN
 FOR target,old_fragment,new_fragment IN
  SELECT * FROM (VALUES
   ('public.btb_research_publish_discovery(jsonb)'::regprocedure,
    $old$market_id=m_id,occurrence_id=occurrence,publication='published',$old$,
    $new$market_id=m_id,occurrence_id=occurrence,publication='published',availability=c->>'availability',$new$),
   ('public.btb_research_publish_form(jsonb,uuid,timestamp with time zone)'::regprocedure,
    $old$publication='published',review_state='verified',review_reason='',$old$,
    $new$publication='published',availability=c->>'availability',review_state='verified',review_reason='',$new$),
   ('public.btb_research_apply(uuid,jsonb,timestamp with time zone)'::regprocedure,
    $old$select m.* into market from public.markets m where m.id=item.market_id and not m.is_sample;$old$,
    $new$select m.* into market from public.markets m where m.id=item.market_id and not m.is_sample and not m.is_hidden;$new$)
  ) AS patches(target,old_fragment,new_fragment)
 LOOP
  SELECT pg_get_functiondef(target) INTO definition;
  IF position(new_fragment IN definition)>0 THEN CONTINUE;END IF;
  IF length(definition)-length(replace(definition,old_fragment,''))<>length(old_fragment) THEN
   RAISE EXCEPTION 'Verification function % changed; apply the availability fix to its current guarded publication path',target;
  END IF;
  EXECUTE replace(definition,old_fragment,new_fragment);
 END LOOP;
END; $migration$;
