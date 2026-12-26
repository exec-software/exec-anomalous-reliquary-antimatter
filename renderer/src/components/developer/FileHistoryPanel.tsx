import { History } from 'lucide-react';
import type { FileHistorySettings } from '../../types';

interface Props {
  value: FileHistorySettings;
  onChange: (next: FileHistorySettings) => void;
  disabled: boolean;
}

export function FileHistoryPanel({ value, onChange, disabled }: Props) {
  return (
    <div className="rounded-lg border border-line bg-surface-2 p-3">
      <label className="flex cursor-pointer items-start gap-2">
        <input
          type="checkbox"
          checked={value.enabled}
          disabled={disabled}
          onChange={(event) => onChange({ ...value, enabled: event.target.checked })}
          className="mt-1 accent-[rgb(var(--color-primary))]"
        />
        <span className="min-w-0">
          <span className="flex items-center gap-1.5 text-sm font-medium text-ink">
            <History size={14} className="text-primary" aria-hidden="true" />
            Keep local file history
            <span className="rounded-full bg-warning-bg px-1.5 py-0.5 text-[10px] font-normal text-warning">
              experimental
            </span>
          </span>
          <span className="mt-1 block text-xs leading-relaxed text-ink-2">
            Keep what a workspace file held before an approved Chat write. Antimatter stores the copy in this
            profile and evicts the oldest versions when the workspace reaches its storage budget.
            Chats with write access can share working files in <code>.antimatter/scratch</code> in the confirmed workspace.
          </span>
          <span className="mt-1.5 block text-xs leading-relaxed text-ink-3">
            Applies to the Chat tools that create and edit files. If Antimatter cannot save the previous version,
            it refuses the write.
          </span>
        </span>
      </label>
    </div>
  );
}
