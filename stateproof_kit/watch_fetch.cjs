'use strict'

// Explicit test preload. Only the local Watch runner supplies replies.
const { createHmac, randomBytes } = require('node:crypto')
const { writeFileSync, renameSync } = require('node:fs')
const { readFile } = require('node:fs/promises')
const { STATUS_CODES } = require('node:http')
const { join } = require('node:path')
const { setTimeout: delay } = require('node:timers/promises')

const { STATEPROOF_MOCK_DIR: directory, STATEPROOF_MOCK_SALT: salt } = process.env
if (!directory || !salt || typeof Request !== 'function' ||
    typeof Response !== 'function' || typeof globalThis.fetch !== 'function') {
  throw new Error('StateProof needs its offline runner and Node with built-in fetch')
}

function publish(base, message) {
  writeFileSync(base + '.tmp', JSON.stringify(message), { flag: 'wx', mode: 0o600 })
  renameSync(base + '.tmp', base + '.request')
}

function digest(value) {
  return createHmac('sha256', salt).update(value).digest('hex')
}

async function describe(input, init) {
  // Reject streams before constructing a Request or consuming an unbounded body.
  const body = init?.body
  if (body?.[Symbol.asyncIterator] || body?.getReader) {
    throw new Error('Streaming request bodies are unsupported')
  }
  const request = new Request(input, init)
  const url = new URL(request.url)
  if (url.protocol !== 'https:' && url.protocol !== 'http:') {
    throw new Error('Unsupported protocol')
  }

  const hash = createHmac('sha256', salt)
  let size = 0
  if (request.body) {
    for await (const chunk of request.body) {
      size += chunk.byteLength
      if (size > 1024 * 1024) throw new Error('Body exceeds 1 MiB')
      hash.update(chunk)
    }
  }
  const key = request.headers.get('Idempotency-Key')
  const kind = request.headers.get('Content-Type') || ''
  return {
    method: request.method,
    origin: url.origin,
    path: digest(url.pathname),
    target: digest(url.pathname + url.search),
    body: hash.digest('hex'),
    kind: kind.split(';')[0].trim().toLowerCase(),
    key: key ? digest(key) : null,
  }
}

globalThis.fetch = async function fetch(input, init) {
  const base = join(directory, randomBytes(16).toString('hex'))
  let message
  try {
    message = await describe(input, init)
  } catch {
    publish(base, { blocked: true })
    throw new TypeError('StateProof blocked an unsupported request or body')
  }
  publish(base, message)

  for (;;) {
    let raw
    try {
      raw = await readFile(base + '.reply', 'utf8')
    } catch (error) {
      if (error.code !== 'ENOENT') throw error
      await delay(5)
      continue
    }
    const { status, type, body } = JSON.parse(raw)
    const empty = message.method === 'HEAD' || [204, 205, 304].includes(status)
    const bytes = Buffer.from(body, 'base64')
    const response = new Response(empty ? null : bytes, {
      status,
      statusText: STATUS_CODES[status] || '',
      headers: { 'Content-Type': type, 'Content-Length': String(bytes.length) },
    })
    const url = new URL(input instanceof Request ? input.url : input)
    url.hash = ''
    Object.defineProperty(response, 'url', { value: url.href })
    return response
  }
}
