/**
 * Streaming instrumentation tests.
 *
 * These drive the real `openai` client (devDependency) against a fake `fetch`
 * that serves Server-Sent Events, so the wrapper is exercised against the
 * genuine APIPromise / Stream objects callers get in production.
 */
import { describe, it, expect } from 'vitest'
import OpenAI from 'openai'
import { instrumentOpenAI } from '../src/openai.js'
import { Transport } from '../src/transport.js'
import type {
  RunLedgerEvent, ProviderCallEvent, RunEndEvent, SpanEndEvent,
} from '../src/types.js'

type InstrumentTarget = Parameters<typeof instrumentOpenAI>[0]

function makeTransport(): { transport: Transport; events: RunLedgerEvent[] } {
  const events: RunLedgerEvent[] = []
  const transport = new Transport({ apiKey: 'test', baseUrl: 'http://localhost', local: true })
  transport.enqueue = (event: RunLedgerEvent) => { events.push(event) }
  return { transport, events }
}

function chunk(content: string | null, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'chatcmpl-stream1',
    object: 'chat.completion.chunk',
    created: 0,
    model: 'gpt-4o-mini',
    choices: content === null ? [] : [{ index: 0, delta: { content }, finish_reason: null }],
    ...extra,
  }
}

interface FakeServerOptions {
  chunks: Array<Record<string, unknown>>
  /** Error the body after this many chunks have been sent. */
  failAfter?: number
  /** Keep the body open after the chunks (for abort tests). */
  hang?: boolean
}

/** A fetch that returns an SSE body and honours the request's AbortSignal. */
function fakeFetch(opts: FakeServerOptions): typeof fetch {
  return (async (_url: unknown, init?: { signal?: AbortSignal }) => {
    const enc = new TextEncoder()
    const body = new ReadableStream<Uint8Array>({
      async start(controller) {
        const signal = init?.signal
        signal?.addEventListener('abort', () => {
          try { controller.error(new DOMException('This operation was aborted', 'AbortError')) } catch { /* closed */ }
        })
        for (let i = 0; i < opts.chunks.length; i++) {
          if (opts.failAfter !== undefined && i === opts.failAfter) {
            controller.error(new TypeError('terminated'))
            return
          }
          controller.enqueue(enc.encode(`data: ${JSON.stringify(opts.chunks[i])}\n\n`))
          await new Promise(r => setTimeout(r, 1))
        }
        if (opts.hang) return
        controller.enqueue(enc.encode('data: [DONE]\n\n'))
        controller.close()
      },
    })
    return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } })
  }) as unknown as typeof fetch
}

function makeClient(opts: FakeServerOptions): OpenAI {
  return new OpenAI({ apiKey: 'sk-test', baseURL: 'https://api.openai.com/v1', fetch: fakeFetch(opts), maxRetries: 0 })
}

function instrument(client: OpenAI, transport: Transport): void {
  instrumentOpenAI(client as unknown as InstrumentTarget, transport)
}

const TEXT_CHUNKS = [chunk('Hel'), chunk('lo'), chunk('!', { choices: [{ index: 0, delta: { content: '!' }, finish_reason: 'stop' }] })]
const USAGE_CHUNK = chunk(null, { usage: { prompt_tokens: 12, completion_tokens: 3, total_tokens: 15 } })

const find = <T extends RunLedgerEvent>(events: RunLedgerEvent[], type: T['event_type']): T =>
  events.find(e => e.event_type === type) as T

describe('instrumentOpenAI — streaming', () => {
  it('returns an async-iterable stream with the SDK helpers intact', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: TEXT_CHUNKS })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    expect(typeof stream[Symbol.asyncIterator]).toBe('function')
    expect(stream.controller).toBeInstanceOf(AbortController)
    expect(typeof stream.tee).toBe('function')
    expect(typeof stream.toReadableStream).toBe('function')

    let text = ''
    for await (const c of stream) text += c.choices[0]?.delta?.content ?? ''
    expect(text).toBe('Hello!')

    expect(events.map(e => e.event_type)).toEqual(['run_start', 'span_start', 'span_end', 'provider_call', 'run_end'])
    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('success')
    expect(pc.provider).toBe('openai')
    expect(pc.model).toBe('gpt-4o-mini')
    expect(pc.provider_request_id).toBe('chatcmpl-stream1')
    expect(pc.latency_ms).toBeGreaterThanOrEqual(0)
    expect(pc.input_tokens).toBeUndefined()
    const se = find<SpanEndEvent>(events, 'span_end')
    expect(se.status).toBe('succeeded')
    expect(se.metadata).toEqual({ response: 'Hello!', finish_reason: 'stop' })
    expect(find<RunEndEvent>(events, 'run_end').status).toBe('succeeded')
  })

  it('does not record the call until the stream is consumed', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: TEXT_CHUNKS })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    expect(events.map(e => e.event_type)).toEqual(['run_start', 'span_start'])
    for await (const _ of stream) { /* drain */ }
    expect(events).toHaveLength(5)
  })

  it('records tokens from the final usage chunk (stream_options.include_usage)', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: [...TEXT_CHUNKS, USAGE_CHUNK] })
    instrument(client, transport)

    const stream = await client.chat.completions.create({
      model: 'gpt-4o-mini', messages: [], stream: true, stream_options: { include_usage: true },
    })
    for await (const _ of stream) { /* drain */ }

    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('success')
    expect(pc.input_tokens).toBe(12)
    expect(pc.output_tokens).toBe(3)
    const re = find<RunEndEvent>(events, 'run_end')
    expect(re.total_input_tokens).toBe(12)
    expect(re.total_output_tokens).toBe(3)
  })

  it('keeps withResponse() on the returned promise', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: [...TEXT_CHUNKS, USAGE_CHUNK] })
    instrument(client, transport)

    const { data: stream, response } = await client.chat.completions
      .create({ model: 'gpt-4o-mini', messages: [], stream: true })
      .withResponse()
    expect(response.status).toBe(200)
    for await (const _ of stream) { /* drain */ }
    expect(find<ProviderCallEvent>(events, 'provider_call').input_tokens).toBe(12)
  })

  it('works through toReadableStream()', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: [...TEXT_CHUNKS, USAGE_CHUNK] })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    const reader = stream.toReadableStream().getReader()
    while (!(await reader.read()).done) { /* drain */ }
    expect(find<ProviderCallEvent>(events, 'provider_call').output_tokens).toBe(3)
  })

  it('records an aborted stream as failed with the tokens seen so far', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: [...TEXT_CHUNKS, USAGE_CHUNK], hang: true })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    let seen = 0
    for await (const _ of stream) {
      seen++
      if (seen === 4) stream.controller.abort()
    }
    expect(seen).toBe(4)

    const types = events.map(e => e.event_type)
    expect(types).toEqual(['run_start', 'span_start', 'span_end', 'provider_call', 'run_end'])
    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('error')
    expect(pc.error_type).toBe('AbortError')
    expect(pc.input_tokens).toBe(12)
    expect(find<SpanEndEvent>(events, 'span_end').status).toBe('failed')
    expect(find<RunEndEvent>(events, 'run_end').status).toBe('failed')
  })

  it('records a stream the caller stops reading early (break) as aborted, once', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: TEXT_CHUNKS })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    for await (const _ of stream) break

    expect(events.filter(e => e.event_type === 'provider_call')).toHaveLength(1)
    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('error')
    expect(pc.error_type).toBe('AbortError')
    expect(stream.controller.signal.aborted).toBe(true)
  })

  it('records and re-throws an error raised mid-stream', async () => {
    const { transport, events } = makeTransport()
    const client = makeClient({ chunks: TEXT_CHUNKS, failAfter: 2 })
    instrument(client, transport)

    const stream = await client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true })
    const got: string[] = []
    await expect((async () => {
      for await (const c of stream) got.push(c.choices[0]?.delta?.content ?? '')
    })()).rejects.toThrow('terminated')
    expect(got).toEqual(['Hel', 'lo'])

    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('error')
    expect(pc.error_type).toBe('TypeError')
    expect(find<RunEndEvent>(events, 'run_end').status).toBe('failed')
    expect(events.filter(e => e.event_type === 'provider_call')).toHaveLength(1)
  })

  it('records a request that fails before the stream starts', async () => {
    const { transport, events } = makeTransport()
    const client = new OpenAI({
      apiKey: 'sk-test',
      maxRetries: 0,
      fetch: (async () => new Response(JSON.stringify({ error: { message: 'nope' } }), {
        status: 429, headers: { 'content-type': 'application/json' },
      })) as unknown as typeof fetch,
    })
    instrument(client, transport)

    await expect(
      client.chat.completions.create({ model: 'gpt-4o-mini', messages: [], stream: true }),
    ).rejects.toThrow()

    const pc = find<ProviderCallEvent>(events, 'provider_call')
    expect(pc.status).toBe('error')
    expect(pc.error_type).toBe('RateLimitError')
    expect(find<RunEndEvent>(events, 'run_end').status).toBe('failed')
  })
})
