<template>
  <div>
    <div class="page-head">
      <h2>课程管理</h2>
      <span class="head-sub">录入课程与考试时间，安排复习任务，考表和倒计时从这里生成</span>
      <el-radio-group v-model="viewMode" class="view-switch">
        <el-radio-button value="list">科目列表</el-radio-button>
        <el-radio-button value="calendar">备考日历</el-radio-button>
      </el-radio-group>
      <el-button @click="onExportIcs" :loading="exporting" title="导出为日历文件，可导入手机/电脑日历">
        <el-icon><Download /></el-icon>&nbsp;导出 ICS
      </el-button>
      <el-button type="primary" @click="openDialog()">
        <el-icon><Plus /></el-icon>&nbsp;添加课程
      </el-button>
    </div>

    <el-alert v-if="upcomingOverlaps.length" type="warning" :closable="false" class="overlap-banner" :title="`今日及以后有 ${upcomingOverlaps.length} 组固定时段重叠，请调整日期或时间`">
      <p v-for="(overlap, index) in upcomingOverlaps.slice(0, 8)" :key="index">
        {{ overlap.date }} · {{ describeOverlap(overlap) }}
        <el-button link type="primary" @click="openTaskDialog(tasks.find(t => t.id === overlap.second.task_id))">调整任务</el-button>
      </p>
      <p v-if="upcomingOverlaps.length > 8">其余重叠可在对应任务编辑时查看。</p>
    </el-alert>

    <!-- ==================== 科目列表视图 ==================== -->
    <template v-if="viewMode === 'list'">
      <!-- 2.4 筛选查看：科目 / 考试日期区间 -->
      <el-card shadow="never" class="filter-card">
        <div class="filter-bar">
          <el-input
            v-model="filter.subject"
            placeholder="按科目筛选，如：数学"
            clearable
            class="filter-subject"
            @keyup.enter="load"
            @clear="load"
          />
          <el-date-picker
            v-model="filter.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="考试日期从"
            end-placeholder="到"
            class="filter-range"
            @change="load"
          />
          <el-button @click="load">
            <el-icon><Search /></el-icon>&nbsp;筛选
          </el-button>
          <el-button link type="info" @click="resetFilter">重置</el-button>
        </div>
      </el-card>

      <el-card shadow="never">
        <el-table v-if="!isMobile" ref="examTable" :data="filteredExams" row-key="id" highlight-current-row v-loading="loading" empty-text="还没有课程，点右上角添加">
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="task-panel">
                <div class="task-panel-head">
                  <b>{{ row.subject }} · 学习任务</b>
                  <el-button size="small" type="primary" plain @click="openTaskDialog(null, row)">
                    <el-icon><Plus /></el-icon>&nbsp;添加任务
                  </el-button>
                </div>
                <el-table
                  :data="tasksOf(row.id)"
                  size="small"
                  :empty-text="'该科目还没有任务，可手动添加，或在 AI 分析后自动生成'"
                >
                  <el-table-column prop="plan_date" label="日期" width="110" />
                  <el-table-column label="任务与安排" min-width="300">
                    <template #default="{ row: t }">
                      <b>{{ t.title }}</b>
                      <p class="task-meta">{{ taskTimeLabel(t) }} · {{ t.location || '地点待定' }} · {{ difficultyLabels[t.difficulty || 'medium'] }}</p>
                      <p v-if="t.repeat_group_id" class="task-meta">{{ taskRepeatLabel(t) }}</p>
                      <details v-if="t.detail" class="task-description"><summary>复习内容</summary><p>{{ t.detail }}</p></details>
                      <TaskSources :task-id="t.id" :exam-id="t.exam_id" :analysis-id="t.analysis_id" :knowledge-point="t.knowledge_point" :source-ids="t.source_ids || []" @updated="Object.assign(t,$event)" />
                    </template>
                  </el-table-column>
                  <el-table-column label="时长" width="80">
                    <template #default="{ row: t }">{{ t.estimated_minutes }} 分</template>
                  </el-table-column>
                  <el-table-column label="优先级" width="80">
                    <template #default="{ row: t }">
                      <el-tag size="small" :type="['', 'danger', 'warning', 'info'][t.priority] || 'info'">
                        {{ { 1: '高', 2: '中', 3: '低' }[t.priority] || '中' }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="状态" width="80">
                    <template #default="{ row: t }">
                      <el-tag size="small" :type="t.is_done ? 'success' : 'info'">
                        {{ t.is_done ? '已完成' : '待完成' }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="240">
                    <template #default="{ row: t }">
                      <div class="table-actions task-actions">
                        <el-button v-if="!t.is_done" link type="success" size="small" @click="onCheckin(t)">打卡</el-button>
                        <el-button v-else link size="small" @click="onUncheckin(t)">撤销</el-button>
                        <el-button link type="primary" size="small" @click="openTaskDialog(t, row)">编辑</el-button>
                        <el-button link type="primary" size="small" @click="openReminder('task', t.id)">提醒</el-button>
                        <el-button link type="danger" size="small" @click="onDeleteTask(t)">删除</el-button>
                        <el-button v-if="t.repeat_group_id" link type="danger" size="small" @click="onDeleteTaskSeries(t)">删除后续重复项</el-button>
                      </div>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="subject" label="科目" min-width="150">
            <template #default="{ row }">
              <span class="subject-dot" :style="{ background: examColor(row).color }" />
              <b>{{ row.subject }}</b>
            </template>
          </el-table-column>
          <el-table-column label="考试时间" width="160"><template #default="{row}">{{ row.exam_date }} {{ row.exam_time || '时刻待定' }}</template></el-table-column>
          <el-table-column prop="location" label="地点" min-width="110">
            <template #default="{ row }">{{ row.location || '-' }}</template>
          </el-table-column>
          <el-table-column prop="duration_minutes" label="时长" width="90">
            <template #default="{ row }">{{ row.duration_minutes }} 分钟</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" min-width="120">
            <template #default="{ row }">{{ row.note || '-' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="200" fixed="right">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button link type="primary" @click="openPlanDialog(row)" title="按考试日期倒推生成复习计划">倒推计划</el-button>
                <el-button link @click="openDialog(row)">编辑</el-button>
                <el-dropdown trigger="click" @command="(cmd) => onExamCommand(cmd, row)">
                  <el-button link type="primary" class="more-action-btn">更多<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="review">考前回顾</el-dropdown-item>
                      <el-dropdown-item command="ics">导入 ICS</el-dropdown-item>
                      <el-dropdown-item command="reminder">提醒</el-dropdown-item>
                      <el-dropdown-item command="delete" divided><span class="danger-item">删除</span></el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <div v-else class="exam-mobile-list" v-loading="loading">
          <el-empty v-if="!filteredExams.length" description="还没有课程，点右上角添加" />
          <article v-for="row in filteredExams" :key="row.id" class="exam-mobile-card">
            <header class="exam-mobile-head">
              <div class="exam-mobile-title">
                <span class="subject-dot" :style="{ background: examColor(row).color }" />
                <b>{{ row.subject }}</b>
              </div>
              <span class="exam-mobile-date">{{ row.exam_date }} {{ row.exam_time || '时刻待定' }}</span>
            </header>
            <p class="exam-mobile-meta">
              地点：{{ row.location || '-' }} · 时长 {{ row.duration_minutes }} 分钟
              <template v-if="row.note"> · 备注：{{ row.note }}</template>
            </p>
            <div class="exam-mobile-actions">
              <el-button size="small" plain @click="toggleMobileExam(row.id)">
                {{ expandedExamIds.has(row.id) ? '收起任务' : `任务（${tasksOf(row.id).length}）` }}
              </el-button>
              <el-button link type="primary" size="small" @click="openDialog(row)">编辑</el-button>
              <el-button link type="primary" size="small" @click="openReminder('exam', row.id)">提醒</el-button>
              <el-dropdown trigger="click" @command="(cmd) => onExamCommand(cmd, row)">
                <el-button link type="primary" size="small" class="more-action-btn">更多<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="plan">倒推计划</el-dropdown-item>
                    <el-dropdown-item command="review">考前回顾</el-dropdown-item>
                    <el-dropdown-item command="ics">导入 ICS</el-dropdown-item>
                    <el-dropdown-item command="delete" divided><span class="danger-item">删除</span></el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
            <div v-if="expandedExamIds.has(row.id)" class="mobile-task-panel">
              <div class="task-panel-head">
                <b>学习任务</b>
                <el-button size="small" type="primary" plain @click="openTaskDialog(null, row)">
                  <el-icon><Plus /></el-icon>&nbsp;添加任务
                </el-button>
              </div>
              <p v-if="!tasksOf(row.id).length" class="mobile-task-empty">该科目还没有任务，可手动添加，或在 AI 分析后自动生成</p>
              <div v-for="t in tasksOf(row.id)" :key="t.id" class="mobile-task-item">
                <div class="mobile-task-top">
                  <b>{{ t.title }}</b>
                  <div class="mobile-task-tags">
                    <el-tag size="small" :type="['', 'danger', 'warning', 'info'][t.priority] || 'info'">
                      {{ { 1: '高', 2: '中', 3: '低' }[t.priority] || '中' }}
                    </el-tag>
                    <el-tag size="small" :type="t.is_done ? 'success' : 'info'">
                      {{ t.is_done ? '已完成' : '待完成' }}
                    </el-tag>
                  </div>
                </div>
                <p class="task-meta">{{ t.plan_date }} · {{ taskTimeLabel(t) }} · {{ t.estimated_minutes }} 分 · {{ t.location || '地点待定' }} · {{ difficultyLabels[t.difficulty || 'medium'] }}</p>
                <p v-if="t.repeat_group_id" class="task-meta">{{ taskRepeatLabel(t) }}</p>
                <details v-if="t.detail" class="task-description"><summary>复习内容</summary><p>{{ t.detail }}</p></details>
                <TaskSources :task-id="t.id" :exam-id="t.exam_id" :analysis-id="t.analysis_id" :knowledge-point="t.knowledge_point" :source-ids="t.source_ids || []" @updated="Object.assign(t,$event)" />
                <div class="table-actions task-actions">
                  <el-button v-if="!t.is_done" link type="success" size="small" @click="onCheckin(t)">打卡</el-button>
                  <el-button v-else link size="small" @click="onUncheckin(t)">撤销</el-button>
                  <el-button link type="primary" size="small" @click="openTaskDialog(t, row)">编辑</el-button>
                  <el-button link type="primary" size="small" @click="openReminder('task', t.id)">提醒</el-button>
                  <el-button link type="danger" size="small" @click="onDeleteTask(t)">删除</el-button>
                  <el-button v-if="t.repeat_group_id" link type="danger" size="small" @click="onDeleteTaskSeries(t)">删除后续重复项</el-button>
                </div>
              </div>
            </div>
          </article>
        </div>
      </el-card>
    </template>

    <StudyCalendar v-else :tasks="tasks" :exams="exams" :today="getToday()" :busy="calendarMoving" :loading="loading" :feedback="calendarFeedback"
      @move="onCalendarMove" @edit="openTaskDialog" @edit-exam="openDialog" @create="createCalendarTask" @clear-feedback="calendarFeedback = {}" />
    <el-dialog :model-value="!!reviewExam" :title="`${reviewExam?.subject || ''} · 考前回顾`" width="680px" @close="reviewExam=null"><CourseReview v-if="reviewExam" :exam-id="reviewExam.id" /></el-dialog>

    <!-- 课程编辑对话框（含科目颜色 2.11） -->
    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑课程' : '添加课程'" width="460px" :before-close="examDraft.beforeClose">
      <p class="exam-lookup">
        <a href="http://zhjw.scu.edu.cn/login" target="_blank" rel="noopener noreferrer">前往四川大学教务系统查询考表 ↗</a>
        <span>登录后查看考试安排，再填写下方信息。</span>
      </p>
      <el-form ref="formRef" :model="form" :rules="rules" label-width="90px">
        <el-form-item label="科目" prop="subject">
          <el-select v-model="form.subject" filterable allow-create default-first-option placeholder="选择启用课程，或输入自建科目" style="width:100%" @change="selectCatalogCourse"><el-option v-for="course in courseOptions" :key="course.id" :label="course.code ? `${course.name}（${course.code}）` : course.name" :value="course.name" /></el-select>
        </el-form-item>
        <el-form-item label="考试日期" prop="exam_date">
          <el-date-picker v-model="form.exam_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" placeholder="选择日期" />
        </el-form-item>
        <el-form-item label="开始时刻"><el-time-picker v-model="form.exam_time" value-format="HH:mm" format="HH:mm" placeholder="选填，按北京时间" style="width:100%" /></el-form-item>
        <el-form-item label="地点" prop="location">
          <el-input v-model="form.location" placeholder="如：教三 101（选填）" />
        </el-form-item>
        <el-form-item label="时长" prop="duration_minutes">
          <el-input-number v-model="form.duration_minutes" :min="30" :max="300" :step="10" />
          <span class="unit">分钟</span>
        </el-form-item>
        <el-form-item label="科目颜色" prop="color">
          <div class="color-row">
            <button
              v-for="c in SUBJECT_PALETTE"
              :key="c.color"
              type="button"
              class="color-swatch"
              :class="{ active: form.color === c.color }"
              :style="{ background: c.color }"
              :title="c.color"
              @click="form.color = form.color === c.color ? '' : c.color"
            />
            <span class="color-hint">默认按科目名自动配色，选择后全站固定</span>
          </div>
        </el-form-item>
        <el-form-item label="备注" prop="note">
          <el-input v-model="form.note" placeholder="开卷/闭卷等（选填）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="examDraft.close">取消</el-button>
        <el-button type="primary" :loading="saving" @click="onSave">保存</el-button>
      </template>
    </el-dialog>

    <!-- 学习任务编辑对话框（2.6 编辑 / 2.5 添加复用，保存前 2.8 冲突检测） -->
    <el-dialog v-model="taskDialogVisible" :title="taskForm.id ? '编辑本次任务' : '添加任务'" width="min(640px, 94vw)" :close-on-click-modal="!taskSaving" :close-on-press-escape="!taskSaving" :before-close="taskDraft.beforeClose">
      <el-form ref="taskFormRef" :model="taskForm" :rules="taskRules" label-width="90px">
        <el-form-item label="所属科目" prop="exam_id">
          <el-select v-model="taskForm.exam_id" style="width: 100%" placeholder="选择科目">
            <el-option v-for="e in exams" :key="e.id" :value="e.id" :label="e.subject" />
          </el-select>
        </el-form-item>
        <el-form-item label="任务内容" prop="title">
          <el-input v-model="taskForm.title" placeholder="如：刷 2018 年真题一套" maxlength="100" />
        </el-form-item>
        <el-form-item label="计划日期" prop="plan_date">
          <el-date-picker v-model="taskForm.plan_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="预计时长" prop="estimated_minutes">
          <el-input-number v-model="taskForm.estimated_minutes" :min="1" :max="1440" :step="15" :disabled="taskForm.timed" />
          <span class="unit">{{ taskForm.timed ? '分钟，按时段自动计算' : '分钟' }}</span>
        </el-form-item>
        <el-form-item label="固定时段"><el-switch v-model="taskForm.timed" /><span class="hint">北京时间；不指定则保留为待安排</span></el-form-item>
        <div v-if="taskForm.timed" class="task-form-row">
          <el-form-item label="开始时间"><el-time-picker v-model="taskForm.start_time" format="HH:mm" value-format="HH:mm" placeholder="开始时间" style="width: 100%" /></el-form-item>
          <el-form-item label="结束时间"><el-time-picker v-model="taskForm.end_time" format="HH:mm" value-format="HH:mm" placeholder="结束时间" style="width: 100%" /></el-form-item>
        </div>
        <el-form-item label="复习地点"><el-input v-model="taskForm.location" placeholder="如：图书馆三楼" maxlength="120" /></el-form-item>
        <el-form-item label="难度"><el-radio-group v-model="taskForm.difficulty"><el-radio-button value="easy">简单</el-radio-button><el-radio-button value="medium">适中</el-radio-button><el-radio-button value="hard">较难</el-radio-button></el-radio-group></el-form-item>
        <el-form-item label="复习内容"><el-input v-model="taskForm.detail" type="textarea" :rows="3" maxlength="2000" show-word-limit placeholder="准备复习什么、使用哪些资料（选填）" /></el-form-item>
        <el-form-item label="知识点"><el-input v-model="taskForm.knowledge_point" maxlength="128" placeholder="填写分析中的知识点名称，供今日重点排序（选填）" /></el-form-item>
        <template v-if="!taskForm.id">
          <el-form-item label="重复"><el-select v-model="taskForm.repeat_rule"><el-option v-for="(label, key) in repeatLabels" :key="key" :label="label" :value="key" /></el-select></el-form-item>
          <el-form-item v-if="taskForm.repeat_rule !== 'none' && taskForm.repeat_rule !== 'custom'" label="重复截止"><el-date-picker v-model="taskForm.repeat_until" type="date" value-format="YYYY-MM-DD" :disabled-date="disabledRepeatDate" placeholder="不晚于考试日期" /></el-form-item>
          <el-form-item v-if="taskForm.repeat_rule === 'custom'" label="重复日期"><el-date-picker v-model="taskForm.repeat_dates" type="dates" value-format="YYYY-MM-DD" :disabled-date="disabledRepeatDate" placeholder="选择要复习的日期" /></el-form-item>
          <p v-if="taskForm.repeat_rule === 'weekdays'" class="plan-tip">工作日指周一至周五，不按节假日调休。</p>
        </template>
        <p v-else-if="taskForm.repeat_group_id" class="plan-tip">{{ taskRepeatLabel(taskForm) }}。本次编辑只影响这一项；改期或换科目后，本项会转为单次任务。</p>
        <el-form-item label="优先级" prop="priority">
          <el-radio-group v-model="taskForm.priority">
            <el-radio-button :value="1">高</el-radio-button>
            <el-radio-button :value="2">中</el-radio-button>
            <el-radio-button :value="3">低</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="taskSaving" @click="taskDraft.close">取消</el-button>
        <el-button type="primary" :loading="taskSaving" @click="onSaveTask">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="taskPreviewVisible" title="确认任务安排" width="min(720px, 94vw)" :close-on-click-modal="!taskSaving" :close-on-press-escape="!taskSaving">
      <template v-if="taskPreview">
        <p>{{ preparedTask?.id ? '修改本次任务' : `将创建 ${taskPreview.count} 项任务` }}，合计 {{ taskPreview.total_minutes }} 分钟。</p>
        <p class="plan-tip">{{ taskPreview.note }}</p>
        <el-alert v-if="taskPreview.overlaps?.length" type="error" :closable="false" :title="taskPreview.can_save ? '时段已有重叠：本次仅修改文字或科目，原时段保留' : '时段重叠：请返回修改日期或起止时间'">
          <p v-for="(overlap, index) in taskPreview.overlaps.slice(0, 10)" :key="index">{{ overlap.date }} · {{ describeOverlap(overlap) }}，重叠 {{ overlap.overlap_minutes }} 分钟</p>
          <p v-if="taskPreview.overlaps.length > 10">共 {{ taskPreview.overlaps.length }} 组重叠，已列出前 10 组。</p>
        </el-alert>
        <el-alert v-for="warning in taskPreview.warnings" :key="warning.date" type="warning" :closable="false" :title="`${warning.date} 共 ${warning.planned_minutes} 分钟，超过全科预算 ${warning.limit_minutes} 分钟`" />
        <el-table :data="taskPreview.items" max-height="300">
          <el-table-column prop="plan_date" label="日期" width="115" /><el-table-column label="时段" width="140"><template #default="{ row }">{{ taskTimeLabel(row) }}</template></el-table-column>
          <el-table-column prop="estimated_minutes" label="分钟" width="75" /><el-table-column prop="title" label="任务" min-width="170" /><el-table-column prop="location" label="地点" min-width="110" />
        </el-table>
      </template>
      <template #footer><el-button :disabled="taskSaving" @click="taskPreviewVisible = false">返回修改</el-button><el-button class="task-preview-confirm" type="primary" :disabled="taskPreview?.can_save === false" :loading="taskSaving" @click="commitPreparedTask">{{ taskPreview?.can_save === false ? '请先调整重叠时段' : taskPreview?.warnings?.length ? '确认保留超额安排' : preparedTask?.id ? '确认修改本次' : '确认创建' }}</el-button></template>
    </el-dialog>

    <!-- 倒推生成备考时间表（2.7） -->
    <el-dialog v-model="planDialogVisible" title="倒推生成备考时间表" width="420px">
      <p class="plan-tip">
        依据「<b>{{ planExam?.subject }}</b>」的考试日期（{{ planExam?.exam_date }}），从现在倒推到考试前一天，
        每天安排不超过设定时长的复习任务，越临近考试优先级越高。
      </p>
      <el-form label-width="110px">
        <el-form-item label="每天复习时长">
          <el-input-number v-model="planDailyMinutes" :min="30" :max="480" :step="30" />
          <span class="unit">分钟</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="planDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="planLoading" @click="onGeneratePlan">生成计划</el-button>
      </template>
    </el-dialog>

    <ReminderDialog v-model="reminderVisible" :kind="reminderKind" :target-id="reminderTarget" />
    <el-dialog v-model="icsPreviewVisible" title="确认日历导入" width="min(680px, 94vw)"
      :close-on-click-modal="!icsSaving" :close-on-press-escape="!icsSaving" :show-close="!icsSaving">
      <template v-if="icsPreview">
        <p>将新增 {{ icsPreview.count }} 项任务，跳过 {{ icsPreview.skipped }} 项重复或已取消事件。全科每日预算为 {{ icsPreview.daily_limit_minutes }} 分钟。</p>
        <el-alert :title="icsPreview.note" type="info" :closable="false" />
        <el-alert v-if="icsPreview.already_imported" title="这批事件已经导入，无需重复保存。" type="success" :closable="false" />
        <el-alert v-for="(conflict, i) in icsPreview.conflicts" :key="i" type="warning" :closable="false"
          :title="`${conflict.date}：${conflict.reason}${conflict.planned_minutes ? `（${conflict.planned_minutes}/${conflict.limit_minutes} 分钟）` : ''}`" :description="conflict.kind === 'time_overlap' ? describeOverlap(conflict) : ''" />
        <el-table :data="icsPreview.events" max-height="320" style="margin-top: 16px">
          <el-table-column prop="day" label="日期" width="115" />
          <el-table-column prop="title" label="任务" min-width="180" />
          <el-table-column label="时段" min-width="135"><template #default="{ row }">{{ taskTimeLabel(row) }}</template></el-table-column>
          <el-table-column prop="location" label="地点" min-width="110" />
          <el-table-column prop="minutes" label="分钟" width="80" />
        </el-table>
      </template>
      <template #footer>
        <el-button :disabled="icsSaving" @click="icsPreviewVisible = false">取消</el-button>
        <el-button type="primary" :loading="icsSaving"
          :disabled="!icsPreview || !!icsPreview.conflicts.length || icsPreview.already_imported" @click="onConfirmIcs">确认导入</el-button>
      </template>
    </el-dialog>
    <input ref="icsInputRef" type="file" accept=".ics,text/calendar" style="display: none" @change="onImportIcs" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useDialogDraft, usePendingWork, useActionLock, confirmAction } from '../composables/usePendingWork'
import { useRoute } from 'vue-router'
import ReminderDialog from '../components/ReminderDialog.vue'
import StudyCalendar from '../components/StudyCalendar.vue'
import TaskSources from '../components/TaskSources.vue'
import CourseReview from '../components/CourseReview.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { examApi, taskApi } from '../api'
import { USE_MOCK, getToday, mockStudySession } from '../mock/dashboard'
import { examColor, SUBJECT_PALETTE } from '../utils/subjectColor'
import { buildTaskPreview, difficultyLabels, mockTaskInstances, normalizeTask, repeatLabels, taskRepeatLabel, taskTimeLabel, timeDuration } from '../utils/taskDetails'
import { describeOverlap, findTaskOverlaps } from '../utils/taskConflicts'

import { applyMockCalendarMove, moveCandidate, previewCalendarMove } from '../utils/calendar.js'

const viewMode = ref('list')
const reviewExam = ref(null)
const route = useRoute(), examTable = ref()
const isMobile = ref(false)
const expandedExamIds = ref(new Set())
let mobileMq, onMobileChange
const toggleMobileExam = (id) => {
  const next = new Set(expandedExamIds.value)
  next.has(id) ? next.delete(id) : next.add(id)
  expandedExamIds.value = next
}
const onExamCommand = (cmd, row) => {
  if (cmd === 'plan') openPlanDialog(row)
  else if (cmd === 'review') reviewExam.value = row
  else if (cmd === 'ics') onPickIcs(row)
  else if (cmd === 'reminder') openReminder('exam', row.id)
  else if (cmd === 'delete') onDelete(row)
}
const reminderVisible = ref(false), reminderKind = ref('exam'), reminderTarget = ref(null)
function openReminder(kind, id) { reminderKind.value = kind; reminderTarget.value = id; reminderVisible.value = true }
async function revealTarget() {
  const id = route.query.exam ? Number(route.query.exam) : tasks.value.find(t => t.id === Number(route.query.task))?.exam_id
  const row = exams.value.find(e => e.id === id)
  if (row) {
    viewMode.value = 'list'
    await nextTick()
    if (isMobile.value) {
      const next = new Set(expandedExamIds.value)
      next.add(row.id)
      expandedExamIds.value = next
    } else {
      examTable.value?.toggleRowExpansion(row, true)
      examTable.value?.setCurrentRow(row)
    }
  }
}
watch(() => route.fullPath, revealTarget)
const exams = ref([])
const tasks = ref([])
const upcomingOverlaps = computed(() => findTaskOverlaps(tasks.value.filter(t => t.plan_date >= getToday()), null, exams.value))
const loading = ref(false)
const exporting = ref(false)
const dialogVisible = ref(false)
const saving = ref(false)
const formRef = ref()

// 2.4 筛选条件
const filter = reactive({ subject: '', range: null })
const filteredExams = computed(() => exams.value.filter(exam => (!filter.subject || exam.subject.toLowerCase().includes(filter.subject.trim().toLowerCase())) &&
  (!filter.range?.length || (exam.exam_date >= filter.range[0] && exam.exam_date <= filter.range[1]))))

const emptyForm = () => ({
  id: null,
  subject: '',
  exam_date: '',
  exam_time: null,
  location: '',
  duration_minutes: 120,
  note: '',
  color: '',
})
const form = reactive(emptyForm())
const courseOptions=ref([])
const selectCatalogCourse=name=>{
  const course=courseOptions.value.find(c=>c.name===name)
  if(course && !form.id && !form.color) form.color=course.color || ''
}
const examDraft = useDialogDraft(form,dialogVisible,saving,'课程信息')
const examAction = useActionLock('课程或任务操作')
const rules = {
  subject: [{ required: true, message: '请输入科目', trigger: 'blur' }],
  exam_date: [{ required: true, message: '请选择考试日期', trigger: 'change' }],
}

const load = async () => {
  loading.value = true
  try {
    // mock 模式下展示本地演示数据；真实模式下走接口（含筛选参数）
    if (USE_MOCK) {
      exams.value = structuredClone(mockStudySession.exams)
    } else {
      const [listed,options]=await Promise.all([examApi.list(),examApi.courseOptions()])
      exams.value=listed;courseOptions.value=options
    }
    await loadTasks()
    await revealTarget()
  } finally {
    loading.value = false
  }
}

const loadTasks = async () => {
  if (USE_MOCK) {
    tasks.value = structuredClone(mockStudySession.tasks)
    return
  }
  tasks.value = await taskApi.list()
}

const resetFilter = () => {
  filter.subject = ''
  filter.range = null
  load()
}

const openDialog = (row) => {
  Object.assign(form, emptyForm(), row ? { ...row } : {})
  dialogVisible.value = true
}

const onSave = async () => {
  if(saving.value) return
  await formRef.value.validate()
  saving.value = true
  try {
    if (USE_MOCK) {
      // mock 模式下仅改本地列表
      if (form.id) {
        const i = exams.value.findIndex((e) => e.id === form.id)
        if (i >= 0) exams.value[i] = { ...exams.value[i], ...form }
        ElMessage.success('修改成功')
      } else {
        exams.value.unshift({ ...form, id: Date.now(), days_left: null, progress: 0 })
        ElMessage.success('添加成功')
      }
      dialogVisible.value = false
      return
    }
    if (form.id) {
      await examApi.update(form.id, form)
      ElMessage.success('修改成功')
    } else {
      await examApi.create(form)
      ElMessage.success('添加成功')
    }
    dialogVisible.value = false
    load()
  } finally {
    saving.value = false
  }
}

const onDelete = async (row) => {
  return examAction.run(async () => {
  await ElMessageBox.confirm(
    `确定删除「${row.subject}」吗？相关任务、分析、自测和提醒将被删除；资料保留并转为未分类，专注时长保留在历史统计中。`,
    '删除确认',
    { type: 'warning' },
  )
  if (USE_MOCK) {
    const i = exams.value.findIndex((e) => e.id === row.id)
    if (i >= 0) exams.value.splice(i, 1)
    ElMessage.success('已删除')
    return
  }
  await examApi.remove(row.id)
  ElMessage.success('已删除')
  load()
  })
}

// ==================== 学习任务：添加（2.5 复用）/ 编辑（2.6）/ 冲突检测（2.8） ====================
const taskDialogVisible = ref(false)
const taskSaving = ref(false)
const taskFormRef = ref()
const taskForm = reactive({ id: null, exam_id: null, title: '', plan_date: '', estimated_minutes: 60, priority: 2, timed: false, start_time: null, end_time: null, location: '', difficulty: 'medium', detail: '', repeat_rule: 'none', repeat_until: null, repeat_group_id: null })
const taskDraft = useDialogDraft(taskForm,taskDialogVisible,taskSaving,'任务信息')
const taskPreviewVisible = ref(false), taskPreview = ref(null), preparedTask = ref(null)
const disabledRepeatDate = day => {
  const value = `${day.getFullYear()}-${String(day.getMonth()+1).padStart(2,'0')}-${String(day.getDate()).padStart(2,'0')}`
  const exam = exams.value.find(e => e.id === taskForm.exam_id)
  return (taskForm.plan_date && value < taskForm.plan_date) || (exam && value > exam.exam_date)
}
watch(() => [taskForm.timed, taskForm.start_time, taskForm.end_time], () => {
  if (!taskForm.timed) return
  try { const minutes = timeDuration(taskForm.start_time, taskForm.end_time); if (minutes) taskForm.estimated_minutes = minutes } catch { /* 保存时显示具体校验原因 */ }
})
const taskRules = {
  exam_id: [{ required: true, message: '请选择科目', trigger: 'change' }],
  title: [{ required: true, message: '请输入任务内容', trigger: 'blur' }],
  plan_date: [{ required: true, message: '请选择计划日期', trigger: 'change' }],
}

const tasksOf = (examId) => tasks.value.filter((t) => t.exam_id === examId)

const openTaskDialog = (task, exam) => {
  taskPreview.value = null; preparedTask.value = null; taskPreviewVisible.value = false
  Object.assign(taskForm, {
    repeat_dates: [], knowledge_point: task?.knowledge_point || '',
    id: task?.id || null,
    exam_id: task?.exam_id || exam?.id || exams.value[0]?.id || null,
    title: task?.title || '',
    plan_date: task?.plan_date || '',
    estimated_minutes: task?.estimated_minutes || 60,
    priority: task?.priority || 2,
    timed: !!task?.start_time, start_time: task?.start_time || null, end_time: task?.end_time || null,
    location: task?.location || '', difficulty: task?.difficulty || 'medium', detail: task?.detail || '',
    repeat_rule: task?.repeat_rule || 'none', repeat_until: task?.repeat_until || null, repeat_group_id: task?.repeat_group_id || null,
  })
  taskDialogVisible.value = true
}

const onSaveTask = async () => {
  if (taskSaving.value || !(await taskFormRef.value.validate().catch(() => false))) return
  taskSaving.value = true
  try {
    const payload = normalizeTask({ exam_id: taskForm.exam_id, title: taskForm.title, plan_date: taskForm.plan_date,
      estimated_minutes: taskForm.estimated_minutes, priority: taskForm.priority,
      start_time: taskForm.timed ? taskForm.start_time : null, end_time: taskForm.timed ? taskForm.end_time : null,
      location: taskForm.location, difficulty: taskForm.difficulty, detail: taskForm.detail, knowledge_point: taskForm.knowledge_point || '',
      repeat_rule: taskForm.id ? 'none' : taskForm.repeat_rule,
      repeat_dates: taskForm.id || taskForm.repeat_rule !== 'custom' ? [] : taskForm.repeat_dates,
      repeat_until: taskForm.id || taskForm.repeat_rule === 'none' ? null : taskForm.repeat_until })
    if (taskForm.timed && !payload.start_time) throw new Error('请填写完整的开始和结束时间')
    const preview = USE_MOCK ? buildTaskPreview(payload, tasks.value, exams.value, mockStudySession.daily_minutes, taskForm.id)
      : await taskApi.preview({ ...payload, exclude_task_id: taskForm.id || null })
    preparedTask.value = { id: taskForm.id, payload }
    taskPreview.value = preview
    if (payload.repeat_rule !== 'none' || preview.warnings.length || preview.overlaps?.length) taskPreviewVisible.value = true
    else { taskSaving.value = false; await commitPreparedTask() }
  } catch (error) {
    if (!error?.response) ElMessage.error(error.message || '任务校验失败')
  } finally {
    taskSaving.value = false
  }
}

const commitPreparedTask = async () => {
  if (taskSaving.value || !preparedTask.value || taskPreview.value?.can_save === false) return
  taskSaving.value = true
  try {
    const { id } = preparedTask.value
    const payload = { ...preparedTask.value.payload }
    let count = taskPreview.value.count
    if (id) { delete payload.repeat_rule; delete payload.repeat_until; delete payload.repeat_dates }
    if (USE_MOCK) {
      const latest = buildTaskPreview(preparedTask.value.payload, tasks.value, exams.value, mockStudySession.daily_minutes, id)
      if (!latest.can_save) { taskPreview.value = latest; taskPreviewVisible.value = true; throw new Error('日程已变化，请先处理时段重叠') }
      if (id) {
        const index = tasks.value.findIndex(t => t.id === id)
        if (index < 0) throw new Error('任务已变化，请关闭后重新打开')
        const original = tasks.value[index]
        const changedDateOrExam = original.exam_id !== payload.exam_id || original.plan_date !== payload.plan_date
        tasks.value[index] = { ...original, ...payload, ...(changedDateOrExam ? { repeat_group_id: null, repeat_rule: 'none', repeat_until: null } : {}) }
      } else tasks.value.push(...mockTaskInstances(taskPreview.value, tasks.value, crypto.randomUUID().replaceAll('-', '')))
    } else if (id) await taskApi.update(id, payload)
    else count = (await taskApi.create(payload)).created_count || 1
    ElMessage.success(id ? '本次任务已更新' : `已创建 ${count} 项任务`)
    taskPreviewVisible.value = false
    taskDialogVisible.value = false
    preparedTask.value = null
    if (!USE_MOCK) await loadTasks()
  } catch (error) {
    const overlaps = error?.response?.data?.detail?.overlaps
    if (overlaps?.length && taskPreview.value) {
      taskPreview.value = { ...taskPreview.value, overlaps, can_save: false }
      taskPreviewVisible.value = true
    }
    if (!error?.response) ElMessage.error(error.message || '保存失败')
  } finally { taskSaving.value = false }
}

const onCheckin = async (t) => {
  return examAction.run(async () => {
  if (!USE_MOCK) await taskApi.checkin(t.id)
  t.is_done = true
  if (USE_MOCK) t.done_at = `${getToday()}T12:00:00`
  ElMessage.success('已完成，继续保持！')
  })
}

const onUncheckin = async (t) => {
  return examAction.run(async () => {
  if (!USE_MOCK) await taskApi.uncheckin(t.id)
  t.is_done = false
  if (USE_MOCK) t.done_at = null
  })
}

const onDeleteTask = async (t) => {
  return examAction.run(async () => {
  try { await ElMessageBox.confirm(`确定只删除本次任务「${t.title}」吗？`, '删除确认', { type: 'warning' }) } catch { return }
  if (!USE_MOCK) await taskApi.remove(t.id)
  tasks.value = tasks.value.filter((x) => x.id !== t.id)
  ElMessage.success('已删除')
  })
}

const onDeleteTaskSeries = async task => {
  return examAction.run(async () => {
  try { await ElMessageBox.confirm(`删除「${task.title}」从 ${task.plan_date} 起尚未完成的重复任务？已完成记录和更早日期会保留。`, '删除后续重复项', { type: 'warning' }) } catch { return }
  if (USE_MOCK) tasks.value = tasks.value.filter(t => t.repeat_group_id !== task.repeat_group_id || t.is_done || t.plan_date < task.plan_date)
  else { await taskApi.removeSeries(task.id); await loadTasks() }
  ElMessage.success('后续未完成重复项已删除')
  })
}

// ==================== 倒推生成备考时间表（2.7） ====================
const planDialogVisible = ref(false)
const planLoading = ref(false)
const planExam = ref(null)
const planDailyMinutes = ref(120)

const openPlanDialog = (row) => {
  planExam.value = row
  planDailyMinutes.value = 120
  planDialogVisible.value = true
}

const onGeneratePlan = async () => {
  return examAction.run(async () => {
  if(planLoading.value || !await confirmAction('生成倒推计划会替换本科尚未完成且未定时的AI任务，并按全科预算统筹安排。手动任务、固定时段和已完成记录保留。确认生成？','确认生成计划',{confirmButtonText:'确认生成',cancelButtonText:'取消'})) return
  if (USE_MOCK) {
    ElMessage.info('演示模式：倒推计划需联调真实后端（LLM_MOCK=true 即可演示）')
    planDialogVisible.value = false
    return
  }
  planLoading.value = true
  try {
    const res = await examApi.generateSchedule(planExam.value.id, { daily_minutes: planDailyMinutes.value })
    planDialogVisible.value = false
    if (res.conflicts?.length) {
      const lines = res.conflicts
        .slice(0, 5)
        .map((c) => `${c.date}：已有 ${c.existing_minutes} 分钟 + 新排 ${c.planned_minutes - c.existing_minutes} 分钟`)
        .join('\n')
      await ElMessageBox.alert(
        `已生成 ${res.created} 天复习计划（共约 ${Math.round(res.total_minutes / 60)} 小时）。以下日期与现有日程冲突，请到列表中手动调整：\n${lines}`,
        '生成完成，部分日期有冲突',
        { type: 'warning', customStyle: { whiteSpace: 'pre-line' } },
      )
    } else {
      ElMessage.success(`已生成 ${res.created} 天复习计划（共约 ${Math.round(res.total_minutes / 60)} 小时），展开科目行查看`)
    }
    loadTasks()
  } finally {
    planLoading.value = false
  }
  })
}

// ==================== ICS 导入（2.12）/ 导出（2.13） ====================
const icsInputRef = ref()
const icsPreview = ref(null)
const icsPreviewVisible = ref(false)
const icsSaving = ref(false)
let icsExamId = null

const onPickIcs = (row) => {
  icsExamId = row.id
  icsInputRef.value.value = ''
  icsInputRef.value.click()
}

const onImportIcs = async (ev) => {
  const file = ev.target.files?.[0]
  if (!file) return
  if (USE_MOCK) {
    ElMessage.info('演示模式：ICS 导入需联调真实后端')
    return
  }
  const fd = new FormData()
  fd.append('file', file)
  fd.append('exam_id', String(icsExamId))
  loading.value = true
  try {
    icsPreview.value = await examApi.importIcs(fd)
    icsPreviewVisible.value = true
  } finally {
    loading.value = false
  }
}

const onConfirmIcs = async () => {
  if (icsSaving.value || !icsPreview.value || icsPreview.value.conflicts.length || icsPreview.value.already_imported) return
  icsSaving.value = true
  try {
    const result = await examApi.confirmIcs(icsPreview.value.preview_token)
    icsPreviewVisible.value = false
    ElMessage.success(result.already_imported ? '这批任务已经导入' : `已导入 ${result.imported} 项任务`)
    await loadTasks()
  } finally {
    icsSaving.value = false
  }
}

const onExportIcs = async () => {
  if (USE_MOCK) {
    ElMessage.info('演示模式：ICS 导出需联调真实后端')
    return
  }
  exporting.value = true
  try {
    const blob = await examApi.exportIcs()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'fmzh_备考日历.ics'
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已导出备考日历（考试 + 任务），可导入手机/电脑日历')
  } finally {
    exporting.value = false
  }
}

// ==================== 日历单项移动（2.9） ====================
const calendarMoving = ref(false), calendarFeedback = ref({})
usePendingWork(() => ({busy:[planLoading.value && '倒推计划生成',icsSaving.value && '日历导入',calendarMoving.value && '日历移动'].filter(Boolean)}))
const createCalendarTask = (day, examId) => {
  openTaskDialog(null, exams.value.find(e => e.id === examId) || exams.value[0])
  taskForm.plan_date = day
}
const onCalendarMove = async proposal => {
  if (calendarMoving.value) return
  calendarMoving.value = true
  calendarFeedback.value = {}
  const task = tasks.value.find(t => t.id === proposal.task_id)
  let writeAttempted = false
  try {
    if (!task) throw new Error('任务已变化，请刷新后重试')
    moveCandidate(task, proposal) // 本地检查分钟边界，最终以服务端快照和重验为准。
    const { task_id, ...request } = proposal
    const preview = USE_MOCK ? previewCalendarMove(task, proposal, tasks.value, exams.value, mockStudySession.daily_minutes)
      : await taskApi.previewMove(task_id, request)
    if (!preview.can_save) throw new Error('未移动，时段重叠：' + preview.overlaps.slice(0, 4).map(describeOverlap).join('；'))
    let allowOverBudget = false
    if (preview.changed && preview.budget_exceeded) {
      await ElMessageBox.confirm(`${request.plan_date} 全科共 ${preview.planned_minutes} 分钟，超过日预算 ${preview.limit_minutes} 分钟。确认保留这次超额安排？`, '核对日预算', { confirmButtonText: '确认保留超额安排', cancelButtonText: '取消移动', type: 'warning' })
      allowOverBudget = true
    }
    writeAttempted = !USE_MOCK
    const updated = USE_MOCK ? applyMockCalendarMove(task, proposal, tasks.value, exams.value, mockStudySession.daily_minutes, allowOverBudget)
      : await taskApi.move(task_id, { ...request, allow_over_budget: allowOverBudget })
    const current = tasks.value.find(t => t.id === task_id)
    if (current) Object.assign(current, updated)
    calendarFeedback.value = { status: 'success', task_id, message: `已保存：${updated.title}，${updated.plan_date} · ${taskTimeLabel(updated)}，保留 ${updated.estimated_minutes} 分钟。` }
  } catch (error) {
    if (error === 'cancel' || error === 'close') { calendarFeedback.value = { status: 'info', message: '已取消移动，保留原安排。' }; return }
    const detail = error?.response?.data?.detail
    let message = detail?.message || (typeof detail === 'string' ? detail : error?.message) || '未能确认移动结果，请刷新核对'
    if (writeAttempted && !error?.response) message = '连接中断，未能确认移动结果，请刷新核对'
    if (detail?.overlaps?.length) message += '：' + detail.overlaps.slice(0, 4).map(describeOverlap).join('；')
    calendarFeedback.value = { status: 'error', message }
    if (!USE_MOCK && (error?.response || writeAttempted)) await loadTasks().catch(() => {})
  } finally { calendarMoving.value = false }
}

watch(tasks, value=>{if(USE_MOCK)mockStudySession.tasks=JSON.parse(JSON.stringify(value))},{deep:true,flush:'sync'})
watch(exams, value=>{if(USE_MOCK)mockStudySession.exams=JSON.parse(JSON.stringify(value))},{deep:true,flush:'sync'})

onMounted(() => {
  mobileMq = window.matchMedia('(max-width: 768px)')
  onMobileChange = (e) => { isMobile.value = e.matches }
  isMobile.value = mobileMq.matches
  mobileMq.addEventListener('change', onMobileChange)
  load()
})
onBeforeUnmount(() => mobileMq?.removeEventListener('change', onMobileChange))
</script>

<style scoped>
.exam-lookup { display: flex; flex-direction: column; gap: 4px; margin: 0 0 18px; font-size: 13px; line-height: 1.7; color: var(--text-low); }
.exam-lookup a { width: fit-content; max-width: 100%; color: var(--coral-deep); text-underline-offset: 3px; }
.exam-lookup a:focus-visible { outline: 2px solid var(--coral-deep); outline-offset: 3px; }
.overlap-banner { margin-bottom: 16px; }
.overlap-banner p { margin: 6px 0; overflow-wrap: anywhere; }
.task-preview-confirm.is-disabled { opacity: 0.5; }
.task-meta { margin: 5px 0; color: var(--text-low); font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }
.task-description { margin-top: 6px; font-size: 12px; }
.task-description summary { cursor: pointer; color: var(--text-low); }
.task-description p { white-space: pre-wrap; overflow-wrap: anywhere; }
.task-form-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
@media (max-width: 600px) { .task-form-row { grid-template-columns: 1fr; } }
.page-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.page-head h2 {
  color: var(--text-hi);
}
.head-sub {
  flex: 1;
  font-size: 13px;
  color: var(--text-low);
}
.view-switch {
  margin-right: 4px;
}
.filter-card {
  margin-bottom: 14px;
}
.filter-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.filter-subject {
  width: 200px;
}
.filter-range {
  width: 260px;
}
.table-actions {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}
.table-actions.task-actions {
  flex-wrap: wrap;
  row-gap: 4px;
  white-space: normal;
}
.table-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.more-action-btn {
  display: inline-flex;
  align-items: center;
}
.danger-item {
  color: var(--red, #c2472f);
}
.exam-mobile-list {
  display: grid;
  gap: 12px;
}
.exam-mobile-card {
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--bg-page);
}
.exam-mobile-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  flex-wrap: wrap;
}
.exam-mobile-title {
  display: inline-flex;
  align-items: center;
  font-size: 15px;
  color: var(--text-hi);
}
.exam-mobile-date {
  font-size: 12px;
  font-family: var(--font-num);
  color: var(--coral-deep);
}
.exam-mobile-meta {
  margin: 8px 0 10px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-low);
  overflow-wrap: anywhere;
}
.exam-mobile-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}
.exam-mobile-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.mobile-task-panel {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--line-strong);
}
.mobile-task-empty {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--text-low);
}
.mobile-task-item {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
}
.mobile-task-item:last-child {
  border-bottom: 0;
  padding-bottom: 0;
}
.mobile-task-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  flex-wrap: wrap;
}
.mobile-task-tags {
  display: inline-flex;
  gap: 6px;
}
.subject-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  margin-right: 8px;
  border: 1.5px solid var(--ink-1);
  vertical-align: middle;
}
.task-panel {
  padding: 4px 12px 8px;
}
.task-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.unit {
  margin-left: 8px;
  color: var(--text-low);
  font-size: 13px;
}
.color-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.color-swatch {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 1.5px solid var(--ink-1);
  cursor: pointer;
  padding: 0;
  transition: transform 0.12s;
}
.color-swatch:hover {
  transform: scale(1.12);
}
.color-swatch.active {
  box-shadow: 2px 2px 0 var(--ink-1);
  outline: 2px solid var(--bg-card);
  outline-offset: -5px;
}
.color-hint {
  font-size: 12px;
  color: var(--text-low);
}
.plan-tip {
  font-size: 13px;
  color: var(--text-mid);
  margin: 0 0 14px;
  line-height: 1.7;
}

@media (max-width: 800px) { .page-head { flex-wrap: wrap; } .head-sub { flex-basis: 100%; order: 10; } }
@media (max-width: 680px) { .filter-subject, .filter-range { width: 100%; } }
</style>
