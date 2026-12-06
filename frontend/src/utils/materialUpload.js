export const MATERIAL_EXTENSIONS = new Set(['txt', 'pdf', 'docx', 'ppt', 'pptx', 'png', 'jpg', 'jpeg'])
export const MAX_MATERIAL_BYTES = 20 * 1024 * 1024
export const uploadPath = file => file.webkitRelativePath || file.name
export const uploadKey = file => `${uploadPath(file)}:${file.size}:${file.lastModified || 0}`
export const uploadBytes = queue => queue.reduce((sum, item) => sum + item.raw.size, 0)
export const uploadTitle = file => file.name.replace(/\.[^.]+$/, '').slice(0, 128) || file.name.slice(0, 128)

export const SOURCE_FILENAME_RULES = [
  ['实验报告', ['实验报告', '实验', '报告']],
  ['老师重点', ['老师重点', '重点', '考点', '提纲', '讲义', '标注']],
  ['历年题', ['历年', '真题', '考题', '试卷', '试题', '期末考']],
  ['课堂笔记', ['课堂笔记', '笔记', '听课', '课堂记录']],
  ['平时作业', ['平时作业', '作业', '课后作业', 'homework']],
  ['教材章节', ['教材', '课本', '章节', '课件', 'ppt']],
  ['练习题', ['练习题', '练习', '习题', '题库', '刷题', 'exercise']],
]

export function suggestSourceByFilename(filename) {
  const name = (filename || '').toLowerCase()
  let bestType = '其他'
  let bestScore = 0
  let bestHit = ''
  for (const [type, keywords] of SOURCE_FILENAME_RULES) {
    let score = 0
    let hit = ''
    for (const kw of keywords) {
      if (name.includes(kw.toLowerCase())) {
        score += 6
        if (!hit) hit = kw
      }
    }
    if (score > bestScore) {
      bestType = type
      bestScore = score
      bestHit = hit
    }
  }
  if (!bestScore) {
    return {
      source_type: '其他',
      confidence: 'low',
      reason: '未识别到明显来源特征，默认归为「其他」',
    }
  }
  return {
    source_type: bestType,
    confidence: bestScore >= 12 ? 'high' : 'medium',
    reason: `文件名含「${bestHit}」`,
  }
}

export function pickDefaultExamId(exams, today) {
  if (!Array.isArray(exams) || !exams.length) return null
  const upcoming = exams
    .filter((e) => e.exam_date && e.exam_date >= today)
    .sort(
      (a, b) =>
        a.exam_date.localeCompare(b.exam_date) ||
        (a.exam_time || '99:99').localeCompare(b.exam_time || '99:99') ||
        (a.id ?? 0) - (b.id ?? 0),
    )
  if (upcoming.length) return upcoming[0].id
  return exams[0].id ?? null
}

// 目录仅作本地选择；上传始终使用独立文件，不把本机目录写进服务端路径。
export function addUploadFiles(queue, files, remainingBytes = Infinity) {
  const accepted = [...queue], rejected = [], known = new Set(queue.map(item => uploadKey(item.raw)))
  let bytes = uploadBytes(queue)
  for (const raw of files) {
    const key = uploadKey(raw)
    if (known.has(key)) continue
    let reason = ''
    if (!MATERIAL_EXTENSIONS.has(raw.name.split('.').pop().toLowerCase())) reason = '格式不支持'
    else if (!raw.size) reason = '文件为空'
    else if (raw.size > MAX_MATERIAL_BYTES) reason = '单个文件超过20MB'
    else if (bytes + raw.size > remainingBytes) reason = '超出剩余资料容量'
    if (reason) { rejected.push({ name: uploadPath(raw), reason }); continue }
    const suggestion = suggestSourceByFilename(raw.name)
    accepted.push({
      id: key,
      raw,
      path: uploadPath(raw),
      error: '',
      source_type: suggestion.source_type,
      suggested_source: suggestion.source_type,
      suggestion_reason: suggestion.reason,
      source_overridden: false,
    })
    known.add(key); bytes += raw.size
  }
  return { accepted, rejected }
}

// 成功项立即移出暂存区；失败项保留，重试不会再次上传已经成功的文件。
export async function runUploadBatch(queue, uploadOne, onSettled = () => {}) {
  const succeeded = [], failed = []
  for (const item of [...queue]) {
    try {
      const material = await uploadOne(item.raw, item)
      succeeded.push(material)
      onSettled(item, null, material)
    } catch (error) {
      failed.push(item)
      onSettled(item, error)
      if (error?.response?.status === 401) break
    }
  }
  return { succeeded, failed }
}
