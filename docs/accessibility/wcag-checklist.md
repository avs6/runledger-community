---
title: "WCAG 2.1 AA checklist"
description: "What the RunLedger dashboard does for each WCAG 2.1 A/AA success criterion, how it was checked, and the known gaps."
---

# WCAG 2.1 AA checklist (dashboard)

Scope: the Next.js dashboard in `apps/web` (sign-in, the six nav areas and every page in
`lib/nav.ts`). Not in scope: the public docs site, the Redoc API reference (third-party, vendored
under `/api-docs`), PDFs and CSVs the dashboard exports, and email notifications.

Status as of 2026-11-24 (review stream W2-B). "Verified" means checked by the automated suite
below on every nav page plus a manual keyboard pass of the shared components; it does not mean an
audit by people who use assistive technology, which has not happened yet.

## How it is checked

| Check | Where | What fails the build |
|---|---|---|
| Static lint | `npm run lint` (`plugin:jsx-a11y/recommended`, errors) and `npm run lint:a11y` | Any jsx-a11y rule: missing labels, non-keyboard click handlers, `autoFocus`, invalid ARIA, unfocusable interactive roles |
| Raw colours | `npm run lint` (`no-restricted-syntax`) | Any raw hex in TSX outside `lib/tokens.ts` / `tailwind.config.ts` |
| axe-core | `e2e/a11y.spec.ts` (`@axe-core/playwright`, tags `wcag2a wcag2aa wcag21a wcag21aa`) | A serious or critical violation on any nav page in light mode, dark mode, or at a 375 px phone viewport; any horizontal page scroll at 375 px; the mobile drawer not opening/closing |
| Smoke | `e2e/smoke.spec.ts` | Errors on any nav page (unchanged; runs alongside) |

`npm run e2e` runs all three specs; CI's "E2E smoke + axe accessibility" job runs them against a
fresh stack.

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
| 1.3.5 Identify input purpose | AA | Partial | `autocomplete` on sign-in, password and account fields; other forms collect operator config, not personal data. |
| 1.4.1 Use of colour | A | Partial | Status badges carry text; chart series use the categorical `CHART_SERIES` palette (distinct hues) instead of single-hue ramps. **Gap:** some sparkline/heat cells encode state by colour only. |
| 1.4.2 Audio control | A | N/A | |
| 1.4.3 Contrast (minimum) | AA | Supports | Semantic tokens (`--status-*`, `--severity-*`, `--scope-*`, `--runtime-*`, `--muted-foreground`, `--primary`, `--primary-text`, `--input-placeholder`) were re-tuned to ≥ 4.5:1 as text on white, the page background and the tertiary surface (light) and on card/secondary/tertiary surfaces (dark). A generated block in `app/globals.css` lifts Tailwind shades that fall below 4.5:1 (for example `text-emerald-600` → emerald-700 in light mode, `text-blue-600` → blue-400 in dark mode, white text on `bg-cyan-600` → cyan-700). axe colour-contrast passes on every nav page in both modes. |
| 1.4.4 Resize text | AA | Not verified | Tailwind rem sizes and the 375 px reflow pass suggest 200 % zoom works; not tested page by page. |
| 1.4.5 Images of text | AA | Supports | None, apart from the logo. |
| 1.4.10 Reflow | AA | Supports | At 375 px (≈ 320 CSS px at 117 %): the sidebar becomes a drawer, `DataTable` renders stacked cards, wide custom tables and code blocks scroll inside a focusable region, header action rows and segmented tab bars wrap or scroll. The axe suite fails on any horizontal page scroll. **Gap:** dense charts are readable but cramped. |
| 1.4.11 Non-text contrast | AA | Partial | Focus outline uses `--ring` (≥ 3:1 on both themes); form borders meet 3:1 against white. **Gap:** some light card borders (`slate-200`) are decorative and below 3:1, which is allowed only because they don't identify controls; chart gridlines are decorative. |
| 1.4.12 Text spacing | AA | Not verified | No fixed-height text containers are known; not tested with a text-spacing bookmarklet. |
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
| 2.4.6 Headings and labels | AA | Partial | **Gap:** about 50 scrollable table regions are named generically "Table (scrollable)"; some icon buttons are labelled "Edit"/"Delete" without the record name. |
| 2.4.7 Focus visible | AA | Supports | A global `:focus-visible` outline (2 px, `--ring`) overrides components that set `outline-none`. |

### Understandable

| SC | Level | Status | How |
|---|---|---|---|
| 3.1.1 Language of page | A | Supports | `<html lang="en">`. |
| 3.1.2 Language of parts | AA | N/A | English only. |
| 3.2.1 On focus / 3.2.2 On input | A | Supports | Focus never navigates; selects that filter a view update in place. Tab bars activate on arrow keys (automatic activation, the standard tabs pattern). |
| 3.2.3 Consistent navigation / 3.2.4 Consistent identification | AA | Supports | One nav model (`lib/nav.ts`) for sidebar, tabs and breadcrumbs; shared kit components. |
| 3.3.1 Error identification | A | Partial | Form errors render as text (`role="alert"` on the shared ones) and toasts. **Gap:** many older forms show errors only in a toast, not next to the field. |
| 3.3.2 Labels or instructions | A | Supports | Every field has a label or `aria-label` (codemod plus lint). **Gap:** where the visible label is still only a placeholder, the placeholder disappears while typing. |
| 3.3.3 Error suggestion / 3.3.4 Error prevention | AA | Partial | Destructive actions confirm (`useConfirm`) or offer Undo. **Gap:** 19 older call sites still use the browser `confirm()` (accessible, but unstyled). |

### Robust

| SC | Level | Status | How |
|---|---|---|---|
| 4.1.1 Parsing | A | Supports | React output; duplicate `id`s avoided in the codemodded forms. |
| 4.1.2 Name, role, value | A | Supports | `aria-expanded`/`aria-controls` on the nav areas, workspace switcher, user menu, column chooser, export menu and drawer button; `aria-current` on the active nav link, tab and workspace; `aria-pressed` on toggle buttons; `aria-selected` on tabs and palette options. |
| 4.1.3 Status messages | AA | Partial | Row counts, loading text and empty-search results use `role="status"`; toasts (sonner) are announced. **Gap:** not every async card announces its loaded state. |

## Shared building blocks

- `components/ui/modal.tsx` — Radix dialog with a title, close button, `data-autofocus` support.
- `components/ui/modal-frame.tsx` — makes an existing hand-built overlay a modal dialog.
- `components/ui/tablist.ts` — `tabProps` / `tabPanelProps` for keyboard tabs.
- `components/ui/use-dismiss.ts` — outside-click + Escape for popovers.
- `components/ui/secret-input.tsx` — masked secrets with Replace, and `MaskedConfigSecrets`.
- `components/layout/nav-drawer.ts` — drawer state shared by TopBar and Sidebar.
- `lib/focus.ts` — `focusOnMount` / `focusMarkedOnOpen` instead of `autoFocus`.
- `app/globals.css` — theme tokens, the global focus outline, reduced motion, contrast remaps.

## Adding a page

1. Use the kit (`PageHeader`, `DataTable`, `Modal`, `SecretInput`) rather than hand-built markup.
2. Label every field and icon button; hide decorative icons.
3. Add the page to `lib/nav.ts`; the axe suite then checks it in both themes and on a phone.
4. Use tokens or `lib/tokens.ts`, never raw hex.
