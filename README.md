<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="ContractLens. Read every contract through a lens. A magnifying lens moves over a real termination clause and highlights the 30 days' written notice.">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-8b6cff?style=flat-square&labelColor=12141b" alt="Python 3.12 or newer">
  <img src="https://img.shields.io/badge/API-FastAPI-7484ff?style=flat-square&labelColor=12141b" alt="FastAPI">
  <img src="https://img.shields.io/badge/UI-React_19_+_Three.js-5e9bff?style=flat-square&labelColor=12141b" alt="React 19 and Three.js">
  <img src="https://img.shields.io/badge/tests-659_passing-4ade9a?style=flat-square&labelColor=12141b" alt="659 tests passing">
  <a href="LICENSE"><img src="https://img.shields.io/badge/code-MIT-2fd6f0?style=flat-square&labelColor=12141b" alt="MIT licence"></a>
</p>

<p align="center">
  <a href="#see-it-work"><b>See it work</b></a> &nbsp;·&nbsp;
  <a href="#what-you-can-do"><b>What you can do</b></a> &nbsp;·&nbsp;
  <a href="#why-you-can-check-it"><b>Why you can check it</b></a> &nbsp;·&nbsp;
  <a href="#how-good-is-it"><b>How good is it</b></a> &nbsp;·&nbsp;
  <a href="#run-it"><b>Run it</b></a>
</p>

<br>

Somewhere in a long contract is the one sentence that can cost you. **ContractLens finds it.** Drop in a PDF, ask in plain English, and get an answer with the exact clause open beside it.

## See it work

<p align="center">
  <img src="docs/assets/demo.webp" width="100%" alt="Someone types: Can we leave this deal early? How much notice do we have to give? The answer appears as a draft, is checked, and the source clause opens beside it.">
</p>
<p align="center"><sub>Real time, not sped up. The first words appear in about a second, and the checked answer about 3 seconds after asking.<br>The contract is a 1998 agreement between CNET and Cyberian Outpost.</sub></p>

## What you can do

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/compare.webp" alt="Two contracts compared side by side in a table: term, renewal and termination.">
<h3>Compare contracts</h3>
Pick two or more and ask once. You get one column per contract, and every row is looked up separately so fewer clauses are missed.
</td>
<td width="50%" valign="top">
<img src="docs/assets/answer.webp" alt="An answer about termination with its source clause open beside it.">
<h3>See the source</h3>
Every answer links to its clause. One click shows the contract's own words, the page, and where they sit on it.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/documents.webp" alt="The document reader with governing law, payment terms, effective date and parties shown above the contract.">
<h3>Skip to the key facts</h3>
Governing law, payment terms, dates and parties are pulled out on upload. Amendments can be compared with the agreement they change.
</td>
<td width="50%" valign="top">
<img src="docs/assets/portfolio.webp" alt="The portfolio page: contracts, obligations, milestones, risks, governing law and counterparties.">
<h3>See the whole portfolio</h3>
Who must do what, which dates are coming, and which terms deserve a second look, across every contract.
</td>
</tr>
</table>

**Ask for it the way you need it.** Any answer can become a:

`table` `summary` `plain-English explanation` `legal memo` `report` `email` `checklist` `timeline` `Q&A` `risk register` `obligations register` `slide outline` `CSV` `JSON`

It can also answer in 19 languages. And yes, there is a [light mode](docs/assets/light.webp).

## Why you can check it

A confident wrong answer is worse than none. So the text you see first is labelled as a draft, and it only gets the green label after two separate checks.

<p align="center">
  <img src="docs/assets/how-it-works.svg" width="100%" alt="Five steps: find the clauses, write the answer with citations, match the facts, check the meaning, label the answer. A rejected answer is corrected once. If it fails again it is not shown.">
</p>

## How good is it

<p align="center">
  <img src="docs/assets/results.svg" width="100%" alt="On 127 questions: 102 correct when first asked and 118 now. Partly correct 3, now 6. No answer 13, now 0. Wrong 9, now 3. Typical wait 3.7 seconds. 139 of 168 table and comparison items right. 72 of 76 answers marked Checked were right.">
</p>

**Read these numbers with care:**

- Expect less than 93% on contracts it has never seen. When first asked, sets of new contracts scored between 76% and 87%.
- "Checked" is strong evidence, not a guarantee. Of 76 such answers, 3 were only partly right and 1 was wrong.
- Tables and comparisons take longer, typically 15 to 30 seconds and sometimes close to a minute.
- Most answers were graded by a second AI model from a different family, and the rest were read by hand.

The method, every result file and the known weak spots are in **[docs/EVALUATION.md](docs/EVALUATION.md)**.

> [!IMPORTANT]
> ContractLens helps you read contracts. It is not legal advice. Open the clause before you rely on an answer.

## Run it

You need Python 3.12+ and Node 22.22+ (or 24.15+).

```bash
git clone https://github.com/gautamhardik/Contract-Lens.git
cd Contract-Lens
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                 # add a free NVIDIA_API_KEY for written answers
python scripts/build_parse_cache.py  # once: reads the 18 sample contracts
uvicorn src.api.server:app --port 8000
```

In a second terminal:

```bash
cd frontend
npm ci
npm run dev                          # http://localhost:5173
```

**No key?** It still runs, fully offline, and answers by quoting the contract. To add your own PDFs locally, set `CONTRACTLENS_ANON_ROLE=admin` in `.env`.

**Docker:** `docker compose up --build` &nbsp;·&nbsp; **Free hosting:** [Vercel + Neon guide](docs/DEPLOY_VERCEL.md)

## Under the hood

```mermaid
flowchart LR
  subgraph IN["When you add a contract"]
    direction LR
    PDF([PDF]) --> READ["Read text<br/>and positions"] --> FACTS["Extract facts,<br/>duties and dates"]
    READ --> INDEX["Search index"]
  end
  subgraph ASK["When you ask"]
    direction LR
    Q([Question]) --> PLAN["Work out which<br/>contracts and clauses"] --> SEARCH["Keyword +<br/>meaning search"] --> WRITE["Write with<br/>citations"] --> CHECK{"Two<br/>checks"}
    CHECK -- pass --> OUT(["Labelled answer<br/>+ sources"])
    CHECK -. "correct once" .-> WRITE
  end
  INDEX --> SEARCH
  FACTS --> PLAN
  classDef io fill:#ffc46b,stroke:#ffc46b,color:#14151b
  classDef chk fill:#4ade9a,stroke:#4ade9a,color:#06281a
  class PDF,Q,OUT io
  class CHECK chk
```

| Part | Built with |
|---|---|
| Search | BM25 keywords plus vectors, merged by rank |
| Answers and checks | Nemotron 3.5 on NVIDIA's free API, with OpenRouter's free models as backup |
| Backend | FastAPI, live streaming, rate limits, Prometheus metrics |
| Storage | Local files, or Neon Postgres and Vercel Blob |
| Frontend | React, Vite, Three.js and Motion |

<details>
<summary><b>Where everything lives</b></summary>
<br>

```
src/api         web API, access keys, limits
src/agent       understands the question and picks the tools
src/retrieval   search: keywords, vectors, clause finder
src/rag         writes, checks and corrects answers
src/ingestion   reads PDFs and extracts facts
src/temporal    dates, obligations, amendments
src/graph       links contracts, parties and terms
src/risk        risk signals
src/storage     local files, or Postgres + Blob
frontend/       the React app
scripts/        evaluation and setup
experiments/    research benchmarks and result files
Data/raw        18 sample contracts
```

</details>

**Go deeper:** [Reference: labels, formats, models, settings](docs/REFERENCE.md) &nbsp;·&nbsp; [Evaluation](docs/EVALUATION.md) &nbsp;·&nbsp; [Operations](docs/OPERATIONS.md) &nbsp;·&nbsp; [Deploy](docs/DEPLOY_VERCEL.md)

**Run the tests:** `pytest -q` and `cd frontend && npm test`

## Licence and credits

The code is [MIT](LICENSE). The sample contracts are public SEC filings by third parties and are not covered by it ([sources](Data/SOURCES.md)). Testing uses [CUAD](https://www.atticusprojectai.org/cuad) by The Atticus Project (CC BY 4.0).
