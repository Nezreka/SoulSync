import re, colorsys, math
def parse(k):
  k=k.lower().replace(' ','')
  m=re.match(r'#([0-9a-f]{3,8})$',k)
  if m:
    h=m.group(1)
    if len(h) in (3,4): h=''.join(c*2 for c in h)
    r,g,b=int(h[0:2],16),int(h[2:4],16),int(h[4:6],16); a=int(h[6:8],16)/255 if len(h)==8 else 1
    return r,g,b,a
  m=re.match(r'rgba?\(([\d.]+),([\d.]+),([\d.]+)(?:,([\d.]+%?))?\)$',k)
  if m:
    a=m[4]
    if a is None: a=1
    elif a.endswith('%'): a=float(a[:-1])/100
    else: a=float(a)
    return float(m[1]),float(m[2]),float(m[3]),a
def lab(r,g,b):
  def f(c):
    c/=255; return c/12.92 if c<=0.04045 else ((c+0.055)/1.055)**2.4
  R,G,B=f(r),f(g),f(b)
  X=(0.4124*R+0.3576*G+0.1805*B)/0.95047; Y=(0.2126*R+0.7152*G+0.0722*B); Z=(0.0193*R+0.1192*G+0.9505*B)/1.08883
  def t(v): return v**(1/3) if v>0.008856 else 7.787*v+16/116
  return 116*t(Y)-16, 500*(t(X)-t(Y)), 200*(t(Y)-t(Z))
def de(c1,c2):
  a=lab(*c1); b=lab(*c2); return math.dist(a,b)
def lum(r,g,b):
  def f(c):
    c/=255; return c/12.92 if c<=0.03928 else ((c+0.055)/1.055)**2.4
  return 0.2126*f(r)+0.7152*f(g)+0.0722*f(b)
def contrast(c1,c2):
  l1,l2=lum(*c1),lum(*c2); 
  if l1<l2: l1,l2=l2,l1
  return (l1+0.05)/(l2+0.05)
def over(fg,a,bg):
  return tuple(fg[i]*a+bg[i]*(1-a) for i in range(3))
# ramps
# neutral ramps by grey level; the letter is the blue offset (n 0, s +3, c +7, b +12)
OFFSETS={'n':0,'s':3,'c':7,'b':12}
RAMPS={k:[(l,l,l+o) for l in range(0,82 if o==0 else 62,2)] for k,o in OFFSETS.items()}
def snap(rgb, tol=1.0):
  best=None
  for name,ramp in RAMPS.items():
    for c in ramp:
      d=de(rgb,c)
      if best is None or d<best[0]: best=(d,name,c)
  return best if best[0]<=tol else None
