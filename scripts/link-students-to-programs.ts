/**
 * 선발된 수강생의 '교육과정' 텍스트를 기반으로 '교육프로그램' 링크 필드 연결
 */
import Airtable from 'airtable'

const API_KEY = process.env.AIRTABLE_API_KEY!
const BASE_ID = 'appw7KqWDQbhfmMz6'

const airtable = new Airtable({ apiKey: API_KEY })
const base = airtable.base(BASE_ID)

// 교육프로그램 레코드 ID 매핑
const PROGRAM_MAP: Record<string, string> = {
  'AI 워크플로우 컨설팅':   'recFth8YoNgRlGbW2',
  'MCP & Vibe Coding':     'recHdj4jTUAmhRKCO',
  '기업·공공기관 워크숍':   'recY5fBURibkKJp2n',
  '1인 크리에이터 과정':    'reca24fQncXC8A3mT',
  'AI 영상 생성 교육':      'recbG2PsusPfbfKZT',
  'AI 이미지 생성 교육':    'recfkdmJGcJ2M7PMi',
  '대학·교육기관 프로그램': 'recoqokQOmhtax4qu',
  '45+ 세대 인생 2막 과정': 'recwZcmGNfSBt6lNb',
}

async function main() {
  // 1. 선발된 수강생 전체 조회
  const students: { id: string; 교육과정: string; hasLink: boolean }[] = []
  await base('선발된 수강생').select({ fields: ['교육과정', '교육프로그램'] }).eachPage((records, next) => {
    for (const r of records) {
      const 교육과정 = r.get('교육과정') as string | undefined
      const 교육프로그램 = r.get('교육프로그램') as string[] | undefined
      if (교육과정) {
        students.push({ id: r.id, 교육과정, hasLink: !!(교육프로그램 && 교육프로그램.length > 0) })
      }
    }
    next()
  })

  console.log(`[INFO] 전체 수강생: ${students.length}명`)

  // 2. 링크 없는 레코드만 업데이트
  const toUpdate = students.filter(s => !s.hasLink)
  console.log(`[INFO] 교육프로그램 미연결: ${toUpdate.length}명 → 연결 시작`)

  let successCount = 0
  let failCount = 0

  // Airtable은 한 번에 최대 10개 업데이트
  for (let i = 0; i < toUpdate.length; i += 10) {
    const batch = toUpdate.slice(i, i + 10)
    const updates = batch
      .map(s => {
        const programId = PROGRAM_MAP[s.교육과정]
        if (!programId) {
          console.warn(`  [WARN] 매핑 없음: "${s.교육과정}" (id: ${s.id})`)
          failCount++
          return null
        }
        return { id: s.id, fields: { '교육프로그램': [programId] } }
      })
      .filter(Boolean) as { id: string; fields: Record<string, unknown> }[]

    if (updates.length === 0) continue

    try {
      await base('선발된 수강생').update(updates)
      successCount += updates.length
      console.log(`  [OK] ${i + 1}~${i + updates.length}번째 업데이트 완료`)
    } catch (e) {
      console.error(`  [ERROR] 배치 실패:`, e)
      failCount += updates.length
    }
  }

  console.log(`\n[완료] 성공: ${successCount}명, 실패: ${failCount}명`)
}

main().catch(console.error)
