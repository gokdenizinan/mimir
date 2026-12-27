/* The paper page turn of the reader: where the fold runs, and the sound. Knows nothing about books. */

/**
 * The fold of a leaf that is lifted by its bottom outer corner and laid down on the other side of the spine.
 * Coordinates start at the top of the spine; the leaf lies at x 0..w before the turn and at -w..0 after it.
 * The fold is the line halfway between the corner's first and present place: `m` is a point on it and `n` its
 * normal, pointing at the part of the leaf that still lies flat. `s` runs from 0 (not lifted) to 1 (laid down).
 */
function foldAt(s, w, h) {
  const slant = 0.42 * (1 - s) ** 1.3;  // starts at the corner, ends parallel to the spine
  const length = Math.hypot(1, slant);
  return { n: [-1 / length, -slant / length], m: [w - w * s, h - w * s * slant] };
}

/** The part of a polygon on the side of the fold that `n` points at (side = 1) or on the other side (side = -1). */
function cutAtFold(points, { n, m }, side) {
  const height = ([x, y]) => side * ((x - m[0]) * n[0] + (y - m[1]) * n[1]);
  return points.flatMap((p, i) => {
    const q = points[(i + 1) % points.length], a = height(p), b = height(q);
    const crossing = (a < 0) !== (b < 0) ? [[p[0] + (q[0] - p[0]) * a / (a - b), p[1] + (q[1] - p[1]) * a / (a - b)]] : [];
    return a >= 0 ? [p, ...crossing] : crossing;
  });
}

/** Moves the back of the leaf from where it will lie at the end to where it is now: two mirrorings, over spine and fold. */
function leafMatrix({ n: [x, y], m }) {
  const d = 2 * (m[0] * x + m[1] * y);
  return `matrix(${2 * x * x - 1}, ${2 * x * y}, ${-2 * x * y}, ${1 - 2 * y * y}, ${d * x}, ${d * y})`;
}

const toClipPath = (points, dx) => `polygon(${points.map(([x, y]) => `${(x + dx).toFixed(2)}px ${y.toFixed(2)}px`).join(',') || '0 0'})`;

/** Paper made of filtered noise, a little different every time. Nothing to download. */
const pageSound = {
  context: null,
  latest: 0,

  /** Browsers only allow sound after a click, tap or key press: call this while handling one. */
  wake() {
    if (!this.context) {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (!Context) return;
      if (navigator.audioSession) navigator.audioSession.type = 'ambient';  // iPhone: obey the silent switch, let music play on
      this.context = new Context();
    }
    if (this.context.state !== 'running') this.context.resume().catch(() => {});
  },

  async play(seconds) {
    this.wake();
    if (!this.context) return;
    const turn = ++this.latest;
    if (this.context.state !== 'running') {
      await new Promise((resolve) => setTimeout(resolve, 60));
      if (this.context.state !== 'running' || turn !== this.latest) return;
    }
    this.schedule(this.context, this.context.currentTime + 0.005, seconds);
  },

  schedule(context, at, seconds) {
    const random = (low, high) => low + Math.random() * (high - low);
    const length = seconds * random(0.92, 1.08);
    const noise = context.createBuffer(1, context.sampleRate, context.sampleRate);
    const samples = noise.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = Math.random() * 2 - 1;

    const out = context.createGain();
    out.gain.value = random(0.34, 0.42);
    out.connect(context.destination);
    const layer = (filters, envelope) => {
      const source = context.createBufferSource();
      source.buffer = noise;
      source.loop = true;
      const gain = context.createGain();
      const curve = Float32Array.from({ length: 256 }, (_, i) => envelope(i / 255));
      curve[0] = curve[255] = 0;
      gain.gain.setValueCurveAtTime(curve, at, length);
      [...filters, gain, out].reduce((from, to) => (from.connect(to), to), source);
      source.start(at, random(0, 0.9));
      source.stop(at + length + 0.02);
    };
    const filter = (type, frequency, Q = 0.7) => {
      const node = context.createBiquadFilter();
      Object.assign(node, { type });
      node.Q.value = Q;
      node.frequency.setValueAtTime(frequency[0], at);
      frequency.slice(1).forEach((f, i) => node.frequency.linearRampToValueAtTime(f, at + length * (i + 1) / (frequency.length - 1)));
      return node;
    };
    const hump = (t, centre, width) => Math.exp(-(((t - centre) / width) ** 2));
    const sweep = random(0.44, 0.52);

    // the crisp rustle of fibres: lift, sweep, landing, broken up into tiny crackles
    layer([filter('highpass', [700]), filter('bandpass', [1700, random(2700, 3500), 2000], 0.8), filter('lowpass', [6500])],
      (t) => (0.5 * hump(t, 0.1, 0.06) + 0.9 * hump(t, sweep, 0.17) + 0.6 * hump(t, 0.86, 0.045)) * (0.3 + 1.5 * Math.random() ** 3));
    // the air it pushes away
    layer([filter('highpass', [160]), filter('lowpass', [500, 1100, 420])], (t) => 0.42 * hump(t, sweep + 0.04, 0.2));
    // the soft pat of paper on paper
    layer([filter('lowpass', [320])], (t) => (t < 0.84 ? 0 : 1.1 * Math.exp(-(t - 0.84) * 26)));
  },
};
