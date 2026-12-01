/**
 * ts/02 · Streaming: token-by-token responses, still recorded and costed.
 *
 *   A. Stream through the gateway: `stream: true` on the gateway's OpenAI-compatible
 *      endpoint. The gateway relays the SSE chunks and records the call when the stream
 *      ends (usage from the final chunk).
 *   B. Stream with SDK instrumentation: rl.instrument(openai) on a client that calls a
 *      provider directly. The caller gets the OpenAI SDK's own Stream (async iteration,
 *      controller, tee(), toReadableStream()); RunLedger records the call once, when the
 *      stream finishes, fails, or is aborted. Ask for usage on the last chunk with
 *      stream_options.include_usage. Needs OPENAI_API_KEY (+ OPENAI_BASE_URL for any
 *      OpenAI-compatible server); skipped otherwise.
 *
 * Part B needs the TypeScript SDK streaming fix ("stream: true throws": the wrapper
 * iterated the unresolved APIPromise). Earlier SDK builds fail with
 * "stream is not async iterable".
 *
 * Run:  cd examples/ts && npm install && npx tsx 02_streaming.ts
 * Docs: docs/instrumentation/typescript-sdk.mdx, docs/gateway/overview.mdx
 */

import OpenAI from 'openai'
import { RunLedger } from '../../packages/ts-sdk/src/index.js'
import {
  BASE_URL,
  EXAMPLE_MODEL,
  apiKey,
  check,
  ensureChatRoute,
  management,
  openaiBaseURL,
  run,
  step,
  suffix,
  waitFor,
} from './_common.js'

async function collect(stream: AsyncIterable<OpenAI.Chat.Completions.ChatCompletionChunk>): Promise<[string, number]> {
  let text = ''
  let chunks = 0
  for await (const chunk of stream) {
    chunks += 1
    text += chunk.choices[0]?.delta?.content ?? ''
  }
  return [text, chunks]
}

async function main() {
  const s = await management()
  const tag = `ts-stream-${suffix()}`

  step('A. Stream through the gateway')
  const alias = await ensureChatRoute()
  const viaGateway = new OpenAI({ baseURL: openaiBaseURL, apiKey: await apiKey() })
  const gwStream = await viaGateway.chat.completions.create({
    model: alias,
    messages: [{ role: 'user', content: 'Count to three.' }],
    stream: true,
    ...({ metadata: { feature_tag: tag } } as object),
  })
  const [gwText, gwChunks] = await collect(gwStream)
  console.log(`  ${gwChunks} chunk(s): ${JSON.stringify(gwText)}`)
  const recorded = await waitFor(async () => (await s.call('GET', `/runs?feature_tag=${tag}`)).items?.length && true, 30_000)
  check(recorded, `the streamed gateway call was not recorded for ${tag}`)
  console.log('  recorded when the stream ended')

  if (!process.env['OPENAI_API_KEY']) {
    console.log('\nPart B skipped: set OPENAI_API_KEY (and OPENAI_BASE_URL for a non-OpenAI server).')
    return
  }

  step('B. Stream with rl.instrument(openai)')
  const rl = new RunLedger({ apiKey: await apiKey(), baseUrl: BASE_URL })
  const direct = new OpenAI()
  rl.instrument(direct)
  const model = process.env['OPENAI_MODEL'] ?? (process.env['OPENAI_BASE_URL'] ? EXAMPLE_MODEL : 'gpt-4o-mini')
  const [text, chunks] = await rl.withContext({ endUserId: 'user-ts', featureTag: `${tag}-sdk` }, async () => {
    const stream = await direct.chat.completions.create({
      model,
      messages: [{ role: 'user', content: 'Count to three.' }],
      stream: true,
      stream_options: { include_usage: true },
    })
    check(typeof stream.controller?.abort === 'function', 'the caller should get the SDK Stream back')
    return collect(stream)
  })
  console.log(`  ${chunks} chunk(s): ${JSON.stringify(text)}`)
  await rl.flush()
  const sdkRuns = await waitFor(async () => {
    const res = await s.call('GET', `/runs?feature_tag=${tag}-sdk`)
    return res.items?.[0]
  }, 30_000)
  check(sdkRuns, 'the instrumented stream should be recorded')
  console.log(`  run ${sdkRuns.id.slice(0, 8)}: status ${sdkRuns.status}, tokens ${sdkRuns.total_input_tokens}/${sdkRuns.total_output_tokens}`)
}

run(main)
