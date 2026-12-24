import { useEffect, useRef, useState } from 'react';
import { getSpeechLevel, useTtsStore } from '../../lib/tts';
import { getMicLevel, useVoiceMode } from '../../lib/voiceMode';
import { AnswerTimer } from './AnswerTimer';

/**
 * Local change (2026-11-08, the user's request): while Jarvis reads a reply aloud, a glowing
 * "hologram" orb (red and gold since 2026-11-24; silver-white "Midnight mono" 2026-11-13 to 11-24; was golden, then briefly clay) fills the chat area and moves with the voice. Made richer the same
 * day, and the chat behind it (message box and text) is now hidden while he speaks.
 * The voice bar has the same design (GoldOrb in voice-popup\jarvis_voice.py).
 *
 * An original canvas animation: dotted globe lines, amber light fragments on tilted rings
 * turning in 3D, flickering "data blocks" that light up with the voice, a bright sweeping
 * swirl, a lens ring and turning arcs round the core, embers orbiting outside, a ripple on
 * each louder word, and sparks; it grows in when it appears. Everything follows the voice
 * level (getSpeechLevel), or pulses on its own if that can't be measured. Click/Esc = stop.
 *
 * Outro (2026-11-10, the user's request): when he finishes, the orb spins up and is pulled in,
 * collapses to a bright point, then bursts - a flash and a ring of sparks - and fades away
 * (about 1.4 s; a quick 0.55 s version when stopped with a click or Esc). Its shockwave rings
 * were removed the same day at the user's request.
 */

const OUTRO_MS = 1400;
const QUICK_OUTRO_MS = 550;
const BURST = 0.46;                       // when (0..1 of the outro) the collapsed orb bursts

// Intro (2026-11-10, the user's request, to match the outro): a point of light ignites,
// streaks of light rush inwards, then the orb unfolds with a little overshoot, spinning fast
// and settling. About 1 s, while the voice loads. (Its closing-in rings and lock-in ripple
// were removed the same day at the user's request.)
const INTRO_S = 1.0;
const UNFOLD = 0.4;                       // when (0..1 of the intro) the orb starts to unfold
const smooth = (x: number) => { const k = Math.max(0, Math.min(1, x)); return k * k * (3 - 2 * k); };
const easeOutBack = (x: number) => { const c1 = 1.5, c3 = c1 + 1; return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2; };

type Ring = { r: number; tx: number; ty: number; sp: number };
type Dash = { ring: number; a0: number; len: number; w: number; fl: number };
type Block = { th: number; ph: number; r: number; len: number; w: number; fl: number; fq: number };
type Ember = { a: number; r: number; sp: number; fl: number; z: number };
type Spark = { x: number; y: number; vx: number; vy: number; life: number; max: number; inward?: boolean };

export function makeScene() {
  const rnd = Math.random;
  const sign = () => (rnd() < 0.5 ? -1 : 1);
  const rings: Ring[] = Array.from({ length: 16 }, (_, i) => ({
    r: 0.28 + 0.72 * Math.sqrt(i / 15) * (0.93 + 0.07 * rnd()),
    tx: (rnd() - 0.5) * Math.PI, ty: (rnd() - 0.5) * Math.PI, sp: (0.1 + rnd() * 0.45) * sign(),
  }));
  const dashes: Dash[] = [];
  rings.forEach((_, ring) => {
    const n = 16 + Math.floor(rnd() * 18);
    for (let k = 0; k < n; k++) {
      dashes.push({ ring, a0: rnd() * Math.PI * 2, len: 0.04 + rnd() * 0.42, w: 0.7 + rnd() * 1.9, fl: rnd() * 10 });
    }
  });
  const blocks: Block[] = Array.from({ length: 190 }, () => ({
    th: rnd() * Math.PI * 2, ph: Math.acos(2 * rnd() - 1), r: 0.55 + rnd() * 0.5,
    len: 0.025 + rnd() * 0.05, w: 1.6 + rnd() * 2.2, fl: rnd() * 10, fq: 1.5 + rnd() * 4,
  }));
  const embers: Ember[] = Array.from({ length: 60 }, () => ({
    a: rnd() * Math.PI * 2, r: 1.08 + rnd() * 0.24, sp: (0.05 + rnd() * 0.25) * sign(), fl: rnd() * 10, z: rnd(),
  }));
  return { rings, dashes, blocks, embers };
}

// Rotate a point around X, then Y; returns [x, y, z].
export function rot(x: number, y: number, z: number, ax: number, ay: number): [number, number, number] {
  const cx = Math.cos(ax), sx = Math.sin(ax);
  const y1 = y * cx - z * sx, z1 = y * sx + z * cx;
  const cy = Math.cos(ay), sy = Math.sin(ay);
  return [x * cy + z1 * sy, y1, -x * sy + z1 * cy];
}

// Brightness 0..1 -> a colour on the palette's ramp (see RAMP).
// (2026-11-13: the user picked the Midnight mono palette. Before that the same day it was
// Claude's clay ramp, and originally gold. Old copies are in Jarvisackups.)
// 2026-11-24: "Red and gold" (Iron Man): deep red -> red -> gold -> pale gold.
// 2026-11-25: the user chose "black with blue" for the chat window: navy -> blue -> sky -> ice white.
const RAMP: [number, number, number, number][] = [
  [0, 10, 34, 80], [0.4, 32, 112, 214], [0.72, 92, 196, 255], [1, 232, 248, 255],
];
export function tone(b: number, a: number): string {
  const t = Math.max(0, Math.min(1, b));
  let i = 1;
  while (i < RAMP.length - 1 && t > RAMP[i][0]) i++;
  const [t0, r0, g0, b0] = RAMP[i - 1], [t1, r1, g1, b1] = RAMP[i];
  const k = (t - t0) / (t1 - t0 || 1);
  const m = (x: number, y: number) => Math.round(x + (y - x) * k);
  return `rgba(${m(r0, r1)},${m(g0, g1)},${m(b0, b1)},${Math.max(0, Math.min(1, a))})`;
}

/**
 * Local change (2026-11-25, the user's request: "do not open animation when the window is open",
 * meaning the orb inside the chat): the chat stays visible while Jarvis reads a reply aloud -
 * no orb. Only a small, still "Stop" button shows at the top centre, and Esc stops him too.
 * (SpeakingOrb below is kept, unused, in case it's wanted back: mount it in ChatArea again.
 * The voice bar's floating orb is unchanged.)
 */
export function SpeakingStop() {
  const ttsState = useTtsStore((s) => s.state);
  const active = ttsState !== 'idle';
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') useTtsStore.getState().stop(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [active]);
  if (!active) return null;
  return (
    <button
      type="button"
      onClick={() => useTtsStore.getState().stop()}
      title="Stop speaking (Esc)"
      className="absolute top-2 left-1/2 -translate-x-1/2 z-30 flex items-center gap-2 px-3 py-1.5 rounded-full text-xs cursor-pointer whitespace-nowrap"
      style={{
        background: 'var(--color-surface)',
        color: 'var(--color-text-secondary)',
        border: '1px solid var(--color-border)',
        boxShadow: 'var(--shadow-md)',
      }}
    >
      <span style={{ width: 8, height: 8, borderRadius: 2, background: 'var(--color-accent)' }} />
      {ttsState === 'loading' ? 'Getting his voice ready' : 'Speaking'} &middot; Stop (Esc)
    </button>
  );
}

/**
 * 2026-11-29 ("make the orb the main character when i speak in the app"): with `voice`, this is the
 * app's voice mode (lib/voiceMode.ts) - it covers the whole window while Jarvis listens (follows the
 * microphone), thinks (a calm swirl) and answers (follows his voice), with captions underneath.
 * Without it, it is the old read-aloud orb (not used in the chat since 2026-11-25).
 */
export function SpeakingOrb({ voice = false }: { voice?: boolean } = {}) {
  const ttsState = useTtsStore((s) => s.state);
  const vmActive = useVoiceMode((s) => s.active);
  const vmPhase = useVoiceMode((s) => s.phase);
  const heard = useVoiceMode((s) => s.heard);
  const reply = useVoiceMode((s) => s.reply);
  const note = useVoiceMode((s) => s.note);
  const active = voice ? vmActive : ttsState !== 'idle';
  const phaseRef = useRef(vmPhase);
  phaseRef.current = voice ? vmPhase : 'off';
  const [mounted, setMounted] = useState(false);
  const [shown, setShown] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef(ttsState);
  stateRef.current = ttsState;
  const mountedRef = useRef(false);
  mountedRef.current = mounted;
  const outroRef = useRef({ at: 0, len: OUTRO_MS });          // at = when the outro started (0 = none)
  const quickRef = useRef(false);                              // stopped by the user: quick outro
  const [outro, setOutro] = useState(false);

  const stopNow = () => {
    quickRef.current = true;
    if (voice) useVoiceMode.getState().stop();
    else useTtsStore.getState().stop();
  };

  // Fade in when speech starts. When it ends, play the outro, then fade out and stop drawing.
  useEffect(() => {
    if (active) {
      outroRef.current = { at: 0, len: OUTRO_MS };
      setOutro(false);
      setMounted(true);
      const id = requestAnimationFrame(() => setShown(true));
      return () => cancelAnimationFrame(id);
    }
    if (!mountedRef.current) return;                           // never shown
    const len = quickRef.current ? QUICK_OUTRO_MS : OUTRO_MS;
    quickRef.current = false;
    outroRef.current = { at: performance.now(), len };
    setOutro(true);
    const t1 = setTimeout(() => setShown(false), Math.max(0, len - 320));
    const t2 = setTimeout(() => {
      setMounted(false);
      setOutro(false);
      outroRef.current = { at: 0, len: OUTRO_MS };
    }, len + 150);
    return () => { clearTimeout(t1); clearTimeout(t2); };
  }, [active]);

  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') stopNow(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [active]);

  useEffect(() => {
    if (!mounted) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const css = Math.round(Math.min(460, window.innerWidth * 0.66, window.innerHeight * 0.62));
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const px = Math.round(css * dpr);
    canvas.width = px; canvas.height = px;
    canvas.style.width = `${css}px`; canvas.style.height = `${css}px`;
    const buf = document.createElement('canvas');
    buf.width = px; buf.height = px;
    const b = buf.getContext('2d')!;
    const scene = makeScene();
    const sparks: Spark[] = [];
    let pulses: number[] = [];
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 0.35 : 1;
    let level = 0, slow = 0, spin = 0, swirl = 0, lastPulse = 0, raf = 0;
    let burstDone = false, introDone = false;
    let born = performance.now();
    let last = born;

    const frame = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = (now - born) / 1000;
      // Intro: it 0..1; before UNFOLD only the igniting point, the imploding rings and the
      // inward streaks; then the orb unfolds (scale with overshoot) and fills in (grow).
      const it = Math.min(1, Math.max(0, t / INTRO_S));
      const unfold = it < UNFOLD ? 0 : (it - UNFOLD) / (1 - UNFOLD);
      const introScale = it >= 1 ? 1 : unfold <= 0 ? 0.04 : 0.04 + 0.96 * easeOutBack(unfold);
      let grow = it >= 1 ? 1 : Math.min(1, unfold / 0.55);
      grow = 1 - (1 - grow) ** 2;                                   // how formed the orb is
      const vp = phaseRef.current;                                  // voice mode phase ('off' otherwise)
      const speaking = stateRef.current === 'speaking' && (vp === 'off' || vp === 'speaking');
      const measured = vp === 'listening' ? getMicLevel() : speaking ? getSpeechLevel() : null;
      const target = vp === 'listening' ? 0.1 + 0.85 * (measured ?? 0)
        : vp === 'thinking' ? 0.16 + 0.07 * Math.sin(t * 3.1)
        : !speaking ? 0.06 : measured ?? 0.32 + 0.22 * Math.sin(t * 7.3) * Math.sin(t * 2.1 + 1);
      level += (target - level) * (target > level ? 0.45 : 0.12);
      slow += (level - slow) * 0.05;
      const lv = level;
      if (speaking && lv - slow > 0.12 && now - lastPulse > 280) { pulses.push(now); lastPulse = now; }

      // Outro: u runs 0..1. Before BURST everything spins up and is pulled in (gather), the orb
      // shrinks to a bright point; at BURST it bursts; after it (aft 0..1) only the flash,
      // shockwave, sparks and the dying core remain.
      const o = outroRef.current;
      const u = o.at ? Math.min(1, (now - o.at) / o.len) : 0;
      if (!o.at) burstDone = false;
      const gather = o.at ? smooth(u / 0.42) : 0;
      const aft = o.at && u > BURST ? (u - BURST) / (1 - BURST) : 0;
      const shrink = !o.at ? 1 : u < BURST ? 1 - 0.92 * (u / BURST) ** 2.2 : 0.08 * (1 - aft);
      const body = !o.at ? 1 : u < BURST ? 1 - 0.3 * gather : 0;
      const introSpin = it < 1 ? 5 * (1 - unfold) ** 2 : 0;       // spins fast as it unfolds, then settles

      spin += dt * (0.22 + lv * 1.0) * calm * (1 + 6 * gather + introSpin);
      swirl += dt * (0.9 + lv * 3.0) * calm * (1 + 4 * gather + introSpin);

      const c = px / 2;
      const R0 = px * 0.34 * (1 + lv * 0.07);
      const R = R0 * shrink * introScale;

      // Intro streaks: light rushing in from all round, arriving as the orb starts to unfold.
      if (!introDone) {
        introDone = true;
        const frames = UNFOLD * INTRO_S * 60;                      // ~60 frames a second
        const reach = (1 - 0.985 ** frames) / (1 - 0.985);         // distance per unit speed (sparks slow down)
        for (let i = 0; i < 64; i++) {
          const ang = (i / 64) * Math.PI * 2 + Math.random() * 0.1;
          const r0 = R0 * (1.05 + Math.random() * 0.4);
          const v = (r0 * 0.96) / reach;
          sparks.push({ x: c + Math.cos(ang) * r0, y: c + Math.sin(ang) * r0, vx: -Math.cos(ang) * v, vy: -Math.sin(ang) * v,
            life: 0, max: frames * (0.85 + Math.random() * 0.2), inward: true });
        }
      }
      const gain = (0.5 + lv * 0.8) * (0.3 + 0.7 * grow) * body;
      const P3 = (x: number, y: number, z: number, ax: number, ay: number): [number, number, number] => {
        const [rx, ry, rz] = rot(x, y, z, ax, ay);
        const p = 1 / (1.6 - rz * 0.35);
        return [c + rx * R * p * 1.6, c + ry * R * p * 1.6, rz];
      };
      b.globalCompositeOperation = 'source-over';
      b.clearRect(0, 0, px, px);
      b.globalCompositeOperation = 'lighter';
      b.lineCap = 'round';

      // Soft halo.
      let g = b.createRadialGradient(c, c, 0, c, c, Math.max(1, R * 1.4));
      g.addColorStop(0, `rgba(200,204,212,${(0.07 + lv * 0.14) * grow * (1 - u)})`);
      g.addColorStop(1, 'rgba(160,164,172,0)');
      b.fillStyle = g; b.fillRect(0, 0, px, px);

      // Globe lines: dotted latitude bands.
      for (const lat of [-1, -0.5, 0, 0.5, 1]) {
        const y0 = Math.sin(lat), cr = Math.cos(lat);
        let prev: [number, number, number] | null = null;
        for (let k = 0; k <= 48; k++) {
          const a = (k / 48) * Math.PI * 2;
          const p = P3(Math.cos(a) * cr, y0, Math.sin(a) * cr, 0.38, spin * 0.7);
          if (prev && k % 2) {
            const depth = (p[2] + 1) / 2;
            b.strokeStyle = tone(0.3, (0.05 + depth * 0.16) * gain);
            b.lineWidth = dpr;
            b.beginPath(); b.moveTo(prev[0], prev[1]); b.lineTo(p[0], p[1]); b.stroke();
          }
          prev = p;
        }
      }

      // Light fragments on tilted rings (front = brighter).
      for (const d of scene.dashes) {
        const ring = scene.rings[d.ring];
        const a = d.a0 + spin * ring.sp * 3;
        const ax = ring.tx + spin * 0.3, ay = ring.ty + spin;
        b.beginPath();
        let zSum = 0;
        for (let s = 0; s <= 5; s++) {
          const ang = a + (d.len * s) / 5;
          const p = P3(Math.cos(ang) * ring.r, Math.sin(ang) * ring.r, 0, ax, ay);
          zSum += p[2];
          if (s === 0) b.moveTo(p[0], p[1]); else b.lineTo(p[0], p[1]);
        }
        const depth = (zSum / 6 + 1) / 2;
        const fl = 0.75 + 0.25 * Math.sin(t * 6 + d.fl * 7);
        b.strokeStyle = tone(0.25 + depth * 0.6, (0.15 + depth * 0.75) * gain * fl);
        b.lineWidth = d.w * dpr * (0.55 + depth * 0.75);
        b.stroke();
      }

      // Data blocks: short thick bars on the shells that flicker on with the voice.
      b.lineCap = 'butt';
      for (const k of scene.blocks) {
        if (Math.sin(t * k.fq + k.fl * 9) < 0.35 - lv * 1.2) continue;
        const sp = Math.sin(k.ph), x0 = sp * Math.cos(k.th) * k.r, y0 = Math.cos(k.ph) * k.r, z0 = sp * Math.sin(k.th) * k.r;
        const tx = -Math.sin(k.th) * k.len, tz = Math.cos(k.th) * k.len;
        const p0 = P3(x0 - tx, y0, z0 - tz, 0.38, spin * 0.7), p1 = P3(x0 + tx, y0, z0 + tz, 0.38, spin * 0.7);
        const depth = (p0[2] + 1) / 2;
        b.strokeStyle = tone(0.35 + depth * 0.55, (0.15 + depth * 0.8) * gain);
        b.lineWidth = k.w * dpr * (0.5 + depth * 0.6);
        b.beginPath(); b.moveTo(p0[0], p0[1]); b.lineTo(p1[0], p1[1]); b.stroke();
      }
      b.lineCap = 'round';

      // The swirl: bright, tapering arcs sweeping round on tilted rings.
      const swirls: [number, number, number][] = [[0.95, 1, 1.9], [-0.6, -1, 1.2]];
      swirls.forEach(([tilt, dir, len], k) => {
        const a0 = swirl * dir * (1 + k * 0.35);
        let prev: [number, number, number] | null = null;
        for (let j = 0; j <= 20; j++) {
          const a = a0 - (len * j) / 20;
          const p = P3(Math.cos(a) * 0.62, Math.sin(a) * 0.62 * 0.92, 0, tilt, 0.3 + k);
          if (prev) {
            const f = 1 - j / 21;
            b.strokeStyle = tone(0.6 + 0.4 * f, (0.35 + 0.65 * f) * gain * (1 - k * 0.3));
            b.lineWidth = (1 + 5.5 * f) * dpr * (1 + lv * 0.6) * (1 - k * 0.35);
            b.beginPath(); b.moveTo(prev[0], prev[1]); b.lineTo(p[0], p[1]); b.stroke();
          }
          prev = p;
        }
      });

      // Lens ring and turning arcs round the core.
      b.strokeStyle = tone(0.8, 0.55 * gain + 0.15 * body);
      b.lineWidth = 1.4 * dpr;
      b.beginPath(); b.arc(c, c, R * 0.17, 0, Math.PI * 2); b.stroke();
      [0.25, 0.31].forEach((rr, k) => {
        const st = swirl * (k ? 1.6 : -1.2);
        b.strokeStyle = tone(0.6, (0.35 + lv * 0.45) * (0.4 + 0.6 * grow) * body);
        b.lineWidth = (1.8 - k * 0.6) * dpr;
        for (let q = 0; q < 3; q++) {
          b.beginPath(); b.arc(c, c, R * rr, st + (q * 2 * Math.PI) / 3, st + (q * 2 * Math.PI) / 3 + 1.2); b.stroke();
        }
      });

      // Ripples on louder words.
      pulses = pulses.filter((p0) => now - p0 < 900);
      for (const p0 of pulses) {
        const age = Math.max(0, (now - p0) / 900);
        b.strokeStyle = tone(0.7, 0.6 * (1 - age) ** 1.5);
        b.lineWidth = (2.2 * (1 - age) + 0.6) * dpr;
        b.beginPath(); b.arc(c, c, R * (0.35 + age), 0, Math.PI * 2); b.stroke();
      }

      // Embers orbiting the outside (in the outro they spiral in with everything else).
      for (const e of scene.embers) {
        const a = e.a + t * e.sp * calm + gather * 4 * Math.sign(e.sp);
        const rr = R0 * introScale * (1 - 0.88 * gather) * e.r * (1 + 0.04 * Math.sin(t * 2 + e.fl));
        const on = 0.5 + 0.5 * Math.sin(t * 4 + e.fl * 5);
        b.fillStyle = tone(0.5 + 0.5 * on, (0.25 + 0.65 * on) * gain);
        b.beginPath();
        b.arc(c + Math.cos(a) * rr, c + Math.sin(a) * rr * (0.55 + 0.45 * e.z), dpr * (0.8 + 1.4 * on * e.z), 0, Math.PI * 2);
        b.fill();
      }

      // Sparks thrown off when the voice is loud.
      const emit = speaking ? lv * 7 * calm : 0;
      for (let i = 0; i < emit; i++) {
        if (Math.random() > emit - i) break;
        const ang = Math.random() * Math.PI * 2, rr = R * (0.85 + Math.random() * 0.2);
        const v = (0.5 + Math.random() * 1.8) * dpr * (0.6 + lv);
        sparks.push({ x: c + Math.cos(ang) * rr, y: c + Math.sin(ang) * rr, vx: Math.cos(ang) * v, vy: Math.sin(ang) * v,
          life: 0, max: 22 + Math.random() * 40 });
      }
      // The burst: a ring of fast sparks thrown out of the collapsed core.
      if (o.at && u >= BURST && !burstDone) {
        burstDone = true;
        const n = o.len < OUTRO_MS ? 50 : 110;
        for (let i = 0; i < n; i++) {
          const ang = (i / n) * Math.PI * 2 + Math.random() * 0.12;
          const v = (2.5 + Math.random() * 7.5) * dpr * (o.len < OUTRO_MS ? 0.8 : 1);
          sparks.push({ x: c, y: c, vx: Math.cos(ang) * v, vy: Math.sin(ang) * v, life: 0, max: 26 + Math.random() * 38 });
        }
      }
      for (let i = sparks.length - 1; i >= 0; i--) {
        const s = sparks[i];
        s.life += 1; s.x += s.vx; s.y += s.vy; s.vx *= 0.985; s.vy *= 0.985;
        if (s.life > s.max) { sparks.splice(i, 1); continue; }
        const a = s.inward ? 0.3 + 0.7 * (s.life / s.max) : 1 - s.life / s.max;   // intro streaks brighten as they arrive
        b.strokeStyle = tone(0.8, a * 0.9);
        b.lineWidth = 1.2 * dpr;
        b.beginPath(); b.moveTo(s.x, s.y); b.lineTo(s.x - s.vx * 3, s.y - s.vy * 3); b.stroke();
      }

      // Intro: the igniting point of light (the streaks rushing in are sparks, above).
      // (2026-11-10: the user asked to remove the rings that closed in here.)
      if (it < 1) {
        const ig = smooth(it / 0.18) * (1 - smooth((it - UNFOLD) / 0.4));
        if (ig > 0.01) {
          const ir = R0 * (0.05 + 0.2 * smooth(it / UNFOLD));
          g = b.createRadialGradient(c, c, 0, c, c, ir);
          g.addColorStop(0, `rgba(255,255,255,${0.95 * ig})`);
          g.addColorStop(0.4, `rgba(140,215,255,${0.5 * ig})`);
          g.addColorStop(1, 'rgba(20,80,200,0)');
          b.fillStyle = g; b.beginPath(); b.arc(c, c, ir, 0, Math.PI * 2); b.fill();
        }
      }

      // Outro after the burst: a warm white flash (the sparks fly out, above).
      // (2026-11-10: the user asked to remove the shockwave rings that raced outwards here.)
      if (aft > 0) {
        const fl = Math.max(0, 1 - aft / 0.35);
        if (fl > 0) {
          const fr = R0 * (0.25 + 1.0 * (1 - fl));
          g = b.createRadialGradient(c, c, 0, c, c, fr);
          g.addColorStop(0, `rgba(255,255,255,${0.95 * fl})`);
          g.addColorStop(0.35, `rgba(140,215,255,${0.5 * fl})`);
          g.addColorStop(1, 'rgba(20,80,200,0)');
          b.fillStyle = g; b.beginPath(); b.arc(c, c, fr, 0, Math.PI * 2); b.fill();
        }
      }

      // Core (in the outro it brightens as the orb collapses, then dies away after the burst).
      const coreR = !o.at ? R * (0.06 + lv * 0.06)
        : u < BURST ? R0 * (0.06 + 0.1 * gather) : R0 * 0.16 * (1 - aft) ** 2;
      const coreA = !o.at ? grow : u < BURST ? 1 : (1 - aft) ** 1.5;
      if (coreR > 0.5) {
        g = b.createRadialGradient(c, c, 0, c, c, coreR * 2.4);
        g.addColorStop(0, `rgba(255,255,255,${0.95 * coreA})`);
        g.addColorStop(0.3, `rgba(140,215,255,${0.7 * coreA})`);
        g.addColorStop(1, 'rgba(20,80,200,0)');
        b.fillStyle = g; b.beginPath(); b.arc(c, c, coreR * 2.4, 0, Math.PI * 2); b.fill();
      }

      // Glow: blurred copies of the scene under a sharp one.
      ctx.globalCompositeOperation = 'source-over';
      ctx.clearRect(0, 0, px, px);
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = 0.7;
      ctx.filter = `blur(${Math.round(9 * dpr)}px)`; ctx.drawImage(buf, 0, 0);
      ctx.globalAlpha = 0.9;
      ctx.filter = `blur(${Math.round(2.5 * dpr)}px)`; ctx.drawImage(buf, 0, 0);
      ctx.globalAlpha = 1;
      ctx.filter = 'none'; ctx.drawImage(buf, 0, 0);
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    // Test hook: draw the orb as it would look at a given moment (used to check the outro
    // frame by frame, even where animations don't run).
    const w = window as unknown as { __jarvisOrb?: unknown };
    w.__jarvisOrb = {
      draw: (at: number) => { frame(at); cancelAnimationFrame(raf); },
      outro: outroRef,
      restart: (at: number) => {                     // replay the intro from time `at`
        born = last = at;
        introDone = burstDone = false;
        sparks.length = 0;
        pulses = [];
      },
    };
    return () => { cancelAnimationFrame(raf); delete w.__jarvisOrb; };
  }, [mounted]);

  if (!mounted) return null;
  return (
    <div
      onClick={() => { if (!outro) stopNow(); }}
      title={outro ? undefined : 'Click to stop'}
      className={`${voice ? 'fixed z-[60]' : 'absolute z-30'} inset-0 flex flex-col items-center justify-center cursor-pointer select-none`}
      style={{
        // Solid, so the chat text and message box are hidden while Jarvis speaks.
        background: 'radial-gradient(circle at 50% 46%, rgb(8,18,32), rgb(3,6,10) 70%)',
        opacity: shown ? 1 : 0,
        transition: 'opacity 400ms ease',
      }}
    >
      <canvas ref={canvasRef} aria-hidden="true" />
      {voice && (
        <div className="vm-captions" style={{ opacity: outro ? 0 : 1 }} aria-live="polite">
          <div className="vm-phase">
            {vmPhase === 'listening' ? 'Listening' : vmPhase === 'thinking' ? <>Thinking <AnswerTimer /></> : vmPhase === 'speaking' ? 'Jarvis' : ''}
          </div>
          {heard && <div className="vm-heard">“{heard}”</div>}
          {reply && <div className="vm-reply">{reply}</div>}
          {note && <div className="vm-note">{note}</div>}
        </div>
      )}
      <div
        className="mt-2 text-[10px] tracking-[0.3em] uppercase"
        style={{ color: 'rgba(140,215,255,0.45)', opacity: outro ? 0 : 1, transition: 'opacity 250ms ease' }}
      >
        Click or press Esc to stop
      </div>
    </div>
  );
}
