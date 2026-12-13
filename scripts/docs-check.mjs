#!/usr/bin/env node
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, extname, posix, relative, resolve, sep } from 'node:path'

const ROOT = resolve(import.meta.dirname, '..')
const DOCS_DIR = resolve(ROOT, 'docs')
const WARN_ONLY = process.argv.includes('--warn-only')

const STRUCTURED_FOLDERS = ['specs', 'architecture', 'design', 'guides', 'proposals', 'adr']
const CURRENT_STATE_FOLDERS = new Set(['specs', 'architecture', 'design', 'guides'])
const LINE_BUDGETS = {
  specs: 250,
  architecture: 250,
  design: 220,
  guides: 320,
  proposals: 600,
}

const SKIP_PATH_MARKERS = /\b(removed|legacy|for example|e\.g\.|planned|placeholder|template)\b/i
const CODE_PATH_PREFIXES = /^(backend|frontend|scripts|infra|contracts|docs|\.claude|\.agents|\.gemini|\.github)\//
const FILE_EXT_RE = /\.(py|ts|tsx|mjs|js|json|yml|yaml|md|css|sh|toml|sql|txt|html)$/
const CHECKLIST_RE = /^\s*[-*]\s+\[[xX]\]\s+/
const HANDOVER_HEADING_RE = /^#{1,6}\s+.*\bhandover\b/i
const DATED_HEADING_RE = /^#{1,6}\s+\d{4}-\d{2}-\d{2}\b/
const TEST_COUNT_RE = /\b\d+\s+(?:tests?|specs?|assertions?)\s+(?:pass|passed|passing|fail|failed)\b/i

const errors = []
const warnings = []

function toPosix(p) {
  return p.split(sep).join('/')
}

function relRoot(absPath) {
  return toPosix(relative(ROOT, absPath))
}

function walkMarkdown(dir) {
  if (!existsSync(dir)) return []
  const out = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = resolve(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...walkMarkdown(full))
    } else if (entry.isFile() && entry.name.endsWith('.md')) {
      out.push(full)
    }
  }
  return out.sort()
}

function stripCodeBlocks(lines) {
  const result = []
  let inFence = false
  let fenceChar = ''
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const fenceMatch = line.match(/^\s*(`{3,}|~{3,})/)
    if (fenceMatch) {
      const ch = fenceMatch[1][0]
      if (!inFence) {
        inFence = true
        fenceChar = ch
      } else if (ch === fenceChar) {
        inFence = false
        fenceChar = ''
      }
      result.push({ line: '', lineNo: i + 1, inFence: true })
      continue
    }
    result.push({ line: inFence ? '' : line, lineNo: i + 1, inFence })
  }
  return result
}

function stripInlineCode(line) {
  return line.replace(/`[^`]*`/g, '')
}

function slugifyHeading(text) {
  return text
    .trim()
    .toLowerCase()
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[^\p{L}\p{N}\s-]/gu, '')
    .replace(/ /g, '-')
}

const headingCache = new Map()
function getHeadings(absPath) {
  if (headingCache.has(absPath)) return headingCache.get(absPath)
  const slugs = new Set()
  const counts = new Map()
  const content = readFileSync(absPath, 'utf8')
  const stripped = stripCodeBlocks(content.split(/\r?\n/))
  for (const { line } of stripped) {
    const m = line.match(/^#{1,6}\s+(.+?)\s*#*\s*$/)
    if (!m) continue
    const base = slugifyHeading(m[1])
    if (!base) continue
    const prev = counts.get(base) ?? 0
    counts.set(base, prev + 1)
    slugs.add(prev === 0 ? base : `${base}-${prev}`)
  }
  headingCache.set(absPath, slugs)
  return slugs
}

function extractRelativeLinks(absPath) {
  const content = readFileSync(absPath, 'utf8')
  const stripped = stripCodeBlocks(content.split(/\r?\n/))
  const links = []
  const linkRe = /!?\[[^\]]*\]\(([^)]+)\)/g
  for (const { line, lineNo } of stripped) {
    const clean = stripInlineCode(line)
    let match
    while ((match = linkRe.exec(clean)) !== null) {
      const rawTarget = match[1].trim().replace(/^<|>$/g, '').split(/\s+/)[0]
      if (!rawTarget || /^(https?:|mailto:|tel:|data:)/i.test(rawTarget)) continue
      links.push({ target: rawTarget, lineNo })
    }
  }
  return links
}

function getStructuredFolder(absPath) {
  const rel = toPosix(relative(DOCS_DIR, absPath))
  if (rel.startsWith('..')) return null
  const first = rel.split('/')[0]
  return STRUCTURED_FOLDERS.includes(first) ? first : null
}

function isAdrExempt(absPath) {
  const rel = toPosix(relative(DOCS_DIR, absPath))
  if (!rel.startsWith('adr/')) return false
  const base = posix.basename(rel)
  return base === '0000-template.md' || /^\d{4}-.*\.md$/.test(base)
}

function loadGitFiles() {
  const out = execFileSync('git', ['ls-files'], { cwd: ROOT, encoding: 'utf8' })
  const files = new Set()
  const dirs = new Set()
  for (const line of out.split(/\r?\n/)) {
    if (!line) continue
    files.add(line)
    let dir = posix.dirname(line)
    while (dir && dir !== '.') {
      dirs.add(dir)
      dir = posix.dirname(dir)
    }
  }
  return { files, dirs }
}

const { files: gitFiles, dirs: gitDirs } = loadGitFiles()
const rootEntries = [
  'AGENTS.md',
  'CLAUDE.md',
  'README.md',
  'frontend/README.md',
  'infra/README.md',
  'scripts/README.md',
]
  .map((name) => resolve(ROOT, name))
  .filter((p) => existsSync(p))
const docFiles = walkMarkdown(DOCS_DIR)
const allCheckedFiles = [...rootEntries, ...docFiles]

// 1. Links & anchors across docs/ and root entry files
for (const file of allCheckedFiles) {
  for (const { target, lineNo } of extractRelativeLinks(file)) {
    const hashIdx = target.indexOf('#')
    const pathPart = hashIdx === -1 ? target : target.slice(0, hashIdx)
    const anchor = hashIdx === -1 ? '' : target.slice(hashIdx + 1)

    const resolvedTarget = pathPart ? resolve(dirname(file), pathPart) : file
    if (!existsSync(resolvedTarget)) {
      errors.push(`${relRoot(file)}:${lineNo}: broken relative link target "${target}"`)
      continue
    }

    if (anchor) {
      const stat = statSync(resolvedTarget)
      if (stat.isFile() && extname(resolvedTarget) === '.md') {
        const headings = getHeadings(resolvedTarget)
        if (!headings.has(anchor)) {
          errors.push(`${relRoot(file)}:${lineNo}: missing anchor "#${anchor}" in ${relRoot(resolvedTarget)}`)
        }
      }
    }
  }
}

// 2. Status header, work-log guard, size budgets, and code references
for (const file of docFiles) {
  const folder = getStructuredFolder(file)
  const isDocsRootIndex = resolve(DOCS_DIR, 'README.md') === file
  if (!folder && !isDocsRootIndex) continue

  const content = readFileSync(file, 'utf8')
  const lines = content.split(/\r?\n/)

  // 2a. Status header within first 6 lines (except ADR templates/numbered ADRs)
  if (!isAdrExempt(file)) {
    const hasStatus = lines.slice(0, 6).some((l) => /^>\s*Status:\s+\S+/.test(l))
    if (!hasStatus) {
      errors.push(`${relRoot(file)}: missing "> Status: ..." header within first 6 lines`)
    }
  }

  // 2b. Size budgets
  if (folder && LINE_BUDGETS[folder] && lines.length > LINE_BUDGETS[folder]) {
    warnings.push(
      `${relRoot(file)}: ${lines.length} lines exceeds ${folder}/ budget (${LINE_BUDGETS[folder]} lines)`
    )
  }

  const stripped = stripCodeBlocks(lines)

  // 2c. No work logs in current-state docs (excluding rule/workflow docs under guides/development/)
  const isRuleDoc = relRoot(file).startsWith('docs/guides/development/')
  if (folder && CURRENT_STATE_FOLDERS.has(folder) && !isRuleDoc) {
    for (const { line, lineNo } of stripped) {
      const noCode = stripInlineCode(line)
      if (HANDOVER_HEADING_RE.test(noCode)) {
        errors.push(`${relRoot(file)}:${lineNo}: handover heading not allowed in ${folder}/`)
      }
      if (DATED_HEADING_RE.test(noCode)) {
        errors.push(`${relRoot(file)}:${lineNo}: dated heading not allowed in ${folder}/`)
      }
      if (CHECKLIST_RE.test(noCode) || noCode.includes('✅')) {
        errors.push(`${relRoot(file)}:${lineNo}: checklist/✅ marker not allowed in ${folder}/`)
      }
      if (TEST_COUNT_RE.test(noCode)) {
        errors.push(`${relRoot(file)}:${lineNo}: test-count claim not allowed in ${folder}/`)
      }
    }
  }

  // 2d. Code reference verification in specs/, architecture/, guides/
  if (folder && ['specs', 'architecture', 'guides'].includes(folder)) {
    const codeSpanRe = /`([^`\n]+)`/g
    for (const { line, lineNo } of stripped) {
      if (SKIP_PATH_MARKERS.test(line)) continue
      let match
      while ((match = codeSpanRe.exec(line)) !== null) {
        const token = match[1].trim()
        if (!token.includes('/') || /\s/.test(token)) continue
        if (token.startsWith('http://') || token.startsWith('https://') || token.startsWith('/v1')) continue
        if (/[<>*{}()]/.test(token) || token.includes('...')) continue
        if (!CODE_PATH_PREFIXES.test(token) && !FILE_EXT_RE.test(token)) continue

        const normalized = token.replace(/^\.\//, '').replace(/\/$/, '')
        if (!normalized) continue
        const diskExists = existsSync(resolve(ROOT, normalized))
        if (!CODE_PATH_PREFIXES.test(normalized) && !gitFiles.has(normalized) && !gitDirs.has(normalized) && !diskExists) {
          // Only enforce relative paths that look like repo paths, not bare module fragments like domain/pricing/
          continue
        }
        if (!gitFiles.has(normalized) && !gitDirs.has(normalized) && !diskExists) {
          errors.push(`${relRoot(file)}:${lineNo}: backticked path "${token}" not found in git ls-files`)
        }
      }
    }
  }
}

// 3. Index coverage for structured folders
for (const folder of STRUCTURED_FOLDERS) {
  const folderDir = resolve(DOCS_DIR, folder)
  if (!existsSync(folderDir)) continue
  const indexFile = resolve(folderDir, 'README.md')
  if (!existsSync(indexFile)) {
    errors.push(`docs/${folder}/README.md: missing folder index`)
    continue
  }

  const reachable = new Set([indexFile])
  const queue = [indexFile]
  while (queue.length > 0) {
    const current = queue.shift()
    for (const { target } of extractRelativeLinks(current)) {
      const pathPart = target.split('#')[0]
      if (!pathPart) continue
      const resolved = resolve(dirname(current), pathPart)
      if (resolved.startsWith(folderDir + sep) && resolved.endsWith('.md') && existsSync(resolved)) {
        if (!reachable.has(resolved)) {
          reachable.add(resolved)
          queue.push(resolved)
        }
      }
    }
  }

  for (const doc of walkMarkdown(folderDir)) {
    if (!reachable.has(doc)) {
      errors.push(`${relRoot(doc)}: not linked from docs/${folder}/README.md (directly or via child doc)`)
    }
  }
}

for (const w of warnings) {
  console.warn(`WARN: ${w}`)
}
for (const e of errors) {
  console.error(`ERROR: ${e}`)
}

console.log(
  `docs:check finished: ${allCheckedFiles.length} files checked, ${errors.length} error(s), ${warnings.length} warning(s).`
)

if (errors.length > 0 && !WARN_ONLY) {
  process.exitCode = 1
}
