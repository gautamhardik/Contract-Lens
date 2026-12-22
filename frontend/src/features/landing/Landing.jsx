import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import Lenis from 'lenis';
import {
  ArrowRight, ArrowDown, Moon, Sun, UploadCloud, MessageSquareText, ScanSearch,
  Quote, GitCompareArrows, CalendarClock, ShieldAlert, LayoutDashboard, ScanText, FileText, Check,
} from 'lucide-react';
import { CountUp, EASE, hasWebGL, riseIn, spotlightMove, stagger, scrollBehavior } from '../../lib/ui';
import { BrandIntro, Wordmark } from '../../components/common/Brand';

const LensScene = lazy(() => import('./LensScene'));

const STEPS = [
  {
    icon: UploadCloud,
    kicker: '01 · Add',
    title: 'Drop in your contracts',
    body: 'PDFs are read page by page. Every paragraph keeps its page number and its position on the page. Scanned pages can be read with OCR when it is set up.',
  },
  {
    icon: MessageSquareText,
    kicker: '02 · Ask',
    title: 'Ask in plain English',
    body: 'Payment terms, notice periods, governing law, what an amendment changed. Ask about one contract or across all of them.',
  },
  {
    icon: ScanSearch,
    kicker: '03 · Check',
    title: 'See exactly where it says so',
    body: 'Each answer links to the clause it came from. One click opens the page with the passage highlighted, so you can read it yourself.',
  },
];

const FEATURES = [
  {
    icon: Quote, size: 'wide', tone: 'evidence',
    title: 'Answers that show their source',
    body: 'Answers about your contracts cite the clause and page. If the contracts do not say, it tells you that instead of guessing.',
    visual: 'citation',
  },
  {
    icon: GitCompareArrows, size: 'tall',
    title: 'What did the amendment change?',
    body: 'Before and after, clause by clause, next to each other.',
    visual: 'diff',
  },
  {
    icon: CalendarClock,
    title: 'Obligations and deadlines',
    body: 'Who must do what, and by when: notice windows, renewals, payment dates.',
  },
  {
    icon: ShieldAlert,
    title: 'Risk signals',
    body: 'Auto-renewals, short cure periods and one-sided exit rights, flagged for review.',
  },
  {
    icon: LayoutDashboard,
    title: 'The whole portfolio',
    body: 'Governing law, payment terms and counterparties across every agreement.',
  },
  {
    icon: ScanText,
    title: 'Scanned PDFs too',
    body: 'With an OCR key, image-only pages are read too and stay citable to the page.',
  },
];

function HeroWords({ text, className, delay = 0 }) {
  const words = text.split(' ');
  return (
    <motion.span className={className} variants={stagger(0.06, delay)} initial="hidden" animate="show" aria-label={text}>
      {words.map((w, i) => (
        <span key={i} className="hero__word-mask" aria-hidden="true">
          <motion.span
            className="hero__word"
            variants={{
              hidden: { y: '110%', rotate: 4 },
              show: { y: '0%', rotate: 0, transition: { duration: 0.9, ease: EASE } },
            }}
          >
            {w}
          </motion.span>
          {i < words.length - 1 ? ' ' : ''}
        </span>
      ))}
    </motion.span>
  );
}

function StepVisual({ index }) {
  if (index === 0) {
    return (
      <div className="mock mock--upload">
        <div className="mock__drop">
          <UploadCloud size={22} />
          <span>Drop PDFs here</span>
        </div>
        {['Master Services Agreement.pdf', 'Amendment No. 1.pdf', 'Supply Agreement.pdf'].map((n, i) => (
          <div className="mock__file" key={n} style={{ '--i': i }}>
            <FileText size={14} />
            <span className="truncate">{n}</span>
            <span className="mock__bar"><i /></span>
            <Check size={13} className="mock__ok" />
          </div>
        ))}
      </div>
    );
  }
  if (index === 1) {
    return (
      <div className="mock mock--chat">
        <div className="mock__bubble mock__bubble--user">When can either party terminate?</div>
        <div className="mock__bubble mock__bubble--agent">
          <span className="mock__line" style={{ width: '92%' }} />
          <span className="mock__line" style={{ width: '78%' }} />
          <span className="mock__line" style={{ width: '56%' }} />
          <span className="mock__chips">
            <span className="badge badge--evidence">§ 3.2 · p.4</span>
            <span className="badge badge--evidence">§ 11.1 · p.12</span>
          </span>
        </div>
      </div>
    );
  }
  return (
    <div className="mock mock--page">
      <div className="mock__page">
        <span className="mock__line" style={{ width: '40%', height: 7 }} />
        <span className="mock__line" style={{ width: '94%' }} />
        <span className="mock__line" style={{ width: '88%' }} />
        <span className="mock__hl">
          <span className="mock__line" style={{ width: '96%' }} />
          <span className="mock__line" style={{ width: '70%' }} />
        </span>
        <span className="mock__line" style={{ width: '90%' }} />
        <span className="mock__line" style={{ width: '64%' }} />
        <span className="mock__tag mono">p.4 · bbox 72, 310, 540, 356</span>
      </div>
    </div>
  );
}

function FeatureVisual({ kind }) {
  if (kind === 'citation') {
    return (
      <div className="fv fv--citation" aria-hidden="true">
        <p>
          Either party may terminate on <mark>thirty (30) days&rsquo; written notice</mark> if the other party fails to cure a
          material breach.
        </p>
        <div className="fv__chips">
          <span className="badge badge--evidence"><span className="dot" />§ 11.1 Termination · p.12</span>
          <span className="badge badge--success"><Check size={11} />Checked against the clause</span>
        </div>
      </div>
    );
  }
  if (kind === 'diff') {
    return (
      <div className="fv fv--diff" aria-hidden="true">
        <div className="fv__row fv__row--minus"><span>−</span> Net 30 days from invoice</div>
        <div className="fv__row fv__row--plus"><span>+</span> Net 45 days from invoice</div>
        <div className="fv__row fv__row--minus"><span>−</span> Term ends 31 Dec 2024</div>
        <div className="fv__row fv__row--plus"><span>+</span> Term ends 31 Dec 2026</div>
      </div>
    );
  }
  return null;
}

export default function Landing({ stats, theme, onToggleTheme, onEnter }) {
  const scroller = useRef(null);
  const content = useRef(null);
  const progress = useRef(0);
  const reduce = useReducedMotion();
  const [scrolled, setScrolled] = useState(false);
  const [sceneReady, setSceneReady] = useState(false);
  const webgl = useMemo(() => hasWebGL(), []);
  const show3d = webgl && !reduce;

  // Smooth scrolling on this page's own scroll container.
  useEffect(() => {
    const wrapper = scroller.current;
    if (!wrapper) return undefined;
    const lenis = reduce ? null : new Lenis({ wrapper, content: content.current, lerp: 0.085, autoRaf: true });
    const update = () => {
      const max = wrapper.scrollHeight - wrapper.clientHeight;
      progress.current = max > 0 ? wrapper.scrollTop / max : 0;
      setScrolled(wrapper.scrollTop > 24);
      // The scene is the star of the hero and a quiet backdrop after it.
      const past = Math.min(1, wrapper.scrollTop / (wrapper.clientHeight * 0.8));
      const nearEnd = max > 0 ? Math.max(0, (wrapper.scrollTop - (max - wrapper.clientHeight)) / wrapper.clientHeight) : 0;
      wrapper.style.setProperty('--scene-opacity', String(1 - 0.5 * past + 0.5 * Math.min(1, nearEnd)));
    };
    lenis?.on('scroll', update);
    wrapper.addEventListener('scroll', update, { passive: true });
    update();
    wrapper.__lenis = lenis;
    return () => {
      wrapper.removeEventListener('scroll', update);
      lenis?.destroy();
    };
  }, [reduce]);

  const scrollToId = (id) => {
    const el = document.getElementById(id);
    const lenis = scroller.current?.__lenis;
    if (el && lenis) lenis.scrollTo(el, { offset: -70 });
    else if (el) el.scrollIntoView({ behavior: scrollBehavior() });
  };

  const numbers = [
    { label: 'contracts indexed', value: stats?.total_contracts ?? 0 },
    { label: 'pages read', value: stats?.total_pages ?? 0 },
    { label: 'obligations found', value: stats?.total_obligations ?? 0 },
    { label: 'dates and notice windows', value: stats?.total_events ?? 0 },
  ];
  const hasStats = Boolean(stats && stats.total_contracts);

  return (
    <div className="landing" ref={scroller} data-testid="landing">
      <BrandIntro />
      <div className="landing__stage" aria-hidden="true">
        <div className="landing__glow" />
        {show3d ? (
          <Suspense fallback={null}>
            <div className="landing__canvas" data-ready={sceneReady}>
              <LensScene progress={progress} theme={theme} onReady={() => setSceneReady(true)} />
            </div>
          </Suspense>
        ) : (
          <div className="landing__orb" />
        )}
        <div className="landing__vignette" />
      </div>
      <div className="grain" aria-hidden="true" />

      <header className="lnav" data-scrolled={scrolled}>
        <button className="brand" onClick={() => scrollToId('top')} aria-label="ContractLens, back to top">
          <Wordmark replayOnHover />
        </button>
        <nav className="lnav__links" aria-label="Sections">
          <button onClick={() => scrollToId('how')}>How it works</button>
          <button onClick={() => scrollToId('features')}>Features</button>
          <button onClick={() => scrollToId('numbers')}>In numbers</button>
        </nav>
        <div className="lnav__actions">
          <button className="icon-btn" onClick={onToggleTheme} data-testid="theme-toggle-btn"
            title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'} aria-label="Toggle colour theme">
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
          </button>
          <button className="btn btn--primary" onClick={onEnter} data-testid="enter-workspace-nav">
            Open workspace <ArrowRight size={15} />
          </button>
        </div>
      </header>

      <div ref={content} className="landing__content">
        {/* ---------- Hero ---------- */}
        <section className="hero" id="top">
          <motion.div className="hero__badge badge badge--accent" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6, ease: EASE }}>
            <span className="dot dot--live" /> Contract Q&amp;A with the receipts
          </motion.div>
          <h1 className="hero__title display">
            <HeroWords text="Read every contract" delay={0.1} />
            <br />
            <HeroWords text="through a lens." className="hero__title-accent gradient-text" delay={0.32} />
          </h1>
          <motion.p className="hero__sub" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.7, delay: 0.75, ease: EASE }}>
            Ask a question about your agreements. Get the answer, the clause it came from, and the exact spot on the page.
          </motion.p>
          <motion.div className="hero__cta" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.7, delay: 0.9, ease: EASE }}>
            <button className="btn btn--primary btn--lg" onClick={onEnter} data-testid="enter-workspace-hero">
              Open the workspace <ArrowRight size={17} />
            </button>
            <button className="btn btn--ghost btn--lg" onClick={() => scrollToId('how')}>See how it works</button>
          </motion.div>
          {hasStats && (
            <motion.p className="hero__proof mono" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.8, delay: 1.2 }}>
              {stats.total_contracts} contracts · {Number(stats.total_pages || 0).toLocaleString()} pages loaded and ready to question
            </motion.p>
          )}
          <button className="hero__scroll" onClick={() => scrollToId('how')} aria-label="Scroll to how it works">
            <span>Scroll</span>
            <ArrowDown size={14} />
          </button>
        </section>

        {/* ---------- How it works ---------- */}
        <section className="section" id="how">
          <motion.div className="section__head" variants={stagger(0.08)} initial="hidden" whileInView="show" viewport={{ once: true, margin: '-15% 0px' }}>
            <motion.p className="eyebrow" variants={riseIn}>How it works</motion.p>
            <motion.h2 className="section__title display" variants={riseIn}>
              From a pile of PDFs to <em className="gradient-text">an answer you can check.</em>
            </motion.h2>
          </motion.div>
          <div className="steps">
            {STEPS.map((s, i) => {
              const Icon = s.icon;
              return (
                <motion.article
                  key={s.title}
                  className="step card spotlight"
                  onMouseMove={spotlightMove}
                  initial={{ opacity: 0, y: 40 }}
                  whileInView={{ opacity: 1, y: 0 }}
                  viewport={{ once: true, margin: '-12% 0px' }}
                  transition={{ duration: 0.8, delay: i * 0.12, ease: EASE }}
                >
                  <div className="step__visual"><StepVisual index={i} /></div>
                  <div className="step__body">
                    <span className="step__kicker mono"><Icon size={14} /> {s.kicker}</span>
                    <h3>{s.title}</h3>
                    <p>{s.body}</p>
                  </div>
                </motion.article>
              );
            })}
          </div>
        </section>

        {/* ---------- Features ---------- */}
        <section className="section" id="features">
          <motion.div className="section__head" variants={stagger(0.08)} initial="hidden" whileInView="show" viewport={{ once: true, margin: '-15% 0px' }}>
            <motion.p className="eyebrow" variants={riseIn}>What you get</motion.p>
            <motion.h2 className="section__title display" variants={riseIn}>
              Simple tools. <em className="gradient-text">Every claim traceable.</em>
            </motion.h2>
          </motion.div>
          <motion.div className="bento" variants={stagger(0.07)} initial="hidden" whileInView="show" viewport={{ once: true, margin: '-10% 0px' }}>
            {FEATURES.map((f) => {
              const Icon = f.icon;
              return (
                <motion.article key={f.title} className={`feature card card--interactive spotlight feature--${f.size || 'base'}`} data-tone={f.tone} onMouseMove={spotlightMove} variants={riseIn}>
                  <span className="feature__icon"><Icon size={18} /></span>
                  <h3>{f.title}</h3>
                  <p>{f.body}</p>
                  {f.visual && <FeatureVisual kind={f.visual} />}
                </motion.article>
              );
            })}
          </motion.div>
        </section>

        {/* ---------- Numbers ---------- */}
        <section className="section section--numbers" id="numbers">
          <motion.div className="section__head" variants={stagger(0.08)} initial="hidden" whileInView="show" viewport={{ once: true, margin: '-15% 0px' }}>
            <motion.p className="eyebrow" variants={riseIn}>In numbers</motion.p>
            <motion.h2 className="section__title display" variants={riseIn}>
              {hasStats ? <>Already loaded, <em className="gradient-text">ready for questions.</em></> : <>An empty desk, <em className="gradient-text">ready for your contracts.</em></>}
            </motion.h2>
          </motion.div>
          <div className="numbers">
            {numbers.map((n, i) => (
              <motion.div key={n.label} className="number" initial={{ opacity: 0, y: 24 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true }} transition={{ duration: 0.7, delay: i * 0.08, ease: EASE }}>
                <CountUp value={n.value} className="number__value display" />
                <span className="number__label">{n.label}</span>
              </motion.div>
            ))}
          </div>
          <p className="numbers__note">Live counts from the contracts in this workspace.</p>
        </section>

        {/* ---------- Call to action ---------- */}
        <section className="cta">
          <motion.div className="cta__inner" initial={{ opacity: 0, scale: 0.96 }} whileInView={{ opacity: 1, scale: 1 }} viewport={{ once: true, margin: '-20% 0px' }} transition={{ duration: 0.9, ease: EASE }}>
            <h2 className="display">Pick up the lens.</h2>
            <p>Ask your first question in under a minute.</p>
            <button className="btn btn--primary btn--lg" onClick={onEnter} data-testid="enter-workspace-cta">
              Open the workspace <ArrowRight size={17} />
            </button>
          </motion.div>
        </section>

        <footer className="lfoot">
          <span className="brand"><Wordmark /></span>
          <span>Answers quote and cite the contract text. They are not legal advice.</span>
        </footer>
      </div>
    </div>
  );
}
