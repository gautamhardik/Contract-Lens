// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiFetch, errorText, setKeyRequester } from '../config/api';

afterEach(() => {
  setKeyRequester(null);
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe('apiFetch', () => {
  it('asks once for a key when parallel requests are refused, then retries with it', async () => {
    const fetchMock = vi.fn(async (_url, opts) => {
      const key = new Headers(opts.headers).get('X-API-Key');
      return new Response('{}', { status: key === 'k1' ? 200 : 401 });
    });
    vi.stubGlobal('fetch', fetchMock);
    const ask = vi.fn(() => new Promise((resolve) => setTimeout(() => resolve('k1'), 5)));
    setKeyRequester(ask);
    const results = await Promise.all([apiFetch('/a'), apiFetch('/b'), apiFetch('/c')]);
    expect(results.map((r) => r.status)).toEqual([200, 200, 200]);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('asks for an admin key on 403 to a change, not to a read', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 403 })));
    const ask = vi.fn(async () => null);
    setKeyRequester(ask);
    await apiFetch('/x');
    expect(ask).not.toHaveBeenCalled();
    await apiFetch('/x', { method: 'DELETE' });
    expect(ask).toHaveBeenCalledWith('admin');
  });

  it('does not keep a key the server rejects', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 401 })));
    setKeyRequester(async () => 'wrong-key');
    await apiFetch('/x');
    expect(sessionStorage.getItem('contractlens_api_key')).toBeNull();
  });

  it('reads the server reason for refusals', async () => {
    const res = new Response(JSON.stringify({ detail: 'Too many questions in a minute.' }), { status: 429 });
    expect(await errorText(res)).toBe('Too many questions in a minute.');
    expect(await errorText(new Response('oops', { status: 503 }))).toMatch(/busy or still starting/);
  });
});
