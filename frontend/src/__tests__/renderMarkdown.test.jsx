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
