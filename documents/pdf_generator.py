import argparse, json, os, re
from pathlib import Path
from urllib.parse import urlsplit
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape
from playwright.sync_api import sync_playwright
from documents.pdf_validator import validate_pdf

COMPANIES = {'Company A':'https://example.com/a', 'Product A2':'https://example.com/b', 'Company B':'https://example.com/c', 'Parent Company':'https://example.com/d', 'Company C':'https://example.com/e'}
METRICS = re.compile(r'(?<!\w)(?:[$€£]\d[\d,.]*(?:[KMB])?\+?|\d[\d,.]*(?:%|\+)|\d+(?:\.\d+)?\s+months)(?!\w)')
def emphasize(value):
    parts=[]; pos=0
    for m in METRICS.finditer(value):
        parts.extend([escape(value[pos:m.start()]), Markup('<strong>')+escape(m.group())+Markup('</strong>')]); pos=m.end()
    return Markup('').join(parts+[escape(value[pos:])])
def company_links(value):
    pattern = re.compile('|'.join(re.escape(x) for x in sorted(COMPANIES,key=len,reverse=True)))
    parts=[]; pos=0
    for m in pattern.finditer(value):
        parts.extend([escape(value[pos:m.start()]), Markup('<a href="{}">{}</a>').format(COMPANIES[m.group()],m.group())]); pos=m.end()
    return Markup('').join(parts+[escape(value[pos:])])
def group_skills(skills, profile):
    groups={k:[] for k in ('Product','Technical','Leadership')}
    mapping={}
    for category, values in profile['skills'].items():
        label={'product_management':'Product','leadership':'Leadership'}.get(category,'Technical')
        for value in values: mapping[value]=label
    for value in ('Stakeholder Management',): mapping[value]='Leadership'
    for skill in skills:
        if skill not in mapping: raise ValueError('Unmapped skill: '+skill)
        groups[mapping[skill]].append(skill)
    return groups

def protect_line_endings(page):
    """Keep the last two words together, preserving actual text and bold spans."""
    page.evaluate(r"""() => {
        for (const el of document.querySelectorAll('li, section p')) {
            const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
            const nodes = [];
            let text = '', node;
            while ((node = walker.nextNode())) {
                nodes.push({node, start:text.length, end:text.length + node.length});
                text += node.textContent;
            }
            const words = [...text.matchAll(/\S+/g)];
            if (words.length < 3) continue;
            const start = words[words.length-2].index;
            const last = words[words.length-1];
            const end = last.index + last[0].length;
            const a = nodes.find(n => n.start <= start && start < n.end);
            const b = nodes.find(n => n.start < end && end <= n.end);
            if (!a || !b) continue;
            const range = document.createRange();
            range.setStart(a.node, start-a.start);
            range.setEnd(b.node, end-b.start);
            const span = document.createElement('span');
            span.className = 'keep-ending';
            span.appendChild(range.extractContents());
            range.insertNode(span);
        }
    }""")


def fast_layout_line_height(page, available):
    """Expand ordinary line spacing only, preserving exact content and font.
    Called after the normal section-gap adjustment on the Fast writer only.
    Use measured DOM height to avoid pushing content onto a second page."""
    target=available-12
    height=lambda: page.evaluate("document.body.getBoundingClientRect().height")*.75
    if height()>=target-8:return
    low,high=1.2,1.35
    for _ in range(5):
        mid=(low+high)/2
        page.add_style_tag(content=f"body{{line-height:{mid:.4f}}}")
        if height()<=target:low=mid
        else:high=mid
    page.add_style_tag(content=f"body{{line-height:{low:.4f}}}")

def generate_pdf(job_id):
    output=Path('output')/job_id
    resume=json.loads((output/'tailored_resume.json').read_text(encoding='utf-8'))
    profile=json.loads(Path('profile/master_profile.json').read_text(encoding='utf-8'))
    # User-confirmed language proficiency overrides stale tailored samples.
    resume['languages']['German'] = 'B1'
    p=resume['personal_information']; linkedin=p['linkedin']; linkedin=linkedin if linkedin.startswith(('https://','http://')) else 'https://'+linkedin
    if urlsplit(linkedin).hostname not in ('linkedin.com','www.linkedin.com'): raise ValueError('Invalid LinkedIn URL')
    phone='tel:'+re.sub(r'[^+\d]','',p['phone'])
    groups=group_skills(resume['skills'],profile)
    env=Environment(loader=FileSystemLoader('templates'),autoescape=True)
    env.filters.update(emphasize=emphasize,company_links=company_links)
    template=env.get_template('resume.html'); css=Path('templates/resume.css').read_text()
    safe=lambda s: re.sub(r'[^a-zA-Z0-9_-]+','_',s)
    pdf=output/f"{safe(p['name'])}_{safe(resume['target_company'])}_Resume.pdf"
    temp=output/'resume_candidate.pdf'
    # The isolated Method E template uses the standard ATS heading.
    skills_heading='Skills' if re.search(r'<h2[^>]*>Skills</h2>',Path('templates/resume.html').read_text(),re.I) else 'Core Skills'
    expected=[p['name'],p['location'],p['phone'],p['email'],re.sub(r'^https?://','',linkedin),resume['headline'],resume['summary'],'Profile','Professional Experience','Education',skills_heading]
    links=[phone,'mailto:'+p['email'],linkedin]
    for role in resume['experience']:
        expected.extend([role['title'],role['company'],role['start_date'],role['end_date'],*role['bullets']]); links.extend(url for name,url in COMPANIES.items() if name in role['company'])
    for item in resume['education']: expected.extend([item['degree'],item['field'],item['institution'],item['graduation']]+([item['recognition']] if item.get('recognition') else []))
    expected.extend(resume['skills']); expected.extend(f'{k} ({v})' for k,v in resume['languages'].items())
    # Optimize globally, not by inserting gaps into individual sections.
    import fitz
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=['--no-sandbox'],executable_path=os.getenv('CHROMIUM_PATH') or None)
            page=browser.new_page(viewport={"width": 720, "height": 1123}); page.emulate_media(media='print')
            best=None
            dense=os.getenv("METHOD_E_DENSE_LAYOUT")=="1"
            for font in ((10.75,11,10.5,11.5,10,12) if dense else (10.75,11,10.5,10,11.5,12)):
                for name,headline,contact in ((22,13,12),(20,12,11),(18,11,10)):
                    for employer,bullet in ((6,1),(4,0.5),(8,1.5)):
                        base=f"body{{font-size:{font}pt;line-height:1.2}} h1{{font-size:{name}pt}} .headline{{font-size:{headline}pt}} .contact{{font-size:{contact}pt}} article+article{{margin-top:{employer}pt}} li+li{{margin-top:{bullet}pt}}"
                        html=template.render(**resume,css=css+'\n'+base,phone_url=phone,linkedin_url=linkedin,linkedin_label=re.sub(r'^https?://','',linkedin),skill_groups=groups)
                        page.set_content(html); page.evaluate('document.fonts.ready')
                        protect_line_endings(page)
                        # Measure unpaginated DOM in CSS pixels, then distribute slack across four equal transitions.
                        geometry=page.evaluate("""() => ({height:document.body.getBoundingClientRect().height, wraps:[...document.querySelectorAll('.role-name,.headline,.contact')].some(e=>e.getBoundingClientRect().height>parseFloat(getComputedStyle(e).lineHeight)*1.5), overflow:[...document.querySelectorAll('.role-header,.headline,.contact')].some(e=>e.scrollWidth>e.clientWidth+1)})""")
                        if geometry['wraps'] or geometry['overflow']: continue
                        # DOM width matches A4 printable width; margins are specified in points.
                        available=841.89-17-9
                        extra=(available-geometry['height']*.75)/4
                        if extra < -0.5: continue
                        gap=max(3,min(7,4+extra))
                        page.add_style_tag(content=f'section{{margin-top:{gap}pt}}')
                        if dense and os.getenv("METHOD_E_FAST_LAYOUT")=="1":
                            fast_layout_line_height(page, available)
                        page.pdf(path=str(temp),format='A4',print_background=True,prefer_css_page_size=True)
                        try: report=validate_pdf(temp,expected,links)
                        except ValueError: continue
                        with fitz.open(temp) as doc:
                            lines=[l for b in doc[0].get_text('dict')['blocks'] for l in b.get('lines',[]) if any(s['text'].strip() for s in l['spans'])]
                            bottom=doc[0].rect.height-max(l['bbox'][3] for l in lines)
                            top=min(l['bbox'][1] for l in lines)
                        if bottom<8: continue
                        score=(abs(bottom-19)*.8 if dense else max(0,bottom-45)*.15)+abs(top-15.75)*2+abs(11-font)*12+(22-name)*.8
                        if best is None or score<best[0]: best=(score,temp.read_bytes(),page.content(),report,bottom,top,font,gap)
                        if score<6 and (not dense or 12<=bottom<=26): break
                    if best and best[0]<6 and (not dense or 12<=best[4]<=26): break
                if best and best[0]<6 and (not dense or 12<=best[4]<=26): break
            browser.close()
            if best:
                _,data,html,report,bottom,top,font,gap=best
                pdf.write_bytes(data); (output/'resume.html').write_text(html,encoding='utf-8')
                print('PDF validation:',report,'body font:',font,'top/bottom pt:',round(top,1),round(bottom,1),'section gap:',round(gap,1)); return pdf
            raise ValueError('No acceptable one-page layout; content review required')
    finally: temp.unlink(missing_ok=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--job-id',required=True); generate_pdf(parser.parse_args().job_id)
