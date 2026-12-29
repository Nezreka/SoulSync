/**
 * the avatar picker: crop a chosen picture to a square on a canvas and
 * export it as a WebP data URL, shrinking until it fits the profile's
 * 24 KB avatar budget (the SIN-side limit). throws when even the smallest
 * export is too big, so the form can say so instead of saving a broken one.
 */

export const AVATAR_MAX_BYTES = 24 * 1024;

const SIZES = [512, 384, 256, 192, 128, 96, 64, 48];
const QUALITIES = [0.85, 0.7, 0.55, 0.4];

function dataUrlBytes(dataUrl: string): number {
  const base64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
  return Math.floor((base64.length * 3) / 4);
}

function loadImage(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("That file isn't a picture this browser can read."));
    };
    img.src = url;
  });
}

/** centre-crop to a square, then export the largest WebP that fits the budget */
export async function avatarDataUrlFromFile(file: File): Promise<string> {
  const img = await loadImage(file);
  const side = Math.min(img.naturalWidth, img.naturalHeight);
  if (!side) throw new Error('That picture has no size to crop.');
  const sx = (img.naturalWidth - side) / 2;
  const sy = (img.naturalHeight - side) / 2;
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('This browser cannot prepare pictures.');
  for (const size of SIZES) {
    canvas.width = size;
    canvas.height = size;
    ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
    for (const quality of QUALITIES) {
      const url = canvas.toDataURL('image/webp', quality);
      if (url.startsWith('data:image/webp') && dataUrlBytes(url) <= AVATAR_MAX_BYTES) return url;
    }
  }
  throw new Error(
    "That picture can't be made small enough for a profile avatar (24 KB). Try a simpler picture.",
  );
}
