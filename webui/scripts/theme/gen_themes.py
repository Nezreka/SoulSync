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


def ramp_nord(level, cool):
    v = level * 0.78
    return (round(v + 30), round(v + 36), round(v + 47 + (3 if cool else 0)))


def ramp_forest(level, cool):
    v = level * 0.82
    return (round(v + 8), round(v + 17), round(v + 12 + (2 if cool else 0)))


def ramp_synthwave(level, cool):
    v = level * 0.84
    return (round(v + 16), round(v + 9), round(v + 31 + (4 if cool else 0)))


def ramp_terminal(level, cool):
    v = level * 0.72
    return (round(v * 0.6 + 3), round(v * 1.05 + 10), round(v * 0.65 + 4))


def ramp_catppuccin(level, cool):
    v = level * 0.85
    return (round(v + 24), round(v + 24), round(v + 38 + (4 if cool else 0)))


def ramp_high_contrast(level, cool):
    if level <= 16:
        return (0, 0, 0)
    if level <= 36:
        return (10, 10, 14)
    return (24, 24, 30)


def ramp_amber(level, cool):
    v = level * 0.72
    return (round(v * 1.05 + 11), round(v * 0.78 + 7), round(v * 0.38 + 3))


BRUTAL_INK = (0, 0, 0)
BRUTAL_INK_S = '0, 0, 0'
BRUTAL_CANVAS = (247, 244, 234)
BRUTAL_CARD = (255, 255, 255)


def ramp_brutalist(level, cool):
    if level <= 13:
        return BRUTAL_CANVAS
    if level <= 34:
        return BRUTAL_CARD
    if level <= 48:
        return (238, 233, 218)
    return (226, 220, 202)


AERO_INK = (13, 35, 58)
AERO_INK_S = '13, 35, 58'
AERO_CANVAS = (223, 242, 255)
AERO_CARD = (248, 253, 255)
AERO_SHADOW_S = '12, 74, 110'


def ramp_aero(level, cool):
    if level <= 13:
        return AERO_CANVAS
    if level <= 34:
        return AERO_CARD
    if level <= 48:
        return (212, 235, 250)
    return (196, 226, 246)


GB_INK = (15, 56, 15)
GB_INK_S = '15, 56, 15'
GB_CANVAS = (196, 207, 161)
GB_CARD = (211, 221, 179)


def ramp_gameboy(level, cool):
    if level <= 13:
        return GB_CANVAS
    if level <= 34:
        return GB_CARD
    if level <= 48:
        return (180, 194, 142)
    return (164, 180, 124)


PAPER_INK = (34, 27, 20)
PAPER_INK_S = '34, 27, 20'
PAPER_CANVAS = (243, 236, 224)
PAPER_CARD = (251, 248, 242)
PAPER_SHADOW_S = '45, 32, 18'


def ramp_paper(level, cool):
    if level <= 13:
        c = PAPER_CANVAS
    elif level <= 34:
        c = PAPER_CARD
    elif level <= 48:
        c = (234, 225, 210)
    else:
        c = (223, 213, 196)
    if cool:
        c = (c[0] - 2, c[1] - 2, c[2] - 1)
    return c


RETRO_INK = (0, 0, 0)
RETRO_INK_S = '0, 0, 0'
RETRO_CANVAS = (198, 198, 198)
RETRO_CARD = (223, 223, 223)
RETRO_SHADOW_S = '0, 0, 0'


def ramp_retro(level, cool):
    if level <= 13:
        c = RETRO_CANVAS
    elif level <= 34:
        c = RETRO_CARD
    elif level <= 48:
        c = (210, 210, 210)
    else:
        c = (188, 188, 188)
    return c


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
PAPER_ROLES = role_block(PAPER_INK_S, fg_light, line_light, ('251, 248, 242', elev_light), PAPER_SHADOW_S, shadow_light,
                         PAPER_INK_S, well_light, lambda a: 0)
RETRO_ROLES = role_block(RETRO_INK_S, fg_light, lambda a: min(1.0, a * 1.4), ('255, 255, 255', elev_light),
                         RETRO_SHADOW_S, lambda a: a * 0.25, RETRO_INK_S, lambda a: a * 0.14, lambda a: 0)
TERM_ROLES = role_block('167, 243, 208', lambda a: min(1.0, a * 1.15), ident, ('134, 239, 172', ident), '0, 0, 0', ident,
                        '0, 0, 0', ident, ident)
AMBER_ROLES = role_block('253, 230, 138', lambda a: min(1.0, a * 1.15), ident, ('251, 191, 36', ident), '0, 0, 0', ident,
                         '0, 0, 0', ident, ident)
HC_ROLES = role_block('255, 255, 255', lambda a: min(1.0, a * 1.35), lambda a: min(1.0, a * 2.2),
                      ('255, 255, 255', ident), '0, 0, 0', ident, '0, 0, 0', ident, ident)
BRUTAL_ROLES = role_block(BRUTAL_INK_S, fg_light, lambda a: min(1.0, a * 1.8), ('255, 255, 255', elev_light),
                          BRUTAL_INK_S, lambda a: a * 0.45, BRUTAL_INK_S, well_light, lambda a: 0)
AERO_ROLES = role_block(AERO_INK_S, fg_light, line_light, ('255, 255, 255', elev_light), AERO_SHADOW_S, shadow_light,
                        AERO_INK_S, well_light, lambda a: 0)
GB_ROLES = role_block(GB_INK_S, lambda a: min(1.0, a + (1 - a) * a * 1.1), lambda a: min(1.0, a * 1.6),
                      ('224, 232, 196', elev_light), GB_INK_S, lambda a: a * 0.25, GB_INK_S, lambda a: a * 0.14,
                      lambda a: 0)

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
    '--danger: #f87171;', '--danger-light: #fca5a5;', '--warning: #fbbf24;', '--success: #4ade80;',
    '--info: #38bdf8;', '--danger-soft: #ff6b6b;', '--warning-strong: #f59e0b;', '--success-strong: #22c55e;',
    '--gold: #f5b942;', '--hires: #d9f99d;',
    # a logo that writes its name in white (plex): dark letters on a light page
    '--white-logo: none;',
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
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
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


def tint_nord(hx):
    h, l, s = _hls(hx)
    return _rgb(0.61, l * 0.72 + 0.16, min(s, 0.45) * 0.5 + 0.16)


def tint_forest(hx):
    h, l, s = _hls(hx)
    return _rgb(0.40, l * 0.72 + 0.08, min(s, 0.45) * 0.5 + 0.18)


def tint_synthwave(hx):
    h, l, s = _hls(hx)
    return _rgb(0.75, l * 0.72 + 0.11, min(s, 0.55) * 0.55 + 0.28)


def tint_terminal(hx):
    h, l, s = _hls(hx)
    return _rgb(0.38, l * 0.62 + 0.05, 0.34)


def tint_paper(hx):
    h, l, s = _hls(hx)
    return _rgb(0.10, 0.96 - l * 0.38, min(s, 0.45) * 0.35 + 0.18)


def tint_retro(hx):
    _, l, _ = _hls(hx)
    v = round(232 - l * 70)
    return (v, v, v)


def tint_catppuccin(hx):
    h, l, s = _hls(hx)
    return _rgb(0.67, l * 0.78 + 0.12, min(s, 0.45) * 0.5 + 0.18)


def tint_high_contrast(hx):
    _, l, _ = _hls(hx)
    v = round(l * 45)
    return (v, v, v)


def tint_amber(hx):
    _, l, _ = _hls(hx)
    return _rgb(0.09, l * 0.62 + 0.05, 0.42)


def tint_brutalist(hx):
    _, l, _ = _hls(hx)
    return _rgb(0.12, 0.97 - l * 0.32, 0.26)


def tint_aero(hx):
    _, l, _ = _hls(hx)
    return _rgb(0.56, 0.95 - l * 0.34, 0.55)


def tint_gameboy(hx):
    _, l, _ = _hls(hx)
    return _rgb(0.22, 0.84 - l * 0.30, 0.32)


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
out.append('/* == THEMES (generated by webui/scripts/theme/gen_themes.py; edit the generator) ==\n'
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
out.append(block(':root[data-theme="nord"]', ramp_block(ramp_nord) + tint_block(tint_nord) + [
    '--bg-primary: #222731;', '--bg-surface: #272d38;', '--bg-raised: #2d3442;', '--bg-raised-2: #3b4252;',
    '--bg-secondary: #313846;', '--sa-panel: #282e3a;', '--sa-panel-deep: #222731;', '--sa-card: #2d3442;',
    '--sa-card-raised: #353c4c;', '--sa-sheet: #272d38;', '--sa-well: #1d222b;', '--help-sheet: #2b313e;',
    '--text-1: #eceff4;', '--text-primary: #eceff4;', '--text-bright: #eceff4;',
    '--text-3: rgba(236, 239, 244, 0.62);', '--fg-a50: rgba(236, 239, 244, 0.62);',
    '--text-secondary: #aebbd0;', '--text-soft: #d8dee9;',
    '--info: #88c0d0;', '--success: #a3be8c;', '--warning: #ebcb8b;', '--danger: #fca5a5;']))
out.append(block(':root[data-theme="forest"]', ramp_block(ramp_forest) + tint_block(tint_forest) + [
    '--bg-primary: #0c1410;', '--bg-surface: #111c16;', '--bg-raised: #18261e;', '--bg-raised-2: #23362b;',
    '--bg-secondary: #1b2b22;', '--sa-panel: #121e17;', '--sa-panel-deep: #0c1410;', '--sa-card: #18261e;',
    '--sa-card-raised: #1f3026;', '--sa-sheet: #101a14;', '--sa-well: #09100c;', '--help-sheet: #14211a;',
    '--text-1: #edf7f0;', '--text-primary: #edf7f0;', '--text-bright: #edf7f0;',
    '--text-secondary: #9bb8a5;', '--text-soft: #c5d9cc;']))
out.append(block(':root[data-theme="synthwave"]', ramp_block(ramp_synthwave) + tint_block(tint_synthwave) + [
    '--bg-primary: #10091f;', '--bg-surface: #160d2b;', '--bg-raised: #20143d;', '--bg-raised-2: #2d1e54;',
    '--bg-secondary: #241744;', '--sa-panel: #180f2e;', '--sa-panel-deep: #10091f;', '--sa-card: #21153e;',
    '--sa-card-raised: #291b4c;', '--sa-sheet: #150c28;', '--sa-well: #0b0617;', '--help-sheet: #1b1133;',
    '--text-1: #f7f0ff;', '--text-primary: #f7f0ff;', '--text-bright: #f7f0ff;',
    '--text-secondary: #bda8de;', '--text-soft: #dacaf2;',
    '--info: #67e8f9;', '--warning: #fcd34d;', '--danger: #fb7185;']))
out.append(block(':root[data-theme="terminal"]', TERM_ROLES + ramp_block(ramp_terminal) + tint_block(tint_terminal) + [
    '--fg-rgb: 167, 243, 208;',
    '--bg-primary: #050b06;', '--bg-surface: #09130b;', '--bg-raised: #0f1f12;', '--bg-raised-2: #17301b;',
    '--bg-secondary: #122416;', '--sa-panel: #0a150c;', '--sa-panel-deep: #050b06;', '--sa-card: #0f1f12;',
    '--sa-card-raised: #142818;', '--sa-sheet: #08110a;', '--sa-well: #030704;', '--help-sheet: #0c190e;',
    '--text-1: #bbf7d0;', '--text-2: rgba(167, 243, 208, 0.78);', '--text-3: rgba(167, 243, 208, 0.62);',
    '--text-primary: #bbf7d0;', '--text-secondary: #6ee7b7;', '--text-muted: rgba(167, 243, 208, 0.62);',
    '--text-bright-rgb: 187, 247, 208;', '--text-bright: #bbf7d0;', '--text-soft: #86efac;',
    '--line: rgba(134, 239, 172, 0.14);', '--line-strong: rgba(134, 239, 172, 0.24);',
    '--surface-1: rgba(134, 239, 172, 0.04);', '--surface-2: rgba(134, 239, 172, 0.07);',
    '--surface-3: rgba(134, 239, 172, 0.11);',
    '--sa-text: #bbf7d0;']))
PAPER_SEMANTIC = [
    f'--fg-rgb: {PAPER_INK_S};',
    '--text-1: #221b14;', f'--text-2: rgba({PAPER_INK_S}, 0.76);', f'--text-3: rgba({PAPER_INK_S}, 0.62);',
    '--text-primary: #221b14;', '--text-secondary: #5c5144;', f'--text-muted: rgba({PAPER_INK_S}, 0.62);',
    f'--text-bright-rgb: {PAPER_INK_S};', '--text-bright: #221b14;', '--text-soft: #574c3f;',
    '--surface-1: #fbf8f2;', '--surface-2: #fbf8f2;', '--surface-3: #ece4d6;',
    f'--line: rgba({PAPER_INK_S}, 0.11);', f'--line-strong: rgba({PAPER_INK_S}, 0.18);',
    '--bg-primary: #f3ece0;', '--bg-secondary: #fbf8f2;',
    '--bg-surface: #f7f2e8;', '--bg-raised: #fbf8f2;', '--bg-raised-2: #e8dfd0;',
    '--sa-panel: #fbf8f2;', '--sa-panel-deep: #f0e8da;', '--sa-card: #fbf8f2;', '--sa-card-raised: #f7f2e8;',
    '--sa-sheet: #fbf8f2;', '--sa-well: #ebe2d3;', '--sa-text: #221b14;', '--help-sheet: #fbf8f2;',
    '--accent-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-light-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-neon-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #dc2626;', '--danger-light: #b91c1c;', '--warning: #b45309;', '--success: #15803d;',
    '--info: #0369a1;', '--danger-soft: #dc2626;', '--warning-strong: #b45309;', '--success-strong: #15803d;',
    '--gold: #a16207;', '--hires: #4d7c0f;',
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
]
INV_PAPER = [f'--{n}-rgb: 251, 248, 242;' for n in inv] + [
    f'--inverse-bg-rgb: {PAPER_INK_S};', '--inverse-bg: #221b14;', '--inverse-fg: #fbf8f2;']
out.append(block(':root[data-theme="paper"]', PAPER_SEMANTIC + PAPER_ROLES + ramp_block(ramp_paper) + INV_PAPER + PL_LIGHT + tint_block(tint_paper)))
RETRO_SEMANTIC = [
    f'--fg-rgb: {RETRO_INK_S};',
    '--text-1: #000000;', f'--text-2: rgba({RETRO_INK_S}, 0.80);', f'--text-3: rgba({RETRO_INK_S}, 0.68);',
    '--text-primary: #000000;', '--text-secondary: #383838;', f'--text-muted: rgba({RETRO_INK_S}, 0.68);',
    f'--text-bright-rgb: {RETRO_INK_S};', '--text-bright: #000000;', '--text-soft: #2e2e2e;',
    '--surface-1: #dfdfdf;', '--surface-2: #e6e6e6;', '--surface-3: #c8c8c8;',
    f'--line: rgba({RETRO_INK_S}, 0.24);', f'--line-strong: rgba({RETRO_INK_S}, 0.42);',
    '--bg-primary: #c6c6c6;', '--bg-secondary: #dfdfdf;',
    '--bg-surface: #d4d4d4;', '--bg-raised: #dfdfdf;', '--bg-raised-2: #bdbdbd;',
    '--sa-panel: #dfdfdf;', '--sa-panel-deep: #c6c6c6;', '--sa-card: #e4e4e4;', '--sa-card-raised: #ececec;',
    '--sa-sheet: #dfdfdf;', '--sa-well: #ffffff;', '--sa-text: #000000;', '--help-sheet: #dfdfdf;',
    '--accent-ink-rgb: var(--accent-on-light-rgb, 0, 0, 128);',
    '--accent-light-ink-rgb: var(--accent-on-light-rgb, 0, 0, 128);',
    '--accent-neon-ink-rgb: var(--accent-on-light-rgb, 0, 0, 128);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #b91c1c;', '--danger-light: #991b1b;', '--warning: #92400e;', '--success: #166534;',
    '--info: #1d4ed8;', '--danger-soft: #b91c1c;', '--warning-strong: #92400e;', '--success-strong: #166534;',
    '--gold: #854d0e;', '--hires: #3f6212;',
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
]
INV_RETRO = [f'--{n}-rgb: 255, 255, 255;' for n in inv] + [
    '--inverse-bg-rgb: 0, 0, 128;', '--inverse-bg: #000080;', '--inverse-fg: #ffffff;']
out.append(block(':root[data-theme="retro"]', RETRO_SEMANTIC + RETRO_ROLES + ramp_block(ramp_retro) + INV_RETRO + PL_LIGHT + tint_block(tint_retro)))

out.append(block(':root[data-theme="catppuccin"]', ramp_block(ramp_catppuccin) + tint_block(tint_catppuccin) + [
    '--bg-primary: #181825;', '--bg-surface: #1e1e2e;', '--bg-raised: #26263a;', '--bg-raised-2: #313244;',
    '--bg-secondary: #2b2b40;', '--sa-panel: #1e1e2e;', '--sa-panel-deep: #181825;', '--sa-card: #26263a;',
    '--sa-card-raised: #313244;', '--sa-sheet: #1e1e2e;', '--sa-well: #11111b;', '--help-sheet: #232336;',
    '--text-1: #cdd6f4;', '--text-primary: #cdd6f4;', '--text-bright: #cdd6f4;',
    '--text-3: rgba(205, 214, 244, 0.62);', '--fg-a50: rgba(205, 214, 244, 0.62);',
    '--text-secondary: #a6adc8;', '--text-soft: #bac2de;',
    '--info: #89dceb;', '--success: #a6e3a1;', '--warning: #f9e2af;', '--danger: #f38ba8;']))

out.append(block(':root[data-theme="high-contrast"]', HC_ROLES + ramp_block(ramp_high_contrast) + tint_block(tint_high_contrast) + [
    '--bg-primary: #000000;', '--bg-surface: #000000;', '--bg-raised: #0a0a0e;', '--bg-raised-2: #181820;',
    '--bg-secondary: #0f0f14;', '--sa-panel: #000000;', '--sa-panel-deep: #000000;', '--sa-card: #0a0a0e;',
    '--sa-card-raised: #14141c;', '--sa-sheet: #000000;', '--sa-well: #000000;', '--help-sheet: #000000;',
    '--text-1: #ffffff;', '--text-2: #f0f0f0;', '--text-3: #d4d4d8;',
    '--text-primary: #ffffff;', '--text-secondary: #e4e4e7;', '--text-muted: #d4d4d8;',
    '--text-bright: #ffffff;', '--text-soft: #f4f4f5;',
    '--line: rgba(255, 255, 255, 0.45);', '--line-strong: rgba(255, 255, 255, 0.78);',
    '--info: #7dd3fc;', '--success: #86efac;', '--warning: #fde047;', '--danger: #fca5a5;']))

out.append(block(':root[data-theme="amber"]', AMBER_ROLES + ramp_block(ramp_amber) + tint_block(tint_amber) + [
    '--fg-rgb: 253, 230, 138;',
    '--bg-primary: #0b0804;', '--bg-surface: #120d06;', '--bg-raised: #1c1409;', '--bg-raised-2: #291d0d;',
    '--bg-secondary: #20160a;', '--sa-panel: #130e06;', '--sa-panel-deep: #0b0804;', '--sa-card: #1c1409;',
    '--sa-card-raised: #241a0b;', '--sa-sheet: #100b05;', '--sa-well: #070502;', '--help-sheet: #161007;',
    '--text-1: #fef08a;', '--text-2: rgba(253, 230, 138, 0.80);', '--text-3: rgba(253, 230, 138, 0.64);',
    '--text-primary: #fef08a;', '--text-secondary: #fcd34d;', '--text-muted: rgba(253, 230, 138, 0.64);',
    '--text-bright-rgb: 254, 240, 138;', '--text-bright: #fef08a;', '--text-soft: #fde68a;',
    '--line: rgba(251, 191, 36, 0.16);', '--line-strong: rgba(251, 191, 36, 0.28);',
    '--surface-1: rgba(251, 191, 36, 0.04);', '--surface-2: rgba(251, 191, 36, 0.08);',
    '--surface-3: rgba(251, 191, 36, 0.12);',
    '--sa-text: #fef08a;']))

BRUTAL_SEMANTIC = [
    f'--fg-rgb: {BRUTAL_INK_S};',
    '--text-1: #000000;', f'--text-2: rgba({BRUTAL_INK_S}, 0.80);', f'--text-3: rgba({BRUTAL_INK_S}, 0.65);',
    '--text-primary: #000000;', '--text-secondary: #333333;', f'--text-muted: rgba({BRUTAL_INK_S}, 0.65);',
    f'--text-bright-rgb: {BRUTAL_INK_S};', '--text-bright: #000000;', '--text-soft: #262626;',
    '--surface-1: #ffffff;', '--surface-2: #ffffff;', '--surface-3: #efe9d8;',
    '--line: rgba(0, 0, 0, 0.25);', '--line-strong: #000000;',
    '--bg-primary: #f7f4ea;', '--bg-secondary: #ffffff;',
    '--bg-surface: #faf8f1;', '--bg-raised: #ffffff;', '--bg-raised-2: #ece6d4;',
    '--sa-panel: #ffffff;', '--sa-panel-deep: #f4efe0;', '--sa-card: #ffffff;', '--sa-card-raised: #faf8f1;',
    '--sa-sheet: #ffffff;', '--sa-well: #efe9d8;', '--sa-text: #000000;', '--help-sheet: #ffffff;',
    '--accent-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-light-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-neon-ink-rgb: var(--accent-on-light-rgb, 21, 128, 61);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #dc2626;', '--danger-light: #b91c1c;', '--warning: #b45309;', '--success: #15803d;',
    '--info: #0369a1;', '--danger-soft: #dc2626;', '--warning-strong: #b45309;', '--success-strong: #15803d;',
    '--gold: #a16207;', '--hires: #4d7c0f;',
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
]
INV_BRUTAL = [f'--{n}-rgb: 255, 255, 255;' for n in inv] + [
    '--inverse-bg-rgb: 0, 0, 0;', '--inverse-bg: #000000;', '--inverse-fg: #ffffff;']
out.append(block(':root[data-theme="brutalist"]', BRUTAL_SEMANTIC + BRUTAL_ROLES + ramp_block(ramp_brutalist) + INV_BRUTAL + PL_LIGHT + tint_block(tint_brutalist)))

AERO_SEMANTIC = [
    f'--fg-rgb: {AERO_INK_S};',
    '--text-1: #0d233a;', f'--text-2: rgba({AERO_INK_S}, 0.78);', f'--text-3: rgba({AERO_INK_S}, 0.66);',
    '--text-primary: #0d233a;', '--text-secondary: #34526f;', f'--text-muted: rgba({AERO_INK_S}, 0.66);',
    f'--text-bright-rgb: {AERO_INK_S};', '--text-bright: #0d233a;', '--text-soft: #2c4a66;',
    '--surface-1: #f8fdff;', '--surface-2: #ffffff;', '--surface-3: #d9effc;',
    f'--line: rgba({AERO_INK_S}, 0.14);', f'--line-strong: rgba({AERO_INK_S}, 0.24);',
    '--bg-primary: #dff2ff;', '--bg-secondary: #f4fbff;',
    '--bg-surface: #ebf7ff;', '--bg-raised: #f8fdff;', '--bg-raised-2: #d2ecfc;',
    '--sa-panel: #f4fbff;', '--sa-panel-deep: #dff2ff;', '--sa-card: #f8fdff;', '--sa-card-raised: #ffffff;',
    '--sa-sheet: #f4fbff;', '--sa-well: #d9effc;', '--sa-text: #0d233a;', '--help-sheet: #f8fdff;',
    '--accent-ink-rgb: var(--accent-on-light-rgb, 3, 105, 161);',
    '--accent-light-ink-rgb: var(--accent-on-light-rgb, 3, 105, 161);',
    '--accent-neon-ink-rgb: var(--accent-on-light-rgb, 3, 105, 161);',
    '--accent-ink: rgb(var(--accent-ink-rgb));', '--accent-light-ink: rgb(var(--accent-light-ink-rgb));',
    '--accent-neon-ink: rgb(var(--accent-neon-ink-rgb));',
    '--danger: #b91c1c;', '--danger-light: #991b1b;', '--warning: #92400e;', '--success: #15803d;',
    '--info: #0369a1;', '--danger-soft: #b91c1c;', '--warning-strong: #92400e;', '--success-strong: #15803d;',
    '--gold: #854d0e;', '--hires: #3f6212;',
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
]
INV_AERO = [f'--{n}-rgb: 248, 253, 255;' for n in inv] + [
    f'--inverse-bg-rgb: {AERO_INK_S};', '--inverse-bg: #0d233a;', '--inverse-fg: #f8fdff;']
out.append(block(':root[data-theme="aero"]', AERO_SEMANTIC + AERO_ROLES + ramp_block(ramp_aero) + INV_AERO + PL_LIGHT + tint_block(tint_aero)))

GB_SEMANTIC = [
    f'--fg-rgb: {GB_INK_S};',
    '--text-1: #0f380f;', f'--text-2: rgba({GB_INK_S}, 0.84);', f'--text-3: rgba({GB_INK_S}, 0.76);',
    '--text-primary: #0f380f;', '--text-secondary: #224a22;', f'--text-muted: rgba({GB_INK_S}, 0.76);',
    f'--text-bright-rgb: {GB_INK_S};', '--text-bright: #0f380f;', '--text-soft: #1d441d;',
    '--surface-1: #d3ddb3;', '--surface-2: #dce5bf;', '--surface-3: #b4c28e;',
    f'--line: rgba({GB_INK_S}, 0.28);', f'--line-strong: rgba({GB_INK_S}, 0.55);',
    '--bg-primary: #c4cfa1;', '--bg-secondary: #d3ddb3;',
    '--bg-surface: #cbd6aa;', '--bg-raised: #d3ddb3;', '--bg-raised-2: #b4c28e;',
    '--sa-panel: #d3ddb3;', '--sa-panel-deep: #c4cfa1;', '--sa-card: #d8e1ba;', '--sa-card-raised: #e0e8c6;',
    '--sa-sheet: #d3ddb3;', '--sa-well: #b8c594;', '--sa-text: #0f380f;', '--help-sheet: #d3ddb3;',
    '--accent-ink-rgb: 15, 56, 15;',
    '--accent-light-ink-rgb: 15, 56, 15;',
    '--accent-neon-ink-rgb: 15, 56, 15;',
    '--accent-ink: #0f380f;', '--accent-light-ink: #0f380f;', '--accent-neon-ink: #0f380f;',
    '--danger: #7f1d1d;', '--danger-light: #7f1d1d;', '--warning: #713f12;', '--success: #14532d;',
    '--info: #1e3a5f;', '--danger-soft: #7f1d1d;', '--warning-strong: #713f12;', '--success-strong: #14532d;',
    '--gold: #713f12;', '--hires: #14532d;',
    'color-scheme: light;', '--white-logo: invert(1) hue-rotate(180deg);',
]
INV_GB = [f'--{n}-rgb: 211, 221, 179;' for n in inv] + [
    f'--inverse-bg-rgb: {GB_INK_S};', '--inverse-bg: #0f380f;', '--inverse-fg: #d3ddb3;']
out.append(block(':root[data-theme="gameboy"]', GB_SEMANTIC + GB_ROLES + ramp_block(ramp_gameboy) + INV_GB + PL_LIGHT + tint_block(tint_gameboy)))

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
