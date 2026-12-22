import AmendmentDiff from './AmendmentDiff';

/** The amendment comparison shown inside a chat answer. */
export default function AmendmentIntelligenceCard({ diffData }) {
  return <AmendmentDiff data={diffData} compact />;
}
