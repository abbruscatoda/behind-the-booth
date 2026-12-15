-- Only the intake status of these reviewed legacy listings may be refreshed.
-- Automation holds still block changes to publication and other editorial facts.
CREATE FUNCTION btb_private.official_hub_intake_eligible(o public.vendor_opportunities)
RETURNS boolean LANGUAGE sql STABLE SET search_path='' AS $$
 SELECT o.publication='published' AND o.automation_hold AND o.review_state='verified'
  AND o.verification_policy='manual-official-application-hub-v1'
  AND o.availability='open' AND o.ends_on >= (now() AT TIME ZONE 'America/New_York')::date
  AND (o.deadline IS NULL OR o.deadline>now())
  AND (o.deadline_date IS NULL OR o.deadline_date >= (now() AT TIME ZONE 'America/New_York')::date)
  AND EXISTS (SELECT 1 FROM public.markets m
   WHERE m.id=o.market_id AND NOT m.is_hidden AND NOT m.is_sample AND m.state='NC'
    AND m.city=o.city AND m.organizer=o.organizer AND (
     (m.slug='brewgaloo' AND o.organizer='Shop Local Raleigh' AND o.city='Raleigh'
      AND o.title='Brewgaloo 2027 — Vendor Applications'
      AND o.source_url='https://shoplocalraleigh.org/brewgaloo/'
      AND o.application_url='https://shoplocalraleigh.org/brewgaloo/brewgaloo-applications/')
     OR (m.slug='kept-vintage-market' AND o.organizer='The Patchwork Market' AND o.city='Durham'
      AND o.title ~ '^KEPT Vintage Market — [A-Za-z]+$' AND o.starts_on=o.ends_on AND o.deadline_date IS NOT NULL
      AND o.source_url='https://thepatchworkmarket.com/applytobeavendor/'
      AND o.application_url='https://thepatchworkmarket.com/kept-apply/')
     OR (m.slug IN ('hummingbird-bird-market','hummingbird-turtlefest') AND o.organizer='Hummingbird Market'
      AND o.city IN ('Raleigh','Durham') AND o.starts_on=o.ends_on AND o.deadline_date IS NOT NULL
      AND o.source_url='https://hummingbirdmarketnc.com/vend'
      AND o.application_url ~ '^https://docs[.]google[.]com/forms/d/e/[A-Za-z0-9_-]{20,120}/viewform$')
    ));
$$;
REVOKE ALL ON FUNCTION btb_private.official_hub_intake_eligible(public.vendor_opportunities)
 FROM PUBLIC,anon,authenticated,service_role;

CREATE FUNCTION public.btb_research_official_hub_intake(p_result jsonb DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $$
DECLARE item public.vendor_opportunities; checked timestamptz; status text;
BEGIN
 PERFORM public.btb_research_authorize();
 IF NOT coalesce((SELECT enabled FROM public.btb_research_settings WHERE id),false) THEN
  RETURN jsonb_build_object('action','skipped','reason','Research paused.');
 END IF;
 IF p_result IS NULL THEN
  RETURN jsonb_build_object('items',coalesce((SELECT jsonb_agg(to_jsonb(scoped)) FROM (
   SELECT o.id,o.title,o.source_url,o.application_url,o.starts_on,o.ends_on,o.deadline_date,o.updated_at,m.slug AS market_slug
   FROM public.vendor_opportunities o JOIN public.markets m ON m.id=o.market_id
   WHERE btb_private.official_hub_intake_eligible(o)
      AND (o.verified_at IS NULL OR o.verified_at<now()-interval '36 hours')
   ORDER BY o.starts_on,o.id LIMIT 20
  ) scoped),'[]'::jsonb));
 END IF;
 checked:=(p_result->>'checked_at')::timestamptz;
 status:=p_result->>'availability';
 IF octet_length(p_result::text)>5000 OR p_result->>'policy' IS DISTINCT FROM 'official-application-hub-status-v1'
  OR checked IS NULL OR NOT isfinite(checked) OR checked<now()-interval '6 hours' OR checked>now()+interval '5 minutes'
  OR coalesce(status,'') NOT IN ('open','closed')
  OR coalesce(p_result->>'source_hash','') !~ '^[a-f0-9]{64}$'
  OR coalesce(p_result->>'application_hash','') !~ '^[a-f0-9]{64}$'
  OR length(coalesce(p_result->>'evidence','')) NOT BETWEEN 40 AND 500 THEN
  RAISE EXCEPTION 'Invalid current organizer hub verification' USING ERRCODE='22023';
 END IF;
 SELECT * INTO item FROM public.vendor_opportunities WHERE id=(p_result->>'id')::uuid FOR UPDATE;
 IF NOT FOUND OR btb_private.official_hub_intake_eligible(item) IS DISTINCT FROM true
   OR item.updated_at IS DISTINCT FROM (p_result->>'expected_updated_at')::timestamptz
   OR (item.verified_at IS NOT NULL AND checked<=item.verified_at)
   OR item.source_url IS DISTINCT FROM p_result->>'source_url'
   OR item.application_url IS DISTINCT FROM p_result->>'application_url'
   OR item.starts_on IS DISTINCT FROM (p_result->>'starts_on')::date
   OR item.ends_on IS DISTINCT FROM (p_result->>'ends_on')::date
   OR (status='closed' AND item.source_url<>'https://hummingbirdmarketnc.com/vend')
 THEN RETURN jsonb_build_object('action','skipped','reason','Listing is protected or has changed.');END IF;
 UPDATE public.vendor_opportunities
 SET availability=status,verified_at=checked,last_checked_at=now(),updated_at=now(),
     review_state=CASE WHEN status='closed' THEN 'closed' ELSE 'verified' END
 WHERE id=item.id;
 INSERT INTO public.btb_research_audit(opportunity_id,action,reason,evidence)
 VALUES(item.id,CASE WHEN status='closed' THEN 'closed' ELSE 'publish' END,p_result->>'evidence',
  jsonb_build_object('policy',p_result->>'policy','checked_at',checked,
   'source_hash',p_result->>'source_hash','application_hash',p_result->>'application_hash'));
 RETURN jsonb_build_object('action','publish','id',item.id);
END; $$;
REVOKE ALL ON FUNCTION public.btb_research_official_hub_intake(jsonb) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.btb_research_official_hub_intake(jsonb) TO anon,authenticated,service_role;
NOTIFY pgrst,'reload schema';
