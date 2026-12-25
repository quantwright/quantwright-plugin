// SPDX-License-Identifier: MIT
// The erase row and the noise intervals, computed by the app's own code, so
// the kit (quantwright/cardrows.py) and the app agree to 1e-9 on the same returns.
//
//   node vectors/app-shared/generate.mjs <app checkout> [<vectors dir>]
//   (APP_COMMIT=<sha> names the commit when the checkout is an export with no .git)
//
// Reads vectors/app-shared/inputs.json (written by `qwk vectors generate`, Sim returns only) and writes
// vectors/erase/<id>.json (lib/core/killRows.ts eraseRow) and vectors/noise/<id>.json (lib/core/noiseTags.ts, the
// 90% intervals). Node 22.6 or later runs the app's TypeScript directly; nothing is installed or fetched.
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs'
import { register } from 'node:module'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { execFileSync } from 'node:child_process'

const app = resolve(process.argv[2] ?? '')
const out = resolve(process.argv[3] ?? join(import.meta.dirname, '..'))
if (!existsSync(join(app, 'lib/core/killRows.ts'))) {
  console.error('Not generated: give the app checkout (it holds lib/core/killRows.ts).')
  process.exit(2)
}
// The app imports without file extensions; resolve './x' to './x.ts' when that file exists.
register('data:text/javascript,' + encodeURIComponent(`
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
export async function resolve(spec, ctx, next) {
  if ((spec.startsWith('.') || spec.startsWith('/')) && !/\\.[cm]?[jt]s$/.test(spec) && ctx.parentURL) {
    const u = new URL(spec + '.ts', ctx.parentURL)
    if (existsSync(fileURLToPath(u))) return next(u.href, ctx)
  }
  return next(spec, ctx)
}`))
const { eraseRow, measureValue } = await import(pathToFileURL(join(app, 'lib/core/killRows.ts')).href)
const { noiseTags } = await import(pathToFileURL(join(app, 'lib/core/noiseTags.ts')).href)
const commit = process.env.APP_COMMIT || execFileSync('git', ['-C', app, 'rev-parse', 'HEAD']).toString().trim()

// Sorted keys and one-space indents, as the kit's own vectors are written.
function dump(v, ind = '') {
  const pad = ind + ' '
  if (Array.isArray(v)) return v.length ? '[\n' + v.map((x) => pad + dump(x, pad)).join(',\n') + '\n' + ind + ']' : '[]'
  if (v && typeof v === 'object') {
    const ks = Object.keys(v).sort()
    return ks.length ? '{\n' + ks.map((k) => pad + JSON.stringify(k) + ': ' + dump(v[k], pad)).join(',\n') + '\n' + ind + '}' : '{}'
  }
  return JSON.stringify(v)
}

const inputs = JSON.parse(readFileSync(join(out, 'app-shared/inputs.json'), 'utf8'))
const source = `the app's code at ${commit}: lib/core/killRows.ts eraseRow, lib/core/noiseTags.ts noiseTags`
for (const dir of ['erase', 'noise']) mkdirSync(join(out, dir), { recursive: true })
for (const c of inputs.cases) {
  const gen = { ...c.generator, source }
  const er = eraseRow({ tradeReturns: c.returns, measure: c.measure, bar: c.bar, deflationN: 1 })
  writeFileSync(join(out, 'erase', c.id + '.json'), dump({
    schema: 'qw-vector-1', id: 'erase-' + c.id, statistic: 'erase_row', seed: c.seed, generator: gen,
    input: { returns: c.returns, measure: c.measure, bar: c.bar }, expected: er, tolerance: 1e-9,
  }) + '\n')
  const metrics = Object.fromEntries(inputs.noise_metrics.map((m) => [m, (r) => measureValue(r, m)]))
  const tags = noiseTags({ tradeReturns: c.returns, metrics, primaryMeasure: 'sharpe', noiseShare: 0.5 })
  const expected = Object.fromEntries(tags.map((t) => [t.metric, t.interval90]))
  writeFileSync(join(out, 'noise', c.id + '.json'), dump({
    schema: 'qw-vector-1', id: 'noise-' + c.id, statistic: 'noise_intervals', seed: c.seed, generator: gen,
    input: { returns: c.returns, metrics: inputs.noise_metrics }, expected, tolerance: 1e-9,
  }) + '\n')
}
console.log(`Wrote ${inputs.cases.length * 2} vectors from ${source}.`)
