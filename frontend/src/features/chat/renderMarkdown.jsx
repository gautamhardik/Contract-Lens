/**
 * Inline formatting (**bold**, *italic*) built as React elements. Answer text can quote
 * contract text and LLM output, so it is never parsed as HTML.
 */
// Redactions in filed contracts ("[*****]") are not formatting. They are swapped for one
// private character first, so bold text around them still closes, then shown as a marker.
const REDACTION = '\uE000';

function withRedactions(text, key) {
  const parts = text.split(REDACTION);
  if (parts.length === 1) return text;
  return parts.flatMap((part, i) => (i === 0 ? [part] : [
    <span key={`${key}r${i}`} className="redacted" title="Redacted in the filed contract">redacted</span>, part]));
}

export function renderInline(input) {
  const text = String(input).replace(/\[\*{2,}\]/g, REDACTION);
  const out = [];
  const re = /\*\*(.+?)\*\*|\*(.+?)\*/g;
  let last = 0;
  let m;
  let k = 0;
  const plain = (t) => { const r = withRedactions(t, k++); if (Array.isArray(r)) out.push(...r); else out.push(r); };
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) plain(text.slice(last, m.index));
    if (m[1] !== undefined) out.push(<strong key={`b${k++}`}>{withRedactions(m[1], k)}</strong>);
    else out.push(<em key={`i${k++}`}>{withRedactions(m[2], k)}</em>);
    last = re.lastIndex;
  }
  if (last < text.length) plain(text.slice(last));
  return out;
}

const BULLET = /^\s*(?:[-*•])\s+/;
const NUMBERED = /^\s*(\d{1,3})[.)]\s+/;
const QUOTE = /^\s*>\s?/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function splitRow(line) {
  let row = line.trim();
  if (row.startsWith('|')) row = row.slice(1);
  if (row.endsWith('|')) row = row.slice(0, -1);
  return row.split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, '|').trim());
}

function listItem(text, key) {
  const box = text.match(/^\[( |x|X)\]\s+(.*)$/);
  if (box) {
    const done = box[1].toLowerCase() === 'x';
    return (
      <li key={key} className="prose__check" data-done={done ? 'true' : undefined}>
        <span className="prose__box" aria-hidden="true">{done ? '✓' : ''}</span>
        <span className="sr-only">{done ? 'Done: ' : 'To do: '}</span>
        {renderInline(box[2])}
      </li>
    );
  }
  return <li key={key}>{renderInline(text)}</li>;
}

/**
 * Lightweight markdown renderer for agent answers.
 * Handles: headings, tables, bullet / numbered / check lists, block quotes,
 * fenced code blocks, horizontal rules, **bold**, *italic*, paragraphs. Output is React elements only.
 */
export function renderMarkdown(text) {
  if (!text) return null;
  const lines = text.replace(/\r/g, '').split('\n');
  const elements = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (```csv / ```json exports): shown as-is, with a label.
    const fence = line.match(/^\s*```\s*([\w-]*)\s*$/);
    if (fence) {
      const code = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        code.push(lines[i]);
        i++;
      }
      i++; // closing fence
      elements.push(
        <figure key={`code-${i}`} className="prose__code">
          {fence[1] && <figcaption>{fence[1].toUpperCase()}</figcaption>}
          <pre><code>{code.join('\n')}</code></pre>
        </figure>
      );
      continue;
    }

    // Table: a row of cells followed by a separator row (|---|---|).
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes('-')) {
      const header = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
        rows.push(splitRow(lines[i]));
        i++;
      }
      elements.push(
        <div key={`tbl-${i}`} className="prose__table">
          <table>
            <thead>
              <tr>{header.map((h, hi) => <th key={hi} scope="col">{renderInline(h)}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((cells, ri) => (
                <tr key={ri} data-differs={cells[0] && cells[0].includes('⬅ differs') ? 'true' : undefined}>
                  {header.map((_, ci) => <td key={ci}>{renderInline(cells[ci] || '')}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (RULE.test(line)) {
      elements.push(<hr key={`hr-${i}`} />);
      i++;
      continue;
    }

    if (BULLET.test(line)) {
      const items = [];
      while (i < lines.length && BULLET.test(lines[i])) {
        items.push(lines[i].replace(BULLET, ''));
        i++;
      }
      elements.push(<ul key={`ul-${i}`}>{items.map((t, ii) => listItem(t, ii))}</ul>);
      continue;
    }

    const num = line.match(NUMBERED);
    if (num) {
      const items = [];
      while (i < lines.length && NUMBERED.test(lines[i])) {
        items.push(lines[i].replace(NUMBERED, ''));
        i++;
      }
      elements.push(
        <ol key={`ol-${i}`} start={Number(num[1]) !== 1 ? Number(num[1]) : undefined}>
          {items.map((t, ii) => listItem(t, ii))}
        </ol>
      );
      continue;
    }

    if (QUOTE.test(line)) {
      const quoted = [];
      while (i < lines.length && QUOTE.test(lines[i])) {
        quoted.push(lines[i].replace(QUOTE, ''));
        i++;
      }
      elements.push(
        <blockquote key={`q-${i}`}>
          {quoted.filter((q) => q.trim()).map((q, qi) => <p key={qi}>{renderInline(q)}</p>)}
        </blockquote>
      );
      continue;
    }

    // Heading (#, ##, ###): one visual level is enough inside an answer.
    const heading = line.match(/^\s*#{1,4}\s+(.+?)\s*#*\s*$/);
    if (heading) {
      elements.push(<h3 key={`h-${i}`}>{renderInline(heading[1])}</h3>);
      i++;
      continue;
    }

    if (line.trim() === '') {
      elements.push(<div key={`sp-${i}`} className="prose__gap" />);
      i++;
      continue;
    }

    elements.push(<p key={`p-${i}`}>{renderInline(line)}</p>);
    i++;
  }

  return <>{elements}</>;
}
