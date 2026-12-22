# ContractLens: Workspace Guidelines & Agent Entry Point

This workspace is configured with a persistent, context-efficient agent memory system.

## 🎯 Task Execution Protocol
Future tasks must follow the bounded execution loop:
```
Read docs/internal/agent-context/STATUS.md & FILE_MAP.md
           ↓
Identify minimum relevant files (Do NOT scan whole repo)
           ↓
Make focused changes adhering to .agents/rules/
           ↓
Run targeted validation
           ↓
Update docs/internal/agent-context/ if durable facts changed (see CONTEXT_PROTOCOL.md)
           ↓
STOP
```

## 📚 Key Context Pointers
- **Mission & Constraints**: [`docs/internal/agent-context/PROJECT.md`](docs/internal/agent-context/PROJECT.md)
- **Current Status & Milestones**: [`docs/internal/agent-context/STATUS.md`](docs/internal/agent-context/STATUS.md)
- **Directory Orientation**: [`docs/internal/agent-context/FILE_MAP.md`](docs/internal/agent-context/FILE_MAP.md)
- **Architecture (Current vs Planned)**: [`docs/internal/agent-context/ARCHITECTURE.md`](docs/internal/agent-context/ARCHITECTURE.md)
- **Engineering Decisions**: [`docs/internal/agent-context/DECISIONS.md`](docs/internal/agent-context/DECISIONS.md)
- **Dataset Inventory**: [`docs/internal/agent-context/DATASET.md`](docs/internal/agent-context/DATASET.md)
- **Memory Protocol**: [`docs/internal/agent-context/CONTEXT_PROTOCOL.md`](docs/internal/agent-context/CONTEXT_PROTOCOL.md)

## ⚠️ Non-Negotiable Constraints
1. `Data/raw/` is strictly immutable. Never edit, move, or delete original PDFs.
2. Do not scan the entire repository recursively for routine tasks.
3. Keep code changes small, verified, and well-bounded.
4. Clean up transient files: Delete temporary scripts, intermediate generators, dead code, and caches (`__pycache__`, `.pytest_cache`) immediately after use to keep directories clean.
