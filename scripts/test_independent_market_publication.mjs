import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFile,readdir} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';

test('independent market publication preserves authorization, evidence, and manual holds',async t=>{
 const db=new PGlite();
 await db.exec(await readFile(new URL('./fixtures/membership.sql',import.meta.url),'utf8'));
 await db.exec(`
 ALTER TABLE public.markets ALTER COLUMN id SET DEFAULT gen_random_uuid();
 ALTER TABLE public.markets ADD COLUMN name text,ADD COLUMN city text,ADD COLUMN state text,ADD COLUMN organizer text,ADD COLUMN description text,ADD COLUMN website_url text,ADD COLUMN is_sample boolean DEFAULT false;
 ALTER TABLE public.vendor_opportunities ADD COLUMN automation_hold boolean DEFAULT false,ADD COLUMN verification_policy text,ADD COLUMN last_checked_at timestamptz,ADD COLUMN research_notes text,ADD COLUMN review_reason text,ADD COLUMN updated_at timestamptz DEFAULT now();
 CREATE TABLE public.btb_research_settings(id boolean PRIMARY KEY,enabled boolean);INSERT INTO public.btb_research_settings VALUES(true,true);
 CREATE TABLE public.market_occurrences(id uuid PRIMARY KEY DEFAULT gen_random_uuid(),market_id uuid,starts_on date,ends_on date,title text,UNIQUE(market_id,starts_on,ends_on));
 CREATE TABLE public.btb_research_audit(opportunity_id uuid,action text,reason text,evidence jsonb);
 CREATE TABLE btb_private.market_catalog_receipts(catalog_key text PRIMARY KEY,market_id uuid,source_url text,source_hash text,checked_at timestamptz);
 CREATE TABLE btb_private.triangle_research_sources(source_url text PRIMARY KEY,organizer text,city text,active boolean,updated_at timestamptz DEFAULT now());
 CREATE TABLE btb_private.triangle_discovery_leads(target_url text UNIQUE,source_url text,title text,organizer text,city text,notes text,review_state text,published_opportunity_id uuid,resolved_at timestamptz,research_reason text,last_seen timestamptz);
 `);
 const root=new URL('../supabase/migrations/',import.meta.url);
 const migrations=await readdir(root);
 for(const name of ['independent_market_discovery','resilient_triangle_discovery_registry']){
  const migration=migrations.find(path=>path.endsWith(`_${name}.sql`));
  try{await db.exec(await readFile(new URL(migration,root),'utf8'));}catch(error){delete error.query;throw error;}
 }
 const now=(await db.query('select now()::text as stamp')).rows[0].stamp;
 const day=(await db.query("select ((now() at time zone 'America/New_York')::date+12)::text as day")).rows[0].day;
 const c={market_slug:'grl-market-at-waverly-place',market_name:'GRL Market at Waverly Place',organizer:'GRL Market',city:'Cary',state:'NC',title:'GRL Market at Waverly Place',venue:'Waverly Place, 302 Colonades Way, Cary, NC',starts_on:day,ends_on:day,schedule_type:'dated_event',source_url:'https://grlmarket.com/',application_url:'https://forms.monday.com/forms/'+'a'.repeat(32)+'?r=use1',deadline:null,booth_fee:85,application_fee:null,deposit:null,categories:['Handmade Crafts'],availability:'open',eligibility:'Bring your own 10 x 10 tent, table and equipment. Product approval and category capacity remain subject to organizer selection.',fee_notes:'Standard vendor fee is $85 for one outdoor 10 x 10 tent. Fees are non-refundable and due within three days of approval.',research_notes:'Current official calendar year and exact venue date were corroborated with the public WorkForm questions, category choices and welcome-page fee.'};
 const result={policy:'independent-market-applications-v1',decision:'publish',candidate:c,checked_at:now,source_hash:'a'.repeat(64),form_hash:'b'.repeat(64),hub_hash:'c'.repeat(64),category_evidence:{categories:{}},evidence:'The current official organizer calendar independently supplies the year and venue date. The reviewed application hub links a matching, complete, public WorkForm with current fee and vendor questions.'};
 async function value(sql,args=[]){return (await db.query(sql,args)).rows[0]?.result;}
 const publish=(r=result)=>value('select public.btb_research_publish_independent_market($1) as result',[r]);
 await t.test('a public RPC still requires the dedicated worker secret',async()=>{
  await assert.rejects(publish(),/authorization required/);
  await db.query("select set_config('request.headers',$1,false)",[JSON.stringify({'x-btb-research-secret':'f'.repeat(64)})]);
 });
 await t.test('reviewed profile is created separately and cannot imply an open vendor application',async()=>{
  const receipt={policy:'reviewed-market-catalog-v1',catalog_key:'grl-waverly',source_url:'https://grlmarket.com/',source_hash:'a'.repeat(64),checked_at:now,evidence:'The reviewed official source currently confirms the market identity, Triangle location, and vendor-market activity. This receipt creates a directory profile only and establishes no current vendor availability.'};
  const profile=await value('select public.btb_research_publish_market_catalog($1) as result',[receipt]);assert.equal(profile.action,'created');
  assert.equal((await db.query('select count(*)::int as n from public.vendor_opportunities where application_url=$1',[c.application_url])).rows[0].n,0);
 });
 await t.test('fresh venue/date/application receipts publish once and refresh fees on a later check',async()=>{
  const first=await publish();assert.equal(first.action,'publish');assert.equal((await publish()).id,first.id);
  await publish({...result,candidate:{...c,booth_fee:90}});
  const rows=(await db.query('select booth_fee,availability from public.vendor_opportunities where id=$1',[first.id])).rows;
  assert.equal(Number(rows[0].booth_fee),90);assert.equal(rows[0].availability,'open');
  assert.equal((await db.query('select count(*)::int as n from public.vendor_opportunities where application_url=$1',[c.application_url])).rows[0].n,1);
 });
 await t.test('missing hashes, stale receipts, wrong identity, untrusted forms and past dates cannot publish',async()=>{
  for(const r of [{...result,form_hash:''},{...result,checked_at:'2000-01-01T00:00:00Z'},
   {...result,candidate:{...c,source_url:'https://unreviewed.example/'}},{...result,candidate:{...c,application_url:'https://forms.monday.com/admin'}},
   {...result,candidate:{...c,market_name:'Different market'}},{...result,candidate:{...c,starts_on:'2025-12-13',ends_on:'2025-12-13'}},
   {...result,candidate:{...c,booth_fee:null}},{...result,candidate:{...c,application_fee:0}}])await assert.rejects(publish(r),/not verified|Invalid date/);
 });
 await t.test('manual holds and hidden markets are preserved',async()=>{
  await db.query('update public.vendor_opportunities set automation_hold=true where application_url=$1',[c.application_url]);
  assert.equal((await publish()).action,'skipped');
  await db.query('update public.vendor_opportunities set automation_hold=false where application_url=$1',[c.application_url]);
  await db.query('update public.markets set is_hidden=true where slug=$1',[c.market_slug]);assert.equal((await publish()).action,'skipped');
  await db.query('update public.markets set is_hidden=false where slug=$1',[c.market_slug]);
 });
 await t.test('explicit closure updates an existing listing while retaining fees and never creates a new opening',async()=>{
  const closed={...result,candidate:{...c,availability:'closed',booth_fee:null,categories:[]}};
  await publish(closed);
  const row=(await db.query('select booth_fee,availability,categories from public.vendor_opportunities where application_url=$1',[c.application_url])).rows[0];
  assert.equal(row.availability,'closed');assert.equal(Number(row.booth_fee),90);assert.deepEqual(row.categories,['Handmade Crafts']);
  assert.equal((await publish({...closed,candidate:{...closed.candidate,application_url:'https://forms.monday.com/forms/'+'d'.repeat(32)}})).action,'skipped');
 });
 const sync=(leads,sources)=>value('select public.btb_research_record_discovery_leads_v2($1,$2) as result',[leads,sources]);
 const registryRows=async()=> (await db.query('select source_url,active from btb_private.triangle_research_sources order by source_url')).rows;
 const workerSources=JSON.parse(execFileSync('python3',['-B','-c',`
import json
from run import register_discovery_sources

class Capture:
    def rpc(self, name, body):
        sources = body['p_sources']
        print(json.dumps(sources))
        return {'approved_sources': len(sources)}

register_discovery_sources(Capture(), [])
 `],{cwd:new URL('./opportunity-research/',import.meta.url),encoding:'utf8'}));
 const linktree=workerSources.find(source=>source.source_url==='https://linktr.ee/hummingbirdmarketnc');
 const venue=workerSources.find(source=>source.source_url==='https://www.unhingedcoffee.co/');
 const lead={...linktree,target_url:'https://forms.gle/ExampleVendorApplication',title:'Hummingbird vendor application'};
 await t.test('the complete worker registry and the exact Hummingbird Linktree can save a lead',async()=>{
  assert.ok(linktree);
  const synced=await sync([lead],workerSources);
  assert.equal(synced.approved_sources,workerSources.length);
  assert.equal(synced.accepted_sources,workerSources.length);
  assert.deepEqual(synced.rejected_source_positions,[]);
  assert.equal(synced.saved,1);
 });
 await t.test('invalid sources are reported without losing valid leads or retiring the previous registry',async()=>{
  const invalid=[{...linktree,source_url:'https://linktr.ee/another-organizer'},
   {...linktree,city:'Durham'},{...venue,source_url:'https://127.0.0.1/private'}];
  const before=await registryRows();
  const validLead={...venue,target_url:'https://forms.gle/ValidVenueApplication',title:'Venue vendor application'};
  const staleLead={...linktree,target_url:'https://forms.gle/StaleSourceApplication',title:'Lead from a rejected source'};
  const synced=await sync([staleLead,validLead],[...invalid,venue]);
  assert.deepEqual(synced.rejected_source_positions,[1,2,3]);
  assert.equal(synced.accepted_sources,1);
  assert.equal(synced.saved,1);
  assert.equal(synced.skipped,1);
  assert.deepEqual(await registryRows(),before);
  const saved=(await db.query('select target_url from btb_private.triangle_discovery_leads')).rows;
  assert.deepEqual(new Set(saved.map(r=>r.target_url)),new Set([lead.target_url,validLead.target_url]));
  await assert.rejects(sync([],invalid),/Invalid code-defined official source/);
  assert.deepEqual(await registryRows(),before);
  const clean=await sync([],[venue]);
  assert.equal(clean.approved_sources,1);
  assert.deepEqual((await registryRows()).filter(r=>r.active).map(r=>r.source_url),[venue.source_url]);
 });
 await t.test('verified vendor intake is visible immediately after promotion from draft', async () => {
  await db.exec(`
   CREATE TABLE btb_private.opportunity_research_quality(
    opportunity_id uuid PRIMARY KEY, report jsonb, updated_at timestamptz DEFAULT now()
   );
   CREATE FUNCTION btb_private.validate_worker_categories(jsonb,timestamptz) RETURNS jsonb
    LANGUAGE sql AS $$SELECT '{}'::jsonb$$;
   CREATE FUNCTION btb_private.validate_research_quality(jsonb,jsonb,timestamptz) RETURNS jsonb
    LANGUAGE sql AS $$SELECT '{"fields":{"identity":{"status":"confirmed"},"availability":{"status":"confirmed"},"deadline":{"status":"confirmed"}}}'::jsonb$$;
   CREATE FUNCTION public.btb_stage_opportunity(candidate jsonb) RETURNS uuid LANGUAGE sql AS $$
    INSERT INTO public.vendor_opportunities(
     title,application_url,source_url,starts_on,ends_on,deadline,publication,availability,verified_at
    ) VALUES (
     candidate->>'title',candidate->>'application_url',candidate->>'source_url',
     (candidate->>'starts_on')::date,(candidate->>'ends_on')::date,(candidate->>'deadline')::timestamptz,
     'draft','needs_recheck',NULL
    ) RETURNING id
   $$;
   CREATE FUNCTION public.btb_research_apply(uuid,jsonb,timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$
   DECLARE
    item public.vendor_opportunities;
    market public.markets;
   BEGIN
    select m.* into market from public.markets m where m.id=item.market_id and not m.is_sample;
    RETURN to_jsonb(market);
   END $$;
  `);
  const researchSql = new URL('./opportunity-research/sql/',import.meta.url);
  const eventenySql = await readFile(new URL('20261118_verified_triangle_auto_publish.sql',researchSql),'utf8');
  await db.exec(eventenySql.split('-- Include the existing listing')[0]);
  await db.exec(await readFile(new URL('20261118_verified_public_form_auto_publish.sql',researchSql),'utf8'));

  const name = migrations.find(path => path.endsWith('_publish_verified_availability.sql'));
  const migration = await readFile(new URL(name,root),'utf8');
  await db.exec(migration);
  await db.exec(migration);

  const shared = {
   title:'Reviewed Triangle vendor market', organizer:'Reviewed organizer', city:'Raleigh',
   state:'NC', venue:'Raleigh event venue', market_slug:null, starts_on:day,
   ends_on:day, deadline:new Date(new Date(now).getTime() + 2 * 86400000).toISOString(), categories:[]
  };
  const receipt = {
   decision:'publish', checked_at:now, source_hash:'a'.repeat(64), application_hash:'b'.repeat(64),
   evidence:'The organizer and application confirm the event date and current vendor intake.'
  };
  const eventeny = await value('select public.btb_research_publish_discovery($1) as result',[{
   ...receipt, policy:'triangle-eventeny-auto-v1',
   candidate:{...shared, availability:'limited', source_url:'https://www.eventeny.com/events/reviewed-market-2100/',
    application_url:'https://www.eventeny.com/events/vendor/?id=50002'}
  }]);
  const form = await value('select public.btb_research_publish_form($1) as result',[{
   ...receipt, policy:'triangle-form-auto-v1', form_complete:true, form_readable:true,
   candidate:{...shared, title:'Reviewed Triangle craft fair', availability:'open',
    source_url:'https://www.trianglepopup.com/applications', application_url:'https://form.jotform.com/1234567890'}
  }]);
  for (const [outcome,status] of [[eventeny,'limited'],[form,'open']]) {
   assert.equal(outcome.action,'publish');
   const [row] = (await db.query(`
    SELECT publication, review_state, btb_opportunity_state(availability,deadline,verified_at,ends_on) AS status
    FROM public.vendor_opportunities WHERE id=$1
   `,[outcome.id])).rows;
   assert.deepEqual(row,{publication:'published',review_state:'verified',status});
  }
 });
 await t.test('reviewed legacy hub refresh is limited to fresh intake evidence for the exact public record',async()=>{
  await db.exec('ALTER TABLE public.vendor_opportunities ADD COLUMN deadline_date date');
  const path=migrations.find(file=>file.endsWith('_reverify_official_application_hubs.sql'));
  await db.exec(await readFile(new URL(path,root),'utf8'));
  const source='https://shoplocalraleigh.org/brewgaloo/';
  const app=source+'brewgaloo-applications/';
  const row=(await db.query(`
   WITH target AS (
    INSERT INTO public.markets(slug,name,city,state,organizer)
    VALUES('brewgaloo','Brewgaloo','Raleigh','NC','Shop Local Raleigh') RETURNING id
   )
   INSERT INTO public.vendor_opportunities(
    market_id,title,city,organizer,source_url,application_url,starts_on,ends_on,availability,
    verification_policy,automation_hold,verified_at,booth_fee,eligibility
   )
   SELECT id,'Brewgaloo 2027 — Vendor Applications','Raleigh','Shop Local Raleigh',$1,$2,$3,$3,'open',
    'manual-official-application-hub-v1',true,now()-interval '9 days',45,'Existing requirements'
   FROM target RETURNING id,updated_at::text
  `,[source,app,day])).rows[0];
  const context=()=>value('select public.btb_research_official_hub_intake() as result');
  await db.query("select set_config('request.headers','{}',false)");
  await assert.rejects(context(),/authorization required/);
  await db.query("select set_config('request.headers',$1,false)",[JSON.stringify({'x-btb-research-secret':'f'.repeat(64)})]);
  assert.deepEqual((await context()).items.map(x=>x.id),[row.id]);
  const receipt={policy:'official-application-hub-status-v1',id:row.id,expected_updated_at:row.updated_at,
   availability:'open',starts_on:day,ends_on:day,source_url:source,application_url:app,
   checked_at:now,source_hash:'a'.repeat(64),application_hash:'b'.repeat(64),
   evidence:'The organizer confirms exact dates and the current vendor application window.'};
  const refresh=input=>value('select public.btb_research_official_hub_intake($1) as result',[input]);
  assert.equal((await refresh({...receipt,application_url:'https://other.example/'})).action,'skipped');
  await assert.rejects(refresh({...receipt,checked_at:'2000-01-01T00:00:00Z'}),/Invalid current/);
  await db.query("update public.markets set is_hidden=true where slug='brewgaloo'");
  assert.equal((await refresh(receipt)).action,'skipped');
  await db.query("update public.markets set is_hidden=false where slug='brewgaloo'");
  assert.equal((await refresh(receipt)).action,'publish');
  assert.equal((await refresh(receipt)).action,'skipped');
  const live=(await db.query(`select btb_opportunity_state(availability,deadline,verified_at,ends_on) status,
   automation_hold,booth_fee::int,eligibility from public.vendor_opportunities where id=$1`,[row.id])).rows[0];
  assert.deepEqual(live,{status:'open',automation_hold:true,booth_fee:45,eligibility:'Existing requirements'});
  assert.deepEqual((await context()).items,[]);
 });
 await db.close();
});
