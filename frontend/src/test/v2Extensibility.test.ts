import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

describe('V2-10 frontend extensibility proof', () => {
  it('allows a new page or widget slice to compose select-vehicle, select-location, and station entity barrels', () => {
    const sample = `
      import { GarageVehicleSwitcher } from '../../features/select-vehicle/index.ts'
      import { LocationSearch } from '../../features/select-location/index.ts'
      import { TopTierBadge, type StationRow } from '../../entities/station/index.ts'
      export { GarageVehicleSwitcher, LocationSearch, TopTierBadge }
      export type { StationRow }
    `
    const root = resolve(import.meta.dirname, '..')
    const virtualFile = resolve(root, 'widgets/extensibility-proof/SampleWidget.tsx')
    const ast = ts.createSourceFile(virtualFile, sample, ts.ScriptTarget.Latest, true)
    const specifiers: string[] = []
    ts.forEachChild(ast, (node) => {
      if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
        specifiers.push(node.moduleSpecifier.text)
      }
    })
    expect(specifiers).toEqual([
      '../../features/select-vehicle/index.ts',
      '../../features/select-location/index.ts',
      '../../entities/station/index.ts',
    ])
    for (const spec of specifiers) {
      const target = resolve(root, 'widgets/extensibility-proof', spec)
      expect(readFileSync(target, 'utf8').length).toBeGreaterThan(0)
    }
  })
})
