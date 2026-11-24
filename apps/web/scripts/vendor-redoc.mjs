// Copies Redoc's standalone bundle into public/vendor so the API Explorer (/api-docs)
// loads it from this origin. The CSP allows scripts from 'self' only, so a CDN copy
// would be blocked. Runs before `dev` and `build`; the output is git-ignored.
import { copyFileSync, mkdirSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const outDir = join(root, 'public', 'vendor')

let src
try {
  src = require.resolve('redoc/bundles/redoc.standalone.js')
} catch {
  console.warn('[vendor-redoc] redoc is not installed; the API Explorer will show its fallback links.')
  process.exit(0)
}
mkdirSync(outDir, { recursive: true })
copyFileSync(src, join(outDir, 'redoc.standalone.js'))
const license = src.replace(/\.js$/, '.js.LICENSE.txt')
if (existsSync(license)) copyFileSync(license, join(outDir, 'redoc.standalone.js.LICENSE.txt'))
console.log('[vendor-redoc] copied redoc.standalone.js to public/vendor')
