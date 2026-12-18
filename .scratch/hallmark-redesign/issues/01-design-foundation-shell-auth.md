# 01: Apply the Andalusian design foundation, app shell, and auth surfaces

**What to build:** Bring the approved Andalusian redesign into the real application's shared design system, site shell, and authentication pages. Users see the softened zellige background in both themes, a transparent vector logo with the bilingual «مجلس MAJLIS» wordmark, a stable theme toggle and organised responsive header, restored ornamental framing, and focused auth pages whose forms match the approved previews. Login, reset, verification, and invite pages drop the explanatory aside and present a single form card; only sign-up keeps a short, muted platform note below the card. Password visibility controls sit opposite the LTR password input and work correctly. Rolling this slice out must preserve existing auth behaviour, validation, and theme persistence, with no horizontal overflow at desktop, tablet, or mobile widths.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Shared design tokens and global styles match the approved preview: restrained zellige background (lighter than earlier iterations in both light and dark themes), softened gold ornament and corner frames, and consistent card, control, and spacing rules.
- [ ] The actual Majlis logo renders as a transparent vector SVG everywhere it appears, paired with the Arabic wordmark and small Latin `MAJLIS` line in the header, footer, and auth surfaces.
- [ ] The theme toggle has a stable width in both themes, is placed in the header utility slot, and toggling it does not shift layout.
- [ ] Small-screen headers collapse into an orderly layout with the brand and theme toggle above navigation; navigation wraps cleanly without clipping or horizontal overflow at 375px, 768px, and 1440px.
- [ ] Login, reset-password, email-verification, and teacher-invite pages use a single-column form card with no marketing aside; the sign-up page alone keeps a small muted description below the card, separated from it.
- [ ] Password show/hide controls render on the opposite side of the LTR password field, toggle visibility, and keep accessible state.
- [ ] Existing auth flows, messages, validation, and Arabic-first copy continue to work; tests cover the revised auth rendering and password toggle behaviour.
- [ ] Automated and manual checks confirm no console errors, missing assets, clipping, or overflow across the affected pages.

