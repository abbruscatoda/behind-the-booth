"""Daily listing verifier and scheduled discovery of new vendor opportunities."""
from __future__ import annotations
import argparse, json, os, sys, re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from research_quality import apply_quality_gate,add_review_suggestions
from review_policy import defer_inconclusive_review, transient_source_failure
from verifier import Fetcher, discover, verify, canonical_event, canonical_application, application_key, norm, Uncertain, verify_artspace, source_error
from discovery import discover_triangle

class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):raise ValueError("Database redirects are not allowed")

class ResearchRPCError(RuntimeError):
 """Sanitized failure from the existing worker API, with a retry classification."""
 def __init__(self,message,code=None):
  super().__init__(message)
  self.code=code

class Database:
 def __init__(self):
  self.url=os.environ.get('BTB_SUPABASE_URL','').rstrip('/')
  self.key=os.environ.get('BTB_SUPABASE_PUBLISHABLE_KEY','')
  self.secret=os.environ.get('BTB_RESEARCH_SECRET','')
  p=urlparse(self.url)
  if p.scheme!='https' or not p.hostname or not p.hostname.endswith('.supabase.co') or p.username or p.password or p.port not in (None,443) or p.path or p.query or p.fragment:raise ValueError('Set BTB_SUPABASE_URL to the project https://...supabase.co origin')
  if not self.key or len(self.secret)!=64:raise ValueError('Set BTB_SUPABASE_PUBLISHABLE_KEY and the dedicated BTB_RESEARCH_SECRET')
 def rpc(self,name,body=None):
  if name not in {'btb_research_official_hub_intake','btb_research_community_sync','btb_research_community_context','btb_research_community_hints','btb_research_publish_community_call','btb_research_fact_context','btb_research_record_facts','btb_research_context','btb_research_apply','btb_research_run','btb_research_record_discovery_leads','btb_research_record_discovery_leads_v2','btb_research_finalize_discovery_leads','btb_research_publish_discovery','btb_research_publish_form','btb_research_discovery_backlog','btb_research_publish_recurring','btb_research_publish_seasonal','btb_research_diagnose_leads','btb_research_publish_multidate','btb_research_reconcile_form_shortcuts','btb_research_coverage_context','btb_research_reconcile_covered_leads','btb_research_publish_ongoing','btb_research_market_gaps','btb_research_publish_verified_rolling','btb_research_publish_western_craft','btb_research_publish_official_program','btb_research_publish_market_catalog','btb_research_publish_independent_market'}:raise ValueError('Worker RPC not allowed')
  # Credentials are sent only to the configured Supabase origin, never source pages.
  request=Request(self.url+'/rest/v1/rpc/'+name,data=json.dumps(body or {}).encode(),headers={'apikey':self.key,'Content-Type':'application/json','x-btb-research-secret':self.secret},method='POST')
  try:
   with build_opener(NoRedirect()).open(request,timeout=30) as response:return json.load(response)
  except HTTPError as cause:
   # Only expose known PostgREST / SQLSTATE *codes*. Response messages can
   # contain user-controlled URLs, secrets or SQL parameters, so never log
   # message, details, hints, request/response headers or response bodies.
   error_code='unknown'
   try:
    payload=json.loads(cause.read(4096).decode('utf-8','replace'))
    received=payload.get('code','') if isinstance(payload,dict) else ''
    if isinstance(received,str) and re.fullmatch(r'(?:[A-Z0-9]{5}|PGRST[0-9]{3})',received):
     error_code=received
   except (ValueError,UnicodeError,OSError):pass
   raise ResearchRPCError(f'{name} failed (HTTP {cause.code}, code {error_code}); inspect database diagnostics.',error_code) from None
  except Exception:
   raise RuntimeError(f'{name} failed (network or response error); inspect database diagnostics.') from None

def register_discovery_sources(db,leads):
 """Do not mistake a SQL function's handled failure for successful ingestion."""
 from discovery import SOURCES
 approved=[{'organizer':name,'city':city,'source_url':url} for name,city,url in SOURCES]
 result=db.rpc('btb_research_record_discovery_leads_v2',{'p_leads':leads,'p_sources':approved})
 if isinstance(result,dict) and result.get('paused'):return result
 positions=result.get('rejected_source_positions',[]) if isinstance(result,dict) else []
 accepted=result.get('accepted_sources',result.get('approved_sources')) if isinstance(result,dict) else None
 rejected=[]
 if (not isinstance(result,dict) or result.get('failed')
     or not isinstance(positions,list)
     or any(type(i) is not int or not 1<=i<=len(approved) for i in positions)
     or len(set(positions))!=len(positions)
     or type(accepted) is not int or accepted<1 or accepted+len(positions)!=len(approved)):
  stage=result.get('stage','unknown') if isinstance(result,dict) else 'unknown'
  code=result.get('sqlstate','unknown') if isinstance(result,dict) else 'unknown'
  stage=stage if isinstance(stage,str) and re.fullmatch(r'[a-z_]{1,40}',stage) else 'unknown'
  code=code if isinstance(code,str) and re.fullmatch(r'[A-Z0-9]{5}',code) else 'unknown'
  raise RuntimeError(f'Discovery ingestion did not confirm the reviewed source registry (stage {stage}, code {code}).')
 for position in positions:
  rejected.append(approved[position-1]['organizer'])
 if rejected:
  print(f'::warning::{len(rejected)} reviewed discovery source(s) rejected. Valid sources and their leads were saved.')
  print(json.dumps({'action':'discovery_sources_rejected','organizers':rejected},ensure_ascii=False))
  result['rejected_organizers']=rejected
 return result

def existing_result(item,found,fetcher,now):
 if item.get('verification_policy')=='reviewed-community-call-v1':
  result=found.get((item['application_url'],item['starts_on']))
  if result and result.get('policy')=='reviewed-community-call-v1':return result
  raise Uncertain('Community vendor call needs a fresh primary-source read; previous evidence cannot establish current intake.')
 if item.get('verification_policy')=='independent-market-applications-v1':
  from independent_markets import discover_independent
  key=(item['application_url'],item['starts_on'])
  if key in found and found[key].get('policy')=='independent-market-applications-v1':return found[key]
  candidates,_=discover_independent(fetcher,now,opportunity_key=key)
  if candidates:return candidates[0]
  raise Uncertain('The source-linked independent market application could not be reverified; keep the existing listing for rechecking.')
 if item.get('verification_policy')=='official-vendor-program-v1':
  from official_vendor_programs import PROGRAMS,verify_program
  eligible=[key for key,cfg in PROGRAMS.items()
    if cfg['application']==item.get('application_url')
    and cfg['source']==item.get('source_url')
    and cfg['title']==item.get('title')
    and cfg['starts']==item.get('starts_on')
    and cfg['ends']==item.get('ends_on')]
  if len(eligible)!=1:raise Uncertain('Official vendor program source identity has changed.')
  return verify_program(eligible[0],fetcher,now)
 if item.get('verification_policy')=='western-wake-craft-official-v1':
  from western_craft_fair import verify_western_craft,EVENT,CRAFT_LINK,EVENT_DAY
  if (item.get('id')!='bf8b4727-556b-499a-af38-0902c997d13b'
      or item.get('source_url')!=EVENT or item.get('application_url')!=CRAFT_LINK
      or item.get('starts_on')!=EVENT_DAY.isoformat()
      or item.get('ends_on')!=EVENT_DAY.isoformat()):
   raise Uncertain('Western Wake craft fair no longer matches the approved organizer identity.')
  return verify_western_craft(fetcher,now)
 if item.get('verification_policy')=='explore-rolling-official-v1':
  from generic_ongoing import verify_generic_market
  result=verify_generic_market({'slug':item.get('market_slug'),
    'name':item.get('market_name'),'city':item.get('market_city'),
    'website_url':item.get('market_website_url')},fetcher,now)
  if result['candidate']['application_url']!=item.get('application_url') or result['candidate']['source_url']!=item.get('source_url'):
   raise Uncertain('Rolling application source or identity changed; preserve the existing listing for review.')
  return result
 # Legacy manually published Raleigh rolling listing: recognize its exact
 # previously approved source chain and adopt the dedicated verifier.
 if (item.get('market_slug')=='the-raleigh-market'
     and item.get('schedule_type')=='rolling_market'
     and item.get('source_url')=='https://www.theraleighmarket.com/sell-with-us'
     and item.get('application_url')=='https://form.jotform.com/200075436464149'
     and item.get('verification_policy') in ('manual','raleigh-rolling-official-v1')):
  from ongoing_market import verify_raleigh
  result=verify_raleigh(fetcher,now)
  if item.get('market_slug')!='the-raleigh-market' or item.get('application_url')!=result['candidate']['application_url']:
   raise Uncertain('Existing ongoing opportunity does not match the approved organizer.')
  return result
 if item.get('verification_policy')=='seasonal-official-v1':
  from seasonal_research import PROVIDERS,check_provider
  matches=[p for p in PROVIDERS if p['slug']==item.get('market_slug')]
  if len(matches)!=1:raise Uncertain('Seasonal-market source configuration is missing.')
  result=check_provider(matches[0],fetcher,now)
  data=result['candidate']
  if data['starts_on']!=item['starts_on'] or data['application_url']!=item['application_url'] or data['schedule_type']!=item.get('schedule_type'):
   raise Uncertain('The official seasonal application or coverage window has changed; do not overwrite an existing listing.')
  return result
 if item.get('verification_policy')=='triangle-multidate-jotform-v1':
  from multidate_research import PROVIDERS,verify_provider
  matches=[p for p in PROVIDERS if p['slug']==item.get('market_slug')]
  if len(matches)!=1:raise Uncertain('No approved multi-date provider for the published market.')
  results=verify_provider(matches[0],fetcher,now)
  for result in results:
   c=result['candidate']
   if c['starts_on']==item['starts_on'] and c['application_url']==item['application_url']:
    return result
  raise Uncertain('The former market date is no longer offered in the official application.')
 if item.get('verification_policy')=='recurring-official-waitlist-v1':
  from recurring_market import PROVIDERS,check_recurring_provider
  providers=[provider for provider in PROVIDERS if provider['market_slug']==item.get('market_slug')]
  if len(providers)!=1:raise Uncertain('Recurring-market provider configuration is missing.')
  result=check_recurring_provider(providers[0],fetcher,now)
  if result['candidate']['application_url']!=item['application_url'] or result['candidate']['starts_on']!=item['starts_on']:
   raise Uncertain('Recurring market has a changed season or application link; cannot update the saved opportunity.')
  return result
 if item.get('verification_policy') in ('triangle-form-auto-v1','triangle-form-calendar-v2'):
  from form_discovery import verify_public_form
  lead={'source_url':item['source_url'],'target_url':item['application_url']}
  if item.get('verification_policy')=='triangle-form-calendar-v2':
   from calendar_research import CALENDARS
   matching=[(root,cal) for _,root,cal in CALENDARS
       if urlparse(item['source_url']).hostname==urlparse(cal).hostname]
   if len(matching)!=1:
    raise Uncertain('Cannot resolve the trusted official calendar for this market.')
   lead.update({'organizer_root':matching[0][0],'calendar_url':matching[0][1]})
  result=verify_public_form(lead,fetcher,now)
  if not result or result['candidate']['starts_on']!=item['starts_on'] or result['candidate']['ends_on']!=item['ends_on'] or norm(result['candidate']['organizer'])!=norm(item.get('market_organizer') or ''):
   raise Uncertain('A previously verified linked form has changed or lacks current evidence. Confirm the application with the organizer.')
  return result
 from first_night import handles,verify_first_night
 if handles(item):return verify_first_night(item,fetcher,now)
 from linked_forms import handles as handles_public_form, read as read_linked_public_form
 from verifier import ARTSPACE_APP
 if item['application_url']==ARTSPACE_APP:return verify_artspace(item,fetcher,now)
 if handles_public_form(item):
  if not item.get('source_url'):
   raise Uncertain('Unsupported Google Form: no separate organizer-bound source is configured.')
  return read_linked_public_form(item,fetcher,now)
 if urlparse(item['application_url']).hostname in {'forms.gle','docs.google.com','form.jotform.com'}:
  raise Uncertain('Unsupported Google Form or Jotform URL: an organizer-bound reader is required.')
 key=(canonical_application(item['application_url']),item['starts_on'])
 if key in found:return found[key]
 if not application_key(item['application_url']):return verify_artspace(item,fetcher,now)
 if norm(item.get('market_organizer') or '')!='themakrssociety' or item.get('verification_policy')=='triangle-eventeny-auto-v1':
  # Bind verification to the exact existing, manually approved market.
  # Applications can link back to the dated Eventeny page even when the
  # stored source is an organizer website or the application itself.
  app,_=fetcher.get(canonical_application(item['application_url']))
  sources=[]
  if canonical_event(item.get('source_url','')):sources.append(canonical_event(item['source_url']))
  for event in app.events():
   source=canonical_event(event.get('url',''))
   if source and source not in sources:sources.append(source)
  for link in app.root.links(canonical_application(item['application_url'])):
   source=canonical_event(link)
   if source and source not in sources:sources.append(source)
  if not sources:raise Uncertain('The Eventeny application does not identify a trusted dated event page.')
  for source in sources[:10]:
   doc,_=fetcher.get(source)
   if any(str(e.get('startDate',''))[:10]==item['starts_on'] for e in doc.events()):
    return verify(source,item['application_url'],fetcher,now,expected_item=item)
  raise Uncertain('The Eventeny application and saved event date do not match.')
 sources=[]
 if canonical_event(item['source_url']):sources.append(canonical_event(item['source_url']))
 app,_=fetcher.get(canonical_application(item['application_url']))
 for event in app.events():
  source=canonical_event(event.get('url',''))
  if source:sources.append(source)
 # Visit each source once, including the first series links (no skipped dates).
 seen=set()
 while sources and len(seen)<20:
  source=sources.pop(0)
  if source in seen:continue
  seen.add(source)
  doc,_=fetcher.get(source)
  if any(str(e.get('startDate',''))[:10]==item['starts_on'] for e in doc.events()):return verify(source,item['application_url'],fetcher,now)
  for link in doc.root.links(source):
   url=canonical_event(link)
   if url and url not in seen:sources.append(url)
 raise Uncertain('No exact dated event could be linked to this application. Check the event/date, not just the series form.')

def run(dry_run=False, *, recheck_only=False):
 db=Database();context=db.rpc('btb_research_context')
 if not context['enabled']:
  print('Automatic updates are paused in admin. No writes or source requests made.');return
 now=datetime.now(timezone.utc);fetcher=Fetcher(limit=480);run_id=None;counts=Counter();problems=[]
 if not dry_run:run_id=db.rpc('btb_research_run')
 try:
  found={};form_probe=None
  if not recheck_only:
   # Community sources have a separate request budget and a private primary-source inbox.
   from community_discovery import research_inbox,sync_community_sources,website_hints
   from community_intake import live_venue_calls
   community_fetcher=Fetcher(limit=96)
   community_results,live_notes=live_venue_calls(community_fetcher,now)
   community_stats={'live_organizer_forms':len(community_results),'organizer_forms_unconfirmed':live_notes}
   if getattr(community_fetcher,'browser_enabled',False):
    from ccs_discovery import live_ccs_calls
    ccs_results,ccs_notes=live_ccs_calls(community_fetcher,now)
    community_results.extend(ccs_results)
    community_stats.update(ccs_verified=len(ccs_results),ccs_unconfirmed=ccs_notes)
   if not dry_run:
    sync_community_sources(db)
    inbox,inbox_stats=research_inbox(db,now,fetcher=community_fetcher)
    # Direct live reads win over simultaneous companion proposals for the
    # same organizer, application and occurrence.
    community_results=inbox+community_results
    community_stats.update(inbox_stats)
    from official_application_hubs import refresh_hubs
    community_stats['hub_status_confirmed']=refresh_hubs(db,community_fetcher,now)
    hints,source_failures=website_hints(community_fetcher,now)
    if hints:db.rpc('btb_research_community_hints',{'p_hints':hints})
    community_stats.update(source_requests=community_fetcher.requests,source_failures=source_failures,hints=len(hints))
   # Read-only Brewgaloo public-form check; never changes listed fees.
   if getattr(fetcher,'browser_enabled',False):
    from form_probe import probe_public_form
    form_probe=probe_public_form(fetcher)
   # Verify vetted organizer programs BEFORE broad discovery consumes the
   # bounded Playwright fallback budget; source identity remains enforced.
   from market_catalog import discover_catalog
   catalog_results,catalog_notes=discover_catalog(fetcher,now)
   for receipt in catalog_results:
    if dry_run:counts['proposed_market_profiles']+=1
    else:
     response=db.rpc('btb_research_publish_market_catalog',{'p_result':receipt})
     counts['market_profiles_'+response.get('action','unknown')]+=1
   from official_vendor_programs import discover_programs
   official_programs,program_notes=discover_programs(fetcher,now)
   from independent_markets import discover_independent
   independent_results,independent_notes=discover_independent(fetcher,now)
   official_programs.extend(independent_results)
   program_notes.extend(independent_notes)
   results,problems=discover(fetcher,now)
   results.extend(community_results)
   found={(r['candidate']['application_url'],r['candidate']['starts_on']):r for r in results}
  else:
   community_keys={(item['application_url'],item['starts_on']) for item in context['items']
     if item.get('verification_policy')=='reviewed-community-call-v1' and not item['automation_hold']}
   if community_keys:
    from community_discovery import research_inbox
    results,_=research_inbox(db,now,dry_run,opportunity_keys=community_keys,fetcher=fetcher)
    found={(r['candidate']['application_url'],r['candidate']['starts_on']):r for r in results}
  known={(canonical_application(i['application_url']) or i['application_url'],i['starts_on']) for i in context['items']}
  def publish(item,result):
   # Seasonal waitlists use a separate, tightly scoped official-source
   # verification policy. The dated-event quality gate expects an exact
   # event deadline and must not silently downgrade a verified waitlist.
   if result.get('policy') not in ('reviewed-community-call-v1','independent-market-applications-v1','official-vendor-program-v1','recurring-official-waitlist-v1','seasonal-official-v1','triangle-multidate-jotform-v1','raleigh-rolling-official-v1','explore-rolling-official-v1','western-wake-craft-official-v1'):
    result=add_review_suggestions(item,apply_quality_gate(item,result))
   if defer_inconclusive_review(item,result):
    counts['deferred_inconclusive']+=1
    print(json.dumps({'title':item['title'],'action':'deferred_inconclusive','reason':'Previously published listing retained; inaccessible source is not evidence of a change.'},ensure_ascii=False))
    return
   if dry_run:
    counts['proposed_'+result['decision']]+=1
    print(json.dumps({'title':item['title'] if item else result['candidate']['title'],'proposed':result['decision'],'reason':result.get('reason',''),'source':result.get('candidate',{}).get('source_url') or result.get('research_suggestions',{}).get('source_url'),'categories':result.get('candidate',{}).get('categories',[]),'category_states':{c:e['status'] for c,e in result.get('category_evidence',{}).get('categories',{}).items()},'category_warnings':result.get('category_warnings',[]),'research_quality':result.get('research_quality'),'quality_issues':result.get('quality_issues',[]),'fee_notes':result.get('candidate',{}).get('fee_notes',''),'requirements':result.get('candidate',{}).get('eligibility',''),'research_suggestions':result.get('research_suggestions')},ensure_ascii=False));return
   if result.get('category_warnings'):print(json.dumps({'title':item['title'] if item else result['candidate']['title'],'category_warnings':result['category_warnings']},ensure_ascii=False))
   if result.get('policy')=='reviewed-community-call-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_community_call',{'p_result':result})
   elif result.get('policy')=='independent-market-applications-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_independent_market',{'p_result':result})
   elif result.get('policy')=='official-vendor-program-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_official_program',{'p_result':result})
   elif result.get('policy')=='western-wake-craft-official-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_western_craft',{'p_result':result})
   elif result.get('policy')=='explore-rolling-official-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_verified_rolling',{'p_result':result})
   elif result.get('policy')=='raleigh-rolling-official-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_ongoing',{'p_result':result})
   elif result.get('policy')=='seasonal-official-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_seasonal',{'p_result':result})
   elif result.get('policy')=='triangle-multidate-jotform-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_multidate',{'p_result':result})
   elif result.get('policy')=='recurring-official-waitlist-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_recurring',{'p_result':result})
   elif result.get('policy') in ('triangle-form-auto-v1','triangle-form-calendar-v2') and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_form',{'p_result':result,
      'p_id':item['id'] if item else None,
      'p_expected_updated_at':item['updated_at'] if item else None})
   elif item is None and result.get('policy')=='triangle-eventeny-auto-v1' and result.get('decision')=='publish':
    response=db.rpc('btb_research_publish_discovery',{'p_result':result})
   else:
    response=db.rpc('btb_research_apply',{'p_id':item['id'] if item else None,'p_result':result,'p_expected_updated_at':item['updated_at'] if item else None})
   counts[response['action']]+=1
   if response['action']=='publish':
    if result.get('candidate',{}).get('availability')=='closed':counts['verified_closures']+=1
    elif response.get('created',item is None and not result.get('expected_opportunity_id')):counts['new_opportunities']+=1
    else:counts['reverified_opportunities']+=1
   print(json.dumps({'title':item['title'] if item else result['candidate']['title'],'action':response['action'],'reason':response.get('reason',''),'category_states':{c:e['status'] for c,e in result.get('category_evidence',{}).get('categories',{}).items()} if response['action']=='publish' else {}},ensure_ascii=False))
  def apply(item,result):
   try:publish(item,result)
   except ResearchRPCError as error:
    if error.code not in {'22023','23505','23514'}:raise
    # One record that fails the database's evidence or duplicate guard
    # must not prevent independently verified records from publishing.
    counts['candidate_write_rejected']+=1
    title=item['title'] if item else result.get('candidate',{}).get('title','Vendor opportunity')
    print(json.dumps({'title':title,'action':'evidence_rejected','reason':str(error)}))
  for item in context['items']:
   if item['automation_hold']:counts['held']+=1;continue
   if item['ends_on']<now.astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).date().isoformat():
    apply(item,{'decision':'closed','reason':'Application deadline or event date has passed.'});continue
   try:result=existing_result(item,found,fetcher,now)
   except Uncertain as error:
    if item.get('verification_policy')=='reviewed-community-call-v1':
     counts['community_source_inconclusive']+=1
     continue
    if item.get('verification_policy')=='official-vendor-program-v1':
     from official_vendor_programs import PROGRAMS
     from zoneinfo import ZoneInfo
     expiring=[cfg for cfg in PROGRAMS.values()
       if cfg['application']==item.get('application_url') and cfg['source']==item.get('source_url')
       and cfg.get('until') and now.astimezone(ZoneInfo('America/New_York')).date().isoformat()>cfg['until']]
     if expiring:
      apply(item,{'decision':'closed','reason':'The independently published vendor intake window has expired.'})
     else:
      counts['program_source_inconclusive']+=1
      print(json.dumps({'action':'program_source_inconclusive','title':item['title'],
       'reason':'Existing published facts retained; recheck will be retried automatically.'}))
     continue
    result={'decision':'closed' if item.get('deadline') and datetime.fromisoformat(item['deadline'].replace('Z','+00:00'))<now else 'review','reason':str(error)}
   except Exception as error:
    if not transient_source_failure(error):
     if not isinstance(error,HTTPError) or error.code not in (401,403,404,410):raise
     counts['source_access_unavailable']+=1
     print(json.dumps({'title':item['title'],'action':'source_access_unavailable','reason':source_error(error)}))
    result={'decision':'closed' if item.get('deadline') and datetime.fromisoformat(item['deadline'].replace('Z','+00:00'))<now else 'review','reason':'Official source could not be read reliably. The next successful run can resolve this automatically.'}
   apply(item,result)
  discovery_stats={}
  if not recheck_only:
   for key,result in found.items():
    if key not in known:apply(None,result)
   # Broad discovery follows previously published rechecks. Newly discovered
   # opportunities are published only through the dedicated, guarded RPC after
   # both Eventeny identities, dates, application status and receipts match.
   # Inconclusive organizer links remain private admin research leads.
   # The backlog RPC is read-only and worker-secret guarded. Keep --dry-run
   # limited to the existing context call for compatibility with strict tests.
   backlog=[] if dry_run else db.rpc('btb_research_discovery_backlog')
   incoming,leads,discovery_stats=discover_triangle(fetcher,now,known=known|set(found),backlog=backlog)
   discovery_stats['community']=community_stats
   # Register newly curated sources and save their leads before publication
   # or diagnosis. The database still independently verifies every candidate.
   if dry_run:
    counts['proposed_discovery_leads']=len(leads)
    for lead in leads[:10]:
     print(json.dumps({'action':'proposed_discovery_lead','title':lead['title'],
       'source':lead['source_url'],'target':lead['target_url']}))
   elif leads or any(c.get('policy') in ('triangle-form-auto-v1','triangle-form-calendar-v2') for c in incoming):
    # The registry and accepted leads commit together, so the SQL publisher
    # can recognize newly curated Triangle sources immediately.
    try:
     saved=register_discovery_sources(db,leads)
    except RuntimeError as error:
     # Ingestion errors are visible and fail the run, but unrelated
     # already-published lead reconciliation can still proceed.
     problems.append(str(error)[:200])
     counts['discovery_lead_ingestion_failed']=1
    else:
     discovery_stats['source_registry_count']=saved.get('approved_sources')
     counts['discovery_leads_seen']=saved.get('saved',0)
     counts['discovery_leads_skipped']=saved.get('skipped',0)
     counts['lead_cardinality_conflicts']=saved.get('cardinality_conflicts',0)
     if saved.get('rejected_organizers'):
      discovery_stats['rejected_organizers']=saved['rejected_organizers']
      counts['discovery_sources_rejected']=len(saved['rejected_organizers'])
     # Separate HTTP RPC = separate committed transaction. Never reconcile
     # freshly inserted lead rows within the same bulk upsert command.
     try:
      finalized=db.rpc('btb_research_finalize_discovery_leads')
     except RuntimeError as error:
      problems.append(str(error)[:200])
      counts['post_ingest_reconciliation_failed']=1
     else:
      counts['post_ingest_leads_resolved']=finalized.get('resolved',0)
   for candidate in incoming:
    data=candidate['candidate']
    key=(canonical_application(data['application_url']) or data['application_url'],data['starts_on'])
    if key in known or key in found:continue
    apply(None,candidate)
   # Public, current vendor programs that do not expose one event date or
   # use a non-Eventeny application (municipal pages, state PDFs, guest forms).
   # Each program is independently source-bound and published through the
   # evidence-gated backend; unverified pages do not become new leads.
   discovery_stats['market_catalog_unconfirmed']=catalog_notes
   discovery_stats['official_programs_checked']=len(official_programs)
   discovery_stats['official_program_form_access']={r.get('program',r['candidate']['market_slug']):r.get('form_state')
     for r in official_programs if r.get('form_state')!='not_applicable'}
   discovery_stats['official_programs_unconfirmed']=program_notes
   for candidate in official_programs:
    data=candidate['candidate']
    key=(data['application_url'],data['starts_on'])
    if key not in known and key not in found:
     apply(None,candidate)
   from recurring_market import discover_recurring
   recurring_diagnostics=[]
   for candidate in discover_recurring(fetcher,now,diagnostics=recurring_diagnostics):
    data=candidate['candidate']
    key=(data['application_url'],data['starts_on'])
    if key not in known:
     apply(None,candidate)
   from multidate_research import discover_multidate
   multidate_notes=[]
   for candidate in discover_multidate(fetcher,now,diagnostics=multidate_notes):
    data=candidate['candidate']
    key=(data['application_url'],data['starts_on'])
    if key not in known and key not in found:
     apply(None,candidate)
   discovery_stats['multidate_research_notes']=multidate_notes[:8]
   from seasonal_research import discover_seasonal
   seasonal_notes=[]
   for candidate in discover_seasonal(fetcher,now,diagnostics=seasonal_notes):
    data=candidate['candidate']
    key=(data['application_url'],data['starts_on'])
    if key not in known and key not in found:
     apply(None,candidate)
   discovery_stats['seasonal_research_notes']=seasonal_notes[:12]
   # Cross-reference Explore Markets profiles with published opportunities.
   # Only an explicitly approved official-source adapter can auto-publish.
   # An ordinary market website or past schedule is not evidence of open intake.
   gap_context={'markets':[],'count':0} if dry_run else db.rpc('btb_research_market_gaps')
   from ongoing_market import verify_raleigh
   ongoing_notes=[]
   for market in gap_context.get('markets',[]):
    if market.get('slug')!='the-raleigh-market':continue
    try:
     result=verify_raleigh(fetcher,now)
     apply(None,result)
    except Uncertain as exc:
     ongoing_notes.append('the-raleigh-market: '+str(exc)[:170])
    except Exception:
     ongoing_notes.append('the-raleigh-market: official pages or application currently inaccessible')
   from market_gap_audit import audit_missing_markets
   rolling_candidates=gap_context.get('rolling_candidates',gap_context.get('markets',[]))
   # Survey every selected official page before deeper form checks can spend
   # the remaining allowance. Broad discovery has its own request budget.
   gap_fetcher=Fetcher(limit=24)
   gap_survey=audit_missing_markets(rolling_candidates,gap_fetcher,now,limit=8)
   from generic_ongoing import verify_generic_market
   verified_rolling=0
   generic_rolling_notes=[]
   generic_rolling_attempted=0
   selected=set(gap_survey.get('selected_slugs',[]))
   for market in rolling_candidates:
    if market.get('slug') not in selected or market.get('slug')=='the-raleigh-market':continue
    if gap_fetcher.requests>=gap_fetcher.limit:break
    generic_rolling_attempted+=1
    try:
     candidate=verify_generic_market(market,gap_fetcher,now)
     apply(None,candidate)
     verified_rolling+=1
    except Uncertain as exc:
     generic_rolling_notes.append({'slug':market.get('slug'),'reason':str(exc)[:170]})
    except Exception:
     # Incomplete or temporarily unreadable evidence must not invent an
     # application or prevent independently verified dated opportunities.
     generic_rolling_notes.append({'slug':market.get('slug'),'reason':'Official source, public form, or parser unavailable'})
   discovery_stats['generic_rolling_attempted']=generic_rolling_attempted
   discovery_stats['generic_rolling_research_notes']=generic_rolling_notes
   discovery_stats['generic_rolling_candidates_verified']=verified_rolling
   discovery_stats['market_gap_official_survey']=gap_survey
   discovery_stats['market_gap_source_requests']=gap_fetcher.requests
   discovery_stats['explore_markets_without_ongoing_opportunities']=gap_context.get('rolling_candidate_count',len(rolling_candidates))
   discovery_stats['explore_markets_without_active_opportunities']=gap_context.get('count',0)
   discovery_stats['ongoing_market_research_notes']=ongoing_notes
   discovery_stats['market_gap_candidates']=[{'slug':m.get('slug'),'city':m.get('city')}
     for m in gap_context.get('markets',[])[:50]]
   # Research each saved/new lead and persist the *reason* it could not be
   # published. This is diagnostic evidence, never an automatic approval.
   from deep_research import diagnose_leads
   research_rows,research_counts=diagnose_leads(backlog+leads,fetcher,now,limit=80,reserve=24)
   discovery_stats['lead_research_states']=research_counts
   discovery_stats['diagnosed_leads']=len(research_rows)
   if dry_run:
    counts['proposed_lead_diagnostics']=len(research_rows)
   elif research_rows:
    diagnostic_result=db.rpc('btb_research_diagnose_leads',{'p_diagnostics':research_rows})
    counts['leads_diagnosed']=diagnostic_result.get('updated',0)
   regional=discovery_stats.get('regional_search',{})
   if regional.get('queries_attempted') and not regional.get('queries_succeeded') and not regional.get('fallback_queries_with_results'):
    regional['warning']='Regional web search was unavailable. Official-source checks continued; discovery coverage is incomplete.'
   elif regional.get('queries_attempted') and not regional.get('result_urls'):
    regional['warning']='Web search returned no relevant vendor leads. Official-source checks continued; this does not establish complete Triangle coverage.'
   if regional.get('unapproved_source_count'):
    counts['new_source_hints']=regional['unapproved_source_count']
    print(json.dumps({'action':'new_sources_need_review','sources':regional.get('unapproved_sources',[])}))
   # Verify current official-page relationships before retiring saved or new
   # leads. Published listings on manual edit hold are still valid evidence.
   if backlog or leads:
    from lead_coverage import coverage_receipts
    from discovery import SOURCES as COVERAGE_SOURCES
    coverage_context=db.rpc('btb_research_coverage_context')
    coverage,coverage_stats=coverage_receipts(backlog+leads,coverage_context,
        fetcher,{root for _,_,root in COVERAGE_SOURCES})
    discovery_stats['published_lead_coverage']=coverage_stats
    if dry_run:
     counts['proposed_covered_leads']=len(coverage)
    elif coverage:
     coverage_result=db.rpc('btb_research_reconcile_covered_leads',
                            {'p_receipts':coverage})
     counts['covered_leads_resolved']=coverage_result.get('resolved',0)
   # Reconcile source-linked Google shortcuts to their real forms. This is
   # independent of vendor application openness: a redirect only proves two
   # URLs identify the same already-published application, never publication.
   # Check both saved and newly discovered leads when discovery runs.
   from lead_reconciliation import reconcile_shortcuts
   from discovery import SOURCES
   shortcut_receipts=reconcile_shortcuts(backlog+leads,fetcher,{root for _,_,root in SOURCES})
   discovery_stats['verified_shortcut_receipts']=len(shortcut_receipts)
   if dry_run:
    counts['proposed_shortcut_reconciliations']=len(shortcut_receipts)
   elif shortcut_receipts:
    reconciled=db.rpc('btb_research_reconcile_form_shortcuts',{'p_receipts':shortcut_receipts})
    counts['shortcuts_resolved']=reconciled.get('resolved',0)
   discovery_stats['recurring_verification_notes']=recurring_diagnostics[:8]
  if fetcher.requests>=fetcher.limit:
   counts['source_budget_reached']+=1
   print('::warning::Source request budget reached. Remaining candidates will be checked on subsequent runs.')
  if getattr(fetcher,'browser_enabled',False):
   discovery_stats['browser_forms']={'attempts':fetcher.browser_attempts,
    'successful_public_renders':fetcher.browser_successes,
    'failure_reasons':getattr(fetcher,'browser_failures',{}),
    'attempt_limit':fetcher.browser_max_attempts,
    'brewgaloo_form_probe':form_probe}
  # Independent request budget prevents broad discovery from starving the
  # optional facts audit. No listing is opened/closed/published by this pass.
  from fact_research import audit_published
  discovery_stats['published_field_audit']=audit_published(db,Fetcher(limit=120),dry_run,now,context if dry_run else None)
  summary={'dry_run':dry_run,'counts':dict(counts),'issues':problems[:12],'source_requests':fetcher.requests}
  summary['recheck' if recheck_only else 'discovery']=discovery_stats
  summary['failed']=bool(problems)
  if not dry_run:db.rpc('btb_research_run',{'p_id':run_id,'p_summary':summary})
  print(json.dumps(summary))
  if problems:raise RuntimeError('One or more official discovery sources failed. See admin run history.')
 except Exception:
  if run_id:
   try:db.rpc('btb_research_run',{'p_id':run_id,'p_summary':{'failed':True,'counts':dict(counts),'issues':problems[:12] or ['Worker stopped before completing; inspect GitHub Actions.']}})
   except Exception:pass
  raise
if __name__=='__main__':
 parser=argparse.ArgumentParser()
 parser.add_argument('--dry-run',action='store_true',help='Preview decisions without writing to Supabase')
 parser.add_argument('--recheck-only',action='store_true',help='Recheck saved opportunities without searching for new ones')
 args=parser.parse_args()
 try:run(args.dry_run,recheck_only=args.recheck_only)
 except Exception as error:print(str(error),file=sys.stderr);sys.exit(1)
