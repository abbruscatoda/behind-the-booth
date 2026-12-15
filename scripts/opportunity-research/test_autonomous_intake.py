"""Regressions for public-source discovery and renewal when search is empty."""
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import community_discovery as community
from ccs_discovery import APPLICATION as CCS_APP, CALENDAR as CCS_CALENDAR, live_ccs_calls
from community_intake import PIMENTO, SPRING_HAVEN, live_venue_calls
from community_recheck import ccs_choice, form_receipts, recheck_community_call
from discovery import reviewed_event_urls
from official_application_hubs import HUMMINGBIRD, HUMMINGBIRD_CALENDAR, KEPT, LINKTREE, verify_hub
from run import ResearchRPCError
from sync_sources import publish_batch
from verifier import Document, Uncertain, valid_url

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

    def test_google_hydration_requires_the_same_enabled_event_choice(self):
        app = 'https://docs.google.com/forms/d/e/' + 'a' * 30 + '/viewform'
        event = 'https://ccs-raleigh.com/events/test/'
        opener = Document(f'<a href="{app}">Vendor application</a>')
        html = ('<h1>Raleigh Vendor Participation Form</h1><div role="button">Submit</div>'
                '<div role="checkbox" data-answer-value="Comic Market - 1/9 - 1/10 ($100/table)"></div>')
        static = Document(html.replace('role="checkbox"', 'role="checkbox" aria-disabled="true"'))
        proposal = {'application_url':app,'title':'Comic Market','starts_on':'2027-01-09','ends_on':'2027-01-10'}
        source = {'event_url':event,'key':'ccs-raleigh-sumner'}
        class PublicReader:
            def __init__(self, rendered):
                self.rendered = rendered
            def get_rendered_form(self, url):
                return Document(self.rendered), 'f' * 64
        receipt = form_receipts(proposal.copy(),source,opener,static,PublicReader(html),NOW)
        self.assertIn('$100/table',receipt[1]['text'])
        with self.assertRaises(Uncertain):
            form_receipts(proposal.copy(),source,opener,static,PublicReader(html.replace('1/10','1/11')),NOW)

    def test_shared_kept_hub_only_verifies_the_current_named_edition(self):
        app='https://thepatchworkmarket.com/kept-apply/'
        base={'id':'fixture','updated_at':NOW.isoformat(),'source_url':KEPT,'application_url':app,
              'title':'KEPT Vintage Market — Sweethearts','starts_on':'2027-02-14','ends_on':'2027-02-14',
              'deadline_date':'2027-01-01'}
        web=Pages({
            KEPT:('<h2>KEPT 2027 markets and deadlines</h2><p>Applications: Open now. Next deadline: Sweethearts, January 1.</p>'
                  '<table><tr><td>Sweethearts (next)</td><td>February 14</td><td>Jan 1</td></tr></table>'),
            app:'<h1>KEPT Vintage Market</h1><a href="https://forms.gle/SampleForm">Apply to vend</a>',
        })
        self.assertEqual(verify_hub(base,web,NOW)['availability'],'open')
        for change in ({'title':'KEPT Vintage Market — Cosmic'},{'starts_on':'2027-02-15'}):
            with self.assertRaises(Uncertain):
                verify_hub({**base,**change},web,NOW)

    def test_hummingbird_checks_exact_calendar_when_one_application_source_is_unavailable(self):
        app='https://docs.google.com/forms/d/e/'+'a'*30+'/viewform'
        item={'id':'fixture','updated_at':NOW.isoformat(),'source_url':HUMMINGBIRD,'application_url':app,
              'title':'Hummingbird Bird Market','starts_on':'2027-04-10','ends_on':'2027-04-10',
              'deadline_date':'2027-01-15','market_slug':'hummingbird-bird-market'}
        pages={
            HUMMINGBIRD: f'<p>Vendor applications for spring 2027 are OPEN!</p><a href="{LINKTREE}">Apply here</a>',
            LINKTREE: f'<a href="{app}?usp=publish-editor">Bird Market Vendor Application</a>',
            HUMMINGBIRD_CALENDAR:'<h3>04/10/2027</h3><h4>The Bird Market with Sneaky Penguin Brewing</h4>',
        }
        class WithBlockedForm(Pages):
            def get(self, url):
                if url==app:
                    raise HTTPError(url,403,'Forbidden',{},None)
                return super().get(url)
        self.assertEqual(verify_hub(item,WithBlockedForm(pages),NOW)['availability'],'open')
        for replacement in ({
            HUMMINGBIRD_CALENDAR:pages[HUMMINGBIRD_CALENDAR].replace('04/10','04/11'),
        },{
            LINKTREE:'<p>No current Bird Market application listed</p>',
        }):
            with self.assertRaises(Uncertain):
                verify_hub(item,WithBlockedForm({**pages,**replacement}),NOW)

    def test_ccs_discovery_pairs_the_live_form_with_paged_current_calendar(self):
        upcoming='https://ccs-raleigh.com/events/local-card-show/'
        different='https://ccs-raleigh.com/events/another-card-show/'
        next_page=CCS_CALENDAR+'list/page/2/'
        def detail(title, starts, ends):
            return (f'<h1 class="tribe-events-single-event-title">{title}</h1>'
                    f'<abbr class="dtstart" title="{starts}"></abbr><abbr class="dtend" title="{ends}"></abbr>'
                    f'<p>3801 Sumner Blvd, Raleigh, NC.</p><a href="{CCS_APP}">Vendor application</a>')
        def choice(label):
            return f'<div role="checkbox" data-answer-value="{label}"></div>'
        ready=('Raleigh Vendor Participation Form<h1>What event would you like to sign up for?</h1>'
               +choice('Local Card Show - 1/9 - 1/10 ($100/table for 2 days) (Sports Card Vendors ONLY)')
               +choice('Another Card Show - 1/15 - 1/16 ($75/table for 2 days)')
               +'<div role="button">Submit</div>')
        class LivePages(Pages):
            def get_rendered_form(self, url):
                return Document(ready), 'b' * 64
        pages=LivePages({
            CCS_APP:ready.replace('role="checkbox"', 'role="checkbox" aria-disabled="true"'),
            CCS_CALENDAR:f'<a href="{next_page}">Next events</a>',
            next_page:f'<a href="{upcoming}">Local show</a><a href="{different}">Another show</a>',
            upcoming:detail('Local Card Show','2027-01-09','2027-01-10'),
            different:detail('Another Card Show','2027-01-13','2027-01-14'),
        })
        results, issues=live_ccs_calls(pages,NOW)
        self.assertEqual(len(results),1)
        saved=results[0]['candidate']
        self.assertEqual((saved['starts_on'],saved['booth_fee']),('2027-01-09',100))
        self.assertIn('Sports Card Vendors ONLY',saved['eligibility'])
        self.assertEqual([entry['url'] for entry in issues],[different])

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

    def test_athena_requires_the_linked_public_exhibitor_form_and_active_submit(self):
        source = community.SOURCES['athena-sas-cary']
        event_url, application_url = source['sources']
        token = 'A' * 22
        hosted = 'https://secure.lglforms.com/form_engine/s/' + token
        title = '2027 ATHENA Leadership Conference & Awards'
        proposal = {'title':title,'venue':'SAS Campus, Cary','starts_on':'2027-03-18',
                    'ends_on':'2027-03-18','application_url':application_url}
        payload = {'source_key':source['key'],'source_url':event_url,'opportunity_id':'existing-athena','proposal':proposal}
        form = f'<form method="post" action="/form_engine/{token}"><h2>Vendor Information</h2><input type="submit" value="Submit"></form>'
        pages = {
            event_url: f'<h1>{title}</h1><p>March 18, 2027, SAS Campus, Cary.</p><a href="{application_url}">Apply as a vendor</a>',
            application_url: f'<h1>{title}: Vendor Application</h1><img alt="March 18, 2027"><p>$250 Vendor booth fee. Apply by December 31, 2026.</p><noscript><a href="{hosted}">Open the vendor form</a></noscript>',
            hosted: form,
        }
        actual = recheck_community_call(payload,Pages(pages),NOW)['candidate']
        self.assertEqual((actual['availability'],actual['deadline_date'],actual['booth_fee']),('open','2026-12-31',250))
        self.assertTrue(valid_url(hosted))
        self.assertFalse(valid_url(hosted + '.js'))
        for html in (form.replace('Vendor Information','Registration'),form.replace('type="submit"','disabled type="submit"')):
            with self.assertRaises(Uncertain):
                recheck_community_call(payload,Pages({**pages,hosted:html}),NOW)

    def test_cary_quilting_keeps_its_opening_date_and_requires_a_live_form_afterward(self):
        source = community.SOURCES['cary-quilting-handmade-market']
        url = source['market_url']
        title = source['market_name']
        proposal = {'title':title,'venue':'935 N Harrison Ave, Cary','starts_on':'2027-10-02',
                    'ends_on':'2027-10-02','application_url':url}
        payload = {'source_key':source['key'],'source_url':url,'opportunity_id':'existing-quilting','proposal':proposal}
        event = f'<h1>{title}</h1><p>Our next Handmade Market is October 2, 2027.</p><p>935 N Harrison Ave, Cary, NC.</p>'
        notice = event + '<p>Vendor applications will open on March 1, 2027 here.</p>'
        candidate = recheck_community_call(payload,Pages({url:notice}),NOW)['candidate']
        self.assertEqual((candidate['availability'],candidate['opens_on']),('announced','2027-03-01'))
        after_opening = datetime(2027,3,1,15,tzinfo=timezone.utc)
        with self.assertRaises(Uncertain):
            recheck_community_call(payload,Pages({url:notice}),after_opening)
        target = 'https://forms.gle/FreshVendorApplication'
        pages = {url:event + f'<a href="{target}">Vendor application</a>',
                 target:f'<h1>{title} Vendor Application, October 2, 2027</h1><div role="button">Submit</div>'}
        self.assertEqual(recheck_community_call(payload,Pages(pages),after_opening)['candidate']['availability'],'open')
        with self.assertRaises(Uncertain):
            recheck_community_call(payload,Pages({**pages,target:pages[target].replace('October 2','October 3')}),after_opening)

    def test_shakori_exhibitor_route_requires_current_audience_on_the_matching_card(self):
        source = community.SOURCES['shakori-hills-pittsboro']
        event_url, application_url = source['sources'][0], source['sources'][4]
        title = 'Spring 27 Advocacy Booth Application'
        event_metadata = {'name':'Spring 2027 Shakori Hills GrassRoots Festival of Music & Dance',
                          'startDate':'2027-05-06T09:00:00-04:00','endDate':'2027-05-09T21:00:00-04:00',
                          'location':{'name':'Shakori Hills','address':{'addressLocality':'Pittsboro','addressRegion':'NC'}},
                          'eventStatus':'https://schema.org/EventScheduled',
                          'organizer':{'name':source['organizer'],'url':'https://www.eventeny.com/company/?c=1987'}}
        event = '<script type="application/ld+json">' + json.dumps(event_metadata) + '</script>'
        card = f'<div class="app-card"><a href="{application_url}">{title}</a><p>Nonprofit booth assignments.</p><a href="{application_url}">Apply now</a></div>'
        form = f'{event}<h1>{title}</h1><p>Deadline: Apr 08, 2027 12:00 am (GMT-04:00) Eastern Time</p><a href="/start">Start Application</a>'
        proposal = {'title':title,'venue':'Shakori Hills, Pittsboro','starts_on':'2027-05-06',
                    'ends_on':'2027-05-09','application_url':application_url}
        payload = {'source_key':source['key'],'source_url':event_url,'opportunity_id':'existing-booth','proposal':proposal}
        self.assertEqual(recheck_community_call(payload,Pages({event_url:event+card,application_url:form}),NOW)['candidate']['availability'],'open')
        with self.assertRaises(Uncertain):
            recheck_community_call(payload,Pages({event_url:event+card.replace('Nonprofit booth','Volunteer'),application_url:form}),NOW)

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
