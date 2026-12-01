/**
 * OpenAI Node.js SDK instrumentation.
 *
 * Wraps `openai.chat.completions.create` (both streaming and non-streaming)
 * to emit RunLedger events without changing the caller API surface. With
 * `stream: true` the caller still gets the SDK's own promise and `Stream`
 * (async iteration, `controller`, `tee()`, `toReadableStream()`,
 * `.withResponse()`); the call is recorded when the stream ends, errors or is
 * aborted.
 *
 * Usage:
 * ```ts
 * import OpenAI from 'openai'
 * import { RunLedger } from '@runledger/sdk'
 *
 * const rl = new RunLedger({ apiKey: 'rl_live_...' })
 * const openai = new OpenAI()
 * rl.instrument(openai)
 *
 * // All subsequent calls are tracked automatically.
 * const resp = await openai.chat.completions.create({ model: 'gpt-4o', messages: [...] })
 * ```
 */

import { randomUUID } from 'node:crypto'
import { getContextSnapshot } from './context.js'
import type { Transport } from './transport.js'
import type {
  RunStartEvent, RunEndEvent,
  SpanStartEvent, SpanEndEvent,
  ProviderCallEvent,
} from './types.js'

// Minimal OpenAI shape — avoids hard dependency on openai package types
interface OpenAILike {
  chat: {
    completions: {
      create: (...args: unknown[]) => unknown
    }
  }
  baseURL?: string
  _rl_instrumented?: boolean
}

interface CompletionParams {
  model?: string
  messages?: unknown[]
  stream?: boolean
  [key: string]: unknown
}

interface ChatCompletion {
  usage?: {
    prompt_tokens?: number
    completion_tokens?: number
    prompt_tokens_details?: { cached_tokens?: number }
  }
  choices?: Array<{
    message?: { content?: string | null; role?: string }
    finish_reason?: string
  }>
}

interface ChatCompletionChunk {
  choices?: Array<{
    delta?: { content?: string | null }
    finish_reason?: string | null
  }>
  usage?: {
    prompt_tokens?: number
    completion_tokens?: number
  }
  model?: string
}

// ── Main patcher ──────────────────────────────────────────────────────────────

/** Detect the provider name from an OpenAI-compatible client's baseURL. */
export function detectProvider(client: OpenAILike): string {
  const url = (client.baseURL ?? '').toLowerCase()
  if (!url || url.includes('openai.com')) return 'openai'
  if (url.includes('x.ai') || url.includes('xai.com')) return 'xai'
  if (url.includes('mistral.ai')) return 'mistral'
  if (url.includes('cohere.com')) return 'cohere'
  if (url.includes('anthropic.com')) return 'anthropic'
  if (url.includes('googleapis.com') || url.includes('generativelanguage')) return 'google'
  if (url.includes('11434') || url.includes('ollama')) return 'ollama'
  if (url.includes('together.xyz') || url.includes('togetherai')) return 'together'
  if (url.includes('fireworks.ai')) return 'fireworks'
  if (url.includes('groq.com')) return 'groq'
  if (url.includes('perplexity.ai')) return 'perplexity'
  if (url.includes('azure.com') || url.includes('openai.azure')) return 'azure-openai'
  // Fallback: extract second-level domain
  try {
    const host = new URL(url).hostname
    const parts = host.split('.')
    return parts.length >= 2 ? parts[parts.length - 2] : host
  } catch { return 'unknown' }
}

export function instrumentOpenAI(client: OpenAILike, transport: Transport): void {
  if (client._rl_instrumented) return

  const provider = detectProvider(client)
  const originalCreate = client.chat.completions.create.bind(client.chat.completions)

  client.chat.completions.create = function (...args: unknown[]): unknown {
    const params = (args[0] ?? {}) as CompletionParams
    const rest = args.slice(1)
    if (params?.stream) {
      return _wrapStreaming(originalCreate, params, rest, transport, provider)
    }
    return _wrapNonStreaming(originalCreate, params, rest, transport, provider)
  }

  client._rl_instrumented = true
}

// ── Non-streaming ─────────────────────────────────────────────────────────────

async function _wrapNonStreaming(
  original: (...args: unknown[]) => unknown,
  params: CompletionParams,
  rest: unknown[],
  transport: Transport,
  provider = 'openai',
): Promise<ChatCompletion> {
  const ctx = getContextSnapshot()
  const runId = ctx.runId ?? randomUUID()
  const spanId = randomUUID()
  const model = params.model ?? 'unknown'
  const now = new Date().toISOString()
  const t0 = Date.now()

  transport.enqueue(_runStart(runId, model, now, ctx))
  transport.enqueue(_spanStart(runId, spanId, model, now))

  try {
    const result = await (original(params, ...rest) as Promise<ChatCompletion>)
    const latencyMs = Date.now() - t0
    const endedAt = new Date().toISOString()
    transport.enqueue(_spanEnd(runId, spanId, 'succeeded', endedAt, result))
    transport.enqueue(_providerCall(runId, spanId, model, result, latencyMs, provider))
    transport.enqueue(_runEnd(runId, 'succeeded', endedAt, result))
    return result
  } catch (err) {
    const latencyMs = Date.now() - t0
    const endedAt = new Date().toISOString()
    transport.enqueue(_spanEnd(runId, spanId, 'failed', endedAt, null))
    transport.enqueue(_providerCallError(runId, spanId, model, err, latencyMs, provider))
    transport.enqueue(_runEnd(runId, 'failed', endedAt, null))
    throw err
  }
}

// ── Streaming ─────────────────────────────────────────────────────────────────
//
// With `stream: true` the OpenAI SDK's `create()` returns an `APIPromise` that
// resolves to a `Stream` object. Callers rely on more than async iteration:
// `stream.controller` (abort), `tee()`, `toReadableStream()`, and
// `.withResponse()` / `.asResponse()` on the promise. So instead of replacing
// the stream we hand back the SDK's own promise and stream, and only swap the
// stream's iterator for one that observes chunks. The model call is recorded
// once, when the stream finishes, fails, or is aborted (including a caller
// `break`). A stream that is never read is never recorded as finished.

type StreamOutcome =
  | { kind: 'success' }
  | { kind: 'error'; err: unknown }
  | { kind: 'aborted' }

interface StreamLike {
  controller?: { signal?: { aborted?: boolean } }
  iterator?: () => AsyncIterator<ChatCompletionChunk>
  [Symbol.asyncIterator]?: () => AsyncIterator<ChatCompletionChunk>
}

interface PromiseWithUnwrap {
  _thenUnwrap?: (fn: (data: unknown) => unknown) => Promise<unknown>
}

class AbortError extends Error {
  constructor() {
    super('Stream aborted before completion')
    this.name = 'AbortError'
  }
}

function _wrapStreaming(
  original: (...args: unknown[]) => unknown,
  params: CompletionParams,
  rest: unknown[],
  transport: Transport,
  provider = 'openai',
): unknown {
  const ctx = getContextSnapshot()
  const runId = ctx.runId ?? randomUUID()
  const spanId = randomUUID()
  const model = params.model ?? 'unknown'
  const now = new Date().toISOString()
  const t0 = Date.now()

  transport.enqueue(_runStart(runId, model, now, ctx))
  transport.enqueue(_spanStart(runId, spanId, model, now))

  // Accumulated from chunks as they pass through.
  const acc = {
    id: undefined as string | undefined,
    usage: undefined as ChatCompletion['usage'],
    content: '',
    finishReason: undefined as string | undefined,
  }
  let recorded = false

  const record = (outcome: StreamOutcome): void => {
    if (recorded) return
    recorded = true
    const latencyMs = Date.now() - t0
    const endedAt = new Date().toISOString()
    const result: ChatCompletion & { id?: string } = {}
    if (acc.id) result.id = acc.id
    if (acc.usage) result.usage = acc.usage
    if (outcome.kind === 'success') {
      if (acc.content) {
        result.choices = [{ message: { role: 'assistant', content: acc.content }, finish_reason: acc.finishReason }]
      }
      transport.enqueue(_spanEnd(runId, spanId, 'succeeded', endedAt, result))
      transport.enqueue(_providerCall(runId, spanId, model, result, latencyMs, provider))
      transport.enqueue(_runEnd(runId, 'succeeded', endedAt, result))
      return
    }
    const err = outcome.kind === 'aborted' ? new AbortError() : outcome.err
    const partial = acc.usage ? result : null
    transport.enqueue(_spanEnd(runId, spanId, 'failed', endedAt, null))
    transport.enqueue(_providerCallError(runId, spanId, model, err, latencyMs, provider, partial))
    transport.enqueue(_runEnd(runId, 'failed', endedAt, partial))
  }

  const observe = (chunk: ChatCompletionChunk): void => {
    const c = chunk as ChatCompletionChunk & { id?: string }
    if (c.id && !acc.id) acc.id = c.id
    // With stream_options.include_usage the final chunk carries usage (and no choices).
    if (c.usage) acc.usage = c.usage
    const choice = c.choices?.[0]
    if (choice?.delta?.content) acc.content += choice.delta.content
    if (choice?.finish_reason) acc.finishReason = choice.finish_reason
  }

  const instrumentStream = (value: unknown): unknown => {
    if (!value || (typeof value !== 'object' && typeof value !== 'function')) return value
    _patchStreamIterator(value as StreamLike, observe, record)
    return value
  }

  let pending: unknown
  try {
    pending = original(params, ...rest)
  } catch (err) {
    record({ kind: 'error', err })
    throw err
  }

  // Prefer the SDK's own `_thenUnwrap` so the returned promise is still an
  // APIPromise (keeps `.withResponse()` / `.asResponse()`).
  const unwrap = (pending as PromiseWithUnwrap | null)?._thenUnwrap
  const out: Promise<unknown> = typeof unwrap === 'function'
    ? unwrap.call(pending, instrumentStream)
    : Promise.resolve(pending).then(instrumentStream)

  // Record request failures (HTTP errors, connection errors) that happen before
  // any chunk arrives. The caller's own await still sees the rejection.
  out.then(undefined, (err: unknown) => record({ kind: 'error', err }))
  return out
}

/**
 * Replace the stream's iterator with one that observes each chunk and records
 * the outcome. The OpenAI `Stream` keeps its source in an own `iterator`
 * property that `[Symbol.asyncIterator]`, `tee()` and `toReadableStream()` all
 * go through, so patching that one property covers every way of reading it.
 * Other async iterables get their `[Symbol.asyncIterator]` patched instead.
 */
function _patchStreamIterator(
  stream: StreamLike,
  observe: (chunk: ChatCompletionChunk) => void,
  record: (outcome: StreamOutcome) => void,
): void {
  const key: 'iterator' | typeof Symbol.asyncIterator | null =
    Object.prototype.hasOwnProperty.call(stream, 'iterator') && typeof stream.iterator === 'function'
      ? 'iterator'
      : typeof stream[Symbol.asyncIterator] === 'function' ? Symbol.asyncIterator : null
  if (key === null) return

  const originalIterator = stream[key] as () => AsyncIterator<ChatCompletionChunk>

  stream[key] = function (this: unknown): AsyncIterator<ChatCompletionChunk> {
    const source = originalIterator.call(this === undefined ? stream : this)
    // A self-returning iterator (e.g. an async generator) must not loop back into us.
    const iterable: AsyncIterable<ChatCompletionChunk> = { [Symbol.asyncIterator]: () => source }
    return (async function* () {
      let finished = false
      try {
        for await (const chunk of iterable) {
          observe(chunk)
          yield chunk
        }
        finished = true
        // The OpenAI SDK swallows the AbortError from `controller.abort()` and
        // simply ends the stream, so check the signal to tell abort from success.
        record(stream.controller?.signal?.aborted ? { kind: 'aborted' } : { kind: 'success' })
      } catch (err) {
        finished = true
        record((err as { name?: string })?.name === 'AbortError' ? { kind: 'aborted' } : { kind: 'error', err })
        throw err
      } finally {
        // Reached without finishing: the consumer stopped early (break/return).
        if (!finished) record({ kind: 'aborted' })
      }
    })()
  }
}

// ── Event builders ────────────────────────────────────────────────────────────

function _runStart(
  runId: string,
  model: string,
  startedAt: string,
  ctx: ReturnType<typeof getContextSnapshot>,
): RunStartEvent {
  const event: RunStartEvent = { event_type: 'run_start', run_id: runId, started_at: startedAt }
  if (ctx.endUserId) event.end_user_id = ctx.endUserId
  if (ctx.sessionId) event.session_id = ctx.sessionId
  if (ctx.featureTag) event.feature_tag = ctx.featureTag
  if (ctx.deploymentVersion) event.deployment_version = ctx.deploymentVersion
  if (model !== 'unknown') event.agent_name = model
  return event
}

function _spanStart(runId: string, spanId: string, model: string, startedAt: string): SpanStartEvent {
  return {
    event_type: 'span_start',
    run_id: runId,
    span_id: spanId,
    span_type: 'llm',
    name: `openai:${model}`,
    started_at: startedAt,
  }
}

function _spanEnd(
  runId: string,
  spanId: string,
  status: 'succeeded' | 'failed',
  endedAt: string,
  result: ChatCompletion | null,
): SpanEndEvent {
  const event: SpanEndEvent = {
    event_type: 'span_end',
    run_id: runId,
    span_id: spanId,
    status,
    ended_at: endedAt,
  }
  if (result?.choices?.[0]?.message?.content) {
    event.metadata = {
      response: result.choices[0].message.content,
      finish_reason: result.choices[0].finish_reason,
    }
  }
  return event
}

function _providerCall(
  runId: string,
  spanId: string,
  model: string,
  result: ChatCompletion,
  latencyMs: number,
  provider = 'openai',
): ProviderCallEvent {
  const event: ProviderCallEvent = {
    event_type: 'provider_call',
    run_id: runId,
    span_id: spanId,
    provider,
    model,
    latency_ms: latencyMs,
    status: 'success',
  }
  if (result.usage?.prompt_tokens) event.input_tokens = result.usage.prompt_tokens
  if (result.usage?.completion_tokens) event.output_tokens = result.usage.completion_tokens

  // Provider request ID for invoice reconciliation
  if ((result as any).id) event.provider_request_id = (result as any).id

  // Prompt token details (cached, audio, text)
  const ptd = result.usage?.prompt_tokens_details as any
  if (ptd) {
    const cached = ptd.cached_tokens
    if (cached) event.cached_input_tokens = cached
    const inDet: Record<string, number> = {}
    if (ptd.cached_tokens) inDet.cached_tokens = ptd.cached_tokens
    if (ptd.audio_tokens) inDet.audio_tokens = ptd.audio_tokens
    if (ptd.text_tokens) inDet.text_tokens = ptd.text_tokens
    if (Object.keys(inDet).length > 0) event.input_tokens_details = inDet
  }

  // Completion token details (reasoning, audio, text)
  const ctd = (result.usage as any)?.completion_tokens_details
  if (ctd) {
    const outDet: Record<string, number> = {}
    if (ctd.reasoning_tokens) outDet.reasoning_tokens = ctd.reasoning_tokens
    if (ctd.audio_tokens) outDet.audio_tokens = ctd.audio_tokens
    if (ctd.text_tokens) outDet.text_tokens = ctd.text_tokens
    if (Object.keys(outDet).length > 0) event.output_tokens_details = outDet
  }

  return event
}

function _providerCallError(
  runId: string,
  spanId: string,
  model: string,
  err: unknown,
  latencyMs: number,
  provider = 'openai',
  partial: ChatCompletion | null = null,
): ProviderCallEvent {
  const event: ProviderCallEvent = {
    event_type: 'provider_call',
    run_id: runId,
    span_id: spanId,
    provider,
    model,
    latency_ms: latencyMs,
    status: 'error',
    error_type: _errorType(err),
  }
  // A stream that fails or is aborted after its usage chunk still consumed tokens.
  if (partial?.usage?.prompt_tokens) event.input_tokens = partial.usage.prompt_tokens
  if (partial?.usage?.completion_tokens) event.output_tokens = partial.usage.completion_tokens
  return event
}

function _errorType(err: unknown): string {
  if (!(err instanceof Error)) return 'UnknownError'
  // Prefer an explicit name (e.g. AbortError) over the generic Error constructor.
  return err.name && err.name !== 'Error' ? err.name : err.constructor.name
}

function _runEnd(
  runId: string,
  status: 'succeeded' | 'failed',
  endedAt: string,
  result: ChatCompletion | null,
): RunEndEvent {
  const event: RunEndEvent = {
    event_type: 'run_end',
    run_id: runId,
    status,
    ended_at: endedAt,
  }
  if (result?.usage?.prompt_tokens) event.total_input_tokens = result.usage.prompt_tokens
  if (result?.usage?.completion_tokens) event.total_output_tokens = result.usage.completion_tokens
  return event
}
