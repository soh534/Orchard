"""EDGAR filing-text helpers shared by earnings.py (announcement sweeps) and guidance.py (guidance extraction):
the press-release exhibit of an 8-K by SGML type, its stripped text, the polite GET. (The press-release EPS
overlay that used to live here — an LLM-extracted third road into the quarters store — is retired: quarterly
fundamentals come from EDGAR XBRL only, edgar_fin.quarters.)"""

import json
import re
import urllib.request

UA = {"User-Agent": "Orchard Research owner2@example.invalid"}


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()


def _strip(raw):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(t))


def press_exhibit(cik, accn):
    """Filename of the 8-K's press-release exhibit, by SGML TYPE (EX-99*) from index-headers —
    NOT by filename pattern: naming is per-company whim (GEV 'gevpressrelease1q26.htm', NOW
    'erq4fy25.htm' — the name regex silently missed NOW entirely). Type is the contract."""
    import html as _h
    hdr = _h.unescape(_get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{accn[:10]}-{accn[10:12]}-{accn[12:]}-index-headers.html").decode("utf-8", "ignore"))   # the SGML arrives HTML-escaped (&lt;TYPE&gt;)
    for m in re.finditer(r"<TYPE>(EX-99[^\s<]*)\s.*?<FILENAME>([^\s<]+)", hdr, re.S):
        if m.group(2).lower().endswith(".htm"):
            return m.group(2)
    return None


def _release_text(cik, filing_date):
    """Press-release exhibit text of the 8-K filed on filing_date (the announcement or the
    morning after). Returns None when there is no such filing or no EX-99 exhibit."""
    sub = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    rec = sub["filings"]["recent"]
    for i in range(len(rec["form"])):
        if not rec["form"][i].startswith("8-K"):
            continue
        if abs((_day(rec["filingDate"][i]) - _day(filing_date)).days) > 1:
            continue
        accn = rec["accessionNumber"][i].replace("-", "")
        name = press_exhibit(cik, accn)
        if name:
            return _strip(_get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{name}").decode("utf-8", "ignore"))
    return None


def _day(s):
    import datetime as dt
    return dt.date.fromisoformat(s)
