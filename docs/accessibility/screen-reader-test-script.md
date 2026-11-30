---
title: "Screen-reader test script"
description: "Manual checks of the RunLedger dashboard with NVDA + Chrome and VoiceOver + Safari: steps and what you should hear for the main flows."
---

# Screen-reader test script (manual)

Status: **manual check pending (owner)**. The automated suite (`e2e/a11y.spec.ts`,
`e2e/a11y-extended.spec.ts`) checks names, roles, landmarks and focus, but it cannot tell how a
screen reader actually speaks the pages. Run this script before a release that changes the shell,
the shared kit (`components/ui`) or a main flow, and record the result in the table at the end.

Time: about 30 minutes per screen reader.

## Setup

- **Data**: use a stack with data, not the empty seed. On a throwaway local stack run the traffic
  fixture once (see `apps/web/e2e/fixtures/seed-traffic.ts`), so tables have rows and row actions.
- **Account**: the development platform admin, or any workspace admin.
- **NVDA + Chrome (Windows)**: NVDA 2024.x or later, Chrome stable, default NVDA settings (browse
  mode on page load). Insert is the NVDA key.
- **VoiceOver + Safari (macOS)**: macOS 14 or later, Safari, VoiceOver on (Cmd+F5). VO is
  Control+Option. Turn on Safari > Settings > Advanced > "Press Tab to highlight each item".

Shortcuts used below:

| Action | NVDA + Chrome | VoiceOver + Safari |
|---|---|---|
| Next / previous heading | H / Shift+H | VO+Cmd+H |
| Landmarks list | NVDA+F7, then Landmarks | VO+U, then Landmarks (rotor) |
| Next form field | F | VO+Cmd+J |
| Next table | T | VO+Cmd+T |
| Read current line / item | NVDA+Up | VO+L / VO+F3 |
| Switch to focus mode (type in a field) | NVDA+Space (or Enter on a field) | (not needed) |

## 1. Sign in

1. Open `/login`.
2. Press H until you reach the **Sign in** heading.
3. Press F (VO+Cmd+J) to move through the form.
4. Submit with a wrong password.

Expect:
- The page title is spoken ("Sign in · RunLedger" or similar).
- Fields are announced as "Email, edit text" and "Password, edit protected" (VO: "secure text field").
- After the wrong password, "Invalid email or password." is read out without moving focus (it is a
  `role="alert"`).
- Autofill offers your saved account for the email field.

## 2. Shell and navigation

1. Sign in and land on `/workflows`.
2. Press Tab once from the top of the page.
3. Open the landmarks list.
4. Tab into the sidebar; expand **Gateway** with Enter.

Expect:
- The first Tab stop is "Skip to main content, link"; Enter moves to the main region.
- Landmarks: banner, navigation "Main", navigation "Breadcrumb", main. No unnamed regions.
- Area buttons say "Gateway, button, collapsed", then "expanded" after Enter; the current page link
  says "current page".
- Below 1024 px wide, "Open navigation, button" opens the drawer; Escape closes it and focus goes
  back to that button.
- The page title follows the breadcrumb, e.g. "Routes · Model Gateway · Gateway · RunLedger".

## 3. A data table (Agents or API keys)

1. Open `/agents`.
2. Press T to reach the table; move with table navigation (NVDA: Ctrl+Alt+arrows; VO: VO+arrows).
3. Tab to a row action.
4. Type in "Search Agents".

Expect:
- The scroll region is announced as "Agents (scrollable), region" and the table as "Agents, table"
  with its row and column counts.
- Column headers are read when moving across cells.
- Row actions include the record: "Edit triage-bot, button", "Retire triage-bot, button" (never just
  "Edit").
- After typing in search, the row count status ("2 rows") is read politely, without stealing focus.
- On a phone-sized window the table becomes a list of cards with the same names.

## 4. A form with errors (Alert rules)

1. Open `/alert-rules`.
2. Without filling anything in, activate **Add Rule**.
3. Listen, then press Tab once.
4. Fill both fields and submit again.

Expect:
- Focus moves to "Rule name". You hear the name, "invalid entry" (VO: "invalid data"), and the
  message "Enter a rule name" as its description.
- The label stays "Rule name"; the error is not read as part of the label.
- Tabbing to "Threshold" reads "Enter a threshold number".
- Every field has a visible label that stays while you type (not a placeholder).
- After a valid submit the errors are gone and a success toast is read.

Repeat steps 2–3 on one more form, for example **Gateway > Routes > New route** (alias and model)
or **Workflows > New workflow** (name, feature tag). Server-side validation errors (for example a
duplicate prompt name on **Prompts**) should land on the field in the same way.

## 5. Confirm dialog and Undo

1. On `/alert-rules`, activate "Delete alert rule …" on a row.
2. Listen, press Tab twice, then Escape.
3. On `/tags`, archive a tag.

Expect:
- "Delete this alert rule?, dialog" with its description "It stops firing at once. This cannot be
  undone." Focus is on **Delete**.
- Tab stays inside the dialog (Cancel, Delete). Escape closes it and focus returns to the row's
  Delete button.
- Archiving a tag does not ask first: a toast says "Tag environment=production archived" with an
  **Undo** button, reachable with the toast shortcut (sonner: Alt+T) or by Tab.

## 6. Loading, empty and error states

1. Open **Admin > Users** and **Admin > Organizations** (platform admin) and reload.
2. Open a page with a card that loads on its own (for example the **Workflows** overview cards or
  **FinOps > Budgets**).
3. Stop the API briefly (throwaway stack only) and reload a page.

Expect:
- While loading, nothing is spoken repeatedly; when the list arrives you hear one polite message,
  for example "Users loaded, 4 items" or "…: no items yet".
- A failed section reads its error once (it is an alert) and offers **Retry**.

## Results

| Date | Tester | Screen reader + browser | Build / commit | Flows passed | Issues filed |
|---|---|---|---|---|---|
| — | — | NVDA + Chrome | — | manual check pending (owner) | — |
| — | — | VoiceOver + Safari | — | manual check pending (owner) | — |
