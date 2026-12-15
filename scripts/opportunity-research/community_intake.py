"""Live applications hosted on a reviewed Triangle organizer's own website."""
from datetime import date, datetime
import re

from category_rules import visible_text
from community_discovery import CLOSED, MONTHS, SOURCES, date_attested, verify_research_lead
from verifier import Uncertain, clean, enabled_nodes, source_error

MONTH = '(?:' + '|'.join(MONTHS) + ')'
DAY = rf'({MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?[,]? (20\d{{2}})'
MONEY = r'\$([0-9]+(?:\.[0-9]{1,2})?)'

PIMENTO = 'https://downtowncarypark.com/pimento-cheese-festival-vendor-application'
SPRING_HAVEN = 'https://www.renfest.farm/blank'
VENUE_PAGES = {
    'pimento-cheese-festival-cary': (PIMENTO, 'Pimento Cheese Festival'),
    'spring-haven-renaissance-chapel-hill': (SPRING_HAVEN, 'Spring Haven Renaissance Festival'),
}


def published_receipt(url, role, text, now, **fields):
    return {'url': url, 'role': role, 'text': clean(text)[:12000], 'access': 'public_read',
            'checked_at': now.isoformat(), **fields}


def form_control(doc, text):
    if CLOSED.search(text) or re.search(r'\b(?:no longer accepting responses|applications? (?:are |is )?unavailable)\b', text, re.I):
        return 'closed'
    for form in enabled_nodes(doc.root):
        if form.tag != 'form':
            continue
        form_text = visible_text(form)
        name = form.attrs.get('aria-label', '') + ' ' + form_text[:240]
        if not re.search(r'vendor app|festival application form', name, re.I):
            continue
        for control in enabled_nodes(form):
            label = clean(control.text() or control.attrs.get('value', ''))
            if control.tag in {'button', 'input'} and label.lower() == 'submit' and (
                    control.attrs.get('type', '').lower() == 'submit' or control.attrs.get('data-hook') == 'submit-button'):
                return 'accepting'
    raise Uncertain('The organizer vendor form has no enabled submission control.')


def require_match(pattern, text, problem):
    found = re.search(pattern, text, re.I)
    if not found:
        raise Uncertain(problem)
    return found


def date_match(match):
    return date(int(match[3]), MONTHS.index(match[1].title()) + 1, int(match[2]))


def pimento_facts(text):
    title = VENUE_PAGES['pimento-cheese-festival-cary'][1]
    event = require_match(r'hosting the [^.!]{0,80}Pimento Cheese Festival on (?:\w+, )?' + DAY,
                          text, 'The food vendor form no longer gives the exact festival date.')
    cutoff = require_match(r'applications are due by (\d{1,2}:\d{2}\s*[ap]\.m\.) on (?:\w+, )?' + DAY,
                           text, 'The festival food vendor cutoff could not be verified.')
    fee = re.search(r'The fee is ' + MONEY + r' for the event\b', text, re.I)
    day = date_match(event)
    timestamp = datetime.strptime(
        cutoff[1].replace('.', '').upper().replace(' ', ''), '%I:%M%p'
    ).time()
    return {
        'title': title,
        'venue': 'Downtown Cary Park, 327 S Academy St',
        'starts_on': day.isoformat(), 'ends_on': day.isoformat(),
        'deadline_date': date(int(cutoff[4]), MONTHS.index(cutoff[2].title()) + 1, int(cutoff[3])).isoformat(),
        'deadline_local_time': timestamp.isoformat(timespec='minutes'),
        'booth_fee': float(fee[1]) if fee else None,
        'eligibility': 'Food trucks, carts and beer or wine vendors. Savory food vendors must submit a menu with three pimento cheese items. Dessert and beverage applicants should review their separate menu guidance.',
        'fee_notes': (f'${fee[1]} per event, invoiced after acceptance. ' if fee else '') +
            f'Applications close at {cutoff[1]} Eastern on the stated deadline.',
    }


def spring_haven_facts(text):
    dates = require_match(
        rf'happening ({MONTH}) (\d{{1,2}})(?:st|nd|rd|th)? (?:and|[–-])\s*(\d{{1,2}})(?:st|nd|rd|th)?[,]? (20\d{{2}})',
        text, 'The organizer vendor form no longer confirms the two exact festival days.')
    start, end = (date(int(dates[4]), MONTHS.index(dates[1].title()) + 1, int(day)) for day in dates.groups()[1:3])
    fee = re.search(r'non-refundable ' + MONEY + r' application fee\b', text, re.I)
    pairs = re.findall(MONEY + r"\s*\((\d+'\s*x\s*\d+')\)", text)
    options = []
    if re.search(r'\bvendor booth fee\b', text, re.I):
        options = [{'kind': 'booth', 'label': f'{size} booth', 'amount': float(amount), 'unit': 'event',
                    'conditions': 'Non-refundable after acceptance.', 'applicable': True, 'source_url': SPRING_HAVEN}
                   for amount, size in dict.fromkeys(pairs)]
    return {'title': VENUE_PAGES['spring-haven-renaissance-chapel-hill'][1],
            'venue': 'Spring Haven Farm, 5306 Homer Ruffin Road',
            'starts_on': start.isoformat(), 'ends_on': end.isoformat(),
            'application_fee': float(fee[1]) if fee else None, 'pricing_options': options,
            'eligibility': 'The organizer requires products that fit the Renaissance festival and lists product exclusions on its form.'}


def live_venue_calls(fetcher, now):
    """Derive each edition from its current primary application without a dated seed."""
    results, problems = [], []
    for key, (url, title) in VENUE_PAGES.items():
        try:
            doc, _ = fetcher.get(url)
            text = visible_text(doc.root)
            if title.replace(' Renaissance', ' Farm Renaissance').lower() not in text.lower() and title.lower() not in text.lower():
                raise Uncertain('The reviewed festival name has changed.')
            status = form_control(doc, text)
            if key == 'pimento-cheese-festival-cary':
                facts = pimento_facts(text)
                year = facts['starts_on'][:4]
                event_url = f'https://downtowncarypark.com/things-to-do/calendar/w_{year}-pimento-cheese-festival'
                event_doc, _ = fetcher.get(event_url)
                venue_text = visible_text(event_doc.root)
                if url not in event_doc.root.links(event_url) or not date_attested(facts['starts_on'], venue_text):
                    raise Uncertain('The public park calendar does not link this dated vendor application.')
            else:
                facts = spring_haven_facts(text)
                home, _ = fetcher.get('https://www.renfest.farm/')
                venue_text = ' '.join(n.attrs.get('content', '') for n in home.root.walk()
                                      if n.tag == 'meta' and n.attrs.get('property') == 'og:title')
                if url not in home.root.links('https://www.renfest.farm/'):
                    raise Uncertain('The festival site no longer links this dated vendor application.')
            if not all(term.lower() in venue_text.lower() for term in SOURCES[key]['venue_terms']):
                raise Uncertain('The official event site no longer confirms its reviewed venue.')
            clock = facts.pop('deadline_local_time', None)
            if clock:
                # Keep the exact published time with its sourced Eastern date.
                facts['deadline_time_et'] = clock
            proposal = {**facts, 'application_url': url, 'application_method': 'form'}
            # The organizer-hosted form is also the dated event notice. Normalize
            # its explicit date range and record the name as it appears on page.
            evidence = text + f" Event: {title}. Event dates: {facts['starts_on']} to {facts['ends_on']}. Venue evidence: {venue_text}"
            if facts.get('deadline_date'):
                evidence += ' Application cutoff date: ' + facts['deadline_date'] + '.'
            lead = {'source_key': key, 'proposal': proposal, 'receipts': [
                published_receipt(url, 'event', evidence, now),
                published_receipt(url, 'application', evidence, now, form_state=status)]}
            results.append(verify_research_lead(lead, now))
        except (OSError, ValueError) as error:
            problems.append({'source': key, 'reason': str(error)[:160] if isinstance(error, Uncertain) else source_error(error)})
    return results, problems
