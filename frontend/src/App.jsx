import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, MotionConfig, motion, useReducedMotion } from 'motion/react';

import { applyDraft, createSseParser } from './services/sse';
import { API_BASE, apiFetch, errorText, setApiKey, setKeyRequester } from './config/api';
import { EASE } from './lib/ui';
import ErrorBoundary from './components/common/ErrorBoundary';
import ConfirmDialog from './components/common/ConfirmDialog';
import KeyDialog from './components/common/KeyDialog';
import Toaster from './components/common/Toaster';
import CommandPalette from './components/layout/CommandPalette';
import Rail from './components/layout/Rail';
import Topbar from './components/layout/Topbar';
import Landing from './features/landing/Landing';
import ChatView from './features/chat/ChatView';
import DocumentsView from './features/viewer/DocumentsView';
import PortfolioView from './features/portfolio/PortfolioView';

const CHAT_STORAGE_KEY = 'contractlens_chat_history';
const MAX_CHAT_BYTES = 200 * 1024;
const TABS = ['home', 'chat', 'viewer', 'portfolio'];

// Text of an answer whose contract was removed from the workspace.
const REMOVED = 'This answer was removed together with its contract.';
const ASKS_ABOUT_CHANGES = /\bamend(?:ed|ment|ments|s)?\b|\bwhat\s+(?:has\s+|have\s+)?changed\b|\bsupersed/i;

function readTheme() {
  try {
    return localStorage.getItem('contractlens_theme') || 'dark';
  } catch {
    return 'dark'; // storage blocked by the browser
  }
}

const now = () => new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

function readInitialChat() {
  try {
    const saved = localStorage.getItem(CHAT_STORAGE_KEY);
    if (saved) {
      const parsed = JSON.parse(saved);
      // Older versions stored a canned greeting as the first message; drop it.
      const canned = ['Ready', 'Session Reset', 'Workspace Reset'];
      if (Array.isArray(parsed)) return parsed.filter((m) => m && (m.role === 'user' || m.content) && !canned.includes(m.timestamp));
    }
  } catch { /* unreadable storage: start fresh */ }
  return [];
}

export default function App() {
  // Deep links: ?tab=viewer&doc=doc_02&block=... ; no tab means the landing page.
  const initial = useRef(new URLSearchParams(window.location.search)).current;
  const initialTab = TABS.includes(initial.get('tab')) ? initial.get('tab') : 'home';

  const [activeTab, setActiveTab] = useState(initialTab);
  const [enterOrigin, setEnterOrigin] = useState(null);
  const [contracts, setContracts] = useState([]);
  const [selectedDocId, setSelectedDocId] = useState(initial.get('doc'));
  const [contractDetail, setContractDetail] = useState(null);
  const [portfolioData, setPortfolioData] = useState(null);
  const [riskData, setRiskData] = useState(null);
  const [amendmentData, setAmendmentData] = useState(null);
  const [amendmentError, setAmendmentError] = useState(null);
  const [apiDown, setApiDown] = useState(false);

  const [scopedContractIds, setScopedContractIds] = useState([]);
  const [activeEvidenceCitation, setActiveEvidenceCitation] = useState(null);
  const [agentActivityState, setAgentActivityState] = useState('idle');
  const [chatHistory, setChatHistory] = useState(readInitialChat);
  const [queryLoading, setQueryLoading] = useState(false);
  const [queryInput, setQueryInput] = useState('');
  const [highlightedBlockId, setHighlightedBlockId] = useState(initial.get('block'));
  const [theme, setTheme] = useState(readTheme);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [confirm, setConfirm] = useState(null);
  const [keyRequest, setKeyRequest] = useState(null);
  const [toasts, setToasts] = useState([]);
  const [role, setRole] = useState(null);
  // 'loading' (first request on its way) | 'ok' | 'starting' (the server is still loading contracts) | 'error' (will retry) |
  // 'refused' (retrying would not help) | 'down' (the server did not answer)
  const [loadState, setLoadState] = useState('loading');

  const abortRef = useRef(null);
  // Each question gets a number; a new chat moves it on, so late results of the old
  // conversation cannot land in the new one.
  const runRef = useRef(0);
  const [detailError, setDetailError] = useState(null);
  const [detailTry, setDetailTry] = useState(0);
  const [announcement, setAnnouncement] = useState('');
  const activeTabRef = useRef(initialTab);
  useEffect(() => {
    activeTabRef.current = activeTab;
  }, [activeTab]);
  const retryTimer = useRef(null);
  const canEdit = role === 'admin';

  const notify = useCallback((tone, message) => {
    const id = `${Date.now()}-${Math.random()}`;
    setToasts((prev) => [...prev.slice(-3), { id, tone, message }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), tone === 'error' ? 8000 : 4500);
  }, []);
  const dismissToast = useCallback((id) => setToasts((prev) => prev.filter((t) => t.id !== id)), []);

  const fetchSession = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/session`, {
        headers: (() => {
          const h = new Headers();
          try {
            const k = sessionStorage.getItem('contractlens_api_key');
            if (k) h.set('X-API-Key', k);
          } catch { /* no storage */ }
          return h;
        })(),
      });
      if (res.ok) setRole((await res.json()).role || null);
    } catch { /* the data requests report connection problems */ }
  }, []);

  // apiFetch asks for a key through this dialog when the server says one is needed.
  // Only one dialog at a time: a request replaced by another is answered "cancelled".
  const openKeyRequest = useRef(null);
  const showKeyDialog = useCallback((request) => {
    openKeyRequest.current?.resolve(null);
    openKeyRequest.current = request;
    setKeyRequest(request);
  }, []);
  useEffect(() => {
    setKeyRequester((reason) => new Promise((resolve) => {
      showKeyDialog({
        reason,
        resolve: (key) => {
          openKeyRequest.current = null;
          resolve(key);
          if (key) setTimeout(fetchSession, 0);
        },
      });
    }));
    return () => setKeyRequester(null);
  }, [fetchSession, showKeyDialog]);

  const askForKey = useCallback(() => {
    showKeyDialog({
      reason: 'admin',
      resolve: async (key) => {
        openKeyRequest.current = null;
        if (!key) return;
        setApiKey(key);
        const res = await fetch(`${API_BASE}/api/session`, { headers: { 'X-API-Key': key } }).catch(() => null);
        const session = res && res.ok ? await res.json() : null;
        if (session?.role === 'admin') {
          setRole('admin');
          notify('success', 'Admin key accepted. You can now add and remove contracts.');
        } else {
          setApiKey('');
          await fetchSession();
          notify('error', session?.role ? 'That key works, but it is not an admin key.' : 'That key was not accepted.');
        }
      },
    });
  }, [fetchSession, notify, showKeyDialog]);

  useEffect(() => {
    fetchSession();
  }, [fetchSession]);

  // Keep the URL shareable.
  useEffect(() => {
    const params = new URLSearchParams();
    if (activeTab !== 'home') {
      params.set('tab', activeTab);
      if (selectedDocId) params.set('doc', selectedDocId);
      if (highlightedBlockId) params.set('block', highlightedBlockId);
    }
    const qs = params.toString();
    window.history.replaceState({}, '', qs ? `${window.location.pathname}?${qs}` : window.location.pathname);
  }, [activeTab, selectedDocId, highlightedBlockId]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('contractlens_theme', theme);
    } catch { /* storage blocked: the theme lasts for this visit */ }
  }, [theme]);

  // Persist the conversation (without the bulky trace objects), capped in size.
  useEffect(() => {
    try {
      const saveable = chatHistory.map((msg) => ({
        role: msg.role,
        content: msg.content,
        citations: msg.citations || [],
        grounding_status: msg.grounding_status,
        answer_mode: msg.answer_mode || null,
        verified: Boolean(msg.verified),
        meaning_checked: msg.meaning_checked ?? null,
        scoped_contracts: msg.scoped_contracts,
        resolved_query: msg.resolved_query || null,
        timestamp: msg.timestamp,
      }));
      const serialized = JSON.stringify(saveable);
      localStorage.setItem(CHAT_STORAGE_KEY, serialized.length < MAX_CHAT_BYTES ? serialized : JSON.stringify(saveable.slice(-20)));
    } catch { /* storage full or unavailable */ }
  }, [chatHistory]);

  const toggleTheme = useCallback(() => setTheme((prev) => (prev === 'light' ? 'dark' : 'light')), []);

  const fetchInitialData = useCallback(async () => {
    clearTimeout(retryTimer.current);
    try {
      const [portRes, listRes, riskRes] = await Promise.all([
        apiFetch(`${API_BASE}/api/portfolio`),
        apiFetch(`${API_BASE}/api/contracts`),
        apiFetch(`${API_BASE}/api/risks`),
      ]);
      setApiDown(false);
      const responses = [portRes, listRes, riskRes];
      if (responses.some((r) => r.status === 503)) {
        // Still loading (or briefly unavailable): say so and try again shortly,
        // rather than showing an empty workspace.
        const failed = responses.find((r) => r.status === 503);
        setLoadState((await errorText(failed, '')).includes('could not be loaded') ? 'error' : 'starting');
        retryTimer.current = setTimeout(() => fetchInitialData(), 5000);
        return;
      }
      if (portRes.ok) setPortfolioData(await portRes.json());
      if (listRes.ok) {
        const list = await listRes.json();
        setContracts(list);
        setSelectedDocId((current) => (current && list.some((c) => c.document_id === current) ? current : list[0]?.document_id || null));
      }
      if (riskRes.ok) setRiskData(await riskRes.json());
      const bad = responses.find((r) => !r.ok);
      const willRetry = bad && (bad.status >= 500 || bad.status === 429);
      setLoadState(!bad ? 'ok' : willRetry ? 'error' : 'refused');
      if (willRetry) retryTimer.current = setTimeout(() => fetchInitialData(), 15000);
      if (bad && !willRetry) notify('error', await errorText(bad, 'Some workspace data could not be loaded.'));
    } catch (err) {
      setApiDown(true);
      setLoadState('down');
      console.error('Failed to connect to backend API:', err);
      retryTimer.current = setTimeout(() => fetchInitialData(), 10000);
    }
  }, [notify]);

  useEffect(() => () => clearTimeout(retryTimer.current), []);

  useEffect(() => {
    fetchInitialData();
  }, [fetchInitialData]);

  useEffect(() => {
    if (!selectedDocId) return undefined;
    let cancelled = false;
    let timer = null;
    setDetailError(null);
    (async () => {
      try {
        const res = await apiFetch(`${API_BASE}/api/contracts/${selectedDocId}`);
        if (cancelled) return;
        if (res.ok) setContractDetail(await res.json());
        else {
          const reason = await errorText(res, 'This contract could not be opened.');
          if (cancelled) return;
          setDetailError(res.status === 404 ? 'This contract is no longer in the workspace.' : reason);
          if (res.status === 503) timer = setTimeout(() => setDetailTry((n) => n + 1), 5000);
        }
      } catch (err) {
        if (!cancelled) setDetailError('This contract could not be opened: the server did not respond.');
        console.error('Failed to load contract detail:', err);
      }
    })();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [selectedDocId, detailTry]);

  const loadAmendmentComparison = useCallback(async (docId) => {
    setAmendmentError(null);
    setAmendmentData(null); // never show the previous contract's comparison
    try {
      const res = await apiFetch(`${API_BASE}/api/amendments/${docId}`);
      if (res.ok) {
        setAmendmentData(await res.json());
        return true;
      }
      setAmendmentData(null);
      setAmendmentError(res.status === 404
        ? 'No linked amendment or parent agreement was found for this contract.'
        : `The comparison could not be loaded (HTTP ${res.status}).`);
    } catch (err) {
      setAmendmentError('The comparison could not be loaded.');
      console.error('Failed to load amendment comparison:', err);
    }
    return false;
  }, []);

  const failLastBubble = (message) => {
    setChatHistory((prev) => {
      const updated = [...prev];
      const last = updated[updated.length - 1];
      if (last && last.role === 'agent') {
        updated[updated.length - 1] = { ...last, content: message, citations: [], grounding_status: 'ERROR', pending: false, draft: null };
      }
      return updated;
    });
  };

  const patchLastBubble = (patch) => {
    setChatHistory((prev) => {
      const updated = [...prev];
      if (updated.length > 0) updated[updated.length - 1] = { ...updated[updated.length - 1], ...patch };
      return updated;
    });
  };

  const attachComparison = async (docIds, run) => {
    for (const id of docIds) {
      try {
        const res = await apiFetch(`${API_BASE}/api/amendments/${id}`);
        if (!res.ok) continue;
        const diff = await res.json();
        if (runRef.current === run) patchLastBubble({ structured_diff: diff });
        return;
      } catch {
        return; // the answer stands without the card
      }
    }
  };

  const handleSendQuery = async (e, manualPrompt = null) => {
    if (e) e.preventDefault();
    const promptText = (manualPrompt || queryInput).trim();
    if (!promptText) return;
    if (queryLoading) {
      // Asked from the palette while an answer is on its way: keep the text.
      if (manualPrompt) {
        setQueryInput(promptText);
        setActiveTab('chat');
        notify('info', 'Your question is in the box. Send it when the current answer is done.');
      }
      return;
    }
    const run = ++runRef.current;
    const live = () => runRef.current === run;

    setQueryInput('');
    setActiveTab('chat');
    setChatHistory((prev) => [...prev, { role: 'user', content: promptText, scoped_contracts: [...scopedContractIds], timestamp: now() }]);
    setQueryLoading(true);
    setAgentActivityState('understanding');

    const controller = new AbortController();
    abortRef.current = controller;
    let bubbleAdded = false;

    try {
      const scopedDocId = scopedContractIds.length === 1 ? scopedContractIds[0] : null;

      const res = await apiFetch(`${API_BASE}/api/query/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query: promptText,
          // Lets "make that a table", "what about Beta?" or "and how much notice?" refer to
          // the last question. The server's completed form of it is used, because the last
          // message may itself have been a follow-up such as "make that a table".
          previous_query: [...chatHistory].reverse().find((m) => m.role === 'agent' && m.resolved_query)?.resolved_query
            || [...chatHistory].reverse().find((m) => m.role === 'user' && m.content !== promptText)?.content || null,
          document_id: scopedDocId,
          document_ids: scopedContractIds.length > 0 ? scopedContractIds : null,
        }),
        signal: controller.signal,
      });
      if (!res.ok) {
        // Quotas (429), busy (503) and other refusals come with a readable reason.
        const reason = await errorText(res, `The server could not answer (HTTP ${res.status}).`);
        if (!live()) return;
        setChatHistory((prev) => [...prev, { role: 'agent', content: reason, citations: [], grounding_status: 'ERROR', timestamp: now() }]);
        return;
      }

      if (!live()) return;
      setChatHistory((prev) => [...prev, {
        role: 'agent', content: '', citations: [], grounding_status: null,
        pending: true, timestamp: now(),
      }]);
      bubbleAdded = true;

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      const parser = createSseParser();
      let fullAnswer = '';
      let draft = '';
      let finished = false;

      while (true) {
        const { done, value } = await reader.read();
        if (!live()) {
          reader.cancel().catch(() => {});
          return;
        }
        const events = done
          ? [...parser.feed(decoder.decode()), ...parser.flush()]
          : parser.feed(decoder.decode(value, { stream: true }));

        for (const { event: eventType, data: dataObj } of events) {
          if (!dataObj) continue;
          if (eventType === 'status') {
            if (dataObj.step) setAgentActivityState(dataObj.step);
            if (dataObj.step === 'verifying') patchLastBubble({ draft: 'checking' });
          } else if (eventType === 'trace') {
            if (dataObj.label) setAgentActivityState(dataObj.label);
          } else if (eventType === 'draft') {
            // Shown while it is written and labelled as unchecked; `complete` replaces it.
            draft = applyDraft(draft, dataObj);
            patchLastBubble({ content: draft, draft: 'writing' });
          } else if (eventType === 'token') {
            fullAnswer += dataObj.token;
            patchLastBubble({ content: fullAnswer });
          } else if (eventType === 'complete') {
            patchLastBubble({
              content: dataObj.answer || fullAnswer,
              citations: dataObj.citations || [],
              grounding_status: dataObj.grounding_status,
              answer_mode: dataObj.metadata?.answer_mode || null,
              verified: Boolean(dataObj.metadata?.verified),
              meaning_checked: dataObj.metadata?.meaning_checked ?? null,
              trace: dataObj.trace,
              resolved_query: dataObj.metadata?.resolved_query || null,
              pending: false,
              draft: null,
            });
            setAnnouncement(`Answer ready. ${(dataObj.answer || fullAnswer).replace(/[*#|>`_-]+/g, ' ').replace(/\s+/g, ' ').slice(0, 300)}`);
            // A question about what changed also gets the before/after card, for the
            // contract the answer is about (never just the one open in the viewer).
            if (ASKS_ABOUT_CHANGES.test(promptText)) {
              const about = [...new Set([scopedDocId, ...(dataObj.citations || []).map((c) => c.document_id)].filter(Boolean))];
              attachComparison(about.slice(0, 3), run);
            }
            const first = dataObj.citations?.[0];
            if (first) {
              // Open the source beside the answer only when there is room for both;
              // on narrower screens the panel would cover the answer.
              if (window.innerWidth > 1100) setActiveEvidenceCitation(first);
              // Someone reading another contract meanwhile keeps their place.
              if (first.document_id && activeTabRef.current !== 'viewer') {
                setSelectedDocId(first.document_id);
                setHighlightedBlockId(first.block_id || null);
              }
            }
            finished = true;
          } else if (eventType === 'error') {
            failLastBubble(dataObj.message || 'The query failed on the server.');
            finished = true;
          }
        }
        if (done) break;
      }
      if (!finished) failLastBubble('The answer stream ended before the server finished. Please try again.');
    } catch (err) {
      if (!live()) return;
      if (err.name === 'AbortError') {
        if (bubbleAdded) {
          setChatHistory((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last?.role === 'agent') {
              updated[updated.length - 1] = {
                ...last, pending: false, grounding_status: 'STOPPED',
                content: last.content ? `${last.content.trim()} …` : 'Stopped before an answer was written.',
              };
            }
            return updated;
          });
        } else {
          setChatHistory((prev) => [...prev, { role: 'agent', content: 'Stopped before an answer was written.', citations: [], grounding_status: 'STOPPED', timestamp: now() }]);
        }
      } else if (bubbleAdded) {
        failLastBubble(`The connection to the server was lost: ${err.message}`);
      } else {
        setChatHistory((prev) => [...prev, { role: 'agent', content: `Could not reach the server: ${err.message}`, citations: [], grounding_status: 'ERROR', timestamp: now() }]);
      }
    } finally {
      if (live()) {
        abortRef.current = null;
        setQueryLoading(false);
        setAgentActivityState('idle');
      }
    }
  };

  const handleStopQuery = () => abortRef.current?.abort();

  const startNewChat = () => {
    runRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setQueryLoading(false);
    setAgentActivityState('idle');
    setChatHistory([]);
    setScopedContractIds([]);
    setActiveEvidenceCitation(null);
    setActiveTab('chat');
  };

  const handleNewChat = () => {
    if (chatHistory.length === 0) {
      setActiveTab('chat');
      return;
    }
    setConfirm({
      title: 'Start a new conversation?',
      body: 'The current conversation will be cleared from this browser. Your contracts stay.',
      confirmLabel: 'New conversation',
      onConfirm: startNewChat,
    });
  };

  const handleResetWorkspace = () => {
    setConfirm({
      title: `Remove all ${contracts.length} contracts?`,
      body: 'Every contract is taken out of the workspace and the conversation is cleared. An administrator can restore them later.',
      confirmLabel: 'Clear workspace',
      danger: true,
      onConfirm: async () => {
        try {
          const res = await apiFetch(`${API_BASE}/api/contracts/clear`, { method: 'POST' });
          if (!res.ok) {
            notify('error', await errorText(res, 'The workspace could not be cleared.'));
            return;
          }
          notify('success', 'Workspace cleared.');
          setContracts([]);
          setSelectedDocId(null);
          setContractDetail(null);
          setPortfolioData(null);
          setRiskData(null);
          setAmendmentData(null);
          try {
            localStorage.removeItem(CHAT_STORAGE_KEY);
          } catch { /* storage blocked */ }
          startNewChat();
        } catch (err) {
          notify('error', 'The workspace could not be cleared: the server did not respond.');
          console.error('Failed to reset workspace:', err);
        }
      },
    });
  };

  const handleDeleteContract = (docId, e) => {
    if (e) e.stopPropagation();
    const target = contracts.find((c) => c.document_id === docId);
    setConfirm({
      title: 'Remove this contract?',
      body: `“${target?.filename || docId}” will be removed from the workspace, along with its parsed text.`,
      confirmLabel: 'Remove contract',
      danger: true,
      onConfirm: async () => {
        try {
          const res = await apiFetch(`${API_BASE}/api/contracts/${docId}`, { method: 'DELETE' });
          if (!res.ok) {
            notify('error', await errorText(res, 'The contract could not be removed.'));
            return;
          }
          notify('success', 'Contract removed.');
          setScopedContractIds((prev) => prev.filter((id) => id !== docId));
          if (selectedDocId === docId) setContractDetail(null);
          // Its text must not stay behind in the saved conversation.
          setActiveEvidenceCitation((c) => (c?.document_id === docId ? null : c));
          setChatHistory((prev) => prev.map((m) => (m.role === 'agent' && m.citations?.some((c) => c.document_id === docId)
            ? { ...m, content: REMOVED, citations: [], structured_diff: null, grounding_status: null, resolved_query: null } : m)));
          setAmendmentData(null);
          fetchInitialData();
        } catch (err) {
          notify('error', 'The contract could not be removed: the server did not respond.');
          console.error(`Failed to delete contract ${docId}:`, err);
        }
      },
    });
  };

  const openInViewer = useCallback((docId, blockId = null) => {
    if (docId) setSelectedDocId(docId);
    setHighlightedBlockId(blockId);
    setAmendmentData(null);
    setAmendmentError(null);
    setActiveTab('viewer');
  }, []);

  const enterWorkspace = (e) => {
    if (e?.clientX != null) setEnterOrigin({ x: e.clientX, y: e.clientY });
    setActiveTab('chat');
  };

  // Global shortcut: Ctrl/Cmd + K opens the command palette.
  useEffect(() => {
    const onKey = (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'k') {
        ev.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const isHome = activeTab === 'home';
  const reduceMotion = useReducedMotion();
  // Nothing to show yet, for a reason other than an empty workspace.
  const waiting = contracts.length === 0 && loadState !== 'ok';
  const origin = enterOrigin || { x: window.innerWidth / 2, y: window.innerHeight / 2 };

  return (
    <ErrorBoundary>
      <MotionConfig reducedMotion="user">
        <AnimatePresence mode="wait" initial={false}>
          {isHome ? (
            <motion.div
              key="home"
              className="view-root"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0, scale: 1.04, filter: 'blur(10px)' }}
              transition={{ duration: 0.45, ease: EASE }}
            >
              <Landing stats={portfolioData} theme={theme} onToggleTheme={toggleTheme} onEnter={enterWorkspace} />
            </motion.div>
          ) : (
            <motion.div
              key="workspace"
              className="view-root workspace"
              // The workspace opens like an iris from where the button was pressed.
              initial={reduceMotion ? { opacity: 0 } : { clipPath: `circle(0% at ${origin.x}px ${origin.y}px)`, opacity: 0.6 }}
              animate={reduceMotion ? { opacity: 1 } : { clipPath: `circle(150% at ${origin.x}px ${origin.y}px)`, opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.9, ease: EASE }}
            >
              <div className="aurora" data-active={agentActivityState !== 'idle'} aria-hidden="true" />
              <Rail
                activeTab={activeTab}
                onNavigate={setActiveTab}
                theme={theme}
                onToggleTheme={toggleTheme}
                onOpenPalette={() => setPaletteOpen(true)}
                role={role}
                onEnterKey={askForKey}
              />
              <div className="workspace__main">
                <Topbar
                  activeTab={activeTab}
                  contractsCount={contracts.length}
                  apiDown={apiDown}
                  waiting={waiting}
                  onOpenPalette={() => setPaletteOpen(true)}
                  onNewChat={handleNewChat}
                  onResetWorkspace={canEdit && contracts.length > 0 ? handleResetWorkspace : null}
                />
                {!['ok', 'loading'].includes(loadState) && (
                  <div className="statusbar" role="status" data-tone={loadState === 'starting' ? 'warning' : 'error'}>
                    {{
                      starting: 'The contracts are still loading. This page will update by itself in a few seconds.',
                      error: 'The contracts could not be loaded right now. Trying again in a few seconds.',
                      down: 'The server is not answering. Trying again every few seconds.',
                      refused: 'The contracts could not be loaded.',
                    }[loadState]}
                    <button className="btn btn--ghost btn--sm" onClick={fetchInitialData}>Retry now</button>
                  </div>
                )}
                <AnimatePresence mode="wait" initial={false}>
                  <motion.main
                    key={activeTab}
                    className="workspace__stage"
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -6 }}
                    transition={{ duration: 0.28, ease: EASE }}
                  >
                    {activeTab === 'chat' && (
                      <ChatView
                        chatHistory={chatHistory}
                        queryInput={queryInput}
                        setQueryInput={setQueryInput}
                        queryLoading={queryLoading}
                        agentActivityState={agentActivityState}
                        scopedContractIds={scopedContractIds}
                        setScopedContractIds={setScopedContractIds}
                        contracts={contracts}
                        onSendQuery={handleSendQuery}
                        onStopQuery={handleStopQuery}
                        activeEvidenceCitation={activeEvidenceCitation}
                        setActiveEvidenceCitation={setActiveEvidenceCitation}
                        onOpenInViewer={(c) => openInViewer(c.document_id, c.block_id)}
                        onUploadSuccess={fetchInitialData}
                        canEdit={canEdit}
                        waiting={waiting}
                      />
                    )}
                    {activeTab !== 'chat' && waiting && (
                      <div className="reader__empty"><p>{['starting', 'loading'].includes(loadState) ? 'Loading the contracts…' : 'The contracts are not available right now.'}</p></div>
                    )}
                    {activeTab === 'viewer' && !waiting && (
                      <DocumentsView
                        contracts={contracts}
                        selectedDocId={selectedDocId}
                        onSelectDoc={(id) => {
                          setSelectedDocId(id);
                          setHighlightedBlockId(null);
                          setAmendmentData(null);
                          setAmendmentError(null);
                        }}
                        contractDetail={contractDetail && contractDetail.document?.document_id === selectedDocId ? contractDetail : null}
                        detailError={detailError}
                        onRetryDetail={() => setDetailTry((n) => n + 1)}
                        highlightedBlockId={highlightedBlockId}
                        amendmentData={amendmentData}
                        amendmentError={amendmentError}
                        onCompareAmendment={loadAmendmentComparison}
                        onDeleteContract={handleDeleteContract}
                        onUploadSuccess={fetchInitialData}
                        canEdit={canEdit}
                        onAsk={(docId) => {
                          setScopedContractIds([docId]);
                          setActiveTab('chat');
                        }}
                      />
                    )}
                    {activeTab === 'portfolio' && !waiting && (
                      <PortfolioView
                        portfolioData={portfolioData}
                        riskData={riskData}
                        contracts={contracts}
                        onOpenContract={openInViewer}
                      />
                    )}
                  </motion.main>
                </AnimatePresence>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        <div className="sr-only" role="status" aria-live="polite">{announcement}</div>
        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          contracts={contracts}
          theme={theme}
          onNavigate={setActiveTab}
          onOpenContract={(id) => openInViewer(id)}
          onAsk={(q) => handleSendQuery(null, q)}
          onToggleTheme={toggleTheme}
          onNewChat={handleNewChat}
        />
        <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
        <KeyDialog request={keyRequest} onClose={() => setKeyRequest(null)} />
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </MotionConfig>
    </ErrorBoundary>
  );
}
