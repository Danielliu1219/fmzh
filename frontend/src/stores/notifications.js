import { defineStore } from 'pinia'
import { ElNotification } from 'element-plus'
import { notifications } from '../services/notifications'
import { computeNextCheckDelay } from '../utils/reminders'

let timerId = null
let schedulerActive = false
let inFlight = null
let lastCheckAt = 0
let clockOffsetMs = 0
let listenersAttached = false
let onVisibility = null
let onFocus = null
const shownIds = new Set()

export const useNotificationStore = defineStore('notifications', {
  state: () => ({
    unread: 0,
    preview: [],
    enabled: true,
    error: '',
    loading: false,
    revision: 0,
    nextDueAt: undefined,
    serverNow: null,
    lastCreatedAt: 0,
    initialized: false,
  }),
  actions: {
    startScheduler() {
      if (schedulerActive) return
      schedulerActive = true
      if (!listenersAttached && typeof document !== 'undefined' && typeof window !== 'undefined') {
        onVisibility = () => {
          if (document.visibilityState === 'visible') {
            this.refresh(true, { quiet: true, force: true })
          } else {
            clearTimeout(timerId)
            timerId = null
          }
        }
        onFocus = () => {
          if (Date.now() - lastCheckAt >= 1500) {
            this.refresh(true, { quiet: true, force: true })
          }
        }
        document.addEventListener('visibilitychange', onVisibility)
        window.addEventListener('focus', onFocus)
        listenersAttached = true
      }
      this.refresh(true, { force: true })
    },
    stopScheduler() {
      clearTimeout(timerId)
      timerId = null
      schedulerActive = false
      if (listenersAttached && typeof document !== 'undefined' && typeof window !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibility)
        window.removeEventListener('focus', onFocus)
        listenersAttached = false
      }
    },
    scheduleNext(overrideMs = null) {
      clearTimeout(timerId)
      timerId = null
      if (!schedulerActive) return
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      const delay =
        overrideMs != null
          ? overrideMs
          : computeNextCheckDelay(this.nextDueAt, {
              enabled: this.enabled,
              nowMs: Date.now() + clockOffsetMs,
            })
      if (delay != null) {
        timerId = setTimeout(() => {
          this.refresh(true, { quiet: true, force: true })
        }, delay)
      }
    },
    reset() {
      this.stopScheduler()
      shownIds.clear()
      inFlight = null
      lastCheckAt = 0
      clockOffsetMs = 0
      this.revision++
      this.unread = 0
      this.preview = []
      this.enabled = true
      this.error = ''
      this.loading = false
      this.nextDueAt = undefined
      this.serverNow = null
      this.lastCreatedAt = 0
      this.initialized = false
    },
    async refresh(check = true, { quiet = false, force = false } = {}) {
      if (inFlight && !force) return inFlight
      let shouldCheck = check
      if (shouldCheck && !force && Date.now() - lastCheckAt < 1500) {
        shouldCheck = false
      }
      const revision = ++this.revision
      if (!quiet) this.loading = true
      const run = (async () => {
        let hadError = false
        try {
          const reqConfig = quiet ? { quiet: true } : undefined
          let created = 0
          if (shouldCheck) {
            const checkRes = await notifications.check(reqConfig)
            lastCheckAt = Date.now()
            const parsedServerNow = checkRes?.server_now ? Date.parse(checkRes.server_now) : NaN
            if (Number.isFinite(parsedServerNow)) {
              clockOffsetMs = parsedServerNow - lastCheckAt
            }
            if (revision === this.revision) {
              this.nextDueAt = checkRes?.next_due_at
              this.serverNow = checkRes?.server_now ?? null
            }
            created = checkRes?.created ?? 0
          }
          const [list, prefs] = await Promise.all([
            notifications.list({ unread_only: true, page_size: 5 }, reqConfig),
            notifications.preferences(reqConfig),
          ])
          if (revision !== this.revision) return
          this.unread = list.unread_count
          this.preview = list.items.slice(0, 3)
          this.enabled = prefs.enabled
          this.error = ''

          if (!this.initialized) {
            const skipSeed = created > 0 ? new Set(list.items.slice(0, created).map((i) => i.id)) : new Set()
            for (const item of list.items) {
              if (!skipSeed.has(item.id)) shownIds.add(item.id)
            }
            this.initialized = true
          }
          if (created > 0) {
            const fresh = list.items.slice(0, Math.min(created, list.items.length)).filter((item) => !shownIds.has(item.id))
            const toShow = fresh.slice(0, 3)
            for (const item of fresh) shownIds.add(item.id)
            if (toShow.length) {
              const navigateToNotices = async () => {
                const { default: router } = await import('../router')
                router.push('/notifications')
              }
              for (const item of toShow) {
                ElNotification({
                  title: item.title,
                  message: item.content,
                  type: 'warning',
                  duration: 6000,
                  onClick: navigateToNotices,
                })
              }
              if (created > toShow.length) {
                ElNotification({
                  title: '还有更多到期提醒',
                  message: `另有 ${created - toShow.length} 条新提醒，点击前往通知中心查看。`,
                  type: 'info',
                  duration: 6000,
                  onClick: navigateToNotices,
                })
              }
            }
            this.lastCreatedAt = Date.now()
          }
        } catch {
          hadError = true
          if (revision === this.revision && !quiet) {
            this.error = '站内提醒暂时未能加载，请重试'
          }
        } finally {
          if (inFlight === run) inFlight = null
          if (revision === this.revision) {
            this.loading = false
            this.scheduleNext(hadError ? 15000 : null)
          }
        }
      })()
      inFlight = run
      return run
    },
  },
})
