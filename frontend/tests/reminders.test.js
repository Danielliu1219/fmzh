import test from 'node:test'
import assert from 'node:assert/strict'
import {
  reminderDate,
  notificationTime,
  computeNextCheckDelay,
  MAX_REMINDER_RESYNC_MS,
  MIN_REMINDER_POLL_MS,
  FALLBACK_REMINDER_POLL_MS,
} from '../src/utils/reminders.js'

test('提醒按北京时间计算，提前量可跨日与跨月', () => {
  assert.equal(
    reminderDate('2026-11-01', '00:15', 30),
    '2026-10-31T15:45:00.000Z',
  )
  assert.equal(
    reminderDate('2026-10-17', '12:00', 60),
    '2026-10-17T03:00:00.000Z',
  )
})
test('零提前量与一整天提前量保留基准时刻', () => {
  assert.equal(
    reminderDate('2026-10-17', '09:00', 0),
    '2026-10-17T01:00:00.000Z',
  )
  assert.equal(
    reminderDate('2026-10-17', '09:00', 1440),
    '2026-10-16T01:00:00.000Z',
  )
})
test('通知显示明确使用北京时间，不受浏览器所在时区影响', () => {
  assert.match(
    notificationTime('2026-10-17T03:00:00+00:00'),
    /2026.*10.*17.*11:00/,
  )
})

test('computeNextCheckDelay 按服务端时钟对齐下次到期时间并正确钳制', () => {
  // 距离到期 10s，加上 500ms buffer = 10500ms（忽略本地时钟偏移）
  assert.equal(
    computeNextCheckDelay('2026-10-17T03:00:10+00:00', {
      enabled: true,
      serverNow: '2026-10-17T03:00:00+00:00',
      nowMs: Date.parse('2026-10-17T02:00:00+00:00'),
    }),
    10500,
  )
  // 超过上限钳制到 MAX_REMINDER_RESYNC_MS (30s)
  assert.equal(MAX_REMINDER_RESYNC_MS, 30000)
  assert.equal(
    computeNextCheckDelay('2026-10-17T05:00:00+00:00', {
      enabled: true,
      serverNow: '2026-10-17T03:00:00+00:00',
    }),
    30000,
  )
  // 已过期或不足 500ms 钳制到 MIN_REMINDER_POLL_MS (1000ms)
  assert.equal(
    computeNextCheckDelay('2026-10-17T02:59:59+00:00', {
      enabled: true,
      serverNow: '2026-10-17T03:00:00+00:00',
    }),
    MIN_REMINDER_POLL_MS,
  )
  assert.equal(
    computeNextCheckDelay('2026-10-17T03:00:00.200+00:00', {
      enabled: true,
      serverNow: '2026-10-17T03:00:00+00:00',
    }),
    MIN_REMINDER_POLL_MS,
  )
  // 使用 clockOffsetMs 校正后的动态 nowMs 时，时间推进 15s 后剩余延迟正确缩短为 5.5s（不会重置为 20.5s）
  const dueAt = '2026-10-17T03:00:20+00:00'
  const serverT0 = Date.parse('2026-10-17T03:00:00+00:00')
  const clientT0 = serverT0 - 60000 // 模拟客户端慢 60s
  const clockOffsetMs = serverT0 - clientT0
  assert.equal(
    computeNextCheckDelay(dueAt, { enabled: true, nowMs: clientT0 + clockOffsetMs }),
    20500,
  )
  assert.equal(
    computeNextCheckDelay(dueAt, { enabled: true, nowMs: clientT0 + 15000 + clockOffsetMs }),
    5500,
  )
  // 关闭总开关返回 null；无未来提醒返回 30000；旧后端未返回字段回退 3000
  assert.equal(computeNextCheckDelay('2026-10-17T03:00:10+00:00', { enabled: false }), null)
  assert.equal(computeNextCheckDelay(null, { enabled: true }), 30000)
  assert.equal(computeNextCheckDelay(undefined, { enabled: true }), FALLBACK_REMINDER_POLL_MS)
})
