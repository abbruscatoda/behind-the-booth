"""Synchronize reviewed sources, market identities and verified vendor intake."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from run import Database, ResearchRPCError, register_discovery_sources
from independent_markets import monitoring_leads,discover_independent
from community_discovery import WATCHLIST,research_inbox

def sync_community_sources(db):
 synced=db.rpc('btb_research_community_sync',{'p_sources':WATCHLIST})
 if synced.get('paused'):return False
 if synced.get('sources')!=len(WATCHLIST):raise RuntimeError('Community source synchronization failed.')
 return True

def publish_community(db):
 if not sync_community_sources(db):return
 candidates,_=research_inbox(db)
 for candidate in candidates:
  outcome=db.rpc('btb_research_publish_community_call',{'p_result':candidate})
  print(json.dumps({'community_event':candidate['candidate']['title'],'action':outcome.get('action'),'reason':outcome.get('reason')}))

def publish_reviewed_sources(db):
 """Run a bounded, live publication check using the existing guarded RPCs."""
 from community_intake import live_venue_calls
 from discovery import reviewed_event_urls, verify_event_urls
 from verifier import Fetcher, canonical_application
 context=db.rpc('btb_research_context')
 if not context['enabled'] or not sync_community_sources(db):return
 today=datetime.now(timezone.utc)
 fetcher=Fetcher(limit=96)
 direct,direct_notes=live_venue_calls(fetcher,today)
 known={(canonical_application(x['application_url']) or x['application_url'],x['starts_on']) for x in context['items']}
 urls,profile_failures=reviewed_event_urls(fetcher,today)
 events=verify_event_urls(urls,fetcher,today,known)
 community,community_stats=research_inbox(db,today,fetcher=fetcher)
 community={(x['candidate']['application_url'],x['candidate']['starts_on']):x for x in community+direct}
 counts=Counter()
 for rpc,results in (('btb_research_publish_community_call',community),('btb_research_publish_discovery',events)):
  for key,result in results.items():
   if rpc=='btb_research_publish_discovery' and key in community:continue
   candidate=result['candidate']
   try:outcome=db.rpc(rpc,{'p_result':result})
   except ResearchRPCError as error:
    if error.code not in {'22023','23505','23514'}:raise
    outcome={'action':'evidence_rejected','reason':str(error)}
   action=outcome['action']
   counts[action]+=1
   if action=='publish':
    if candidate.get('availability')=='closed':counts['verified_closures']+=1
    elif outcome.get('created',rpc=='btb_research_publish_discovery'):counts['new_opportunities']+=1
    else:counts['reverified_opportunities']+=1
   print(json.dumps({'title':candidate['title'],'starts_on':candidate['starts_on'],'action':action,
    'availability':candidate['availability'],'id':outcome.get('id'),'reason':outcome.get('reason')},ensure_ascii=False))
 print(json.dumps({'reviewed_sources':dict(counts),'requests':fetcher.requests,'community':community_stats,
                   'organizer_forms_unconfirmed':direct_notes,'eventeny_profiles_unavailable':profile_failures},ensure_ascii=False))
 if counts['evidence_rejected']:
  print('::warning::One or more candidates failed the existing publication guards. Review the scoped diagnostics.')

def main(community_only=False, *, registry_only=False, verified_sources=False):
 db=Database()
 if community_only:
  publish_community(db)
  return
 result=register_discovery_sources(db,monitoring_leads())
 if result.get('paused'):
  print('Automatic research is paused; source synchronization skipped.')
  return
 print('Reviewed discovery sources synchronized:',result['approved_sources'])
 if registry_only:
  sync_community_sources(db)
  return
 if verified_sources:
  publish_reviewed_sources(db)
  return
 publish_community(db)
 from verifier import Fetcher
 from market_catalog import discover_catalog
 from official_vendor_programs import verify_program
 fetcher=Fetcher(limit=48)
 receipts,notes=discover_catalog(fetcher)
 for receipt in receipts:
  outcome=db.rpc('btb_research_publish_market_catalog',{'p_result':receipt})
  print(json.dumps({'catalog_market':receipt['catalog_key'],'action':outcome.get('action')}))
 print(json.dumps({'catalog_sources_unconfirmed':notes}))
 candidates,notes=discover_independent(fetcher)
 for candidate in candidates:
  outcome=db.rpc('btb_research_publish_independent_market',{'p_result':candidate})
  print(json.dumps({'independent_market':candidate['candidate']['title'],'date':candidate['candidate']['starts_on'],'action':outcome.get('action')}))
 print(json.dumps({'independent_market_sources_unconfirmed':notes}))
 try:program=verify_program('raleigh-retro-vendor-intake',fetcher)
 except (OSError,ValueError):
  print('Raleigh Retro vendor intake is currently unconfirmed; no listing was published.')
 else:
  outcome=db.rpc('btb_research_publish_official_program',{'p_result':program})
  print(json.dumps({'program':program['program'],'action':outcome.get('action')}))

if __name__=='__main__':
 parser=argparse.ArgumentParser()
 mode=parser.add_mutually_exclusive_group()
 mode.add_argument('--community-only',action='store_true')
 mode.add_argument('--registry-only',action='store_true')
 mode.add_argument('--verified-sources',action='store_true')
 args=parser.parse_args()
 main(args.community_only,registry_only=args.registry_only,verified_sources=args.verified_sources)
