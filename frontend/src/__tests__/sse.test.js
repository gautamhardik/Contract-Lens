import { describe, it, expect } from 'vitest';
import { applyDraft, createSseParser } from '../services/sse';

describe('createSseParser', () => {
  it('parses events split across chunks', () => {
    const p = createSseParser();
    expect(p.feed('event: token\ndata: {"tok')).toEqual([]);
    const out = p.feed('en":"hi "}\n\nevent: complete\ndata: {"answer":"hi"}\n\n');
    expect(out.map((e) => e.event)).toEqual(['token', 'complete']);
    expect(out[0].data.token).toBe('hi ');
  });

  it('handles CRLF framing, comments and multi-line data', () => {
    const p = createSseParser();
    const out = p.feed(': ping\r\n\r\nevent: error\r\ndata: {"message":\r\ndata: "boom"}\r\n\r\n');
    expect(out).toHaveLength(1);
    expect(out[0].event).toBe('error');
    expect(out[0].data.message).toBe('boom');
  });

  it('flushes a final event without a trailing blank line', () => {
    const p = createSseParser();
    expect(p.feed('event: complete\ndata: {"answer":"x"}')).toEqual([]);
    expect(p.flush()[0].data.answer).toBe('x');
  });

  it('reports non-JSON data as null instead of throwing', () => {
    const p = createSseParser();
    expect(p.feed('event: status\ndata: not json\n\n')[0].data).toBeNull();
  });
});

describe('applyDraft', () => {
  it('adds new parts, and starts over when a new attempt replaces the text', () => {
    let text = '';
    for (const e of [{ text: 'Net' }, { append: ' 30' }, { text: 'Net 60' }, { append: '.' }, null]) text = applyDraft(text, e);
    expect(text).toBe('Net 60.');
  });
});
