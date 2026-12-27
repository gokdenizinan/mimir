// Shared by the library (index.html) and the reader (reader.html).

const DEVICE_PLACES = { kobo: 'Kobo’da', x4: 'X4’te', web: 'tarayıcıda' };
const onDevice = (source) => DEVICE_PLACES[source] || 'başka bir cihazda';

const formatPercent = (share) => '%' + (share * 100).toLocaleString('tr-TR', { maximumFractionDigits: 1 });

/** "Title: a long subtitle" as [title, subtitle], for places where the whole line is too much. */
function splitTitle(full) {
  const [, title, subtitle] = full.match(/^(.{3,60}?):\s+(.+)$/) || [null, full, ''];
  return [title, subtitle];
}

/**
 * The chapter ruler. `ends` holds where each chapter ends as a share of the book (0..1), `share` is the position.
 * Chapters shorter than `smallest` are joined to the next one, so that title pages do not become dust.
 */
function rulerHtml(ends, share, smallest = 0.008) {
  const kept = [];
  for (const end of ends) if (end - (kept.at(-1) || 0) >= smallest) kept.push(end);
  if (!kept.length || kept.at(-1) < 1) kept.push(1);
  return kept.map((end, i) => {
    const start = kept[i - 1] || 0;
    const fill = Math.max(0, Math.min(1, (share - start) / (end - start)));
    return `<i class="${fill > 0 && fill < 1 ? 'here' : ''}" style="flex-grow:${((end - start) * 100).toFixed(2)};--fill:${(fill * 100).toFixed(1)}%"></i>`;
  }).join('');
}

// --- Colour from the cover ---
const toRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const toHex = (rgb) => '#' + rgb.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
function luminance(hex) {
  const [r, g, b] = toRgb(hex).map((v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
/** `hex`, moved towards black or white until it stands out from `page` by at least `ratio`. */
function readableOn(page, hex, ratio) {
  const target = luminance(page) > 0.3 ? 0 : 255;
  for (let i = 0; i < 24 && contrast(hex, page) < ratio; i++) hex = toHex(toRgb(hex).map((v) => v + (target - v) * 0.1));
  return hex;
}
/** The text colour that reads best on a cover colour. */
const textOn = (hex) => contrast(hex, '#101312') >= contrast(hex, '#ffffff') ? '#101312' : '#ffffff';
/** Books without a colourful cover get a steady one of their own. */
function ownColor(book) {
  if (book.color) return book.color;
  const inks = ['#2f4858', '#6b3f3a', '#4b5a3c', '#5a4a6f', '#7a5a2a', '#31605c'];
  return inks[[...String(book.uuid || book.title)].reduce((sum, c) => sum + c.codePointAt(0), 0) % inks.length];
}
