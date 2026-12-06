import request from './request'

const cache = new Map()
export const sourceApi = {
  library(examId, analysisId, refresh=false) {
    const key=JSON.stringify([localStorage.getItem('fmzh_token'),examId,analysisId])
    const saved=cache.get(key)
    if (!refresh && saved && Date.now()-saved.at < 15000) return saved.promise
    const promise=request.get('/study-sources',{params:{exam_id:examId,analysis_id:analysisId || undefined}})
    cache.set(key,{at:Date.now(),promise})
    promise.catch(()=>{if(cache.get(key)?.promise===promise) cache.delete(key)})
    return promise
  },
  async unit(unit, onProgress, signal) {
    const bytes = crypto.getRandomValues(new Uint8Array(16))
    bytes[6] = (bytes[6] & 15) | 64
    bytes[8] = (bytes[8] & 63) | 128
    const hex = [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('')
    const progressId = `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`
    let stopped = false, timer
    const poll = async () => {
      if (stopped || signal?.aborted) return
      try {
        const progress = await request.get(`/study-sources/recognition-progress/${progressId}`, { quiet: true, timeout: 10000 })
        if (!stopped && !signal?.aborted) onProgress?.(progress)
      } catch { /* 请求尚未登记或短暂断线，下一次继续读取。 */ }
      if (!stopped && !signal?.aborted) timer = setTimeout(poll, 1000)
    }
    const unitRequest = request.get(`/study-sources/${unit.material_id}/unit`, {
      params: { unit_id: unit.id, recognize: true, progress_id: progressId },
      timeout: 600000,
    })
    if (onProgress) timer = setTimeout(poll, 350)
    try {
      return await unitRequest
    } finally { stopped = true; clearTimeout(timer) }
  },
  aiHelp: (unit) => request.get(`/study-sources/${unit.material_id}/ai-help`,{params:{unit_id:unit.id}}),
  difficult: (unit, knowledgePoint) => request.post(`/study-sources/${unit.material_id}/difficult`,{unit_id:unit.id,knowledge_point:knowledgePoint || ''}),
  original: (id, params) => request.get(`/study-sources/${id}/original`,{params,responseType:'blob'}),
}
