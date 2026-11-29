# Design System Specification (`DESIGN.md`)

> **Active Style Archetype:** `#13` — **Obsidian Dark Bento Grid** (`obsidian-dark-bento-grid`)
> **Volume 2:** Modern SaaS, Product Marketing & Brand Surfaces

## 1. Visual Direction & Surface Mode
- **Surface Mode:** `Persuade`
- **Target Platforms:** `web`, `desktop`
- **Best Suited For:** Developer Tools, AI SaaS, Infrastructure
- **Layout Grammar:** Asymmetric multi-span bento grid with 1px inner hairlines, crisp tabular metrics, and high-contrast focal code/telemetry tile.

### Explicit Anti-Patterns
- Avoid: Muddy purple-cyan clichés
- Avoid: Nested cards inside cards
- Avoid: Low-contrast gray-on-black text
- Never use `outline: none` without a visible `:focus-visible` indicator, raw hardcoded hex values in components, or non-compositor layout animations.

## 2. Semantic Color System & Verified Contrast
Consume via `tokens.dtcg.json` or `theme.css` custom properties:

| Semantic Role | CSS Custom Property | Hex | Notes / Verified WCAG Ratio |
| :--- | :--- | :--- | :--- |
| **Canvas Background** | `--bg-canvas` / `--background` | `#09090B` | Primary viewport backdrop |
| **Elevated Surface** | `--bg-surface` / `--surface` | `#121318` | Cards, sheets, panels, panes |
| **Primary Text** | `--text-primary` / `--foreground` | `#F4F4F5` | `16.88:1` on surface · `18.10:1` on canvas |
| **Muted / Secondary Text** | `--text-muted` / `--muted-foreground` | `#A1A1AA` | Metadata, captions, secondary labels |
| **Primary Action** | `--accent-primary` / `--primary` | `#10B981` | Primary CTA fill & active state |
| **Primary Foreground** | `--accent-primary-fg` / `--primary-foreground` | `#041E16` | `6.88:1` against `--accent-primary` |
| **Secondary Accent** | `--accent-secondary` / `--accent` | `#38BDF8` | Highlights, data series, badges |
| **Border / Hairline** | `--border-default` / `--border` | `#27272A` | Structural dividers & control outlines |

## 3. Typography & Hierarchy
- **Display Typeface:** `Space Grotesk / Geist (700, -0.025em)` (`var(--font-display)`)
- **Body Typeface:** `Inter / Geist Sans (400, 1.5)` (`var(--font-body)`)
- **Monospace / Data Typeface:** `JetBrains Mono` (`var(--font-mono)`)
- **Modular Scale Ratio:** `1.250 (Major Third)`
- **Reading & Data Discipline:** Maintain `< 75ch` line measure on body prose and enforce `font-variant-numeric: tabular-nums` on KPI metrics, tables, timestamps, and counters.

## 4. Geometry, Spacing & Elevation
- **Outer Container Radius:** `16px` (`var(--radius-outer)`)
- **Inner Control Radius:** `10px` (`var(--radius-inner)`) — keep nested corners concentric (`innerRadius = outerRadius - padding`).
- **Structural Border Width:** `1px` (`var(--border-width)`)
- **Elevation / Shadow:** `0 1px 0 rgba(255,255,255,0.06) inset` (`var(--shadow-surface)`)
- **Spatial Rhythm:** `4px` base unit (`4, 8, 12, 16, 24, 32, 48, 64px`) with consistent container gutters across sections.

## 5. Motion Signature & Recommended Ecosystem
- **Motion Signature:** 160ms compositor transform hover lift with subtle border beam.
- **Compositor Discipline:** Animate `transform` and `opacity` explicitly; honor `@media (prefers-reduced-motion: reduce)` across all transitions.

### Recommended Open-Source Stack
- [magicuidesign/magicui](https://github.com/magicuidesign/magicui)
- [DavidHDev/react-bits](https://github.com/DavidHDev/react-bits)
- [shadcn-ui/ui](https://github.com/shadcn-ui/ui)
