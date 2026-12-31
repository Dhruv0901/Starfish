// The whole soundtrack: 90 BPM waltz in D, 13 bars of 2 s. Effects are tuned to the chords and share the reverb.
import { writeFileSync } from 'fs';
const SR = 48000, N = SR * 26, B = 2 / 3, dry = [new Float32Array(N), new Float32Array(N)], wet = new Float32Array(N);
let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 1073741824) - 1;
const hz = (m) => 440 * 2 ** ((m - 69) / 12);
function put(t, buf, gain, pan = 0, send = .25) { const s = Math.round(t * SR), l = Math.cos((pan + 1) * Math.PI / 4), r = Math.sin((pan + 1) * Math.PI / 4);
  for (let i = 0; i < buf.length && s + i < N; i++) if (s + i >= 0) { const v = buf[i] * gain; dry[0][s + i] += v * l; dry[1][s + i] += v * r; wet[s + i] += v * send; } }
function pluck(m, dur, bright = .5) { const p = SR / hz(m), L = Math.floor(p - .5), frac = p - .5 - L, d = new Float32Array(L + 1), out = new Float32Array(dur * SR | 0); let lp = 0;
  for (let i = 0; i <= L; i++) { lp += bright * (rnd() - lp); d[i] = lp; }
  let i = 0, prev = 0; for (let k = 0; k < out.length; k++) { const a = d[i], b = d[(i + 1) % (L + 1)], x = a + (b - a) * (1 - frac); out[k] = x * Math.min(1, k / 60) * Math.min(1, (out.length - k) / 2000); d[i] = .9965 * (.5 * x + .5 * prev); prev = x; i = (i + 1) % (L + 1); } return out; }
const tone = (m, dur, partials, decay, attack = .004) => Float32Array.from({ length: dur * SR | 0 }, (_, k) => { const t = k / SR; let v = 0; for (const [r, a, d] of partials) v += a * Math.sin(2 * Math.PI * hz(m) * r * t) * Math.exp(-t * decay * d); return v * Math.min(1, t / attack) * Math.min(1, (dur - t) / .03); });
const bell = (m) => tone(m, 1.8, [[1, 1, 1], [2, .25, 1.8], [4, .1, 4]], 3, .006), bass = (m) => tone(m, 1.5, [[1, 1, 1], [2, .35, 1.6], [3, .1, 3]], 2.2, .012);
const pad = (m) => Float32Array.from({ length: 2.5 * SR }, (_, k) => { const t = k / SR; return (Math.sin(2 * Math.PI * hz(m) * t) + .3 * Math.sin(2 * Math.PI * hz(m) * 2.003 * t)) * Math.min(1, t / .5) * Math.min(1, (2.5 - t) / .5); });
const brush = (d) => { let lp = 0, hp = 0; return Float32Array.from({ length: d * SR | 0 }, (_, k) => { const x = rnd(); lp += .35 * (x - lp); hp += .08 * (lp - hp); return (lp - hp) * Math.exp(-k / SR * 26) * Math.min(1, k / 200); }); };
// root, triad (guitar register)
const D = [38, [62, 66, 69]], A = [33, [61, 64, 69]], G = [31, [59, 62, 67]], Bm = [35, [59, 62, 66]];
const bars = [D, A, D, G, A, Bm, G, D, A, G, A, D, D];
const tune = { 2: [[0, 78], [2, 76]], 3: [[0, 74], [1, 71], [2, 74]], 4: [[0, 76], [2, 73]], 5: [[0, 74], [2, 78]], 6: [[0, 79], [1, 78], [2, 74]], 7: [[0, 78], [2, 74]], 8: [[0, 73], [2, 76]], 9: [[0, 71], [1, 74], [2, 79]], 10: [[0, 76], [1, 81], [2, 79]], 11: [[0, 78], [1, 81], [2, 86]] };
bars.forEach(([root, tri], b) => { const t = b * 2, last = b === 12;
  if (last) return; // the last bar is bar 11 ringing out
  if (b > 1) put(t, bass(root), .30, 0, .06);
  if (b === 11) { [50, ...tri, 74].forEach((m, i) => put(t + i * .03, pluck(m, 3.8, .45), .34, -.3 + i * .15, .3)); }
  else { put(t, pluck(tri[0] - 12, 1.9, .4), .34, -.25); for (const q of [1, 2]) tri.forEach((m, i) => put(t + q * B + i * .012, pluck(m, 1.2, .4), .20, -.25 + i * .1)); }
  if (b > 1 && b < 11) for (const q of [1, 2]) put(t + q * B, brush(.16), q === 1 ? .10 : .07, .3, .1);
  if (b > 1) tri.forEach((m, i) => put(t - .15, pad(m - (m > 64 ? 12 : 0)), .018, i * .5 - .5, .5));
  for (const [q, m] of tune[b] ?? []) put(t + q * B, bell(m), .085, .25, .45); });
put(22, bass(26 + 12), .1);
// effects
const tick = (m) => tone(m, .05, [[1, 1, 1], [2.7, .3, 2]], 90, .001), tap = (m) => tone(m, .5, [[1, 1, 1], [2, .4, 2]], 11, .002);
for (const [a, z] of [[4.667, 6], [10.333, 11.667], [14, 15]]) for (let t = a, i = 0; t < z; t += B / 6, i++) put(t, tick([81, 86, 78][i % 3]), .028 + .008 * rnd(), .35, .15);
for (const [t, m] of [[6.6667, 69], [8.6667, 73], [12, 66], [15.3333, 69], [17.3333, 73], [20, 71]]) { put(t, tap(m), .13, .35, .3); put(t + .06, tap(m + 7 > 80 ? m : m + 5), .05, .35, .4); }
for (const [t, ch] of [[7.3333, [67, 71, 74]], [12.6667, [67, 71, 74]], [16, [69, 73, 76]]]) ch.forEach((m, i) => put(t + i * .09, bell(m + 12), .035, .4, .6));
for (const cut of [4, 22]) { let lp = 0, lp2 = 0; const n = .75 * SR; put(cut - .5, Float32Array.from({ length: n }, (_, k) => { const x = k / n, up = Math.min(1, x / .667), f = .01 + .10 * up * up; lp += f * (rnd() - lp); lp2 += f * (lp - lp2); return lp2 * (x < .667 ? up * up : (1 - x) / .333); }), .55, 0, .3); }
// one small shared room (Schroeder), then a gentle master
const comb = (x, d, g) => { const y = new Float32Array(N); let s = 0; for (let i = 0; i < N; i++) { const o = i >= d ? y[i - d] : 0; s = o * .7 + s * .3; y[i] = x[i] + s * g; } return y; };
const allp = (x, d) => { const y = new Float32Array(N); for (let i = 0; i < N; i++) y[i] = -.5 * x[i] + (i >= d ? x[i - d] + .5 * y[i - d] : 0); return y; };
const room = (ds) => { const s = new Float32Array(N); for (const d of ds) { const c = comb(wet, d, .8); for (let i = 0; i < N; i++) s[i] += c[i] * .25; } return allp(allp(s, 557), 211); };
const rv = [room([1687, 1801, 2053, 2251]), room([1721, 1867, 1999, 2309])];
let peak = 0; const mix = [0, 1].map((c) => dry[c].map((v, i) => { const o = Math.tanh((v + rv[c][i] * .55) * 1.1) * Math.min(1, i / 200) * Math.min(1, (N - i) / (SR * .9)); peak = Math.max(peak, Math.abs(o)); return o; }));
const buf = Buffer.alloc(44 + N * 4); buf.write('RIFF'); buf.writeUInt32LE(36 + N * 4, 4); buf.write('WAVEfmt ', 8); buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(2, 22); buf.writeUInt32LE(SR, 24); buf.writeUInt32LE(SR * 4, 28); buf.writeUInt16LE(4, 32); buf.writeUInt16LE(16, 34); buf.write('data', 36); buf.writeUInt32LE(N * 4, 40);
for (let i = 0; i < N; i++) for (const c of [0, 1]) buf.writeInt16LE(Math.round(mix[c][i] / peak * .84 * 32767), 44 + i * 4 + c * 2);
writeFileSync('music.wav', buf); console.log('peak before normalise', peak.toFixed(2));
