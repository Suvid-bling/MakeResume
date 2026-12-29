/**
 * 1-inch ID photo format (一寸照): 25 mm wide, 35 mm tall.
 * Stored at 300 dpi, which is 295 x 413 px.
 */
export const PHOTO_WIDTH_MM = 25;
export const PHOTO_HEIGHT_MM = 35;
export const PHOTO_WIDTH_PX = 295;
export const PHOTO_HEIGHT_PX = 413;

/** Largest file the user may pick before cropping (the cropped result is far smaller). */
export const MAX_SOURCE_PHOTO_BYTES = 20 * 1024 * 1024;

/**
 * Centre-crop an image file to the 25:35 ratio and scale it to 295 x 413 px JPEG.
 * Runs in the browser (canvas).
 */
export async function cropToOneInchPhoto(file: File): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  try {
    const targetRatio = PHOTO_WIDTH_PX / PHOTO_HEIGHT_PX;
    let sw = bitmap.width;
    let sh = bitmap.height;
    if (sw / sh > targetRatio) {
      sw = Math.round(sh * targetRatio);
    } else {
      sh = Math.round(sw / targetRatio);
    }
    const sx = Math.round((bitmap.width - sw) / 2);
    const sy = Math.round((bitmap.height - sh) / 2);

    const canvas = document.createElement('canvas');
    canvas.width = PHOTO_WIDTH_PX;
    canvas.height = PHOTO_HEIGHT_PX;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas is not available.');
    // JPEG has no transparency: paint white behind transparent PNGs.
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, PHOTO_WIDTH_PX, PHOTO_HEIGHT_PX);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(bitmap, sx, sy, sw, sh, 0, 0, PHOTO_WIDTH_PX, PHOTO_HEIGHT_PX);

    return await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error('Could not encode photo.'))),
        'image/jpeg',
        0.92
      );
    });
  } finally {
    bitmap.close();
  }
}
