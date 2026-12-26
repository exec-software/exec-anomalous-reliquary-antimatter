import { Camera } from 'lucide-react';

export function ScreenCapturePanel({ available, withoutAsking, disabled, onChange }: {
  available: { named: boolean; window: boolean; screen: boolean } | null;
  withoutAsking: boolean;
  disabled: boolean;
  onChange: (enabled: boolean) => void;
}) {
  const portal = available?.window || available?.screen;
  const targets = available?.screen && available.window ? 'a window or the entire screen'
    : available?.screen ? 'the entire screen' : 'a window';
  return (
    <div className="rounded-lg border border-line bg-surface-2 p-3">
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          checked={withoutAsking}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
          className="mt-1 accent-[rgb(var(--color-primary))]"
        />
        <span className="min-w-0">
          <span className="flex items-center gap-1.5 text-sm font-medium text-ink">
            <Camera size={14} className="text-primary" aria-hidden="true" />
            Take screenshots without asking in Chat
          </span>
          <span className="mt-1 block text-xs leading-relaxed text-ink-2">
            Full access can capture a verified Antimatter window. This setting also skips Chat approval for other
            screenshots in Full access. Ask first always asks in Chat and Read only cannot save screenshots.
            Portal captures still require the system chooser. Screenshots are saved in the confirmed workspace.
          </span>
        </span>
      </label>
      <p className="ml-6 mt-2 text-xs leading-relaxed text-ink-2">
        {available === null && 'Checking screenshot support…'}
        {available?.named && 'This desktop supports capturing a window by title. '}
        {portal && `The system chooser can capture ${targets}.`}
        {available && !available.named && !portal && 'Screenshots are unavailable in this session.'}
      </p>
    </div>
  );
}
