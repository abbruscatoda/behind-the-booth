"""Refresh published intake from organizer application hubs with exact event binding."""
from datetime import date
from hashlib import sha256
import json
import re
from urllib.error import HTTPError
from urllib.parse import urljoin

from category_rules import visible_text
from community_discovery import CLOSED, MONTHS
from community_intake import DAY, date_match
from google_forms import read_public_form
from lead_reconciliation import google_form_identity
from verifier import Uncertain, enabled_nodes, norm, source_error, valid_url

BREWGALOO = 'https://shoplocalraleigh.org/brewgaloo/'
KEPT = 'https://thepatchworkmarket.com/applytobeavendor/'
HUMMINGBIRD = 'https://hummingbirdmarketnc.com/vend'
HUMMINGBIRD_CALENDAR = 'https://hummingbirdmarketnc.com/markets'
LINKTREE = 'https://linktr.ee/hummingbirdmarketnc'
POLICY = 'official-application-hub-status-v1'


def public_links(doc, base, label):
    return {urljoin(base, node.attrs['href']) for node in enabled_nodes(doc.root)
            if node.tag == 'a' and node.attrs.get('href') and label.search(node.text())}


def vendor_form_link(url):
    return valid_url(url) and (google_form_identity(url) or url.startswith('https://forms.gle/'))


def mentions_day(text, day):
    month = MONTHS[day.month - 1]
    return re.search(rf'\b(?:{month}|{month[:3]})\.?\s+{day.day}(?:st|nd|rd|th)?\b', text, re.I)


def brewgaloo(item, source, application, now):
    starts, ends = (date.fromisoformat(item[key]) for key in ('starts_on', 'ends_on'))
    text = visible_text(source.root)
    month = MONTHS[starts.month - 1]
    exact = rf'\b{month}\s+{starts.day}\s*(?:\+|&|and|[-–])\s*{ends.day}\b'
    if (starts.year != ends.year or starts.month != ends.month
            or not re.search(rf'Brewgaloo\s+{starts.year}\b', text, re.I)
            or not re.search(exact, text, re.I) or 'downtown raleigh' not in text.lower()):
        raise Uncertain('The current festival year, dates and Raleigh venue must match.')
    destination = item['application_url']
    if destination not in source.root.links(BREWGALOO):
        raise Uncertain('The festival page no longer links its reviewed vendor hub.')
    intake = visible_text(application.root)
    if not re.search(r'\bapplications are open year[- ]round\b', intake, re.I):
        raise Uncertain('The organizer hub has no current year-round intake statement.')
    links = public_links(application, destination, re.compile(r'^vendors?$', re.I))
    if not any(vendor_form_link(url) for url in links):
        raise Uncertain('The organizer hub no longer links a vendor application.')
    return 'open', f'Brewgaloo {starts.year} confirms the exact Raleigh dates and links its year-round vendor application hub.'


def kept(item, source, application, now):
    day = date.fromisoformat(item['starts_on'])
    cutoff = date.fromisoformat(item['deadline_date'])
    edition = item['title'].partition(' — ')[2]
    text = visible_text(source.root)
    next_edition = rf'\bnext deadline:\s*{re.escape(edition)}[,]?\s*'
    following = re.search(next_edition + r'([A-Za-z]+\.?\s+\d{1,2})\b', text, re.I)
    if (not edition or not following or not mentions_day(following[1], cutoff)
            or not re.search(r'\bKEPT ' + str(day.year) + r' markets and deadlines\b', text, re.I)
            or not re.search(r'\bApplications:\s*Open now\b', text, re.I)):
        raise Uncertain('The organizer has yet to identify this edition as accepting applications.')
    matched = []
    for row in enabled_nodes(source.root):
        if row.tag != 'tr':
            continue
        cells = [visible_text(cell) for cell in row.walk() if cell.tag == 'td']
        if len(cells) >= 3 and norm(re.sub(r'\s*\(next\)\s*$', '', cells[0], flags=re.I)) == norm(edition):
            if mentions_day(cells[1], day) and mentions_day(cells[2], cutoff):
                matched.append(row)
    if len(matched) != 1:
        raise Uncertain('The current KEPT calendar does not confirm the exact event and cutoff.')
    linked = public_links(application, item['application_url'], re.compile(r'apply to vend', re.I))
    if not any(vendor_form_link(url) for url in linked):
        raise Uncertain('The KEPT application page has no reviewed vendor form link.')
    return 'open', f'KEPT names {edition} as the current intake and lists the exact event and application deadline.'


def temporarily_unavailable(fetcher, url):
    try:
        return fetcher.get(url)
    except HTTPError as error:
        if error.code not in (401, 403, 429, 500, 502, 503, 504):
            raise
    except (ConnectionError, TimeoutError):
        pass
    return None, None


def hummingbird(item, fetcher):
    day = date.fromisoformat(item['starts_on'])
    title, venue = {
        'hummingbird-bird-market': ('Bird Market', 'Sneaky Penguin Brewing'),
        'hummingbird-turtlefest': ('TurtleFest', 'Durham Central Park'),
    }[item['market_slug']]
    source, source_hash = temporarily_unavailable(fetcher, HUMMINGBIRD)
    if source is not None:
        text = visible_text(source.root)
        if not re.search(rf'\bVendor applications for [A-Za-z]+ {day.year} are OPEN\b', text, re.I):
            raise Uncertain('The organizer has no current open intake statement for this season.')
        if LINKTREE not in source.root.links(HUMMINGBIRD):
            raise Uncertain('The official vendor page no longer links its public application hub.')

    hub, hub_hash = temporarily_unavailable(fetcher, LINKTREE)
    if hub is not None:
        links = public_links(hub, LINKTREE, re.compile(r'vendor application', re.I))
        form_id = google_form_identity(item['application_url'])
        if not form_id or not any(google_form_identity(url) == form_id for url in links):
            raise Uncertain('The organizer link hub no longer lists this vendor form.')

    application, application_hash = temporarily_unavailable(fetcher, item['application_url'])
    if application is not None:
        intake = visible_text(application.root)
        facts = read_public_form(application)
        if facts['closed'] and hub is not None:
            return 'closed', f'The current organizer-linked {title} vendor form explicitly says intake is closed.', hub_hash, application_hash
        if (norm(title) not in norm(intake[:450]) or norm(venue) not in norm(intake[:1100])
                or str(day.year) not in intake[:1100] or not mentions_day(intake[:1100], day)
                or facts['closed'] or CLOSED.search(intake)):
            raise Uncertain('The linked form no longer confirms open intake for the matching market date and venue.')
        cutoff = re.search(r'\bapplication closes:\s*' + DAY, intake, re.I)
        if not cutoff or date_match(cutoff).isoformat() != item['deadline_date']:
            raise Uncertain('The current form cutoff could not be matched to the published listing.')

    if hub is not None and application is not None:
        evidence = f'The organizer application hub links the {title} vendor form with its exact venue, date and cutoff.'
        return 'open', evidence, source_hash or hub_hash, application_hash

    if source is None or (hub is None and application is None):
        raise Uncertain('The organizer could not corroborate intake through two current public sources.')
    calendar, calendar_hash = fetcher.get(HUMMINGBIRD_CALENDAR)
    upcoming = re.split(r'\bpast events\b', visible_text(calendar.root), maxsplit=1, flags=re.I)[0]
    occurrence = rf'{day:%m/%d/%Y}\s+[^.!?]{{0,100}}{re.escape(venue)}\b'
    if not re.search(occurrence, upcoming, re.I):
        raise Uncertain('The organizer calendar does not confirm the same dated venue.')
    if application is None:
        evidence = f'Hummingbird declares applications open, and its calendar and linked vendor application identify the dated {title} market.'
    else:
        evidence = f'Hummingbird declares applications open, and its calendar and vendor form confirm the exact {title} date and venue.'
    combined_hash = sha256((source_hash + calendar_hash).encode()).hexdigest()
    return 'open', evidence, combined_hash, application_hash or hub_hash


def verify_hub(item, fetcher, now):
    if item['source_url'] == HUMMINGBIRD:
        status, explanation, source_hash, application_hash = hummingbird(item, fetcher)
    else:
        source, source_hash = fetcher.get(item['source_url'])
        application, application_hash = fetcher.get(item['application_url'])
        if item['source_url'] == BREWGALOO:
            status, explanation = brewgaloo(item, source, application, now)
        elif item['source_url'] == KEPT:
            status, explanation = kept(item, source, application, now)
        else:
            raise Uncertain('No reviewed application hub verifier for this source.')
        if CLOSED.search(visible_text(application.root)):
            raise Uncertain('The application page contains conflicting closure wording.')
    return {
        'policy': POLICY, 'id': item['id'], 'expected_updated_at': item['updated_at'],
        'checked_at': now.isoformat(), 'source_url': item['source_url'], 'application_url': item['application_url'],
        'starts_on': item['starts_on'], 'ends_on': item['ends_on'], 'availability': status,
        'source_hash': source_hash, 'application_hash': application_hash, 'evidence': explanation,
    }


def refresh_hubs(db, fetcher, now):
    context = db.rpc('btb_research_official_hub_intake')
    checked = 0
    for item in context.get('items', []):
        try:
            receipt = verify_hub(item, fetcher, now)
        except (OSError, ValueError) as error:
            reason = str(error) if isinstance(error, Uncertain) else source_error(error)
            print(json.dumps({'title': item['title'], 'hub_intake': 'unconfirmed', 'reason': reason}))
            continue
        try:
            outcome = db.rpc('btb_research_official_hub_intake', {'p_result': receipt})
        except RuntimeError as error:
            if getattr(error, 'code', '') not in ('22023', '23505', '23514'):
                raise
            outcome = {'action': 'evidence_rejected', 'reason': str(error)}
        print(json.dumps({'title': item['title'], 'hub_intake': outcome['action'],
                          'availability': receipt['availability'], 'reason': outcome.get('reason')}))
        checked += outcome['action'] == 'publish'
    return checked
