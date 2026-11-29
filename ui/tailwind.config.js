// LoRA Manager theme. These are the ONLY allowed values: Tailwind's default
// palette, spacing and type scale are replaced, not extended, so off-system
// classes (bg-blue-500, p-5, text-2xl) produce no CSS.
// Values are hearmemanai.com's own (its --color-*, --radius-* and font tokens):
// near-white pill buttons, lavender brand accent, Sora, dark first.
/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['../lora_manager_static/*.html', '../lora_manager_static/*.js'],
  theme: {
    colors: {
      transparent: 'transparent',
      current: 'currentColor',
      background: 'rgb(var(--background) / <alpha-value>)',
      surface: 'rgb(var(--surface) / <alpha-value>)',
      'surface-raised': 'rgb(var(--surface-raised) / <alpha-value>)',
      border: 'rgb(var(--border) / <alpha-value>)',
      foreground: 'rgb(var(--foreground) / <alpha-value>)',
      'muted-foreground': 'rgb(var(--muted-foreground) / <alpha-value>)',
      'border-strong': 'rgb(var(--border-strong) / <alpha-value>)',
      primary: 'rgb(var(--primary) / <alpha-value>)',
      'on-primary': 'rgb(var(--on-primary) / <alpha-value>)',
      brand: 'rgb(var(--brand) / <alpha-value>)',
      ring: 'rgb(var(--ring) / <alpha-value>)',
      destructive: 'rgb(var(--destructive) / <alpha-value>)',
      'on-destructive': 'rgb(var(--on-destructive) / <alpha-value>)',
      success: 'rgb(var(--success) / <alpha-value>)',
    },
    spacing: {
      0: '0', px: '1px', 1: '4px', 2: '8px', 3: '12px', 4: '16px',
      6: '24px', 8: '32px', 12: '48px', 16: '64px',
    },
    borderRadius: { none: '0', sm: '6px', DEFAULT: '10px', lg: '14px', full: '9999px' },
    fontSize: {
      xs: ['12px', '16px'], sm: ['13px', '20px'], base: ['14px', '22px'],
      lg: ['17px', '24px'], xl: ['22px', '28px'],
    },
    fontFamily: {
      sans: ['Sora', 'system-ui', 'sans-serif'],
      mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
    },
    extend: {
      fontWeight: { title: '550', wordmark: '650' },
      letterSpacing: { wordmark: '-0.04em' },
      // Fixed component sizes (see ui/DESIGN.md). No other sizes are used.
      maxWidth: { page: '1120px', form: '680px', search: '320px', dialog: 'min(880px, calc(100vw - 32px))', confirm: 'min(440px, calc(100vw - 32px))' },
      maxHeight: { dialog: 'calc(100dvh - 32px)', popover: '320px' },
      minHeight: { control: '40px' },
      minWidth: { control: '40px', menu: '200px' },
      aspectRatio: { thumb: '4 / 5' },
      boxShadow: { pop: '0 16px 48px rgb(0 0 0 / 0.5)' },
      // One label width for every facts list, so value columns line up.
      gridTemplateColumns: { facts: '128px minmax(0, 1fr)' },
    },
  },
  plugins: [],
};
