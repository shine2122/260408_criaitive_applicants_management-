from __future__ import annotations

from collections import Counter
import html
import json
import os
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from config import DASHBOARD_TABLES, DashboardSettings


ROOT_DIR = Path(__file__).resolve().parent.parent
REPORT_PATH = Path(__file__).resolve().parent / "report.html"
PUBLIC_REPORT_PATH = ROOT_DIR / "public" / "index.html"


def load_dotenv(dotenv_path: Path) -> None:
    if not dotenv_path.exists():
        return

    for line in dotenv_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def write_report_outputs(html_output: str) -> None:
    REPORT_PATH.write_text(html_output, encoding="utf-8")
    PUBLIC_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_REPORT_PATH.write_text(html_output, encoding="utf-8")


def fetch_records(settings: DashboardSettings, table_key: str) -> list[dict[str, Any]]:
    table_id = settings.table_ids[table_key]
    base_url = f"https://api.airtable.com/v0/{settings.airtable_base_id}/{table_id}"
    headers = {"Authorization": f"Bearer {settings.airtable_api_key}"}

    records: list[dict[str, Any]] = []
    offset: str | None = None

    while True:
        params = {"pageSize": 100}
        if offset:
            params["offset"] = offset

        url = f"{base_url}?{urlencode(params)}"
        request = Request(url, headers=headers)
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))

        records.extend(payload.get("records", []))
        offset = payload.get("offset")
        if not offset:
            break

    return records


def find_value(fields: dict[str, Any], candidates: list[str], default: Any = "") -> Any:
    for candidate in candidates:
        if candidate in fields and fields[candidate] not in (None, ""):
            return fields[candidate]
    return default


def detect_field_name(records: list[dict[str, Any]], candidates: list[str]) -> str | None:
    for candidate in candidates:
        for record in records:
            fields = record.get("fields", {})
            if candidate in fields:
                return candidate
    return None


def normalize_links(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if value in (None, ""):
        return []
    return [str(value)]


def get_airtable_sync_field_map() -> dict[str, str]:
    field_env_map = {
        "status_field": "AIRTABLE_APPLICANT_EXECUTION_STATUS_FIELD",
        "note_field": "AIRTABLE_APPLICANT_OPERATION_NOTE_FIELD",
        "completed_field": "AIRTABLE_APPLICANT_COMPLETED_FIELD",
        "processed_at_field": "AIRTABLE_APPLICANT_PROCESSED_AT_FIELD",
    }
    return {
        key: value.strip()
        for key, env_name in field_env_map.items()
        if (value := os.environ.get(env_name, ""))
    }


def build_airtable_sync_note(
    applicant_program_field: str | None,
    airtable_sync_field_map: dict[str, str],
) -> str:
    capabilities: list[str] = []
    if applicant_program_field:
        capabilities.append("미연결 신청자의 프로그램 링크")
    if airtable_sync_field_map.get("status_field"):
        capabilities.append("실행 상태")
    if airtable_sync_field_map.get("note_field"):
        capabilities.append("처리 메모")
    if airtable_sync_field_map.get("completed_field"):
        capabilities.append("완료 체크")
    if airtable_sync_field_map.get("processed_at_field"):
        capabilities.append("반영 일시")

    if not capabilities:
        return "현재는 Airtable에 반영할 필드가 설정되지 않았습니다."
    return "체크한 항목 중 Airtable 반영 가능한 대상만 JSON으로 내보냅니다. 현재 반영 범위: " + ", ".join(capabilities)


@dataclass
class ApplicantRow:
    record_id: str
    name: str
    organization: str
    phone: str
    program_name: str
    status: str
    completion: str


@dataclass
class InstructorRow:
    name: str
    phone: str
    program_count: int
    programs_label: str


def build_target(title: str, *details: str, target_id: str | None = None) -> dict[str, Any]:
    filtered = [detail for detail in details if detail]
    resolved_id = target_id or " | ".join([title, *filtered])
    return {"id": resolved_id, "title": title, "details": filtered}


def infer_program_suggestion_data(applicant: ApplicantRow, applicants: list[ApplicantRow]) -> dict[str, Any]:
    org_counts = Counter(
        other.program_name
        for other in applicants
        if other.organization == applicant.organization and other.program_name != "미연결"
    )
    if not org_counts:
        return {
            "suggestion": "추정 불가",
            "evidence": "소속 기준 데이터 없음",
            "confidence": "신뢰도 낮음",
            "confidence_rank": 2,
            "program_name": None,
        }

    top_program, top_count = org_counts.most_common(1)[0]
    total = sum(org_counts.values())
    tied_programs = [program_name for program_name, count in org_counts.items() if count == top_count]
    if len(tied_programs) > 1:
        candidates = ", ".join(tied_programs[:2])
        return {
            "suggestion": f"추정 후보 {candidates}",
            "evidence": f"소속 기준 동률 {top_count}명",
            "confidence": "신뢰도 낮음",
            "confidence_rank": 2,
            "program_name": None,
        }

    share = top_count / total if total else 0.0
    confidence_label = "높음" if top_count >= 3 or share >= 0.8 else "중간" if share >= 0.6 else "낮음"
    confidence_rank = {"높음": 0, "중간": 1, "낮음": 2}[confidence_label]
    return {
        "suggestion": f"추정 프로그램 {top_program}",
        "evidence": f"소속 기준 {top_count}/{total}명",
        "confidence": f"신뢰도 {confidence_label}",
        "confidence_rank": confidence_rank,
        "program_name": top_program,
    }


def build_program_instructor_map(instructors: list[InstructorRow]) -> dict[str, list[str]]:
    program_map: dict[str, list[str]] = {}
    for instructor in instructors:
        if instructor.programs_label == "미배정":
            continue
        for program_name in (item.strip() for item in instructor.programs_label.split(",")):
            if not program_name:
                continue
            program_map.setdefault(program_name, []).append(instructor.name)
    return program_map


def build_unlinked_targets(
    unlinked: list[ApplicantRow],
    applicants: list[ApplicantRow],
    program_record_ids: dict[str, str],
    applicant_program_field: str | None,
) -> list[dict[str, Any]]:
    ranked_applicants: list[tuple[tuple[Any, ...], ApplicantRow, dict[str, Any]]] = []
    status_rank_map = {"검토중": 0, "대기": 1}

    for applicant in unlinked:
        suggestion = infer_program_suggestion_data(applicant, applicants)
        sort_key = (
            suggestion["confidence_rank"],
            status_rank_map.get(applicant.status, 2),
            applicant.organization,
            applicant.name,
        )
        ranked_applicants.append((sort_key, applicant, suggestion))

    ranked_applicants.sort(key=lambda item: item[0])

    targets: list[dict[str, Any]] = []
    for priority_index, (_, applicant, suggestion) in enumerate(ranked_applicants, start=1):
        target = build_target(
            applicant.name,
            f"확인 {priority_index}순위",
            applicant.organization,
            applicant.phone,
            f"상태 {applicant.status}",
            suggestion["suggestion"],
            suggestion["evidence"],
            suggestion["confidence"],
        )
        target["airtable"] = {
            "table_key": "applicants",
            "record_id": applicant.record_id,
        }
        suggested_program_name = suggestion.get("program_name")
        suggested_program_id = program_record_ids.get(suggested_program_name) if suggested_program_name else None
        if applicant_program_field and suggested_program_name and suggested_program_id:
            target["sync"] = {
                "type": "link_program",
                "table_key": "applicants",
                "record_id": applicant.record_id,
                "field_name": applicant_program_field,
                "program_name": suggested_program_name,
                "program_record_id": suggested_program_id,
                "applicant_name": applicant.name,
            }
        targets.append(target)

    return targets


def build_accepted_not_completed_targets(
    accepted_not_completed: list[ApplicantRow],
    program_instructor_map: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grouped_targets: list[dict[str, Any]] = []
    grouped_by_program: dict[str, list[ApplicantRow]] = {}
    for applicant in accepted_not_completed:
        grouped_by_program.setdefault(applicant.program_name, []).append(applicant)

    sorted_groups = sorted(
        grouped_by_program.items(),
        key=lambda item: (
            0 if program_instructor_map.get(item[0]) else 1,
            -len(item[1]),
            item[0],
        ),
    )
    program_priority_order = {program_name: index for index, (program_name, _) in enumerate(sorted_groups)}

    for group_index, (program_name, grouped_applicants) in enumerate(sorted_groups, start=1):
        instructor_names = program_instructor_map.get(program_name, [])
        instructor_label = ", ".join(instructor_names) if instructor_names else "미배정"
        grouped_targets.append(
            build_target(
                program_name,
                f"확인 {group_index}순위",
                f"담당 강사 {instructor_label}",
                f"대상 {len(grouped_applicants)}명",
                ", ".join(sorted(applicant.name for applicant in grouped_applicants)),
            )
        )

    sorted_applicants = sorted(
        accepted_not_completed,
        key=lambda applicant: (program_priority_order.get(applicant.program_name, 999), applicant.name),
    )

    targets: list[dict[str, Any]] = []
    for priority_index, applicant in enumerate(sorted_applicants, start=1):
        targets.append(
            build_target(
                applicant.name,
                f"확인 {priority_index}순위",
                applicant.organization,
                applicant.phone,
                applicant.program_name,
                f"수료 {applicant.completion}",
            )
        )

    for target, applicant in zip(targets, sorted_applicants):
        target["airtable"] = {
            "table_key": "applicants",
            "record_id": applicant.record_id,
        }

    return grouped_targets, targets


def prepare_rows(
    settings: DashboardSettings,
) -> tuple[list[str], dict[str, str], str | None, list[InstructorRow], list[ApplicantRow]]:
    program_records = fetch_records(settings, "programs")
    instructor_records = fetch_records(settings, "instructors")
    applicant_records = fetch_records(settings, "applicants")
    applicant_program_field = detect_field_name(applicant_records, DASHBOARD_TABLES["applicant_program_links"])

    program_name_map: dict[str, str] = {}
    program_names: list[str] = []
    for record in program_records:
        fields = record.get("fields", {})
        program_name = str(find_value(fields, DASHBOARD_TABLES["program_name"], "이름 미정"))
        program_name_map[record["id"]] = program_name
        program_names.append(program_name)

    instructor_rows: list[InstructorRow] = []
    for record in instructor_records:
        fields = record.get("fields", {})
        links = normalize_links(find_value(fields, DASHBOARD_TABLES["instructor_program_links"], []))
        label = ", ".join(program_name_map.get(link, "미확인 프로그램") for link in links) if links else "미배정"
        instructor_rows.append(
            InstructorRow(
                name=str(find_value(fields, DASHBOARD_TABLES["person_name"], "이름 없음")),
                phone=str(find_value(fields, DASHBOARD_TABLES["person_phone"], "")),
                program_count=len(links),
                programs_label=label,
            )
        )

    applicant_rows: list[ApplicantRow] = []
    for record in applicant_records:
        fields = record.get("fields", {})
        links = normalize_links(find_value(fields, DASHBOARD_TABLES["applicant_program_links"], []))
        program_name = program_name_map.get(links[0], "미연결") if links else "미연결"
        applicant_rows.append(
            ApplicantRow(
                record_id=record["id"],
                name=str(find_value(fields, DASHBOARD_TABLES["person_name"], "이름 없음")),
                organization=str(find_value(fields, DASHBOARD_TABLES["person_org"], "")),
                phone=str(find_value(fields, DASHBOARD_TABLES["person_phone"], "")),
                program_name=program_name,
                status=str(find_value(fields, DASHBOARD_TABLES["applicant_status"], "미정")),
                completion=str(find_value(fields, DASHBOARD_TABLES["applicant_completion"], "미정")),
            )
        )

    program_record_ids = {name: record_id for record_id, name in program_name_map.items()}
    return program_names, program_record_ids, applicant_program_field, instructor_rows, applicant_rows


def build_summary(program_names: list[str], instructors: list[InstructorRow], applicants: list[ApplicantRow]) -> dict[str, int]:
    accepted = sum(1 for applicant in applicants if applicant.status == "합격")
    completed = sum(1 for applicant in applicants if applicant.completion == "수료")
    linked = sum(1 for applicant in applicants if applicant.program_name != "미연결")
    return {
        "programs": len(program_names),
        "instructors": len(instructors),
        "applicants": len(applicants),
        "accepted": accepted,
        "completed": completed,
        "linked": linked,
    }


def build_program_stats(program_names: list[str], applicants: list[ApplicantRow]) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, int]] = {}
    for program_name in sorted(set(program_names) | {applicant.program_name for applicant in applicants}):
        stats[program_name] = {"applied": 0, "accepted": 0, "completed": 0}

    for applicant in applicants:
        item = stats.setdefault(applicant.program_name, {"applied": 0, "accepted": 0, "completed": 0})
        item["applied"] += 1
        if applicant.status == "합격":
            item["accepted"] += 1
        if applicant.completion == "수료":
            item["completed"] += 1

    ordered = []
    for program_name, values in stats.items():
        applied = values["applied"]
        accepted = values["accepted"]
        completed = values["completed"]
        ordered.append(
            {
                "program_name": program_name,
                "applied": applied,
                "accepted": accepted,
                "completed": completed,
                "accept_rate": round((accepted / applied) * 100, 1) if applied else 0.0,
                "completion_rate": round((completed / accepted) * 100, 1) if accepted else 0.0,
            }
        )
    ordered.sort(key=lambda item: item["applied"], reverse=True)
    return ordered


def build_status_stats(applicants: list[ApplicantRow]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for applicant in applicants:
        counts[applicant.status] = counts.get(applicant.status, 0) + 1
    return sorted(counts.items(), key=lambda item: item[1], reverse=True)


def build_completion_stats(applicants: list[ApplicantRow]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for applicant in applicants:
        if applicant.status != "합격":
            continue
        counts[applicant.completion] = counts.get(applicant.completion, 0) + 1
    return sorted(counts.items(), key=lambda item: item[1], reverse=True)


def build_management_insights(
    program_names: list[str],
    instructors: list[InstructorRow],
    applicants: list[ApplicantRow],
) -> list[dict[str, str]]:
    program_issue_counts: Counter[str] = Counter()
    for applicant in applicants:
        if applicant.program_name == "미연결":
            continue
        if applicant.status in ("", "미정") or (applicant.status == "합격" and applicant.completion != "수료"):
            program_issue_counts[applicant.program_name] += 1

    top_program, top_program_count = ("이슈 없음", 0)
    if program_issue_counts:
        top_program, top_program_count = program_issue_counts.most_common(1)[0]

    program_instructor_map = build_program_instructor_map(instructors)
    instructor_issue_counts: Counter[str] = Counter()
    for applicant in applicants:
        if applicant.status == "합격" and applicant.completion != "수료":
            for instructor_name in program_instructor_map.get(applicant.program_name, []):
                instructor_issue_counts[instructor_name] += 1

    top_instructor, top_instructor_count = ("배정 없음", 0)
    if instructor_issue_counts:
        top_instructor, top_instructor_count = instructor_issue_counts.most_common(1)[0]

    unlinked_count = sum(1 for applicant in applicants if applicant.program_name == "미연결")
    accepted_not_completed_count = sum(
        1 for applicant in applicants if applicant.status == "합격" and applicant.completion != "수료"
    )
    risk_label = "프로그램 미연결 우선" if unlinked_count >= accepted_not_completed_count else "수료 미처리 우선"
    risk_detail = f"미연결 {unlinked_count}건 / 미수료 {accepted_not_completed_count}건"

    return [
        {
            "label": "가장 이슈 많은 프로그램",
            "value": top_program,
            "detail": f"{top_program_count}건",
        },
        {
            "label": "미처리 많은 강사",
            "value": top_instructor,
            "detail": f"{top_instructor_count}건",
        },
        {
            "label": "고위험 포인트",
            "value": risk_label,
            "detail": risk_detail,
        },
    ]


def build_recommended_actions(applicants: list[ApplicantRow]) -> list[str]:
    unlinked_count = sum(1 for applicant in applicants if applicant.program_name == "미연결")
    accepted_not_completed = [
        applicant for applicant in applicants if applicant.status == "합격" and applicant.completion != "수료"
    ]
    waiting_count = sum(1 for applicant in applicants if applicant.status == "대기")

    actions: list[str] = []
    if unlinked_count:
        actions.append(f"미연결 신청자 {unlinked_count}건부터 프로그램 확인 연락을 진행하세요.")
    if accepted_not_completed:
        actions.append(f"합격 후 미수료 {len(accepted_not_completed)}건은 담당 강사 기준으로 바로 확인하세요.")
    if waiting_count:
        actions.append(f"대기 상태 신청자 {waiting_count}건은 상태 확정 여부를 함께 점검하세요.")
    if not actions:
        actions.append("즉시 조치가 필요한 운영 이슈가 없습니다.")
    return actions[:3]


def build_action_items(
    program_names: list[str],
    program_record_ids: dict[str, str],
    applicant_program_field: str | None,
    instructors: list[InstructorRow],
    applicants: list[ApplicantRow],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    program_instructor_map = build_program_instructor_map(instructors)

    unlinked = [applicant for applicant in applicants if applicant.program_name == "미연결"]
    if unlinked:
        items.append(
            {
                "priority": "높음",
                "title": "프로그램 미연결 신청자",
                "count": len(unlinked),
                "description": "신청자 레코드가 프로그램에 연결되지 않아 프로그램별 지표에서 빠집니다.",
                "sort_basis": "신뢰도 높은 순, 검토중 우선",
                "targets_label": "확인 대상",
                "targets": build_unlinked_targets(unlinked, applicants, program_record_ids, applicant_program_field),
            }
        )

    missing_status = [applicant for applicant in applicants if applicant.status in ("", "미정")]
    if missing_status:
        sorted_missing_status = sorted(missing_status, key=lambda applicant: (applicant.organization, applicant.name))
        missing_status_targets = [
            build_target(
                applicant.name,
                f"?뺤씤 {priority_index}?쒖쐞",
                applicant.organization,
                applicant.phone,
                applicant.program_name,
            )
            for priority_index, applicant in enumerate(sorted_missing_status, start=1)
        ]
        for target, applicant in zip(missing_status_targets, sorted_missing_status):
            target["airtable"] = {
                "table_key": "applicants",
                "record_id": applicant.record_id,
            }
        items.append(
            {
                "priority": "높음",
                "title": "상태 미입력 신청자",
                "count": len(missing_status),
                "description": "심사 상태가 비어 있어 합격률과 운영 판단이 흐려집니다.",
                "sort_basis": "소속명 기준 정렬",
                "targets_label": "확인 대상",
                "targets": [
                    build_target(
                        applicant.name,
                        f"확인 {priority_index}순위",
                        applicant.organization,
                        applicant.phone,
                        applicant.program_name,
                    )
                    for priority_index, applicant in enumerate(sorted_missing_status, start=1)
                ],
            }
        )
        items[-1]["targets"] = missing_status_targets

    accepted_not_completed = [
        applicant for applicant in applicants if applicant.status == "합격" and applicant.completion != "수료"
    ]
    if accepted_not_completed:
        grouped_targets, sorted_targets = build_accepted_not_completed_targets(
            accepted_not_completed,
            program_instructor_map,
        )

        items.append(
            {
                "priority": "중간",
                "title": "합격 후 수료 미처리",
                "count": len(accepted_not_completed),
                "description": "운영 중이거나 수료 처리가 누락된 참여자입니다.",
                "sort_basis": "담당 강사 있는 프로그램 우선",
                "groups_label": "프로그램/강사 묶음",
                "groups": grouped_targets,
                "targets_label": "확인 대상",
                "targets": sorted_targets,
            }
        )

    unassigned_instructors = [instructor for instructor in instructors if instructor.program_count == 0]
    if unassigned_instructors:
        sorted_unassigned_instructors = sorted(unassigned_instructors, key=lambda instructor: instructor.name)
        items.append(
            {
                "priority": "중간",
                "title": "미배정 강사진",
                "count": len(unassigned_instructors),
                "description": "강사 레코드는 있으나 프로그램 연결이 없습니다.",
                "sort_basis": "강사명 기준 정렬",
                "targets_label": "확인 대상",
                "targets": [
                    build_target(instructor.name, f"확인 {priority_index}순위", instructor.phone, "담당 프로그램 없음")
                    for priority_index, instructor in enumerate(sorted_unassigned_instructors, start=1)
                ],
            }
        )

    active_programs = {applicant.program_name for applicant in applicants if applicant.program_name != "미연결"}
    dormant_programs = [program_name for program_name in sorted(set(program_names)) if program_name not in active_programs]
    if dormant_programs:
        items.append(
            {
                "priority": "낮음",
                "title": "신청 데이터 없는 프로그램",
                "count": len(dormant_programs),
                "description": "현재 신청자 데이터가 아직 없는 프로그램입니다.",
                "sort_basis": "프로그램명 기준 정렬",
                "targets_label": "확인 프로그램",
                "targets": [
                    build_target(program_name, f"확인 {priority_index}순위", "신청자 없음")
                    for priority_index, program_name in enumerate(dormant_programs, start=1)
                ],
            }
        )

    return items


def ratio_label(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "-"
    return f"{(numerator / denominator) * 100:.1f}%"


def render_metric_card(label: str, value: str, subtitle: str) -> str:
    return f"""
    <div class="metric-card">
      <div class="metric-label">{html.escape(label)}</div>
      <div class="metric-value">{html.escape(value)}</div>
      <div class="metric-sub">{html.escape(subtitle)}</div>
    </div>
    """


def render_bar_rows(items: list[tuple[str, int]], color_class: str) -> str:
    max_value = max((count for _, count in items), default=1)
    rows = []
    for label, count in items:
        width = max(8, int((count / max_value) * 100)) if max_value else 0
        rows.append(
            f"""
            <div class="bar-row">
              <div class="bar-head"><span>{html.escape(label)}</span><strong>{count}명</strong></div>
              <div class="bar-track"><div class="bar-fill {color_class}" style="width:{width}%"></div></div>
            </div>
            """
        )
    return "".join(rows)


def render_program_rows(program_stats: list[dict[str, Any]]) -> str:
    max_applied = max((item["applied"] for item in program_stats), default=1)
    rows = []
    for item in program_stats:
        applied_width = max(6, int((item["applied"] / max_applied) * 100)) if max_applied else 0
        accepted_width = max(6, int((item["accepted"] / max_applied) * 100)) if item["accepted"] else 0
        completed_width = max(6, int((item["completed"] / max_applied) * 100)) if item["completed"] else 0
        rows.append(
            f"""
            <div class="program-row">
              <div class="program-title">{html.escape(item["program_name"])}</div>
              <div class="mini-bars">
                <div class="mini-bar"><span>신청 {item["applied"]}</span><div class="mini-track"><div class="mini-fill applied" style="width:{applied_width}%"></div></div></div>
                <div class="mini-bar"><span>합격 {item["accepted"]}</span><div class="mini-track"><div class="mini-fill accepted" style="width:{accepted_width}%"></div></div></div>
                <div class="mini-bar"><span>수료 {item["completed"]}</span><div class="mini-track"><div class="mini-fill completed" style="width:{completed_width}%"></div></div></div>
              </div>
              <div class="program-rates">
                <span>합격률 {item["accept_rate"]:.1f}%</span>
                <span>수료율 {item["completion_rate"]:.1f}%</span>
              </div>
            </div>
            """
        )
    return "".join(rows)


def render_action_items(action_items: list[dict[str, Any]]) -> str:
    if not action_items:
        return '<div class="success-box">즉시 조치가 필요한 운영 이슈가 없습니다.</div>'

    rows = []
    for index, item in enumerate(action_items):
        summary_text = str(item.get("description", "")).strip()
        groups_html = ""
        if item.get("groups"):
            groups_html = f"""
              <div class="issue-targets">
                <div class="issue-targets-label">{html.escape(item.get("groups_label", "묶음 보기"))}</div>
                <div class="issue-target-list">
                  {"".join(render_action_target(target, checkable=False) for target in item["groups"])}
                </div>
              </div>
            """
        targets_html = ""
        if item.get("targets"):
            targets_html = f"""
              <div class="issue-targets">
                <div class="issue-targets-label">{html.escape(item.get("targets_label", "확인 대상"))}</div>
                <div class="issue-target-list">
                  {"".join(render_action_target(target) for target in item["targets"])}
                </div>
              </div>
            """
        rows.append(
            f"""
            <div class="issue-card is-collapsed" data-issue-card>
              <div class="issue-top">
                <div class="issue-title-group">
                  <button class="issue-toggle-button" type="button" data-issue-toggle aria-label="상세 열기">⌄</button>
                  <span class="priority priority-{item["priority"]}">{html.escape(item["priority"])}</span>
                  <strong>{html.escape(item["title"])}</strong>
                  <span class="issue-count">{item["count"]}건</span>
                  {'<span class="issue-progress" data-issue-index="' + str(index) + '"></span>' if item.get("targets") else ''}
                </div>
              </div>
              {f'<div class="issue-mini-note">{html.escape(summary_text)}</div>' if summary_text else ''}
              <div class="issue-card-body">
                {f'<div class="issue-sort-basis">정렬 기준: {html.escape(item["sort_basis"])}</div>' if item.get("sort_basis") else ''}
                {'<div class="issue-actions"><button class="issue-copy-button" type="button" data-issue-index="' + str(index) + '">템플릿</button><button class="issue-export-button" type="button" data-issue-index="' + str(index) + '">CSV</button></div>' if item.get("targets") else ''}
                {groups_html}
                {targets_html}
              </div>
            </div>
            """
        )
    return "".join(rows)


def render_action_target(target: Any, checkable: bool = True) -> str:
    if isinstance(target, dict):
        target_id = html.escape(str(target.get("id", "")))
        title = html.escape(str(target.get("title", "")))
        details = [detail for detail in target.get("details", []) if detail]
        summary_details = details[:2]
        extra_details = details[2:]
        summary_details_html = "".join(
            f'<span class="issue-target-chip">{html.escape(str(detail))}</span>'
            for detail in summary_details
        )
        extra_details_html = "".join(
            f'<span class="issue-target-chip">{html.escape(str(detail))}</span>'
            for detail in extra_details
        )
        title_html = (
            f'<label class="issue-target-header"><input class="issue-target-checkbox" type="checkbox" data-target-id="{target_id}"><span class="issue-target-name">{title}</span></label>'
            if checkable
            else f'<div class="issue-target-name">{title}</div>'
        )
        detail_toggle_html = (
            '<button class="issue-target-detail-toggle" type="button" data-target-detail-toggle>세부</button>'
            if checkable or extra_details_html
            else ""
        )
        return f"""
        <div class="issue-target-item is-collapsed" data-target-id="{target_id}">
          <div class="issue-target-row">
            <div class="issue-target-main">
              {title_html}
              <div class="issue-target-meta">{summary_details_html}</div>
            </div>
            {detail_toggle_html}
          </div>
          <div class="issue-target-detail-body">
            <div class="issue-target-meta issue-target-meta-extra">{extra_details_html}</div>
            {
              f'''
            <div class="issue-target-controls">
              <select class="issue-target-status" data-target-id="{target_id}">
                <option value="">실행 상태</option>
                <option value="전화 완료">전화 완료</option>
                <option value="문자 발송">문자 발송</option>
                <option value="회신 대기">회신 대기</option>
                <option value="확인 불가">확인 불가</option>
              </select>
              <input class="issue-target-note" type="text" data-target-id="{target_id}" placeholder="처리 메모">
            </div>
              '''
              if checkable
              else ''
            }
          </div>
        </div>
        """

    return f"""
    <div class="issue-target-item">
      <div class="issue-target-name">{html.escape(str(target))}</div>
    </div>
    """


def render_instructor_rows(instructors: list[InstructorRow]) -> str:
    rows = []
    for instructor in sorted(instructors, key=lambda item: item.program_count, reverse=True):
        rows.append(
            f"""
            <tr>
              <td>{html.escape(instructor.name)}</td>
              <td>{instructor.program_count}</td>
              <td>{html.escape(instructor.programs_label)}</td>
            </tr>
            """
        )
    return "".join(rows)


def render_applicant_rows(applicants: list[ApplicantRow]) -> str:
    rows = []
    for applicant in applicants:
        rows.append(
            f"""
            <tr data-name="{html.escape(applicant.name.lower())}" data-org="{html.escape(applicant.organization.lower())}" data-program="{html.escape(applicant.program_name)}" data-status="{html.escape(applicant.status)}">
              <td>{html.escape(applicant.name)}</td>
              <td>{html.escape(applicant.organization)}</td>
              <td>{html.escape(applicant.phone)}</td>
              <td>{html.escape(applicant.program_name)}</td>
              <td>{html.escape(applicant.status)}</td>
              <td>{html.escape(applicant.completion)}</td>
            </tr>
            """
        )
    return "".join(rows)


def build_html(
    program_names: list[str],
    program_record_ids: dict[str, str],
    applicant_program_field: str | None,
    instructors: list[InstructorRow],
    applicants: list[ApplicantRow],
    airtable_base_id: str,
    airtable_sync_field_map: dict[str, str],
) -> str:
    summary = build_summary(program_names, instructors, applicants)
    program_stats = build_program_stats(program_names, applicants)
    status_stats = build_status_stats(applicants)
    completion_stats = build_completion_stats(applicants)
    action_items = build_action_items(
        program_names,
        program_record_ids,
        applicant_program_field,
        instructors,
        applicants,
    )
    management_insights = build_management_insights(program_names, instructors, applicants)
    recommended_actions = build_recommended_actions(applicants)
    action_items_json = json.dumps(action_items, ensure_ascii=False)
    recommended_actions_json = json.dumps(recommended_actions, ensure_ascii=False)
    airtable_sync_config_json = json.dumps(airtable_sync_field_map, ensure_ascii=False)
    airtable_sync_note = build_airtable_sync_note(applicant_program_field, airtable_sync_field_map)
    top_program_stats = program_stats[:6]
    program_chart_data_json = json.dumps(
        {
            "labels": [item["program_name"] for item in top_program_stats],
            "applied": [item["applied"] for item in top_program_stats],
            "accepted": [item["accepted"] for item in top_program_stats],
            "completed": [item["completed"] for item in top_program_stats],
        },
        ensure_ascii=False,
    )
    status_chart_data_json = json.dumps(
        {
            "labels": [label for label, _ in status_stats],
            "values": [count for _, count in status_stats],
        },
        ensure_ascii=False,
    )
    issue_chart_data_json = json.dumps(
        {
            "labels": [item["title"] for item in action_items[:6]],
            "values": [item["count"] for item in action_items[:6]],
        },
        ensure_ascii=False,
    )
    applicants_data_json = json.dumps(
        [
            {
                "name": applicant.name,
                "org": applicant.organization,
                "program": applicant.program_name,
                "status": applicant.status,
                "completion": applicant.completion,
            }
            for applicant in applicants
        ],
        ensure_ascii=False,
    )

    program_options = "".join(
        f'<option value="{html.escape(name)}">{html.escape(name)}</option>'
        for name in sorted({applicant.program_name for applicant in applicants})
    )
    status_options = "".join(
        f'<option value="{html.escape(status)}">{html.escape(status)}</option>'
        for status in sorted({applicant.status for applicant in applicants})
    )

    return f"""
<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>크리AI티브 교육 운영 리포트</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.5.1"></script>
  <style>
    :root {{
      --bg: #f6f7fb;
      --card: #ffffff;
      --line: #e5e7eb;
      --text: #111827;
      --muted: #667085;
      --indigo: #4f46e5;
      --blue-soft: #c7d2fe;
      --green: #059669;
      --amber: #d97706;
      --danger: #dc2626;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", "Malgun Gothic", sans-serif;
      background: linear-gradient(180deg, #f7f8fc 0%, #eef2f7 100%);
      color: var(--text);
    }}
    .shell {{
      max-width: 1360px;
      margin: 0 auto;
      padding: 28px 20px 48px;
    }}
    .headline {{
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: flex-end;
      margin-bottom: 22px;
    }}
    h1 {{
      margin: 0;
      font-size: 2rem;
    }}
    .sub {{
      color: var(--muted);
      margin-top: 6px;
      font-size: 0.95rem;
    }}
    .refresh-note {{
      color: var(--muted);
      font-size: 0.9rem;
      text-align: right;
    }}
    .grid-4 {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .metric-card {{
      background: rgba(255,255,255,0.88);
      backdrop-filter: blur(8px);
      border-radius: 18px;
      border: 1px solid rgba(229,231,235,0.9);
      padding: 18px 18px 16px;
      box-shadow: 0 12px 30px rgba(15, 23, 42, 0.05);
    }}
    .metric-label {{
      color: var(--muted);
      font-size: 0.85rem;
      margin-bottom: 6px;
    }}
    .metric-value {{
      font-size: 2rem;
      font-weight: 700;
      line-height: 1.1;
    }}
    .metric-sub {{
      margin-top: 6px;
      color: var(--muted);
      font-size: 0.85rem;
    }}
    .two-column {{
      display: grid;
      grid-template-columns: 1.7fr 1.1fr;
      gap: 16px;
      margin-bottom: 24px;
    }}
    .insight-grid {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .insight-card {{
      background: #fff;
      border-radius: 18px;
      border: 1px solid #e8ecf4;
      padding: 16px 18px;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.04);
    }}
    .insight-label {{
      color: var(--muted);
      font-size: 0.8rem;
      margin-bottom: 8px;
    }}
    .insight-value {{
      color: var(--text);
      font-size: 1.08rem;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .insight-detail {{
      color: var(--muted);
      font-size: 0.84rem;
    }}
    .automation-panel {{
      display: grid;
      grid-template-columns: 1.15fr 1fr;
      gap: 16px;
      margin-bottom: 24px;
    }}
    .automation-card {{
      background: #fff;
      border-radius: 18px;
      border: 1px solid #e8ecf4;
      padding: 18px 20px;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.04);
    }}
    .automation-card h3 {{
      margin: 0 0 10px;
      font-size: 1rem;
    }}
    .automation-copy-button {{
      border: 1px solid #d0d5dd;
      background: #fff;
      color: var(--text);
      border-radius: 10px;
      padding: 8px 12px;
      font: inherit;
      font-size: 0.82rem;
      font-weight: 700;
      cursor: pointer;
      margin-bottom: 12px;
    }}
    .automation-sync-note {{
      color: var(--muted);
      font-size: 0.84rem;
      line-height: 1.5;
      margin-top: 4px;
    }}
    .automation-copy-button:hover {{
      background: #f8fafc;
    }}
    .automation-summary-box {{
      white-space: pre-line;
      color: var(--muted);
      font-size: 0.9rem;
      line-height: 1.55;
    }}
    .automation-action-list {{
      margin: 0;
      padding-left: 18px;
      color: var(--muted);
      font-size: 0.9rem;
      line-height: 1.6;
    }}
    .chart-grid {{
      display: grid;
      grid-template-columns: 1.2fr 0.9fr 1fr;
      gap: 16px;
      margin-bottom: 24px;
    }}
    .chart-card {{
      background: #fff;
      border-radius: 18px;
      border: 1px solid #e8ecf4;
      padding: 18px 20px;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.04);
      min-height: 320px;
    }}
    .chart-card h3 {{
      margin: 0 0 6px;
      font-size: 1rem;
    }}
    .chart-caption {{
      color: var(--muted);
      font-size: 0.84rem;
      margin-bottom: 12px;
    }}
    .chart-canvas-wrap {{
      position: relative;
      height: 240px;
    }}
    .chart-summary {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 8px;
      margin-top: 12px;
    }}
    .chart-stat {{
      padding: 10px 12px;
      border-radius: 12px;
      background: #f8fafc;
      border: 1px solid #e8ecf4;
    }}
    .chart-stat-label {{
      color: var(--muted);
      font-size: 0.76rem;
      margin-bottom: 4px;
    }}
    .chart-stat-value {{
      color: var(--text);
      font-size: 0.96rem;
      font-weight: 700;
    }}
    .card {{
      background: var(--card);
      border-radius: 22px;
      border: 1px solid var(--line);
      padding: 20px;
      box-shadow: 0 16px 40px rgba(15, 23, 42, 0.04);
    }}
    .card h2 {{
      margin: 0 0 14px;
      font-size: 1.15rem;
    }}
    .program-row {{
      padding: 14px 0;
      border-bottom: 1px solid #eef2f7;
    }}
    .program-row:last-child {{
      border-bottom: 0;
      padding-bottom: 0;
    }}
    .program-title {{
      font-weight: 700;
      margin-bottom: 10px;
    }}
    .mini-bars {{
      display: grid;
      gap: 6px;
    }}
    .mini-bar {{
      display: grid;
      grid-template-columns: 72px 1fr;
      gap: 10px;
      align-items: center;
      font-size: 0.86rem;
      color: var(--muted);
    }}
    .mini-track {{
      height: 10px;
      background: #edf0f5;
      border-radius: 999px;
      overflow: hidden;
    }}
    .mini-fill {{
      height: 100%;
      border-radius: 999px;
    }}
    .applied {{ background: var(--blue-soft); }}
    .accepted {{ background: var(--indigo); }}
    .completed {{ background: var(--green); }}
    .program-rates {{
      display: flex;
      gap: 18px;
      margin-top: 10px;
      color: var(--muted);
      font-size: 0.85rem;
    }}
    .issue-card {{
      border: 1px solid #eceff5;
      border-radius: 16px;
      padding: 12px 14px;
      margin-bottom: 12px;
      background: #fafbff;
    }}
    .issue-card.is-collapsed .issue-card-body {{
      display: none;
    }}
    .issue-panel-head {{
      display: flex;
      gap: 16px;
      align-items: flex-start;
      justify-content: space-between;
      flex-wrap: wrap;
      margin-bottom: 14px;
    }}
    .issue-summary-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(90px, 1fr));
      gap: 8px;
      flex: 1 1 420px;
    }}
    .issue-summary-card {{
      padding: 10px 12px;
      border-radius: 14px;
      background: #f8fafc;
      border: 1px solid #e8ecf4;
    }}
    .issue-summary-label {{
      color: var(--muted);
      font-size: 0.76rem;
      margin-bottom: 4px;
    }}
    .issue-summary-value {{
      color: var(--text);
      font-size: 1rem;
      font-weight: 700;
    }}
    .issue-toolbar {{
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }}
    .issue-toggle {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 8px 10px;
      border-radius: 10px;
      border: 1px solid #d0d5dd;
      background: #fff;
      color: var(--text);
      font-size: 0.82rem;
      font-weight: 700;
    }}
    .issue-toggle input {{
      width: 16px;
      height: 16px;
      margin: 0;
      accent-color: var(--indigo);
    }}
    .issue-top {{
      display: flex;
      gap: 12px;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      margin-bottom: 0;
    }}
    .issue-title-group {{
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
      flex: 1 1 auto;
      min-width: 0;
    }}
    .issue-toggle-button {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 30px;
      height: 30px;
      border: 1px solid #d0d5dd;
      border-radius: 999px;
      background: #fff;
      color: var(--muted);
      font-size: 0.9rem;
      font-weight: 700;
      cursor: pointer;
      flex: 0 0 auto;
    }}
    .issue-card.is-collapsed .issue-toggle-button {{
      transform: rotate(-90deg);
    }}
    .issue-count {{
      color: var(--muted);
      font-size: 0.86rem;
    }}
    .issue-progress {{
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 4px 8px;
      border-radius: 999px;
      background: #eef2ff;
      color: #344054;
      font-size: 0.8rem;
      font-weight: 700;
    }}
    .issue-actions {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .issue-card-body {{
      margin-top: 10px;
    }}
    .issue-meta-row {{
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
      margin-top: 8px;
    }}
    .issue-mini-note {{
      color: var(--muted);
      font-size: 0.82rem;
      line-height: 1.4;
      margin-top: 8px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .issue-copy-button,
    .issue-export-button {{
      border: 1px solid #d0d5dd;
      background: #fff;
      color: var(--text);
      border-radius: 10px;
      padding: 7px 10px;
      font: inherit;
      font-size: 0.78rem;
      font-weight: 700;
      cursor: pointer;
    }}
    .issue-copy-button:hover,
    .issue-export-button:hover {{
      background: #f8fafc;
    }}
    .issue-desc {{
      color: var(--muted);
      font-size: 0.9rem;
      line-height: 1.45;
    }}
    .issue-sort-basis {{
      margin-top: 8px;
      color: var(--muted);
      font-size: 0.76rem;
      font-weight: 700;
    }}
    .issue-targets {{
      margin-top: 12px;
      padding-top: 12px;
      border-top: 1px solid #e8ecf4;
    }}
    .issue-targets-label {{
      font-size: 0.8rem;
      font-weight: 700;
      color: var(--text);
      margin-bottom: 8px;
    }}
    .issue-target-list {{
      display: grid;
      gap: 8px;
    }}
    .issue-target-item {{
      padding: 10px 12px;
      border-radius: 12px;
      border: 1px solid #e8ecf4;
      background: #fff;
    }}
    .issue-target-item.is-collapsed .issue-target-detail-body {{
      display: none;
    }}
    .issue-target-item.is-complete {{
      background: #f8fafc;
      border-color: #d0d5dd;
      opacity: 0.72;
    }}
    .issue-target-item.is-hidden {{
      display: none;
    }}
    .issue-target-row {{
      display: flex;
      gap: 10px;
      align-items: flex-start;
      justify-content: space-between;
    }}
    .issue-target-main {{
      flex: 1 1 auto;
      min-width: 0;
    }}
    .issue-target-header {{
      display: flex;
      gap: 10px;
      align-items: flex-start;
      cursor: pointer;
    }}
    .issue-target-checkbox {{
      width: 16px;
      height: 16px;
      margin: 2px 0 0;
      accent-color: var(--indigo);
      flex: 0 0 auto;
    }}
    .issue-target-name {{
      color: var(--text);
      font-size: 0.9rem;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .issue-target-meta {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .issue-target-meta-extra {{
      margin-top: 8px;
    }}
    .issue-target-detail-toggle {{
      border: 1px solid #d0d5dd;
      background: #fff;
      color: var(--muted);
      border-radius: 999px;
      padding: 6px 10px;
      font: inherit;
      font-size: 0.76rem;
      font-weight: 700;
      cursor: pointer;
      flex: 0 0 auto;
    }}
    .issue-target-detail-toggle:hover {{
      background: #f8fafc;
    }}
    .issue-target-controls {{
      display: grid;
      grid-template-columns: 140px 1fr;
      gap: 8px;
      margin-top: 10px;
    }}
    .issue-target-status,
    .issue-target-note {{
      width: 100%;
      border: 1px solid #d0d5dd;
      border-radius: 10px;
      padding: 8px 10px;
      font: inherit;
      font-size: 0.82rem;
      background: #fff;
    }}
    .issue-target-chip {{
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 4px 8px;
      border-radius: 999px;
      background: #f3f5f9;
      color: var(--muted);
      font-size: 0.82rem;
    }}
    .priority {{
      display: inline-block;
      border-radius: 999px;
      padding: 4px 10px;
      font-size: 0.78rem;
      font-weight: 700;
    }}
    .priority-높음 {{
      background: #fee4e2;
      color: var(--danger);
    }}
    .priority-중간 {{
      background: #fff4e5;
      color: var(--amber);
    }}
    .priority-낮음 {{
      background: #e0ecff;
      color: #175cd3;
    }}
    .success-box {{
      padding: 16px;
      border-radius: 16px;
      background: #edfdf3;
      border: 1px solid #abefc6;
      color: #027a48;
      font-weight: 700;
    }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    .bar-row {{
      margin-bottom: 14px;
    }}
    .bar-head {{
      display: flex;
      justify-content: space-between;
      margin-bottom: 6px;
      font-size: 0.9rem;
    }}
    .bar-track {{
      height: 12px;
      background: #edf0f5;
      border-radius: 999px;
      overflow: hidden;
    }}
    .bar-fill {{
      height: 100%;
      border-radius: 999px;
    }}
    .blue {{ background: var(--indigo); }}
    .green {{ background: var(--green); }}
    table {{
      width: 100%;
      border-collapse: collapse;
    }}
    th, td {{
      padding: 11px 10px;
      border-bottom: 1px solid #eef2f7;
      text-align: left;
      font-size: 0.92rem;
      vertical-align: top;
    }}
    th {{
      color: var(--muted);
      font-size: 0.82rem;
      font-weight: 700;
    }}
    .filters {{
      display: grid;
      grid-template-columns: 2fr 1fr 1fr;
      gap: 12px;
      margin: 0 0 14px;
    }}
    input, select {{
      width: 100%;
      border: 1px solid #d0d5dd;
      border-radius: 12px;
      padding: 10px 12px;
      font: inherit;
      background: #fff;
    }}
    .footer-note {{
      color: var(--muted);
      margin-top: 12px;
      font-size: 0.88rem;
    }}
    @media (max-width: 980px) {{
      .grid-4, .two-column, .grid-2, .filters, .chart-grid {{
        grid-template-columns: 1fr;
      }}
      .insight-grid {{
        grid-template-columns: 1fr;
      }}
      .automation-panel {{
        grid-template-columns: 1fr;
      }}
      .issue-summary-grid {{
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }}
      .issue-target-controls {{
        grid-template-columns: 1fr;
      }}
      .headline {{
        flex-direction: column;
        align-items: flex-start;
      }}
      .refresh-note {{
        text-align: left;
      }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <div class="headline">
      <div>
        <h1>크리AI티브 교육 운영 리포트</h1>
        <div class="sub">대표용 로컬 HTML 리포트</div>
      </div>
      <div class="refresh-note">
        생성 시각: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}<br>
        Airtable 기준 실시간 재생성 방식
      </div>
    </div>

    <div class="grid-4">
      {render_metric_card("운영 프로그램", str(summary["programs"]), f"강사진 {summary['instructors']}명")}
      {render_metric_card("전체 신청자", str(summary["applicants"]), f"프로그램 연결률 {ratio_label(summary['linked'], summary['applicants'])}")}
      {render_metric_card("합격률", ratio_label(summary["accepted"], summary["applicants"]), f"합격자 {summary['accepted']}명")}
      {render_metric_card("수료율", ratio_label(summary["completed"], summary["accepted"]), f"수료자 {summary['completed']}명")}
    </div>

    <div class="insight-grid">
      {"".join(
          f'''
          <div class="insight-card">
            <div class="insight-label">{html.escape(item["label"])}</div>
            <div class="insight-value">{html.escape(item["value"])}</div>
            <div class="insight-detail">{html.escape(item["detail"])}</div>
          </div>
          '''
          for item in management_insights
      )}
    </div>

    <div class="chart-grid">
      <section class="chart-card">
        <h3>프로그램별 현황</h3>
        <div class="chart-caption">신청, 합격, 수료 흐름이 많은 프로그램부터 비교합니다.</div>
        <div class="chart-canvas-wrap"><canvas id="programOverviewChart"></canvas></div>
        <div id="programChartSummary" class="chart-summary"></div>
      </section>
      <section class="chart-card">
        <h3>상태 분포</h3>
        <div class="chart-caption">현재 신청자 상태 구성을 한 번에 봅니다.</div>
        <div class="chart-canvas-wrap"><canvas id="statusDistributionChart"></canvas></div>
        <div id="statusChartSummary" class="chart-summary"></div>
      </section>
      <section class="chart-card">
        <h3>미처리 이슈 규모</h3>
        <div class="chart-caption">지금 확인할 운영 이슈의 상대적 크기를 비교합니다.</div>
        <div class="chart-canvas-wrap"><canvas id="issueBacklogChart"></canvas></div>
        <div id="issueChartSummary" class="chart-summary"></div>
      </section>
    </div>

    <div class="automation-panel">
      <section class="automation-card">
        <h3>오늘의 운영 요약</h3>
        <button id="copyDailySummary" class="automation-copy-button" type="button">요약 복사</button>
        <button id="exportAirtableSync" class="automation-copy-button" type="button">Airtable 반영 JSON 내보내기</button>
        <div class="automation-sync-note">{html.escape(airtable_sync_note)}</div>
        <div id="dailySummaryText" class="automation-summary-box"></div>
      </section>
      <section class="automation-card">
        <h3>권장 액션</h3>
        <ol class="automation-action-list">
          {"".join(f"<li>{html.escape(action)}</li>" for action in recommended_actions)}
        </ol>
      </section>
    </div>

    <div class="two-column">
      <section class="card">
        <h2>프로그램별 퍼널</h2>
        {render_program_rows(program_stats)}
      </section>
      <section class="card">
        <h2>지금 확인할 운영 이슈</h2>
        <div class="issue-panel-head">
          <div class="issue-summary-grid">
            <div class="issue-summary-card">
              <div class="issue-summary-label">전체 대상</div>
              <div id="issueSummaryTotal" class="issue-summary-value">0명</div>
            </div>
            <div class="issue-summary-card">
              <div class="issue-summary-label">오늘 완료</div>
              <div id="issueSummaryCompleted" class="issue-summary-value">0명</div>
            </div>
            <div class="issue-summary-card">
              <div class="issue-summary-label">남은 대상</div>
              <div id="issueSummaryRemaining" class="issue-summary-value">0명</div>
            </div>
            <div class="issue-summary-card">
              <div class="issue-summary-label">진행 이슈</div>
              <div id="issueSummaryActive" class="issue-summary-value">0건</div>
            </div>
          </div>
          <div class="issue-toolbar">
            <label class="issue-toggle">
              <input id="hideCompletedTargets" type="checkbox">
              <span>완료 항목 숨기기</span>
            </label>
          </div>
        </div>
        {render_action_items(action_items)}
      </section>
    </div>

    <div class="grid-2">
      <section class="card">
        <h2>심사 상태 분포</h2>
        {render_bar_rows(status_stats, "blue")}
      </section>
      <section class="card">
        <h2>합격자 수료 현황</h2>
        {render_bar_rows(completion_stats, "green") if completion_stats else '<div class="footer-note">합격자 데이터가 없어 수료 현황을 계산할 수 없습니다.</div>'}
      </section>
    </div>

    <div class="two-column">
      <section class="card">
        <h2>강사진 배정 현황</h2>
        <table>
          <thead>
            <tr><th>강사명</th><th>담당 수</th><th>담당 프로그램</th></tr>
          </thead>
          <tbody>
            {render_instructor_rows(instructors)}
          </tbody>
        </table>
      </section>
      <section class="card">
        <h2>프로그램별 핵심 수치</h2>
        <table>
          <thead>
            <tr><th>프로그램</th><th>신청</th><th>합격</th><th>수료</th><th>합격률</th><th>수료율</th></tr>
          </thead>
          <tbody>
            {"".join(
                f"<tr><td>{html.escape(item['program_name'])}</td><td>{item['applied']}</td><td>{item['accepted']}</td><td>{item['completed']}</td><td>{item['accept_rate']:.1f}%</td><td>{item['completion_rate']:.1f}%</td></tr>"
                for item in program_stats
            )}
          </tbody>
        </table>
      </section>
    </div>

    <section class="card">
      <h2>신청자 탐색</h2>
      <div class="filters">
        <input id="keyword" type="text" placeholder="이름 또는 소속 검색">
        <select id="programFilter">
          <option value="">전체 프로그램</option>
          {program_options}
        </select>
        <select id="statusFilter">
          <option value="">전체 상태</option>
          {status_options}
        </select>
      </div>
      <table id="applicantTable">
        <thead>
          <tr><th>이름</th><th>소속</th><th>연락처</th><th>프로그램</th><th>상태</th><th>수료여부</th></tr>
        </thead>
        <tbody>
          {render_applicant_rows(applicants)}
        </tbody>
      </table>
      <div id="resultCount" class="footer-note">현재 표시: {len(applicants)}명 / 전체 {len(applicants)}명</div>
    </section>
  </div>

  <script>
    const actionItems = {action_items_json};
    const recommendedActions = {recommended_actions_json};
    const airtableBaseId = {json.dumps(airtable_base_id, ensure_ascii=False)};
    const airtableSyncConfig = {airtable_sync_config_json};
    const programChartData = {program_chart_data_json};
    const statusChartData = {status_chart_data_json};
    const issueChartData = {issue_chart_data_json};
    const applicantsData = {applicants_data_json};
    const issueCompletionStorageKey = "creative-issue-completion-v1";
    const issueHideCompletedStorageKey = "creative-issue-hide-complete-v1";
    const issueExecutionStorageKey = "creative-issue-execution-v1";
    const keywordEl = document.getElementById("keyword");
    const programEl = document.getElementById("programFilter");
    const statusEl = document.getElementById("statusFilter");
    const rows = Array.from(document.querySelectorAll("#applicantTable tbody tr"));
    const resultCount = document.getElementById("resultCount");
    const hideCompletedToggle = document.getElementById("hideCompletedTargets");
    const copyDailySummaryButton = document.getElementById("copyDailySummary");
    const exportAirtableSyncButton = document.getElementById("exportAirtableSync");
    const dailySummaryText = document.getElementById("dailySummaryText");
    const programChartSummary = document.getElementById("programChartSummary");
    const statusChartSummary = document.getElementById("statusChartSummary");
    const issueChartSummary = document.getElementById("issueChartSummary");
    const issueSummaryTotal = document.getElementById("issueSummaryTotal");
    const issueSummaryCompleted = document.getElementById("issueSummaryCompleted");
    const issueSummaryRemaining = document.getElementById("issueSummaryRemaining");
    const issueSummaryActive = document.getElementById("issueSummaryActive");
    const progressElements = Array.from(document.querySelectorAll(".issue-progress"));
    const targetCheckboxes = Array.from(document.querySelectorAll(".issue-target-checkbox"));
    const targetStatusSelects = Array.from(document.querySelectorAll(".issue-target-status"));
    const targetNoteInputs = Array.from(document.querySelectorAll(".issue-target-note"));
    const targetDetailToggleButtons = Array.from(document.querySelectorAll("[data-target-detail-toggle]"));
    const copyButtons = Array.from(document.querySelectorAll(".issue-copy-button"));
    const exportButtons = Array.from(document.querySelectorAll(".issue-export-button"));
    const issueToggleButtons = Array.from(document.querySelectorAll("[data-issue-toggle]"));
    const chartInstances = {{}};
    const completionState = JSON.parse(localStorage.getItem(issueCompletionStorageKey) || "{{}}");
    const hideCompletedState = localStorage.getItem(issueHideCompletedStorageKey) === "1";
    const executionState = JSON.parse(localStorage.getItem(issueExecutionStorageKey) || "{{}}");

    function getFilteredApplicants() {{
      const keyword = keywordEl.value.trim().toLowerCase();
      const program = programEl.value;
      const status = statusEl.value;

      return applicantsData.filter((applicant) => {{
        const name = String(applicant.name || "").toLowerCase();
        const org = String(applicant.org || "").toLowerCase();
        const matchesKeyword = !keyword || name.includes(keyword) || org.includes(keyword);
        const matchesProgram = !program || applicant.program === program;
        const matchesStatus = !status || applicant.status === status;
        return matchesKeyword && matchesProgram && matchesStatus;
      }});
    }}

    function applyFilters() {{
      const filteredApplicants = getFilteredApplicants();
      const visibleKeys = new Set(
        filteredApplicants.map((applicant) => `${{applicant.name}}|${{applicant.org}}|${{applicant.program}}|${{applicant.status}}|${{applicant.completion}}`)
      );

      let visible = 0;
      rows.forEach((row) => {{
        const rowKey = `${{row.children[0]?.textContent || ""}}|${{row.children[1]?.textContent || ""}}|${{row.children[3]?.textContent || ""}}|${{row.children[4]?.textContent || ""}}|${{row.children[5]?.textContent || ""}}`;
        const show = visibleKeys.has(rowKey);
        row.style.display = show ? "" : "none";
        if (show) visible += 1;
      }});

      resultCount.textContent = `현재 표시: ${{visible}}명 / 전체 {len(applicants)}명`;
      updateCharts(filteredApplicants);
    }}

    keywordEl.addEventListener("input", applyFilters);
    programEl.addEventListener("change", applyFilters);
    statusEl.addEventListener("change", applyFilters);

    function csvEscape(value) {{
      const text = String(value ?? "");
      return `"${{text.replace(/"/g, '""')}}"`;
    }}

    function sanitizeFileName(name) {{
      return name.replace(/[\\\\/:*?"<>|]/g, "-").replace(/\\s+/g, "_");
    }}

    function buildOperationalSyncAction(target, exportedAt) {{
      if (!target || typeof target !== "object" || !target.airtable) {{
        return null;
      }}

      const targetState = executionState[target.id];
      const fields = {{}};

      if (
        airtableSyncConfig.status_field &&
        targetState &&
        Object.prototype.hasOwnProperty.call(targetState, "status")
      ) {{
        fields[airtableSyncConfig.status_field] = targetState.status || null;
      }}
      if (
        airtableSyncConfig.note_field &&
        targetState &&
        Object.prototype.hasOwnProperty.call(targetState, "note")
      ) {{
        fields[airtableSyncConfig.note_field] = targetState.note || "";
      }}
      if (airtableSyncConfig.completed_field) {{
        fields[airtableSyncConfig.completed_field] = true;
      }}
      if (airtableSyncConfig.processed_at_field) {{
        fields[airtableSyncConfig.processed_at_field] = exportedAt;
      }}

      if (!Object.keys(fields).length) {{
        return null;
      }}

      return {{
        type: "update_fields",
        table_key: target.airtable.table_key,
        record_id: target.airtable.record_id,
        applicant_name: target.title || "",
        fields,
      }};
    }}

    function getSelectedSyncActions() {{
      const exportedAt = new Date().toISOString();
      const actions = [];
      actionItems.forEach((issue) => {{
        (issue.targets || []).forEach((target) => {{
          if (!target || typeof target !== "object" || !completionState[target.id]) {{
            return;
          }}
          if (target.sync) {{
            actions.push(target.sync);
          }}
          const operationalAction = buildOperationalSyncAction(target, exportedAt);
          if (operationalAction) {{
            actions.push(operationalAction);
          }}
        }});
      }});
      return actions;
    }}

    function persistCompletionState() {{
      localStorage.setItem(issueCompletionStorageKey, JSON.stringify(completionState));
    }}

    function persistHideCompletedState(enabled) {{
      localStorage.setItem(issueHideCompletedStorageKey, enabled ? "1" : "0");
    }}

    function persistExecutionState() {{
      localStorage.setItem(issueExecutionStorageKey, JSON.stringify(executionState));
    }}

    function getIssueTargetIds(issue) {{
      return (issue.targets || [])
        .map((target) => (typeof target === "object" && target ? target.id : ""))
        .filter(Boolean);
    }}

    function buildDailySummaryText() {{
      return [
        "오늘의 운영 요약",
        `- 전체 대상: ${{issueSummaryTotal.textContent}}`,
        `- 오늘 완료: ${{issueSummaryCompleted.textContent}}`,
        `- 남은 대상: ${{issueSummaryRemaining.textContent}}`,
        `- 진행 이슈: ${{issueSummaryActive.textContent}}`,
        "",
        "권장 액션",
        ...recommendedActions.map((action, index) => `${{index + 1}}. ${{action}}`),
      ].join("\\n");
    }}

    function buildProgramMetrics(filteredApplicants) {{
      const statsMap = new Map();
      filteredApplicants.forEach((applicant) => {{
        const key = applicant.program || "미연결";
        if (!statsMap.has(key)) {{
          statsMap.set(key, {{ label: key, applied: 0, accepted: 0, completed: 0 }});
        }}
        const item = statsMap.get(key);
        item.applied += 1;
        if (applicant.status === "합격") {{
          item.accepted += 1;
        }}
        if (applicant.completion === "수료") {{
          item.completed += 1;
        }}
      }});
      return Array.from(statsMap.values())
        .sort((a, b) => b.applied - a.applied || a.label.localeCompare(b.label))
        .slice(0, 6);
    }}

    function buildStatusMetrics(filteredApplicants) {{
      const counts = new Map();
      filteredApplicants.forEach((applicant) => {{
        const key = applicant.status || "미정";
        counts.set(key, (counts.get(key) || 0) + 1);
      }});
      return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
    }}

    function renderSummaryBox(container, items) {{
      if (!container) {{
        return;
      }}
      container.innerHTML = items
        .map(
          (item) => `
            <div class="chart-stat">
              <div class="chart-stat-label">${{item.label}}</div>
              <div class="chart-stat-value">${{item.value}}</div>
            </div>
          `
        )
        .join("");
    }}

    function updateCharts(filteredApplicants) {{
      if (typeof Chart === "undefined") {{
        return;
      }}

      const totalApplicants = filteredApplicants.length;
      const filteredPrograms = buildProgramMetrics(filteredApplicants);
      const filteredStatuses = buildStatusMetrics(filteredApplicants);
      const acceptedCount = filteredApplicants.filter((item) => item.status === "합격").length;
      const completedCount = filteredApplicants.filter((item) => item.completion === "수료").length;

      if (chartInstances.programOverviewChart) {{
        chartInstances.programOverviewChart.data.labels = filteredPrograms.map((item) => item.label);
        chartInstances.programOverviewChart.data.datasets[0].data = filteredPrograms.map((item) => item.applied);
        chartInstances.programOverviewChart.data.datasets[1].data = filteredPrograms.map((item) => item.accepted);
        chartInstances.programOverviewChart.data.datasets[2].data = filteredPrograms.map((item) => item.completed);
        chartInstances.programOverviewChart.update();
      }}

      if (chartInstances.statusDistributionChart) {{
        chartInstances.statusDistributionChart.data.labels = filteredStatuses.map((item) => item[0]);
        chartInstances.statusDistributionChart.data.datasets[0].data = filteredStatuses.map((item) => item[1]);
        chartInstances.statusDistributionChart.update();
      }}

      renderSummaryBox(programChartSummary, [
        {{ label: "필터 대상", value: `${{totalApplicants}}명` }},
        {{ label: "합격률", value: totalApplicants ? `${{((acceptedCount / totalApplicants) * 100).toFixed(1)}}%` : "-" }},
        {{ label: "수료율", value: acceptedCount ? `${{((completedCount / acceptedCount) * 100).toFixed(1)}}%` : "-" }},
      ]);

      const topStatus = filteredStatuses[0];
      renderSummaryBox(statusChartSummary, [
        {{ label: "최다 상태", value: topStatus ? `${{topStatus[0]}} ${{topStatus[1]}}명` : "-" }},
        {{ label: "합격", value: `${{acceptedCount}}명` }},
        {{ label: "검토중+대기", value: `${{filteredApplicants.filter((item) => ["검토중", "대기"].includes(item.status)).length}}명` }},
      ]);

      renderSummaryBox(issueChartSummary, [
        {{ label: "미연결", value: `${{filteredApplicants.filter((item) => item.program === "미연결").length}}명` }},
        {{ label: "미수료", value: `${{filteredApplicants.filter((item) => item.status === "합격" && item.completion !== "수료").length}}명` }},
        {{ label: "상태 미입력", value: `${{filteredApplicants.filter((item) => !item.status || item.status === "미정").length}}명` }},
      ]);
    }}

    function createCharts() {{
      if (typeof Chart === "undefined") {{
        return;
      }}

      const commonGridColor = "#e8ecf4";
      const commonTickColor = "#667085";
      const getContrastTextColor = (color) => {{
        if (!color || typeof color !== "string") {{
          return "#ffffff";
        }}
        const hexMatch = color.match(/^#([0-9a-f]{{6}})$/i);
        if (hexMatch) {{
          const hex = hexMatch[1];
          const r = parseInt(hex.slice(0, 2), 16);
          const g = parseInt(hex.slice(2, 4), 16);
          const b = parseInt(hex.slice(4, 6), 16);
          const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
          return luminance > 0.62 ? "#111827" : "#ffffff";
        }}
        const rgbMatch = color.match(/^rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/i);
        if (rgbMatch) {{
          const r = Number(rgbMatch[1]);
          const g = Number(rgbMatch[2]);
          const b = Number(rgbMatch[3]);
          const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
          return luminance > 0.62 ? "#111827" : "#ffffff";
        }}
        return "#ffffff";
      }};
      const valueLabelPlugin = {{
        id: "valueLabelPlugin",
        afterDatasetsDraw(chart) {{
          const {{ ctx }} = chart;
          ctx.save();
          ctx.font = "12px Segoe UI";
          ctx.fillStyle = "#344054";
          ctx.textAlign = "center";
          ctx.textBaseline = "bottom";

          if (chart.config.type === "doughnut") {{
            const dataset = chart.data.datasets[0];
            const total = (dataset?.data || []).reduce((sum, value) => sum + Number(value || 0), 0);
            const meta = chart.getDatasetMeta(0);
            meta.data.forEach((element, index) => {{
              const rawValue = Number(dataset.data[index] || 0);
              if (!rawValue || !total) {{
                return;
              }}
              const percent = ((rawValue / total) * 100).toFixed(1);
              const point = element.tooltipPosition();
              ctx.fillStyle = getContrastTextColor(dataset.backgroundColor?.[index]);
              ctx.fillText(`${{rawValue}}명`, point.x, point.y - 2);
              ctx.fillText(`(${{percent}}%)`, point.x, point.y + 12);
            }});
            ctx.restore();
            return;
          }}

          chart.data.datasets.forEach((_dataset, datasetIndex) => {{
            const meta = chart.getDatasetMeta(datasetIndex);
            meta.data.forEach((element, index) => {{
              const value = Number(chart.data.datasets[datasetIndex].data[index] || 0);
              if (!value) {{
                return;
              }}
              if (chart.options.indexAxis === "y") {{
                const baseX = typeof element.base === "number" ? element.base : 0;
                const barWidth = Math.abs(element.x - baseX);
                const placeInside = barWidth >= 54;
                ctx.fillStyle = placeInside ? "#ffffff" : "#344054";
                ctx.textAlign = placeInside ? "right" : "left";
                ctx.textBaseline = "middle";
                ctx.fillText(`${{value}}건`, placeInside ? element.x - 8 : element.x + 8, element.y);
                ctx.textAlign = "center";
                ctx.textBaseline = "bottom";
                ctx.fillStyle = "#344054";
              }} else {{
                ctx.fillText(`${{value}}명`, element.x, element.y - 6);
              }}
            }});
          }});
          ctx.restore();
        }},
      }};

      const programCanvas = document.getElementById("programOverviewChart");
      if (programCanvas && Array.isArray(programChartData.labels) && programChartData.labels.length) {{
        chartInstances.programOverviewChart = new Chart(programCanvas, {{
          type: "bar",
          plugins: [valueLabelPlugin],
          data: {{
            labels: programChartData.labels,
            datasets: [
              {{
                label: "신청",
                data: programChartData.applied,
                backgroundColor: "rgba(199, 210, 254, 0.95)",
                borderRadius: 8,
              }},
              {{
                label: "합격",
                data: programChartData.accepted,
                backgroundColor: "rgba(79, 70, 229, 0.88)",
                borderRadius: 8,
              }},
              {{
                label: "수료",
                data: programChartData.completed,
                backgroundColor: "rgba(5, 150, 105, 0.88)",
                borderRadius: 8,
              }},
            ],
          }},
          options: {{
            responsive: true,
            maintainAspectRatio: false,
            plugins: {{
              legend: {{
                position: "top",
                labels: {{
                  color: commonTickColor,
                  usePointStyle: true,
                  boxWidth: 8,
                }},
              }},
            }},
            scales: {{
              x: {{
                grid: {{ display: false }},
                ticks: {{ color: commonTickColor }},
              }},
              y: {{
                beginAtZero: true,
                grid: {{ color: commonGridColor }},
                ticks: {{
                  color: commonTickColor,
                  precision: 0,
                  callback: (value) => `${{value}}명`,
                }},
              }},
            }},
          }},
        }});
      }}

      const statusCanvas = document.getElementById("statusDistributionChart");
      if (statusCanvas && Array.isArray(statusChartData.labels) && statusChartData.labels.length) {{
        chartInstances.statusDistributionChart = new Chart(statusCanvas, {{
          type: "doughnut",
          plugins: [valueLabelPlugin],
          data: {{
            labels: statusChartData.labels,
            datasets: [{{
              data: statusChartData.values,
              backgroundColor: [
                "#4f46e5",
                "#0ea5e9",
                "#10b981",
                "#f59e0b",
                "#ef4444",
                "#8b5cf6",
              ],
              borderColor: "#ffffff",
              borderWidth: 2,
            }}],
          }},
          options: {{
            responsive: true,
            maintainAspectRatio: false,
            cutout: "62%",
            plugins: {{
              legend: {{
                position: "bottom",
                labels: {{
                  color: commonTickColor,
                  usePointStyle: true,
                  boxWidth: 8,
                }},
              }},
            }},
          }},
        }});
      }}

      const issueCanvas = document.getElementById("issueBacklogChart");
      if (issueCanvas && Array.isArray(issueChartData.labels) && issueChartData.labels.length) {{
        chartInstances.issueBacklogChart = new Chart(issueCanvas, {{
          type: "bar",
          plugins: [valueLabelPlugin],
          data: {{
            labels: issueChartData.labels,
            datasets: [{{
              label: "미처리 건수",
              data: issueChartData.values,
              backgroundColor: "rgba(217, 119, 6, 0.82)",
              borderRadius: 8,
            }}],
          }},
          options: {{
            indexAxis: "y",
            responsive: true,
            maintainAspectRatio: false,
            plugins: {{
              legend: {{ display: false }},
            }},
            scales: {{
              x: {{
                beginAtZero: true,
                grid: {{ color: commonGridColor }},
                ticks: {{
                  color: commonTickColor,
                  precision: 0,
                  callback: (value) => `${{value}}건`,
                }},
              }},
              y: {{
                grid: {{ display: false }},
                ticks: {{ color: commonTickColor }},
              }},
            }},
          }},
        }});
      }}

      updateCharts(applicantsData);
    }}

    function updateIssueCompletionUi() {{
      const hideCompleted = Boolean(hideCompletedToggle?.checked);

      targetCheckboxes.forEach((checkbox) => {{
        const targetId = checkbox.dataset.targetId;
        const completed = Boolean(completionState[targetId]);
        const targetItem = checkbox.closest(".issue-target-item");
        checkbox.checked = completed;
        targetItem?.classList.toggle("is-complete", completed);
        targetItem?.classList.toggle("is-hidden", hideCompleted && completed);
      }});

      targetStatusSelects.forEach((selectEl) => {{
        const targetState = executionState[selectEl.dataset.targetId] || {{}};
        selectEl.value = targetState.status || "";
      }});

      targetNoteInputs.forEach((inputEl) => {{
        const targetState = executionState[inputEl.dataset.targetId] || {{}};
        inputEl.value = targetState.note || "";
      }});

      let totalTargets = 0;
      let totalCompleted = 0;
      let activeIssues = 0;
      progressElements.forEach((element) => {{
        const issue = actionItems[Number(element.dataset.issueIndex)];
        if (!issue) return;
        const targetIds = getIssueTargetIds(issue);
        const completedCount = targetIds.filter((targetId) => completionState[targetId]).length;
        element.textContent = `완료 ${{completedCount}}/${{targetIds.length}}`;
        totalTargets += targetIds.length;
        totalCompleted += completedCount;
        if (completedCount < targetIds.length) {{
          activeIssues += 1;
        }}
      }});

      const totalRemaining = Math.max(0, totalTargets - totalCompleted);
      issueSummaryTotal.textContent = `${{totalTargets}}명`;
      issueSummaryCompleted.textContent = `${{totalCompleted}}명`;
      issueSummaryRemaining.textContent = `${{totalRemaining}}명`;
      issueSummaryActive.textContent = `${{activeIssues}}건`;
      dailySummaryText.textContent = buildDailySummaryText();
    }}

    function getIssueCopyText(issue) {{
      const introByTitle = {{
        "프로그램 미연결 신청자": "안녕하세요. 크리AI티브 교육 운영팀입니다. 신청하신 프로그램 확인을 위해 연락드립니다.",
        "합격 후 수료 미처리": "안녕하세요. 크리AI티브 교육 운영팀입니다. 수료 처리 확인을 위해 연락드립니다.",
        "상태 미입력 신청자": "안녕하세요. 크리AI티브 교육 운영팀입니다. 신청 상태 확인을 위해 연락드립니다.",
      }};
      const intro = introByTitle[issue.title] || "안녕하세요. 크리AI티브 교육 운영팀입니다. 운영 이슈 확인을 위해 연락드립니다.";
      const targets = (issue.targets || []).map((target) => {{
        if (typeof target === "string") {{
          return `- ${{target}}`;
        }}
        const details = Array.isArray(target.details) ? target.details.join(" / ") : "";
        return `- ${{target.title}}${{details ? " / " + details : ""}}`;
      }});

      return [intro, "", `[${{issue.title}}]`, ...targets].join("\\n");
    }}

    async function copyIssueTemplate(issue, button) {{
      const text = getIssueCopyText(issue);
      await navigator.clipboard.writeText(text);
      const originalLabel = button.textContent;
      button.textContent = "복사 완료";
      setTimeout(() => {{
        button.textContent = originalLabel;
      }}, 1400);
    }}

    function downloadIssueCsv(issue) {{
      const rows = [["이슈", "이름", "상세1", "상세2", "상세3", "상세4", "상세5"]];
      (issue.targets || []).forEach((target) => {{
        if (typeof target === "string") {{
          rows.push([issue.title, target, "", "", "", "", ""]);
          return;
        }}
        const details = Array.isArray(target.details) ? target.details.slice(0, 5) : [];
        while (details.length < 5) details.push("");
        rows.push([issue.title, target.title || "", ...details]);
      }});

      const csv = rows.map((row) => row.map(csvEscape).join(",")).join("\\r\\n");
      const blob = new Blob(["\\ufeff" + csv], {{ type: "text/csv;charset=utf-8;" }});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = `${{sanitizeFileName(issue.title)}}.csv`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(link.href);
    }}

    function downloadAirtableSyncJson() {{
      const actions = getSelectedSyncActions();
      const payload = {{
        exported_at: new Date().toISOString(),
        base_id: airtableBaseId,
        action_count: actions.length,
        actions,
      }};
      const blob = new Blob([JSON.stringify(payload, null, 2)], {{ type: "application/json;charset=utf-8;" }});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "airtable_sync_actions.json";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(link.href);
      return actions.length;
    }}

    targetCheckboxes.forEach((checkbox) => {{
      checkbox.addEventListener("change", () => {{
        completionState[checkbox.dataset.targetId] = checkbox.checked;
        persistCompletionState();
        updateIssueCompletionUi();
      }});
    }});

    targetStatusSelects.forEach((selectEl) => {{
      selectEl.addEventListener("change", () => {{
        const targetId = selectEl.dataset.targetId;
        executionState[targetId] = {{
          ...(executionState[targetId] || {{}}),
          status: selectEl.value,
        }};
        persistExecutionState();
      }});
    }});

    targetNoteInputs.forEach((inputEl) => {{
      inputEl.addEventListener("input", () => {{
        const targetId = inputEl.dataset.targetId;
        executionState[targetId] = {{
          ...(executionState[targetId] || {{}}),
          note: inputEl.value,
        }};
        persistExecutionState();
      }});
    }});

    if (hideCompletedToggle) {{
      hideCompletedToggle.checked = hideCompletedState;
      hideCompletedToggle.addEventListener("change", () => {{
        persistHideCompletedState(hideCompletedToggle.checked);
        updateIssueCompletionUi();
      }});
    }}

    copyButtons.forEach((button) => {{
      button.addEventListener("click", async () => {{
        const issue = actionItems[Number(button.dataset.issueIndex)];
        if (!issue) return;
        try {{
          await copyIssueTemplate(issue, button);
        }} catch (_error) {{
          button.textContent = "복사 실패";
          setTimeout(() => {{
            button.textContent = "연락 템플릿 복사";
          }}, 1400);
        }}
      }});
    }});

    exportButtons.forEach((button) => {{
      button.addEventListener("click", () => {{
        const issue = actionItems[Number(button.dataset.issueIndex)];
        if (issue) {{
          downloadIssueCsv(issue);
        }}
      }});
    }});

    issueToggleButtons.forEach((button) => {{
      button.addEventListener("click", () => {{
        const issueCard = button.closest("[data-issue-card]");
        if (!issueCard) {{
          return;
        }}
        issueCard.classList.toggle("is-collapsed");
      }});
    }});

    targetDetailToggleButtons.forEach((button) => {{
      button.addEventListener("click", () => {{
        const targetItem = button.closest(".issue-target-item");
        if (!targetItem) {{
          return;
        }}
        targetItem.classList.toggle("is-collapsed");
      }});
    }});

    if (copyDailySummaryButton) {{
      copyDailySummaryButton.addEventListener("click", async () => {{
        try {{
          await navigator.clipboard.writeText(buildDailySummaryText());
          const originalLabel = copyDailySummaryButton.textContent;
          copyDailySummaryButton.textContent = "복사 완료";
          setTimeout(() => {{
            copyDailySummaryButton.textContent = originalLabel;
          }}, 1400);
        }} catch (_error) {{
          copyDailySummaryButton.textContent = "복사 실패";
          setTimeout(() => {{
            copyDailySummaryButton.textContent = "요약 복사";
          }}, 1400);
        }}
      }});
    }}

    if (exportAirtableSyncButton) {{
      exportAirtableSyncButton.addEventListener("click", () => {{
        const count = downloadAirtableSyncJson();
        const originalLabel = exportAirtableSyncButton.textContent;
        exportAirtableSyncButton.textContent = count ? `JSON ${{count}}건 내보냄` : "내보낼 대상 없음";
        setTimeout(() => {{
          exportAirtableSyncButton.textContent = originalLabel;
        }}, 1600);
      }});
    }}

    createCharts();
    updateIssueCompletionUi();
  </script>
</body>
</html>
    """


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    settings = DashboardSettings.from_env()
    airtable_sync_field_map = get_airtable_sync_field_map()

    if not settings.airtable_api_key:
        print("ERROR: .env 파일에 AIRTABLE_API_KEY가 없습니다.")
        return 1

    try:
        program_names, program_record_ids, applicant_program_field, instructors, applicants = prepare_rows(settings)
    except HTTPError as exc:
        print(f"ERROR: Airtable HTTP 오류 {exc.code}")
        return 1
    except URLError as exc:
        print(f"ERROR: Airtable 연결 실패 - {exc.reason}")
        return 1

    html_output = build_html(
        program_names,
        program_record_ids,
        applicant_program_field,
        instructors,
        applicants,
        settings.airtable_base_id,
        airtable_sync_field_map,
    )
    write_report_outputs(html_output)
    print(f"OK: 리포트 생성 완료 -> {REPORT_PATH}")
    print(f"OK: 정적 배포 파일 갱신 -> {PUBLIC_REPORT_PATH}")
    try:
        webbrowser.open(REPORT_PATH.resolve().as_uri())
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
