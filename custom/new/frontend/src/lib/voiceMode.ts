/**
 * Local change (2026-11-29, "make the orb the main character when i speak in the app, the pop up
 * should not appear"): talking to Jarvis inside the app. The big orb (SpeakingOrb in voice mode)
 * fills the window while he listens, thinks and answers; the voice bar pop-up stays away.
 *
 * Started by the command center's orb (or Space), the reactor mark on the home screen, or the voice
 * bar itself when "Hey Jarvis" / Ctrl+Shift is used while this window is in front (it leaves a
 * request the app picks up from /v1/command/voice-request). While it's on, the app tells the
 * server every few seconds (/v1/command/voice-active) so the voice bar ignores the wake word.
 *
 * One turn: record until you stop talking (about a second of quiet) -> /v1/speech/transcribe ->
 * /v1/chat/completions -> speak the answer (lib/tts, so the orb follows his voice). Then it listens
 * again for a follow-up; silence, "stop", "thanks" or a click/Esc ends it.
 */
import { create } from 'zustand';
import { apiFetch, transcribeAudio } from './api';
import { useTtsStore } from './tts';

export type VoicePhase = 'off' | 'listening' | 'thinking' | 'speaking';

interface VoiceModeStore {
  active: boolean;
  phase: VoicePhase;
  heard: string;
  reply: string;
  note: string;
  start: (firstText?: string) => void;
  stop: () => void;
}

const VOICE_HINT =
  "The user is talking to you out loud through the Jarvis app's voice mode on their Windows PC. Answer in at "
  + 'most two or three short sentences that sound natural when spoken: no lists, tables, links or markdown. '
  + 'Use your tools when the request needs them (weather, PC, email, reminders, opening apps...). Never state a '
  + 'number or fact you did not get from a tool or the conversation.';
const END_WORDS = /^(stop|cancel|that'?s all|that is all|thanks?( you)?|thank you jarvis|never ?mind|goodbye|bye)\b/i;

let stream: MediaStream | null = null;
let micCtx: AudioContext | null = null;
let micAnalyser: AnalyserNode | null = null;
let micBuf: Float32Array<ArrayBuffer> | null = null;
let recorder: MediaRecorder | null = null;
let heartbeat: number | null = null;
let controller: AbortController | null = null;
let run = 0;
let history: { role: 'user' | 'assistant'; content: string }[] = [];
let model = '';

/** How loud the microphone is right now, 0..1 (for the orb while it listens). */
export function getMicLevel(): number | null {
  if (!micAnalyser || !micBuf) return null;
  micAnalyser.getFloatTimeDomainData(micBuf);
  let sum = 0;
  for (let i = 0; i < micBuf.length; i++) sum += micBuf[i] * micBuf[i];
  return Math.min(1, Math.sqrt(sum / micBuf.length) * 8);
}

async function openMic(): Promise<void> {
  if (stream) return;
  stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  micCtx = new AudioContext();
  const src = micCtx.createMediaStreamSource(stream);
  micAnalyser = micCtx.createAnalyser();
  micAnalyser.fftSize = 1024;
  micBuf = new Float32Array(micAnalyser.fftSize);
  src.connect(micAnalyser);
}

function closeMic(): void {
  try { recorder?.state === 'recording' && recorder.stop(); } catch { /* already stopped */ }
  recorder = null;
  stream?.getTracks().forEach((t) => t.stop());
  stream = null;
  void micCtx?.close().catch(() => {});
  micCtx = null;
  micAnalyser = null;
  micBuf = null;
}

/** Record one request: waits up to `waitMs` for speech, then stops after ~1.1 s of quiet. */
async function listen(waitMs: number, mine: number): Promise<Blob | null> {
  await openMic();
  if (!stream || mine !== run) return null;
  const chunks: Blob[] = [];
  const rec = new MediaRecorder(stream);
  recorder = rec;
  rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  const stopped = new Promise<void>((resolve) => { rec.onstop = () => resolve(); });
  rec.start(100);
  const t0 = performance.now();
  let noise = 0, samples = 0, started = 0, lastVoice = 0;
  await new Promise<void>((resolve) => {
    const tick = window.setInterval(() => {
      const now = performance.now();
      const lv = getMicLevel() ?? 0;
      if (mine !== run) { window.clearInterval(tick); resolve(); return; }
      if (now - t0 < 350) { noise += lv; samples += 1; return; }        // the room's own level
      const floor = samples ? noise / samples : 0.02;
      const voice = lv > Math.max(0.07, floor * 2.6);
      if (voice) { lastVoice = now; if (!started) started = now; }
      const done = started
        ? (now - lastVoice > 1100 && now - started > 400) || now - started > 20000
        : now - t0 > waitMs;
      if (done) { window.clearInterval(tick); resolve(); }
    }, 50);
  });
  try { rec.stop(); } catch { /* already stopped */ }
  await stopped;
  recorder = null;
  if (mine !== run || !started) return null;
  return new Blob(chunks, { type: rec.mimeType || 'audio/webm' });
}

async function think(text: string, mine: number): Promise<string> {
  controller = new AbortController();
  if (!model) {
    try { model = (await (await apiFetch('/v1/info', { signal: controller.signal })).json()).model || ''; } catch { /* default */ }
  }
  history.push({ role: 'user', content: text });
  const r = await apiFetch('/v1/chat/completions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal: controller.signal,
    body: JSON.stringify({
      model, stream: false, temperature: 0.5, max_tokens: 600,
      messages: [{ role: 'system', content: VOICE_HINT }, ...history.slice(-10)],
    }),
  });
  if (mine !== run) return '';
  const data = await r.json();
  const answer: string = (data?.choices?.[0]?.message?.content || '').trim();
  if (answer) history.push({ role: 'assistant', content: answer });
  return answer;
}

function speak(text: string, mine: number): Promise<void> {
  return new Promise((resolve) => {
    const tts = useTtsStore.getState();
    let started = false;
    const unsub = useTtsStore.subscribe((s) => {
      if (s.state !== 'idle') started = true;
      if ((started && s.state === 'idle') || mine !== run) { unsub(); resolve(); }
    });
    void tts.speak(`voice-${Date.now()}`, text).then(() => {
      if (!started && useTtsStore.getState().state === 'idle') { unsub(); resolve(); }   // failed to play
    });
  });
}

export const useVoiceMode = create<VoiceModeStore>((set, get) => ({
  active: false,
  phase: 'off',
  heard: '',
  reply: '',
  note: '',

  start: (firstText?: string) => {
    if (get().active) return;
    useTtsStore.getState().stop();
    run += 1;
    const mine = run;
    history = [];
    set({ active: true, phase: firstText ? 'thinking' : 'listening', heard: firstText || '', reply: '', note: '' });
    const beat = () => { void apiFetch('/v1/command/voice-active', { method: 'POST' }).catch(() => {}); };
    beat();
    heartbeat = window.setInterval(beat, 3000);

    void (async () => {
      let text = (firstText || '').trim();
      let first = true;
      try {
        while (mine === run) {
          if (!text) {
            set({ phase: 'listening', note: first ? '' : 'Anything else?' });
            const blob = await listen(first ? 8000 : 6000, mine);
            if (mine !== run) return;
            if (!blob) { if (first) set({ note: "I didn't hear anything." }); break; }
            set({ phase: 'thinking', note: '' });
            // Right after Jarvis starts, his hearing can take a while to load: say so.
            const slow = window.setTimeout(() => { if (mine === run) set({ note: 'My hearing is still warming up, one moment…' }); }, 6000);
            try {
              text = ((await transcribeAudio(blob)).text || '').trim();
            } finally {
              window.clearTimeout(slow);
            }
            set({ note: '' });
            if (mine !== run) return;
            if (!text) { set({ note: "Sorry, I didn't catch that." }); break; }
          }
          set({ heard: text, reply: '', phase: 'thinking', note: '' });
          if (END_WORDS.test(text)) break;
          let answer = '';
          try {
            answer = await think(text, mine);
          } catch {
            if (mine !== run) return;
            answer = "Sorry, sir, I couldn't reach my brain just now.";
          }
          if (mine !== run) return;
          if (!answer) break;
          set({ reply: answer, phase: 'speaking' });
          await speak(answer, mine);
          text = '';
          first = false;
        }
      } catch (err) {
        if (mine === run) {
          const name = (err as DOMException)?.name;
          set({ note: name === 'NotAllowedError' ? 'The microphone is blocked for Jarvis.' : 'Voice mode stopped.' });
        }
      }
      if (mine === run) {
        await new Promise((r) => window.setTimeout(r, get().note ? 1600 : 300));
        if (mine === run) get().stop();
      }
    })();
  },

  stop: () => {
    run += 1;
    controller?.abort();
    controller = null;
    if (heartbeat) window.clearInterval(heartbeat);
    heartbeat = null;
    closeMic();
    useTtsStore.getState().stop();
    set({ active: false, phase: 'off' });
  },
}));
