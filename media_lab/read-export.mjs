// Independent, read-only consumer for trusted, frozen public exports.
// node read-export.mjs ABSOLUTE_DIRECTORY EXTERNAL_CURRENT_HEAD LITERAL
// node read-export.mjs ABSOLUTE_DIRECTORY EXTERNAL_CURRENT_HEAD --origins ITEM
// node read-export.mjs ABSOLUTE_DIRECTORY EXTERNAL_CURRENT_HEAD --marker ITEM UNIT REV [--include-text]
import * as fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import assert from 'node:assert/strict'
const hash = data => createHash('sha256').update(data).digest('hex')
const uint = n => Number.isSafeInteger(n) && n >= 0
// Match portable.label, including Python's four extra whitespace controls.
const label = value => typeof value === 'string' && value.length <= 4096 &&
  !value.includes('\0') && /[^\p{White_Space}\u001c-\u001f]/u.test(value) &&
  !/[\ud800-\udfff]/u.test(value) && [...value].length <= 2048

function marker(doc, head, key, pos, rev, flag) {
  assert(flag === undefined || flag === '--include-text')
  const include = flag !== undefined
  assert(/^[0-9a-f]{32}$/.test(key) && Object.hasOwn(doc.items,key))
  assert(/^(0|[1-9][0-9]{0,3})$/.test(pos) && /^(0|[1-9][0-9]?)$/.test(rev))
  const item = doc.items[key]
  assert(['mp4','mov'].includes(item.assets[0].kind))
  const n = Number(pos), r = Number(rev), row = item.units[n]
  assert(row && row.span && row.history.length === r)
  const [a,b,num,den] = row.span.map(BigInt)
  const unit = 1000000n
  const fmt = t => String(t / unit) + '.' + String(t % unit).padStart(6,'0')
  const segment = 't=' + fmt(a*num*unit/den) + ',' + fmt((b*num*unit+den-1n)/den)
  const source = 'urn:uuid:' + [key.slice(0,8),key.slice(8,12),key.slice(12,16),key.slice(16,20),key.slice(20)].join('-')
  const identity = hash(JSON.stringify([head,key,n,r,include]))
  const result = {
    '@context':'http://www.w3.org/ns/anno.jsonld', type:'Annotation',
    id:source+'#annotation-'+identity, motivation:include?'describing':'highlighting',
    target:{type:'SpecificResource',source,selector:{
      type:'FragmentSelector',conformsTo:'http://www.w3.org/TR/media-frags/',value:segment
    }}
  }
  if (include) {
    assert(row.channel === 'subtitle' || r > 0)
    result.body = {type:'TextualBody',format:'text/plain',value:row.history.at(-1)?.value ?? row.raw}
  }
  return result
}

function query(dir, head, term, ...args) {
  const asMarker = term === '--marker' && args.length > 0
  const origins = term === '--origins' && args.length > 0
  assert(asMarker ? [3,4].includes(args.length) : origins ? args.length === 1 : !args.length)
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
  const packed = Object.hasOwn(doc,'cos')
  if (packed) {
    assert.equal(doc.cos,2)
    assert(raw.length + 19 - String(doc.epoch).length <= (4 << 20))
    assert.deepEqual(Object.keys(doc),['cos','denied','epoch','items','library'])
  } else assert.equal(doc.format,'cos-media-public/1')
  let terminalStop = false
  assert(/^[a-f0-9]{32}$/.test(doc.library) && uint(doc.epoch))
  assert.equal(head, doc.library + '.' + doc.epoch + '.' + hash(raw))
  // Require a canonical export, including field order and no duplicate fields.
  assert(Buffer.from(JSON.stringify(doc)).equals(raw))
  const denied = new Set(doc.denied)
  assert(denied.size === doc.denied.length && denied.size <= 4096)
  for (const h of denied) assert(/^[a-f0-9]{64}$/.test(h))
  const seen = new Set(['evidence.json'])
  const hits = []
  const events = new Map()
  const latest = new Map()
  let total = 0
  assert(Object.keys(doc.items).length <= 128)
  for (const [id,item] of Object.entries(doc.items)) {
    assert(/^[a-f0-9]{32}$/.test(id) && item.assets.length >= 1 && item.assets.length <= 2)
    if (Object.hasOwn(item,'origins')) {
      const history = item.origins
      assert(Array.isArray(history) && history.length > 0 && history.length <= 64)
      const previous = new Set()
      for (const [i,entry] of history.entries()) {
        assert(Array.isArray(entry) && entry.length === 2)
        const [kind,group] = entry
        if (kind === 'separated') {
          assert(group === null && i > 0 && history[i-1][1] !== null)
        } else {
          assert(kind === 'declared' || kind === 'display')
          if (kind === 'display') assert(['mp4','mov'].includes(item.assets[0].kind))
          assert(typeof group === 'string' && /^[a-f0-9]{32}$/.test(group) && !previous.has(group))
          previous.add(group)
          const context = JSON.stringify([kind,item.scope,history[i+1] ?? null])
          if (events.has(group)) assert.equal(events.get(group),context)
          events.set(group,context)
        }
      }
      latest.set(id,history.at(-1)[1])
    }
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
      assert(['text','subtitle','speech','ocr','frame','image'].includes(u.channel))
      assert(uint(u.asset) && item.assets[u.asset] && Array.isArray(u.history) && u.history.length <= 64)
      if (packed) {
        const h = u.history
        const last = h.at(-1)
        if (last && Object.hasOwn(last,'suspended')) {
          assert.deepEqual(Object.keys(last),['suspended'])
          const value = h.pop().suspended
          assert(label(value))
          assert(!['image','frame'].includes(u.channel))
          for (const teach of [true,false]) h.push({revision:h.length+1,teach,value})
          if (h.length === 65) terminalStop = true
        } else if (h.length >= 2) {
          assert(!(h.at(-2).teach && !last.teach && h.at(-2).value === last.value))
        }
      }
      assert(u.span === null || (u.span.length === 4 && u.span.every(uint) &&
        u.span[0] < u.span[1] && u.span[2] > 0 && u.span[3] > 0))
      for (const [i,rev] of u.history.entries()) {
        assert.deepEqual(Object.keys(rev),['revision','teach','value'])
        assert(!(rev.teach && ['frame','image'].includes(u.channel)))
        assert(rev.revision === i+1 && label(rev.value) && typeof rev.teach === 'boolean')
      }
      const value = u.history.at(-1)?.value ?? u.raw
      if (!asMarker && !origins && value.includes(term) && hits.length < 20) {
        hits.push({id,unit,channel:u.channel,span:u.span,revision:u.history.length,value})
      }
    }
  }
  if (packed && !terminalStop) {
    const {cos,...plain} = doc
    plain.format = 'cos-media-public/1'
    assert(Buffer.byteLength(JSON.stringify(plain)) > (4 << 20))
  }
  assert.deepEqual(new Set(fs.readdirSync(dir)),seen)
  if (origins) {
    const [id] = args
    assert(/^[a-f0-9]{32}$/.test(id) && Object.hasOwn(doc.items,id))
    const group = latest.get(id)
    const members = Object.keys(doc.items).filter(key => key === id || (group && latest.get(key) === group)).sort()
    return {receipt:head,members,revisions:(doc.items[id].origins || []).map(e => e[0]),
      linked:Boolean(group),independence_verified:false}
  }
  if (asMarker) return marker(doc,head,...args)
  return {hits,revoked:denied.size}
}

try { console.log(JSON.stringify(query(...process.argv.slice(2)))) }
catch { console.error('Export unavailable or changed'); process.exitCode=2 }
