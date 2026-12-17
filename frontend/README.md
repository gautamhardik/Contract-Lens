# ContractLens frontend

React + Vite single-page app for ContractLens. See the repository README for the full project.

```bash
npm ci
npm run dev      # http://localhost:5173, talks to VITE_API_BASE (default http://127.0.0.1:8000)
npm test         # Vitest: markdown rendering (no HTML injection) and the SSE stream parser
npm run lint     # oxlint
npm run build    # production build into dist/
```

`VITE_API_BASE` must point at the deployed API for production builds (the Vercel build fails without it).
