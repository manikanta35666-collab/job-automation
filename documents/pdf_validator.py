import re, unicodedata
import fitz
from pypdf import PdfReader

def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s)).casefold()

def validate_pdf(path, expected, links):
    with fitz.open(path) as doc:
        if len(doc) != 1: raise ValueError('Resume must fit one page')
        page = doc[0]
        if abs(page.rect.width-595.28)>2 or abs(page.rect.height-841.89)>2: raise ValueError('Not A4')
        text = page.get_text()
        for item in expected:
            if norm(item) not in norm(text): raise ValueError('Missing or reordered text: '+item[:70])
        if '\ufffd' in text: raise ValueError('Broken glyph')
        for block in page.get_text('dict')['blocks']:
            for line in block.get('lines', []):
                for span in line['spans']:
                    if not span['text'].strip(): continue
                    if span['size'] < 9.9: raise ValueError('Font below 10 pt')
                    if not page.rect.contains(fitz.Rect(span['bbox'])): raise ValueError('Text outside page')
        actual = {str(link.get('uri', '')).rstrip('/') for link in page.get_links()}
        if not {x.rstrip('/') for x in links}.issubset(actual): raise ValueError('Missing PDF hyperlinks: '+str(set(links)-actual))
        for font in page.get_fonts():
            if not doc.extract_font(font[0])[3]: raise ValueError('Unembedded font: '+font[3])
        other = PdfReader(str(path)).pages[0].extract_text() or ''
        if len(other.strip()) < 500: raise ValueError('Secondary text extraction failed')
        return {'pages':1,'characters':len(text),'links':len(actual),'validation':'PASSED'}
