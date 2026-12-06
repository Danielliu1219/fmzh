import request from './request'
import { POLL_TIMEOUT_MS } from '../utils/modelJobFeedback'

const pending = new Map()

export async function modelJob(kind, payload, onProgress, options = {}) {
  const { forceNew = false, timeoutMs = POLL_TIMEOUT_MS } = options
  const key = `${localStorage.getItem('fmzh_token')}:${kind}:${JSON.stringify(payload)}`
  if (forceNew) pending.delete(key)
  if (!pending.has(key)) pending.set(key, { requestKey: crypto.randomUUID(), startedAt: Date.now() })
  const tracking = pending.get(key)
  let job
  try {
    job = await request.post('/ai/jobs', { kind, payload, request_key: tracking.requestKey }, { timeout: 10000 })
  } catch (error) {
    if (error.response) pending.delete(key)
    throw error
  }
  return waitForModelJob(
    job,
    onProgress,
    tracking.startedAt,
    () => pending.delete(key),
    timeoutMs,
  )
}

export async function resumeModelJob(id, onProgress, options = {}) {
  const { startedAt = Date.now(), timeoutMs = POLL_TIMEOUT_MS } = options
  return waitForModelJob(
    await request.get(`/ai/jobs/${id}`, { timeout: 10000 }),
    onProgress,
    startedAt,
    undefined,
    timeoutMs,
  )
}

async function waitForModelJob(
  job,
  onProgress,
  startedAt = Date.now(),
  onFinished,
  timeoutMs = POLL_TIMEOUT_MS,
) {
  const report = () =>
    onProgress?.({
      jobId: job.id,
      status: job.status,
      kind: job.kind,
      progress: job.progress,
      startedAt,
      updatedAt: Date.now(),
    })
  report()
  const until = Date.now() + timeoutMs
  while (job.status === 'queued' || job.status === 'running') {
    if (Date.now() > until) {
      const minutes = Math.max(1, Math.round(timeoutMs / 60000))
      const message = `等待已超过 ${minutes} 分钟，后台任务仍在处理中，可点击「继续查询」或「重新生成」（任务 ${job.id}）`
      const { ElMessage } = await import('element-plus')
      ElMessage.warning(message)
      const error = new Error(message)
      error.code = 'POLL_TIMEOUT'
      error.jobId = job.id
      error.startedAt = startedAt
      error.notified = true
      throw error
    }
    await new Promise((resolve) => setTimeout(resolve, 500))
    try {
      job = await request.get(`/ai/jobs/${job.id}`, { timeout: 10000 })
    } catch (error) {
      if (error.response) onFinished?.()
      throw error
    }
    report()
  }
  onFinished?.()
  if (job.status === 'failed') {
    const detail = job.error || '生成失败'
    const display =
      job.error_status === 429
        ? detail
        : `${detail}${job.request_id ? `（请求编号 ${job.request_id}）` : ''}`
    const error = new Error(display)
    error.response = { status: job.error_status, data: { detail } }
    const { ElMessage } = await import('element-plus')
    ElMessage.error(display)
    error.notified = true
    throw error
  }
  return job.result
}
