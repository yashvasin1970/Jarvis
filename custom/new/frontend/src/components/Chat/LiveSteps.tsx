import { Check, CircleDashed, LoaderCircle, X } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import { toolLabel } from '../../lib/toolLabels';
import type { LiveStep } from '../../types';

// Local change (2026-12-24, "when he is working on a problem make show like this"): the steps Jarvis is
// taking, under the answer while he works. The server ticks them off as they really happen
// (server/answer_plan.py); the list goes away when the answer is finished.

const ICON = { pending: CircleDashed, active: LoaderCircle, done: Check, failed: X };
const SAID = { pending: 'to do', active: 'doing now', done: 'done', failed: "didn't work" };

export function StepList({ steps }: { steps: LiveStep[] }) {
  return (
    <ol className="live-steps" aria-label="What Jarvis is doing">
      {steps.map((s, i) => {
        const Icon = ICON[s.status];
        return (
          <li key={i} className={`is-${s.status}${s.part ? ' is-part' : ''}`} aria-current={s.status === 'active' ? 'step' : undefined}>
            <Icon size={s.part ? 15 : 18} strokeWidth={1.75} aria-hidden="true" />
            <span>{s.text || toolLabel(s.tool ?? '')}</span>
            <span className="sr-only">({SAID[s.status]})</span>
          </li>
        );
      })}
    </ol>
  );
}

export function LiveSteps() {
  const steps = useAppStore((s) => s.streamState.steps);
  return steps && steps.length > 0 ? <StepList steps={steps} /> : null;
}
