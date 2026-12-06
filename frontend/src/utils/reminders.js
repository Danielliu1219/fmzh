export const DEFAULT_REMINDER_BUFFER_MS = 500
export const MIN_REMINDER_POLL_MS = 1000
export const MAX_REMINDER_RESYNC_MS = 30000
export const FALLBACK_REMINDER_POLL_MS = 3000

export const reminderDate = (date, clock, advance) =>
  new Date(
    new Date(`${date}T${clock}:00+08:00`).getTime() - advance * 60000,
  ).toISOString()

export const notificationTime = (value) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(value))

/**
 * Compute next setTimeout delay (ms) until next due reminder check.
 * - Uses serverNow when available to avoid client/server clock skew.
 * - Returns null when notifications are disabled.
 * - If nextDueAt is undefined (legacy backend without next_due_at), falls back to 3000ms.
 * - If nextDueAt is null (no upcoming enabled reminder), re-syncs at 30000ms.
 */
export function computeNextCheckDelay(
  nextDueAt,
  {
    enabled = true,
    serverNow = null,
    nowMs = Date.now(),
    bufferMs = DEFAULT_REMINDER_BUFFER_MS,
    minMs = MIN_REMINDER_POLL_MS,
    maxMs = MAX_REMINDER_RESYNC_MS,
    fallbackMs = FALLBACK_REMINDER_POLL_MS,
  } = {},
) {
  if (!enabled) return null
  if (nextDueAt === undefined) return fallbackMs
  if (nextDueAt === null) return maxMs
  const dueMs = Date.parse(nextDueAt)
  if (!Number.isFinite(dueMs)) return maxMs
  const refMs =
    serverNow && Number.isFinite(Date.parse(serverNow))
      ? Date.parse(serverNow)
      : nowMs
  const raw = dueMs - refMs + bufferMs
  return Math.min(maxMs, Math.max(minMs, raw))
}
