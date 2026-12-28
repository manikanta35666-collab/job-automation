"""Offline publication-free PDF test. Use frozen content and new local positioning only."""
import re,tempfile,statistics,os
from pathlib import Path
import fitz

def replay(prod,kb,root,data):
    from documents.drive_storage import connect_drive
    from sheets_sync import connect
    from deployment.v12 import method_e_fast_quality as q
    ss=connect()
    (_,jobs),(_,apps),_,_=prod.screen.snapshot(ss)
    drive=connect_drive()
    p=prod.p
    u=prod.unified_writer
    engine=prod.method_e
    project=Path(os.environ['GITHUB_WORKSPACE'])
    pairs=[(jobs[j][1],a) for j,(_,a) in apps.items() if j in jobs and a.get('Resume File ID')][-25:]
    measurements=[]
    for i,(job,a) in enumerate(pairs):
        fid=a['Resume File ID']
        meta=drive.files().get(fileId=fid,fields='parents,appProperties,mimeType,trashed,size').execute()
        if (meta.get('parents')!=['YOUR_RESUME_PDF_FOLDER_ID'] or meta.get('trashed') or
            meta.get('mimeType')!='application/pdf' or int(meta['size'])>2000000 or
            meta.get('appProperties',{}).get('job_id')!=job['Job ID']):continue
        with fitz.open(stream=drive.files().get_media(fileId=fid).execute(),filetype='pdf') as pdf:
            if len(pdf)!=1:continue
            text=pdf[0].get_text().replace(chr(2),'-')
        try:
            profile=text.split('PROFILE\n')[1].split('PROFESSIONAL EXPERIENCE')[0]
            body=text.split('PROFESSIONAL EXPERIENCE')[1].split('EDUCATION')[0]
            seen=text.split('\nSKILLS\n')[1].split('Languages:')[0].replace('\n',' ')
        except IndexError:continue
        parts=re.split(r'(?m)^(?:Associate )?Product Manager \| [^\n]+\n[A-Z][a-z]+ 20\d\d - [A-Z][a-z]+ 20\d\d\s*$',body)[1:]
        if len(parts)!=3:continue
        rows=[]
        for role,block in zip(data['employment'],parts):
            bullets=[' '.join(b.split()) for b in re.split(r'(?<=\.)\n(?=[A-Z])',block.strip())]
            rows.append({**role,'bullets':bullets})
        jd=job['Job description']
        criteria=[dict(jd_text=t,classification='responsibility') for t in jd.splitlines() if t.strip()]
        options=q.headline_options(dict(job=job,evidence=data['evidence']),criteria,u.source_text)
        ranked=sorted([s for s in data['skills'] if s in seen],key=lambda s:-jd.lower().count(s.lower()))
        skills=engine.merge_skills({'skills':ranked},{**data,'v16':True,'method_e_fast_ranked_skills':ranked},[])['skills']
        if len(skills)<18:continue
        doc=dict(target_company='Replay',target_role='Product Manager',job_id='replay',personal_information=kb.profile['personal_information'],
                 education=kb.profile['education'],languages=kb.profile['languages'],experience=rows,summary=' '.join(profile.split()),
                 headline=options[0]['headline'] if options else 'Product Manager',skills=skills)
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            p.rb.copy_renderer(project,folder,root)
            p.po.patch_renderer(folder)
            template=folder/'templates/resume.html'
            html=template.read_text().replace('Core Skills','Skills')
            template.write_text(re.sub(r'{{\s*summary\s*\|\s*emphasize\s*}}','{{ summary.removesuffix("Your University graduate.")|emphasize }}<strong>Your University graduate.</strong>',html))
            original=p.rb.inspect_pdf
            p.rb.inspect_pdf=u.standard_heading_validator(original,required=True)
            try:
                with engine.e.owner_render_contract(),engine.fast_layout():
                    pdf,details=p.rb.render(folder,'replay',doc)
            except ValueError as exc:
                print('Replay hold',i,type(exc).__name__,str(exc)[:40],flush=True)
                continue
            finally:p.rb.inspect_pdf=original
            measurements.append((len(skills),details['minimum_font_pt'],details['bottom_margin_pt']))
            print('Replay',i,measurements[-1],flush=True)
    passing=[r for r in measurements if r[1]>=9.9 and 8<=r[2]<=36]
    print('Layout replay results',len(pairs),len(measurements),len(passing),flush=True)
    if len(passing)<20:raise ValueError('Insufficient validated historical layouts')
