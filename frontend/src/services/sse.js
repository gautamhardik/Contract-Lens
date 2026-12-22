/**
 * Incremental parser for a Server-Sent Events stream.
 *
 * feed(text) takes the next decoded piece of the stream and returns the complete events
 * it finished, as { event, data } with `data` parsed from JSON (or null when it is not
 * JSON). Handles CRLF line endings, multi-line `data:` fields and comment lines.
 */
export function createSseParser() {
  let buffer = '';

  function parseBlock(block) {
    let event = 'message';
    const dataLines = [];
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue;
      const idx = line.indexOf(':');
      const field = idx === -1 ? line : line.slice(0, idx);
      let value = idx === -1 ? '' : line.slice(idx + 1);
      if (value.startsWith(' ')) value = value.slice(1);
      if (field === 'event') event = value;
      else if (field === 'data') dataLines.push(value);
    }
    if (!dataLines.length) return null;
    const raw = dataLines.join('\n');
    let data = null;
    try { data = JSON.parse(raw); } catch { data = null; }
    return { event, data, raw };
  }

  return {
    feed(text) {
      buffer += text.replace(/\r\n?/g, '\n');
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() || '';
      return blocks.map(parseBlock).filter(Boolean);
    },
    /** Events left in the buffer when the stream ends without a final blank line. */
    flush() {
      const rest = buffer;
      buffer = '';
      const evt = rest.trim() ? parseBlock(rest) : null;
      return evt ? [evt] : [];
    },
  };
}

/**
 * The draft text after a `draft` event: { append } adds to it, { text } replaces it
 * (the first piece, or a new attempt).
 */
export function applyDraft(current, data) {
  if (typeof data?.text === 'string') return data.text;
  return typeof data?.append === 'string' ? current + data.append : current;
}
