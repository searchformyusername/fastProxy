import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fetchProxies, retryAt } from '../fastproxy.js'

test('reads the CLI report once, filters invalid rows and returns fastest per endpoint', async (t) => {
  const row = { proxy: '192.0.2.1:8080', latency_ms: 21, code: 'US', source: 'input', secret: 'hidden' }
  const request = t.mock.method(globalThis, 'fetch', async () =>
    Response.json([
      row,
      { ...row, latency_ms: 3 },
      { ...row, proxy: 'socks5h://192.0.2.2:1080' },
      null,
      { ...row, latency_ms: -1 },
      { ...row, latency_ms: '1' },
      ...['user:pass@a:88', '127.00.0.1:12', '300.0.0.1:10', '1.2.3.4:0', '1.2.3.4:65536'].map(
        (proxy) => ({ ...row, proxy }),
      ),
    ]),
  )
  const signal = new AbortController().signal
  const results = await fetchProxies('/checked.json', { signal })
  assert.deepEqual(
    results.map((r) => [r.protocol, r.latency_ms]),
    [
      ['http', 3],
      ['socks5h', 21],
    ],
  )
  assert.equal(results[0].code, 'US')
  assert(!JSON.stringify(results).includes('hidden'))
  assert.equal(request.mock.callCount(), 1)
  const [url, init] = request.mock.calls[0].arguments
  assert.equal(url, '/checked.json')
  assert.equal(init.signal, signal)
  assert.equal(init.credentials, 'omit')
  assert.equal(init.redirect, 'error')
})
test('distinguishes empty, malformed and throttled reports without retrying', async (t) => {
  const req = t.mock.method(globalThis, 'fetch', async () => Response.json([]))
  assert.deepEqual(await fetchProxies(), [])
  req.mock.mockImplementation(async () => Response.json({}))
  await assert.rejects(fetchProxies(), TypeError)
  req.mock.mockImplementation(
    async () => new Response('private', { status: 429, headers: { 'Retry-After': '15' } }),
  )
  const before = Date.now()
  await assert.rejects(
    fetchProxies(),
    (e) => e.status === 429 && e.retryAt >= before + 15000 && !e.message.includes('private'),
  )
  assert.equal(req.mock.callCount(), 3)
})
test('cancels an unread error stream without masking the HTTP failure', async (t) => {
  let cancelled = 0
  const body = new ReadableStream({
    cancel() {
      cancelled++
      throw new Error('stream disconnected')
    },
  })
  t.mock.method(globalThis, 'fetch', async () => new Response(body, { status: 403 }))
  await assert.rejects(fetchProxies(), { status: 403, retryAt: null })
  assert.equal(cancelled, 1)
})
test('distinguishes permissions from throttling and honors both reset formats', () => {
  const now = 1700000000000
  const time = (status, headers = {}) => retryAt(new Response(null, { status, headers }), now)
  assert.equal(time(403), null)
  assert.equal(time(200, { 'x-ratelimit-remaining': '0' }), null)
  assert.equal(time(429), now + 60000)
  assert.equal(time(429, { 'Retry-After': 'bad' }), now + 60000)
  assert.equal(time(429, { 'Retry-After': '-1' }), now + 60000)
  assert.equal(time(429, { 'Retry-After': new Date(now - 1000).toUTCString() }), now)
  assert.equal(time(429, { 'Retry-After': '0' }), now)
  assert.equal(time(429, { 'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '1699999999' }), now)
  assert.equal(time(429, { 'Retry-After': new Date(now + 30000).toUTCString() }), now + 30000)
  assert.equal(
    time(403, { 'x-ratelimit-remaining': '0', 'x-ratelimit-reset': '1700000040', 'Retry-After': '12' }),
    now + 40000,
  )
  assert.equal(time(403, { 'Retry-After': '23' }), now + 23000)
})
