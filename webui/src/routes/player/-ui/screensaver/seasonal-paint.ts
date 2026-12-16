import type { HolidayId } from './holidays';

// Coordinates use a 288-unit proof of each original painting. Keep the same
// source transform through crops, mirroring, parallax and train movement.
type Detail = [kind: 'swag' | 'wreath' | 'stoop', x: number, y: number, width: number];
const sheets: Record<string, Detail[]> = {
  palace: [
    ['swag', 35, 65, 60],
    ['wreath', 108, 48, 10],
    ['wreath', 146, 48, 10],
    ['stoop', 101, 84, 13],
    ['stoop', 160, 84, 14],
    ['swag', 190, 66, 40],
    ['swag', 231, 65, 50],
  ],
  shops: [
    ['swag', 5, 20, 46],
    ['swag', 58, 26, 40],
    ['swag', 101, 18, 46],
    ['swag', 151, 28, 42],
    ['swag', 196, 22, 42],
    ['swag', 240, 22, 42],
    ['stoop', 55, 93, 17],
    ['stoop', 148, 93, 17],
    ['stoop', 237, 93, 16],
  ],
  corner: [
    ['swag', 7, 56, 74],
    ['wreath', 143, 55, 10],
    ['swag', 170, 57, 69],
    ['stoop', 87, 91, 17],
    ['stoop', 164, 91, 15],
    ['stoop', 248, 91, 17],
  ],
  homes: [
    ['swag', 42, 58, 25],
    ['swag', 78, 51, 54],
    ['swag', 170, 57, 34],
    ['swag', 241, 56, 38],
    ['wreath', 105, 65, 7],
    ['stoop', 71, 76, 13],
    ['stoop', 211, 73, 14],
  ],
  porches: [
    ['swag', 22, 53, 51],
    ['swag', 107, 57, 56],
    ['swag', 229, 63, 51],
    ['stoop', 82, 81, 14],
    ['stoop', 178, 81, 17],
  ],
  estate: [
    ['swag', 9, 55, 31],
    ['swag', 62, 55, 32],
    ['swag', 119, 54, 49],
    ['swag', 197, 56, 50],
    ['stoop', 96, 78, 15],
    ['stoop', 185, 78, 16],
  ],
  barn: [
    ['swag', 51, 64, 55],
    ['wreath', 129, 54, 12],
    ['swag', 183, 63, 79],
    ['stoop', 106, 83, 15],
    ['stoop', 244, 82, 16],
  ],
  orchard: [
    ['swag', 86, 54, 48],
    ['swag', 148, 49, 64],
    ['wreath', 181, 64, 8],
    ['stoop', 135, 79, 15],
  ],
  towers: [
    ['swag', 96, 45, 18],
    ['wreath', 131, 68, 6],
    ['swag', 201, 67, 11],
  ],
  harbor: [
    ['swag', 36, 53, 61],
    ['swag', 97, 53, 59],
    ['swag', 156, 53, 56],
    ['swag', 212, 53, 38],
  ],
  light: [
    ['swag', 101, 57, 34],
    ['wreath', 116, 99, 18],
    ['swag', 133, 112, 40],
  ],
  cove: [['swag', 54, 69, 35]],
  railway: [
    ['swag', 84, 69, 40],
    ['wreath', 131, 74, 8],
    ['swag', 166, 73, 34],
    ['swag', 69, 111, 51],
    ['swag', 120, 111, 48],
    ['swag', 168, 111, 50],
  ],
  terraces: [
    ['swag', 5, 32, 36],
    ['swag', 55, 33, 33],
    ['swag', 111, 38, 30],
    ['swag', 190, 39, 34],
    ['stoop', 164, 48, 10],
    ['swag', 125, 77, 35],
    ['swag', 166, 79, 33],
    ['swag', 215, 80, 34],
  ],
  waysides: [
    ['swag', 38, 27, 24],
    ['swag', 193, 28, 54],
    ['stoop', 223, 46, 14],
    ['swag', 31, 76, 52],
    ['stoop', 79, 93, 11],
    ['swag', 198, 76, 45],
  ],
  landings: [
    ['swag', 81, 69, 9],
    ['swag', 34, 143, 13],
    ['swag', 175, 140, 17],
  ],
};
const atlas = {
  christmas: [
    [14, 54, 794, 194],
    [839, 4, 262, 260],
    [1128, 2, 388, 245],
  ],
  halloween: [
    [9, 286, 798, 204],
    [833, 267, 276, 229],
    [1125, 277, 396, 206],
  ],
  thanksgiving: [
    [7, 539, 800, 188],
    [826, 499, 278, 251],
    [1128, 492, 399, 258],
  ],
  fireworks: [
    [8, 784, 810, 211],
    [869, 760, 206, 256],
    [1129, 757, 395, 257],
  ],
};

// Build at native resolution once per visible painting. The original images
// remain available for window masks and ordinary playback. Bound the cache
// so a complete lap never retains all the large holiday canvases.
export class SeasonalPaint {
  private cache = new Map<string, HTMLCanvasElement>();
  image(
    name: string,
    base: HTMLImageElement,
    holiday: HolidayId | null,
    art: HTMLImageElement | undefined,
  ) {
    if (!holiday || !art || !Object.hasOwn(sheets, name)) return base;
    const key = holiday + ':' + name;
    const cached = this.cache.get(key);
    if (cached) {
      this.cache.delete(key);
      this.cache.set(key, cached);
      return cached;
    }
    const canvas = document.createElement('canvas');
    canvas.width = base.width;
    canvas.height = base.height;
    const c = canvas.getContext('2d');
    if (!c) return base;
    const unit = base.width / 288;
    c.drawImage(base, 0, 0);
    // Subtract a downward-shifted silhouette. Only upward-facing edges
    // receive snow and it stays entirely inside the original alpha mask.
    if (
      holiday === 'christmas' &&
      !['light', 'harbor', 'railway', 'terraces', 'waysides', 'landings'].includes(name)
    ) {
      c.globalCompositeOperation = 'destination-out';
      c.drawImage(base, 0, Math.round(unit * 1.25));
      c.globalCompositeOperation = 'source-in';
      c.fillStyle = '#dfecffdf';
      c.fillRect(0, 0, base.width, base.height);
      c.globalCompositeOperation = 'destination-over';
      c.drawImage(base, 0, 0);
      c.globalCompositeOperation = 'source-over';
    }
    c.scale(unit, unit);
    for (const [kind, x, y, w] of sheets[name]) {
      const [sx, sy, sw, sh] = atlas[holiday][kind === 'swag' ? 0 : kind === 'wreath' ? 1 : 2];
      const height = kind === 'swag' ? w * 0.17 : (w * sh) / sw;
      c.drawImage(
        art,
        sx,
        sy,
        sw,
        sh,
        kind === 'swag' ? x : x - w / 2,
        kind === 'stoop' ? y - height : kind === 'wreath' ? y - height / 2 : y - height * 0.2,
        w,
        height,
      );
    }
    if (this.cache.size >= 8) {
      const oldest = this.cache.keys().next().value;
      if (oldest) this.cache.delete(oldest);
    }
    this.cache.set(key, canvas);
    return canvas;
  }
}

export function festiveRail(
  c: CanvasRenderingContext2D,
  holiday: HolidayId,
  art: HTMLImageElement,
  x: number,
) {
  const [sx, sy, sw, sh] = atlas[holiday][0];
  c.drawImage(art, sx, sy, sw, sh, x - 7, 901, 134, 34);
}
