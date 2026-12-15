"""Regressions for public-source discovery and renewal when search is empty."""
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from unittest import TestCase
from unittest.mock import patch

import community_discovery as community
from community_intake import PIMENTO, SPRING_HAVEN, live_venue_calls
from community_recheck import ccs_choice, recheck_community_call
from discovery import reviewed_event_urls
from run import ResearchRPCError
from sync_sources import publish_batch
from verifier import Document, Uncertain

NOW = datetime(2026,12,15,15,tzinfo=timezone.utc)
PIMENTO_EVENT = 'https://downtowncarypark.com/things-to-do/calendar/w_2027-pimento-cheese-festival'
SPRING_SITE = 'https://www.renfest.farm/'
SPRING_HTML = """<h1>Spring Haven Renaissance Festival</h1>
<form aria-label="Vendor Apps Spring 2027">
We're hosting the Spring Haven Farm Renaissance Festival, happening May 1st and 2nd 2027.
A non-refundable $5 application fee is required. Non-refundable $35.00 (10' x 10') and $55.00 (10' x 20') vendor booth fee.
We are not accepting vendors who sell 3D-printed toys.
<button type="button" data-hook="submit-button">Submit</button></form>"""

class Pages:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        if url not in self.pages:
            raise Uncertain('Unexpected source')
        return Document(self.pages[url]), 'a' * 64


class AutonomousIntakeTests(TestCase):
    def test_organizer_forms_keep_scope_live_controls_and_real_prices(self):
        pages = {
            PIMENTO: """<h1>Pimento Cheese Festival Vendor Application</h1><p>
 All applications are due by 11:59 p.m. on Friday, January 15, 2027.
 The Town of Cary and Downtown Cary Park are hosting the 9th annual Pimento Cheese Festival on Saturday, April 10, 2027.
 The fee is $150 for the event.</p>
 <form><h2>2027 Pimento Cheese Festival Application Form</h2><button type="submit">Submit</button></form>""",
            PIMENTO_EVENT: f'<h1>2027 Pimento Cheese Festival</h1><p>April 10, 2027. Downtown Cary Park, Cary, NC.</p><a href="{PIMENTO}">Apply to be a vendor</a>',
            SPRING_HAVEN: SPRING_HTML,
            SPRING_SITE: f'<meta property="og:title" content="Spring Haven Farm, 5306 Homer Ruffin Road, Chapel Hill"><a href="{SPRING_HAVEN}">Vendor Signup</a>',
        }
        records, notes = live_venue_calls(Pages(pages), NOW)
        self.assertFalse(notes)
        food, spring = [record['candidate'] for record in records]
        self.assertEqual((food['booth_fee'],food['deadline_date'],food['deadline_time_et']), (150,'2027-01-15','23:59'))
        self.assertEqual((spring['availability'],spring['starts_on'],spring['ends_on']),('open','2027-05-01','2027-05-02'))
        self.assertEqual([option['amount'] for option in spring['pricing_options']],[35,55])
        self.assertNotIn('deadline_date',spring)
        pages[SPRING_HAVEN] = SPRING_HTML.replace('type="button"', 'disabled type="button"')
        records, notes = live_venue_calls(Pages(pages), NOW)
        self.assertEqual(len(records),1)
        self.assertIn('no enabled submission', notes[0]['reason'])
        pages[PIMENTO_EVENT]=pages[PIMENTO_EVENT].replace(PIMENTO,'https://elsewhere.example/vendor')
        self.assertFalse(live_venue_calls(Pages(pages),NOW)[0])

    def test_profile_discovery_only_reads_upcoming_hosted_triangle_events(self):
        profile = 'https://www.eventeny.com/company/localmarkets/'
        pages = Pages({profile: """<section><h1>Events hosted by Local Markets</h1>
<a href="/events/live-market-8001/">Mebane . North Carolina Spring Market</a>
<a href="/events/outside-8010/">Charlotte . North Carolina Outside Market</a>
<div data-section="past-events"><a href="/events/past-market-8002/">Mebane . North Carolina Past Market</a></div>
</section><section><h1>Where we exhibit</h1><a href="/events/other-8003/">Cary . North Carolina Other organizer</a></section>"""})
        with patch('discovery.EVENTENY_ORGANIZERS',(profile,)),patch('discovery.REVIEWED_EVENTENY_EVENTS',()):
            urls, failures = reviewed_event_urls(pages,NOW)
        self.assertFalse(failures)
        self.assertEqual(urls,['https://www.eventeny.com/events/live-market-8001/'])

    def test_vendor_choice_must_be_enabled_and_attest_both_dates(self):
        selected = '<div role="checkbox" data-answer-value="Sample Market - 1/9 - 1/10 ($100/table for 2 days)"></div>'
        self.assertIn('$100/table',ccs_choice(Document(selected),'Sample Market','2027-01-09','2027-01-10'))
        for changed in (selected.replace('1/10','1/11'),selected.replace('role=', 'aria-disabled="true" role=')):
            with self.assertRaises(Uncertain):
                ccs_choice(Document(changed),'Sample Market','2027-01-09','2027-01-10')

    def test_zapp_refreshes_the_exact_show_and_never_uses_a_different_application(self):
        url='https://www.zapplication.org/event-info.php?ID=15072'
        title='Artsplosure - The Raleigh Arts Festival 2027'
        p={'title':title,'venue':'Downtown Raleigh','starts_on':'2027-05-15','ends_on':'2027-05-16','application_url':url}
        data=json.dumps('May 15 and May 16 in downtown Raleigh.')
        html=f"<h1>{title}</h1><b-button href='login.php?applyingTo=15072'>Apply to this Show</b-button><script>_phpVueData.eventShortDesc = {data};</script>"
        lead={'source_key':'artsplosure-raleigh','source_url':url,'opportunity_id':'existing-row','proposal':p}
        ready=recheck_community_call(lead,Pages({url:html}),NOW)
        self.assertEqual((ready['candidate']['availability'],ready['expected_opportunity_id']),('open','existing-row'))
        with self.assertRaises(Uncertain):
            recheck_community_call(lead,Pages({url:html.replace('applyingTo=15072','applyingTo=15073')}),NOW)

    def test_due_inbox_listing_gets_fresh_receipts_without_using_old_text(self):
        lead={'id':'row','source_key':'songbird-raleigh','proposal':{'application_url':'https://example.com/','starts_on':'2027-01-09'}}
        ready={'candidate':lead['proposal']}
        class DB:
            def rpc(self,name):
                self_name=name
                if self_name!='btb_research_community_context':
                    raise AssertionError(self_name)
                return {'rechecks':[lead]}
        fetcher=object()
        with patch('community_recheck.recheck_community_call',return_value=ready) as verify:
            result,stats=community.research_inbox(DB(),NOW,fetcher=fetcher)
        verify.assert_called_once_with(lead,fetcher,NOW)
        self.assertEqual(result,[ready])
        self.assertEqual(stats['rechecks_attempted'],1)

    def test_expired_pending_proposal_is_rescanned_from_its_public_event(self):
        url = 'https://www.songbird.bar/calendar/sample'
        proposal = {'application_url':url,'starts_on':'2027-01-09'}
        lead = {'id':'row','source_key':'songbird-raleigh','state':'unverified','proposal':proposal,
                'receipts':[{'role':'event','url':url,'checked_at':(NOW-timedelta(hours=8)).isoformat()}]}
        class DB:
            def rpc(self,name):
                if name!='btb_research_community_context':raise AssertionError(name)
                return {'leads':[lead]}
        fetcher=object()
        fresh={'candidate':proposal}
        with patch('community_recheck.recheck_community_call',return_value=fresh) as verify:
            saved,_=community.research_inbox(DB(),NOW,fetcher=fetcher)
        verify.assert_called_once_with({**lead,'source_url':url},fetcher,NOW)
        self.assertEqual(saved,[fresh])

    def test_one_invalid_publication_does_not_block_other_candidates(self):
        class DB:
            def rpc(self,name,body):
                title=body['p_result']['candidate']['title']
                if title=='An invalid call':raise ResearchRPCError('Evidence rejected','22023')
                return {'id':'published','action':'publish','created':True}
        proposals=[{'candidate':{'title':title,'starts_on':'2027-01-09','availability':'open'}}
                   for title in ('An invalid call','A verified call')]
        counts=Counter()
        with redirect_stdout(io.StringIO()):
            publish_batch(DB(),'btb_research_publish_community_call',proposals,counts)
        self.assertEqual(counts['evidence_rejected'],1)
        self.assertEqual(counts['new_opportunities'],1)
