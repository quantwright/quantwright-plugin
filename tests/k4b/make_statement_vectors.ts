// SPDX-License-Identifier: MIT
// Regenerates vectors/statement/expected.json from /check's own code, over the files in vectors/statement/fixtures.
// Run from the kit, with a checkout of the app:
//   esbuild tests/k4b/make_statement_vectors.ts --bundle --platform=node --alias:@app=$QW_APP --outfile=/tmp/v.js
//   node /tmp/v.js vectors/statement
// The app has no IBKR Flex reader any more: for those files the
// trades already in expected.json stay (the kit's own read), and /check's code works out everything after them.
// steps.json beside it holds /check's own reference cases for steps and close cells, as they are.
// TradingView-shaped fixtures are left out on purpose.
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { KitError, analyse, readStatement, type Statement } from '@app/lib/statementCheck'
import { detectStatementFormat, parseBrokerStatement } from '@app/lib/check/parsers'
import { weekOf, changeOf, bandLine, weekNets, weekNetsApart, tradeNets, worstDayOf } from '@app/lib/check/debrief'

const DIR = process.argv[2]
const OLD = JSON.parse(readFileSync(join(DIR, 'expected.json'), 'utf8')).files as Record<string, { read?: { statement: Statement }; error?: string }>
const files: [string, string][] = []
for (const root of ['check-parsers/', 'attempt-review-kit/']) {
  const walk = (d: string, rel: string) => {
    for (const f of readdirSync(d).sort()) {
      const p = join(d, f)
      if (statSync(p).isDirectory()) walk(p, rel + f + '/')
      else if (!f.startsWith('ATTRIBUTION')) files.push([p, rel + f])
    }
  }
  walk(join(DIR, 'fixtures', root), root)
}
const STATED = [{}, { balance: 50000, daily: 5, max: 10, target: 8 }, { balance: 10000, daily: 1, max: 2, target: 1 }]
const RULES = { maxTradesPerDay: 2, noEntryBefore: '09:45', noEntryAfter: '15:00', maxLots: 2 }
function read(rel: string, bytes: Uint8Array, off: number | null) {
  if (rel.includes('/ibkr/')) {
    if (!OLD[rel].read) throw new KitError(OLD[rel].error as string)
    return OLD[rel].read
  }
  const format = detectStatementFormat(bytes)
  if (format && format !== 'mt4' && format !== 'mt5') return { format, ...parseBrokerStatement(bytes, { utcOffsetMinutes: off }) }
  return { format, statement: readStatement(bytes) }
}
const out: Record<string, unknown> = {}
const statements: [string, Statement][] = []
for (const [p, rel] of files) {
  const bytes = new Uint8Array(readFileSync(p))
  for (const off of rel.includes('ninjatrader') ? [null, -300, 120] : [null]) {
    const key = off === null ? rel : `${rel}@${off}`
    try {
      const r = read(rel, bytes, off)
      const s = r.statement
      for (const t of s.trades) delete (t as { mae?: number }).mae // the kit's statement doesn't carry it
      if (off === null) statements.push([rel, s])
      out[key] = { read: r, check: STATED.map((st) => analyse(s, st)), week: weekOf(s, RULES, false) }
    } catch (e) {
      if (!(e instanceof KitError)) throw e
      out[key] = { error: e.message }
    }
  }
}
const pool = statements.flatMap(([, s]) => tradeNets(s))
const pairs: Record<string, unknown> = {}
for (let i = 0; i + 1 < statements.length; i++) {
  const [a, sa] = statements[i], [b, sb] = statements[i + 1]
  const now = weekOf(sb, RULES, false), before = weekOf(sa, { ...RULES, maxLots: 3 }, false)
  const week = { week: weekNets(sb), apart: weekNetsApart(sb), trades: sb.trades.length, worstDay: worstDayOf(sb) }
  pairs[`${b}|${a}`] = {
    change: changeOf(now, before),
    drawn: bandLine({ ...week, pool, typed: { maxLoss: null, dailyLoss: null } }),
    typed: bandLine({ ...week, pool, typed: { maxLoss: 100, dailyLoss: 50 } }),
    none: bandLine({ ...week, pool: pool.slice(0, 5), typed: { maxLoss: null, dailyLoss: null } }),
  }
}
writeFileSync(join(DIR, 'expected.json'), JSON.stringify({ files: out, pool_order: statements.map(([r]) => r), pairs }, null, 1) + '\n')
console.log(Object.keys(out).length, 'cases,', pool.length, 'pool trades')
