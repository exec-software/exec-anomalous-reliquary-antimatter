import { useEffect, useRef, useState } from 'react';

interface Props {
  productionId?: string;
  shotId?: string;
  takeId: string;
  label?: string;
  className: string;
}

export function OwnedMovieVideo({ productionId, shotId, takeId, label, className }: Props) {
  const player = useRef<HTMLVideoElement>(null);
  const [visible, setVisible] = useState(false);
  const [source, setSource] = useState('');
  const [problem, setProblem] = useState('');

  useEffect(() => {
    const element = player.current;
    if (!element) return;
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setSource('');
    setProblem('');
    if (!visible) return;
    let current = true;
    void window.electronAPI.movie.videoUrl(productionId ?? null, shotId ?? null, takeId)
      .then((url) => { if (current) setSource(url); })
      .catch((cause: unknown) => {
        if (current) setProblem(cause instanceof Error ? cause.message : 'The Movie clip could not be loaded.');
      });
    return () => { current = false; };
  }, [visible, productionId, shotId, takeId]);

  return (
    <div className="min-w-0">
      <video ref={player} controls preload="metadata" aria-label={label} src={source || undefined}
        className={className} onError={() => { if (source) setProblem('The Movie clip could not be played.'); }}
        data-movie-take={takeId} />
      {problem && <p role="alert" className="mt-1 text-xs text-danger">{problem}</p>}
    </div>
  );
}
