import { useEffect, useRef, useState } from 'react';
import { animate, useInView, useReducedMotion } from 'motion/react';

/** Scroll without animation for people who asked their system for less motion. */
export const scrollBehavior = () => (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth');

/** Pointer handler for `.spotlight` elements: moves the soft light under the cursor. */
export function spotlightMove(e) {
  const el = e.currentTarget;
  const r = el.getBoundingClientRect();
  el.style.setProperty('--mx', `${e.clientX - r.left}px`);
  el.style.setProperty('--my', `${e.clientY - r.top}px`);
}

/** A number that counts up to `value` the first time it scrolls into view. */
export function CountUp({ value = 0, duration = 1.4, className }) {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-10% 0px' });
  const reduce = useReducedMotion();
  const [shown, setShown] = useState(0);

  useEffect(() => {
    if (!inView) return undefined;
    if (reduce) {
      setShown(value);
      return undefined;
    }
    const controls = animate(0, value, {
      duration,
      ease: [0.16, 1, 0.3, 1],
      onUpdate: (v) => setShown(Math.round(v)),
    });
    return () => controls.stop();
  }, [inView, value, duration, reduce]);

  return (
    <span ref={ref} className={className}>
      {shown.toLocaleString()}
    </span>
  );
}

/** True when the browser can create a WebGL context. */
export function hasWebGL() {
  try {
    const c = document.createElement('canvas');
    return Boolean(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')));
  } catch {
    return false;
  }
}

/** Contract file name without the extension. */
export function prettyName(filename = '') {
  return filename.replace(/\.pdf$/i, '');
}

/** Same rule as the backend (src/catalog/doc_resolver.py): an "Amended and Restated"
 *  agreement is a base agreement, not an amendment. */
export function isAmendmentName(text = '') {
  return /\b(amendment|amending|addendum)\b/i.test(text) && !/amended\s*(and|&)\s*restated/i.test(text);
}

/** Shared easing for motion components. */
export const EASE = [0.16, 1, 0.3, 1];

export const riseIn = {
  hidden: { opacity: 0, y: 18 },
  show: { opacity: 1, y: 0, transition: { duration: 0.6, ease: EASE } },
};

export const stagger = (gap = 0.07, delay = 0) => ({
  hidden: {},
  show: { transition: { staggerChildren: gap, delayChildren: delay } },
});

/** Keep Tab / Shift+Tab inside `ref` while `active` (for modal dialogs). */
export function useFocusTrap(ref, active) {
  useEffect(() => {
    if (!active) return undefined;
    const previous = document.activeElement;
    const onKey = (e) => {
      if (e.key !== 'Tab' || !ref.current) return;
      const items = ref.current.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])',
      );
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      if (previous && typeof previous.focus === 'function') previous.focus();  // back to where the user was
    };
  }, [ref, active]);
}
