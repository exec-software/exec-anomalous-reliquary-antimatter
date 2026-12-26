import { useState } from 'react';
import { switchSurface } from '../../surfacePreference';

export function LambdaSection() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Desktop interface</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        You’re using the classic interface. Switch to Lambda to arrange chats, tools and pages on the Core.
        You can switch back in Lambda Settings.
      </p>
      <button type="button" disabled={pending} className="rounded-lg border border-line bg-surface-2 px-3 py-2 text-sm text-ink"
        onClick={() => {
          setPending(true);
          setError('');
          void switchSurface('lambda').catch(() => {
            setPending(false);
            setError('Could not save your interface choice. Please try again.');
          });
        }}>Switch to Lambda</button>
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
