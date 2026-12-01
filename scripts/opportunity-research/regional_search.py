"""Search hints never establish dates, fees, vendor availability, or source trust."""
from urllib.parse import urlparse,urlencode,urljoin,parse_qs
from datetime import timedelta
from urllib.request import Request,build_opener
import xml.etree.ElementTree as ET
import re

REGION_GROUPS=(
 'Raleigh Garner Knightdale','Durham Hillsborough Mebane',
 'Cary Apex Morrisville','Chapel Hill Carrboro Pittsboro Siler City',
 'Wake Forest Rolesville Youngsville Franklinton Creedmoor',
 'Holly Springs Fuquay-Varina Angier Clayton Wendell Zebulon',
)
INTENTS=('market festival vendor application','food truck artisan holiday market apply',
         'farmers market rolling seasonal vendor registration','call for vendors pop up craft fair','vintage thrift flea collectible market vendor application',
         'independent makers bazaar night market vendor application','bar brewery coffee shop farm venue pop up vendors',
         'women owned makers market vendor application','holiday Christmas Krampus themed market call for vendors')
MAX_QUERIES=24
MAX_RESULTS_PER_QUERY=10
MAX_SEARCH_PAGES=12
MAX_FALLBACK_QUERIES=6

MAX_PROFILE_QUERIES=16
MAX_REGIONAL_SOCIAL_QUERIES=4
MAX_INSTAGRAM_HINTS=12
IG_SITE='site:instagram.com'
MARKET_TOPIC=re.compile(r'\b(?:vendors?|applications?|artists?|makers?|markets?|festivals?|pop.up|book fair|craft fair)\b',re.I)
SCHEDULE_TOPIC=re.compile(r'\b(?:upcoming (?:events|markets)|where to find us|market schedule|market calendar|where (?:we|I) will be|(?:January|February|March|April|May|June|July|August|September|October|November|December) (?:events|markets))\b',re.I)

def instagram_post_url(url):
 """Canonical public post identity. Never turn a profile into a post."""
 try:
  p=urlparse(url)
  if p.scheme!='https' or p.hostname not in {'instagram.com','www.instagram.com'} or p.username or p.password or p.port not in (None,443) or p.fragment:return None
  match=re.fullmatch(r'/(p|reel)/([A-Za-z0-9_-]{1,100})/?',p.path)
  return 'https://www.instagram.com/'+match[1]+'/'+match[2]+'/' if match else None
 except (ValueError,TypeError):return None

def broad_social_queries(now):
 """Rotate newly discovered local accounts and markets, not just known handles."""
 from verifier import CITIES
 cities=rotate(sorted(CITIES),now,MAX_REGIONAL_SOCIAL_QUERIES)
 month=now.strftime('%B')
 next_month=(now.replace(day=28)+timedelta(days=4)).strftime('%B')
 terms=[
  '("vendor call" OR "looking for vendors" OR "vendor applications")',
  f'("{month} markets" OR "{next_month} markets" OR "market schedule")',
  '("pop-up market" OR "makers market" OR "craft fair")',
  '("upcoming markets" OR "where to find us" OR "holiday market")',
 ]
 slot=now.date().toordinal()*2+int(now.hour>=16)
 cycle=slot//6
 return [f'"{city.title()}" North Carolina {IG_SITE} {terms[(cycle+i)%len(terms)]}' for i,city in enumerate(cities)]

def social_queries(now):
 from community_discovery import WATCHLIST
 profiles=list(dict.fromkeys(handle for entry in WATCHLIST for handle in entry['instagram']))
 # Keep a bounded query budget as the reviewed network grows.
 if len(profiles)<=2*MAX_PROFILE_QUERIES:
  midpoint=(len(profiles)+1)//2
  selected=profiles[:midpoint] if now.hour<16 else profiles[midpoint:]
 else:selected=rotate(profiles,now,MAX_PROFILE_QUERIES)
 vendor_handles={handle for entry in WATCHLIST if entry['key']=='vendor-reposts' for handle in entry['instagram']}
 month=now.strftime('%B')
 next_month=(now.replace(day=28)+timedelta(days=4)).strftime('%B')
 def exact_query(handle):
  terms='"vendor call" OR "vendors wanted" OR "applications open" OR "market" OR "pop-up"'
  if handle in vendor_handles:
   terms=f'"market" OR "pop-up" OR "upcoming events" OR "where to find us" OR "market schedule" OR "{month} events" OR "{next_month} markets"'
  return f'{IG_SITE} "{handle}" ({terms})'
 return [exact_query(handle) for handle in selected]+broad_social_queries(now)

def fallback_queries(empty_queries,now):
 """Reserve independent fallback capacity for Instagram, including unknown accounts."""
 broad=[q for q in empty_queries if IG_SITE in q and not q.startswith(IG_SITE)]
 exact=[q for q in empty_queries if q.startswith(IG_SITE)]
 other=[q for q in empty_queries if IG_SITE not in q]
 selected=list(dict.fromkeys(rotate(broad,now,2)+rotate(exact,now,1)+rotate(other,now,3)))
 remaining=[q for q in empty_queries if q not in selected]
 return selected+rotate(remaining,now,MAX_FALLBACK_QUERIES-len(selected)) if len(selected)<MAX_FALLBACK_QUERIES else selected[:MAX_FALLBACK_QUERIES]

def rotate(items,now,limit):
 items=list(items)
 if not items:return []
 slot=now.date().toordinal()*2+int(now.hour>=16)
 start=(slot*(limit if limit<len(items) else 1))%len(items)
 return (items[start:]+items[:start])[:limit]

def queries(now):
 from verifier import CITIES
 slot=now.date().toordinal()*2+int(now.hour>=16)
 # Search each community separately. Combining six town names in a query
 # produced generic tourism pages rather than actual vendor applications.
 return [f'"{city.title()}" North Carolina {INTENTS[(slot+i)%len(INTENTS)]} ({now.year} OR {now.year+1})'
         for i,city in enumerate(sorted(CITIES))]

def relevant_result(url,title,description,query):
 from discovery import SOURCES
 from verifier import canonical_event,canonical_application
 text=title+' '+description
 p=urlparse(url)
 handle_match=re.match(r'^site:instagram\.com "([a-zA-Z0-9._]+)" ',query)
 if IG_SITE in query:
  if not instagram_post_url(url):return False
  if handle_match:
   from community_discovery import WATCHLIST
   handle=handle_match.group(1)
   known=any(handle in entry['instagram'] for entry in WATCHLIST)
   if not known or not re.search(r'(?<![\w.])'+re.escape(handle)+r'(?![\w.])',text,re.I):return False
   vendor_repost=any(entry['key']=='vendor-reposts' and handle in entry['instagram'] for entry in WATCHLIST)
   return bool(MARKET_TOPIC.search(text) or (vendor_repost and SCHEDULE_TOPIC.search(text)))
  # Unknown accounts qualify only as regional discovery hints, not trusted
  # publication identities. Accept market schedules without "apply" language.
  city_match=re.match(r'^"([^"]+)"',query)
  if not city_match:return False
  city=city_match.group(1)
  compact=re.sub(r'[^a-z]','',city.lower())
  geo_tag=bool(re.search(r'\b'+re.escape(compact)+r'nc\b',text,re.I))
  region=geo_tag or (re.search(r'\b'+re.escape(city)+r'\b',text,re.I) and re.search(r'\b(?:NC|North Carolina|Triangle)\b',text,re.I))
  return bool(region and re.search(r'\b(?:vendors?|makers?|markets?|festivals?|pop.up|craft fair|art walk|book fair)\b',text,re.I))
 # General search results retain the existing regional evidence requirement.
 topic=bool(re.search(r'\b(?:vendors?|artisan|craft|farmers?|market|markets|festival|pop.up|food.truck)\b',text,re.I))
 if not topic:return False
 if canonical_event(url) or canonical_application(url):return True
 if p.hostname in {urlparse(root).hostname for _,_,root in SOURCES}:return True
 city=query.split('"')[1]
 return bool(re.search(r'\b(?:vendors?|applications?|call for artists|sell with us)\b',text,re.I)
             and re.search(r'\b'+re.escape(city)+r'\b',text,re.I)
             and re.search(r'\b(?:NC|North Carolina|Triangle)\b',text,re.I))

def html_search(query,opener):
 """Independent fallback, read-only; reject interstitials and unsafe links."""
 from verifier import Document
 from discovery import is_safe_lead_url,MAX_FEED_BYTES
 endpoint='https://html.duckduckgo.com/html/?'+urlencode({'q':query})
 with opener.open(Request(endpoint,headers={'User-Agent':'BehindTheBoothDiscovery/2.0'}),timeout=8) as response:
  if urlparse(response.url).hostname!='html.duckduckgo.com':raise ValueError('Unexpected search host')
  raw=response.read(MAX_FEED_BYTES+1)
 if len(raw)>MAX_FEED_BYTES:raise ValueError('Oversized search page')
 doc=Document(raw.decode('utf-8','replace'))
 hits={};snippets={}
 if IG_SITE in query:
  for block in doc.root.walk():
   if 'result' not in block.attrs.get('class','').split():continue
   snippet=' '.join(n.text() for n in block.walk() if 'result__snippet' in n.attrs.get('class','').split())
   for n in block.walk():
    if 'result__a' in n.attrs.get('class','').split():snippets[id(n)]=snippet[:1000]
 for node in doc.root.walk():
  if node.tag!='a' or 'result__a' not in node.attrs.get('class','').split():continue
  url=urljoin(endpoint,node.attrs.get('href',''))
  parsed=urlparse(url)
  if parsed.hostname in {'duckduckgo.com','html.duckduckgo.com'} and parsed.path=='/l/':
   url=(parse_qs(parsed.query).get('uddg') or [''])[0]
  if not is_safe_lead_url(url):continue
  if IG_SITE in query:
   if not relevant_result(url,node.text(),snippets.get(id(node),''),query):continue
   url=instagram_post_url(url)
  elif instagram_post_url(url):
   if not relevant_result(url,node.text(),'',query):continue
   url=instagram_post_url(url)
  hits.setdefault(url,node.text()[:160])
  if len(hits)>=MAX_RESULTS_PER_QUERY:break
 return hits

def search_results(now,opener=None):
 from discovery import NoSearchRedirect,MAX_FEED_BYTES,is_safe_lead_url
 opener=opener or build_opener(NoSearchRedirect())
 hits={};failures=[];succeeded=0;empty_queries=[];social_rss_hits=0
 socials=social_queries(now)
 run_queries=queries(now)[:MAX_QUERIES]+socials
 for query in run_queries:
  relevant=0
  endpoint='https://www.bing.com/search?'+urlencode({'q':query,'format':'rss'})
  try:
   with opener.open(Request(endpoint,headers={'User-Agent':'BehindTheBoothDiscovery/2.0'}),timeout=8) as response:
    if urlparse(response.url).hostname not in {'www.bing.com','bing.com'}:raise ValueError('Unexpected feed host')
    raw=response.read(MAX_FEED_BYTES+1)
   if len(raw)>MAX_FEED_BYTES or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Invalid feed')
   root=ET.fromstring(raw)
   if root.tag!='rss':raise ValueError('Expected RSS feed')
   succeeded+=1
   for item in root.findall('.//item')[:MAX_RESULTS_PER_QUERY]:
    url=(item.findtext('link') or '').strip()
    title=item.findtext('title') or 'Regional event lead'
    if not relevant_result(url,title,item.findtext('description') or '',query):continue
    if is_safe_lead_url(url):
     hits.setdefault(instagram_post_url(url) or url,title[:160]);relevant+=1
  except (OSError,ValueError,ET.ParseError):failures.append(query)
  if not relevant:empty_queries.append(query)
  elif IG_SITE in query:social_rss_hits+=1
 fallback_attempts=0;fallback_success=0;fallback_failures=0;social_fallback_attempts=0;social_fallback_hits=0
 for query in fallback_queries(empty_queries,now):
  fallback_attempts+=1
  if IG_SITE in query:social_fallback_attempts+=1
  try:
   found=html_search(query,opener)
   if found:
    fallback_success+=1;hits.update(found)
    if IG_SITE in query:social_fallback_hits+=1
   else:fallback_failures+=1
  except (OSError,ValueError):fallback_failures+=1
 instagram_count=sum(bool(instagram_post_url(url)) for url in hits)
 return hits,{'instagram_post_count':instagram_count,'instagram_rss_queries_with_results':social_rss_hits,
              'instagram_fallback_queries_attempted':social_fallback_attempts,'instagram_fallback_queries_with_results':social_fallback_hits,
              'instagram_coverage_incomplete':not bool(instagram_count),
              'fallback_queries_attempted':fallback_attempts,'fallback_queries_with_results':fallback_success,
              'fallback_queries_inconclusive':fallback_failures,'queries_without_relevant_rss_results':len(empty_queries),
              'queries_attempted':len(run_queries),'public_instagram_queries':len(socials),'queries_succeeded':succeeded,
              'query_failures':failures,'result_urls':len(hits)}

def discover_regional(fetcher,now,sources,root_docs,opener=None):
 from verifier import valid_url,canonical_event,canonical_application
 from discovery import extract_links
 hits,stats=search_results(now,opener)
 leads={};events=set();unapproved=[];unlinked=[];inspected=0;instagram=[]
 for url,title in sorted(hits.items()):
  if instagram_post_url(url):
   instagram.append({'url':instagram_post_url(url),'title':title[:160],'reason':'Indexed public Instagram post: discovery only; confirm organizer and application separately.'})
   continue
  event=canonical_event(url)
  if event:events.add(event);continue
  app=canonical_application(url)
  if app:
   if inspected>=MAX_SEARCH_PAGES:continue
   try:
    doc,_=fetcher.get(app);inspected+=1
    for entry in doc.events():
     linked=canonical_event(entry.get('url',''))
     if linked:events.add(linked)
    es,_,_=extract_links(doc,app);events.update(es)
   except Exception:pass
   continue
  matching=[(name,city,root) for name,city,root in sources
            if urlparse(url).hostname==urlparse(root).hostname]
  if not matching:
   unapproved.append({'url':url,'title':title,'reason':'New source needs organizer approval; not fetched or published.'})
   continue
  if not valid_url(url):continue
  linked=[entry for entry in matching if entry[2] in root_docs and
          url in root_docs[entry[2]].root.links(entry[2]) and url!=entry[2]]
  if not linked:unlinked.append(url);continue
  name,city,root=linked[0]
  leads[url]={'target_url':url,'source_url':root,'title':title,
              'organizer':name,'city':city,
              'notes':'Regional search hint corroborated by a live official organizer link. Vendor availability still requires verification.'}
  if inspected>=MAX_SEARCH_PAGES:continue
  if getattr(fetcher,'requests',0)>=getattr(fetcher,'limit',100000)-100:continue
  try:
   doc,_=fetcher.get(url);inspected+=1
   es,_,_=extract_links(doc,url);events.update(es)
  except Exception:continue
 stats.update({'official_pages_inspected':inspected,'official_linked_leads':len(leads),
               'instagram_post_count':len(instagram),'instagram_post_hints':rotate(instagram,now,MAX_INSTAGRAM_HINTS),
               'unapproved_source_count':len(unapproved),'unapproved_sources':rotate(unapproved,now,12),
               'unlinked_official_results':rotate(unlinked,now,8)})
 return list(leads.values()),events,stats
