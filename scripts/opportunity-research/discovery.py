"""Triangle-wide discovery: search hints + curated organizer sources, never blind publication.

Every incoming Internet link is untrusted. Fetch only exact approved HTTPS hosts,
validate Eventeny event + vendor-application metadata, and stage new listings as
unpublished drafts. Other organizer application links become private admin leads.
Standard library only; the search feed is optional and may be unavailable.
"""
from __future__ import annotations
from datetime import date, datetime, timezone
from html import unescape
from urllib.parse import urlencode, urlparse, urljoin
from urllib.request import Request, build_opener, HTTPRedirectHandler
import ipaddress
import re
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from verifier import (Uncertain, canonical_event, canonical_application,
                      validate_event, verify, norm, source_error, CITIES)

# Official vendor/market sources distributed throughout the Triangle.
# These are *discovery hints*, not a license to auto-publish their listings.
# All addresses must also be covered by verifier.HOSTS.
SOURCES = (
 ('Dogwood Bar & Eatery','Raleigh','https://www.dogwoodraleigh.com/'),
 ('Fairy Lights Bazaar','Raleigh','https://downtownraleigh.org/do/fairy-lights-bazaar'),
 ('Hartwell','Raleigh','https://www.hartwellraleigh.com/retail-markets'),
 ('M.I.N.E.','Durham','https://www.eventeny.com/events/krampusmarket-24719/'),
 ('GRL Market','Raleigh','https://grlmarket.com/'),
 ('North Hills','Raleigh','https://www.visitnorthhills.com/signature-events/midtown-makers-market'),
 ('Grasshopper Farms','Knightdale','https://www.grasshopperfarmsnc.com/special-events'),
 ('Unhinged Coffee & Co.','Knightdale','https://www.unhingedcoffee.co/'),
 ('NC Vintage Market','Knightdale','https://www.eventbrite.com/o/nc-vintage-market-121068658483'),
 ('Haven Farm','Knightdale','https://www.havenofknightdale.com/work-with-haven'),
 ('NC Vintage Bazaar','Raleigh','https://ncvintagebazaar.com/vendor-booths/'),
 ('The Patchwork Market','Durham','https://thepatchworkmarket.com/applytobeavendor/'),
 ('KEPT Vintage Market','Durham','https://thepatchworkmarket.com/kept-apply/'),
 ('Hummingbird Market public applications','Raleigh','https://hummingbirdmarketnc.com/vend'),
 ('Hummingbird Market application links','Raleigh','https://linktr.ee/hummingbirdmarketnc'),
 ('NoRa Cafe','Raleigh','https://www.noracafenc.com/nora-night'),
 ('The Wright Village','Raleigh','https://www.thewrightvillage.com/events'),
 ('Sneaky Penguin Brewing','Raleigh','https://www.sneakypenguinbrewing.com/events'),
 ('Nomadas Coffee','Durham','https://www.nomadascoffee.com/'),
 ('The Durham Hotel','Durham','https://www.thedurham.com/events/'),
 ('Rebus Works','Raleigh','https://www.rebusworks.us/sundayfundaymarket'),
 ('Raleigh Retro Gamers','Raleigh','https://raleighretrogamers.com/vendors/'),
 ('The MAKRS Society','Raleigh','https://makrs.com/market-applications'),
 ('Durham Parks & Recreation','Durham','https://www.dprplaymore.org/331/Vendor-Performer-Information'),
 ('Durham Central Park','Durham','https://durhamcentralpark.org/events/'),
 ('Triangle Pop-Up', 'Raleigh', 'https://www.trianglepopup.com/applications'),
 ('Pop-Up Raleigh','Raleigh','https://popupraleigh.com/9-2/'),
 ('City of Raleigh Museum','Raleigh','https://raleighnc.gov/parks-and-recreation/news/apply-be-holiday-sip-n-shop-vendor'),
 ('City of Raleigh','Raleigh','https://raleighnc.gov/events'),
 ('Town of Cary','Cary','https://www.carync.gov/recreation-enjoyment/events'),
 ('Town of Apex','Apex','https://www.apexnc.org/428/Special-Events-Festivals'),
 ('Chapel Hill Community Arts & Culture','Chapel Hill','https://www.chapelhillarts.org/applications/'),
 ('Town of Wake Forest food vendors','Wake Forest','https://www.wakeforestnc.gov/downtown-development/food-vendors'),
 ('Town of Wake Forest PRCR','Wake Forest','https://www.wakeforestnc.gov/parks-recreation-cultural-resources/prcr-food-vendors'),
 ('Town of Rolesville','Rolesville','https://www.rolesvillenc.gov/parks-recreation/special-events/fall-funfest'),
 ('Wendell Chamber','Wendell','https://www.wendellchamber.com/food-vendor/'),
 ('Sweetwater Town Center','Apex','https://sweetwaterapex.com/vendor-and-sponsorship/'),
 ('Triangle Art Works','Raleigh','https://www.triangleartworks.org/arts-and-craft-markets'),
 ('Night Market Company', 'Cary', 'https://thenightmarketcompany.com/'),
 ('Shop Local Raleigh', 'Raleigh', 'https://shoplocalraleigh.org/vendor-information/'),
 ('Geek and Grub', 'Raleigh', 'https://www.geekandgrubmarket.com/vendorapplication'),
 ('Hummingbird Market', 'Raleigh', 'https://hummingbirdmarketnc.com/member-markets'),
 ('Cary Farmers Market', 'Cary', 'https://www.caryfarmersmarket.com/vendor-application/'),
 ('Hillsborough Arts Council', 'Hillsborough', 'https://www.hillsboroughartscouncil.org/last-fridays-markets'),
 ('The Bazaar', 'Carrboro', 'https://www.takethehighstreet.com/thebazaar'),
 ('Black Farmers Market', 'Durham', 'https://blackfarmersmkt.org/the-market/'),
 ('Durham Craft Market', 'Durham', 'https://www.durhamcraftmarket.com/saturdays-in-durham-central-park.html'),
 ('Carrboro Farmers Market', 'Carrboro', 'https://www.carrborofarmersmarket.com/'),
 ('Apex Farmers Market', 'Apex', 'https://www.apexfarmersmarket.com/'),
 ('Chapel Hill Farmers Market', 'Chapel Hill', 'https://www.thechapelhillfarmersmarket.com/'),
 ('Holly Springs Farmers Market', 'Holly Springs', 'https://www.hollyspringsnc.gov/319/Farmers-Market'),
 ('Western Wake Farmers Market', 'Morrisville', 'https://westernwakefarmersmarket.org/'),
 ('Eno River Farmers Market', 'Hillsborough', 'https://www.enoriverfarmersmarket.com/'),
 ('Fuquay-Varina Growers Market', 'Fuquay-Varina', 'https://www.fvgrowersmarket.com/'),
 ('YMCA of the Triangle', 'Cary', 'https://www.ymcatriangle.org/events/vendor-market'),
 ('Artspace', 'Raleigh', 'https://artspacenc.org/calls-for-art/'),
 ('Artsplosure', 'Raleigh', 'https://www.artsplosure.org/first-night-raleigh'),
 ('Wake Forest Farmers Market','Wake Forest','https://wakeforestmarket.org/vendors/become-a-vendor/'),
 ('Chatham Mills Farmers Market','Pittsboro','https://www.chathammillsfarmersmarket.com/vendors/'),
 ('Town of Garner','Garner','https://www.garnernc.gov/departments/parks-recreation-and-cultural-resources/events/vendor-interest'),
 ('Town of Knightdale','Knightdale','https://www.knightdalenc.gov/parks-recreation-and-cultural-programs/festivals-and-events/vendor-interest-form'),
 ('State Farmers Market','Raleigh','https://www.ncagr.gov/divisions/marketing/farmers-markets-agricultural-centers/state-farmers-market-raleigh/vendor-information'),
)
# Four-region search: no account or API key. Results supply *URLs only*, never
# dates, names, organizer, availability, or prices.
REGIONS = ('Raleigh', 'Durham', 'Cary Apex', 'Chapel Hill Carrboro')
MAX_FEED_BYTES = 300_000
MAX_LINKS = 40
MAX_EVENTS = 65
MAX_APPLICATIONS = 50
MAX_NEW_DRAFTS = 24
MAX_LEADS = 80

# Organizer-hosted event pages found in manual research. Dates retire search
# links only. The event, vendor form and current intake are always read live.
REVIEWED_EVENTENY_EVENTS = (
 (date(2027, 1, 17), 'https://www.eventeny.com/events/anime-market-jan-2027-28891/'),
 (date(2027, 4, 10), 'https://www.eventeny.com/events/mebane-spring-vendor-market-36673/'),
 (date(2027, 4, 25), 'https://www.eventeny.com/events/carolina-fear-fest-2027-33105/'),
)

EVENTENY_ORGANIZERS = (
 'https://www.eventeny.com/company/?c=67442',  # Anime Paradaisu
 'https://www.eventeny.com/company/shopandstrollmarkets/',
 'https://www.eventeny.com/company/?c=28552',  # Carolina Fear Fest
 'https://www.eventeny.com/company/newrowproductions/',
)

def reviewed_event_urls(fetcher,now):
 """Read upcoming, in-region events directly from public organizer profiles."""
 from category_rules import nodes_with_parents,visible_text
 today=now.astimezone(ZoneInfo('America/New_York')).date()
 events=[url for last_day,url in REVIEWED_EVENTENY_EVENTS if last_day>=today]
 failures=[]
 for profile in EVENTENY_ORGANIZERS:
  try:doc,_=fetcher.get(profile)
  except (OSError,ValueError) as error:
   failures.append({'source':profile,'reason':source_error(error)})
   continue
  upcoming={}
  for section in doc.root.walk():
   if section.tag!='section' or not any(n.tag=='h1' and n.text().startswith('Events hosted by ') for n in section.children if hasattr(n,'tag')):continue
   for node,parents in nodes_with_parents(section):
    if node.tag!='a' or not node.attrs.get('href') or any(p.attrs.get('data-section')=='past-events' for p in parents):continue
    url=canonical_event(urljoin(profile,node.attrs['href']))
    place=visible_text(node).lower().split(' . north carolina',1)
    if url and len(place)==2 and place[0].strip() in CITIES:upcoming.setdefault(url,None)
  events.extend(list(upcoming)[:5])
 return list(dict.fromkeys(events))[:MAX_EVENTS],failures

class NoSearchRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):
  raise ValueError('Search feed redirected')

def is_safe_lead_url(value):
 try:
  p=urlparse(value)
  host=p.hostname or ''
  if p.scheme!='https' or not host or not re.fullmatch(r'[A-Za-z0-9.-]{4,180}',host):
   return False
  if p.username or p.password or p.port not in (None,443) or p.fragment or len(value)>1200:
   return False
  if host in {'localhost','localhost.localdomain'} or host.endswith(('.localhost','.local','.internal','.test')):
   return False
  try:
   ipaddress.ip_address(host)
   return False
  except ValueError:
   pass
  return True
 except ValueError:return False

def is_application_hint(url,label):
 if not is_safe_lead_url(url):return False
 p=urlparse(url)
 # Discovery should surface actionable vendor applications, not the site's
 # vendor directory, employment application, PDF policies, or advertisements.
 if p.path.lower().endswith(('.pdf','.jpg','.png','.zip')):return False
 title=label.lower().strip()
 path=p.path.lower().replace('-',' ').replace('_',' ')
 combined=title+' '+path
 if re.search(r'\b(?:volunteer|musician|employment|work with us|careers?|staff|job|jobs|hiring|'
              r'faq|faqs|rules|policies|resources?|directories|members|our vendors|meet our vendors|'
              r'payment|payments|closed|fundrais(?:er|ing)|community booth|nonprofit|sponsor|'              r'survey|teaching artists?|workshops?|programs?\s*&\s*registration)\b',combined):
  return False
 # Do not present municipal planning, culture-program and general event links
 # as vendor-application leads. Events remain useful *research sources*;
 # dedicated dated-event discovery checks their real vendor forms.
 nonvendor = re.search(
  r'\b(?:planning|development|advisory board|public art proposal|'
  r'public spaces artwork|art transit bus shelters|parade participant|'
  r'registration instructions|online application portal|board vacancy|'
  r'performer registration|performer database)\b',combined,re.I)
 if nonvendor and not re.search(r'\b(?:vendor|vending|booth|stall|food truck)\b',combined):
  return False
 if re.search(r'/(?:upcoming-event|events)/',p.path,re.I) and not re.search(
     r'\b(?:apply|application|vendor registration|vendor form)\b',title):
  return False
 if p.hostname in {'godaddy.com','www.godaddy.com'}:return False
 if canonical_application(url):return True
 if p.hostname=='forms.monday.com':
  from verifier import valid_url
  return bool(valid_url(url) and re.search(r'vendor|market|apply|application',title,re.I))
 if p.hostname in {'docs.google.com','forms.gle','form.jotform.com','pci.jotform.com'}:
  from verifier import valid_url
  if p.hostname=='pci.jotform.com':
   return bool(re.fullmatch(r'/form/[0-9]{10,20}',p.path) and not p.query)
  return valid_url(url)
 # A generic vendor information page is not a new application.
 if re.search(r'\b(?:info|information|opportunities|our vendors|vendor list)\b',combined) and not re.search(r'\b(?:apply|application|applications|register|registration)\b',title):
  return False
 return bool(re.search(r'\b(?:apply|application|applications|registration|register)\b',combined)
             or re.search(r'\b(?:be|become) a vendor\b',combined))

def search_urls(now, opener=None):
 """Optional keyless search discovery. Fail closed to an empty set on outages."""
 opener=opener or build_opener(NoSearchRedirect())
 urls=set()
 for region in REGIONS:
  q=f'site:eventeny.com/events/ vendor application {region} North Carolina {now.year} {now.year+1}'
  endpoint='https://www.bing.com/search?'+urlencode({'q':q,'format':'rss'})
  try:
   with opener.open(Request(endpoint,headers={'User-Agent':'BehindTheBoothDiscovery/1.0'}),timeout=8) as response:
    if urlparse(response.url).hostname not in {'www.bing.com','bing.com'}:continue
    raw=response.read(MAX_FEED_BYTES+1)
   if len(raw)>MAX_FEED_BYTES or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():continue
   root=ET.fromstring(raw)
   if root.tag!='rss':continue
   for link in root.findall('.//item/link'):
    if link.text:
     event=canonical_event(link.text.strip())
     if event:urls.add(event)
  except (OSError,ValueError,ET.ParseError):
   # Search hints are never required for the existing verified-listing checks.
   continue
 return urls

def extract_links(doc, base):
 """Collect only bounded, explicit links from trusted source pages."""
 event_urls=set()
 app_urls=set()
 lead_urls=set()
 for node in doc.root.walk():
  if node.tag!='a' or not node.attrs.get('href'):continue
  url=urljoin(base,node.attrs['href'])
  event=canonical_event(url)
  if event:
   event_urls.add(event);continue
  app=canonical_application(url)
  if app:
   app_urls.add(app);continue
  label=node.text()[:180]
  if url.rstrip('/#')!=base.rstrip('/#') and is_application_hint(url,label):lead_urls.add((url,label))
 return event_urls,app_urls,lead_urls

def _stage_event(source,app,fetcher,now):
 """Verify a new dated Eventeny application before requesting automatic publication."""
 doc,_=fetcher.get(source)
 metadata=list(doc.events())
 if not metadata or not all(isinstance(e.get('organizer'),dict) for e in metadata):
  return None
 organizer=metadata[0]['organizer'].get('name','')
 if not organizer:return None
 try:
  _,start,end,addr=validate_event(doc,now,organizer)
 except (Uncertain,TypeError,ValueError):
  return None
 if norm(addr.get('streetAddress') or '') in {'','tba','tbd','tobeannounced','tobedetermined'}:
  return None
 if not any(canonical_application(link)==app for node in doc.root.walk()
            if 'app-card' in node.attrs.get('class','').split()
            for link in node.links(source)):
  return None
 # A dated event cannot borrow a form from another occurrence just
 # because the event name or organizer matches. The application's structured
 # event date must either match or explicitly span this dated occurrence.
 try:
  app_doc,_=fetcher.get(app)
  dates=[]
  for entry in app_doc.events():
   app_start=datetime.fromisoformat(entry['startDate'])
   app_end=datetime.fromisoformat(entry['endDate'])
   if app_start.tzinfo is None or app_end.tzinfo is None:continue
   dates.append((app_start.date(),app_end.date()))
  if not any(a<=start.date() and b>=end.date() for a,b in dates):
   return None
 except (KeyError,TypeError,ValueError):
  return None
 # This verifier checks *both* the event and application, including the organizer
 # account, dates, availability, deadline and enabled start controls.
 expected={'market_id':None,'market_organizer':organizer,
           'market_city':addr['addressLocality'],'market_state':'NC',
           'starts_on':start.date().isoformat(),'ends_on':end.date().isoformat()}
 try:
  result=verify(source,app,fetcher,now,expected_item=expected)
 except (Uncertain,ValueError,TypeError):
  return None
 candidate=result.get('candidate') or {}
 if candidate.get('availability') not in {'open','limited','waitlist'}:
  return None
 if not candidate.get('deadline') or candidate.get('state')!='NC':
  return None
 if not urlparse(source).query and datetime.fromisoformat(candidate['deadline']).date()>end.date():
  return None
 if (candidate.get('city') or '').lower() not in CITIES:
  return None
 # The database independently checks the submitted market identity, date,
 # linked source/application, category and quality receipts before publishing.
 # Never borrow an unrelated existing market or its historical reviews.
 if result.get('category_conflicts') or result.get('decision')=='closed':
  return None
 if result.get('decision')=='review' and result.get('reason')!='New or unmatched market profile: confirm identity and create/link a profile.':
  return None
 if result.get('research_quality',{}).get('fields',{}).get('identity',{}).get('status')!='confirmed':
  return None
 if result.get('research_quality',{}).get('fields',{}).get('availability',{}).get('status')!='confirmed':
  return None
 candidate['market_slug']=None
 result['decision']='publish'
 result['policy']='triangle-eventeny-auto-v1'
 result['reason']='Organizer account, dated event and enabled vendor application independently verified for automated publication.'
 return result

def verify_event_urls(event_urls,fetcher,now,known,*,limit=MAX_NEW_DRAFTS):
 """Use the same live validation and deduplication for all discovery inputs."""
 staged={}
 for event in event_urls:
  if len(staged)>=limit:break
  try:
   doc,_=fetcher.get(event)
  except (OSError,ValueError):continue
  appcards={a for node in doc.root.walk() if 'app-card' in node.attrs.get('class','').split()
            for url in node.links(event) if (a:=canonical_application(url))}
  for app in sorted(appcards)[:8]:
   try:candidate=_stage_event(event,app,fetcher,now)
   except (OSError,ValueError,KeyError,TypeError,AttributeError):continue
   if not candidate:continue
   data=candidate['candidate']
   key=(data['application_url'],data['starts_on'])
   if key in staged or key in known:continue
   staged[key]=candidate
   if len(staged)>=limit:break
 return staged

def discover_triangle(fetcher,now=None,include_search=True,known=None,include_calendars=True,backlog=None):
 """Returns (unpublished candidates, form leads, diagnostics).

 Errors on optional outside pages do not erase validated listings or turn
 source discovery into a false "no applications" claim. Unverified URLs remain
 private leads. Fully verified Eventeny opportunities are eligible for the
 separate database-side automatic publisher.
 """
 now=now or datetime.now(timezone.utc)
 known=known or set()
 reviewed_events,reviewed_failures=reviewed_event_urls(fetcher,now) if include_search else ([],[])
 staged=verify_event_urls(reviewed_events,fetcher,now,known)
 events=set()
 apps=set()
 raw_leads={}
 root_docs={}
 failures=[]
 for organizer,city,root in SOURCES:
  try:
   doc,_=fetcher.get(root)
   root_docs[root]=doc
   es,aa,links=extract_links(doc,root)
   events.update(es);apps.update(aa)
   for url,label in sorted(links,key=lambda pair:(-len(pair[1]),pair[0])):
    if url not in raw_leads:
     raw_leads[url]={'target_url':url,'source_url':root,
       'title':(label or 'Vendor application')[:160],
       'organizer':organizer,'city':city,
       'notes':'Found on a curated organizer page. Exact event date and application status have not been verified.'}
  except Exception as error:
   failures.append(f'{organizer}: {source_error(error)}')
 search_stats={}
 if include_search:
  events.update(search_urls(now))
  from regional_search import discover_regional
  search_leads,search_events,search_stats=discover_regional(fetcher,now,SOURCES,root_docs)
  events.update(search_events)
  for lead in search_leads:raw_leads.setdefault(lead['target_url'],lead)
 # Join dated official event calendars to specific organizer applications.
 # This is an evidence-gathering layer, NOT permission to publish. Existing
 # Eventeny and public-form source validators still make the decision.
 from calendar_research import discover_calendars
 if include_calendars:
  cal_events,calendar_pairs,calendar_stats=discover_calendars(fetcher,now=now)
  events.update(cal_events)
 else:
  calendar_pairs=[]
  calendar_stats={'calendar_sources':0,'calendar_event_pages_inspected':0,
                  'calendar_eventeny_urls':0,'calendar_form_pairs':0,
                  'calendar_source_failures':[]}
 # Keep dated official event hints even when no public application can yet
 # be verified. Calendar evidence never declares a vendor opening.
 for hint in calendar_stats.pop('_event_leads',[]):
  raw_leads.setdefault(hint['target_url'],hint)
 # Follow only one same-host application page from each curated organizer.
 # An organizer's front page often links to a separate, current application
 # index; that index can in turn link to a dated Eventeny event. Never crawl
 # unrelated domains, form submissions, arbitrary URLs, or multiple layers.
 from verifier import valid_url
 followed=set()
 for entry in list(raw_leads.values()):
  target=entry['target_url']
  source=entry['source_url']
  if len(followed)>=30:break
  if urlparse(target).hostname!=urlparse(source).hostname or not valid_url(target):continue
  if target in followed:continue
  followed.add(target)
  try:
   inner,_=fetcher.get(target)
   extra_events,extra_apps,extra_leads=extract_links(inner,target)
   events.update(extra_events)
   apps.update(extra_apps)
   # Keep second-hop vendor forms rather than losing them at an application hub.
   for url,label in sorted(extra_leads):
    if valid_url(url):
     raw_leads.setdefault(url,{'target_url':url,'source_url':target,
       'title':(label or 'Vendor application')[:160],
       'organizer':entry['organizer'],'city':entry['city'],
       'notes':'Found via a curated organizer application hub; date and intake still need verification.'})
  except Exception:
   continue
 # Recognized vendor-application links can supply their *own* Eventeny event URL.
 for app in sorted(apps)[:MAX_APPLICATIONS]:
  try:
   doc,_=fetcher.get(app)
   for e in doc.events():
    url=canonical_event(e.get('url',''))
    if url:events.add(url)
   for link in doc.root.links(app):
    url=canonical_event(link)
    if url:events.add(url)
  except Exception:
   continue
 from regional_search import rotate
 remaining_events=rotate(sorted(events.difference(reviewed_events)),now,MAX_EVENTS-len(reviewed_events))
 staged.update(verify_event_urls(remaining_events,fetcher,now,known|set(staged),limit=MAX_NEW_DRAFTS-len(staged)))
 # Previously saved applications are re-researched even when they
 # were outside the earlier per-run discovery slice. A saved URL alone is
 # never evidence: the currently fetched official organizer root must still
 # link to the exact application before it may be considered.
 from form_discovery import verify_public_form
 saved_hints=[]
 for entry in (backlog or [])[:160]:
  source=entry.get('source_url')
  url=entry.get('target_url')
  doc=root_docs.get(source)
  if not doc or url not in doc.root.links(source):continue
  if not is_application_hint(url,entry.get('title','')):continue
  saved_hints.append(entry)
  raw_leads.setdefault(url,entry)
 # Every run re-examines all saved and newly found links as organizer groups.
 # Evidence can be assembled from a dated event on one official page and an
 # application on another, but the strict form verifier checks the entire
 # source path before permitting publication.
 from market_research import investigate_groups,MAX_PAIRS
 from calendar_research import MAX_CALENDAR_FORMS
 grouped_pairs,grouped_stats=investigate_groups(saved_hints+list(raw_leads.values()),fetcher,now=now)
 verified_forms=0
 considered_forms=0
 seen_forms=set()
 for lead in (grouped_pairs+calendar_pairs+saved_hints+list(raw_leads.values()))[:MAX_LEADS+MAX_PAIRS+MAX_CALENDAR_FORMS+40]:
  pair=(lead.get('source_url'),lead.get('target_url'))
  if pair in seen_forms:continue
  seen_forms.add(pair)
  considered_forms+=1
  if len(staged)>=MAX_NEW_DRAFTS:break
  result=verify_public_form(lead,fetcher,now)
  if not result:continue
  data=result['candidate']
  key=(data['application_url'],data['starts_on'])
  if key in known or key in staged:continue
  staged[key]=result
  verified_forms+=1
 # Never put already-published applications back into the action queue,
 # regardless of whether their source uses Eventeny or a public form.
 known_apps={url for url,_ in known if url}
 leads=rotate([lead for lead in raw_leads.values() if lead['target_url'] not in known_apps],now,MAX_LEADS)
 stats={'discovery_sources':len(SOURCES),'optional_source_failures':failures[:10],
        'reviewed_event_links':len(reviewed_events),'reviewed_event_source_failures':reviewed_failures,
        'discovery_event_urls':len(events.union(reviewed_events)),'discovery_vendor_application_urls':len(apps),
        'discovery_followed_organizer_pages':len(followed),
        'discovery_verified_candidates':len(staged),
        'discovery_verified_public_forms':verified_forms,'discovery_unconfirmed_leads':len(leads),
        'previous_leads_rechecked':len(saved_hints),
        'form_leads_considered':considered_forms,
        'calendar':calendar_stats,'regional_search':search_stats,
        'grouped_research':grouped_stats}
 return list(staged.values()),leads,stats
