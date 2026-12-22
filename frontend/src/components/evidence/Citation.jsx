/** A source chip: section and page of the clause an answer relies on. Amber = evidence. */
export default function Citation({ citation, onClick, isActive, index }) {
  if (!citation) return null;
  const section = (citation.section_title || citation.section_heading || '').replace(/^§+\s*/, '');
  const number = citation.section_number ? `§${citation.section_number}` : '';
  const label = [number, section].filter(Boolean).join(' ') || 'Passage';
  return (
    <button
      type="button"
      data-testid="citation-pill"
      className="cite"
      data-active={Boolean(isActive)}
      onClick={() => onClick && onClick(citation)}
      title="Show this passage"
    >
      {index != null && <span className="cite__n">{index + 1}</span>}
      <span className="cite__label truncate">{label}</span>
      {citation.page_number != null && <span className="cite__page">p.{citation.page_number}</span>}
    </button>
  );
}
