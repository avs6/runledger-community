---
title: "WCAG 2.1 AA checklist"
description: "What the RunLedger dashboard does for each WCAG 2.1 A/AA success criterion, how it was checked, and the known gaps."
---

# WCAG 2.1 AA checklist (dashboard)

Scope: the Next.js dashboard in `apps/web` (sign-in, the six nav areas and every page in
`lib/nav.ts`). Not in scope: the public docs site, the Redoc API reference (third-party, vendored
under `/api-docs`), PDFs and CSVs the dashboard exports, and email notifications.

Status as of 2026-11-29 (review streams W2-B and W2-B3). "Verified" means checked by the automated
suite below on every nav page, with realistic data, plus a manual keyboard pass of the shared
components; it does not mean an audit by people who use assistive technology. The screen-reader
passes are scripted in [`screen-reader-test-script.md`](./screen-reader-test-script.md) and are
**manual check pending (owner)**.

## How it is checked

| Check | Where | What fails the build |
|---|---|---|
| Static lint | `npm run lint` (`plugin:jsx-a11y/recommended`, errors) and `npm run lint:a11y` | Any jsx-a11y rule: missing labels, non-keyboard click handlers, `autoFocus`, invalid ARIA, unfocusable interactive roles; any `window.confirm()` (`no-restricted-globals` / `no-restricted-properties`, errors since W2-B3) |
| Raw colours | `npm run lint` (`no-restricted-syntax`) | Any raw hex in TSX outside `lib/tokens.ts` / `tailwind.config.ts` |
| axe-core | `e2e/a11y.spec.ts` (`@axe-core/playwright`, tags `wcag2a wcag2aa wcag21a wcag21aa`) | A serious or critical violation on any nav page in light mode, dark mode, or at a 375 px phone viewport; any horizontal page scroll at 375 px; the mobile drawer not opening/closing |
| 200 % zoom | `e2e/a11y-extended.spec.ts` (640 × 400 CSS viewport = 1280 × 800 at 200 %) | A serious or critical axe violation on any nav page, or any horizontal page scroll |
| Text spacing | `e2e/a11y-extended.spec.ts` (WCAG 1.4.12 overrides injected on Workflows, Agents, Runs, Gateway, Budgets, API keys, Alert rules, Settings) | Clipped text in a header, nav, heading, button, tab, table cell, label, status or paragraph (deliberate one-line `truncate` is exempt), or sibling controls that overlap |
| Accessibility-tree snapshots | `e2e/a11y-extended.spec.ts` (`toMatchAriaSnapshot`) | Landmark, role or name changes in sign-in, the shell and main nav, a DataTable page (Agents), a form with errors (Alert rules: focus, `aria-invalid`, description) and a confirm dialog (focus in, Escape, focus back to the opener) |
| Real data | `e2e/fixtures/seed-traffic.ts` (`E2E_SEED_TRAFFIC=1`, throwaway stacks only) | Runs first: workflows, a gateway route to a mock provider, budgets, an alert rule, tags, an agent, a prompt, 12 gateway calls and ~40 ingested runs with spans, model and tool calls, outcomes, end users and sessions, all through public APIs |
| Smoke | `e2e/smoke.spec.ts` | Errors on any nav page (unchanged; runs alongside) |
| Screen readers | [`screen-reader-test-script.md`](./screen-reader-test-script.md) (NVDA + Chrome, VoiceOver + Safari) | Manual; **manual check pending (owner)** |

`npm run e2e` runs all the specs; CI's "E2E smoke + axe accessibility" job runs them against a
fresh stack. To test with data, point the suite at a throwaway stack and set `E2E_SEED_TRAFFIC=1`,
`E2E_API_URL` and `E2E_GATEWAY_URL` (the gateway's `OLLAMA_BASE_URL` must point at
`scripts/core/mock_openai_provider.py`). The fixture refuses non-local hosts.

Moderate and minor axe findings are not gating; run with `E2E_A11Y_VERBOSE=1` to print them, or
`E2E_A11Y_REPORT=<file>` to write every finding as JSON lines.

## Criteria

Legend: **Supports** · **Partial** (works with known gaps listed) · **Not verified** (no known issue, not tested yet) · **N/A**.

### Perceivable

| SC | Level | Status | How |
|---|---|---|---|
| 1.1.1 Non-text content | A | Partial | Icon-only buttons have `aria-label`s and their icons are `aria-hidden`; decorative SVG is hidden. **Gap:** charts (Recharts, Sankey, React Flow graphs) have no text alternative or data-table fallback yet; most chart cards show the same numbers in an adjacent table or KPI strip, but not all. |
| 1.2.x Time-based media | A/AA | N/A | No audio or video. |
| 1.3.1 Info and relationships | A | Supports | Landmarks (`header`, `nav` "Main" and "Breadcrumb", `main#main-content`), one `h1` per page header, form fields associated with labels (`htmlFor`/`id`, or `aria-label` where the visual label is a placeholder), grouped checkboxes/radio-style buttons in `role="group"` with a label, tables with `scope="col"` headers, tabs with `tablist`/`tab`/`tabpanel`. |
| 1.3.2 Meaningful sequence | A | Supports | DOM order matches visual order; the mobile drawer is inserted before `main`. |
| 1.3.3 Sensory characteristics | A | Supports | Instructions don't rely on shape or position alone. |
| 1.3.4 Orientation | AA | Supports | No orientation lock (CSS or manifest). |
| 1.3.5 Identify input purpose | AA | Supports | `autocomplete` on every field that collects personal data: sign-in, password reset and change (`current-password`/`new-password`), first-run setup (`name`, `organization`, `username`), organization profile (`organization`), user and member invites and new organizations (`email`, `name`, `new-password` for temporary passwords), the API-key "created by" filter (`email`). Fields that hold operator configuration (names, ids, aliases, JSON) get `autocomplete="off"` so the browser doesn't offer personal data there. |
| 1.4.1 Use of colour | A | Partial | Status badges carry text; chart series use the categorical `CHART_SERIES` palette (distinct hues) instead of single-hue ramps. **Gap:** some sparkline/heat cells encode state by colour only. |
| 1.4.2 Audio control | A | N/A | |
| 1.4.3 Contrast (minimum) | AA | Supports | Semantic tokens (`--status-*`, `--severity-*`, `--scope-*`, `--runtime-*`, `--muted-foreground`, `--primary`, `--primary-text`, `--input-placeholder`) were re-tuned to ≥ 4.5:1 as text on white, the page background and the tertiary surface (light) and on card/secondary/tertiary surfaces (dark). A generated block in `app/globals.css` lifts Tailwind shades that fall below 4.5:1 (for example `text-emerald-600` → emerald-700 in light mode, `text-blue-600` → blue-400 in dark mode, white text on `bg-cyan-600` → cyan-700). axe colour-contrast passes on every nav page in both modes. |
| 1.4.4 Resize text | AA | Supports | Every nav page is checked at 200 % zoom (640 × 400 CSS viewport): no serious axe violation and no horizontal page scroll. Text uses rem sizes. |
| 1.4.5 Images of text | AA | Supports | None, apart from the logo. |
| 1.4.10 Reflow | AA | Supports | At 375 px (≈ 320 CSS px at 117 %): the sidebar becomes a drawer, `DataTable` renders stacked cards, wide custom tables and code blocks scroll inside a focusable region, header action rows and segmented tab bars wrap or scroll. The axe suite fails on any horizontal page scroll. **Gap:** dense charts are readable but cramped. |
| 1.4.11 Non-text contrast | AA | Partial | Focus outline uses `--ring` (≥ 3:1 on both themes); form borders meet 3:1 against white. **Gap:** some light card borders (`slate-200`) are decorative and below 3:1, which is allowed only because they don't identify controls; chart gridlines are decorative. |
| 1.4.12 Text spacing | AA | Supports | The suite injects the WCAG text-spacing values on eight pages that between them use every shared component and fails on clipped or overlapping text. Deliberate single-line truncation (`truncate`, with the full text in `title`) is exempt. |
| 1.4.13 Content on hover or focus | AA | Partial | Popovers close on Escape (`useDismiss`, menus, palette). **Gap:** chart tooltips are hover-only. |

### Operable

| SC | Level | Status | How |
|---|---|---|---|
| 2.1.1 Keyboard | A | Supports | Every control is a native button/link/input or has a keyboard handler: clickable `DataTable` rows are focusable and open on Enter; selectable cards became buttons; tab bars use roving tabindex with Arrow/Home/End (`components/ui/tablist.ts`); the ⌘K listbox uses `aria-activedescendant` with ↑/↓/Enter. jsx-a11y `click-events-have-key-events` / `no-static-element-interactions` are errors. **Gap:** React Flow canvases (Request Flow, Pipeline Designer, run DAG) can be panned only with a pointer; their content is also listed in side panels. |
| 2.1.2 No keyboard trap | A | Supports | Dialogs trap focus intentionally and release it on Escape/close. |
| 2.1.4 Character key shortcuts | A | Supports | Single-key shortcuts (W2-C) are off while typing in a field and listed in the cheat sheet (`?`). |
| 2.2.1 Timing adjustable | A | Supports | No time limits apart from the session lifetime (sign-in again). |
| 2.2.2 Pause, stop, hide | A | Partial | Live views poll but don't animate continuously; `prefers-reduced-motion` turns animations off globally. |
| 2.3.1 Three flashes | A | Supports | No flashing content. |
| 2.4.1 Bypass blocks | A | Supports | "Skip to main content" link, first in the tab order. |
| 2.4.2 Page titled | A | Supports | `AreaNav` sets `document.title` from the breadcrumb trail, e.g. "Routes · Model Gateway · Gateway · RunLedger". |
| 2.4.3 Focus order | A | Supports | Logical DOM order; dialogs move focus in and return it to the opener; the drawer returns focus to the menu button. |
| 2.4.4 Link purpose | A | Supports | Link text describes the destination; icon links have labels. |
| 2.4.5 Multiple ways | AA | Supports | Sidebar, area tabs, breadcrumbs and the ⌘K palette/search. |
| 2.4.6 Headings and labels | AA | Supports | Every scrollable region and table has a specific name ("Alert rules (scrollable)", "Spend by end user"), from `DataTable`'s `label`, `ScrollRegion`'s `label` or a direct `aria-label`. Row and icon actions carry the record: "Delete route support-bot", "Edit tag environment=production", "Revoke API key ci-pipeline". The visible word stays first in the name (2.5.3). |
| 2.4.7 Focus visible | AA | Supports | A global `:focus-visible` outline (2 px, `--ring`) overrides components that set `outline-none`. |

### Understandable

| SC | Level | Status | How |
|---|---|---|---|
| 3.1.1 Language of page | A | Supports | `<html lang="en">`. |
| 3.1.2 Language of parts | AA | N/A | English only. |
| 3.2.1 On focus / 3.2.2 On input | A | Supports | Focus never navigates; selects that filter a view update in place. Tab bars activate on arrow keys (automatic activation, the standard tabs pattern). |
| 3.2.3 Consistent navigation / 3.2.4 Consistent identification | AA | Supports | One nav model (`lib/nav.ts`) for sidebar, tabs and breadcrumbs; shared kit components. |
| 3.3.1 Error identification | A | Supports | Every create/edit form uses `useFormErrors` (`lib/form-errors.ts`) and `<FieldError>`: client checks and API 422 field errors (`detail[].loc`) show next to the field, the field gets `aria-invalid` and an `aria-describedby` pointing at the message, and focus moves to the first bad field on submit. Forms use `noValidate` so the browser's bubbles don't compete. Toasts are only for errors that don't belong to a field (network, permission, conflict). In-place edit rows on Gateway and the sign-in/setup/reset pages show their errors as inline `role="alert"` text. |
| 3.3.2 Labels or instructions | A | Supports | Every form field has a visible label that stays while typing (W2-B3 added one to 150+ fields whose only visible label was the placeholder, and to 22 form selects); hints are linked with `aria-describedby`. Exceptions, by design: search boxes with a search icon (named "Search …"), inline editors inside table cells (the column header labels them), and filter selects outside forms, whose current value is shown. |
| 3.3.3 Error suggestion / 3.3.4 Error prevention | AA | Supports | Field messages say how to fix the value ("Enter a window between 5 and 1440 minutes", "Enter the repository as owner/repo"). Destructive actions confirm with `useConfirm` (titled, described, focus on the action, back to the opener on close) or offer Undo where the API has a real inverse (tag archive, workflow archive). No `window.confirm()` remains, and lint fails on new ones. |

### Robust

| SC | Level | Status | How |
|---|---|---|---|
| 4.1.1 Parsing | A | Supports | React output; duplicate `id`s avoided in the codemodded forms. |
| 4.1.2 Name, role, value | A | Supports | `aria-expanded`/`aria-controls` on the nav areas, workspace switcher, user menu, column chooser, export menu and drawer button; `aria-current` on the active nav link, tab and workspace; `aria-pressed` on toggle buttons; `aria-selected` on tabs and palette options. |
| 4.1.3 Status messages | AA | Supports | `AsyncCard` and the page-level async sections (Users, Organizations, approvals, capture policies, end users, related panel, flywheel, backups) are `aria-busy` while loading and use `LoadStatus` (`components/ui/load-status.tsx`): one polite message when a load finishes ("Users loaded, 4 items" or "…: no items yet"), nothing on first render or while polling. Errors use `role="alert"` (`SectionError`). DataTable row counts and the catalog count are `role="status"`; toasts (sonner) are announced. |

## Shared building blocks

- `components/ui/modal.tsx` — Radix dialog with a title, close button, `data-autofocus` support.
- `components/ui/modal-frame.tsx` — makes an existing hand-built overlay a modal dialog.
- `components/ui/tablist.ts` — `tabProps` / `tabPanelProps` for keyboard tabs.
- `components/ui/use-dismiss.ts` — outside-click + Escape for popovers.
- `components/ui/secret-input.tsx` — masked secrets with Replace, and `MaskedConfigSecrets`.
- `components/layout/nav-drawer.ts` — drawer state shared by TopBar and Sidebar.
- `lib/focus.ts` — `focusOnMount` / `focusMarkedOnOpen` instead of `autoFocus`.
- `lib/form-errors.ts` + `components/ui/field-error.tsx` — `useFormErrors` and `<FieldError>`: inline field errors, `aria-invalid`/`aria-describedby`, focus on the first bad field, API 422 mapping.
- `components/ui/load-status.tsx` — `LoadStatus`: a polite "loaded" / "no items" announcement for async sections.
- `components/ui/confirm-dialog.tsx` — `useConfirm`, which also returns focus to the control that opened it.
- `app/globals.css` — theme tokens, the global focus outline, reduced motion, contrast remaps.

## Adding a page

1. Use the kit (`PageHeader`, `DataTable`, `Modal`, `SecretInput`) rather than hand-built markup.
2. Give every field a visible label, and every icon or row button a name with the record in it;
   hide decorative icons. Wire form errors with `useFormErrors` + `<FieldError>`, never a toast alone.
3. Add the page to `lib/nav.ts`; the axe suite then checks it in both themes and on a phone.
4. Use tokens or `lib/tokens.ts`, never raw hex.
