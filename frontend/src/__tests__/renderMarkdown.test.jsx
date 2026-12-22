// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import { renderMarkdown } from '../features/chat/renderMarkdown';

afterEach(cleanup);

const show = (text) => render(<div>{renderMarkdown(text)}</div>).container;

describe('renderMarkdown', () => {
  it('shows HTML in answers as text, never as markup', () => {
    const payload = '<img src=x onerror="window.__pwned=1"> and <script>window.__pwned=2</script>';
    for (const text of [payload, `- ${payload}`, `| a |\n|---|\n| ${payload} |`]) {
      const el = show(text);
      expect(el.querySelector('img')).toBeNull();
      expect(el.querySelector('script')).toBeNull();
      expect(el.textContent).toContain('<img src=x');
    }
    expect(window.__pwned).toBeUndefined();
  });

  it('keeps bold and italic formatting', () => {
    const el = show('The **Supplier** must *promptly* pay.');
    expect(el.querySelector('strong').textContent).toBe('Supplier');
    expect(el.querySelector('em').textContent).toBe('promptly');
  });

  it('renders tables and lists', () => {
    const el = show('| Field | Value |\n|---|---|\n| Law | **Delaware** |\n\n- one\n- two');
    expect(el.querySelectorAll('td')).toHaveLength(2);
    expect(el.querySelector('td strong').textContent).toBe('Delaware');
    expect(el.querySelectorAll('li')).toHaveLength(2);
  });
});

describe('renderMarkdown answer formats', () => {
  const show = (md) => render(<div>{renderMarkdown(md)}</div>).container;

  it('renders numbered lists, quotes, checklists and rules', () => {
    const c = show('1. Send notice\n2. Wait 60 days\n\n> Either party may terminate.\n\n- [ ] Check renewal\n- [x] Check law\n\n---');
    expect(c.querySelectorAll('ol li')).toHaveLength(2);
    expect(c.querySelector('blockquote').textContent).toContain('Either party may terminate.');
    expect(c.querySelectorAll('li.prose__check')).toHaveLength(2);
    expect(c.querySelector('li[data-done="true"]').textContent).toContain('Check law');
    expect(c.querySelector('hr')).not.toBeNull();
  });

  it('renders tables with formatted headers and ragged rows', () => {
    const c = show('| **Term** | Detail |\n|---|:--:|\n| Law | California |\n| Notice |');
    expect(c.querySelector('th strong').textContent).toBe('Term');
    expect(c.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(c.querySelectorAll('tbody tr')[1].querySelectorAll('td')).toHaveLength(2);
  });

  it('shows csv blocks verbatim and never interprets html', () => {
    const c = show('```csv\ncontract,law\nAMX,Texas\n```\n<img src=x onerror=alert(1)>');
    expect(c.querySelector('figcaption').textContent).toBe('CSV');
    expect(c.querySelector('pre').textContent).toBe('contract,law\nAMX,Texas');
    expect(c.querySelector('img')).toBeNull();
  });
});

describe('redactions', () => {
  it('shows [*****] as a redaction marker, not as formatting', () => {
    const c = render(<div>{renderMarkdown('Notice of [*****] days and **bold** text')}</div>).container;
    expect(c.querySelector('.redacted').textContent).toBe('redacted');
    expect(c.querySelector('strong').textContent).toBe('bold');
    expect(c.textContent).not.toContain('[*]');
  });
});

describe('bold text around a redaction', () => {
  it('stays bold and shows no asterisks', () => {
    const c = render(<div>{renderMarkdown('**Either party may leave on [*****] notice, [***] days.** Then more.')}</div>).container;
    expect(c.querySelector('strong').textContent).toBe('Either party may leave on redacted notice, redacted days.');
    expect(c.querySelectorAll('.redacted').length).toBe(2);
    expect(c.textContent).not.toContain('*');
  });
});
