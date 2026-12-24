import { useEffect, useRef } from 'react';
import { makeScene, rot, tone } from './Chat/SpeakingOrb';

// Local change (2026-11-25, the user's request: "that orb rotating while generating make it into
// the animated one"): while Jarvis is working on a reply, a small version of his animated
// orb (blue since the user chose "black with blue" the same day) (the one from the voice pop-up and SpeakingOrb) turns beside it instead of
// the spinning reactor emblem: rings of light turning in 3D, flickering data blocks, a sweeping
// swirl, turning arcs round a glowing core and orbiting embers, gently "breathing" while he
// thinks. Fewer pieces than the big orb so it stays crisp at this size; slower if the PC asks
// for reduced motion. The first frame is drawn at once, so it never shows empty.

interface Props {
  size?: number;
  className?: string;
}

export function WorkingOrb({ size = 44, className = '' }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const px = Math.round(size * dpr);
    canvas.width = px;
    canvas.height = px;
    const buf = document.createElement('canvas');
    buf.width = px;
    buf.height = px;
    const b = buf.getContext('2d');
    if (!b) return;

    const scene = makeScene();
    const dashes = scene.dashes.filter((_, i) => i % 2 === 0);
    const blocks = scene.blocks.filter((_, i) => i % 3 === 0);
    const embers = scene.embers.slice(0, 20);
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 0.3 : 1;
    const k = Math.max(0.4, Math.min(1, size / 90)); // line widths scale with the size
    const born = performance.now() - 300; // starts nearly grown (it appears with the reply)
    let last = born, spin = 0, swirl = 0, raf = 0;

    const frame = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = (now - born) / 1000;
      const lv = 0.38 + 0.22 * Math.sin(t * 3.3) * Math.sin(t * 1.4 + 1); // thinking "breath"
      const grow = 1 - (1 - Math.min(1, t / 0.45)) ** 2;                   // quick grow-in
      spin += dt * (0.55 + lv) * calm;
      swirl += dt * (1.7 + lv * 2.4) * calm;

      const c = px / 2;
      const R = px * 0.36 * (0.55 + 0.45 * grow) * (1 + lv * 0.05);
      const gain = (0.55 + lv * 0.7) * (0.35 + 0.65 * grow);
      const P3 = (x: number, y: number, z: number, ax: number, ay: number): [number, number, number] => {
        const [rx, ry, rz] = rot(x, y, z, ax, ay);
        const p = 1 / (1.6 - rz * 0.35);
        return [c + rx * R * p * 1.6, c + ry * R * p * 1.6, rz];
      };

      b.globalCompositeOperation = 'source-over';
      b.clearRect(0, 0, px, px);
      b.globalCompositeOperation = 'lighter';
      b.lineCap = 'round';

      // Warm halo.
      let g = b.createRadialGradient(c, c, 0, c, c, Math.max(1, R * 1.35));
      g.addColorStop(0, `rgba(60,160,255,${(0.12 + lv * 0.16) * grow})`);
      g.addColorStop(1, 'rgba(10,40,120,0)');
      b.fillStyle = g;
      b.fillRect(0, 0, px, px);

      // Light fragments on tilted rings turning in 3D (front = brighter).
      for (const d of dashes) {
        const ring = scene.rings[d.ring];
        const a = d.a0 + spin * ring.sp * 3;
        const ax = ring.tx + spin * 0.3, ay = ring.ty + spin;
        b.beginPath();
        let zSum = 0;
        for (let s = 0; s <= 4; s++) {
          const ang = a + (d.len * s) / 4;
          const p = P3(Math.cos(ang) * ring.r, Math.sin(ang) * ring.r, 0, ax, ay);
          zSum += p[2];
          if (s === 0) b.moveTo(p[0], p[1]); else b.lineTo(p[0], p[1]);
        }
        const depth = (zSum / 5 + 1) / 2;
        const fl = 0.75 + 0.25 * Math.sin(t * 6 + d.fl * 7);
        b.strokeStyle = tone(0.25 + depth * 0.6, (0.18 + depth * 0.75) * gain * fl);
        b.lineWidth = d.w * dpr * k * (0.55 + depth * 0.75);
        b.stroke();
      }

      // Data blocks flickering on the shells.
      b.lineCap = 'butt';
      for (const q of blocks) {
        if (Math.sin(t * q.fq + q.fl * 9) < 0.35 - lv * 1.2) continue;
        const sp = Math.sin(q.ph);
        const x0 = sp * Math.cos(q.th) * q.r, y0 = Math.cos(q.ph) * q.r, z0 = sp * Math.sin(q.th) * q.r;
        const tx = -Math.sin(q.th) * q.len, tz = Math.cos(q.th) * q.len;
        const p0 = P3(x0 - tx, y0, z0 - tz, 0.38, spin * 0.7), p1 = P3(x0 + tx, y0, z0 + tz, 0.38, spin * 0.7);
        const depth = (p0[2] + 1) / 2;
        b.strokeStyle = tone(0.35 + depth * 0.55, (0.15 + depth * 0.8) * gain);
        b.lineWidth = q.w * dpr * k * (0.5 + depth * 0.6);
        b.beginPath(); b.moveTo(p0[0], p0[1]); b.lineTo(p1[0], p1[1]); b.stroke();
      }
      b.lineCap = 'round';

      // The swirl: bright tapering arcs sweeping round.
      const swirls: [number, number, number][] = [[0.95, 1, 1.9], [-0.6, -1, 1.2]];
      swirls.forEach(([tilt, dir, len], n) => {
        const a0 = swirl * dir * (1 + n * 0.35);
        let prev: [number, number, number] | null = null;
        for (let j = 0; j <= 16; j++) {
          const a = a0 - (len * j) / 16;
          const p = P3(Math.cos(a) * 0.62, Math.sin(a) * 0.62 * 0.92, 0, tilt, 0.3 + n);
          if (prev) {
            const f = 1 - j / 17;
            b.strokeStyle = tone(0.6 + 0.4 * f, (0.35 + 0.65 * f) * gain * (1 - n * 0.3));
            b.lineWidth = (1 + 5.5 * f) * dpr * k * (1 + lv * 0.6) * (1 - n * 0.35);
            b.beginPath(); b.moveTo(prev[0], prev[1]); b.lineTo(p[0], p[1]); b.stroke();
          }
          prev = p;
        }
      });

      // Turning arcs round the core.
      [0.25, 0.33].forEach((rr, n) => {
        const st = swirl * (n ? 1.6 : -1.2);
        b.strokeStyle = tone(0.65, (0.4 + lv * 0.45) * grow);
        b.lineWidth = (1.8 - n * 0.6) * dpr * k * 1.3;
        for (let q = 0; q < 3; q++) {
          b.beginPath();
          b.arc(c, c, R * rr, st + (q * 2 * Math.PI) / 3, st + (q * 2 * Math.PI) / 3 + 1.2);
          b.stroke();
        }
      });

      // Embers orbiting outside.
      for (const e of embers) {
        const a = e.a + t * e.sp * 2.2 * calm;
        const rr = R * e.r * (1 + 0.04 * Math.sin(t * 2 + e.fl));
        const on = 0.5 + 0.5 * Math.sin(t * 4 + e.fl * 5);
        b.fillStyle = tone(0.5 + 0.5 * on, (0.3 + 0.65 * on) * gain);
        b.beginPath();
        b.arc(c + Math.cos(a) * rr, c + Math.sin(a) * rr * (0.55 + 0.45 * e.z), dpr * k * (0.9 + 1.6 * on * e.z), 0, Math.PI * 2);
        b.fill();
      }

      // Glowing core.
      const coreR = R * (0.075 + lv * 0.05);
      g = b.createRadialGradient(c, c, 0, c, c, coreR * 2.4);
      g.addColorStop(0, `rgba(235,250,255,${0.85 * grow})`);
      g.addColorStop(0.3, `rgba(140,215,255,${0.6 * grow})`);
      g.addColorStop(1, 'rgba(20,80,200,0)');
      b.fillStyle = g;
      b.beginPath(); b.arc(c, c, coreR * 2.4, 0, Math.PI * 2); b.fill();

      // Glow: a blurred copy under a sharp one.
      ctx.globalCompositeOperation = 'source-over';
      ctx.clearRect(0, 0, px, px);
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = 0.6;
      ctx.filter = `blur(${Math.max(1, Math.round(3 * dpr * k))}px)`;
      ctx.drawImage(buf, 0, 0);
      ctx.globalAlpha = 1;
      ctx.filter = 'none';
      ctx.drawImage(buf, 0, 0);
      raf = requestAnimationFrame(frame);
    };
    frame(performance.now()); // the first frame straight away (it also queues the next one)
    return () => cancelAnimationFrame(raf);
  }, [size]);

  return (
    <canvas
      ref={ref}
      className={`working-orb shrink-0 ${className}`}
      style={{ width: size, height: size }}
      role="img"
      aria-label="Jarvis is working"
    />
  );
}
