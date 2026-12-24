// Local change (2026-11-09): custom icons for the chat's two "Jarvis looks" buttons (the user asked
// for nicer icons that don't look alike). Outlines use the text colour; the part that "looks" is
// filled with a gradient from the theme accent to the second accent (2026-11-24: "Red and gold":
// gold-to-red in dark mode, red-to-gold in light; was violet-to-gold, accent-to-tan, then silver).
//   LensIcon   - a dashed selection box with a sparkle and a pointer: draw a box around something.
//   ScreenIcon - a monitor with an eye: look at the whole screen.
import { useId } from 'react';

type IconProps = { size?: number; className?: string };

function useGradient() {
  const id = `vg${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  const defs = (
    <defs>
      <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" style={{ stopColor: 'var(--color-accent)' }} />
        <stop offset="1" style={{ stopColor: 'var(--color-accent-purple)' }} />
      </linearGradient>
    </defs>
  );
  return { defs, paint: `url(#${id})` };
}

const base = {
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.8,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  'aria-hidden': true,
};

export function LensIcon({ size = 18, className }: IconProps) {
  const { defs, paint } = useGradient();
  return (
    <svg width={size} height={size} className={className} {...base}>
      {defs}
      {/* dashed selection box (open at the bottom-right, where the pointer is) */}
      <path d="M5 3a2 2 0 0 0-2 2" />
      <path d="M19 3a2 2 0 0 1 2 2" />
      <path d="M5 21a2 2 0 0 1-2-2" />
      <path d="M9 3h1.5M13.5 3h1.5M3 9v1.5M3 13.5v1.5M21 9v1.5M9 21h1.5" />
      {/* sparkle: Jarvis works out what it is */}
      <path d="M9.5 6.6l.8 2.1 2.1.8-2.1.8-.8 2.1-.8-2.1-2.1-.8 2.1-.8z" fill={paint} stroke="none" />
      {/* pointer */}
      <path
        d="M13.2 13.3a.55.55 0 0 1 .7-.7l8.3 3.2a.5.5 0 0 1-.03.94l-3.2 1a1 1 0 0 0-.66.66l-1 3.2a.5.5 0 0 1-.94.03z"
        fill={paint}
        stroke={paint}
        strokeWidth={1.2}
      />
    </svg>
  );
}

export function ScreenIcon({ size = 18, className }: IconProps) {
  const { defs, paint } = useGradient();
  return (
    <svg width={size} height={size} className={className} {...base}>
      {defs}
      {/* monitor */}
      <rect x="2.2" y="3.2" width="19.6" height="13.8" rx="2.6" />
      <path d="M12 17v3.6M8.2 20.8h7.6" />
      {/* eye */}
      <path
        d="M6.3 10.1C7.7 8 9.6 6.9 12 6.9s4.3 1.1 5.7 3.2c-1.4 2.1-3.3 3.2-5.7 3.2s-4.3-1.1-5.7-3.2z"
        stroke={paint}
        strokeWidth={1.6}
      />
      <circle cx="12" cy="10.1" r="1.75" fill={paint} stroke="none" />
    </svg>
  );
}
