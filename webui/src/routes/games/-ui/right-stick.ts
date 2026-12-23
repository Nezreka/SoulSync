type Pad = Pick<Gamepad, 'id' | 'mapping' | 'axes'>;
type Binding = { index: number; sign: number };
type Layout = { x: Binding; y: Binding };
const layouts = new Map<string, Layout | null>();

function key(pad: Pad) {
  return `soulsync.rightStick.v1.${pad.mapping}.${pad.axes.length}.${pad.id}`;
}

export function captureAxis(rest: readonly number[], axes: readonly number[], exclude?: number) {
  const candidates = axes.flatMap((value, index) =>
    index >= 2 && index !== exclude && Math.abs(rest[index]) < 0.25 && Math.abs(value) > 0.65
      ? [{ index, sign: Math.sign(value) }]
      : [],
  );
  return candidates.length === 1 ? candidates[0] : null;
}

export function saveStick(pad: Pad, layout: Layout | null) {
  const id = key(pad);
  layouts.set(id, layout);
  try {
    if (layout) localStorage.setItem(id, JSON.stringify(layout));
    else localStorage.removeItem(id);
    return true;
  } catch {
    return false;
  }
}

export function rightStick(pad: Pad): [number, number] {
  const id = key(pad);
  const axes = pad.axes;
  if (!layouts.has(id)) {
    layouts.set(id, null);
    try {
      const saved = JSON.parse(localStorage.getItem(id) ?? 'null');
      const valid = (b: Binding) =>
        Number.isInteger(b?.index) &&
        b.index >= 2 &&
        b.index < axes.length &&
        (b.sign === 1 || b.sign === -1);
      if (valid(saved?.x) && valid(saved?.y) && saved.x.index !== saved.y.index)
        layouts.set(id, saved);
    } catch {
      // Use browser defaults when storage is unavailable or corrupt.
    }
  }
  const layout = layouts.get(id);
  if (!layout) return [axes[2] ?? 0, axes[3] ?? 0];
  return [axes[layout.x.index] * layout.x.sign, axes[layout.y.index] * layout.y.sign];
}
