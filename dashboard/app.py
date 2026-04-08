import streamlit as st
import requests
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import os
from datetime import datetime

# ── 페이지 설정 ──────────────────────────────────────────────
st.set_page_config(
    page_title="크리AI티브 교육관리 대시보드",
    page_icon="🎓",
    layout="wide",
)

# ── 스타일 ───────────────────────────────────────────────────
st.markdown("""
<style>
    .metric-card {
        background: #f8f9fa;
        border-radius: 12px;
        padding: 1.2rem 1.5rem;
        border-left: 4px solid #6C63FF;
    }
    .section-title {
        font-size: 1.1rem;
        font-weight: 600;
        color: #333;
        margin-bottom: 0.5rem;
    }
    .last-updated {
        color: #888;
        font-size: 0.8rem;
    }
</style>
""", unsafe_allow_html=True)

# ── 설정 ─────────────────────────────────────────────────────
AIRTABLE_PAT = os.environ.get("AIRTABLE_API_KEY", "")
BASE_ID = "appw7KqWDQbhfmMz6"
TABLES = {
    "교육프로그램": "tblUPeG66RcmcyoF2",
    "강사진":       "tbl2NmdqC6E1PyM99",
    "신청자":       "tblJJJY5bl3vpqlsL",
}

# ── 데이터 페치 ───────────────────────────────────────────────
@st.cache_data(ttl=60)
def fetch_records(table_name: str) -> list[dict]:
    """Airtable 테이블 전체 레코드 가져오기 (페이지네이션 처리)."""
    if not AIRTABLE_PAT:
        st.error("AIRTABLE_API_KEY 환경변수가 설정되지 않았습니다.")
        return []

    url = f"https://api.airtable.com/v0/{BASE_ID}/{TABLES[table_name]}"
    headers = {"Authorization": f"Bearer {AIRTABLE_PAT}"}
    records, offset = [], None

    while True:
        params = {"pageSize": 100}
        if offset:
            params["offset"] = offset
        resp = requests.get(url, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            st.error(f"API 오류 ({resp.status_code}): {resp.text[:200]}")
            break
        data = resp.json()
        records.extend(data.get("records", []))
        offset = data.get("offset")
        if not offset:
            break

    return records


def records_to_df(records: list[dict]) -> pd.DataFrame:
    rows = [{"id": r["id"], **r.get("fields", {})} for r in records]
    return pd.DataFrame(rows)


# ── 헤더 ─────────────────────────────────────────────────────
col_title, col_refresh = st.columns([5, 1])
with col_title:
    st.title("🎓 크리AI티브 교육관리 대시보드")
with col_refresh:
    st.write("")
    if st.button("🔄 새로고침", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

st.caption(f"마지막 업데이트: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · 자동 갱신 주기: 60초")
st.divider()

# ── 데이터 로드 ───────────────────────────────────────────────
with st.spinner("Airtable에서 데이터를 불러오는 중..."):
    programs_raw = fetch_records("교육프로그램")
    instructors_raw = fetch_records("강사진")
    applicants_raw = fetch_records("신청자")

df_programs    = records_to_df(programs_raw)
df_instructors = records_to_df(instructors_raw)
df_applicants  = records_to_df(applicants_raw)

# 프로그램 ID → 이름 매핑
prog_id_to_name = {r["id"]: r.get("fields", {}).get("프로그램명", "미상") for r in programs_raw}

# 신청자 교육프로그램 필드 정규화 (링크 필드 → 프로그램명)
def resolve_program(val):
    if isinstance(val, list) and val:
        return prog_id_to_name.get(val[0], "미상")
    return "미배정"

if "교육프로그램" in df_applicants.columns:
    df_applicants["프로그램명"] = df_applicants["교육프로그램"].apply(resolve_program)
else:
    df_applicants["프로그램명"] = "미배정"

# 상태 / 수료여부 결측 처리
df_applicants["상태"]   = df_applicants.get("상태",   pd.Series(dtype=str)).fillna("미정")
df_applicants["수료여부"] = df_applicants.get("수료여부", pd.Series(dtype=str)).fillna("미정")

# ── 요약 지표 ─────────────────────────────────────────────────
total_programs    = len(df_programs)
total_applicants  = len(df_applicants)
passed            = (df_applicants["상태"] == "합격").sum()
completed         = (df_applicants["수료여부"] == "수료").sum()

m1, m2, m3, m4 = st.columns(4)
m1.metric("총 교육프로그램", f"{total_programs}개")
m2.metric("총 신청자",       f"{total_applicants}명")
m3.metric("합격자",          f"{int(passed)}명", f"{int(passed)/total_applicants*100:.0f}%" if total_applicants else "")
m4.metric("수료자",          f"{int(completed)}명", f"{int(completed)/passed*100:.0f}%" if passed else "")

st.divider()

# ── 프로그램별 현황 ───────────────────────────────────────────
st.subheader("📊 프로그램별 신청 현황")

prog_stats = (
    df_applicants.groupby("프로그램명")
    .agg(
        전체=("이름", "count"),
        합격=("상태", lambda x: (x == "합격").sum()),
        수료=("수료여부", lambda x: (x == "수료").sum()),
    )
    .reset_index()
    .sort_values("전체", ascending=False)
)

chart_col, table_col = st.columns([3, 2])

with chart_col:
    fig = go.Figure()
    fig.add_bar(name="전체 신청", x=prog_stats["프로그램명"], y=prog_stats["전체"],
                marker_color="#ADB5E6")
    fig.add_bar(name="합격",     x=prog_stats["프로그램명"], y=prog_stats["합격"],
                marker_color="#6C63FF")
    fig.add_bar(name="수료",     x=prog_stats["프로그램명"], y=prog_stats["수료"],
                marker_color="#43B89C")
    fig.update_layout(
        barmode="group",
        xaxis_tickangle=-30,
        margin=dict(t=20, b=80),
        legend=dict(orientation="h", y=1.1),
        height=380,
    )
    st.plotly_chart(fig, use_container_width=True)

with table_col:
    prog_stats_display = prog_stats.copy()
    prog_stats_display["합격률"] = (prog_stats["합격"] / prog_stats["전체"] * 100).round(1).astype(str) + "%"
    st.dataframe(
        prog_stats_display[["프로그램명", "전체", "합격", "수료", "합격률"]],
        use_container_width=True,
        hide_index=True,
        height=380,
    )

st.divider()

# ── 신청자 상태 & 수료여부 파이 ──────────────────────────────
pie1_col, pie2_col = st.columns(2)

with pie1_col:
    st.subheader("🟣 신청자 상태 분포")
    status_counts = df_applicants["상태"].value_counts().reset_index()
    status_counts.columns = ["상태", "인원"]
    fig_pie1 = px.pie(
        status_counts, names="상태", values="인원",
        color_discrete_sequence=px.colors.sequential.Purples_r,
        hole=0.4,
    )
    fig_pie1.update_traces(textposition="inside", textinfo="percent+label")
    fig_pie1.update_layout(showlegend=False, margin=dict(t=10, b=10), height=300)
    st.plotly_chart(fig_pie1, use_container_width=True)

with pie2_col:
    st.subheader("🟢 수료 현황")
    # 합격자 중 수료여부만 의미있음
    passed_df = df_applicants[df_applicants["상태"] == "합격"]
    comp_counts = passed_df["수료여부"].value_counts().reset_index()
    comp_counts.columns = ["수료여부", "인원"]
    fig_pie2 = px.pie(
        comp_counts, names="수료여부", values="인원",
        color_discrete_sequence=["#43B89C", "#E8E8E8", "#F4A261"],
        hole=0.4,
    )
    fig_pie2.update_traces(textposition="inside", textinfo="percent+label")
    fig_pie2.update_layout(showlegend=False, margin=dict(t=10, b=10), height=300)
    st.plotly_chart(fig_pie2, use_container_width=True)

st.divider()

# ── 강사진 배정 현황 ──────────────────────────────────────────
st.subheader("👨‍🏫 강사진 배정 현황")

def resolve_programs(val):
    if isinstance(val, list):
        return ", ".join(prog_id_to_name.get(pid, "미상") for pid in val)
    return "미배정"

df_instructors["담당 프로그램"] = df_instructors.get("교육프로그램", pd.Series(dtype=object)).apply(resolve_programs)
df_instructors["담당 수"] = df_instructors.get("교육프로그램", pd.Series(dtype=object)).apply(
    lambda v: len(v) if isinstance(v, list) else 0
)

display_cols = [c for c in ["이름", "담당 프로그램", "담당 수"] if c in df_instructors.columns or c in ["담당 프로그램", "담당 수"]]
st.dataframe(
    df_instructors[display_cols].sort_values("담당 수", ascending=False),
    use_container_width=True,
    hide_index=True,
)

st.divider()

# ── 신청자 전체 목록 (검색 포함) ──────────────────────────────
st.subheader("📋 신청자 목록")

search_col, filter_col1, filter_col2 = st.columns([3, 2, 2])

with search_col:
    search = st.text_input("이름 / 소속 검색", placeholder="검색어 입력...")

with filter_col1:
    prog_options = ["전체"] + sorted(df_applicants["프로그램명"].unique().tolist())
    selected_prog = st.selectbox("프로그램 필터", prog_options)

with filter_col2:
    status_options = ["전체"] + sorted(df_applicants["상태"].unique().tolist())
    selected_status = st.selectbox("상태 필터", status_options)

filtered = df_applicants.copy()
if search:
    mask = (
        filtered.get("이름", pd.Series(dtype=str)).astype(str).str.contains(search, na=False) |
        filtered.get("소속", pd.Series(dtype=str)).astype(str).str.contains(search, na=False)
    )
    filtered = filtered[mask]
if selected_prog != "전체":
    filtered = filtered[filtered["프로그램명"] == selected_prog]
if selected_status != "전체":
    filtered = filtered[filtered["상태"] == selected_status]

show_cols = [c for c in ["이름", "소속", "프로그램명", "상태", "수료여부"] if c in filtered.columns]
st.dataframe(filtered[show_cols], use_container_width=True, hide_index=True)
st.caption(f"표시 중: {len(filtered)}명 / 전체 {total_applicants}명")
