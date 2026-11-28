/// <reference types="vitest/config" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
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
          delete bundle[fileName]
          return `<style>${cssAsset.source}</style>`
        }
        return fullMatch
      })

      return out
    },
  }
}

// The GasWise service token must never reach the browser bundle. The dev proxy
// reads it server-side (frontend/.env.local, then backend/.env) and injects it.
function backendToken(env: Record<string, string>): string {
  if (env.GASWISE_API_TOKEN) return env.GASWISE_API_TOKEN
  try {
    const line = readFileSync(resolve(import.meta.dirname, '../backend/.env'), 'utf8')
      .split('\n')
      .find((row) => row.startsWith('GASWISE_API_TOKEN='))
    return line?.slice('GASWISE_API_TOKEN='.length).trim().replace(/^["']|["']$/g, '') ?? ''
  } catch {
    return ''
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, import.meta.dirname, '')
  const token = backendToken(env)
  return {
    plugins: [react(), tailwindcss(), optimizeHtmlShell()],
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules/react') || id.includes('node_modules/react-dom')) {
              return 'vendor-react'
            }
            if (id.includes('/src/i18n/')) {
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
