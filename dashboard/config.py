from __future__ import annotations

import os
from dataclasses import dataclass


TABLE_IDS = {
    "programs": "tblUPeG66RcmcyoF2",
    "instructors": "tbl2NmdqC6E1PyM99",
    "applicants": "tblJJJY5bl3vpqlsL",
}


DASHBOARD_TABLES = {
    "program_name": ["프로그램명", "교육프로그램명", "이름"],
    "applicant_program_links": ["교육프로그램", "프로그램", "프로그램 링크"],
    "applicant_status": ["상태", "심사상태"],
    "applicant_completion": ["수료여부", "수료 상태"],
    "person_name": ["이름", "성명"],
    "person_org": ["소속", "회사", "기관명"],
    "person_phone": ["연락처", "휴대폰", "전화번호"],
    "instructor_program_links": ["교육프로그램", "프로그램", "담당프로그램"],
}


@dataclass(frozen=True)
class DashboardSettings:
    airtable_api_key: str
    airtable_base_id: str
    table_ids: dict[str, str]

    @classmethod
    def from_env(cls) -> "DashboardSettings":
        return cls(
            airtable_api_key=os.environ.get("AIRTABLE_API_KEY", "").strip(),
            airtable_base_id=os.environ.get("AIRTABLE_BASE_ID", "appw7KqWDQbhfmMz6").strip(),
            table_ids=TABLE_IDS,
        )
