# LoRA Manager design system

Small on purpose. Every value comes from `tailwind.config.js` (hearmemanai.com's
tokens); Tailwind's defaults are removed, so an off-system class produces no CSS.
`node check-spacing.mjs` (run by CI) fails on spacing values off the scale.

## Spacing: one rule per relationship

| Relationship | Class | px |
|---|---|---|
| Text stack (title + subtitle, label + hint) | `gap-1` | 4 |
| Label to its control; inline items (chips, icon + text, buttons in a row) | `gap-2` | 8 |
| Groups inside a card or dialog section; cards in a list or grid | `gap-3` | 12 |
| Card padding; dialog header and footer padding | `p-4` | 16 |
| Sections of a page or dialog body; dialog body padding | `gap-6` / `p-6` | 24 |

Space is set by the parent (`gap`), never by margins on children. Cards have no
footers or separators inside them; secondary actions live in the card's ⋮ menu.

## Components (`lora_manager_static/app.js`, `UI` section)

| Component | Use | Notes |
|---|---|---|
| `button(variant)` | `primary` (one per view), `ghost`, `danger` | Pill, 40 px high |
| `iconButton` | ⋮ menus, dialog close | 40 × 40 hit area, `aria-label` required |
| `chip` | Base model, size, status | Read-only |
| `card` | Every boxed surface | `bg-surface`, border, 14 px radius, `p-4` |
| `menu` | Card actions | Opens below its button; destructive item last, in red, after a divider |
| `select` | Version picker, base-model filter | Custom listbox: label + detail per option, badges, check on the selected one; keyboard: arrows, Enter, Esc |
| `dialog` | "See more", delete confirmation | Native `<dialog>`: centred, Esc and backdrop close, focus returns to the opener |

Sizes come only from the config: `min-h-control`/`min-w-control` (40), `min-w-menu`
(200), `max-w-dialog` (880), `max-w-confirm` (440), `max-h-popover` (320),
`shadow-pop` for anything floating.

## Colour roles

`primary` = main buttons (near-white on dark). `brand` (lavender) = links, the
active tab, selection, progress, trigger words. `destructive` = delete and errors
only. `muted-foreground` = secondary text. Nothing else.

## States every view handles

Loading, empty, error (with a way to retry), long text (truncate with a `title`),
375 px phone width, disabled.
