# Majlis — Frontend

Arabic-first, RTL React SPA for Majlis. The UI is built mobile-first and follows the Andalusian design system in `src/`.

For the product overview, architecture, and local full-stack setup, see the [root README](../README.md).

## Stack

React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query, React Router, Motion, Bun.

## Commands

```bash
bun install          # install dependencies
bun run dev          # start Vite dev server
bun run build        # type-check and build production bundle
bun run lint         # Oxlint
bun run test         # Vitest unit tests
bun run e2e          # Playwright end-to-end tests (needs the stack running)
```

`VITE_API_URL` is baked in at build time: `/api/v1` in the Docker Compose stack (same-origin, proxied by nginx) or the absolute API origin when deployed. See `.github/workflows/pages-deploy.yml` and `docs/architecture.md`.
