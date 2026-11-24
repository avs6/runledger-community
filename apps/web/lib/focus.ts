/**
 * Focus helpers (review W2-B). Prefer these to the `autoFocus` prop, which jsx-a11y forbids.
 *
 * `focusOnMount` is a stable ref callback: pass it as `ref={focusOnMount}` on a field that the
 * user's own action just revealed (an inline rename box, a form they opened, the first field of a
 * single-purpose page such as sign-in), so keyboard and screen-reader users land in it.
 * Don't use it to pull focus past page content on ordinary page loads.
 */
export function focusOnMount(el: HTMLElement | null): void {
  el?.focus()
}

/**
 * For Radix Dialog's `onOpenAutoFocus`: focus the element marked `data-autofocus` inside the
 * dialog instead of the first focusable one (Radix's default). No marker: default behaviour.
 */
export function focusMarkedOnOpen(e: Event): void {
  const root = e.currentTarget as HTMLElement | null
  const target = root?.querySelector<HTMLElement>('[data-autofocus]')
  if (target) {
    e.preventDefault()
    target.focus()
  }
}
