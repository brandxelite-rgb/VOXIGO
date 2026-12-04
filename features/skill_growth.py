"""Deterministic, local-only growth planning skills. No network or outbound actions."""
import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

SKILLS = {
    'sales_playbook': {
        'title': 'Sales Playbook', 'description': 'Qualify supplied sales notes and draft a next-step playbook.',
    },
    'marketing_campaign': {
        'title': 'Digital Marketing Campaign', 'description': 'Create a consent-aware campaign plan, draft copy and measurement checklist.',
    },
    'seo_audit': {
        'title': 'Advanced SEO Audit', 'description': 'Inspect supplied HTML or text for metadata, headings, links, images, and JSON-LD.',
    },
}
MAX_INPUT = 180_000
SPACE = re.compile(r'\s+')
TOKENS = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*", re.UNICODE)


def _field(payload, key, limit, required=False):
    value = payload.get(key, '')
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f'{key} must be non-empty text up to {limit} characters' if required else f'{key} must be text up to {limit} characters')
    return value.strip()


def _short(text, size=160):
    return SPACE.sub(' ', text).strip()[:size]


def _signals(text, patterns):
    return [name for name, pattern in patterns.items() if re.search(pattern, text, re.I)]


def _sales(text, context, goal, audience):
    patterns = {
        'budget mentioned': r'\b(?:budget|pricing|price|afford|cost)\b|[$€£₹]\s*\d|\b\d+[,.\d]*\s*(?:USD|AED|INR|EUR)\b',
        'timing mentioned': r'\b(?:deadline|timeline|launch|next week|this month|urgent)\b',
        'decision process mentioned': r'\b(?:owner|decision.maker|founder|approv\w+|procurement|stakeholder)\b',
        'business need mentioned': r'\b(?:need|problem|goal|struggl\w+|looking for|require\w+|improv\w+)\b',
        'objection mentioned': r'\b(?:not ready|too expensive|concern\w*|objection|cancell?\w*|hesita\w+)\b',
        'proposal mentioned': r'\b(?:proposal|quote|quotation|demo|estimate)\b',
    }
    signals = _signals(text, patterns)
    questions = [
        ('business need mentioned', 'What problem should we solve, and how will you judge whether it worked?'),
        ('budget mentioned', 'What budget range has been approved for this project?'),
        ('timing mentioned', 'What’s the target date, and is it fixed or flexible?'),
        ('decision process mentioned', 'Who will review the proposal and approve the purchase?'),
    ]
    qualification = [{'area': k.removesuffix(' mentioned'), 'state': 'verify' if k in signals else 'ask',
                      'question': q} for k, q in questions]
    target = _short(goal) or 'confirm the scope and agree on a next step'
    return {
        'title': SKILLS['sales_playbook']['title'],
        'stage_suggestion': 'proposal follow-up' if 'proposal mentioned' in signals else 'discovery',
        'signals': signals,
        'qualification': qualification,
        'audience': _short(audience) or 'the lead’s decision team',
        'objective': target, 'context_summary': _short(context, 220),
        'pipeline': [
            {'step': 'Qualify', 'exit_criteria': 'Need, decision process, budget, and timing confirmed with the lead.'},
            {'step': 'Draft', 'exit_criteria': 'Scope, exclusions, price, and timing documented without unverified promises.'},
            {'step': 'Review', 'exit_criteria': 'Owner approves exact draft and verifies the recipient and contact basis.'},
            {'step': 'Follow up', 'exit_criteria': 'Agreed contact date logged; opt-outs and declines respected.'},
        ],
        'draft': {
            'approval_required': True, 'subject': 'Checking the scope and next step',
            'body': 'Hi [Name], thanks for sharing what you’re working on. '
                    'Before I suggest a plan, could we confirm your priority, target date, and who needs to review it? '
                    'If useful, we can agree on a short call and I’ll send a recap for your review.',
        },
        'limitations': ['Keyword matches are leads for discovery, not confirmation of budget, intent, or authority.',
                        'No customer contact, quotes, bookings, or CRM writes occurred.'],
    }


def _marketing(text, context, goal, audience):
    target = _short(goal) or 'generate qualified inquiries'
    audience = _short(audience) or 'people with a demonstrated need for the offer'
    notes = _short(text, 200)
    channels = [
        {'channel': 'Landing page', 'role': 'Explain the offer and show a clear next step.',
         'draft': 'Headline: [Specific outcome for this audience]. Add [verified proof], describe what is included, then use one CTA.'},
        {'channel': 'Organic social', 'role': 'Test which explanation earns qualified interest.',
         'draft': 'Start with a common problem, show a useful checklist or example, and invite readers to learn more.'},
        {'channel': 'Opt-in email', 'role': 'Follow up with people who asked to hear from you.',
         'draft': 'Subject: One practical next step for [topic]. Share the resource promised at signup and one clear CTA.'},
        {'channel': 'Paid media (optional, approval required)', 'role': 'Test validated copy with a capped budget.',
         'draft': 'Use only verified claims and approved assets. Review the audience, budget, tracking, and creative before buying placement.'},
    ]
    return {
        'title': SKILLS['marketing_campaign']['title'], 'objective': target, 'audience': audience,
        'brief_excerpt': notes, 'context_summary': _short(context, 220), 'channels': channels,
        'test_plan': [
            'Test one change at a time: headline, proof, or CTA.',
            'Log qualified inquiries and the reason unqualified inquiries are rejected.',
            'Review results at the agreed sample size; treat low-volume results as directional.',
        ],
        'metrics': [
            {'name': 'Qualified lead rate', 'formula': 'qualified inquiries / all inquiries'},
            {'name': 'Landing page conversion rate', 'formula': 'tracked conversions / eligible landing visits'},
            {'name': 'Cost per qualified lead', 'formula': 'approved attributed spend / qualified leads'},
        ],
        'tracking': {'utm_campaign': 'replace_with_approved_campaign_slug',
                     'utm_source': 'replace_with_channel', 'utm_medium': 'replace_with_placement',
                     'rule': 'Never place emails, phone numbers, or other personal data in tracking parameters.'},
        'review_checklist': ['Confirm you can support each claim with evidence.', 'Verify permission for imagery, reviews, and testimonials.',
                             'Use recipient permission and an opt-out path for direct marketing.',
                             'Check audience, tracking and privacy disclosures before launch.',
                             'Confirm owner approval before publishing, sending, or spending.'],
        'limitations': ['No campaign, contact list, ads, or analytics were accessed or changed.',
                        'Legal and platform requirements vary by audience, region, and channel.'],
    }


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang=None; self.title=[]; self.meta={}; self.links=[]; self.images=[]
        self.headings=[]; self.anchors=set(); self.canon=[]; self.alternates=[]
        self.jsonld=[]; self.visible=[]; self.landmarks=set(); self.skip=''
        self.capture=None; self.base=False

    def handle_starttag(self, tag, attrs):
        a = {k: v or '' for k, v in attrs}
        if self.skip:
            return
        if tag in ('script','style','template'):
            self.skip=tag
            if tag=='script' and a.get('type','').strip().lower().split(';')[0]=='application/ld+json':
                self.jsonld.append([])
            elif tag=='script':
                self.jsonld.append(None)
            return
        if tag=='html': self.lang=a.get('lang','').strip()
        if tag=='base': self.base=True
        if tag in ('main','header','nav','footer','article','section'): self.landmarks.add(tag)
        if a.get('id'): self.anchors.add(a['id'])
        if tag=='a' and a.get('name'): self.anchors.add(a['name'])
        if tag=='title':
            self.title.append([]);self.capture=(tag,self.title[-1])
        if tag in ('h1','h2','h3','h4','h5','h6'):
            self.headings.append((int(tag[1]), []));self.capture=(tag,self.headings[-1][1])
        if tag=='a' and 'href' in a:
            self.links.append((a['href'], [], a.get('aria-label','')))
            self.capture=(tag,self.links[-1][1])
        if tag=='img':
            self.images.append(a)
            if self.capture and self.capture[0]=='a' and a.get('alt'):
                self.capture[1].append(a['alt'])
        if tag=='meta':
            k=a.get('name') or a.get('property')
            if k:self.meta.setdefault(k.lower().strip(),[]).append(a.get('content','').strip())
        if tag=='link':
            rel=a.get('rel','').lower().split()
            if 'canonical' in rel:self.canon.append(a.get('href','').strip())
            if 'alternate' in rel and a.get('hreflang'):self.alternates.append((a['hreflang'],a.get('href','')))

    def handle_endtag(self, tag):
        if self.skip and tag==self.skip:self.skip=''
        if self.capture and self.capture[0]==tag:self.capture=None

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self.skip:
            if self.skip=='script' and self.jsonld and self.jsonld[-1] is not None:
                self.jsonld[-1].append(data)
            return
        if self.capture:self.capture[1].append(data)
        if not self.capture or self.capture[0]!='title':self.visible.append(data)


def _absolute(url):
    try:
        p=urlsplit(url)
        if p.scheme in ('http','https') and p.hostname and p.username is None and p.password is None:
            _ = p.port
            return p
    except ValueError:
        pass
    return None


def _joined_url(page_url, href):
    try:
        return _absolute(urljoin(page_url, href))
    except ValueError:
        return None


def _reject_constant(_):
    raise ValueError('invalid JSON constant')


def _schema_types(value):
    found=set(); stack=[value]; processed=0
    while stack and processed<5000:
        item=stack.pop();processed+=1
        if isinstance(item,dict):
            v=item.get('@type')
            if isinstance(v,str): found.add(v[:120])
            elif isinstance(v,list): found.update(x[:120] for x in v if isinstance(x,str))
            stack.extend(item.values())
        elif isinstance(item,list):
            stack.extend(item)
    return sorted(found)


def _seo(text, page_url):
    page=_Page(); findings=[]
    base = _absolute(page_url) if page_url else None
    if page_url and not base:raise ValueError('url must be an absolute HTTP(S) URL without embedded credentials')
    def add(severity, code, message, detail=''):
        if len(findings)<80:findings.append(dict(severity=severity,code=code,message=message,detail=detail))
    if not re.search(r'<(?:!doctype\b|[a-zA-Z][a-zA-Z0-9:-]*(?:\s|/?>))',text,re.I):
        add('info','text_only','Use the page HTML to inspect indexability, metadata, links, and structured data.')
        return {'title':SKILLS['seo_audit']['title'],'mode':'text','page_url':page_url,
                'metrics':{'words':len(TOKENS.findall(text))},'findings':findings,
                'limitations':['Plain text only; no HTML elements or network response were inspected.']}
    page.feed(text);page.close()
    titles=[_short(' '.join(t),500) for t in page.title]
    descriptions=page.meta.get('description',[])
    robots=page.meta.get('robots',[])+page.meta.get('googlebot',[])
    robot_values=set(re.split(r'[\s,;]+',' '.join(robots).lower()))
    headings=[{'level':n,'text':_short(' '.join(parts),150)} for n,parts in page.headings]
    if 'noindex' in robot_values or 'none' in robot_values:
        add('high','noindex','Markup tells applicable crawlers not to index the page. Verify that this is intentional.')
    if 'nofollow' in robot_values or 'none' in robot_values:
        add('info','nofollow','Markup requests nofollow behavior. Confirm whether that is intended.')
    if not any(titles):add('high','title_missing','Add a concise, descriptive page title.')
    if len(titles)>1:add('medium','title_duplicate','Multiple title elements were found. Use a single page title.')
    if not any(descriptions):add('medium','description_missing','Add a unique description that summarizes this page.')
    if len(descriptions)>1:add('medium','description_duplicate','Multiple meta descriptions were found.')
    if not page.lang:add('low','html_lang_missing','Declare the primary page language for browsers and assistive technology.')
    if not page.meta.get('viewport'):add('low','viewport_missing','No viewport setting found; test rendering on small screens.')
    if not page.canon:add('low','canonical_not_set','No canonical link appears in this HTML. Consider one if duplicate URLs are possible.')
    if len(page.canon)>1:add('medium','canonical_multiple','More than one canonical link appears in the supplied markup.')
    for canonical in page.canon[:10]:
        cp=_absolute(canonical)
        if not cp:
            if not canonical or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',canonical):
                add('high','canonical_invalid','Canonical target is empty or is not a valid HTTP(S) URL.',_short(canonical))
            else:
                add('low','canonical_relative','Canonical target is relative; verify it resolves to the intended absolute URL.',_short(canonical))
        elif base and cp.hostname!=base.hostname:
            add('medium','canonical_cross_host','Canonical points to a different host. Verify the alternate is intentional.',_short(canonical))
        if '#' in canonical:add('low','canonical_fragment','Canonical contains a fragment. Verify the canonical points to a full page URL.',_short(canonical))
    if not any(x['level']==1 and x['text'] for x in headings):add('medium','h1_missing','Add a clear main heading.')
    if sum(x['level']==1 for x in headings)>1:add('low','h1_multiple','Review multiple main headings for a clear content hierarchy.')
    if any(not h['text'] for h in headings):add('low','heading_empty','One or more headings are empty.')
    if any(b['level']>a['level']+1 for a,b in zip(headings,headings[1:])):
        add('low','heading_level_skip','Heading levels skip one or more sections; review the reading hierarchy.')
    absent_alt=sum('alt' not in a for a in page.images)
    aspect_missing=sum(not a.get('height') or not a.get('width') for a in page.images)
    if absent_alt:add('medium','alt_missing','Some images lack an alt attribute. Describe meaningful images; use empty alt for decorative images.',str(absent_alt))
    if aspect_missing:add('low','image_dimensions_missing','Some images lack explicit dimensions; verify aspect-ratio reservation in CSS.',str(aspect_missing))
    internal=external=other=0; unnamed=empty=0; broken=set(); bad_schemes=set(); mixed=0
    for href,parts,label in page.links:
        href=href.strip()
        if not href:
            empty+=1;continue
        if not _short(' '.join(parts)) and not label.strip():
            unnamed+=1
        if href.startswith('#'):
            if href!='#' and not href.startswith('#:~:') and unquote(href[1:]) not in page.anchors:
                broken.add(href)
            internal+=1;continue
        if re.match(r'^(?:javascript|data|file):',href,re.I):
            bad_schemes.add(href.split(':',1)[0].lower());other+=1;continue
        if base and base.scheme=='https' and href.lower().startswith('http:'):mixed+=1
        absolute_input=_absolute(href) or (_joined_url(page_url,href) if (base and not href.startswith('//')) else None)
        if absolute_input and base:
            if absolute_input.hostname==base.hostname:internal+=1
            else:external+=1
        elif absolute_input or href.startswith('//'):other+=1
        elif re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',href):other+=1
        else:internal+=1
    if empty:add('low','empty_links','Some anchor elements have an empty href.',str(empty))
    if unnamed:add('medium','unnamed_links','Some links have no visible or inspectable accessible label.',str(unnamed))
    if broken:add('medium','missing_fragments','Some same-page links point to IDs absent from the supplied markup.',', '.join(sorted(broken)[:12]))
    if bad_schemes:add('medium','non_http_link_schemes','Review executable or local link schemes in public navigation.',', '.join(sorted(bad_schemes)))
    if mixed:add('low','https_link_to_http','The HTTPS page links to HTTP destinations. Verify that an HTTPS version is not available.',str(mixed))
    mixed_images=sum(bool(base and base.scheme=='https' and a.get('src','').lower().startswith('http:')) for a in page.images)
    if mixed_images:add('medium','https_insecure_images','The HTTPS page references HTTP images. Modern browsers may upgrade or block mixed content.',str(mixed_images))
    if page.base:add('info','base_url_declared','HTML declares a base URL. Link counts do not apply this override; verify resulting destinations manually.')
    lang_codes=[_short(code.lower()) for code, _ in page.alternates]
    if len(lang_codes)>len(set(lang_codes)):add('low','hreflang_duplicate','Multiple alternates use the same language code; verify intended targets.')
    if any(not href.strip() for _,href in page.alternates):add('medium','hreflang_empty','A language alternate has no destination.')
    jsonld_valid=jsonld_invalid=0; structured_types=set()
    for parts in page.jsonld:
        if parts is None:continue
        try:
            decoded=json.loads(''.join(parts),parse_constant=_reject_constant)
            if not isinstance(decoded,(dict,list)):raise ValueError('expected object or array')
            structured_types.update(_schema_types(decoded));jsonld_valid+=1
        except (ValueError,RecursionError):
            jsonld_invalid+=1
    if jsonld_invalid:add('medium','jsonld_invalid','Found a JSON-LD block that does not parse as a JSON object or array.',str(jsonld_invalid))
    if jsonld_valid and not structured_types:add('low','jsonld_no_type','JSON-LD was found but no type was detected. Verify schema and eligibility.')
    findings.sort(key=lambda f: ('high','medium','low','info').index(f['severity']))
    return {
        'title': SKILLS['seo_audit']['title'], 'mode':'html', 'page_url':page_url,
        'metadata': {'titles':titles[:8],'descriptions':descriptions[:8],'canonical':page.canon[:8],'robots':robots[:8],
                     'html_lang':page.lang,'open_graph_tags':sorted(k for k in page.meta if k.startswith('og:')),
                     'landmarks':sorted(page.landmarks),'hreflang':lang_codes[:40]},
        'metrics': {'visible_words_estimate':len(TOKENS.findall(' '.join(page.visible))), 'headings':len(headings),
                    'images':len(page.images),'images_missing_alt':absent_alt,
                    'links_internal_or_relative':internal,'links_external_known_host':external,'links_other_or_unknown_host':other,
                    'jsonld_valid_syntax':jsonld_valid,'jsonld_invalid_syntax':jsonld_invalid},
        'headings':headings[:80],'structured_types':sorted(structured_types)[:50],'findings':findings,
        'limitations':['Static markup only. No requests were sent; HTTP status, robots.txt, sitemap, rendering, Speed/Core Web Vitals, and live crawl or index status were not checked.',
                       'JSON-LD syntax and types do not validate schema properties, search policy compliance, or rich-result eligibility.',
                       'Metadata and semantic checks are review prompts, not ranking guarantees.'],
    }


def run(skill_id, payload):
    if not isinstance(skill_id,str) or skill_id not in SKILLS:raise ValueError('Unknown growth skill')
    if not isinstance(payload,dict):raise ValueError('payload must be an object')
    text=_field(payload,'input',MAX_INPUT,True)
    context=_field(payload,'context',2000)
    if skill_id=='seo_audit':return _seo(text,_field(payload,'url',2048))
    goal=_field(payload,'goal',200)
    audience=_field(payload,'audience',200)
    return (_sales if skill_id=='sales_playbook' else _marketing)(text,context,goal,audience)
