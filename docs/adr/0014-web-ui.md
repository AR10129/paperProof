# ADR-0014: Review UI — React + Vite + TypeScript + pdf.js

- Status: proposed · Date: 2026-12-06

## Context
Internal tool: upload, results, review with bbox highlights and keyboard shortcuts, Q&A, labeling mode.

## Options
1. **React + Vite SPA, pdf.js (`pdfjs-dist`) with a canvas/SVG overlay**, TanStack Query. 2. Next.js. 3. Server-rendered Go templates + htmx.

## Failure modes
1. CORS/auth plumbing; pdf.js worker bundling quirks.
2. SSR not needed; extra Node server to run and secure.
3. Highlight/zoom/keyboard-heavy interaction is painful without a client framework.

## Decision
Option 1, served as static files behind Caddy on the same origin as the api (no CORS). We render **page images from the worker** by default (works for scans/DOCX uniformly) and use pdf.js only for native PDFs where text selection helps; bboxes are in the same normalized page space either way.

## Mitigations
Playwright e2e test for the review flow; TS types generated from `/schemas`.

## How we'll know it was wrong
Reviewer time per field > 10 s median in M7 usability check.
