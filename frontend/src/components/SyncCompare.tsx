import { useEffect, useRef, useState } from "react";

export interface Clip {
  id: string;
  label: string;
  url: string;
  offset: number; // seconds into the file where the shot starts (a take's head handle)
}

// Two clips side by side, played from the same moment of the shot by one control.
export default function SyncCompare({ left, right, length }: { left: Clip; right: Clip; length: number }) {
  const a = useRef<HTMLVideoElement>(null);
  const b = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [at, setAt] = useState(0);

  const seek = (t: number) => {
    setAt(t);
    if (a.current) a.current.currentTime = left.offset + t;
    if (b.current) b.current.currentTime = right.offset + t;
  };

  useEffect(() => {
    setPlaying(false);
    a.current?.pause();
    b.current?.pause();
    seek(0);
    // Start again whenever either side shows a different clip.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [left.id, right.id]);

  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    const tick = () => {
      const [va, vb] = [a.current, b.current];
      if (va && vb) {
        const t = va.currentTime - left.offset;
        // The right side follows the left; nudge it when they drift apart.
        if (Math.abs(vb.currentTime - right.offset - t) > 0.08 && !vb.ended) vb.currentTime = right.offset + t;
        setAt(Math.min(t, length));
        if (t >= length || va.ended) {
          va.pause();
          vb.pause();
          setPlaying(false);
          return;
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, left.offset, right.offset, length]);

  async function toggle() {
    if (playing) {
      a.current?.pause();
      b.current?.pause();
      return setPlaying(false);
    }
    if (at >= length - 0.05) seek(0);
    try {
      await Promise.all([a.current?.play(), b.current?.play()]);
      setPlaying(true);
    } catch {
      setPlaying(false); // the browser refused or a file is missing
    }
  }

  return (
    <div className="compare">
      <div className="compare-pair">
        <figure>
          <video ref={a} src={left.url} muted playsInline preload="auto" onLoadedMetadata={() => seek(0)} />
          <figcaption className="muted small">{left.label}</figcaption>
        </figure>
        <figure>
          <video ref={b} src={right.url} muted playsInline preload="auto" onLoadedMetadata={() => seek(0)} />
          <figcaption className="muted small">{right.label}</figcaption>
        </figure>
      </div>
      <div className="compare-controls">
        <button className="small" onClick={toggle}>
          {playing ? "Pause" : "Play both"}
        </button>
        <input type="range" min={0} max={length} step={0.01} value={at} onChange={(e) => seek(Number(e.target.value))} aria-label="Position in the shot" />
        <span className="muted small num">
          {at.toFixed(1)} / {length.toFixed(1)}s
        </span>
      </div>
    </div>
  );
}
