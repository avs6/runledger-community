# Shared UI kit

Use these instead of hand-rolled equivalents. Live examples: `/design-system` (development builds; production builds show it to platform admins only, see `lib/build-flags.ts`).

| Component | Use for |
|---|---|
| `DataTable` (`data-table.tsx`) | Any list. Server mode: `fetchPage={(q) => apiFetchPage(\`/things?limit=${q.limit}&offset=${q.offset}\`, apiKey)}`; the total comes from `X-Total-Count`. Client mode: `rows={items}`. Sort, search, column chooser (remembered per table) and CSV export built in; page/sort/search live in the URL (`urlPrefix` keeps two tables apart). |
| `formatCurrency`, `formatNumber`, `formatPercent`, `formatCount`, `UNITS` (`lib/format.ts`) | Every money, number, percentage and count. No `$${n.toFixed(4)}` or local `money()` helpers. Label counts with their unit: `formatCount(n, UNITS.runs)`, `UNITS.modelCalls`, `UNITS.requests` are different things; one unit per chart. |
| `PageAccessGate` / `Forbidden` (`components/rbac/PageAccessGate.tsx`) | Mounted once in the dashboard layout. A page whose nav item's `visible` rule hides it from the role shows an explicit 403 (what's missing, who to ask). Give gated nav items a gate from `lib/nav.ts` (`WS_ADMIN`, `FINANCE`, …) so `requires` is filled in. |
| Data fetching | `apiFetch` / `apiFetchPage` plus the states above. React Query is deliberately not used (decision in `docs/architecture.md`). |
| `useConfirm()` / `ConfirmDialog` (`confirm-dialog.tsx`) | Replaces `window.confirm` (a lint error): `if (await confirm({ title, description, confirmLabel, destructive: true })) …` and render `{dialog}`. Focus goes to the action and back to the opener on close. |
| `useFormErrors` (`lib/form-errors.ts`), `FieldError` (`field-error.tsx`) | Every form's errors. `const fe = useFormErrors({ alias: 'route-alias' })` (field → input id); spread `{...fe.field('alias')}` on the control and put `<FieldError form={fe} name="alias" />` after it (outside a wrapping `<label>`, so the message stays a description); `if (!fe.check({ alias: !alias && 'Enter an alias' })) return` focuses the first bad field; `fe.fail(err, 'Could not save')` puts API 422 field errors inline and toasts the rest. Add `noValidate` to the form. |
| `LoadStatus` (`load-status.tsx`) | A section that loads on its own outside `AsyncCard`: `<LoadStatus label="Users" loading={loading} empty={!rows.length} count={rows.length} />` next to an `aria-busy` container. Speaks once, politely, when a load finishes. |
| `AsyncCard`, `SectionError` (`async-card.tsx`) | A section that loads on its own: loading, error with retry, empty and ready states. Never swallow errors into an empty state. `aria-busy` while loading and a polite "loaded" status (pass `count` to include it); `SectionError` is an alert. |
| `EmptyState` (`empty-state.tsx`) | No data: say what it is and offer the next action; optional `snippet` (copyable code), `docsPath` and `secondaryAction`. |
| `EntityEmptyState kind="budgets"` (`empty-state.tsx`) | The shared empty state for a core list (copy, CTA, snippet, docs) from `lib/empty-states.ts`. Pass `onCreate` to open a dialog instead of linking, `canCreate={false}` for read-only roles, or hand it to `DataTable` as `empty`. |
| `InlineHelp` (`components/help/InlineHelp.tsx`) | A "what is this?" popover next to a heading or field: `<InlineHelp topic="budget" />` (shared `HELP_TOPICS`) or custom `title`/children/`docsPath`. Docs links go through `docsUrl()` in `lib/docs.ts`. |
| `PageHeader` (`page-header.tsx`) | Title, description, breadcrumbs and actions. |
| `TimeRangePicker`, `rangeToWindow` (`time-range-picker.tsx`) | Preset time windows and the `from`/`to` the list endpoints take. |
| `RelatedPanel` (`components/context/RelatedPanel.tsx`) | On-demand related context for an entity (`GET /context`). |
| `CopyId` (`copy-id.tsx`) | Copy-to-clipboard for any id: `<CopyId value={run.id} />` (short id + icon) or `iconOnly`. |
| `Time` (`time.tsx`) | Every timestamp: `<Time iso={row.created_at} />` follows the user's relative/absolute setting. |
| `withUndo` (`undo-toast.ts`) | Reversible actions only (archive, delete-and-recreate): run now, toast with Undo calling the real inverse API. Irreversible actions keep `useConfirm`. |
| `useSelection`, `SelectBox`, `BulkActionBar` (`bulk-actions.tsx`) | Row selection + bulk bar, only for lists with a bulk endpoint (e.g. `POST /workflows/bulk`). |
| `Modal` (`modal.tsx`) | Any new dialog (Radix): focus trap, Escape and backdrop close, focus returns to the opener, title labels it. Mark the field to focus first with `data-autofocus`. |
| `ModalFrame` (`modal-frame.tsx`) | Wraps an older hand-built `fixed inset-0` overlay so it behaves as a modal dialog (trap, Escape, restore, labelled by its heading). Prefer `Modal` for new code. |
| `SecretInput`, `MaskedConfigSecrets` (`secret-input.tsx`) | Write-only secrets: a stored secret shows masked with **Replace**; `onChange(undefined)` keeps it. `MaskedConfigSecrets` adds Replace actions under a JSON config editor whose keys come back as `••••••••`. |
| `tabProps`, `tabPanelProps` (`tablist.ts`) | Hand-built tab bars: roles, `aria-controls`, roving tabindex and Arrow/Home/End keys. |
| `useDismiss` (`use-dismiss.ts`) | Popovers and dropdowns: close on outside click or Escape (focus back to the toggle). Never an invisible full-screen click-catcher div. |
| `focusOnMount`, `focusMarkedOnOpen` (`lib/focus.ts`) | Focus a field the user just revealed, instead of `autoFocus` (jsx-a11y forbids it). |

Power-user layer (`components/command/`, mounted by TopBar): ⌘K palette (`openCommandPalette()`), shortcuts
cheat sheet (`openShortcutsHelp()`), recent items, and `usePreferenceSettings()` for density / time format.

Routes: link with `lib/routes.ts` (`routes.apiKeysKeyId(id)`, `STATIC_ROUTES`), not string literals;
`npm run check:routes` fails on hrefs that match no page. Regenerate after adding a page with
`npm run gen:routes`.

Colours: use the Tailwind tokens backed by CSS variables (`text-status-error`, `bg-severity-high`,
`text-scope-workspace`, `bg-runtime-degraded`, `bg-shell`, `border-shell-border`). They meet WCAG 2.1 AA
as text in light and dark mode. Charts take `CHART_SERIES` / `seriesColor(i)` and `CHART_UI` from
`lib/tokens.ts`; other literal colours for SVG/inline styles go through `PALETTE` there. Raw hex
anywhere else in TSX is a lint error.

Accessibility (review W2-B, W2-B3): `npm run lint` runs `plugin:jsx-a11y/recommended` as errors and
fails on `window.confirm()`. `e2e/a11y.spec.ts` runs axe-core on every nav page (light, dark, 375 px);
`e2e/a11y-extended.spec.ts` adds 200 % zoom, WCAG text spacing and accessibility-tree snapshots; set
`E2E_SEED_TRAFFIC=1` (throwaway stacks only) to run them with realistic data from
`e2e/fixtures/seed-traffic.ts`. Give every field a visible label (not just a placeholder) and wire its
errors with `useFormErrors`; give icon and row buttons a name that includes the record ("Delete route
support-bot") and `aria-hidden` on the icon; name tables and scroll regions specifically (`DataTable`
`label`, `ScrollRegion label`). Below `sm`, `DataTable` renders stacked cards and the sidebar is a drawer;
wide custom tables go in a `ScrollRegion`. Checklist: `docs/accessibility/wcag-checklist.md`; manual
screen-reader script: `docs/accessibility/screen-reader-test-script.md`.

Charts, graphs and live views (review W2-B2): wrap every chart in `ChartFrame` (`chart-frame.tsx`) with a
summary from `lib/chart-summary.ts` and the table columns, so it gets a figure name, a text alternative and a
"View as table" toggle; use `useCompactChart()` / `shortLabel()` to thin ticks and shorten labels on phones.
React Flow canvases render `<FlowKeyboardControls>` inside `<ReactFlow>` and spread `flowCanvasProps()` on it
(`flow-keyboard.tsx`: arrows pan, +/- zoom, Enter opens a node); any graph also renders a `GraphList` list
view (`graph-list.tsx`). Anything that refreshes every 30 s or faster gets a `LiveToggle` and, for feeds,
`LiveAnnouncer` + `useNewItemsMessage(ids, noun, paused, ready)` (`live.tsx`); pass `ready` = "the first load succeeded", or the whole initial list is announced as new. `e2e/charts.spec.ts` covers these.
