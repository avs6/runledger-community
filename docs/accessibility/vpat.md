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
| Version | main branch after review Wave 2 (W2-B, W2-B2, W2-B3), 2026-11-29 |
| Report date | 2026-11-29 |
| Contact | The maintainers via the project's GitHub issues |
| Evaluation methods | `eslint-plugin-jsx-a11y` (recommended rules as errors) over all `app/` and `components/` TSX; `@axe-core/playwright` 4.10 with WCAG 2.0/2.1 A and AA rules on every page in the dashboard navigation, in light mode, dark mode and at a 375 × 812 viewport, plus the sign-in page; a horizontal-overflow check at 375 px; an axe pass and overflow check on every nav page at 200 % zoom (640 × 400 CSS viewport); the WCAG 1.4.12 text-spacing overrides on eight key pages with clipping and overlap checks; Playwright accessibility-tree snapshots of sign-in, the shell and nav, a data table, a form with errors and a confirm dialog; manual keyboard checks of the sidebar drawer, menus, ⌘K palette, shortcuts sheet, dialogs, tab bars and data tables in Chromium. Test data: realistic traffic sent through the public APIs before the run (workflows, gateway calls through a mock provider, ~40 ingested runs with model and tool calls, outcomes, budgets, an alert rule, tags, an agent, a prompt). |
| Not evaluated | Screen readers (NVDA, JAWS, VoiceOver): scripted in [`screen-reader-test-script.md`](/accessibility/screen-reader-test-script), manual check pending (owner). Browsers other than Chromium, Windows high-contrast mode, the vendored Redoc API reference at `/api-docs`, exported CSV/PDF files, notification emails. |

Conformance levels: **Supports**, **Partially Supports**, **Does Not Support**, **Not Applicable**,
**Not Evaluated** (the template's terms). The per-criterion evidence is in
[`wcag-checklist.md`](/accessibility/wcag-checklist).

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
| 3.3.1 Error Identification | Supports | Field errors appear next to the field, with `aria-invalid`, an `aria-describedby` message and focus on the first invalid field; API validation errors are mapped onto fields. Toasts only carry errors that don't belong to a field. |
| 3.3.2 Labels or Instructions | Supports | Every form field has a persistent visible label; search boxes with an icon, table-cell editors (labelled by the column header) and filter selects (showing their value) are the documented exceptions. |
| 4.1.1 Parsing | Supports | |
| 4.1.2 Name, Role, Value | Supports | |

## Table 2: WCAG 2.1 Level AA

| Criteria | Conformance level | Remarks |
|---|---|---|
| 1.2.4 Captions (Live) | Not Applicable | |
| 1.2.5 Audio Description (Prerecorded) | Not Applicable | |
| 1.3.4 Orientation | Supports | |
| 1.3.5 Identify Input Purpose | Supports | `autocomplete` on every field that collects personal data (sign-in, password, setup, organization profile, user and member invites, new organizations); configuration fields use `autocomplete="off"`. |
| 1.4.3 Contrast (Minimum) | Supports | Tokens and remaps tuned to ≥ 4.5:1 in both themes; axe passes on every nav page. |
| 1.4.4 Resize Text | Supports | Every nav page passes axe with no horizontal scroll at 200 % zoom. |
| 1.4.5 Images of Text | Supports | |
| 1.4.10 Reflow | Supports | Drawer navigation, stacked tables and no horizontal page scroll at 375 px on every nav page; dense charts thin ticks and shorten labels on phones, and wide SVG diagrams scroll inside their own region. |
| 1.4.11 Non-text Contrast | Partially Supports | Focus indicator and form borders meet 3:1; some chart elements do not. |
| 1.4.12 Text Spacing | Supports | With the WCAG text-spacing values applied, no text in the shared components is clipped or overlaps (automated, eight key pages). |
| 1.4.13 Content on Hover or Focus | Supports | Cartesian chart tooltips can be stepped through from the keyboard and dismissed by moving focus; every tooltip value is also in the chart's table view. |
| 2.4.5 Multiple Ways | Supports | Nav, tabs, breadcrumbs, search palette. |
| 2.4.6 Headings and Labels | Supports | Scrollable regions and tables have specific names; row and icon actions include the record they act on. |
| 2.4.7 Focus Visible | Supports | Global focus outline. |
| 3.1.2 Language of Parts | Not Applicable | |
| 3.2.3 Consistent Navigation | Supports | |
| 3.2.4 Consistent Identification | Supports | |
| 3.3.3 Error Suggestion | Supports | Messages say how to correct the value; destructive actions use an accessible confirm dialog or Undo. |
| 3.3.4 Error Prevention (Legal, Financial, Data) | Supports | Destructive actions confirm or can be undone; secrets are write-only with explicit Replace. |
| 4.1.3 Status Messages | Supports | Async sections are `aria-busy` while loading and announce once, politely, when a load finishes; errors are alerts; row counts and toasts are status messages. Live views (W2-B2) also announce new items through a polite, visually hidden status region without moving focus. |

## Table 3: WCAG 2.1 Level AAA

Not evaluated.

## Legal disclaimer

This draft describes the state of the product on the report date as found by the methods above.
It will be revised after assistive-technology testing. It is not a warranty.

## Roadmap to close the gaps

1. Screen-reader passes (NVDA + Chrome, VoiceOver + Safari) following
   [`screen-reader-test-script.md`](/accessibility/screen-reader-test-script) (manual check pending, owner), including whether the
   generated chart summaries and graph list views are concise enough; then update this report.

Done in W2-B2 (2026-11-29): chart summaries and table views, keyboard controls and list views for graphs,
Pause/Resume and polite announcements on live views.

Done in W2-B3 (2026-11-29): field-level errors in every form, no `window.confirm()` left (lint error),
specific names for table regions and row actions, visible labels, `autocomplete` on personal data,
status messages for async sections, 200 % zoom, text-spacing and accessibility-tree checks, and a
real-data fixture for the automated run.
