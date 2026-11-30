# Accessibility: what was tested, and a manual checklist for the project owner

## What was actually tested (automated, in this environment)
* axe-core (WCAG 2.0/2.1/2.2 A and AA tags plus best-practice rules) on 20 pages at 1440, 1024, 768, 390 and 320 px in headless Chromium: 0 violations after Phase 8.
* Scripted keyboard tests (Playwright): skip link is first Tab stop, confirm dialog traps Tab and closes on Escape and returns focus, scrollable tables are focusable, chart arrow-key navigation, series toggles.
* No horizontal overflow and no console errors at the five widths. Target-size scan (24 px).
* Python tests for page structure (one `h1`, one `main`, heading order, labelled controls).

## What was NOT tested
No real screen reader (NVDA, JAWS, VoiceOver, TalkBack), no real mobile device, no forced-colours or Windows High Contrast run, no zoom to 400 % by a person,
no voice control, no user testing with people who use assistive technology. axe finds only some failures; passing it does not prove conformance.
Contrast over gradient/glass backgrounds is reported by axe as "needs review", not as a pass.

## Manual checklist (about 45 minutes; record pass/fail and the browser/screen-reader versions)
1. **Keyboard only** (unplug the mouse): sign in, take a quiz, submit a doubt, filter progress, download a CSV, open and cancel a delete confirmation. Focus must always be visible and never trapped except in the dialog.
2. **NVDA + Firefox/Chrome (Windows, free):** (a) headings list (NVDA+F7) matches the page outline; (b) landmarks (D key) include navigation and main; (c) the skip link is announced; (d) form errors are read when they appear (quiz form, doubt form, login); (e) the confirmation dialog title and message are read when it opens and focus returns after closing.
3. **Charts and tables:** with a screen reader, confirm each chart has a nearby data table with the same figures; arrow-key navigation on a chart reads values; privacy-withheld values are announced as withheld, not as zero.
4. **Zoom and reflow:** browser zoom 200 % and 400 % at 1280 px width: no content lost, no two-dimensional scrolling except inside tables.
5. **Text spacing:** apply a text-spacing bookmarklet (line height 1.5, letter 0.12em, word 0.16em): nothing is clipped.
6. **Reduced motion:** enable "reduce motion" in the OS: no animation other than the loading shimmer should be visible.
7. **Windows High Contrast / forced colours:** borders, focus ring and toggle state remain visible.
8. **Mobile (real phone):** TalkBack/VoiceOver swipe order, 44 px touch targets for primary actions, the menu drawer opens, closes with Back, and focus moves into it.
9. **Colour not the only cue:** statuses (New/Reviewed/Resolved, risk bands, pass/fail) have text or icons, not only colour.
10. **Contrast spot checks:** use a contrast tool on text over glass cards and gradient headers.
