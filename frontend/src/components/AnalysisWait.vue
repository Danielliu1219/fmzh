<template>
  <div class="analysis-wait">
    <ol class="wait-stages" aria-label="生成阶段">
      <li
        v-for="item in visibleSteps"
        :key="item.key"
        :class="stageState(item.key)"
      >
        <span class="stage-dot" aria-hidden="true" />
        <span class="stage-label">{{ item.label }}</span>
      </li>
    </ol>
    <div class="activity-track" role="progressbar" :aria-label="statusText"><span /></div>
    <p class="wait-status" role="status">{{ statusText }}</p>
    <p class="wait-clock">已等待 <strong>{{ elapsedText }}</strong></p>
    <p class="wait-note">{{ kind === 'qa' ? '正文返回后逐步显示，完整回答会自动保存。' : '完整结果校验通过后自动保存。' }}</p>
    <p v-if="job?.progress?.first_content_seconds != null" class="wait-heartbeat">模型首段正文用时 {{ job.progress.first_content_seconds }} 秒<span v-if="job.progress.queue_seconds"> · 排队 {{ job.progress.queue_seconds }} 秒</span></p>
    <p v-if="job?.updatedAt" class="wait-heartbeat">最近一次状态更新：{{ heartbeatSeconds === 0 ? '刚刚' : `${heartbeatSeconds} 秒前` }}</p>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { STAGE_STEPS, normalizeStage, stageMessage } from '../utils/modelJobFeedback'

const props = defineProps({ job: Object, kind: { type: String, default: 'analysis' } })
const now = ref(Date.now())
const timer = setInterval(() => { now.value = Date.now() }, 1000)
onBeforeUnmount(() => clearInterval(timer))

const sawThinking = ref(false)
watch(
  () => props.job?.progress?.stage,
  (stage) => {
    if (stage === 'thinking') sawThinking.value = true
  },
  { immediate: true },
)
watch(
  () => props.job?.startedAt,
  () => { sawThinking.value = false },
)

const currentStage = computed(() => normalizeStage(props.job))
const visibleSteps = computed(() =>
  STAGE_STEPS.filter((step) => !step.optional || sawThinking.value || props.kind !== 'analysis'),
)
const stageIndex = computed(() => {
  if (currentStage.value === 'done') return visibleSteps.value.length
  const idx = visibleSteps.value.findIndex((s) => s.key === currentStage.value)
  return idx >= 0 ? idx : 0
})
const stageState = (key) => {
  const idx = visibleSteps.value.findIndex((s) => s.key === key)
  if (idx < stageIndex.value) return 'is-done'
  if (idx === stageIndex.value) return 'is-active'
  return 'is-pending'
}

const elapsedSeconds = computed(() => Math.max(0, Math.floor((now.value - (props.job?.startedAt ?? now.value)) / 1000)))
const heartbeatSeconds = computed(() => Math.max(0, Math.floor((now.value - props.job.updatedAt) / 1000)))
const elapsedText = computed(() => elapsedSeconds.value < 60 ? `${elapsedSeconds.value} 秒` : `${Math.floor(elapsedSeconds.value / 60)} 分 ${elapsedSeconds.value % 60} 秒`)
const statusText = computed(() => stageMessage(props.job))
</script>

<style scoped>
.analysis-wait { width: min(520px, 75vw); max-width: 100%; margin: 0 auto; }
.wait-stages {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px 14px;
  list-style: none;
  padding: 0;
  margin: 0 0 16px;
  font-size: 12px;
}
.wait-stages li {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ink-3, #687168);
}
.stage-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--line-strong, #c9c3b4);
  flex-shrink: 0;
}
.wait-stages li.is-active {
  color: var(--coral-deep, #c2472f);
  font-weight: 700;
}
.wait-stages li.is-active .stage-dot {
  background: var(--coral-deep, #c2472f);
  box-shadow: 0 0 0 3px var(--coral-soft, #f7e4dc);
}
.wait-stages li.is-done {
  color: var(--green, #35554c);
}
.wait-stages li.is-done .stage-dot {
  background: var(--green, #35554c);
}
.activity-track { height: 6px; overflow: hidden; background: var(--border, #d9d4c3); border-radius: 4px; }
.activity-track span { display: block; width: 35%; height: 100%; background: var(--ink-1, #35554c); animation: waiting 1.8s ease-in-out infinite alternate; }
.wait-status { margin: 20px 0 10px; }
.wait-clock { margin: 10px 0; font-variant-numeric: tabular-nums; }
.wait-clock strong { font-size: 24px; }
.wait-note, .wait-heartbeat { color: var(--text-muted, #626b66); font-size: 13px; line-height: 1.7; }
.wait-heartbeat { font-size: 12px; }
@keyframes waiting { from { transform: translateX(-30%); } to { transform: translateX(215%); } }
@media (prefers-reduced-motion: reduce) { .activity-track span { animation: none; width: 100%; opacity: .45; } }
</style>
