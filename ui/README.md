# Zinc Systems — Bank Reconciliation UI

React + TypeScript frontend for the Zinc Systems bank reconciliation agent.

## Stack

- [Vite](https://vitejs.dev/) — build tool and dev server
- [React 18](https://react.dev/) — UI framework
- [TypeScript](https://www.typescriptlang.org/) — type safety
- [Tailwind CSS](https://tailwindcss.com/) — utility-first styling
- No external component libraries

## Getting started

Make sure the backend API is running on `http://localhost:8000` before starting the dev server.

```bash
cd ui
npm install
npm run dev
```

The app will be available at `http://localhost:5173`. All `/api` and `/health` requests are proxied to the backend automatically — no CORS configuration required.

## Build for production

```bash
npm run build
```

Output is written to `ui/dist/`. Serve the `dist` folder with any static file server or configure the backend (FastAPI) to serve it at the root.

## Pages

| Tab | Description |
|-----|-------------|
| **Run Reconciliation** | Upload bank statement + ledger CSVs, POST to `/api/agents/bank-reconciliation/run`, view matched/fuzzy/escalated/auto-fixed counts |
| **Exception Queue** | List all exceptions, approve/reject/override each with an actor modal |
| **Audit Chain** | Enter a run ID, verify the cryptographic hash chain, browse the full audit event timeline |
| **Agent Status** | Live status card fetched from `/api/agents/bank-reconciliation/status` |

## API proxy

`vite.config.ts` proxies the following paths to `http://localhost:8000`:

```
/api  →  http://localhost:8000/api
/health  →  http://localhost:8000/health
```

To point at a different backend, edit `vite.config.ts`:

```ts
proxy: {
  '/api': {
    target: 'http://your-backend-host:port',
    changeOrigin: true,
  },
}
```

## Project structure

```
ui/
├── index.html
├── package.json
├── tsconfig.json
├── tsconfig.node.json
├── vite.config.ts
├── tailwind.config.js
├── postcss.config.js
└── src/
    ├── main.tsx          # React root
    ├── App.tsx           # Tab shell + health badge
    ├── index.css         # Tailwind directives + custom keyframes
    ├── types.ts          # Shared TypeScript interfaces
    ├── components/
    │   ├── Badge.tsx     # Coloured status badge
    │   └── Modal.tsx     # Actor/reason modal for exception actions
    └── pages/
        ├── RunReconciliation.tsx
        ├── ExceptionQueue.tsx
        ├── AuditChain.tsx
        └── AgentStatus.tsx
```
