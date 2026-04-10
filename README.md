# 크리AI티브 교육 운영 리포트

로컬 PC에서 실행하는 내부 HTML 리포트입니다. Airtable 데이터를 읽어서 대표용 KPI, 프로그램별 퍼널, 운영 리스크, 신청자 목록을 한 번에 생성합니다.

## 준비

1. Python 3.14 환경
2. 프로젝트 루트에 `.env` 파일 준비

예시:

```env
AIRTABLE_API_KEY=your_airtable_pat
AIRTABLE_BASE_ID=appw7KqWDQbhfmMz6
AIRTABLE_APPLICANT_EXECUTION_STATUS_FIELD=
AIRTABLE_APPLICANT_OPERATION_NOTE_FIELD=
AIRTABLE_APPLICANT_COMPLETED_FIELD=
AIRTABLE_APPLICANT_PROCESSED_AT_FIELD=
```

위 4개 필드는 선택 사항입니다. 설정하면 HTML 리포트에서 체크한 처리 결과를 Airtable 업데이트용 JSON으로 함께 내보낼 수 있습니다.

## 실행

방법 1:

```powershell
python dashboard\generate_report.py
```

방법 2:

프로젝트 루트의 `실행.bat` 더블클릭

실행하면 `dashboard/report.html`이 생성되고 기본 브라우저로 열립니다.
같은 내용이 `public/index.html`에도 함께 생성되어 Vercel 정적 배포에 바로 사용할 수 있습니다.

## Vercel 배포

리포트를 최신 데이터로 다시 만든 뒤 `public/index.html`이 갱신된 상태에서 배포합니다.

```powershell
python dashboard\generate_report.py
vercel --prod
```

중요:

- 현재 구조는 Airtable 데이터를 빌드 시점에 HTML로 고정하는 정적 배포 방식입니다.
- Airtable 데이터가 바뀌면 다시 `python dashboard\generate_report.py`를 실행한 뒤 재배포해야 합니다.

## Airtable 반영 흐름

1. HTML 리포트에서 필요한 항목을 체크하고 `airtable_sync_actions.json`을 내보냅니다.
2. 기본 다운로드 폴더에 저장했다면 아래 명령만 실행하면 됩니다.

```powershell
python dashboard\apply_airtable_sync.py
```

3. 다른 위치에 저장했다면 JSON 경로를 직접 넘깁니다.

```powershell
python dashboard\apply_airtable_sync.py C:\path\to\airtable_sync_actions.json
```

## 현재 화면 구성

- 상단 KPI: 운영 프로그램 수, 전체 신청자 수, 합격률, 수료율
- 프로그램별 퍼널
- 운영 이슈 카드
- 심사 상태 분포
- 합격자 수료 현황
- 강사진 배정 현황
- 신청자 탐색

## 운영 원칙

- 외부 배포 없이 로컬 전용으로 사용
- Airtable 데이터는 읽기 전용으로 조회
- 실제 데이터 수정 작업은 별도 스크립트에서만 수행
