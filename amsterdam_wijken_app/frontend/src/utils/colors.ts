function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  return [
    parseInt(h.slice(0, 2), 16),
    parseInt(h.slice(2, 4), 16),
    parseInt(h.slice(4, 6), 16),
  ];
}

export function sampleColor(palette: string[], t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  const pos = clamped * (palette.length - 1);
  const lo = Math.floor(pos);
  const hi = Math.min(palette.length - 1, lo + 1);
  const frac = pos - lo;
  const c1 = hexToRgb(palette[lo]);
  const c2 = hexToRgb(palette[hi]);
  const r = Math.round(c1[0] + (c2[0] - c1[0]) * frac);
  const g = Math.round(c1[1] + (c2[1] - c1[1]) * frac);
  const b = Math.round(c1[2] + (c2[2] - c1[2]) * frac);
  return `rgb(${r},${g},${b})`;
}

export function colorForValue(
  val: number | null | undefined,
  vmin: number,
  vmax: number,
  colors: string[]
): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "#e2e8f0";
  const t = (val - vmin) / Math.max(1e-6, vmax - vmin);
  return sampleColor(colors, t);
}

export function buildThumbnailUrl(
  apiBase: string,
  panoId: string,
  heading: number,
  width = 280
): string {
  return `${apiBase}/thumbnail/${encodeURIComponent(
    panoId
  )}/?width=${width}&fov=90&heading=${encodeURIComponent(
    heading
  )}&horizon=0.3&aspect=1.5`;
}

export function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
