/**
 * ts/01 · OpenAI from TypeScript: through the gateway, and with SDK instrumentation.
 *
 *   A. The OpenAI client pointed at the RunLedger gateway with the workspace API key.
 *      The gateway routes, enforces and records each call; attribution rides in the body
 *      (metadata.feature_tag) and headers (X-RunLedger-End-User-Id).
 *   B. rl.instrument(openai) on a client that calls a provider directly: a multi-turn
 *      session, each turn its own run, with propagation headers for downstream services.
 *      Needs OPENAI_API_KEY (and OPENAI_BASE_URL for any OpenAI-compatible server);
 *      skipped otherwise.
 *
 * Run:  cd examples/ts && npm install && npx tsx 01_openai.ts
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

async function main() {
  const s = await management()
  const tag = `ts-openai-${suffix()}`

  step('A. OpenAI client -> RunLedger gateway')
  const alias = await ensureChatRoute()
  const viaGateway = new OpenAI({ baseURL: openaiBaseURL, apiKey: await apiKey() })
  const reply = await viaGateway.chat.completions.create(
    {
      model: alias,
      messages: [{ role: 'user', content: 'Say hello in five words.' }],
      max_tokens: 20,
      // Gateway fields beyond the OpenAI schema:
      ...({ metadata: { feature_tag: tag }, cache: false } as object),
    },
    { headers: { 'X-RunLedger-End-User-Id': 'user-ts' } },
  )
  console.log(`  reply: ${JSON.stringify(reply.choices[0]?.message?.content)} (${reply.usage?.total_tokens} tokens)`)
  const runs = await waitFor(async () => (await s.call('GET', `/runs?feature_tag=${tag}`)).items?.length && true)
  check(runs, `no gateway run recorded for ${tag}`)
  console.log(`  gateway recorded the run for ${tag}`)

  if (!process.env['OPENAI_API_KEY']) {
    console.log('\nPart B skipped: set OPENAI_API_KEY (and OPENAI_BASE_URL for a non-OpenAI server).')
    return
  }

  step('B. rl.instrument(openai): a multi-turn session recorded by the SDK')
  const rl = new RunLedger({ apiKey: await apiKey(), baseUrl: BASE_URL })
  const direct = new OpenAI() // OPENAI_API_KEY / OPENAI_BASE_URL from the environment
  rl.instrument(direct)
  const model = process.env['OPENAI_MODEL'] ?? (process.env['OPENAI_BASE_URL'] ? EXAMPLE_MODEL : 'gpt-4o-mini')
  const sessionId = `session-${suffix()}`
  const history: Array<{ role: 'user' | 'assistant'; content: string }> = []
  for (const question of ['What is FinOps?', 'And for LLM workloads, in one line?']) {
    history.push({ role: 'user', content: question })
    const answer = await rl.withContext({ endUserId: 'user-ts', sessionId, featureTag: `${tag}-direct` }, async (runId) => {
      const headers = rl.propagationHeaders() // attach to calls to your own downstream services
      const resp = await direct.chat.completions.create({ model, messages: history, max_tokens: 40 })
      console.log(`  run ${runId.slice(0, 8)} session header=${headers['x-runledger-session-id']}`)
      return resp.choices[0]?.message?.content ?? ''
    })
    history.push({ role: 'assistant', content: answer })
    console.log(`  ${JSON.stringify(question)} -> ${JSON.stringify(answer)}`)
  }
  await rl.flush()
  const sessionRecorded = await waitFor(async () => {
    const res = await s.call('GET', `/runs?feature_tag=${tag}-direct`)
    return res.items?.length >= 2
  })
  check(sessionRecorded, 'the two turns should be recorded as runs')
  console.log(`  session ${sessionId}: 2 runs recorded`)
}

run(main)
