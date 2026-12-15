"""Refresh existing community listings from live public application pages."""
from datetime import datetime
import json
import re
from urllib.parse import parse_qs, urljoin, urlparse
from zoneinfo import ZoneInfo

from category_rules import availability_text, visible_text
from community_discovery import CALL, CLOSED, SOURCES, date_attested, official_url, verify_research_lead
from community_intake import DAY, date_match, published_receipt
from google_forms import read_public_form
from lead_reconciliation import google_form_identity, resolve_shortcut
from verifier import (Document, LGL_FORM_PATH, Uncertain, canonical_application, canonical_event, clean,
                      enabled_nodes, norm, valid_url, validate_event, verify)

CCS_KEY = 'ccs-raleigh-sumner'
APP_LINK_TERMS = re.compile(r'vendor|apply|application|vending|wait\s*list', re.I)
SHAKORI_EXHIBITOR_ROLES = {
    'Advocacy Booth Application': r'non[- ]?profit (?:company|booth)',
    'Healing Arts Application': r'healing arts practitioners',
    'WellnessWay Application': r'wellness vendors?',
}


def ccs_choice(doc, title, starts, ends):
    """Match the exact selectable event and both dates in CCS's shared form."""
    wanted = [datetime.fromisoformat(day).date() for day in (starts, ends)]
    matches = []
    for node in enabled_nodes(doc.root):
        if node.attrs.get('role') not in {'checkbox', 'radio'}:
            continue
        text = node.attrs.get('data-answer-value', '')
        if norm(text.split(' - ', 1)[0]) != norm(title):
            continue
        days = [(int(month), int(day)) for month, day in re.findall(r'(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)', text)]
        if days and days[0] == (wanted[0].month, wanted[0].day) and days[-1] == (wanted[1].month, wanted[1].day):
            matches.append(text)
    if len(set(matches)) != 1:
        raise Uncertain('The current vendor choice and official event dates do not match.')
    return matches[0]


def linked_form(doc, source_url, app_url, fetcher):
    if source_url == app_url:
        return True
    links = [urljoin(source_url, n.attrs['href']) for n in enabled_nodes(doc.root)
             if n.tag == 'a' and n.attrs.get('href') and APP_LINK_TERMS.search(n.text() + n.attrs['href'])]
    if app_url in links:
        return True
    identity = google_form_identity(app_url)
    if not identity:
        return False
    if any(google_form_identity(url) == identity for url in links):
        return True
    for url in links:
        if urlparse(url).hostname == 'forms.gle' or url == 'https://tinyurl.com/GuestVendorFormRaleigh':
            if resolve_shortcut(url, fetcher) == identity:
                return True
    return False


def form_receipts(proposal, source, doc, application, fetcher, now):
    event_url, app_url = source['event_url'], proposal['application_url']
    identity = google_form_identity(app_url)
    if not identity and urlparse(app_url).hostname == 'forms.gle':
        identity = resolve_shortcut(app_url, fetcher)
    if not identity:
        raise Uncertain('This application has no supported public form verifier.')
    if not linked_form(doc, event_url, app_url, fetcher):
        raise Uncertain('The dated organizer page no longer links this exact vendor form.')
    read = read_public_form(application)
    if not read['closed'] and not read['complete']:
        raise Uncertain('A public submit control for the complete vendor form is unavailable.')

    event_text = visible_text(doc.root)
    form_text = visible_text(application.root)
    if source['key'] == CCS_KEY and not read['closed']:
        try:
            choice = ccs_choice(application, proposal['title'], proposal['starts_on'], proposal['ends_on'])
        except Uncertain:
            # Google Forms can render an initially disabled form. Verify the
            # same dates against the enabled choices after it loads.
            render = getattr(fetcher, 'get_rendered_form', None)
            rendered = render(app_url) if render else None
            if not rendered or not read_public_form(rendered[0])['complete']:
                raise
            choice = ccs_choice(rendered[0], proposal['title'], proposal['starts_on'], proposal['ends_on'])
        form_text = 'Raleigh Vendor Participation Form. What event would you like to sign up for? ' + choice + ' Submit'
        table_fee = re.search(r'\$([\d,]+(?:\.\d{2})?)\s*/\s*table\b', choice)
        if table_fee:
            proposal['booth_fee'] = float(table_fee[1].replace(',', ''))
            proposal['fee_notes'] = choice
        restriction = re.search(r'\(([^()]{2,100}\bonly)\)', choice, re.I)
        if restriction:
            proposal['eligibility'] = restriction[1] + '. Organizer selection is required.'
    elif not read['closed'] and not (
            norm(proposal['title']) in norm(form_text)
            and date_attested(proposal['starts_on'], form_text) and date_attested(proposal['ends_on'], form_text)):
        raise Uncertain('The form does not independently attest this event and both dates.')

    status = 'closed' if read['closed'] else 'accepting'
    if read['closed']:
        form_text += ' Vendor applications closed.'
    if not CALL.search(form_text):
        if not read['closed'] and not re.search(r'vend|makers|artists|authors', form_text, re.I):
            raise Uncertain('The current form is not vendor intake.')
        # Scope a current closed response to an independently linked vendor form.
        if read['closed']:
            form_text = proposal['title'] + '. Vendor application. ' + form_text
    if read['issues'] and source['key'] != CCS_KEY:
        # Long conditions can affect optional facts. Keep the old sourced
        # facts while renewing independently verified intake.
        proposal.pop('fee_notes', None)
    return [published_receipt(event_url, 'event', event_text + ' Links: ' + app_url, now),
            published_receipt(app_url, 'application', form_text, now, form_state=status)]


def eventeny_receipts(proposal, source, event_url, app_url, fetcher, now):
    doc, _ = fetcher.get(event_url)
    event, starts, ends, addr = validate_event(doc, now, expected_organizer=next(
        iter(doc.events()), {}).get('organizer', {}).get('name') or '')
    if norm(clean(event['organizer']['name'])) != norm(source['organizer']):
        raise Uncertain('The live Eventeny organizer does not match the reviewed identity.')
    if ((starts.date().isoformat(), ends.date().isoformat()) != (proposal['starts_on'], proposal['ends_on'])
            or addr.get('addressLocality', '').lower() != source['city'].lower()):
        raise Uncertain('The live Eventeny event does not match the saved Triangle occurrence.')
    expected = {'market_id': 'reviewed-venue', 'market_slug': source['slug'], 'market_organizer': event['organizer']['name'],
                'market_city': source['city'], 'market_state': 'NC', 'starts_on': proposal['starts_on'], 'ends_on': proposal['ends_on']}
    result = verify(event_url, app_url, fetcher, now, expected_item=expected)
    if result['decision'] not in ('closed', 'publish'):
        raise Uncertain(result.get('reason') or 'The Eventeny form is inconclusive.')
    got = result['candidate']
    form, _ = fetcher.get(app_url)
    dates = {(str(x.get('startDate', ''))[:10], str(x.get('endDate', ''))[:10]) for x in form.events()}
    if dates != {(proposal['starts_on'], proposal['ends_on'])}:
        raise Uncertain('The current application is for a different occurrence.')
    intake = next((node for node in doc.root.walk() if 'app-card' in node.attrs.get('class','').split()
                   and app_url in {canonical_application(link) for link in node.links(event_url)}), None)
    if not intake:
        raise Uncertain('The organizer event no longer links the dated vendor application.')
    # Use the event metadata and its exact scoped card. Other event cards may
    # advertise different audiences, prices or closures.
    card = availability_text(intake)
    title = clean(event['name'])
    if norm(proposal['title']) not in norm(title + ' ' + card):
        raise Uncertain('The vendor route name and organizer listing no longer match.')
    venue = ' '.join(str(s) for s in [event['location'].get('name',''), addr.get('streetAddress',''),
                                      addr.get('addressLocality',''), addr.get('addressRegion','')] if s)
    text = f"{title}. {proposal['starts_on']} to {proposal['ends_on']}. {venue}. {card} Links: {app_url}"
    app_text = availability_text(form)
    if source['key'] == 'shakori-hills-pittsboro' and any(
            norm(proposal['title']).endswith(norm(name)) and re.search(r'\b' + audience + r'\b', card, re.I)
            for name, audience in SHAKORI_EXHIBITOR_ROLES.items()):
        # The dated card names the specific practitioner or nonprofit booth.
        app_text = 'Vendor application: ' + proposal['title'] + '. ' + app_text
    if got.get('deadline'):
        proposal['deadline_date'] = got['deadline'][:10]
        app_text = 'Application cutoff date: ' + proposal['deadline_date'] + '. ' + app_text
    status = got['availability']
    # Preserve exact terms for the individual organizer form. Do not import
    # attendee prices or category claims from other applications on the event.
    if status == 'closed':
        app_text = f"{proposal['title']} vendor applications closed. " + app_text
    if status == 'waitlist':
        proposal['availability'] = 'waitlist'
    return [published_receipt(event_url, 'event', text, now),
            published_receipt(app_url, 'application', app_text, now,
                              form_state='closed' if status == 'closed' else 'accepting')]


def zapp_receipts(proposal, source, url, doc, now):
    # The public prospectus arrives as JSON string values in ZAPP's HTML.
    # Read only the published description fields, without executing the page.
    info = {}
    for script in (n for n in doc.root.walk() if n.tag == 'script'):
        for key, raw in re.findall(r'_phpVueData\.(eventShortDesc|eventGeneralInfo)\s*=\s*("(?:[^"\\]|\\.)*");', script.text()):
            info[key] = visible_text(Document(json.loads(raw)).root)
    headings = [n.text() for n in doc.root.walk() if n.tag in {'h1','h2','h3'}]
    headings.extend(n.attrs.get('content','').removeprefix('ZAPP Event Information - ') for n in doc.root.walk()
                    if n.tag=='meta' and n.attrs.get('property')=='og:title')
    title = proposal['title']
    if not any(norm(title) == norm(text) for text in headings):
        raise Uncertain('The public ZAPP show title changed.')
    desc, general = info.get('eventShortDesc',''), info.get('eventGeneralInfo','')
    if not all(term.lower() in (desc+' '+general).lower() for term in source['venue_terms']):
        raise Uncertain('The current ZAPP prospectus does not identify the reviewed location.')
    days = [datetime.fromisoformat(proposal[name]).date() for name in ('starts_on','ends_on')]
    hours = re.search(r'Festival Hours:(.*?)Artist Load-Out:', general, re.I)
    span = hours[1] if hours else desc
    if not all(date_attested(day.isoformat(), span) or (
            str(day.year) in title and re.search(rf'\b{day:%B} {day.day}\b', span, re.I)) for day in days):
        raise Uncertain('The ZAPP prospectus does not confirm the same public festival days.')
    show_id = parse_qs(urlparse(url).query).get('ID', [''])[0]
    apply_label = next((n.text() for n in enabled_nodes(doc.root) if n.tag in {'a','b-button'}
        and n.text().lower() == 'apply to this show' and n.attrs.get('href') == 'login.php?applyingTo='+show_id), None)
    if not apply_label:
        if not re.search(r'deadline has passed|applications? (?:are )?closed', visible_text(doc.root), re.I):
            raise Uncertain('The exact public ZAPP application is no longer enabled.')
        apply_label = 'Artist application closed. ' + visible_text(doc.root)[:1000]
    event = f'{title}. {days[0].isoformat()} to {days[-1].isoformat()}. {desc} {span}'
    return [published_receipt(url,'event',event,now),
            published_receipt(url,'application',title+'. '+apply_label,now,
                              form_state='accepting' if apply_label == 'Apply to this Show' else 'closed')]



def athena_receipts(proposal, event_url, app_url, fetcher, now):
    event, _ = fetcher.get(event_url)
    page, _ = fetcher.get(app_url)
    if app_url not in event.root.links(event_url):
        raise Uncertain('The current conference page does not link its vendor application.')
    page_text = visible_text(page.root)
    page_dates = page_text + ' ' + ' '.join(n.attrs.get('alt', '') for n in enabled_nodes(page.root) if n.tag == 'img')
    if (norm(proposal['title']) not in norm(page_text)
            or not all(date_attested(proposal[day], page_dates) for day in ('starts_on', 'ends_on'))):
        raise Uncertain('The organizer form page does not confirm the current conference date.')

    links = {url for url in page.root.links(app_url) if urlparse(url).hostname == 'secure.lglforms.com' and valid_url(url)}
    if len(links) != 1:
        raise Uncertain('The reviewed application page must link one public vendor form.')
    form_url = links.pop()
    doc, _ = fetcher.get(form_url)
    form_id = LGL_FORM_PATH.fullmatch(urlparse(form_url).path)[1]
    form = next((n for n in enabled_nodes(doc.root)
                 if n.tag == 'form' and n.attrs.get('action') == '/form_engine/' + form_id), None)
    if form is None or not any(
            n.tag in ('input', 'button') and n.attrs.get('type') == 'submit' for n in enabled_nodes(form)):
        raise Uncertain('The hosted vendor form does not have an enabled submission control.')
    if not re.search(r'\bvendor (?:information|booth|table)\b', visible_text(form), re.I):
        raise Uncertain('The linked form is for a different audience.')
    cutoff = re.search(r'\bapply by\s+' + DAY, page_text, re.I)
    if not cutoff:
        raise Uncertain('The organizer no longer publishes an exact vendor cutoff date.')
    proposal['deadline_date'] = date_match(cutoff).isoformat()
    fee = re.search(r'\$([0-9]+(?:\.[0-9]{1,2})?)\s+vendor booth fee', page_text, re.I)
    if fee:
        proposal['booth_fee'] = float(fee[1])
    return [
        published_receipt(event_url, 'event', visible_text(event.root), now),
        published_receipt(app_url, 'application', page_dates + ' Linked vendor form: ' + form_url, now,
                          form_state='accepting'),
    ]


def cary_quilting_receipts(proposal, url, fetcher, now):
    doc, _ = fetcher.get(url)
    text = visible_text(doc.root)
    current = re.search(r'\bour next handmade market is\s+' + DAY, text, re.I)
    if not current or date_match(current).isoformat() != proposal['starts_on'] or proposal['starts_on'] != proposal['ends_on']:
        raise Uncertain('The current Handmade Market notice has a different event date.')
    event = published_receipt(url, 'event', text, now)
    opening = re.search(r'\bvendor applications? (?:will )?open on\s+' + DAY, text, re.I)
    if opening:
        opens = date_match(opening)
        if opens > now.astimezone(ZoneInfo('America/New_York')).date():
            proposal['opens_on'] = opens.isoformat()
            notice = proposal['title'] + '. Vendor application notice: ' + opening[0]
            return [event, published_receipt(url, 'opening', notice, now)]

    linked = {urljoin(url, n.attrs['href']) for n in enabled_nodes(doc.root)
              if n.tag == 'a' and n.attrs.get('href') and APP_LINK_TERMS.search(n.text())}
    forms = {target for target in linked if valid_url(target)
             and (google_form_identity(target) or urlparse(target).hostname == 'forms.gle')}
    if len(forms) != 1:
        raise Uncertain('The current Handmade Market notice does not identify a single linked application.')
    target = forms.pop()
    form, _ = fetcher.get(target)
    body = visible_text(form.root)
    facts = read_public_form(form)
    if (not re.search(r'\bhandmade market\b', body, re.I) or not date_attested(proposal['starts_on'], body)
            or (not facts['closed'] and not facts['complete'])):
        raise Uncertain('The linked form does not confirm current intake for this exact Handmade Market.')
    intake = proposal['title'] + '. Vendor application. ' + body
    if facts['closed']:
        intake += ' Vendor applications closed.'
    return [event, published_receipt(target, 'application', intake, now,
                                    form_state='closed' if facts['closed'] else 'accepting')]


def recheck_community_call(lead, fetcher, now):
    source = SOURCES.get(lead.get('source_key'))
    previous = lead.get('proposal') or {}
    source_url = lead.get('source_url', '')
    if (not source or not source['publish'] or not official_url(source_url, source)
            or previous.get('application_method', 'form') != 'form'):
        raise Uncertain('This source requires a current organizer-specific primary receipt.')
    proposal = {field: previous[field] for field in ('title','venue','starts_on','ends_on','application_url')}
    proposal['application_method'] = 'form'
    app_url = proposal['application_url']
    if source['key'] == 'athena-sas-cary' and (source_url, app_url) == tuple(source['sources']):
        receipts = athena_receipts(proposal, source_url, app_url, fetcher, now)
    elif source['key'] == 'cary-quilting-handmade-market' and source_url == app_url == source['market_url']:
        receipts = cary_quilting_receipts(proposal, source_url, fetcher, now)
    elif canonical_event(source_url) and canonical_application(app_url):
        receipts = eventeny_receipts(proposal, source, source_url, canonical_application(app_url), fetcher, now)
    elif app_url == source_url and urlparse(app_url).hostname == 'www.zapplication.org':
        doc, _ = fetcher.get(app_url)
        receipts = zapp_receipts(proposal, source, app_url, doc, now)
    else:
        doc, _ = fetcher.get(source_url)
        app, _ = fetcher.get(app_url)
        receipts = form_receipts(proposal, {**source, 'event_url':source_url}, doc, app, fetcher, now)
    candidate = verify_research_lead({'source_key':source['key'], 'proposal':proposal, 'receipts':receipts}, now)
    if lead.get('opportunity_id'):
        candidate['expected_opportunity_id'] = lead['opportunity_id']
    return candidate
