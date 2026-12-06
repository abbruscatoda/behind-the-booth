CREATE TABLE btb_private.opportunity_map_locations (
  city text NOT NULL,
  state text NOT NULL,
  venue text NOT NULL,
  latitude double precision NOT NULL,
  longitude double precision NOT NULL,
  PRIMARY KEY (city, state, venue),
  CHECK (latitude BETWEEN 35.38 AND 36.28 AND longitude BETWEEN -79.42 AND -78.14)
);
ALTER TABLE btb_private.opportunity_map_locations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON btb_private.opportunity_map_locations FROM PUBLIC, anon, authenticated;

CREATE FUNCTION public.btb_opportunity_map_locations(p_ids uuid[])
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO '' AS $$
  SELECT coalesce(jsonb_object_agg(o.id, jsonb_build_array(g.latitude, g.longitude)), '{}'::jsonb)
  FROM public.vendor_opportunities o
  JOIN btb_private.opportunity_map_locations g ON
    (g.city, g.state, g.venue) = (lower(btrim(o.city)), lower(btrim(o.state)), lower(btrim(o.venue)))
  WHERE cardinality(p_ids) BETWEEN 1 AND 100 AND o.id = ANY(p_ids)
    AND o.publication = 'published'
    AND o.ends_on >= (now() AT TIME ZONE 'America/New_York')::date
    AND public.btb_market_is_visible(o.market_id)
    AND auth.uid() IS NOT NULL AND coalesce(auth.jwt()->>'is_anonymous', 'false') <> 'true'
    AND EXISTS (SELECT 1 FROM auth.users u WHERE u.id = auth.uid() AND u.email_confirmed_at IS NOT NULL
        AND u.deleted_at IS NULL AND (u.banned_until IS NULL OR u.banned_until < now()));
$$;
REVOKE ALL ON FUNCTION public.btb_opportunity_map_locations(uuid[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.btb_opportunity_map_locations(uuid[]) TO authenticated;
