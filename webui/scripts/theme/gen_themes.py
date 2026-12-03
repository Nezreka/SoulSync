"""Generate the theme token blocks in webui/static/tokens.css.

Reads used.json (the role ramps and neutral ramps the codemod emitted) and
writes everything between the THEMES markers in tokens.css:

  :root, .tone-dark islands   dark values (exactly the literals they replaced)
  [data-theme=light]          light values
  [data-theme=oled]           true black: neutral ramp pushed down
  [data-theme=dim]            soft slate: neutral ramp lifted and cooled

usage: python3 gen_themes.py <webui dir>
"""
import json, os, re, sys

sys.path.insert(0, os.path.dirname(__file__))
from colorlib import contrast, over, OFFSETS  # noqa: E402

WEBUI = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
used = json.load(open(os.path.join(HERE, 'used.json')))

# also cover every step of the old --white-a / --black-a ramps
for k in ['02', '03', '04', '05', '06', '07', '08', '09', '10', '12', '14', '15', '16', '18', '20', '24', '25', '30',
          '35', '40', '45', '50', '55', '60', '65', '70', '75', '80', '85', '90']:
    for fam in ('fg', 'line', 'elev'):
        if k not in used.setdefault(fam, []):
            used[fam].append(k)


def a_of(k):
    return 1.0 if k == '100' else float('0.' + k)


def fmt(a):
    return f'{round(a, 3):g}'


INK = (17, 20, 27)          # light theme text
INK_S = '17, 20, 27'
CANVAS = (242, 243, 245)    # light page
SHADOW_S = '16, 24, 40'     # light shadows: cool, soft


# ── light role ramps ──
def fg_light(a):     # text and icons need more weight on white
    return min(1.0, a + (1 - a) * a * 0.9)


def line_light(a):   # hairlines read a touch stronger on white
    return min(1.0, a * 1.15)


def elev_light(a):   # dark lifts by adding white; light lifts to white surfaces
    return min(1.0, 0.3 + a * 9) if a > 0 else 0


def shadow_light(a):
    return a * 0.42


def well_light(a):
    return a * 0.16


# ── neutral ramps: dark grey level -> theme ──
def ramp_light(level, cool):
    if level <= 13:
        c = CANVAS
    elif level <= 34:
        c = (255, 255, 255)
    elif level <= 48:
        c = (236, 238, 241)
    else:
        c = (226, 228, 232)
    if cool:
        c = (c[0] - 2, c[1] - 1, c[2])
    return c


def ramp_oled(level, cool):
    v = round(level * 0.35) if level <= 20 else level - 12
    return (v, v, v + (3 if cool else 0))


def ramp_dim(level, cool):
    v = level * 0.85
    return (round(v + 18), round(v + 23), round(v + 33 + (3 if cool else 0)))


def ramp_dark(name):
    fam, lvl = name[0], int(name[1:])
    return (lvl, lvl, lvl + OFFSETS[fam])


def rgb(c):
    return ', '.join(str(int(round(x))) for x in c)


ramps = sorted(used['ramp'], key=lambda n: (n[0], int(n[1:])))


def role_block(white_rgb, fg, line, elev, shadow_rgb, shadow, well_rgb, well, tshadow):
    out = []
    for k in sorted(used['fg'], key=a_of):
        out.append(f'--fg-a{k}: rgba({white_rgb}, {fmt(fg(a_of(k)))});')
    for k in sorted(used['line'], key=a_of):
        out.append(f'--line-a{k}: rgba({white_rgb}, {fmt(line(a_of(k)))});')
    for k in sorted(used['elev'], key=a_of):
        out.append(f'--elev-a{k}: rgba({elev[0]}, {fmt(elev[1](a_of(k)))});')
    for k in sorted(used['shadow'], key=a_of):
        out.append(f'--shadow-a{k}: rgba({shadow_rgb}, {fmt(shadow(a_of(k)))});')
    for k in sorted(used['well'], key=a_of):
        out.append(f'--well-a{k}: rgba({well_rgb}, {fmt(well(a_of(k)))});')
    for k in sorted(used['tshadow'], key=a_of):
        out.append(f'--tshadow-a{k}: rgba(0, 0, 0, {fmt(tshadow(a_of(k)))});')
    return out


ident = lambda a: a  # noqa: E731

DARK_ROLES = role_block('255, 255, 255', ident, ident, ('255, 255, 255', ident), '0, 0, 0', ident, '0, 0, 0', ident,
                        ident)
LIGHT_ROLES = role_block(INK_S, fg_light, line_light, ('255, 255, 255', elev_light), SHADOW_S, shadow_light, INK_S,
                         well_light, lambda a: 0)

DARK_SEMANTIC = [
    # the player's own layer (player.module.css .app) re-resolved inside an island
    '--pl-ink-rgb: 7, 7, 10;', '--pl-raise-rgb: 20, 20, 28;', '--pl-bg: rgba(var(--pl-ink-rgb), 1);',
    '--pl-panel: rgba(var(--pl-raise-rgb), 0.72);', '--pl-panel-solid: rgba(var(--pl-raise-rgb), 1);',
    '--pl-line: var(--line-a08);', '--pl-text: var(--text-1);', '--pl-text-2: var(--fg-a70);',
    '--pl-text-3: var(--fg-a50);',
    '--fg-rgb: 255, 255, 255;',
    '--text-1: #fff;', '--text-2: var(--white-a70);', '--text-3: var(--white-a50);',
    '--text-primary: #fff;', '--text-secondary: #9aa0aa;', '--text-muted: var(--white-a50);',
    '--text-bright-rgb: 244, 245, 247;', '--text-bright: #f4f5f7;', '--text-soft: #b3b3b3;',
    '--surface-1: var(--white-a03);', '--surface-2: var(--white-a05);', '--surface-3: var(--white-a08);',
    '--line: var(--white-a08);', '--line-strong: var(--white-a12);',
    '--bg-primary: #0b0b0f;', '--bg-secondary: #1e1e2e;',
    '--bg-surface: #121212;', '--bg-raised: #1a1a1a;', '--bg-raised-2: #2a2a2a;',
    '--sa-panel: #101017;', '--sa-panel-deep: #0b0b10;', '--sa-card: #15151d;', '--sa-card-raised: #191922;',
    '--sa-sheet: #0e0e14;', '--sa-well: #07070b;', '--sa-text: #eef1f7;', '--help-sheet: #13131a;',
    # accent as text/icon colour: the accent itself on dark
    '--accent-ink-rgb: var(--accent-rgb);', '--accent-light-ink-rgb: var(--accent-light-rgb);',
    '--accent-neon-ink-rgb: var(--accent-neon-rgb);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #ef4444;', '--danger-light: #f87171;', '--warning: #fbbf24;', '--success: #4ade80;',
    '--info: #38bdf8;', '--danger-soft: #ff6b6b;', '--warning-strong: #f59e0b;', '--success-strong: #22c55e;',
    '--gold: #f5b942;', '--hires: #d9f99d;',
]

LIGHT_SEMANTIC = [
    f'--fg-rgb: {INK_S};',
    '--text-1: #11141b;', f'--text-2: rgba({INK_S}, 0.74);', f'--text-3: rgba({INK_S}, 0.6);',
    '--text-primary: #11141b;', '--text-secondary: #5b616d;', f'--text-muted: rgba({INK_S}, 0.6);',
    f'--text-bright-rgb: {INK_S};', '--text-bright: #11141b;', '--text-soft: #555b66;',
    '--surface-1: #ffffff;', '--surface-2: #ffffff;', '--surface-3: #eef0f3;',
    f'--line: rgba({INK_S}, 0.09);', f'--line-strong: rgba({INK_S}, 0.14);',
    '--bg-primary: #f2f3f5;', '--bg-secondary: #ffffff;',
    '--bg-surface: #f7f8fa;', '--bg-raised: #ffffff;', '--bg-raised-2: #eceef1;',
    '--sa-panel: #ffffff;', '--sa-panel-deep: #f4f5f7;', '--sa-card: #ffffff;', '--sa-card-raised: #f7f8fa;',
    '--sa-sheet: #ffffff;', '--sa-well: #eef0f3;', '--sa-text: #11141b;', '--help-sheet: #ffffff;',
    # set by init.js applyAccentColor: the accent darkened until it reads on white (4.5:1)
    '--accent-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-light-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-neon-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #dc2626;', '--danger-light: #b91c1c;', '--warning: #b45309;', '--success: #15803d;',
    '--info: #0369a1;', '--danger-soft: #dc2626;', '--warning-strong: #b45309;', '--success-strong: #15803d;',
    '--gold: #a16207;', '--hires: #4d7c0f;',
    'color-scheme: light;',
]


# ── the player palette (--pl-<hex>): navies follow the neutral mapping ──
tokens_css = open(os.path.join(WEBUI, 'static/tokens.css'), encoding='utf-8').read()
pl = re.findall(r'--pl-([0-9a-f]{6})-rgb:\s*(\d+), (\d+), (\d+);', tokens_css.split('/* @@THEMES-START@@ */')[0])


def pl_light(r, g, b):
    import colorsys
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    if l < 0.2 and s < 0.6:                       # navy surfaces
        lvl = (r + g + b) / 3
        return ramp_light(lvl, True)
    if l > 0.82:                                  # pale text colours
        return INK if s < 0.4 else colorsys_dark(h, s)
    if l < 0.35:                                  # deep reds (theatre curtain): keep
        return (r, g, b)
    return colorsys_dark(h, s)                    # bright accents: deepen for white


def colorsys_dark(h, s):
    import colorsys
    for l in [x / 100 for x in range(60, 10, -2)]:
        c = tuple(v * 255 for v in colorsys.hls_to_rgb(h, l, min(1, s)))
        if contrast(c, (255, 255, 255)) >= 4.5:
            return c
    return INK


def pl_block(fn):
    return [f'--pl-{hx}-rgb: {rgb(fn(int(r), int(g), int(b)))};' for hx, r, g, b in pl]


PL_LIGHT = pl_block(pl_light)


def ramp_block(fn):
    return [f'--{n}-rgb: {rgb(fn(int(n[1:]), n[0] != "n"))};' for n in ramps]


RAMP_DARK = [f'--{n}-rgb: {rgb(ramp_dark(n))};' for n in ramps]
import colorsys as _cs
tinted = sorted(used.get('tinted', []))


def _hls(hx):
    r, g, b = (int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return _cs.rgb_to_hls(r, g, b)


def _rgb(h, l, s):
    return tuple(v * 255 for v in _cs.hls_to_rgb(h, max(0, min(1, l)), max(0, min(1, s))))


def tint_light(hx):
    h, l, s = _hls(hx)
    return _rgb(h, 0.985 - l * 0.5, min(s, 0.6) * 0.55)


def tint_oled(hx):
    h, l, s = _hls(hx)
    return _rgb(h, l * 0.55, s)


def tint_dim(hx):
    h, l, s = _hls(hx)
    return _rgb(h, l * 0.8 + 0.1, min(s, 0.5) * 0.7 + 0.08)


def tint_block(fn):
    return [f'--d-{hx}-rgb: {rgb(fn(hx))};' for hx in tinted]


TINT_DARK = [f'--d-{hx}-rgb: {int(hx[0:2], 16)}, {int(hx[2:4], 16)}, {int(hx[4:6], 16)};' for hx in tinted]
inv = sorted(used.get('inv', []))
INV_DARK = [f'--{n}-rgb: {rgb(ramp_dark(n[1:]))};' for n in inv] + [
    '--inverse-bg-rgb: 255, 255, 255;', '--inverse-bg: #fff;', '--inverse-fg: #000;']
INV_LIGHT = [f'--{n}-rgb: 255, 255, 255;' for n in inv] + [
    f'--inverse-bg-rgb: {INK_S};', '--inverse-bg: #11141b;', '--inverse-fg: #fff;']


def block(sel, lines, indent='    '):
    return sel + ' {\n' + '\n'.join(indent + l for l in lines) + '\n}\n'


ISLAND_SELECTORS = [l.strip() for l in open(os.path.join(HERE, 'islands.txt')) if l.strip() and not l.startswith('#')]
ISLAND = ',\n'.join(f':root[data-theme] {x}' for x in ['.tone-dark', '[data-tone="dark"]'] + ISLAND_SELECTORS)

out = []
out.append('/* ── THEMES (generated by scrap/light-mode/tools/gen_themes.py; edit the generator) ──\n'
           '   Role tokens, picked by what a colour is for, not what it looks like:\n'
           '     --fg-aNN     text and icons            --line-aNN    hairlines and rings\n'
           '     --elev-aNN   lifted surfaces           --well-aNN    recessed wells\n'
           '     --shadow-aNN drop shadows              --tshadow-aNN text shadows\n'
           '     --nNN-rgb / --cNN-rgb  the dark neutral (and cool) surface ramps, by grey level\n'
           '     --accent-ink  the accent as text or an icon (darkened on light)\n'
           '   In dark each equals the literal it replaced. A .tone-dark / [data-tone=dark] element\n'
           '   (artwork overlays, the theatre player) keeps the dark set in any theme. */\n')
out.append(block(':root,\n' + ISLAND, DARK_SEMANTIC + DARK_ROLES + RAMP_DARK + INV_DARK + TINT_DARK))
out.append(block(':root[data-theme="light"]', LIGHT_SEMANTIC + LIGHT_ROLES + ramp_block(ramp_light) + INV_LIGHT + PL_LIGHT + tint_block(tint_light)))
out.append(block(':root[data-theme="oled"]', ramp_block(ramp_oled) + tint_block(tint_oled) + [
    '--bg-primary: #000;', '--bg-surface: #050505;', '--bg-raised: #0e0e0e;', '--bg-raised-2: #1c1c1c;',
    '--bg-secondary: #101014;', '--sa-panel: #050507;', '--sa-panel-deep: #000;', '--sa-card: #0b0b0f;',
    '--sa-card-raised: #111116;', '--sa-sheet: #050507;', '--sa-well: #000;', '--help-sheet: #08080b;']))
out.append(block(':root[data-theme="dim"]', ramp_block(ramp_dim) + tint_block(tint_dim) + [
    '--bg-primary: #1b1f29;', '--bg-surface: #212634;', '--bg-raised: #272d3b;', '--bg-raised-2: #343b4b;',
    '--bg-secondary: #2a3040;', '--sa-panel: #232837;', '--sa-panel-deep: #1d2230;', '--sa-card: #2a3040;',
    '--sa-card-raised: #2f3646;', '--sa-sheet: #222736;', '--sa-well: #191d27;', '--help-sheet: #262b3a;',
    '--text-secondary: #a3abbb;', '--text-soft: #b9c0cc;']))

text = '\n'.join(out)
START, END = '/* @@THEMES-START@@ */', '/* @@THEMES-END@@ */'
if START in tokens_css:
    tokens_css = re.sub(re.escape(START) + r'.*?' + re.escape(END), START + '\n' + text + END, tokens_css, flags=re.S)
else:
    # after the main :root block, before the keyframes
    marker = '/* ── Shared keyframes'
    tokens_css = tokens_css.replace(marker, START + '\n' + text + END + '\n\n' + marker, 1)
open(os.path.join(WEBUI, 'static/tokens.css'), 'w', encoding='utf-8', newline='\r\n').write(tokens_css)

# contrast report for the light theme
W = (255, 255, 255)
for name, a in [('text-2', 0.74), ('text-3', 0.6), ('fg-a50', fg_light(0.5)), ('fg-a40', fg_light(0.4))]:
    c = over(INK, a, W)
    print(f'light {name}: alpha {a:.2f} on white {contrast(c, W):.2f}, on canvas {contrast(over(INK, a, CANVAS), CANVAS):.2f}')
print('ramps', len(ramps), 'player tokens', len(pl))
