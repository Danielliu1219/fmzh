"""AI 接口（项目核心流程）

第一次调用：自然语言 -> 固定 JSON 用户画像（/profile）
第二次调用：画像 + 资料文本 -> 复习分析（/analyze）

LLM_MOCK=true 时使用 prompts.py 中的 Mock 实现，无需 API Key。
"""
from ..services.pressure import beijing_day
import copy
import json
import logging
import math
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from fractions import Fraction
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.models import (
    Analysis,
    Collection,
    Exam,
    Material,
    QaConversation,
    QaMessage,
    Task,
    User,
    UserProfile,
)
from ..schemas.schemas import (
    AnalysisOut,
    AnalysisResult,
    GeneratedAnalysis,
    AnalyzeRequest,
    MindmapOut,
    MasteryOut,
    PlanItem,
    ProfileOut,
    ProfileRequest,
    ProfileComplete,
    QaAskIn,
    QaConversationCreate,
    QaConversationOut,
    QaMessageOut,
    QuestionTypeStat,
    ReplanIn,
    ReplanOut,
    WeightChange,
    EvidenceRequest,
    EvidenceOut,
)
from ..services import prompts
from ..services.llm_client import LLMError, chat_json, chat_text, retry_once
from ..services.material_weight import default_weight_for
from ..services.plan_service import create_tasks_from_plan
from ..services.study_planner import daily_budget
from ..services.task_conflicts import lock_schedule
from ..services.planning_inputs import signature as input_signature, values as input_values
from ..services.quizzes import public_analysis, prepare_questions
from ..services.score_targets import band_strategy, band_text
from ..services.recommendation_strategy import apply_strategy, strategy_context
from ..services.study_cards import build_cards, build_mindmap
from ..services.source_evidence import attach_references, references_for, excerpt_for, item_title
from ..services.study_sources import build_context, attach_study_sources, material_units, display_analysis
from ..utils.security import get_current_user
from ..services.model_usage import metered, reserve_call

router = APIRouter()
logger = logging.getLogger('uvicorn.error.ai')

# 画像必填字段：缺任何一个都需要前端提示补全
PROFILE_REQUIRED = ["target", "learning_status", "available_days", "daily_hours"]
TARGETS = {"pass", "medium", "high"}
STATUSES = {"weak", "medium", "good"}

# 每次拼给大模型的资料文本上限：单份 6000 字、总计 30000 字
PER_MATERIAL_LIMIT = 6000
TOTAL_MATERIALS_LIMIT = 30000

def _append_once(text: str, addition: str) -> str:
    """追加说明，已包含则不重复追加"""
    text = (text or "").strip()
    if not addition or addition in text:
        return text
    return f"{text}；{addition}" if text else addition


def _with_basis(text: str, source: str) -> str:
    """用例 4.13：确保每条推荐都显式写出依据来源"""
    text = (text or "").strip()
    if "依据来源" in text:
        return text
    source = (source or "").strip()
    if not source:
        return _append_once(text, "依据来源：所上传复习资料")
    return _append_once(text, f"依据来源：{source}")


def ensure_recommendation_basis(result: AnalysisResult) -> None:
    """用例 4.13：知识点推荐理由与考点判断依据都补上明确的依据来源"""
    for kp in result.knowledge_points:
        kp.recommend_reason = _with_basis(kp.recommend_reason, kp.source)
    for focus in result.exam_focus:
        focus.basis = _with_basis(focus.basis, focus.source)


# 从考点描述推断题型的兜底关键词（用例 4.7）
QUESTION_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "选择题": ("选择",),
    "填空题": ("填空",),
    "计算题": ("计算",),
    "证明题": ("证明",),
    "应用题": ("应用",),
    "简答题": ("简答", "论述", "问答"),
    "综合题": ("综合",),
}


def derive_question_types(result: AnalysisResult) -> None:
    """大模型未给出题型分布时，从考点描述推断一个保守分布"""
    counts: dict[str, int] = {}
    for focus in result.exam_focus:
        text = f"{focus.content}{focus.basis}"
        weight = focus.frequency if focus.frequency > 0 else 1
        # 一条考点只归入最先匹配到的题型，避免「导数应用」同时算进计算题和应用题
        for question_type, keywords in QUESTION_TYPE_KEYWORDS.items():
            if any(keyword in text for keyword in keywords):
                counts[question_type] = counts.get(question_type, 0) + weight
                break
    total = sum(counts.values())
    if not total:
        return
    result.question_types = [
        QuestionTypeStat(
            type=question_type,
            count=count,
            frequency=round(count / total, 2),
            basis="根据分析中的考点描述推断",
            source="分析结果",
        )
        for question_type, count in sorted(
            counts.items(), key=lambda item: item[1], reverse=True
        )
    ]


def ensure_question_type_analysis(result: AnalysisResult) -> None:
    """用例 4.7：保证题型分布存在，并把高频考点排在前面"""
    if not result.question_types:
        derive_question_types(result)
    # 出现次数多的在前；同次数时必考优先
    result.exam_focus.sort(key=lambda f: (f.frequency, f.level == "must"), reverse=True)


def _get_own_exam(db: Session, user: User, exam_id: int) -> Exam:
    exam = db.query(Exam).filter(Exam.id == exam_id, Exam.user_id == user.id).first()
    if exam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="考试不存在")
    return exam


def normalize_profile(data: dict) -> dict:
    """把大模型返回的画像数据归一化：过滤非法枚举、补默认值、计算缺失字段"""
    data = data or {}

    def pick(value, allowed):
        return value if isinstance(value,str) and value in allowed else None

    weak_chapters = data.get("weak_chapters")
    weak_chapters = [str(x) for x in weak_chapters][:20] if isinstance(weak_chapters, list) else []

    output_need = data.get("output_need")
    default_need = ["知识点权重", "复习计划", "自测题"]
    output_need = [str(x) for x in output_need] if isinstance(output_need, list) and output_need else default_need

    available_days = data.get("available_days")
    available_days = int(available_days) if isinstance(available_days, (int, float)) and not isinstance(available_days, bool) else None
    if available_days is not None and not 0<available_days<=2147483647:
        available_days = None

    daily_hours = data.get("daily_hours")
    daily_hours = float(daily_hours) if isinstance(daily_hours, (int, float)) and not isinstance(daily_hours, bool) else None
    if daily_hours is not None and not 0<daily_hours<=24:
        daily_hours = None

    profile = {
        "target": pick(data.get("target"), TARGETS),
        "learning_status": pick(data.get("learning_status"), STATUSES),
        "available_days": available_days,
        "daily_hours": daily_hours,
        "weak_chapters": weak_chapters,
        "output_need": output_need,
    }
    profile["missing_fields"] = [f for f in PROFILE_REQUIRED if profile[f] is None]
    return profile


def _profile_to_text(profile: UserProfile) -> str:
    """画像 -> 给第二次调用用的文本描述"""
    target_map = {"pass": "保及格", "medium": "稳中等", "high": "冲高分"}
    status_map = {"weak": "基础薄弱", "medium": "基础一般", "good": "基础良好"}
    return (
        f"备考目标：{band_text(profile.target_band) or target_map.get(profile.target, '未填写')}；"
        f"基础水平：{status_map.get(profile.learning_status, '未填写')}；"
        f"剩余天数：{profile.available_days} 天；"
        f"每天可投入：{profile.daily_hours} 小时；"
        f"薄弱章节：{'、'.join(json.loads(profile.weak_chapters or '[]')) or '无'}；"
        f"期望输出：{'、'.join(json.loads(profile.output_need or '[]'))}；"
        f"用户补充描述（目标以以上分数区间为准）：{(profile.raw_text or '')[:3000]}"
    )


def _build_materials_text(materials: list[Material]) -> str:
    return build_context(materials, PER_MATERIAL_LIMIT, TOTAL_MATERIALS_LIMIT)


@router.post("/profile", response_model=ProfileOut, summary="第一次调用：自然语言 -> 用户画像（不完整时返回缺失字段）")
@metered
def create_profile(
    payload: ProfileRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    request: Request = None,
):
    user_id, auth_key = user.id, user.auth_key
    lock_schedule(db, user_id, auth_key=auth_key)
    exam = _get_own_exam(db, user, payload.exam_id)
    if not payload.raw_text.strip() and not (payload.supplement or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="请填写学习状态描述或补全内容"
        )

    # 取该科目最新画像：补全时在原文基础上追加，覆盖更新
    profile = (
        db.query(UserProfile)
        .filter(UserProfile.user_id == user.id, UserProfile.exam_id == payload.exam_id)
        .order_by(UserProfile.id.desc())
        .first()
    )
    # 新描述优先；没传新描述时沿用已保存的描述；补全内容永远追加在末尾
    raw_text = payload.raw_text.strip() or (profile.raw_text if profile else '')
    if payload.supplement and payload.supplement.strip():
        raw_text = f"{raw_text}\n补充说明：{payload.supplement.strip()}"
    subject = exam.subject
    before = input_signature(db, user_id, payload.exam_id)
    db.rollback()  # 仅短暂锁定输入快照，等待模型时释放数据库写锁。
    try:
        if settings.LLM_MOCK:
            reserve_call()
            data = prompts.mock_extract_profile(raw_text)
        else:
            data = retry_once(chat_json,
                prompts.PROFILE_SYSTEM_PROMPT,
                prompts.build_profile_user_prompt(subject, raw_text),
            )
    except LLMError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    data = normalize_profile(data)
    lock_schedule(db, user_id, auth_key=auth_key)
    if input_signature(db, user_id, payload.exam_id) != before:
        db.rollback()
        raise HTTPException(409, '考试或学习画像已变化，请重新提取画像')
    profile = db.query(UserProfile).filter(UserProfile.user_id == user_id, UserProfile.exam_id == payload.exam_id).order_by(UserProfile.id.desc()).first()
    if profile is None:
        profile = UserProfile(user_id=user_id, exam_id=payload.exam_id)
        db.add(profile)
    profile.raw_text = raw_text
    # 滑条选中的区间为明确目标，不让模型将其重新猜回另一档。
    if payload.target_band:
        profile.target_band = payload.target_band
    elif payload.raw_text.strip():
        profile.target_band = None  # 旧客户端重填自然语言时，不沿用上一份明确目标。
    if profile.target_band:
        data["target"] = band_strategy(profile.target_band)
        data["missing_fields"] = [f for f in data["missing_fields"] if f != "target"]
    profile.target = data["target"]
    profile.learning_status = data["learning_status"]
    profile.available_days = data["available_days"]
    profile.daily_hours = data["daily_hours"]
    profile.weak_chapters = json.dumps(data["weak_chapters"], ensure_ascii=False)
    profile.output_need = json.dumps(data["output_need"], ensure_ascii=False)
    profile.is_complete = not data["missing_fields"]
    profile.missing_fields = json.dumps(data["missing_fields"], ensure_ascii=False)
    db.commit()

    if request is not None: request.state.audit_target = profile.id
    return ProfileOut(
        exam_id=payload.exam_id,
        raw_text=raw_text,
        target=profile.target,
        target_band=profile.target_band,
        learning_status=profile.learning_status,
        available_days=profile.available_days,
        daily_hours=profile.daily_hours,
        weak_chapters=data["weak_chapters"],
        output_need=data["output_need"],
        is_complete=profile.is_complete,
        missing_fields=data["missing_fields"],
    )


@router.post('/profile/complete', response_model=ProfileOut, summary='直接保存手动补全字段，不调用大模型')
def complete_profile(payload: ProfileComplete, user: User = Depends(get_current_user), db: Session = Depends(get_db), request: Request = None):
    lock_schedule(db, user.id, auth_key=user.auth_key)
    _get_own_exam(db, user, payload.exam_id)
    profile = db.query(UserProfile).filter(UserProfile.user_id == user.id, UserProfile.exam_id == payload.exam_id).order_by(UserProfile.id.desc()).first()
    if profile is None:
        raise HTTPException(400, '请先提取学习画像，再补全缺失字段')
    if payload.target_band is not None:
        profile.target_band = payload.target_band
        profile.target = band_strategy(payload.target_band)
    for field in ('learning_status', 'available_days', 'daily_hours'):
        value = getattr(payload, field)
        if value is not None:
            setattr(profile, field, value)
    missing = [field for field in PROFILE_REQUIRED if getattr(profile, field) is None]
    profile.is_complete = not missing
    profile.missing_fields = json.dumps(missing, ensure_ascii=False)
    db.commit()
    if request is not None:
        request.state.audit_target = profile.id
    return saved_profile(payload.exam_id, user, db)


@router.get("/profile/{exam_id}", response_model=Optional[ProfileOut], summary="读取本科已保存画像，供重新描述与调整目标")
def saved_profile(exam_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db), allow_empty: bool = False):
    _get_own_exam(db, user, exam_id)
    profile = db.query(UserProfile).filter(UserProfile.user_id == user.id, UserProfile.exam_id == exam_id).order_by(UserProfile.id.desc()).first()
    if profile is None:
        if allow_empty:
            return None
        raise HTTPException(status_code=404, detail="该科目还没有学习画像")
    return ProfileOut(
        exam_id=exam_id, raw_text=profile.raw_text or "", target=profile.target,
        target_band=profile.target_band, learning_status=profile.learning_status,
        available_days=profile.available_days, daily_hours=profile.daily_hours,
        weak_chapters=json.loads(profile.weak_chapters or "[]"),
        output_need=json.loads(profile.output_need or "[]"), is_complete=profile.is_complete,
        missing_fields=json.loads(profile.missing_fields or "[]"),
    )


_IMPORTANCE_MAP = {
    "高": "high",
    "重要": "high",
    "核心": "high",
    "中": "medium",
    "中等": "medium",
    "低": "low",
    "一般": "low",
}
_LEVEL_MAP = {
    "必考": "must",
    "高频": "must",
    "核心": "must",
    "常考": "common",
    "一般": "common",
}
_PRIORITY_MAP = {"高": 1, "中": 2, "低": 3, "1": 1, "2": 2, "3": 3}
_QUIZ_KIND_MAP = {
    "single_choice": "single",
    "choice": "single",
    "单选": "single",
    "单选题": "single",
    "multiple_choice": "multiple",
    "multi": "multiple",
    "多选": "multiple",
    "多选题": "multiple",
    "bool": "boolean",
    "judge": "boolean",
    "true_false": "boolean",
    "判断": "boolean",
    "判断题": "boolean",
    "blank": "fill",
    "short_answer": "fill",
    "填空": "fill",
    "填空题": "fill",
}


def _clean_source_ids(val) -> list[str]:
    if not isinstance(val, list):
        return []
    seen = []
    for item in val:
        if isinstance(item, str):
            text = item.strip()
            if text and text not in seen:
                seen.append(text)
    return seen[:8]


def _clean_citations(val) -> list[dict]:
    if not isinstance(val, list):
        return []
    cleaned = []
    for item in val:
        if not isinstance(item, dict):
            continue
        mid = item.get("material_id")
        if isinstance(mid, bool):
            continue
        if isinstance(mid, int):
            material_id = mid
        elif isinstance(mid, str) and mid.strip().isdigit():
            material_id = int(mid.strip())
        else:
            continue
        quote = item.get("quote")
        if material_id <= 0 or not isinstance(quote, str):
            continue
        entry = dict(item)
        entry["material_id"] = material_id
        entry["quote"] = quote[:2000]
        cleaned.append(entry)
    return cleaned


def _norm_kp_key(text: str) -> str:
    return re.sub(r"[\s()（）\[\]【】·\-—_,，、:：;；.。]+", "", text).lower()


def _parse_nonneg_int(val):
    if val is None:
        return 0
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float) and math.isfinite(val) and val >= 0:
        return int(round(val))
    if isinstance(val, str):
        try:
            num = float(val.strip())
            if math.isfinite(num) and num >= 0:
                return int(round(num))
        except ValueError:
            pass
    return val


def _normalize_analysis_payload(data, exam_subject: str):
    """宽容归一化大模型返回中的良性格式偏差；不伪造或掩盖真正缺失/非法的核心字段。"""
    if not isinstance(data, dict):
        return data
    data = copy.deepcopy(data)
    data["course"] = exam_subject

    # 1. knowledge_points
    kps = data.get("knowledge_points")
    if isinstance(kps, list):
        deduped = []
        seen_names = set()
        for kp in kps:
            if not isinstance(kp, dict):
                deduped.append(kp)
                continue
            name = kp.get("name")
            if isinstance(name, str):
                name = name.strip()
                kp["name"] = name
            imp = kp.get("importance")
            if imp is None or (isinstance(imp, str) and not imp.strip()):
                kp["importance"] = "medium"
            elif isinstance(imp, str):
                imp_clean = imp.strip().lower()
                kp["importance"] = _IMPORTANCE_MAP.get(imp_clean, imp_clean)
            weight = kp.get("weight")
            if isinstance(weight, str) and weight.strip().endswith("%"):
                try:
                    wval = float(weight.strip()[:-1]) / 100.0
                    if math.isfinite(wval) and 0 <= wval <= 1:
                        kp["weight"] = wval
                except ValueError:
                    pass
            kp["source_ids"] = _clean_source_ids(kp.get("source_ids"))
            kp["citations"] = _clean_citations(kp.get("citations"))
            if isinstance(name, str) and name:
                if name in seen_names:
                    continue
                seen_names.add(name)
            deduped.append(kp)
        data["knowledge_points"] = deduped

    # 2. exam_focus
    focuses = data.get("exam_focus")
    if isinstance(focuses, list):
        for ef in focuses:
            if not isinstance(ef, dict):
                continue
            lvl = ef.get("level")
            if isinstance(lvl, str):
                lvl_clean = lvl.strip().lower()
                lvl_mapped = _LEVEL_MAP.get(lvl_clean, lvl_clean)
                ef["level"] = lvl_mapped if lvl_mapped in {"must", "common"} else "common"
            else:
                ef["level"] = "common"
            ef["frequency"] = _parse_nonneg_int(ef.get("frequency"))
            ef["citations"] = _clean_citations(ef.get("citations"))

    # 3. question_types
    qts = data.get("question_types")
    if isinstance(qts, list):
        for qt in qts:
            if not isinstance(qt, dict):
                continue
            qt["citations"] = _clean_citations(qt.get("citations"))
            qt["count"] = _parse_nonneg_int(qt.get("count"))
        total_count = sum(
            max(0, qt.get("count", 0))
            for qt in qts
            if isinstance(qt, dict)
            and isinstance(qt.get("count"), int)
            and not isinstance(qt.get("count"), bool)
        )
        for qt in qts:
            if not isinstance(qt, dict):
                continue
            cnt = qt.get("count")
            cnt_valid = isinstance(cnt, int) and not isinstance(cnt, bool) and cnt >= 0
            f = qt.get("frequency")
            val = None
            if f is None:
                val = round(cnt / total_count, 2) if (total_count > 0 and cnt_valid) else 0.0
            elif isinstance(f, str):
                s = f.strip()
                if s.endswith("%"):
                    try:
                        parsed = float(s[:-1]) / 100.0
                        if math.isfinite(parsed):
                            val = parsed
                    except ValueError:
                        pass
                else:
                    try:
                        parsed = float(s)
                        if math.isfinite(parsed):
                            f = parsed
                    except ValueError:
                        pass
            if val is None and isinstance(f, (int, float)) and not isinstance(f, bool) and math.isfinite(f):
                if 0 <= f <= 1:
                    val = float(f)
                elif total_count > 0 and cnt_valid and abs(f - cnt) < 1e-6:
                    val = round(cnt / total_count, 2)
                elif 1 < f <= 100:
                    val = round(f / 100.0, 4)
                else:
                    val = round(cnt / total_count, 2) if (total_count > 0 and cnt_valid) else 0.0
            if val is not None:
                qt["frequency"] = min(1.0, max(0.0, val))

    # 4. review_plan
    plans = data.get("review_plan")
    if isinstance(plans, list):
        kps_clean = data.get("knowledge_points") if isinstance(data.get("knowledge_points"), list) else []
        kp_names = [
            kp["name"]
            for kp in kps_clean
            if isinstance(kp, dict) and isinstance(kp.get("name"), str) and kp["name"].strip()
        ]
        kp_set = set(kp_names)
        kp_norm_map = {_norm_kp_key(n): n for n in kp_names if _norm_kp_key(n)}
        for item in plans:
            if not isinstance(item, dict):
                continue
            day = item.get("day")
            if isinstance(day, float) and not isinstance(day, bool) and day.is_integer():
                day = int(day)
                item["day"] = day
            if "date" not in item or item["date"] is None:
                if type(day) is int and 1 <= day <= 366:
                    item["date"] = (beijing_day() + timedelta(days=day - 1)).isoformat()
            mins = item.get("estimated_minutes")
            if isinstance(mins, float) and not isinstance(mins, bool) and math.isfinite(mins) and mins > 0:
                item["estimated_minutes"] = int(round(mins))
            prio = item.get("priority")
            if isinstance(prio, str):
                mapped = _PRIORITY_MAP.get(prio.strip())
                if mapped is not None:
                    item["priority"] = mapped
            elif isinstance(prio, float) and not isinstance(prio, bool) and prio in (1.0, 2.0, 3.0):
                item["priority"] = int(prio)
            item["source_ids"] = _clean_source_ids(item.get("source_ids"))
            kp_ref = item.get("knowledge_point")
            if isinstance(kp_ref, str):
                kp_ref = kp_ref.strip()
                item["knowledge_point"] = kp_ref
                if kp_ref and kp_ref not in kp_set and kp_names:
                    norm_ref = _norm_kp_key(kp_ref)
                    if norm_ref and norm_ref in kp_norm_map:
                        item["knowledge_point"] = kp_norm_map[norm_ref]
                    else:
                        matches = [n for n in kp_names if kp_ref in n or n in kp_ref]
                        if matches:
                            item["knowledge_point"] = max(matches, key=len)
                        else:
                            item["knowledge_point"] = ""

    # 5. quiz
    quiz = data.get("quiz")
    if isinstance(quiz, list):
        for q in quiz:
            if not isinstance(q, dict):
                continue
            kind = q.get("kind")
            if isinstance(kind, str):
                kind_clean = kind.strip().lower()
                kind = _QUIZ_KIND_MAP.get(kind_clean, kind_clean)
                q["kind"] = kind
            opts = q.get("options")
            if opts is None:
                opts = []
                q["options"] = opts
            elif isinstance(opts, list):
                opts = [str(x).strip() for x in opts if x is not None and str(x).strip()]
                q["options"] = opts
            ans = q.get("answer")
            if isinstance(ans, bool):
                ans = "true" if ans else "false"
            elif isinstance(ans, (int, float)) and math.isfinite(ans):
                ans = str(int(ans) if isinstance(ans, float) and ans.is_integer() else ans)
            elif isinstance(ans, list):
                ans = ",".join(str(x).strip() for x in ans if x is not None and str(x).strip())
            if q.get("kind") == "boolean" and isinstance(ans, str) and isinstance(opts, list) and opts:
                letter = ans.strip().upper()
                if len(letter) == 1 and "A" <= letter <= "Z":
                    idx = ord(letter) - ord("A")
                    if 0 <= idx < len(opts):
                        opt_text = opts[idx].lower()
                        if any(tok in opt_text for tok in ("正确", "对", "true", "√")):
                            ans = "true"
                        elif any(tok in opt_text for tok in ("错误", "错", "false", "×")):
                            ans = "false"
            q["answer"] = ans
            if q.get("kind") in ("boolean", "fill"):
                q["options"] = []
            acc = q.get("accepted_answers")
            if acc is None:
                q["accepted_answers"] = []
            elif isinstance(acc, str):
                s = acc.strip()
                q["accepted_answers"] = [s] if s else []
            elif isinstance(acc, list):
                q["accepted_answers"] = [str(x).strip() for x in acc if x is not None and str(x).strip()]
            if q.get("analysis") is None:
                q["analysis"] = ""
            if q.get("knowledge_point") is None:
                q["knowledge_point"] = ""

    return data


@router.post("/analyze", response_model=AnalysisOut, summary="第二次调用：画像 + 资料 -> 复习分析（并生成每日任务）")
@metered
def analyze(
    payload: AnalyzeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    request: Request = None,
):
    user_id, auth_key = user.id, user.auth_key
    lock_schedule(db, user_id, auth_key=auth_key)
    exam = _get_own_exam(db, user, payload.exam_id)
    if exam.exam_date < beijing_day():
        raise HTTPException(409, "该考试已经结束，不能再生成备考任务")

    profile = (
        db.query(UserProfile)
        .filter(UserProfile.user_id == user.id, UserProfile.exam_id == payload.exam_id)
        .order_by(UserProfile.id.desc())
        .first()
    )
    if profile is None or not profile.is_complete:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先完成学习状态画像（/api/ai/profile），补全缺失字段后再生成分析",
        )

    materials = (
        db.query(Material)
        .filter(
            Material.user_id == user.id,
            Material.exam_id == payload.exam_id,
            Material.parse_status == "done",
        )
        .order_by(Material.id)
        .all()
    )
    source_index = {}
    materials_text = build_context(materials, PER_MATERIAL_LIMIT, TOTAL_MATERIALS_LIMIT, source_index=source_index)
    if not materials_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该科目还没有可用的复习资料，请先上传 TXT/PDF/Word 资料",
        )

    # 先看所有考试再估算本科份额，避免每一科都占满同一份全科预算。
    all_exams = db.query(Exam).filter(Exam.user_id == user.id, Exam.exam_date >= beijing_day()).all()
    weights = {e.id: Fraction(1, max(1, (e.exam_date - beijing_day()).days)) for e in all_exams}
    budget = daily_budget(db, user.id)
    share = max(1, int(budget * weights[exam.id] / sum(weights.values())))
    remaining_days = max(1, (exam.exam_date - beijing_day()).days)
    planning_profile = SimpleNamespace(
        available_days=min(profile.available_days, remaining_days), daily_hours=share / 60,
        target=profile.target, learning_status=profile.learning_status,
        target_band=profile.target_band,
        weak_chapters=profile.weak_chapters,
    )
    context = _profile_to_text(profile) + strategy_context(planning_profile) + f"\n北京时间起始日期：{beijing_day().isoformat()}。注意：每天可用 {budget} 分钟是所有科目合计。本科建议每天最多 {share} 分钟；计划天数最多 {planning_profile.available_days} 天。请据此生成本科内容，系统随后做跨科容量校验。\n全部考试：" + "；".join(f"{e.subject} {e.exam_date}" for e in all_exams)

    before = input_signature(db, user_id, payload.exam_id, analysis=True)
    profile_id = profile.id
    exam = SimpleNamespace(**input_values(exam))
    materials = [SimpleNamespace(**input_values(row)) for row in materials]
    db.rollback()  # 规划输入已复制；模型调用不占数据库锁。

    # 最多尝试两次（大模型偶尔返回格式不对）
    last_err = None
    result = None
    for attempt in range(2):
        try:
            if settings.LLM_MOCK:
                reserve_call()
                data = prompts.mock_generate_analysis(exam.subject, planning_profile)
            else:
                data = chat_json(
                    prompts.ANALYZE_SYSTEM_PROMPT,
                    prompts.build_analyze_user_prompt(context, materials_text),
                    timeout=settings.LLM_ANALYSIS_TIMEOUT_SECONDS,
                    thinking=False,
                )
            data = _normalize_analysis_payload(data, exam.subject)
            candidate = GeneratedAnalysis.model_validate(data)
            prepare_questions([q.model_dump() for q in candidate.quiz])
            result = candidate
            break
        except (LLMError, ValidationError, ValueError) as e:
            last_err = e
            if isinstance(e, ValidationError):
                sanitized = [{'loc': '.'.join(map(str, err['loc'])), 'type': err['type']} for err in e.errors()[:10]]
                logger.warning('analysis_validation_failed attempt=%s exam_id=%s errors=%s', attempt + 1, exam.id, sanitized)
            elif isinstance(e, ValueError):
                logger.warning('analysis_quiz_validation_failed attempt=%s exam_id=%s detail=%s', attempt + 1, exam.id, str(e)[:120])
            else:
                logger.warning('analysis_llm_failed attempt=%s exam_id=%s code=%s retryable=%s', attempt + 1, exam.id, e.code, e.retryable)
            if isinstance(e, LLMError) and e.code in ('output_truncated', 'stream_interrupted'):
                break  # 截断或半截输出不自动重放，避免重复付费。
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail='大模型结果缺少必需内容或格式不合法，请重新生成；原计划已保留' if isinstance(last_err,ValidationError) else f"AI 生成失败：{last_err}"
        )

    # 内容/时间侧重（4.11）与原文依据在真实模型和 Mock 两条路径上统一校验。
    apply_strategy(result, planning_profile)
    if not result.review_plan:
        raise HTTPException(502, '生成的计划没有可执行任务，请检查可用时间并重新生成；原计划已保留')
    ensure_recommendation_basis(result)
    ensure_question_type_analysis(result)
    attach_references(result, materials)
    attach_study_sources(result, materials, source_index=source_index)

    try:
        lock_schedule(db, user_id, auth_key=auth_key)
        if input_signature(db, user_id, payload.exam_id, analysis=True) != before:
            raise HTTPException(409, '任务、考试、预算、画像或资料已变化，请重新生成分析')
        analysis = Analysis(user_id=user_id, exam_id=payload.exam_id, profile_id=profile_id,
                            result_json=result.model_dump_json(), status='success')
        db.add(analysis)
        db.flush()
        # 分析与任务同事务提交；容量不足时仅保留分析，原有任务不被替换。
        scheduling = create_tasks_from_plan(db, user_id, exam.id, analysis.id, result.review_plan, commit=False)
        db.commit()
        db.refresh(analysis)
    except Exception:
        db.rollback()
        raise

    if request is not None: request.state.audit_target = analysis.id
    return AnalysisOut(
        id=analysis.id,
        exam_id=analysis.exam_id,
        status=analysis.status,
        result=public_analysis(display_analysis(result, materials)),
        created_at=analysis.created_at,
        scheduling=scheduling,
    )


@router.get("/analyses/{exam_id}", response_model=Optional[AnalysisOut], summary="获取某科目最新一次分析结果")
def latest_analysis(
    exam_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    allow_empty: bool = False,
):
    _get_own_exam(db, user, exam_id)
    analysis = (
        db.query(Analysis)
        .filter(Analysis.user_id == user.id, Analysis.exam_id == exam_id)
        .order_by(Analysis.id.desc())
        .first()
    )
    if analysis is None:
        if allow_empty:
            return None
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该科目还没有分析结果")
    try:
        result = AnalysisResult.model_validate(json.loads(analysis.result_json))
    except (json.JSONDecodeError, ValidationError):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="历史分析数据损坏")
    materials = db.query(Material).filter(Material.user_id == user.id, Material.exam_id == exam_id).all()
    return AnalysisOut(
        id=analysis.id,
        exam_id=analysis.exam_id,
        status=analysis.status,
        result=public_analysis(display_analysis(result, materials)),
        created_at=analysis.created_at,
    )


@router.post("/analyses/{exam_id}/evidence", response_model=EvidenceOut, summary="查看推荐对应的资料原文与位置（只读）")
def analysis_evidence(exam_id: int, payload: EvidenceRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _get_own_exam(db, user, exam_id)
    analysis = db.query(Analysis).filter(Analysis.id == payload.analysis_id, Analysis.user_id == user.id, Analysis.exam_id == exam_id).first()
    if analysis is None:
        raise HTTPException(404, '分析不存在或不属于当前科目')
    try:
        result = AnalysisResult.model_validate_json(analysis.result_json)
    except ValueError:
        raise HTTPException(500, '历史分析数据损坏')
    items = {'knowledge': result.knowledge_points, 'focus': result.exam_focus, 'question_type': result.question_types}[payload.kind]
    if payload.item_index >= len(items):
        raise HTTPException(404, '推荐条目不存在')
    item = items[payload.item_index]
    materials = db.query(Material).filter(Material.user_id == user.id, Material.exam_id == exam_id, Material.parse_status == 'done').order_by(Material.id).all()
    by_id = {material.id: material for material in materials}
    references = item.citations or references_for(item, materials)
    excerpts = [excerpt_for(by_id.get(ref.material_id), ref) for ref in references[:3]]
    return EvidenceOut(analysis_id=analysis.id, exam_id=exam_id, item_title=item_title(item), items=excerpts,
                       note='请结合原文核对推荐理由；匹配片段本身不证明必考或出现次数。' if excerpts else '资料中未找到可核验原文，暂不展示出处；请核对原始资料或重新生成分析。')


@router.get("/analyses/{exam_id}/mastery", response_model=MasteryOut, summary="知识点自测掌握状态与作答依据")
def analysis_mastery(exam_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _get_own_exam(db, user, exam_id)
    analysis = db.query(Analysis).filter(Analysis.user_id == user.id, Analysis.exam_id == exam_id).order_by(Analysis.id.desc()).first()
    if analysis is None:
        raise HTTPException(404, "该科目还没有分析结果")
    try:
        result = AnalysisResult.model_validate_json(analysis.result_json)
    except ValueError:
        raise HTTPException(500, "历史分析数据损坏")
    from ..services.mastery import knowledge_mastery
    return MasteryOut(exam_id=exam_id, points=knowledge_mastery(db, user.id, exam_id, [point.name for point in result.knowledge_points]))


@router.get(
    "/analyses/{exam_id}/mindmap",
    response_model=MindmapOut,
    summary="思维导图与记忆卡片（用例 4.4）",
)
def analysis_mindmap(
    exam_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """基于最近一次分析结果与资料正文，生成提纲式思维导图与背诵卡片"""
    exam = _get_own_exam(db, user, exam_id)
    analysis = (
        db.query(Analysis)
        .filter(Analysis.user_id == user.id, Analysis.exam_id == exam_id)
        .order_by(Analysis.id.desc())
        .first()
    )
    if analysis is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="该科目还没有分析结果"
        )
    try:
        result = AnalysisResult.model_validate(json.loads(analysis.result_json))
    except (json.JSONDecodeError, ValidationError):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="历史分析数据损坏"
        )

    materials = (
        db.query(Material)
        .filter(
            Material.user_id == user.id,
            Material.exam_id == exam_id,
            Material.parse_status == "done",
        )
        .order_by(Material.id)
        .all()
    )
    texts = [material.text_content or "" for material in materials]
    result = display_analysis(result, materials)
    return MindmapOut(
        exam_id=exam_id,
        course=exam.subject,
        mindmap=build_mindmap(exam.subject, result, texts),
        cards=build_cards(result, texts),
    )


# ==================== 资料问答（用例 4.5） ====================

QA_HISTORY_LIMIT = 10  # 最多带上最近 10 条消息（约 5 轮）
QA_MATERIALS_LIMIT = 12000  # 问答时喂给大模型的资料正文上限


def _get_own_conversation(db: Session, user: User, conversation_id: int) -> QaConversation:
    conversation = (
        db.query(QaConversation)
        .filter(QaConversation.id == conversation_id, QaConversation.user_id == user.id)
        .first()
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="问答会话不存在")
    return conversation


def _qa_conversation_out(
    db: Session, conversation: QaConversation, with_messages: bool = True
) -> QaConversationOut:
    messages = []
    if with_messages:
        rows = (
            db.query(QaMessage)
            .filter(QaMessage.conversation_id == conversation.id)
            .order_by(QaMessage.id)
            .all()
        )
        messages = [QaMessageOut.model_validate(row) for row in rows]
    return QaConversationOut(
        id=conversation.id,
        exam_id=conversation.exam_id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=messages,
    )


@router.get(
    "/qa/conversations",
    response_model=list[QaConversationOut],
    summary="资料问答会话列表（用例 4.5）",
)
def list_qa_conversations(
    exam_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(QaConversation).filter(QaConversation.user_id == user.id)
    if exam_id is not None:
        _get_own_exam(db, user, exam_id)
        query = query.filter(QaConversation.exam_id == exam_id)
    conversations = (
        query.order_by(QaConversation.updated_at.desc(), QaConversation.id.desc())
        .limit(20)
        .all()
    )
    return [_qa_conversation_out(db, item, with_messages=False) for item in conversations]


@router.post(
    "/qa/conversations",
    response_model=QaConversationOut,
    status_code=status.HTTP_201_CREATED,
    summary="新建资料问答会话（用例 4.5）",
)
def create_qa_conversation(
    payload: QaConversationCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    request: Request = None,
):
    exam = _get_own_exam(db, user, payload.exam_id)
    conversation = QaConversation(
        user_id=user.id,
        exam_id=exam.id,
        title=payload.title.strip() or f"{exam.subject} 资料问答",
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    if request is not None: request.state.audit_target = conversation.id
    return _qa_conversation_out(db, conversation)


@router.get(
    "/qa/conversations/{conversation_id}",
    response_model=QaConversationOut,
    summary="读取资料问答会话与历史消息（用例 4.5）",
)
def get_qa_conversation(
    conversation_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = _get_own_conversation(db, user, conversation_id)
    return _qa_conversation_out(db, conversation)


@router.delete("/qa/conversations/{conversation_id}", summary="删除资料问答会话（用例 4.5）")
def delete_qa_conversation(
    conversation_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = _get_own_conversation(db, user, conversation_id)
    db.query(QaMessage).filter(QaMessage.conversation_id == conversation.id).delete()
    db.delete(conversation)
    db.commit()
    return {"ok": True}


def _qa_context(materials, payload):
    if payload.source_material_id is None:
        return _build_materials_text(materials)[:QA_MATERIALS_LIMIT]
    material = next((m for m in materials if m.id == payload.source_material_id), None)
    if material is None: raise HTTPException(404, '来源不属于当前账号和科目')
    unit = next((u for u in material_units(material) if u['id'] == payload.source_unit_id), None)
    if unit is None: raise HTTPException(409, '来源定位已失效，请刷新后再提问')
    if material.file_type == 'pdf':
        from ..services.pdf_recognition import recognized_unit
        unit = recognized_unit(material, unit)
    # 单题只发送核对后的完整片段，避免重复题干和整科其他试卷干扰本次解答。
    return f"【本次指定来源：{material.title} · {unit['label']}】\n{unit['text']}\n"


@router.post(
    "/qa/conversations/{conversation_id}/messages",
    response_model=QaConversationOut,
    summary="资料问答：提问并保存多轮对话（用例 4.5）",
)
@metered
def ask_qa(
    conversation_id: int,
    payload: QaAskIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """把问题与历史对话一起发给大模型，回答写入会话，支持页面刷新后继续追问"""
    conversation = _get_own_conversation(db, user, conversation_id)
    exam = _get_own_exam(db, user, conversation.exam_id)
    uid, auth_key, subject = user.id, user.auth_key, exam.subject
    original_created, original_updated = conversation.created_at, conversation.updated_at
    question = payload.content.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="问题不能为空")

    materials = (
        db.query(Material)
        .filter(
            Material.user_id == user.id,
            Material.exam_id == conversation.exam_id,
            Material.parse_status == "done",
        )
        .order_by(Material.id)
        .all()
    )
    input_hash = None
    if payload.source_material_id is not None:
        from ..services.pdf_recognition import prepare_source
        material = next((item for item in materials if item.id == payload.source_material_id), None)
        if material is None: raise HTTPException(404, '来源不属于当前账号和科目')
        unit = next((item for item in material_units(material) if item['id'] == payload.source_unit_id), None)
        if unit is None: raise HTTPException(409, '来源定位已失效，请刷新后再提问')
        prepared = prepare_source(db, user, material, unit)
        input_hash = prepared.get('input_hash')
        if payload.source_input_hash and payload.source_input_hash != input_hash:
            raise HTTPException(409, '原题识别结果已更新，请重新打开后生成')
    materials_text = _qa_context(materials, payload)
    if payload.source_help_kind and not payload.source_regenerate:
        from ..services.source_qa import help_history
        material = next(m for m in materials if m.id == payload.source_material_id)
        unit = next(u for u in material_units(material) if u['id'] == payload.source_unit_id)
        saved = [m for m in help_history(db, user.id, unit, input_hash) if m['kind'] == payload.source_help_kind and m['current_input']]
        if saved:
            return _qa_conversation_out(db, _get_own_conversation(db, user, saved[-1]['conversation_id']))
    if not materials_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该科目还没有可用的复习资料，请先上传 TXT/PDF/Word 资料",
        )

    # 模型等待前只复制输入，不持有SQLite写锁，也不保存未得到回答的提问。
    original_materials = materials_text
    history_rows = (
        db.query(QaMessage)
        .filter(QaMessage.conversation_id == conversation.id)
        .order_by(QaMessage.id.desc())
        .limit(QA_HISTORY_LIMIT-1)
        .all()
    )
    # 提示/参考解答是独立生成，重新生成不把先前整篇答案再交给模型复述。
    history = [] if payload.source_help_kind else [
        {"role": row.role, "content": row.content} for row in reversed(history_rows)
    ]
    history.append({'role': 'user', 'content': question})
    latest_id = history_rows[0].id if history_rows else None
    db.rollback()

    try:
        if settings.LLM_MOCK:
            reserve_call()
            answer = prompts.mock_qa_answer(subject, question, materials_text)
        else:
            answer = retry_once(chat_text,
                prompts.build_qa_system_prompt(materials_text), history
            )
    except LLMError as exc:
        db.rollback()  # 回答失败时不保留这条提问
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"AI 回答失败：{exc}"
        ) from exc

    lock_schedule(db,uid,auth_key=auth_key)
    conversation = db.query(QaConversation).filter(QaConversation.id==conversation_id,QaConversation.user_id==uid).first()
    latest = db.query(QaMessage.id).filter(QaMessage.conversation_id==conversation_id).order_by(QaMessage.id.desc()).first()
    current_materials = db.query(Material).filter(Material.user_id==uid,Material.exam_id==conversation.exam_id,Material.parse_status=='done').order_by(Material.id).all() if conversation else []
    if (conversation is None or conversation.created_at!=original_created or conversation.updated_at!=original_updated
            or (latest[0] if latest else None)!=latest_id or _qa_context(current_materials,payload)!=original_materials):
        raise HTTPException(409,'会话或资料已变化，请查看最新消息后重新提问')
    from ..services.source_qa import legacy_help_kind
    source = dict(source_unit_id=payload.source_unit_id,
                  source_input_hash=input_hash,
                  source_help_kind=payload.source_help_kind or (legacy_help_kind(question) if payload.source_unit_id else None))
    db.add(QaMessage(conversation_id=conversation.id, role="user", content=question, **source))
    db.add(QaMessage(conversation_id=conversation.id, role="assistant", content=answer, **source))
    conversation.updated_at = datetime.now()
    db.commit()
    db.refresh(conversation)
    return _qa_conversation_out(db, conversation)


# ==================== 动态调整计划与权重（用例 4.12） ====================
@router.post("/analyses/{exam_id}/replan", response_model=ReplanOut, summary="按学习反馈预览并确认全科预算内的计划调整")
def replan_analysis(exam_id: int, payload: ReplanIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from ..services.replanning import replan
    return replan(db, user, exam_id, payload)
