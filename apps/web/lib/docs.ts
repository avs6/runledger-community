/**
 * Links into the product docs (the `docs/` tree of the repository).
 *
 * `NEXT_PUBLIC_DOCS_URL` points at wherever this deployment publishes them (a Mintlify
 * site, an internal mirror); by default the files are read on GitHub. Paths are the
 * file paths under `docs/`, e.g. `docsUrl('finops/budgets.mdx')`.
 */
const strip = (url: string) => url.replace(/\/$/, '')

export const DOCS_BASE_URL = strip(
  process.env.NEXT_PUBLIC_DOCS_URL || 'https://github.com/avs6/runledger-community/blob/master/docs',
)

/** True when docs are served as a site (no file extensions in URLs), not as repo files. */
const SITE_STYLE = !DOCS_BASE_URL.includes('/blob/')

export function docsUrl(path: string, anchor?: string): string {
  const clean = path.replace(/^\/+/, '')
  const target = SITE_STYLE ? clean.replace(/\.mdx?$/, '') : clean
  return `${DOCS_BASE_URL}/${target}${anchor ? `#${anchor}` : ''}`
}
