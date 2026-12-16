/** Dependency policy for the independently buildable browser app. Includes type-only edges. */
import { readFileSync, readdirSync } from 'node:fs'
import { resolve, dirname, relative, sep } from 'node:path'
import ts from 'typescript'

const root = import.meta.dirname
const source = resolve(root, 'src')
function files(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap(item => item.isDirectory() ? files(resolve(dir, item.name)) :
    /\.(ts|tsx)$/.test(item.name) && !item.name.includes('.test.') ? [resolve(dir, item.name)] : [])
}
const graph = new Map()
const violations = []
const layers = ['app', 'pages', 'widgets', 'features', 'entities', 'shared']
function slice(file) {
  const parts = relative(source, file).split(sep)
  return parts.length === 1 ? 'app' : parts.slice(0, 2).join('/')
}
function checkBoundary(file, target) {
  const from = slice(file), to = slice(target)
  if (from === to || from.startsWith('test/') || (from === 'shared/api' && to === 'api/schema.d.ts')) return
  const rank = name => layers.indexOf(name.split('/')[0])
  const edge = `${relative(root, file)} -> ${relative(root, target)}`
  if (rank(from) < 0 || rank(from) >= rank(to)) violations.push(`Invalid layer dependency: ${edge}`)
  if (target !== resolve(source, to, 'index.ts')) violations.push(`Private slice import: ${edge}`)
}
for (const file of files(source)) {
  const edges = new Set()
  const ast = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true)
  function add(specifier) {
    if (!specifier.startsWith('.')) return
    const requested = resolve(dirname(file), specifier)
    if (!requested.startsWith(root + sep)) violations.push(`${relative(root, file)} imports outside the frontend: ${specifier}`)
    const target = ts.resolveModuleName(specifier, file, { moduleResolution: ts.ModuleResolutionKind.Bundler, allowArbitraryExtensions: true }, ts.sys).resolvedModule?.resolvedFileName
    if (target && target.startsWith(source + sep)) {
      checkBoundary(file, target)
      edges.add(target)
    }
  }
  function visit(node) {
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) add(node.moduleSpecifier.text)
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword && node.arguments[0] && ts.isStringLiteral(node.arguments[0])) add(node.arguments[0].text)
    if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument) && ts.isStringLiteral(node.argument.literal)) add(node.argument.literal.text)
    ts.forEachChild(node, visit)
  }
  visit(ast)
  graph.set(file, edges)
}
const done = new Set(), active = new Set(), path = []
function walk(file) {
  if (active.has(file)) { violations.push(`Circular import: ${[...path.slice(path.indexOf(file)), file].map(item => relative(root, item)).join(' -> ')}`); return }
  if (done.has(file)) return
  active.add(file); path.push(file)
  for (const target of graph.get(file) ?? []) walk(target)
  path.pop(); active.delete(file); done.add(file)
}
for (const file of graph.keys()) walk(file)
for (const config of ['server.mjs', 'vite.config.ts']) {
  if (/\.\.\/backend(?:\/|['"])/.test(readFileSync(resolve(root, config), 'utf8'))) violations.push(`${config} reads the backend source/configuration tree`)
}
if (violations.length) { console.error(violations.join('\n')); process.exitCode = 1 }
else console.log(`Architecture passed: ${graph.size} modules, layer boundaries and public exports verified, no import cycles (including types), no backend source/config dependency.`)
