"""Find CCS calls by matching the official calendar to actual vendor form choices."""
from datetime import date
import re
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from category_rules import visible_text
from community_discovery import SOURCES, verify_research_lead
from community_recheck import CCS_KEY, ccs_choice, form_receipts
from google_forms import read_public_form
from verifier import Uncertain, enabled_nodes, source_error, valid_url

SOURCE = SOURCES[CCS_KEY]
CALENDAR = SOURCE['market_url']
APPLICATION = SOURCE['sources'][1]
DETAIL = re.compile(r'/events/(?!list/|month/|feed/)[a-z0-9-]+/')


def event_details(doc, today):
    nodes = list(enabled_nodes(doc.root))
    titles = [visible_text(node) for node in nodes if node.tag == 'h1'
              and 'tribe-events-single-event-title' in node.attrs.get('class', '').split()]
    if len(titles) != 1 or not titles[0]:
        raise Uncertain('No unique CCS event title on this page.')
    start_tags = [n for n in nodes if n.tag == 'abbr' and 'dtstart' in n.attrs.get('class', '').split()]
    end_tags = [n for n in nodes if n.tag == 'abbr' and 'dtend' in n.attrs.get('class', '').split()]
    starts = {n.attrs.get('title', '') for n in start_tags}
    ends = {n.attrs.get('title', '') for n in end_tags}
    if len(starts) == 1 and not ends and any(
            'tribe-events-start-date' in n.attrs.get('class', '').split() for n in start_tags):
        # The Events Calendar prints a date-only start for single-day shows.
        ends = starts.copy()
    if len(starts) != 1 or len(ends) != 1:
        raise Uncertain('No exact CCS event start and end dates on this page.')
    start, end = date.fromisoformat(starts.pop()), date.fromisoformat(ends.pop())
    if not today <= start <= end or (start - today).days > 183 or (end - start).days > 7:
        raise Uncertain('The CCS occurrence is outside the current discovery window.')
    text = visible_text(doc.root)
    if not all(term.lower() in text.lower() for term in SOURCE['venue_terms']):
        raise Uncertain('The CCS page does not confirm the reviewed Raleigh venue.')
    return {'title': titles[0], 'starts_on': start.isoformat(), 'ends_on': end.isoformat(),
            'venue': 'CCS Raleigh, 3801 Sumner Blvd, Raleigh, NC', 'application_url': APPLICATION,
            'application_method': 'form'}


def calendar_event_urls(fetcher):
    main, _ = fetcher.get(CALENDAR)
    urls = main.root.links(CALENDAR)
    for calendar in sorted({url for url in urls if url.startswith(CALENDAR + 'list/page/')
                            and valid_url(url)})[:2]:
        try:
            page, _ = fetcher.get(calendar)
        except (OSError, ValueError):
            continue
        urls.extend(page.root.links(calendar))
    return list(dict.fromkeys(url for url in urls if valid_url(url)
                              and urlparse(url).hostname == 'ccs-raleigh.com'
                              and DETAIL.fullmatch(urlparse(url).path)))[:24]


def live_ccs_calls(fetcher, now):
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    candidates, issues = [], []
    try:
        application, _ = fetcher.get(APPLICATION)
        rendered = fetcher.get_rendered_form(APPLICATION)
        if rendered:
            application = rendered[0]
        form = read_public_form(application)
        if form['closed'] or not form['complete']:
            raise Uncertain('The shared vendor form is not currently accepting applications.')
        event_urls = calendar_event_urls(fetcher)
    except (OSError, ValueError) as error:
        return [], [str(error) if isinstance(error, Uncertain) else source_error(error)]

    for url in event_urls:
        try:
            doc, _ = fetcher.get(url)
            proposal = event_details(doc, today)
            ccs_choice(application, proposal['title'], proposal['starts_on'], proposal['ends_on'])
            receipts = form_receipts(proposal, {**SOURCE, 'event_url': url}, doc, application, fetcher, now)
            # Event year and dates come from the linked calendar's machine-readable
            # date tags. The form independently confirms the month and day.
            receipts[0]['text'] = (
                f"{proposal['title']}, {proposal['starts_on']} through {proposal['ends_on']}, "
                f"{proposal['venue']}. Vendor form: {APPLICATION}. " + receipts[0]['text']
            )[:12000]
            result = verify_research_lead({'source_key': CCS_KEY, 'proposal': proposal, 'receipts': receipts}, now)
            if result['candidate']['availability'] == 'open':
                result['ccs_calendar_match'] = True
                candidates.append(result)
        except (OSError, ValueError) as error:
            issues.append({'url': url, 'reason': str(error) if isinstance(error, Uncertain) else source_error(error)})
    return candidates, issues[:16]
