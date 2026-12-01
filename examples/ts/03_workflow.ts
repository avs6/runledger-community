/**
 * ts/03 · Attribute work to a workflow from TypeScript.
 *
 *   1. Create a workflow that owns a feature tag (management call, signed-in session).
 *   2. rl.withWorkflow(tag, fn): each call is one run of the workflow; spans and model
 *      calls recorded inside it are attributed to it, and a thrown error is recorded as
 *      a failed run and rethrown. The workflow can be named by id, feature tag or name.
 *   3. Read the workflow's health back.
 *
 * Run:  cd examples/ts && npm install && npx tsx 03_workflow.ts
 * Docs: docs/instrumentation/typescript-sdk.mdx, docs/agentic/workflows.mdx
 */

import { RunLedger } from '../../packages/ts-sdk/src/index.js'
import { BASE_URL, apiKey, check, management, onExit, run, step, suffix, waitFor } from './_common.js'

async function main() {
  const s = await management()
  const tag = `ts-triage-${suffix()}`

  step('1. A workflow that owns a feature tag')
  const wf = await s.call<{ id: string }>('POST', '/workflows', { name: `TS triage ${tag.slice(-6)}`, feature_tag: tag })
  onExit('delete workflow', () => s.call('DELETE', `/workflows/${wf.id}`))
  console.log(`  workflow ${wf.id} owns ${tag}`)

  step('2. Runs of the workflow')
  const rl = new RunLedger({ apiKey: await apiKey(), baseUrl: BASE_URL })
  for (const ticket of ['card declined', 'invoice copy', 'refund please']) {
    try {
      const label = await rl.withWorkflow(
        tag,
        async (task) => {
          const span = task.recordSpan('classify', { spanType: 'llm' })
          task.recordModelCall({
            provider: 'openai',
            model: 'gpt-4o-mini',
            span_id: span,
            status: 'success',
            input_tokens: 420,
            output_tokens: 60,
            latency_ms: 700,
            cost_usd: 0.0009,
          })
          if (ticket.includes('refund')) throw new Error('needs a human')
          return 'billing'
        },
        { agentName: 'triage-bot' },
      )
      console.log(`  ${JSON.stringify(ticket)} -> ${label}`)
    } catch (err) {
      console.log(`  ${JSON.stringify(ticket)} -> failed (${(err as Error).message})`)
    }
  }
  await rl.flush()

  step('3. Workflow health')
  const overview = await waitFor(async () => {
    const o = await s.call('GET', `/workflows/${wf.id}/overview`)
    return o.health.runs >= 3 && o
  }, 30_000)
  check(overview, 'the three runs never reached the workflow')
  const h = overview.health
  console.log(`  ${h.runs} runs, success ${h.success_rate}, cost/success ${h.cost_per_success}`)
  await rl.shutdown()
}

run(main)
