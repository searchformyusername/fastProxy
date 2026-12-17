// fastProxy • MIT • Copyright (c) 2019 Kush Choudhary
// Browser ES module. Verification runs in Python. This client only reads reports.

/**
 * Return the earliest retry time in Unix milliseconds, or null for non-limit responses.
 * @param {Response} response
 * @param {number} [now]
 * @returns {number | null}
 */
export function retryAt(response, now = Date.now()) {
  const { status, headers } = response
  const retry = headers.get('retry-after')?.trim()
  const exhausted = headers.get('x-ratelimit-remaining') === '0'
  if (status !== 429 && !(status === 403 && (retry || exhausted))) return null

  const delays = []
  if (retry) {
    // HTTP dates have second precision and may already have elapsed in transit.
    // Require a weekday so Date.parse cannot interpret a negative delay as a date.
    let time
    if (/^\d+$/.test(retry)) time = now + Number(retry) * 1000
    else if (/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*[, ]/i.test(retry)) time = Date.parse(retry)
    if (Number.isSafeInteger(time) && time <= 8.64e15) delays.push(Math.max(now, time))
  }
  const reset = headers.get('x-ratelimit-reset')
  if (exhausted && reset && /^\d+$/.test(reset)) {
    const time = Number(reset) * 1000
    if (Number.isSafeInteger(time) && time > 0 && time <= 8.64e15) delays.push(Math.max(now, time))
  }
  return delays.length ? Math.max(...delays) : now + 60000
}

/** Read a fastProxy JSON report without sending cookies or contacting its listed proxies. */
export async function fetchProxies(url = '/proxies.json', { signal } = {}) {
  const response = await fetch(url, {
    credentials: 'omit',
    redirect: 'error',
    referrerPolicy: 'no-referrer',
    headers: { Accept: 'application/json' },
    signal,
  })
  if (!response.ok) {
    await response.body?.cancel().catch(() => {})
    throw Object.assign(new Error('Proxy report returned HTTP ' + response.status), {
      status: response.status,
      retryAt: retryAt(response),
    })
  }
  const rows = await response.json()
  if (!Array.isArray(rows)) throw new TypeError('Expected a fastProxy JSON array')
  const results = new Map()
  for (const row of rows) {
    if (typeof row?.proxy !== 'string' || !Number.isFinite(row.latency_ms) || row.latency_ms < 0)
      continue
    const endpoint = /^(socks5h:\/\/)?(\d{1,3}(?:\.\d{1,3}){3}):([1-9]\d{0,4})$/.exec(row.proxy)
    if (!endpoint || Number(endpoint[3]) > 65535) continue
    if (endpoint[2].split('.').some((v) => Number(v) > 255 || String(Number(v)) !== v)) continue
    if (results.has(row.proxy) && results.get(row.proxy).latency_ms <= row.latency_ms) continue
    results.set(row.proxy, {
      proxy: row.proxy,
      protocol: endpoint[1] ? 'socks5h' : 'http',
      latency_ms: row.latency_ms,
      code: typeof row.code === 'string' && /^[A-Z]{2}$/.test(row.code) ? row.code : '',
      source: typeof row.source === 'string' && /^[a-z0-9_-]{1,80}$/i.test(row.source) ? row.source : '',
    })
  }
  return [...results.values()].sort((a, b) => a.latency_ms - b.latency_ms)
}
