// Independent, read-only consumer for trusted, frozen public exports.
// node read-export.mjs ABSOLUTE_DIRECTORY EXTERNAL_CURRENT_HEAD LITERAL
import * as fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import assert from 'node:assert/strict'
const hash = data => createHash('sha256').update(data).digest('hex')
const uint = n => Number.isSafeInteger(n) && n >= 0

function query(dir, head, term) {
  assert(path.isAbsolute(dir) && path.resolve(dir) === dir && term?.length && term.length <= 128)
  for (let p = dir; path.dirname(p) !== p; p = path.dirname(p)) {
    assert(fs.lstatSync(p).isDirectory())
  }
  function load(name, cap) {
    const file = path.join(dir, name)
    const stat = fs.lstatSync(file)
    assert(stat.isFile() && stat.nlink === 1 && stat.size > 0 && stat.size <= cap)
    const data = fs.readFileSync(file)
    assert(data.length === stat.size)
    return data
  }
  const raw = load('evidence.json', 4 << 20)
  const doc = JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(raw))
  assert.equal(doc.format,'cos-media-public/1')
  assert(/^[a-f0-9]{32}$/.test(doc.library) && uint(doc.epoch))
  assert.equal(head, doc.library + '.' + doc.epoch + '.' + hash(raw))
  // Require a canonical export, including field order and no duplicate fields.
  assert(Buffer.from(JSON.stringify(doc)).equals(raw))
  const denied = new Set(doc.denied)
  assert(denied.size === doc.denied.length && denied.size <= 4096)
  for (const h of denied) assert(/^[a-f0-9]{64}$/.test(h))
  const seen = new Set(['evidence.json'])
  const hits = []
  let total = 0
  assert(Object.keys(doc.items).length <= 128)
  for (const [id,item] of Object.entries(doc.items)) {
    assert(/^[a-f0-9]{32}$/.test(id) && item.assets.length >= 1 && item.assets.length <= 2)
    for (const asset of item.assets) {
      assert(/^[a-f0-9]{64}$/.test(asset.sha) && !seen.has(asset.sha) && !denied.has(asset.sha))
      assert(uint(asset.size) && asset.size <= 32 << 20)
      total += asset.size
      assert(total <= 160 << 20)
      const bytes = load(asset.sha,asset.size)
      assert(bytes.length === asset.size && hash(bytes) === asset.sha)
      seen.add(asset.sha)
    }
    assert(item.units.length <= 4096)
    for (const [unit,u] of item.units.entries()) {
      assert(uint(u.asset) && item.assets[u.asset] && u.history.length <= 64)
      assert(u.span === null || (u.span.length === 4 && u.span.every(uint) &&
        u.span[0] < u.span[1] && u.span[2] > 0 && u.span[3] > 0))
      for (const [i,rev] of u.history.entries()) {
        assert(rev.revision === i+1 && typeof rev.value === 'string' && typeof rev.teach === 'boolean')
      }
      const value = u.history.at(-1)?.value ?? u.raw
      if (value.includes(term) && hits.length < 20) {
        hits.push({id,unit,channel:u.channel,span:u.span,revision:u.history.length,value})
      }
    }
  }
  assert.deepEqual(new Set(fs.readdirSync(dir)),seen)
  return {hits,revoked:denied.size}
}

try { console.log(JSON.stringify(query(...process.argv.slice(2)))) }
catch { console.error('Export unavailable or changed'); process.exitCode=2 }
