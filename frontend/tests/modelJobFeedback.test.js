import test from 'node:test'
import assert from 'node:assert/strict'
import {
  POLL_TIMEOUT_MS,
  STAGE_STEPS,
  normalizeStage,
  stageMessage,
  extractJobError,
} from '../src/utils/modelJobFeedback.js'

test('POLL_TIMEOUT_MS 为 3 分钟且包含完整 5 阶段定义', () => {
  assert.equal(POLL_TIMEOUT_MS, 180000)
  assert.deepEqual(
    STAGE_STEPS.map((s) => s.key),
    ['queued', 'connecting', 'thinking', 'answering', 'validating'],
  )
})

test('normalizeStage 与 stageMessage 正确覆盖全部任务与流式阶段', () => {
  assert.equal(normalizeStage(null), 'queued')
  assert.equal(normalizeStage({ status: 'submitting' }), 'queued')
  assert.equal(normalizeStage({ status: 'queued' }), 'queued')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'preparing' } }), 'queued')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'connecting' } }), 'connecting')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'waiting' } }), 'connecting')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'thinking' } }), 'thinking')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'answering' } }), 'answering')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'validating' } }), 'validating')
  assert.equal(normalizeStage({ status: 'running', progress: { stage: 'finalizing' } }), 'validating')
  assert.equal(normalizeStage({ status: 'succeeded' }), 'done')

  assert.match(stageMessage({ status: 'submitting' }), /提交/)
  assert.match(stageMessage({ status: 'queued' }), /排队/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'connecting' } }), /连接/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'waiting' } }), /上游/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'thinking' } }), /思考/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'answering' } }), /正文/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'validating' } }), /校验/)
  assert.match(stageMessage({ status: 'running', progress: { stage: 'finalizing' } }), /校验/)
  assert.match(stageMessage({ status: 'succeeded' }), /已保存/)
})

test('extractJobError 原样保留 429 每日限额文案并识别超时与结构化错误', () => {
  const quotaDetail = '今日大模型调用已达上限（50/50 次，北京时间次日重置），本次未调用大模型'
  const rateErr = extractJobError({
    response: { status: 429, data: { detail: quotaDetail } },
    message: 'Request failed with status code 429',
  })
  assert.equal(rateErr.message, quotaDetail)
  assert.equal(rateErr.status, 429)
  assert.equal(rateErr.isRateLimited, true)
  assert.equal(rateErr.isTimeout, false)

  const timeoutErr = extractJobError({
    code: 'POLL_TIMEOUT',
    jobId: 'job-123',
    startedAt: 1700000000000,
    message: '等待已超过 3 分钟',
  })
  assert.equal(timeoutErr.isTimeout, true)
  assert.equal(timeoutErr.jobId, 'job-123')
  assert.equal(timeoutErr.startedAt, 1700000000000)

  const objErr = extractJobError({
    response: { status: 409, data: { detail: { message: '状态冲突' } } },
  })
  assert.equal(objErr.message, '状态冲突')
  assert.equal(objErr.status, 409)

  assert.equal(extractJobError({}).message, '网络异常，请稍后重试')
})
