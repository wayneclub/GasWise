/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

/** Inline the built main CSS and preload the primary Latin variable font to eliminate render-blocking CSS and font discovery latency. */
function optimizeHtmlShell(): Plugin {
  return {
    name: 'optimize-html-shell',
    apply: 'build',
    enforce: 'post',
    transformIndexHtml(html, ctx) {
      const bundle = ctx.bundle
      if (!bundle) return html

      let out = html
      const fontAsset = Object.values(bundle).find(
        (item) => item.type === 'asset' && /geist-latin-wght-normal-.*\.woff2$/.test(item.fileName),
      )
      if (fontAsset) {
        const preload = `<link rel="preload" as="font" type="font/woff2" href="/${fontAsset.fileName}" crossorigin />`
        out = out.replace('</head>', `  ${preload}\n  </head>`)
      }

      const cssLinkPattern = /<link\s+rel="stylesheet"[^>]*href="\/([^"]+\.css)"[^>]*>/g
      out = out.replace(cssLinkPattern, (fullMatch, fileName: string) => {
        const cssAsset = bundle[fileName]
        if (cssAsset && cssAsset.type === 'asset' && typeof cssAsset.source === 'string') {
          // Lazy chunks still preload this shared CSS asset, even when the shell inlines it.
          // Keep it in the output so their dependency requests cannot reject page loading.
          return `<style>${cssAsset.source}</style>`
        }
        return fullMatch
      })

      return out
    },
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, import.meta.dirname, '')
  const token = env.GASWISE_API_TOKEN || ''
  return {
    plugins: [react(), tailwindcss(), optimizeHtmlShell()],
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules/react') || id.includes('node_modules/react-dom')) {
              return 'vendor-react'
            }
            if (id.includes('/src/shared/ui/i18n/')) {
              for (const lang of ['es', 'ja', 'ko', 'zh-TW', 'zh-CN']) {
                if (id.includes(`/i18n/${lang}.ts`)) {
                  return `i18n-${lang}`
                }
              }
              return 'i18n'
            }
          },
        },
      },
    },
    server: {
      proxy: {
        '/api': {
          target: env.GASWISE_API_URL || 'http://127.0.0.1:8000',
          rewrite: (path) => path.replace(/^\/api/, ''),
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        },
      },
    },
    test: {
      include: ['src/**/*.test.{ts,tsx}'],
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      testTimeout: 30000,
    },
  }
})
