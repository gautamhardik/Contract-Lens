import { useEffect, useId, useRef, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';

const NAME = 'ContractLens';
const SWEEP_SECONDS = 3.7;
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const easeInOut = (x) => (x < 0.5 ? 4 * x ** 3 : 1 - (-2 * x + 2) ** 3 / 2);
const easeBack = (x) => 1 + 2.2 * (x - 1) ** 3 + 1.2 * (x - 1) ** 2;

/** The lens drawn around its own centre (0,0): ring, glass, handle, and the amber dot of evidence. */
function LensShape({ id, dotRef, glint = true }) {
  return (
    <>
      <defs>
        <linearGradient id={id} x1="-33" y1="-33" x2="33" y2="33" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#8b6cff" />
          <stop offset="0.5" stopColor="#5e9bff" />
          <stop offset="1" stopColor="#2fd6f0" />
        </linearGradient>
      </defs>
      <line x1="25" y1="25" x2="34" y2="34" stroke="var(--text-muted)" strokeWidth="6" />
      <line x1="35" y1="35" x2="54" y2="54" stroke="var(--accent)" strokeWidth="11" strokeLinecap="round" />
      <circle r="32" fill="#5e9bff" fillOpacity="0.1" stroke={`url(#${id})`} strokeWidth="7" />
      {glint && <path d="M-20 -9 A22 22 0 0 1 -7 -21" fill="none" stroke="#fff" strokeOpacity="0.7" strokeWidth="3" strokeLinecap="round" />}
      <circle ref={dotRef} r="8.5" fill="var(--evidence)" />
    </>
  );
}

/** The logo on its own. */
export function BrandMark({ className = '' }) {
  const id = useId();
  return (
    <svg className={`brand__mark ${className}`} viewBox="-37 -37 98 98" aria-hidden="true">
      <LensShape id={id} glint={false} />
    </svg>
  );
}

/**
 * The name with its lens. `play` runs the sweep: the lens crosses the blurred name, brings
 * each letter into focus, then settles in front of it as the logo. At rest it is plain text
 * and an SVG, so nothing keeps running.
 */
export function Wordmark({ play = false, replayOnHover = false, centered = false, onDone }) {
  const id = useId();
  const reduce = useReducedMotion();
  const root = useRef(null);
  const lens = useRef(null);
  const dot = useRef(null);
  const frame = useRef(0);
  const doneRef = useRef(onDone);
  useEffect(() => {
    doneRef.current = onDone;
  }, [onDone]);

  const draw = (t) => {
    const el = root.current;
    if (!el || !lens.current) return;
    const text = el.querySelector('.wordmark__text');
    const H = parseFloat(getComputedStyle(el).fontSize);
    const k = H / 62;
    const W = text.offsetWidth;
    const mid = text.offsetHeight / 2;
    const sweep = easeInOut(clamp((t - 0.45) / 2.1));
    const settle = easeInOut(clamp((t - 2.65) / 0.8));
    const lensX = -6 * k + sweep * (W + 12 * k);
    let x = lensX;
    let y = mid - Math.sin(sweep * Math.PI) * 5 * k;
    let s = 1.12 * k * Math.max(0, easeBack(clamp(t / 0.5)));
    let turn = -14 + sweep * 22;
    x += (-70 * k - x) * settle;
    y += (mid - 8 * k - y) * settle - Math.sin(settle * Math.PI) * 58 * k;
    s += (0.88 * k - s) * settle;
    turn *= 1 - settle;
    lens.current.setAttribute('transform', `translate(${x} ${y}) rotate(${turn}) scale(${Math.max(0.001, s)})`);
    dot.current.setAttribute('opacity', clamp((settle - 0.6) / 0.4));
    if (centered) text.style.left = `${-51 * k * (1 - settle)}px`;
    [...text.children].forEach((letter) => {
      const d = letter.offsetLeft + letter.offsetWidth / 2 - lensX;
      const focus = settle > 0 ? 1 : t < 0.25 ? 0 : clamp((26 * k - d) / (44 * k));
      const near = t > 0.35 && settle < 0.3 ? Math.exp(-((d / (27 * k)) ** 2)) * (1 - settle / 0.3) : 0;
      letter.style.filter = focus > 0.98 ? '' : `blur(${(1 - focus) * 7 * k}px)`;
      letter.style.opacity = focus > 0.98 ? '' : 0.22 + 0.78 * focus;
      letter.style.transform = near > 0.01 ? `scale(${1 + 0.32 * near}) translateY(${-2 * near * k}px)` : '';
    });
  };

  const run = () => {
    cancelAnimationFrame(frame.current);
    let start = null;
    const tick = (now) => {
      start ??= now;
      const t = (now - start) / 1000;
      draw(Math.min(t, SWEEP_SECONDS));
      if (t < SWEEP_SECONDS) frame.current = requestAnimationFrame(tick);
      else {
        frame.current = 0;
        doneRef.current?.();
      }
    };
    draw(0);
    frame.current = requestAnimationFrame(tick);
  };

  useEffect(() => {
    let cancelled = false;
    // Letter positions are only right once the web font is in.
    const ready = document.fonts?.ready ?? Promise.resolve();
    draw(play && !reduce ? 0 : SWEEP_SECONDS);
    ready.then(() => {
      if (cancelled) return;
      if (play && !reduce) run();
      else draw(SWEEP_SECONDS);
    });
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame.current);
      frame.current = 0;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [play, reduce]);

  return (
    <span
      ref={root}
      className="wordmark"
      onMouseEnter={replayOnHover && !reduce ? () => { if (!frame.current) run(); } : undefined}
    >
      <span className="sr-only">{NAME}</span>
      <span className="wordmark__text" aria-hidden="true">
        {[...NAME].map((c, i) => <span key={i} className={i >= 8 ? 'wordmark__lens' : undefined}>{c}</span>)}
        <svg width="1" height="1"><g ref={lens}><LensShape id={id} dotRef={dot} /></g></svg>
      </span>
    </span>
  );
}

let introShown = false; // once per page load, not again when coming back from the workspace

/** Full-screen opening on the start page: the sweep, then the page. Any click or key skips it. */
export function BrandIntro() {
  const reduce = useReducedMotion();
  const [open, setOpen] = useState(() => !introShown);
  const visible = open && !reduce;

  useEffect(() => {
    introShown = true;
    if (!visible) return undefined;
    const close = () => setOpen(false);
    window.addEventListener('keydown', close);
    // Never stand in the way: a background tab does not run animation frames.
    const limit = setTimeout(close, 7000);
    return () => {
      window.removeEventListener('keydown', close);
      clearTimeout(limit);
    };
  }, [visible]);

  if (reduce) return null;
  return (
    <motion.div
      className="intro"
      data-open={visible}
      initial={false}
      animate={{ opacity: visible ? 1 : 0 }}
      transition={{ duration: 0.55, ease: [0.16, 1, 0.3, 1] }}
      onClick={() => setOpen(false)}
      aria-hidden="true"
    >
      {visible && <Wordmark play centered onDone={() => setTimeout(() => setOpen(false), 450)} />}
    </motion.div>
  );
}
