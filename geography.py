"""Germany discovery eligibility; country names and localities are not work permits.
GeoNames country gazetteer (CC BY 4.0): https://www.geonames.org/export/
"""
import csv
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

REVIEW="Remote eligibility review"
GERMANY="Germany"
MARKER="Employment location eligibility for Germany unverified"
DATA=Path(__file__).resolve().parent/"data"/"german_localities.txt"
def norm(text):
    text=unicodedata.normalize("NFKC",str(text or "")).casefold()
    text=text.replace("ß","ss").replace("ä","ae").replace("ö","oe").replace("ü","ue")
    return " ".join(re.sub(r"[^\w]+"," ",text).split())
def ascii_norm(text):
    return norm("".join(c for c in unicodedata.normalize("NFKD",str(text or "")) if not unicodedata.combining(c)))
CITIES="""Berlin|Munich|München|Munchen|Hamburg|Frankfurt|Frankfurt am Main|Frankfurt an der Oder|Frankfurt Oder|Cologne|Köln|Koln|Düsseldorf|Dusseldorf|Stuttgart|Leipzig|Bonn|Bremen|Dresden|Hannover|Hanover|Potsdam|Karlsruhe|Nuremberg|Nürnberg|Nurnberg|Aachen|Augsburg|Bielefeld|Bochum|Braunschweig|Brunswick|Chemnitz|Darmstadt|Dortmund|Duisburg|Erfurt|Essen|Freiburg|Freiburg im Breisgau|Göttingen|Gottingen|Heidelberg|Heilbronn|Ingolstadt|Jena|Kassel|Kiel|Koblenz|Lübeck|Lubeck|Mainz|Mannheim|Mönchengladbach|Monchengladbach|Münster|Munster|Offenbach|Offenbach am Main|Oldenburg|Osnabrück|Osnabruck|Paderborn|Regensburg|Rostock|Saarbrücken|Saarbrucken|Trier|Ulm|Wiesbaden|Wuppertal|Würzburg|Wurzburg|Wolfsburg|Walldorf|Böblingen|Boblingen|Garching|Garching bei München|Herzogenaurach|Gütersloh|Gutersloh|Erlangen|Fürth|Furth|Hilden|Ratingen|Neuss|Mülheim an der Ruhr|Leverkusen|Solingen|Remscheid|Bergisch Gladbach|Reutlingen|Tübingen|Tubingen|Sindelfingen|Esslingen am Neckar|Friedrichshafen|Konstanz|Ravensburg|Passau|Landshut|Rosenheim|Kempten|Memmingen|Bamberg|Bayreuth|Coburg|Aschaffenburg|Schweinfurt|Hof|Amberg|Weiden|Siegen|Marburg|Gießen|Giessen|Fulda|Hanau|Bad Homburg|Bad Homburg vor der Höhe|Eschborn|Rüsselsheim|Russelsheim|Bad Vilbel|Oberursel|Langen|Neu-Isenburg|Dreieich|Hürth|Hurth|Troisdorf|Sankt Augustin|Bottrop|Gelsenkirchen|Herne|Hamm|Recklinghausen|Castrop-Rauxel|Lüdenscheid|Ludenscheid|Iserlohn|Arnsberg|Hagen|Düren|Duren|Minden|Herford|Detmold|Goslar|Hildesheim|Salzgitter|Celle|Lüneburg|Luneburg|Stade|Buxtehude|Bremerhaven|Wilhelmshaven|Emden|Leer|Delmenhorst|Norderstedt|Elmshorn|Pinneberg|Flensburg|Neumünster|Neumunster|Lübeck|Schwerin|Greifswald|Stralsund|Neubrandenburg|Magdeburg|Halle|Halle Saale|Dessau-Roßlau|Dessau-Rosslau|Wittenberg|Cottbus|Brandenburg an der Havel|Falkensee|Teltow|Kleinmachnow|Wildau|Eberswalde|Oranienburg|Zwickau|Plauen|Görlitz|Gorlitz|Freiberg|Bautzen|Radebeul|Weimar|Gera|Eisenach|Suhl|Nordhausen|Speyer|Worms|Ludwigshafen|Ludwigshafen am Rhein|Kaiserslautern|Neustadt an der Weinstraße|Landau in der Pfalz|Pirmasens|Zweibrücken|Zweibrucken|Neunkirchen|Sankt Ingbert|Homburg|Saarlouis|Starnberg|Unterschleißheim|Unterschleissheim|Ottobrunn|Unterhaching|Ismaning|Taufkirchen|Gräfelfing|Grafelfing|Planegg|Martinsried|Gilching|Weßling|Wessling|Mörfelden-Walldorf|Schwalbach am Taunus|Sulzbach Taunus|Kronberg im Taunus|Wetzlar|Bensheim|Weinheim|Sinsheim|Bruchsal|Rastatt|Baden-Baden|Offenburg|Lahr|Villingen-Schwenningen|Tuttlingen|Rottweil|Albstadt|Balingen|Aalen|Schwäbisch Gmünd|Schwabisch Gmund|Schwäbisch Hall|Crailsheim|Göppingen|Goppingen|Waiblingen|Ludwigsburg|Leonberg|Ditzingen|Kornwestheim|Filderstadt|Leinfelden-Echterdingen|Kirchheim unter Teck|Nürtingen|Nurtingen|Metzingen|Neu-Ulm|Biberach an der Riß|Biberach an der Riss"""
STATES="""Baden-Württemberg|Baden Wurttemberg|Bavaria|Bayern|Berlin|Brandenburg|Bremen|Hamburg|Hesse|Hessen|Lower Saxony|Niedersachsen|Mecklenburg-Vorpommern|Mecklenburg Western Pomerania|North Rhine-Westphalia|Nordrhein-Westfalen|NRW|Rhineland-Palatinate|Rheinland-Pfalz|Saarland|Saxony|Sachsen|Saxony-Anhalt|Sachsen-Anhalt|Schleswig-Holstein|Thuringia|Thüringen|Thuringen"""
def variants(text):
    return {norm(text),ascii_norm(text)}-{""}
# Towns within roughly an hour of central Berlin, and Berlin districts used as job locations.
NEAR_BERLIN="""Potsdam|Teltow|Kleinmachnow|Stahnsdorf|Ludwigsfelde|Großbeeren|Blankenfelde-Mahlow|Mahlow|Dahlewitz|Rangsdorf|Zossen|Trebbin|Luckenwalde|Schönefeld|Waltersdorf|Wildau|Königs Wusterhausen|Mittenwalde|Erkner|Grünheide|Grünheide (Mark)|Fürstenwalde|Fürstenwalde/Spree|Rüdersdorf|Hoppegarten|Neuenhagen|Neuenhagen bei Berlin|Strausberg|Ahrensfelde|Bernau|Bernau bei Berlin|Panketal|Wandlitz|Eberswalde|Oranienburg|Hennigsdorf|Velten|Hohen Neuendorf|Birkenwerder|Mühlenbeck|Falkensee|Brieselang|Wustermark|Nauen|Ketzin|Werder|Werder (Havel)|Michendorf|Beelitz|Brandenburg an der Havel"""
BERLIN_DISTRICTS="""Adlershof|Charlottenburg|Friedrichshain|Kreuzberg|Köpenick|Lichtenberg|Mariendorf|Marienfelde|Marzahn|Moabit|Neukölln|Pankow|Reinickendorf|Siemensstadt|Spandau|Steglitz|Tegel|Tempelhof|Treptow|Wedding|Zehlendorf"""
KNOWN=set().union(*(variants(x) for x in "|".join((CITIES,STATES,NEAR_BERLIN,BERLIN_DISTRICTS)).split("|")))
AMBIGUOUS=set().union(*(variants(x) for x in ("Frankfurt","Halle","Hof","Munster","Langen","Leer","Neunkirchen","Homburg","Bremen","Berlin","Hamburg","Cologne","Essen","Oldenburg","Freiburg","Kiel","Dresden","Potsdam","Hanover","Worms","Ludwigshafen","Trier","Mainz","Bonn","Bamberg","Kassel","Rostock")))
# Known major German cities are accepted when not contradicted by a foreign location.
COUNTRY=re.compile(r"\b(?:germany|deutschland|allemagne|alemania|germania|niemcy|deu)\b",re.I)
REMOTE=re.compile(r"\b(?:remote|distributed|anywhere|work from home|homeoffice|home office|fully remote|fernarbeit|deutschlandweit)\b",re.I)
REGION=re.compile(r"\b(?:europe|europa|european union|europäische union|eu|eea|ewr|emea|dach|worldwide|global|international)\b",re.I)
FOREIGN=re.compile(r"\b(?:united states|us|usa|u\.s\.a\.|canada|united kingdom|uk|england|scotland|wales|ireland|france|austria|österreich|switzerland|schweiz|netherlands|niederlande|poland|polen|spain|spanien|italy|italien|portugal|india|singapore|australia|new zealand|japan|china|czechia|czech republic|sweden|denmark|norway|finland|belgium|luxembourg|romania|hungary|greece|new jersey|new york|texas|california|delaware|wisconsin|maryland|pennsylvania|ohio|connecticut|vermont|new hampshire|north dakota|michigan|minnesota|kentucky|indiana|iowa|arkansas|tennessee|florida|georgia|north carolina|south carolina|virginia|washington|massachusetts|maine)\b",re.I)
EXCLUDE=re.compile(r"\b(?:excluding|except|outside|not (?:in|available in|eligible in))\s+(?:germany|deutschland|deu)\b|\b(?:germany|deutschland)\s+(?:excluded|not eligible|not supported)\b",re.I)
STATE_CODE=re.compile(r"(?:^|[\s,;/([])DE-(?:BW|BY|BE|BB|HB|HH|HE|MV|NI|NW|RP|SL|SN|ST|SH|TH)(?=$|[\s,;/)\]])",re.I)
CODE=re.compile(r"(?:^|[,;/|(\[]\s*)(?:DE|DEU)(?=$|[\s,;/|)\]])")
# Match localities as whole location components, never arbitrary substrings.
def components(location):
    raw=re.split(r"[,;/|•()\[\]–—]+|\s+-\s+",str(location or ""))
    parts=[]
    for p in raw:
        p=re.sub(r"\b(?:remote|hybrid|on[ -]?site|office|homeoffice|vollzeit|full[ -]?time)\b"," ",p,flags=re.I)
        p=re.sub(r"^\s*(?:DE[- ]?)?\d{5}\s+","",p)
        p=p.strip()
        p=re.sub(r"^greater\s+|\s+(?:metropolitan|metro)\s+area$","",p,flags=re.I).strip()
        p=re.sub(r"\s+rhine[ -]main(?:\s+area)?$","",p,flags=re.I).strip()
        if p:parts.append(p)
    return parts

@lru_cache(maxsize=1)
def gazetteer():
    if not DATA.exists():return frozenset()
    with DATA.open(encoding="utf-8") as f:return frozenset(x.strip() for x in f if x.strip())

def location_fit(location,description=""):
    l=str(location or "").strip()
    if not l or EXCLUDE.search(l):return ""
    remote=bool(REMOTE.search(l)); region=bool(REGION.search(l))
    parts=components(l)
    known=any(variants(x)&KNOWN for x in parts)
    foreign=bool(FOREIGN.search(l))
    # Explicit Germany and state codes have priority over a multi-country list.
    if COUNTRY.search(l) or STATE_CODE.search(l):return GERMANY
    # DE alone or with a known German locality is a country code; avoid Delaware.
    if CODE.search(l) and not foreign and (len(parts)==1 or known or remote):
        return GERMANY
    # A list restricted to recognisable US-only remote work locations is
    # not globally remote. Do not treat DE alone as Delaware or Germany here.
    if remote and not region:
        us_remote=re.compile(r"^(?:remote\s*[-:]?\s*)?(?:DC|NYC|SF Bay Area|AZ|CA|FL|GA|IL|MA|NJ|NY|NC|NV|PA|TX|VA|WA|CO|OR|Chicago|Seattle|Houston|Boston|San Francisco|US|USA|United States)(?:\s*\(remote\))?$",re.I)
        pieces=[x.strip() for x in l.split(";") if x.strip()]
        if pieces and all(us_remote.fullmatch(x) for x in pieces):return ""
    if remote and region:return REVIEW
    if region:return REVIEW
    if known and not foreign:return GERMANY
    if known and foreign:return REVIEW
    if any(variants(x)&gazetteer() for x in parts) and not foreign:return REVIEW
    if remote and not foreign:return REVIEW
    return ""

def _names(text):
    # Brackets and slashes are location separators elsewhere, so compare on normalised whole words.
    names=sorted(set().union(*(variants(x) for x in text.split("|"))),key=len,reverse=True)
    return re.compile(r"\b(?:"+"|".join(map(re.escape,names))+r")\b")
IN_BERLIN=_names("Berlin")
IN_DISTRICT=_names(BERLIN_DISTRICTS)
# Several district names also exist elsewhere, such as Lichtenberg in Saxony.
OTHER_STATE=_names("|".join(x for x in STATES.split("|") if x not in ("Berlin","Brandenburg")))
IN_REACH=_names(NEAR_BERLIN)
# In the state of Brandenburg but too far for a weekly commute from Berlin.
OUT_OF_REACH=_names("Cottbus|Senftenberg|Schwarzheide|Lauchhammer|Spremberg|Guben|Forst|Finsterwalde|Elsterwerda|Prenzlau|Schwedt|Pritzwalk|Wittenberge|Perleberg|Eisenhüttenstadt|Frankfurt (Oder)|Frankfurt an der Oder")
UNVERIFIED="Location unverified"
def commute_area(location):
    """"Berlin", "Near Berlin", UNVERIFIED (remote, country-wide or missing), or "" when elsewhere."""
    l=norm(location)
    # "Bernau bei Berlin" and "Berlin-Brandenburg" are not addresses in Berlin itself.
    rest=re.sub(r"\bbei berlin\b|\bberlin brandenburg\b"," ",l)
    if IN_BERLIN.search(rest) or (IN_DISTRICT.search(l) and not OTHER_STATE.search(l)):return "Berlin"
    if IN_REACH.search(l):return "Near Berlin"
    if OUT_OF_REACH.search(l):return ""
    if re.search(r"\bbrandenburg\b",l):return "Near Berlin"
    if REMOTE.search(l) or REGION.search(l):return UNVERIFIED
    if not re.sub(r"\b(?:location|unverified|de)\b|"+COUNTRY.pattern," ",l,flags=re.I).strip():return UNVERIFIED
    return ""

def prepare_gazetteer():
    """Download only the public country file; one cached text lookup per workflow."""
    import io,zipfile,requests,os
    if DATA.exists():
        print("GeoNames locality cache:",len(gazetteer()))
        return
    url="https://download.geonames.org/export/dump/DE.zip"
    try:
        with requests.get(url,timeout=(10,60),stream=True) as resp:
            resp.raise_for_status()
            raw=io.BytesIO()
            for chunk in resp.iter_content(65536):
                raw.write(chunk)
                if raw.tell()>40*1024*1024:raise ValueError("GeoNames archive too large")
        with zipfile.ZipFile(raw) as z:
            info=z.getinfo("DE.txt")
            if info.file_size>150*1024*1024:raise ValueError("GeoNames file too large")
            names=set()
            with z.open(info) as f:
                for line in f:
                    fields=line.decode("utf-8").rstrip("\n").split("\t")
                    if len(fields)<19 or fields[8]!="DE":continue
                    if fields[6]=="P" and fields[7] not in ("PPLX","PPLQ","PPLH","PPLW") or fields[6]=="A" and fields[7] in ("ADM1","ADM2","ADM3","ADM4"):
                        for name in fields[1:3]:names.update(variants(name))
            if len(names)<5000:raise ValueError("Unexpectedly small GeoNames dataset")
        DATA.parent.mkdir(parents=True,exist_ok=True)
        tmp=DATA.with_suffix(".tmp")
        tmp.write_text("\n".join(sorted(names))+"\n",encoding="utf-8")
        os.replace(tmp,DATA)
        gazetteer.cache_clear()
        print("GeoNames locality names loaded:",len(names))
    except (requests.RequestException,ValueError,OSError,zipfile.BadZipFile,KeyError) as e:
        logging.warning("GeoNames unavailable (%s); using built-in cities and states",type(e).__name__)
if __name__=="__main__":prepare_gazetteer()
