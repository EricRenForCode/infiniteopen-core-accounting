# Core Accounting — Frontend

Chinese accounting system UI built with React 19, Vite 8, and TypeScript.

## Tech Stack

- **Framework:** React 19 + TypeScript 6
- **Build tool:** Vite 8
- **Styling:** Tailwind CSS v4
- **Routing:** TanStack Router
- **Server state:** TanStack Query v5
- **Client state:** Zustand v5
- **Forms:** React Hook Form + Zod validation
- **HTTP:** Axios (with JWT auto-refresh)
- **Testing:** Vitest + Testing Library
- **Charts:** Recharts
- **Icons:** Lucide React

## Prerequisites

- Node.js 22.13+
- pnpm 10, matching CI and the Docker build. Keep the committed `pnpm-lock.yaml`.
- Backend running at `http://127.0.0.1:8000`

### Getting pnpm (via Corepack)

You don't need a separate pnpm install — Corepack ships with Node and manages it:

```bash
corepack enable          # one-time; symlinks pnpm into PATH (use sudo if Node is system-wide)
```

If you'd rather not enable it globally, prefix any command with `corepack`
(e.g. `corepack pnpm install`, `corepack pnpm dev`) — it works without `corepack enable`.
As a fallback, the standalone installer also works: `curl -fsSL https://get.pnpm.io/install.sh | sh -`.

## Quick Start

### 1. Install dependencies

```bash
cd frontend
pnpm install --frozen-lockfile
```

### 2. Start the development server

```bash
pnpm dev
```

The app is now live at [http://localhost:5173](http://localhost:5173).

Vite provides hot module replacement — changes appear instantly without a full reload.

### 3. Build for production

```bash
pnpm build
```

The optimized output goes to `dist/`. Preview it with:

```bash
pnpm preview
```

## Project Structure

```
frontend/
├── public/
│   └── icons.svg              # SVG icon sprite
├── src/
│   ├── components/            # Reusable UI components
│   │   ├── layout/            # AppShell, Header, Sidebar, Breadcrumb
│   │   ├── DataTable/         # Generic sortable/selectable data table
│   │   ├── AccountPicker.tsx  # Tree-select for chart of accounts
│   │   ├── AmountInput.tsx    # Formatted numeric input
│   │   ├── BalanceBar.tsx     # Debit/credit indicator
│   │   ├── ConfirmDialog.tsx  # Confirmation modal
│   │   ├── ErrorCard.tsx      # Error display with retry
│   │   └── Skeleton.tsx       # Loading placeholders
│   ├── hooks/                 # Custom React hooks (auth, permissions, period)
│   ├── lib/                   # API client, utils, constants
│   │   ├── api.ts             # Axios instance with JWT interceptors
│   │   ├── utils.ts           # Amount/date formatting, cn() helper
│   │   └── constants.ts       # Roles, statuses, permissions, error codes
│   ├── stores/                # Zustand stores (app state, user/auth)
│   ├── types/                 # TypeScript type definitions
│   ├── __tests__/             # Vitest tests
│   ├── main.tsx               # App entry point
│   ├── index.css              # Tailwind + custom design tokens
│   └── routeTree.tsx          # All route definitions (~40 routes)
├── index.html                 # Entry HTML (lang="zh-CN")
├── vite.config.ts             # Vite config (React, Tailwind, path aliases)
├── vitest.config.ts           # Vitest config (jsdom environment)
├── tsconfig.json              # TypeScript config
├── eslint.config.js           # ESLint flat config
└── package.json
```

## Available Scripts

> If pnpm isn't on your PATH, prefix any command below with `corepack`
> (e.g. `corepack pnpm dev`, `corepack pnpm build`, `corepack pnpm test`).

| Command | Description |
|---|---|
| `pnpm dev` | Start dev server (port 5173, HMR) |
| `pnpm build` | Type-check and build for production |
| `pnpm preview` | Preview production build locally |
| `pnpm lint` | Run ESLint |
| `pnpm test` | Run tests once |
| `pnpm test:watch` | Run tests in watch mode |
| `pnpm test:coverage` | Run tests with coverage report |
| `pnpm format` | Format source files with Prettier |

## API and deployment

Axios uses `/api/v1` on the same origin. Vite proxies `/api` to `http://127.0.0.1:8000` during development. If you start the API on another port, set the target when starting Vite.

```bash
DEV_API_TARGET=http://127.0.0.1:8002 pnpm dev
```

Check [the proxied health endpoint](http://localhost:5173/api/v1/health) for `db` and `redis` both reporting `ok`. The development build can log in with the local test account. Never point it at production.

The [production installer](../document/deployment-guide.md) builds the frontend with [the Nginx Dockerfile](../deploy/nginx/Dockerfile). Nginx serves the static files and proxies `/api` to the backend container. `DEV_API_TARGET` has no effect on production routing.
