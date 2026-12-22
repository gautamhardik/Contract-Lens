/**
 * Centralized API configuration for the ContractLens frontend.
 *
 * Every request goes through apiFetch, which attaches the user's access key
 * (X-API-Key). The key is entered in the app's key dialog and kept in
 * sessionStorage for this tab; it is never bundled into the build.
 */

// Empty = same origin (the Vercel deployment serves the API under /api). The dev
// server talks to a local backend unless VITE_API_BASE says otherwise.
export const API_BASE = import.meta.env.VITE_API_BASE ?? (import.meta.env.DEV ? 'http://127.0.0.1:8000' : '');

const KEY_STORAGE = 'contractlens_api_key';

function readKey() {
  try { return sessionStorage.getItem(KEY_STORAGE) || ''; } catch { return ''; }
}

function writeKey(key) {
  try {
    if (key) sessionStorage.setItem(KEY_STORAGE, key);
    else sessionStorage.removeItem(KEY_STORAGE);
  } catch { /* storage unavailable: key lives for this call only */ }
}

export function clearApiKey() {
  writeKey('');
}

export function setApiKey(key) {
  writeKey((key || '').trim());
}

export function hasApiKey() {
  return Boolean(readKey());
}

// The app registers a function that asks the user for a key (a dialog) and resolves
// to the key, or to null when they cancel. Without one, requests just return as is.
let keyRequester = null;
export function setKeyRequester(fn) {
  keyRequester = fn;
}

// Requests that fail together (the three initial loads) share one dialog.
let pendingAsk = null;
function askOnce(reason) {
  if (!pendingAsk) {
    pendingAsk = Promise.resolve(keyRequester(reason)).finally(() => { pendingAsk = null; });
  }
  return pendingAsk;
}

/**
 * fetch with the stored access key. When the server answers 401 (a key is needed), or
 * 403 to a change (upload, remove, clear: an admin key is needed), the user is asked
 * for a key once and the request is sent again with it.
 */
export async function apiFetch(url, options = {}) {
  const attempt = (key) => {
    const headers = new Headers(options.headers || {});
    if (key) headers.set('X-API-Key', key);
    return fetch(url, { ...options, headers });
  };
  let res = await attempt(readKey());
  const method = (options.method || 'GET').toUpperCase();
  const needsKey = res.status === 401 || (res.status === 403 && method !== 'GET');
  if (needsKey && keyRequester) {
    const entered = await askOnce(res.status === 403 ? 'admin' : 'access');
    if (entered && entered.trim()) {
      writeKey(entered.trim());
      res = await attempt(entered.trim());
      // A key the server rejects is not kept: it would turn every later request,
      // even ones that need no key, into a refusal.
      if (res.status === 401) writeKey('');
    }
  }
  return res;
}

/** The server's error message ("detail"), or `fallback`. */
export async function errorText(res, fallback) {
  try {
    const body = await res.clone().json();
    if (typeof body?.detail === 'string' && body.detail) return body.detail;
  } catch { /* not JSON */ }
  if (res.status === 429) return 'Too many requests. Please wait a moment and try again.';
  if (res.status === 503) return 'The service is busy or still starting. Please try again in a few seconds.';
  return fallback || `Request failed (HTTP ${res.status}).`;
}
