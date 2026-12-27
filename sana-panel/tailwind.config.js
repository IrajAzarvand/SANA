/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,jsx}",
    "../sana-map/src/**/*.{js,jsx}",
  ],
  theme: {
    extend: {
      colors: {
         'bg-base':      'var(--color-bg-base)',
         'bg-elevated':  'var(--color-bg-elevated)',
         'bg-overlay':   'var(--color-bg-overlay)',
         'bg-hover':     'var(--color-bg-hover)',
         'border-base':   'var(--color-border-base)',
         'border-strong': 'var(--color-border-strong)',
         'text-primary':   'var(--color-text-primary)',
         'text-secondary': 'var(--color-text-secondary)',
         'text-muted':     'var(--color-text-muted)',
        'brand': {
          400: '#2DD4BF',
          500: '#14B8A6',
          600: '#0D9488',
          900: '#134E4A',
        },
        'success': '#10B981',
        'warning': '#F59E0B',
        'danger':  '#EF4444',
        'info':    '#3B82F6',
      },
      fontFamily: {
        sans: ['Vazirmatn', 'sans-serif'],
        mono: ['JetBrains Mono', 'monospace'],
      },
      borderRadius: {
        'card': '16px',
        'field': '10px',
      },
    },
  },
  plugins: [],
}
