#!/usr/bin/env python3
"""كشّاف الاشتراكات: يقرا كشف الحساب ويطلع الخصومات اللي شكلها اشتراك.

usage: python3 scan.py كشف1.pdf [كشف2.csv ...]

Reads PDF (with real text), TXT or CSV statements, prints a report. It opens only
the files it is given: no network, writes nothing, stores nothing.
"""
import collections, csv, datetime as dt, re, shutil, statistics as st, subprocess, sys, unicodedata

def pairs(line):
    """'a|b=Name|c=Other' -> (regex, name): a name closes every pattern since the previous name"""
    out, wait = [], []
    for part in re.split(r'\|(?![^()]*\))', line):
        if '=' in part:
            p, n = part.rsplit('=', 1); out.append(('|'.join(wait + [p]), n)); wait = []
        else: wait.append(part)
    return out


# merchant pattern = name shown to the person. s = subscription, t = telecom, i = instalments
BLOCKS = {
's': r'''netflix=Netflix|shahid|شاهد=شاهد|\bosn=OSN+|starz=STARZPLAY|disney=Disney+|spotify=Spotify|anghami=أنغامي|deezer=Deezer
youtube=YouTube Premium|icloud=iCloud|apple\.com.?bill|itunes|apple services=Apple (اشتراك أو تطبيق)|google.?one=Google One|google.?(?:play|\*|storage|workspace|gsuite)=Google (اشتراك أو تطبيق)
amazon.?prime|amzn.?prime|prime.?video=Amazon Prime|microsoft|msbill|office ?365|xbox=Microsoft|playstation|sony.?interactive=PlayStation|nintendo=Nintendo
adobe=Adobe|canva=Canva|capcut=CapCut|figma=Figma|freepik=Freepik|envato=Envato|epidemic=Epidemic Sound|artlist=Artlist|picsart=Picsart
openai|chatgpt=ChatGPT|anthropic|claude\.ai|claude sub=Claude|midjourney=Midjourney|perplexity=Perplexity|cursor|anysphere=Cursor|elevenlabs=ElevenLabs|higgsfield=Higgsfield|runway=Runway|heygen=HeyGen|\bsuno=Suno|gamma\.app=Gamma|grammarly=Grammarly
\bnotion=Notion|\bzoom\W=Zoom|dropbox=Dropbox|evernote=Evernote|slack=Slack|linkedin=LinkedIn|x corp|twitter=X|snapchat|snap inc=Snapchat+|telegram=Telegram|discord=Discord|patreon=Patreon|duolingo=Duolingo|coursera=Coursera
manychat=ManyChat|metricool=Metricool|mailchimp=Mailchimp|shopify=Shopify|\bwix=Wix|squarespace=Squarespace|cloudflare=Cloudflare|hostinger=Hostinger|godaddy=GoDaddy|namecheap=Namecheap|github=GitHub|vercel=Vercel|replit=Replit
nordvpn|expressvpn|surfshark=VPN|1password|lastpass=مدير كلمات السر|audible=Audible|strava=Strava|headspace=Headspace
talabat.?pro=طلبات برو|deliveroo.?plus=Deliveroo Plus|careem.?plus=Careem Plus|noon.?one=noon One|fitness|\bgym\b|نادي صحي=نادي رياضي''',
't': r'''\bzain|زين الكويت=زين|ooredoo|أوريدو|اوريدو=Ooredoo|\bstc=stc''',
'i': r'''\btabby|تابي=تابي|tamara|تمارا=تمارا|deema=ديمة|\btaly\b=تالي''',
}
KNOWN = [(re.compile(p, re.I), n, k) for k, b in BLOCKS.items() for ln in b.splitlines() for p, n in pairs(ln)]
# money moving between people, cash and bank fees: never a subscription
MOVES = re.compile(r'wamd|ومض|تحويل|transfer|\bATM\b|صراف|bill payment|pay me|salary|راتب|ministries|إيداع|ايداع|credit card payment|link ?payment|cash|سداد|cheque|شيك', re.I)
SITE = re.compile(r'\b[a-z0-9-]{2,}\.(?:com|io|ai|net|app|co|tv|me|so|dev)\b', re.I)
FOREIGN = re.compile(r'\b(?:usd|eur|gbp)\b', re.I)
MONEY = r'\(?-?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2,3}\)?-?'
CELL = rf'(?:{MONEY}|-)'
DATE = r'(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}[- /][A-Za-z]{3}[- /]\d{4})'


def num(s):
    s = str(s or '').strip()
    neg = '-' in s or '(' in s
    s = re.sub(r'[^\d.]', '', s.replace('٫', '.').translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))).strip('.')
    try: v = float(s)
    except ValueError: return None
    return -v if neg else v


def day(s):
    s = re.sub(r'[. ]', '-', str(s).strip().translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))).replace('/', '-')[:11].rstrip('-')
    for f in ('%Y-%m-%d', '%d-%m-%Y', '%d-%b-%Y', '%d-%m-%y', '%m-%d-%Y'):
        try: return dt.datetime.strptime(s, f).date()
        except ValueError: pass


def clean(s):
    return re.sub(r'\s+', ' ', re.sub('[\u200e\u200f\u202a-\u202e\u2066-\u2069\f]', '', unicodedata.normalize('NFKC', s))).strip()


def pdf_text(path):
    if shutil.which('pdftotext'):
        return subprocess.run(['pdftotext', '-layout', path, '-'], capture_output=True).stdout.decode('utf8', 'ignore')
    try:
        import pdfplumber
        with pdfplumber.open(path) as p: return '\n'.join(x.extract_text(layout=True) or '' for x in p.pages)
    except ImportError:
        from pypdf import PdfReader
        return '\n'.join(x.extract_text(extraction_mode='layout') or '' for x in PdfReader(path).pages)


def from_text(text):
    """rows of (date, description, amount or None, balance) from any 'date .. amounts' layout"""
    raw, gap = [], 0
    for line in text.splitlines():
        l = ' ' + re.sub('[\u200e\u200f\u202a-\u202e\u2066-\u2069\f]', '', unicodedata.normalize('NFKC', line)).strip() + ' '
        a = re.match(rf'\s+({DATE})(?:\s+{DATE})?(?!\S)(.*?)((?:\s+{CELL}){{2,3}})\s+$', l)       # date first, amounts last
        b = None if a else re.match(rf'((?:\s+{CELL}){{2,3}})(?!\S)(.*?)\s+({DATE})(?:\s+{DATE})?\s+$', l)   # Arabic order
        if a or b:
            d, t, c = (a[1], a[2], a[3].split()) if a else (b[3], b[2], b[1].split()[::-1])
            raw.append([day(d), [t], c]); gap = 0
        elif raw and l.strip() and gap < 14 and not re.search(r'page \d|صفحة|رصيد|balance', l, re.I):
            raw[-1][1].append(l.strip()); gap += 1
    raw = [r for r in raw if r[0]]
    rows, bal = [], [num(r[2][-1]) for r in raw]
    if raw and sum(len(r[2]) == 3 for r in raw) > len(raw) / 2:                # debit | credit | balance
        return [(d, clean(' '.join(t)), -abs(num(c[0])) if num(c[0]) else abs(num(c[1]) or 0), b)
                for (d, t, c), b in zip(raw, bal) if len(c) == 3], len(raw)
    best = None
    for step in (1, -1):                                                      # which way does the balance run?
        got, ok = [], 0
        for i, (d, t, c) in enumerate(raw):
            v, j = abs(num(c[0]) or 0), i - step
            s = 0
            if 0 <= j < len(raw) and None not in (bal[i], bal[j]):
                x = round(bal[i] - bal[j], 3); s = -1 if abs(x + v) < .002 else 1 if abs(x - v) < .002 else 0
            ok += s != 0
            if s == 0 and '-' in c[0]: s = -1
            got.append((d, clean(' '.join(t)), s * v if s else None, bal[i], v))
        if not best or ok > best[0]: best = (ok, got)
    if best: rows = [(d, t, a if a is not None else -v, b) for d, t, a, b, v in best[1]]
    return rows, len(raw)


HEAD = {'date': r'date|تاريخ', 'desc': r'desc|detail|narr|merchant|payee|بيان|وصف|تفاصيل|التاجر', 'debit': r'debit|withdraw|مدين|سحب|خصم',
        'credit': r'credit|deposit|دائن|إيداع|ايداع', 'amount': r'amount|مبلغ|قيمة'}


def from_csv(path):
    txt = open(path, encoding='utf-8-sig', errors='replace').read()
    try: dia = csv.Sniffer().sniff(txt[:4000], ',;\t|')
    except csv.Error: dia = csv.excel
    data = list(csv.reader(txt.splitlines(), dia)); col, rows, total = {}, [], 0
    for r in data:
        if not {'date', 'desc'} <= col.keys():
            col = {k: i for k, p in HEAD.items() for i, c in reversed(list(enumerate(r))) if re.search(p, c, re.I)}; continue
        g = lambda k: r[col[k]] if k in col and col[k] < len(r) else ''
        d = day(g('date'))
        if not d: continue
        total += 1
        deb, cre, am = num(g('debit')), num(g('credit')), num(g('amount'))
        v = -abs(deb) if deb else abs(cre) if cre else am
        if v: rows.append((d, clean(g('desc')), v, None))
    # a card file lists its charges as plain positive numbers
    if rows and not ({'debit', 'credit'} & col.keys()) and all(v > 0 for _, _, v, _ in rows): rows = [(d, t, -v, b) for d, t, v, b in rows]
    return rows, total


def merchant(t):
    """(name, kind) of a charge, or None for transfers and cash"""
    for p, n, k in KNOWN:
        if p.search(t) and not (k != 's' and MOVES.search(t)): return n, k
    if MOVES.search(t): return None
    s = SITE.search(t)
    if s and not re.search(r'talabat|jahez|deliveroo|keeta', t, re.I): return s[0].lower(), 'w' if FOREIGN.search(t) else 'o'
    t = re.sub(r'(?i)visa pos,?|pos purchase|card no.*|trx ref.*|:/.*|كي نت|نقاط بيع|دفعة|[\d/*|#:,.-]+', ' ', t)
    w = [x for x in re.split(r'[^\w\u0600-\u06ff&\']+', t) if len(x) > 1 and x.lower() not in ('kw', 'kwt', 'gbk', 'bbyn', 'kfh', 'wrba', 'kib', 'nbk', 'abk', 'cbk')]
    return (' '.join(w[:3]).title(), 'o') if w else None


def fc(t):
    m = re.search(r'\b(usd|eur|gbp|sar|aed)\s*(\d+(?:\.\d+)?)', t, re.I)
    return f'{m[2]} {m[1].upper()}' if m else ''


def main(paths):
    rows, bad = [], []
    for p in paths:
        r, n = from_csv(p) if p.lower().endswith(('.csv', '.tsv')) else from_text(pdf_text(p) if p.lower().endswith('.pdf') else open(p, encoding='utf8', errors='ignore').read())
        print(f'# ملف {paths.index(p) + 1}: {len(r)} عملية')
        if len(r) < 3: bad.append(p)
        rows += [(d, t, v, paths.index(p)) for d, t, v, _ in r]
    if bad: print('! ملف ما انقرا كنص (صورة أو تنسيق مختلف): اقراه بعينك وحوّله CSV بأعمدة Date,Description,Debit,Credit وشغّل السكربت مرة ثانية.')
    if not rows: return
    lo, hi = min(r[0] for r in rows), max(r[0] for r in rows)
    ends = {f: max(r[0] for r in rows if r[3] == f) for f in {r[3] for r in rows}}
    print(f'# الفترة: {lo} إلى {hi} ({(hi - lo).days // 30} شهر تقريباً)')
    if (hi - lo).days < 300: print('! أقل من سنة: الاشتراكات السنوية ممكن ما تطلع كلها.')
    groups, credits = collections.defaultdict(list), collections.defaultdict(list)
    for d, t, v, f in rows:
        m = merchant(t)
        if m: (groups if v < 0 else credits)[m].append([d, abs(v), t, f])
    found = collections.defaultdict(list)
    for (name, kind), all_ in groups.items():
        all_.sort(key=lambda x: (x[0], -x[1])); pay = []
        for x in all_:                                             # the bank's foreign-currency fee is its own small row
            host = next((y for y in pay if y[0] == x[0] and y[3] == x[3] and fc(y[2]) == fc(x[2]) and x[1] <= y[1] * .06), None)
            if host: host[4] += x[1]
            else: pay.append(x[:4] + [0])
        days = sorted({x[0] for x in pay}); gaps = [(b - a).days for a, b in zip(days, days[1:])]
        g = st.median(gaps) if gaps else 0
        cyc = next((n for n, a, b in (('أسبوعي', 6, 8), ('شهري', 24, 38), ('كل ٣ شهور', 80, 100), ('سنوي', 350, 380)) if a <= g <= b), None)
        per = {'أسبوعي': 7, 'شهري': 30, 'كل ٣ شهور': 91, 'سنوي': 365}.get(cyc, 0)
        amt = [x[1] for x in pay]; near = sum(abs(a - st.median(amt)) <= .08 * st.median(amt) for a in amt) / len(amt)
        steady = cyc and len(days) >= 3 and near >= .7 and sum(abs(x - g) <= max(4, g * .2) for x in gaps) / len(gaps) >= .6
        if kind == 's': box = 'A' if len(days) > 1 else 'B'
        elif kind in 'ti': box = kind
        elif steady and len(pay) <= len(days) + 1: box = 'C'
        elif kind == 'w': box = 'B'
        else: continue
        last = pay[-1]; end = ends[last[3]]
        alive = (end - last[0]).days <= (per or 31) * 1.35
        fee = sum(x[4] for x in pay)
        note = []
        if box in 'ABC': note.append('انخصم مرة وحدة، ممكن سنوي ويتجدد، تأكد منه' if len(days) == 1 else 'آخر خصم قريب، شكله شغال' if alive else 'ما انخصم من فترة، شكله واقف')
        if len(days) > 1 and not cyc and box in 'AB': note.append('مواعيده مو ثابتة، ممكن أكثر من اشتراك أو تغيير باقة')
        same = [b for a, b in zip(pay, pay[1:]) if a[1] == b[1] and (b[0] - a[0]).days <= 1 and a[3] == b[3]]
        if same and box in 'ABC': note.append(f'ممكن مخصوم مرتين يوم {same[0][0]}')
        if len(amt) > 1 and box in 'AC' and cyc and abs(amt[-1] - amt[-2]) > .08 * amt[-2]: note.append('السعر تغيّر بآخر خصم')
        if fee: note.append(f'منها عمولة عملة أجنبية {fee:.3f}')
        if credits.get((name, kind)): note.append(f'رجع لك منه {sum(c[1] for c in credits[(name, kind)]):.3f}')
        year = last[1] * 365 / per if per and alive and box in 'AC' and near >= .5 else None
        found[box].append((-(year or 0), -sum(amt), name, cyc or ('مرة وحدة بالكشف' if len(days) == 1 else 'غير منتظم'), len(pay), last, sum(amt) + fee, year, note))
    titles = {'A': 'اشتراكات معروفة وتكررت', 'B': 'على الأغلب اشتراك أو خدمة من النت، تأكد منها', 'C': 'خصم يتكرر بانتظام، اسأله إذا يعرفه', 't': 'اتصالات (فواتير أو تعبئة)', 'i': 'أقساط، مو اشتراك'}
    for b, title in titles.items():
        if not found[b]: continue
        print(f'\n## {title}')
        for _, _, name, cyc, n, last, tot, year, note in sorted(found[b], key=lambda x: x[:3]):
            print(f'- {name} | {cyc} | {n} خصم | آخر مرة {last[0]} بمبلغ {last[1]:.3f} {("(" + fc(last[2]) + ")") if fc(last[2]) else ""} | مجموعه بالكشف {tot:.3f}' + (f' | بالسنة تقريباً {year:.3f}' if year else '') + (' | ' + '، '.join(note) if note else ''))
    yr = sum(x[7] or 0 for x in found['A'])
    if yr: print(f'\n# الاشتراكات المعروفة والمنتظمة اللي للحين شغالة: على الأقل {yr:.3f} بالسنة تقريباً (بنفس عملة الكشف)')
    if not any(found[b] for b in 'ABC'): print('\nما لقيت شي شكله اشتراك.')


if __name__ == '__main__':
    if len(sys.argv) < 2: sys.exit(__doc__)
    main(sys.argv[1:])
