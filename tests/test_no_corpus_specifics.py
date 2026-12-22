"""Product code must not special-case the bundled sample contracts.

The sample corpus (Data/raw) is example data. Logic keyed to its party names,
file names or document ids breaks on any other set of contracts (an amendment
link to "doc_03" and an "E*TRADE" default party were found in the 2026-12 audit).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Names taken from the bundled sample contracts.
CORPUS_NAMES = [
    r"e\*?-?trade", r"foxconn", r"turtle beach", r"sabre", r"\bdxc\b", r"guidehouse", r"jpmorgan",
    r"karman", r"\bscyx\b", r"marqeta", r"robertson tech", r"\bviac\b", r"spare backup", r"hewlett",
    r"sun microsystems", r"best circuit", r"\bamx\b", r"tns smart", r"ge power", r"access worldwide",
    r"access[\s\-–]+e",
]
# Hardcoded document ids such as "doc_03" (format examples in docstrings are allowed).
DOC_ID_LITERAL = re.compile(r"[\"']doc_\d{2}[\"']|contract_doc_\d{2}")


def _source_files():
    for base, exts in ((ROOT / "src", {".py"}), (ROOT / "frontend" / "src", {".js", ".jsx"})):
        for p in base.rglob("*"):
            if p.suffix in exts:
                yield p


def test_no_sample_corpus_names_in_product_code():
    hits = []
    for p in _source_files():
        text = p.read_text(encoding="utf-8", errors="ignore").lower()
        for pat in CORPUS_NAMES:
            for m in re.finditer(pat, text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"{p.relative_to(ROOT)}:{line}: {m.group(0)}")
    assert not hits, "Sample-corpus names in product code:\n" + "\n".join(hits)


def test_no_hardcoded_document_ids_in_product_code():
    hits = []
    for p in _source_files():
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if DOC_ID_LITERAL.search(line):
                hits.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not hits, "Hardcoded document ids:\n" + "\n".join(hits)


def test_no_machine_specific_paths():
    """Tests and code must find data relative to the repository: an absolute path to
    one developer's folder passes there (reading a different copy) and fails in CI."""
    import re
    root = Path(__file__).resolve().parent.parent
    offenders = []
    # Code, and links in docs: a file:///C:/Users/... link opens only on one machine.
    # The chronicle and audit notes quote such paths when describing this very problem.
    allowed = {"PROJECT_CHRONICLE.md", "AUDIT_FINDINGS.md", Path(__file__).name}
    for folder in ("src", "tests", "scripts", "api", "experiments", "docs", "Data", "."):
        base = root / folder
        pattern = "*" if folder == "." else "**/*"
        for p in base.glob(pattern):
            if (p.suffix not in (".py", ".md") or p.name in allowed or not p.is_file()
                    or any(part in (".venv", "node_modules", "chronicle_archive") for part in p.parts)):
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"[a-zA-Z]:[\\/]+Users[\\/]", text):
                offenders.append(str(p.relative_to(root)))
    assert not offenders, f"machine-specific paths in: {offenders}"
