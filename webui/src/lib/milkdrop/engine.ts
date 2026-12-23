// butterchurn (milkdrop in webgl) and its preset packs. everything heavy is
// in here, and it's only downloaded when somebody picks milkdrop.

import butterchurn from 'butterchurn';

type Pack = Record<string, unknown>;

/** a pack is an old style module: what it holds may sit one default deeper */
function unpack(mod: { default: unknown }): Pack {
  const pack = mod.default as Pack & { default?: Pack };
  return pack?.default ?? pack;
}

export interface MilkdropEngine {
  canvas: HTMLCanvasElement;
  /** presets ready to show */
  names(): string[];
  /** fetch the next pack, or null when there are no more */
  more(): Promise<string[]> | null;
  load(name: string, blendSeconds: number): Promise<void>;
  /** one picture for these 1024 sound samples. throws when a preset breaks */
  render(samples: Uint8Array, seconds: number): void;
  resize(width: number, height: number): void;
  /** the graphics card took the picture away */
  lost(): boolean;
  dispose(): void;
}

export async function createEngine(width: number, height: number): Promise<MilkdropEngine> {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  // no audio context: it's handed the samples. wasm only, so no preset's text
  // is ever run as javascript
  const viz = butterchurn.createVisualizer(null, canvas, {
    width,
    height,
    pixelRatio: 1,
    onlyUseWASM: true,
  });
  if (!viz.gl) throw new Error('no webgl2');
  const presets: Pack = {
    ...unpack(await import('butterchurn-presets/dist/base.min.js')),
  };
  const packs: (() => Promise<Pack>)[] = [
    async () => unpack(await import('butterchurn-presets/dist/extra.min.js')),
    async () => unpack(await import('butterchurn-presets/dist/md1.min.js')),
    async () => {
      const [images, pack] = await Promise.all([
        import('butterchurn-presets/dist/imageData.min.js'),
        import('butterchurn-presets/dist/image.min.js'),
      ]);
      viz.loadExtraImages(unpack(images));
      return unpack(pack);
    },
  ];
  return {
    canvas,
    names: () => Object.keys(presets),
    more() {
      const pack = packs.shift();
      if (!pack) return null;
      return pack().then((got) => {
        Object.assign(presets, got);
        return Object.keys(got);
      });
    },
    load: (name, blendSeconds) => viz.loadPreset(presets[name], blendSeconds),
    render(samples, seconds) {
      viz.render({
        audioLevels: { timeByteArray: samples, timeByteArrayL: samples, timeByteArrayR: samples },
        elapsedTime: seconds,
      });
    },
    resize(w, h) {
      if (canvas.width === w && canvas.height === h) return;
      canvas.width = w;
      canvas.height = h;
      viz.setRendererSize(w, h);
    },
    lost: () => viz.gl.isContextLost(),
    dispose: () => viz.loseGLContext(),
  };
}
