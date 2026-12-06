export const POLL_TIMEOUT_MS = 180000 // 3 minutes (backend <=60s * <=2 attempts + queue buffer)

export const STAGE_STEPS = [
  { key: 'queued', label: '排队受理' },
  { key: 'connecting', label: '连接模型' },
  { key: 'thinking', label: '深度思考', optional: true },
  { key: 'answering', label: '生成正文' },
  { key: 'validating', label: '校验保存' },
]

export function normalizeStage(job) {
  if (!job) return 'queued'
  if (job.status === 'succeeded') return 'done'
  if (job.status === 'running') {
    const s = job.progress?.stage
    if (s === 'preparing') return 'queued'
    if (s === 'connecting' || s === 'waiting') return 'connecting'
    if (s === 'thinking') return 'thinking'
    if (s === 'answering') return 'answering'
    if (s === 'validating' || s === 'finalizing') return 'validating'
    return 'connecting'
  }
  return 'queued'
}

export function stageMessage(job) {
  if (job?.status === 'running') {
    return (
      {
        preparing: '正在准备本次输入',
        connecting: '正在连接模型服务',
        waiting: '上游已响应，等待模型输出',
        thinking: '模型正在思考',
        answering: '正在接收模型正文',
        validating: '正文已返回，正在校验结构并保存',
        finalizing: '正文已返回，正在校验并保存',
      }[job.progress?.stage] || '后台正在处理'
    )
  }
  return (
    {
      submitting: '正在提交任务',
      queued: '任务已提交，正在排队',
      succeeded: '结果已保存',
    }[job?.status] || '正在获取任务状态'
  )
}

export function extractJobError(error) {
  const status = error?.response?.status ?? null
  const detail = error?.response?.data?.detail
  const raw =
    typeof detail === 'string' && detail.trim()
      ? detail
      : detail && typeof detail === 'object' && detail.message
        ? detail.message
        : error?.message || '网络异常，请稍后重试'
  return {
    message: raw, // 429 daily-limit detail preserved verbatim
    status,
    isRateLimited: status === 429,
    isTimeout: error?.code === 'POLL_TIMEOUT',
    jobId: error?.jobId || null,
    startedAt: error?.startedAt || null,
  }
}
