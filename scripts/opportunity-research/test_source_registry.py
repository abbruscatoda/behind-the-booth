"""Ensure official source registry cannot drift from Triangle discovery sources."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
import discovery
import verifier
import run as worker
import sync_sources
import recurring_market
import seasonal_research
import multidate_research
import deep_research
import lead_reconciliation

class SourceRegistryTests(unittest.TestCase):
 def test_all_curated_roots_are_safe_and_unique(self):
  self.assertGreaterEqual(len(discovery.SOURCES),25)
  urls=[root for _,_,root in discovery.SOURCES]
  self.assertEqual(len(urls),len(set(urls)))
  for organizer,city,root in discovery.SOURCES:
   with self.subTest(root=root):
    self.assertTrue(verifier.valid_url(root))
    self.assertGreaterEqual(len(organizer),2)
    self.assertGreaterEqual(len(city),3)

 def test_handled_sql_failure_is_not_reported_as_success(self):
  class DB:
   def rpc(self,*args):return {'failed':True,'sqlstate':'21000','stage':'source_upsert','saved':0}
  with self.assertRaisesRegex(RuntimeError,'source_upsert, code 21000'):
   worker.register_discovery_sources(DB(),[])
 def test_missing_registry_confirmation_is_an_error(self):
  class DB:
   def rpc(self,*args):return {'saved':0,'skipped':0}
  with self.assertRaisesRegex(RuntimeError,'did not confirm'):
   worker.register_discovery_sources(DB(),[])

 def test_partial_registry_sync_reports_the_rejected_organizer(self):
  class DB:
   def rpc(self,name,body):
    return {'accepted_sources':len(body['p_sources'])-1,'rejected_source_positions':[2],
            'approved_sources':len(body['p_sources']),'saved':3}
  with contextlib.redirect_stdout(io.StringIO()) as logs:
   result=worker.register_discovery_sources(DB(),[])
  self.assertEqual(result['saved'],3)
  self.assertEqual(result['rejected_organizers'],[discovery.SOURCES[1][0]])
  self.assertIn('::warning::',logs.getvalue())

 def test_push_sync_only_updates_registries(self):
  calls=[]
  class DB:
   def rpc(self,name,body):
    calls.append(name)
    if name=='btb_research_record_discovery_leads_v2':return {'approved_sources':len(body['p_sources'])}
    if name=='btb_research_community_sync':return {'sources':len(body['p_sources'])}
    raise AssertionError('Unexpected RPC '+name)
  with patch.object(sync_sources,'Database',DB),\
       patch.object(verifier,'Fetcher',side_effect=AssertionError('Push sync must not fetch vendor sources')),\
       contextlib.redirect_stdout(io.StringIO()):
   sync_sources.main(registry_only=True)
  self.assertEqual(calls,['btb_research_record_discovery_leads_v2','btb_research_community_sync'])

 def test_worker_saves_leads_with_exact_current_source_list(self):
  calls=[]
  market={'slug':'western-wake-farmers-market','name':'Western Wake Farmers Market',
          'city':'Morrisville','website_url':'https://westernwakefarmersmarket.org/'}
  class FakeDB:
   def rpc(self,name,body=None):
    calls.append((name,body))
    if name=='btb_research_community_sync':return {'sources':len(body['p_sources'])}
    if name=='btb_research_official_hub_intake':return {'items':[]}
    if name=='btb_research_community_context':return {'leads':[]}
    if name=='btb_research_context':return {'enabled':True,'items':[]}
    if name=='btb_research_run':
     return 'test-run'
    if name=='btb_research_discovery_backlog':return []
    if name=='btb_research_market_gaps':return {'markets':[market],'count':1}
    if name=='btb_research_coverage_context':return []
    if name=='btb_research_fact_context':return {'items':[]}
    if name=='btb_research_finalize_discovery_leads':return {'resolved':0}
    if name=='btb_research_record_discovery_leads_v2':
     self.assertEqual(len(body['p_sources']),len(discovery.SOURCES))
     return {'saved':1,'approved_sources':len(body['p_sources'])}
    raise AssertionError('unexpected RPC '+name)
   def assertEqual(self,a,b):
    if a!=b:raise AssertionError((a,b))
  class FakeFetcher:
   def __init__(self,limit):
    self.limit=limit
    self.requests=limit if limit==480 else 0
   def get(self,url):
    if self.requests>=self.limit:raise ValueError('Source request budget reached')
    if url!=market['website_url']:raise ValueError('Unexpected source')
    self.requests+=1
    return verifier.Document('<h1>Western Wake Farmers Market</h1>'),'a'*64
  lead={'target_url':'https://forms.gle/NSUe3V11UyUW3K997',
        'source_url':'https://westernwakefarmersmarket.org/',
        'organizer':'Western Wake Farmers Market','city':'Morrisville',
        'title':'Learn more and apply'}
  with patch.object(worker,'Database',FakeDB),patch.object(worker,'Fetcher',FakeFetcher),patch('community_intake.live_venue_calls',return_value=([],[])),\
       patch.object(worker,'discover',return_value=([],[])),\
       patch.object(worker,'discover_triangle',return_value=([],[lead],{})),\
       patch.object(recurring_market,'discover_recurring',return_value=[]),\
       patch.object(seasonal_research,'discover_seasonal',return_value=[]),\
       patch.object(multidate_research,'discover_multidate',return_value=[]),\
       patch.object(deep_research,'diagnose_leads',return_value=([],{})),\
       patch.object(lead_reconciliation,'reconcile_shortcuts',return_value=[]),\
       contextlib.redirect_stdout(io.StringIO()) as logs:
   worker.run(False)
  record=[body for name,body in calls if name=='btb_research_record_discovery_leads_v2']
  self.assertEqual(len(record),1)
  self.assertLess([n for n,_ in calls].index('btb_research_record_discovery_leads_v2'),
                  [n for n,_ in calls].index('btb_research_finalize_discovery_leads'))
  self.assertEqual(record[0]['p_sources'],
   [{'organizer':name,'city':city,'source_url':root} for name,city,root in discovery.SOURCES])
  report=json.loads(logs.getvalue().splitlines()[-1])
  self.assertEqual(report['source_requests'],480)
  self.assertEqual(report['discovery']['market_gap_official_survey']['checked'],1)
  self.assertEqual(report['discovery']['market_gap_official_survey']['attempted'],1)
  self.assertEqual(report['discovery']['generic_rolling_attempted'],1)

if __name__=='__main__':unittest.main()
