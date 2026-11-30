---
title: "VPAT draft (WCAG 2.1)"
description: "Draft Accessibility Conformance Report for the RunLedger dashboard, based on VPAT 2.5 (WCAG edition)."
---

# Accessibility Conformance Report — DRAFT

Based on the ITI VPAT® 2.5 template, WCAG edition. **Draft for review; not a formal conformance
claim.** The evaluation was automated plus a developer keyboard pass; no assistive-technology user
testing or third-party audit has been done yet.

| | |
|---|---|
| Product | RunLedger dashboard (web UI in `apps/web`), community edition |
| Version | main branch after review Wave 2 (W2-B, W2-B2), 2026-11-29 |
| Report date | 2026-11-29 |
| Contact | The maintainers via the project's GitHub issues |
| Evaluation methods | `eslint-plugin-jsx-a11y` (recommended rules as errors) over all `app/` and `components/` TSX; `@axe-core/playwright` 4.10 with WCAG 2.0/2.1 A and AA rules on every page in the dashboard navigation, in light mode, dark mode and at a 375 × 812 viewport, plus the sign-in page; a horizontal-overflow check at 375 px; Playwright checks of chart table views, run-graph keyboard use, the Request Flow list view and live-view Pause (`e2e/charts.spec.ts`); manual keyboard checks of the sidebar drawer, menus, ⌘K palette, shortcuts sheet, dialogs, tab bars and data tables in Chromium. Test data: the development seed, plus (for the chart, graph and live-view work) a throwaway stack with 400 runs, spans, tool calls and outcomes sent through the public ingest API, so populated charts, the run graph and the Request Flow were checked with data. Gateway request logs were not populated (no gateway in that stack). |
| Not evaluated | Screen readers (NVDA, JAWS, VoiceOver), browsers other than Chromium, Windows high-contrast mode, 200 % zoom page by page, the vendored Redoc API reference at `/api-docs`, exported CSV/PDF files, notification emails. |

Conformance levels: **Supports**, **Partially Supports**, **Does Not Support**, **Not Applicable**,
**Not Evaluated** (the template's terms). The per-criterion evidence is in
[`wcag-checklist.md`](./wcag-checklist.md).

## Table 1: WCAG 2.1 Level A

| Criteria | Conformance level | Remarks |
|---|---|---|
| 1.1.1 Non-text Content | Supports | Icon buttons and decorative graphics are handled. Every chart has a text summary and a "View as table" alternative; the run graph and the Request Flow Sankey have a list view of nodes and connections. |
| 1.2.1 Audio-only and Video-only (Prerecorded) | Not Applicable | |
| 1.2.2 Captions (Prerecorded) | Not Applicable | |
| 1.2.3 Audio Description or Media Alternative (Prerecorded) | Not Applicable | |
| 1.3.1 Info and Relationships | Supports | Landmarks, headings, labelled fields and groups, table headers, tab roles. |
| 1.3.2 Meaningful Sequence | Supports | |
| 1.3.3 Sensory Characteristics | Supports | |
| 1.4.1 Use of Color | Supports | Status uses text plus colour; heatmaps print values or have a numbered legend and a table view; failed runs in activity bars are striped and labelled. |
| 1.4.2 Audio Control | Not Applicable | |
| 2.1.1 Keyboard | Supports | All controls are keyboard operable. The run graph pans with the arrow keys, zooms with + / −, and opens a focused node with Enter; the Request Flow Sankey pans and zooms from the keyboard and its nodes and flow lines are links; both have visible controls and a list view. |
| 2.1.2 No Keyboard Trap | Supports | |
| 2.1.4 Character Key Shortcuts | Supports | Single-key shortcuts are inactive in text fields and documented. |
| 2.2.1 Timing Adjustable | Supports | |
| 2.2.2 Pause, Stop, Hide | Supports | Every view that refreshes every 30 s or faster has a visible Pause/Resume; motion honours `prefers-reduced-motion` and live indicators stop when paused. |
| 2.3.1 Three Flashes or Below Threshold | Supports | |
| 2.4.1 Bypass Blocks | Supports | Skip link. |
| 2.4.2 Page Titled | Supports | Titles follow the breadcrumb trail. |
| 2.4.3 Focus Order | Supports | |
| 2.4.4 Link Purpose (In Context) | Supports | |
| 2.5.1 Pointer Gestures | Supports | No function needs a path-based or multipoint gesture. |
| 2.5.2 Pointer Cancellation | Supports | Native controls. |
| 2.5.3 Label in Name | Supports | |
| 2.5.4 Motion Actuation | Not Applicable | |
| 3.1.1 Language of Page | Supports | |
| 3.2.1 On Focus | Supports | |
| 3.2.2 On Input | Supports | |
| 3.3.1 Error Identification | Partially Supports | Some older forms report errors only in a toast. |
| 3.3.2 Labels or Instructions | Supports | |
| 4.1.1 Parsing | Supports | |
| 4.1.2 Name, Role, Value | Supports | |

## Table 2: WCAG 2.1 Level AA

| Criteria | Conformance level | Remarks |
|---|---|---|
| 1.2.4 Captions (Live) | Not Applicable | |
| 1.2.5 Audio Description (Prerecorded) | Not Applicable | |
| 1.3.4 Orientation | Supports | |
| 1.3.5 Identify Input Purpose | Partially Supports | `autocomplete` on account fields only. |
| 1.4.3 Contrast (Minimum) | Supports | Tokens and remaps tuned to ≥ 4.5:1 in both themes; axe passes on every nav page. |
| 1.4.4 Resize Text | Not Evaluated | |
| 1.4.5 Images of Text | Supports | |
| 1.4.10 Reflow | Supports | Drawer navigation, stacked tables and no horizontal page scroll at 375 px on every nav page; dense charts thin ticks and shorten labels on phones, and wide SVG diagrams scroll inside their own region. |
| 1.4.11 Non-text Contrast | Partially Supports | Focus indicator and form borders meet 3:1; some chart elements do not. |
| 1.4.12 Text Spacing | Not Evaluated | |
| 1.4.13 Content on Hover or Focus | Supports | Cartesian chart tooltips can be stepped through from the keyboard and dismissed by moving focus; every tooltip value is also in the chart's table view. |
| 2.4.5 Multiple Ways | Supports | Nav, tabs, breadcrumbs, search palette. |
| 2.4.6 Headings and Labels | Partially Supports | Some generic region/button names. |
| 2.4.7 Focus Visible | Supports | Global focus outline. |
| 3.1.2 Language of Parts | Not Applicable | |
| 3.2.3 Consistent Navigation | Supports | |
| 3.2.4 Consistent Identification | Supports | |
| 3.3.3 Error Suggestion | Partially Supports | |
| 3.3.4 Error Prevention (Legal, Financial, Data) | Supports | Destructive actions confirm or can be undone; secrets are write-only with explicit Replace. |
| 4.1.3 Status Messages | Partially Supports | Live views announce new items politely without moving focus; not every async section announces completion. |

## Table 3: WCAG 2.1 Level AAA

Not evaluated.

## Legal disclaimer

This draft describes the state of the product on the report date as found by the methods above.
It will be revised after assistive-technology testing. It is not a warranty.

## Roadmap to close the gaps

1. Done (W2-B2): chart summaries and table views, graph keyboard controls and list views, Pause on live views.
2. Screen-reader check of the chart summaries and graph list views (are they concise enough?).
3. Field-level error messages in the older forms; replace the remaining `confirm()` calls with `useConfirm`.
4. Specific names for the generic table regions and row action buttons.
5. Screen-reader passes (NVDA + Chrome, VoiceOver + Safari) and a 200 % zoom review; then update this report.
