/**
 * Inline formatting (**bold**, *italic*) built as React elements. Answer text can quote
 * contract text and LLM output, so it is never parsed as HTML.
 */
export function renderInline(text) {
  const out = [];
  const re = /\*\*(.+?)\*\*|\*(.+?)\*/g;
  let last = 0;
  let m;
  let k = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1] !== undefined) out.push(<strong key={k++}>{m[1]}</strong>);
    else out.push(<em key={k++}>{m[2]}</em>);
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/**
 * Lightweight markdown renderer for agent answers.
 * Handles: tables, **bold**, *italic*, bullet lists, plain paragraphs.
 */
export function renderMarkdown(text) {
  if (!text) return null;
  const lines = text.split('\n');
  const elements = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Detect markdown table block (line starts with |)
    if (line.trim().startsWith('|')) {
      const tableLines = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) {
        tableLines.push(lines[i]);
        i++;
      }
      if (tableLines.length >= 2) {
        const headerCells = tableLines[0].split('|').filter((_, ci) => ci > 0 && ci < tableLines[0].split('|').length - 1);
        const bodyRows = tableLines.slice(2); // skip header + separator
        elements.push(
          <div key={`tbl-${i}`} style={{ overflowX: 'auto', margin: '10px 0' }}>
            <table style={{
              width: '100%',
              borderCollapse: 'collapse',
              fontSize: '0.8rem',
              fontFamily: 'var(--font-sans)',
            }}>
              <thead>
                <tr>
                  {headerCells.map((h, hi) => (
                    <th key={hi} style={{
                      padding: '7px 12px',
                      background: 'var(--bg-surface-elevated)',
                      border: '1px solid var(--border-medium)',
                      color: 'var(--text-secondary)',
                      fontWeight: 600,
                      fontSize: '0.72rem',
                      textAlign: 'left',
                      whiteSpace: 'nowrap',
                    }}>{h.trim()}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {bodyRows.map((row, ri) => {
                  const cells = row.split('|').filter((_, ci) => ci > 0 && ci < row.split('|').length - 1);
                  const isDiffRow = cells[0] && cells[0].includes('⬅ differs');
                  return (
                    <tr key={ri} style={{ background: isDiffRow ? 'rgba(209, 110, 75, 0.06)' : 'transparent' }}>
                      {cells.map((cell, ci) => (
                        <td key={ci} style={{
                          padding: '6px 12px',
                          border: '1px solid var(--border-subtle)',
                          color: 'var(--text-primary)',
                          verticalAlign: 'top',
                        }}>{renderInline(cell.trim())}</td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        );
        continue;
      }
    }

    // Bullet list item
    if (line.trim().startsWith('- ') || line.trim().startsWith('* ')) {
      const items = [];
      while (i < lines.length && (lines[i].trim().startsWith('- ') || lines[i].trim().startsWith('* '))) {
        items.push(lines[i].trim().slice(2));
        i++;
      }
      elements.push(
        <ul key={`ul-${i}`} style={{ margin: '4px 0 4px 16px', padding: 0, listStyle: 'disc' }}>
          {items.map((item, ii) => (
            <li key={ii} style={{ color: 'var(--text-primary)', fontSize: '0.85rem', marginBottom: '2px' }}>
              {renderInline(item)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    // Empty line → spacer
    if (line.trim() === '') {
      elements.push(<div key={`sp-${i}`} style={{ height: '6px' }} />);
      i++;
      continue;
    }

    // Regular paragraph with inline bold/italic
    elements.push(
      <p key={`p-${i}`} style={{ margin: '2px 0', fontSize: '0.85rem', color: 'var(--text-primary)', lineHeight: 1.65 }}>
        {renderInline(line)}
      </p>
    );
    i++;
  }

  return <>{elements}</>;
}
