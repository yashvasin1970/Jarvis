import { useId } from 'react';

// Local change (2026-11-25, UI redesign): Jarvis's mark - a small arc-reactor emblem in the
// Red and gold palette. It sits beside each reply and on the home screen; while Jarvis is working
// (`active`) the ring of coils turns and the core glows (no motion if the PC asks for reduced
// motion). Colours come from --color-mark / --color-mark-core (gold in dark and light mode).

interface Props {
  size?: number;
  active?: boolean;
  className?: string;
  title?: string;
}

export function JarvisMark({ size = 24, active = false, className = '', title }: Props) {
  const id = `jm${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  const seg = (2 * Math.PI * 15) / 10; // ten coils on a radius-15 ring
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      className={`jarvis-mark shrink-0 ${className}`}
      data-active={active ? 'true' : 'false'}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <defs>
        <radialGradient id={`${id}-core`} cx="50%" cy="50%" r="50%">
          <stop offset="0%" style={{ stopColor: 'var(--color-mark-core)' }} />
          <stop offset="58%" style={{ stopColor: 'var(--color-mark)' }} />
          <stop offset="100%" style={{ stopColor: 'var(--color-mark)', stopOpacity: 0 }} />
        </radialGradient>
      </defs>
      <circle cx="24" cy="24" r="22" fill="none" style={{ stroke: 'var(--color-mark)' }} strokeOpacity="0.38" strokeWidth="1.4" />
      <g className="jm-coils">
        <circle
          cx="24"
          cy="24"
          r="15"
          fill="none"
          style={{ stroke: 'var(--color-mark)' }}
          strokeWidth="5.5"
          strokeDasharray={`${seg * 0.6} ${seg * 0.4}`}
        />
      </g>
      <circle cx="24" cy="24" r="10.2" fill="none" style={{ stroke: 'var(--color-mark)' }} strokeOpacity="0.5" strokeWidth="1" />
      <circle className="jm-core" cx="24" cy="24" r="8.5" fill={`url(#${id}-core)`} />
    </svg>
  );
}
