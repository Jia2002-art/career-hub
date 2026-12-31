import jsQR from 'jsqr';

type BarcodeDetectorLike = {
  detect(source: ImageBitmapSource): Promise<Array<{ rawValue?: string }>>;
};

type BarcodeDetectorCtor = new (options?: { formats?: string[] }) => BarcodeDetectorLike;

export function isHttpUrl(text: string): boolean {
  return /^https?:\/\/\S+$/i.test(text.trim());
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('图片加载失败'));
    img.src = src;
  });
}

function scanCanvasWithJsQR(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number
): string | null {
  const sw = Math.max(1, Math.floor(w));
  const sh = Math.max(1, Math.floor(h));
  const imgData = ctx.getImageData(Math.floor(x), Math.floor(y), sw, sh);
  const code = jsQR(imgData.data, imgData.width, imgData.height, {
    inversionAttempts: 'attemptBoth',
  });
  return code?.data?.trim() || null;
}

/**
 * 从截图 DataURL 或本地图片 Blob 中识别全部二维码：
 * 1) 优先使用 Chromium 原生 BarcodeDetector（速度快，支持同屏多码）
 * 2) 叠加 jsQR 全图 + 重叠分块扫描兜底（兼容复杂海报中的小尺寸二维码）
 */
export async function decodeQrFromImageSource(src: string | Blob): Promise<string[]> {
  const objectUrl = src instanceof Blob ? URL.createObjectURL(src) : null;
  try {
    const img = await loadImage(objectUrl || (src as string));
    const results = new Set<string>();

    const Detector = (globalThis as unknown as { BarcodeDetector?: BarcodeDetectorCtor }).BarcodeDetector;
    if (typeof Detector === 'function') {
      try {
        const detector = new Detector({ formats: ['qr_code'] });
        const detected = await detector.detect(img);
        for (const item of detected) {
          const val = (item.rawValue || '').trim();
          if (val) results.add(val);
        }
      } catch {
        // 某些环境不支持 BarcodeDetector，静默回落到 jsQR
      }
    }

    // 绘制到离屏 Canvas，若分辨率过高则等比缩放以兼顾速度与清晰度
    const maxDim = 1800;
    const scale = Math.min(1, maxDim / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
    const width = Math.max(1, Math.round(img.naturalWidth * scale));
    const height = Math.max(1, Math.round(img.naturalHeight * scale));
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (ctx) {
      ctx.drawImage(img, 0, 0, width, height);
      const fullHit = scanCanvasWithJsQR(ctx, 0, 0, width, height);
      if (fullHit) results.add(fullHit);

      // 若全图未检出或需发现海报局部小码，做 3×3 重叠分块扫描
      if (results.size === 0 && (width > 480 || height > 480)) {
        const cols = 3;
        const rows = 3;
        const tileW = Math.round(width * 0.5);
        const tileH = Math.round(height * 0.5);
        const stepX = Math.max(1, Math.round((width - tileW) / (cols - 1)));
        const stepY = Math.max(1, Math.round((height - tileH) / (rows - 1)));
        for (let r = 0; r < rows; r += 1) {
          for (let c = 0; c < cols; c += 1) {
            const x = Math.min(width - tileW, c * stepX);
            const y = Math.min(height - tileH, r * stepY);
            const hit = scanCanvasWithJsQR(ctx, x, y, tileW, tileH);
            if (hit) results.add(hit);
          }
        }
      }
    }

    return Array.from(results);
  } finally {
    if (objectUrl) URL.revokeObjectURL(objectUrl);
  }
}
