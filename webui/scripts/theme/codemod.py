"""light-mode wave-1 codemod: value-preserving in dark, theme-aware after.

Rewrites colour literals and white/black ramp tokens in every webui sheet into
role tokens, chosen by the property they sit in:

  colour props   white -> --text-1 / --fg-aNN      (text, icons)
  border props   white -> --line-aNN              (hairlines)
  background     white -> --elev-aNN              (lifted surfaces)
  box-shadow     white ring -> --line, highlight -> --elev; black -> --shadow-aNN
  background     black (flat, <=.45) -> --well-aNN (recessed wells)
  text-shadow    black -> --tshadow-aNN
  any            dark neutral literal -> rgb(var(--nNN-rgb)) / --cNN-rgb ramps (dE<=1)
  any            exact status literal -> --success / --danger ...
  colour props   accent -> --accent-ink / --accent-light-ink

In dark every role token equals the literal it replaced, so dark renders the
same. Blocks that sit on colour or media (accent/status/chromatic background,
an image, or a hero/overlay/poster selector) keep real white.

usage: python3 codemod.py <webui dir> [--dry]
"""
import json, os, re, sys, collections, colorsys

sys.path.insert(0, os.path.dirname(__file__))
from colorlib import parse, snap  # noqa: E402

ROOT = sys.argv[1]
DRY = '--dry' in sys.argv
os.chdir(ROOT)

COLORP = {'color', 'fill', 'stroke', 'caret-color', '-webkit-text-fill-color', 'text-decoration-color',
          'text-emphasis-color', 'column-rule-color'}
BGP = {'background', 'background-color', 'background-image'}
SHADOWP = {'box-shadow', 'filter', '-webkit-filter'}


def is_border(p):
    return p.startswith('border') or p.startswith('outline') or p == 'column-rule'


MEDIA_SEL = re.compile(
    r'(?<!voe-)(?<!vce-)overlay|scrim|caption|lightbox|now-?playing|\bnp-|-np-|video-player|billboard|on-art|on-image|on-media|'
    r'poster-(?:badge|info|title|meta)|card-info-overlay|play-overlay', re.I)
# a background that is a solid colour (or an image): the text on it stays white
ONCOLOR_BG = re.compile(
    r'(?<![\w-])var\(\s*--(?:accent|danger|success|warning|info|gold|wanted)(?:-strong|-light|-soft)?\s*\)|'
    r'rgba?\(\s*var\(\s*--(?:accent|accent-light|danger|success|warning|info|gold|a)(?:-strong|-soft)?(?:-rgb)?\s*\)\s*(?:,\s*(?:0?\.[5-9]\d*|1(?:\.0+)?)\s*)?\)|url\(')

STATUS = {
    '#4ade80': 'var(--success)', '#fbbf24': 'var(--warning)', '#ef4444': 'var(--danger)',
    '#f87171': 'var(--danger-light)', '#38bdf8': 'var(--info)', '#22c55e': 'var(--success-strong)',
    '#f59e0b': 'var(--warning-strong)', '#ff6b6b': 'var(--danger-soft)', '#f5b942': 'var(--gold)',
}

WHITE_LIT = re.compile(
    r'#fff(?:fff)?\b(?!-)|(?<![\w-])white(?![\w-])|'
    r'rgba?\(\s*255\s*,\s*255\s*,\s*255\s*(?:,\s*([\d.]+%?)\s*)?\)|'
    r'rgba?\(\s*255\s+255\s+255\s*(?:/\s*([\d.]+%?)\s*)?\)', re.I)
WHITE_TOK = re.compile(r'var\(\s*--white-a(\d\d)\s*\)')
WHITE_RGB = re.compile(r'rgba\(\s*var\(\s*--white-rgb\s*\)\s*,\s*([\d.]+)\s*\)')
BLACK_LIT = re.compile(
    r'#000(?:000)?\b|(?<![\w-])black(?![\w-])|rgba?\(\s*0\s*,\s*0\s*,\s*0\s*(?:,\s*([\d.]+%?)\s*)?\)', re.I)
BLACK_TOK = re.compile(r'var\(\s*--black-a(\d\d)\s*\)')
ANY_LIT = re.compile(r'#[0-9a-fA-F]{3,8}\b|rgba?\(\s*[\d.][^()]*\)')
DECL = re.compile(r'(^|;|\{)((?:\s|/\*@@\d+@@\*/)*)([\w-]+)(\s*:\s*)([^;{}]+)', re.S)

used = collections.defaultdict(set)
_prev = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'used.json')
if os.path.exists(_prev):
    for _k, _v in json.load(open(_prev)).items():
        used[_k].update(_v)
stats = collections.Counter()


def alpha_of(raw):
    if raw is None:
        return 1.0
    return float(raw[:-1]) / 100 if raw.endswith('%') else float(raw)


def akey(a):
    """alpha -> token suffix: 0.06 -> 06, 0.035 -> 035, 1 -> 100"""
    a = round(a, 3)
    if a >= 1:
        return '100'
    s = f'{a:.3f}'[2:].rstrip('0')
    return s if len(s) >= 2 else s + '0'


def tok(family, a):
    k = akey(a)
    used[family].add(k)
    return f'var(--{family}-a{k})'


def split_layers(v):
    out, depth, cur = [], 0, ''
    for ch in v:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    out.append(cur)
    return out


def chromatic_strong(v):
    for m in ANY_LIT.findall(v):
        c = parse(m)
        if not c:
            continue
        r, g, b, a = c
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if s > 0.35 and 0.18 < l < 0.9 and a >= 0.5:
            return True
    return False


def white_family_for(prop, layer=''):
    if prop in COLORP:
        return 'fg'
    if is_border(prop):
        return 'line'
    if prop in BGP:
        return 'elev'
    if prop in SHADOWP:
        if re.match(r'\s*(inset\s+)?0(px)?\s+0(px)?\s+0(px)?\s+[\d.]+px', layer):
            return 'line'
        return 'elev'
    if prop.startswith('--'):
        n = prop.lower()
        if re.search(r'text|fg|ink|label|color$|title', n):
            return 'fg'
        if re.search(r'border|line|stroke|divider|ring|outline', n):
            return 'line'
        if re.search(r'bg|surface|panel|card|fill|glass|hover|tint|raise', n):
            return 'elev'
    return None


def black_family_for(prop, value):
    if prop in SHADOWP:
        return 'shadow'
    if prop == 'text-shadow':
        return 'tshadow'
    if prop in BGP and 'gradient' not in value:
        return 'well'
    if prop.startswith('--') and re.search(r'shadow', prop):
        return 'shadow'
    return None


def convert_white(prop, value, on_color):
    if on_color:
        if WHITE_LIT.search(value) or WHITE_TOK.search(value):
            stats['white kept (on colour/media)'] += 1
        return value
    layers = split_layers(value) if prop in SHADOWP else [value]
    out = []
    for layer in layers:
        fam = white_family_for(prop, layer)
        if fam is None:
            out.append(layer)
            continue

        def lit(m, _fam=fam):
            a = alpha_of(m.group(1) or m.group(2))
            stats[f'white literal -> {_fam}'] += 1
            if _fam == 'fg' and a >= 1:
                return 'var(--text-1)'
            return tok(_fam, a)

        layer = WHITE_LIT.sub(lit, layer)

        def wt(m, _fam=fam):
            stats[f'--white-a token -> {_fam}'] += 1
            return tok(_fam, int(m.group(1)) / 100)

        layer = WHITE_TOK.sub(wt, layer)

        def wr(m, _fam=fam):
            stats[f'--white-rgb -> {_fam}'] += 1
            return tok(_fam, float(m.group(1)))

        layer = WHITE_RGB.sub(wr, layer)
        out.append(layer)
    return ','.join(out)


def convert_black(prop, value):
    fam = black_family_for(prop, value)
    if fam is None:
        return value
    if fam == 'well':
        def lim(a):
            return a <= 0.45
    else:
        def lim(a):
            return True

    def lit(m):
        a = alpha_of(m.group(1))
        if fam == 'well' and (a >= 1 or not lim(a)):
            return m.group(0)
        stats[f'black literal -> {fam}'] += 1
        return tok(fam, a)

    def bt(m):
        a = int(m.group(1)) / 100
        if not lim(a):
            return m.group(0)
        stats[f'--black-a token -> {fam}'] += 1
        return tok(fam, a)

    value = BLACK_LIT.sub(lit, value)
    return BLACK_TOK.sub(bt, value)


def convert_neutrals(prop, value, inv=False):
    def rep(m):
        raw = m.group(0)
        key = raw.lower().replace(' ', '')
        if key in STATUS:
            stats['status literal -> token'] += 1
            return STATUS[key]
        c = parse(raw)
        if not c:
            return raw
        r, g, b, a = c
        if (r, g, b) in ((255, 255, 255), (0, 0, 0)):
            return raw
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if not ((l < 0.32 and (s < 0.35 or l < 0.1)) or l < 0.16):
            return raw
        sn = snap((r, g, b), 1.0) if not inv else None
        if not sn:
            # a tinted dark: its own token, named by its value, light-flipped by the generator
            hx = '%02x%02x%02x' % (int(r), int(g), int(b))
            used['tinted'].add(hx)
            stats['tinted dark -> --d-<hex>'] += 1
            if a >= 1:
                return f'rgb(var(--d-{hx}-rgb))'
            return f'rgba(var(--d-{hx}-rgb), {round(a, 3):g})'
        _, fam, rgb = sn
        # dark text (it sits on a light fill in dark): its own ramp, which turns light in light
        name = f'{"i" if inv else ""}{fam}{rgb[0]}'
        used['inv' if inv else 'ramp'].add(name)
        stats['dark neutral -> ramp'] += 1
        if a >= 1:
            return f'rgb(var(--{name}-rgb))'
        return f'rgba(var(--{name}-rgb), {round(a, 3):g})'

    return ANY_LIT.sub(rep, value)


ACC = [
    (re.compile(r'rgb\(\s*var\(\s*--accent-light-rgb\s*\)\s*\)|var\(\s*--accent-light\s*\)'), 'var(--accent-light-ink)'),
    (re.compile(r'rgb\(\s*var\(\s*--accent-neon-rgb\s*\)\s*\)'), 'var(--accent-neon-ink)'),
    (re.compile(r'rgb\(\s*var\(\s*--accent-rgb\s*\)\s*\)|var\(\s*--accent(?:-color)?\s*\)'), 'var(--accent-ink)'),
]
ACC_A = re.compile(r'rgba\(\s*var\(\s*--accent(-light|-neon)?-rgb\s*\)\s*,\s*([\d.]+)\s*\)')


def convert_light_text(prop, value, on_color):
    """Map off-white / pale-gray text literals to theme foreground tokens."""
    if on_color:
        return value
    if prop not in COLORP and white_family_for(prop) != 'fg':
        return value

    def rep(m):
        raw = m.group(0)
        key = raw.lower().replace(' ', '')
        if key in STATUS:
            return raw
        c = parse(raw)
        if not c:
            return raw
        r, g, b, a = c
        if (r, g, b) in ((255, 255, 255), (0, 0, 0)):
            return raw
        hi, lo = max(r, g, b), min(r, g, b)
        l = (hi + lo) / 510.0
        chroma = hi - lo
        if l < 0.72 or chroma > 42:
            return raw
        if a < 1.0:
            stats['near-white text (alpha) -> fg'] += 1
            return tok('fg', a)
        if l >= 0.86:
            stats['near-white text -> --text-1'] += 1
            return 'var(--text-1)'
        stats['pale-gray text -> --text-2'] += 1
        return 'var(--text-2)'

    return ANY_LIT.sub(rep, value)


def convert_accent(prop, value, on_color):
    if prop not in COLORP or on_color:
        return value
    for rx, new in ACC:
        value, n = rx.subn(new, value)
        stats['accent text -> ink'] += n

    def ra(m):
        a = float(m.group(2))
        if a < 0.5:
            return m.group(0)
        stats['accent text (alpha) -> ink'] += 1
        return f'rgba(var(--accent{m.group(1) or ""}-ink-rgb), {m.group(2)})'

    return ACC_A.sub(ra, value)


def process_block(selector, body):
    decls = [(m.group(3).lower(), m.group(5)) for m in DECL.finditer(body)]
    bg = ' '.join(v for p, v in decls if p in BGP)
    on_color = bool(MEDIA_SEL.search(selector)) or bool(ONCOLOR_BG.search(bg)) or chromatic_strong(bg)
    if on_color:
        stats['blocks on colour/media'] += 1
    colors = ' '.join(v for p, v in decls if p in COLORP)
    clip_text = any(p in ('background-clip', '-webkit-background-clip') and 'text' in v for p, v in decls)
    # an inverted control: a white (or near-white) fill with dark text on it
    white_fill = re.search(r'#fff(?:fff)?\b|(?<![\w-])white(?![\w-])|rgba?\(\s*255\s*,\s*255\s*,\s*255\s*(?:,\s*(?:0?\.(?:8[5-9]|9\d*)|1(?:\.0+)?)\s*)?\)|var\(\s*--white-a(?:9\d|85)\s*\)', bg)
    dark_text = bool(BLACK_LIT.search(colors)) or any(
        (lambda c: c and max(c[:3]) < 70)(parse(m)) for m in ANY_LIT.findall(colors))
    inverse = bool(white_fill) and dark_text and not on_color
    if inverse:
        stats['inverse blocks (white fill, dark text)'] += 1

    def rep(m):
        pre, ws, prop, colon, value = m.groups()
        p = prop.lower()
        if p.startswith('--') and white_family_for(p) is None and black_family_for(p, value) is None:
            return m.group(0)
        v = value
        if inverse and (p in BGP or is_border(p)):
            def inv_bg(a):
                stats['inverse fill'] += 1
                return 'var(--inverse-bg)' if a >= 1 else f'rgba(var(--inverse-bg-rgb), {round(a, 3):g})'
            v = WHITE_LIT.sub(lambda m: inv_bg(alpha_of(m.group(1) or m.group(2))), v)
            v = WHITE_TOK.sub(lambda m: inv_bg(int(m.group(1)) / 100), v)
            return f'{pre}{ws}{prop}{colon}{v}'
        if inverse and p in COLORP:
            v, n = BLACK_LIT.subn('var(--inverse-fg)', v)
            stats['inverse text'] += n
            v = convert_neutrals(p, v, inv=True)
            return f'{pre}{ws}{prop}{colon}{v}'
        if clip_text and p in BGP:
            v = convert_white('color', v, on_color)
            return f'{pre}{ws}{prop}{colon}{v}'
        v = convert_white(p, v, on_color)
        v = convert_light_text(p, v, on_color)
        v = convert_black(p, v)
        if p not in COLORP:
            v = convert_neutrals(p, v)
        else:
            def st(m):
                k = m.group(0).lower()
                if k in STATUS:
                    stats['status literal -> token'] += 1
                    return STATUS[k]
                return m.group(0)
            v = re.sub(r'#[0-9a-fA-F]{6}\b', st, v)
        v = convert_accent(p, v, on_color)
        return f'{pre}{ws}{prop}{colon}{v}'

    return DECL.sub(rep, body)


LEAF = re.compile(r'([^{}]*)\{([^{}]*)\}')


def process_css(text):
    # protect comments
    comments = []

    def stash(m):
        comments.append(m.group(0))
        return f'/*@@{len(comments) - 1}@@*/'

    t = re.sub(r'/\*.*?\*/', stash, text, flags=re.S)

    def leaf(m):
        sel, body = m.group(1), m.group(2)
        if re.search(r'@keyframes|^\s*(from|to|\d+%)', sel.strip().split('\n')[-1]):
            pass
        return f'{sel}{{{process_block(sel, body)}}}'

    t = LEAF.sub(leaf, t)
    return re.sub(r'/\*@@(\d+)@@\*/', lambda m: comments[int(m.group(1))], t)


files = []
for base in ('static', 'src'):
    for dp, dn, fn in os.walk(base):
        dn[:] = [d for d in dn if d not in ('dist', 'node_modules')]
        for f in fn:
            if f.endswith('.css') and f not in ('tokens.css', 'sidebar-weather.css'):
                files.append(os.path.join(dp, f))

changed = 0
for f in sorted(files):
    raw = open(f, encoding='utf-8', newline='').read()
    new = process_css(raw)
    if new != raw:
        changed += 1
        if not DRY:
            open(f, 'w', encoding='utf-8', newline='').write(new)

json.dump({k: sorted(v) for k, v in used.items()}, open(_prev, 'w'),
          indent=1)
print(json.dumps(dict(stats.most_common()), indent=1))
print('files changed', changed, 'of', len(files))
print({k: len(v) for k, v in used.items()})
