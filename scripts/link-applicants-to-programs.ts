/**
 * 신청자 테이블에서 상태='합격'인 레코드의 교육프로그램 링크 필드 연결
 */
import Airtable from 'airtable'

const API_KEY = process.env.AIRTABLE_API_KEY!
const BASE_ID = 'appw7KqWDQbhfmMz6'

const airtable = new Airtable({ apiKey: API_KEY })
const base = airtable.base(BASE_ID)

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
  const toUpdate: { id: string; 신청프로그램: string }[] = []
  let skipped = 0

  await base('신청자')
    .select({ filterByFormula: '{상태} = "합격"', fields: ['이름', '신청프로그램', '교육프로그램'] })
    .eachPage((records, next) => {
      for (const r of records) {
        const 신청프로그램 = r.get('신청프로그램') as string | undefined
        const 교육프로그램 = r.get('교육프로그램') as string[] | undefined
        if (!신청프로그램) { skipped++; continue }
        if (교육프로그램 && 교육프로그램.length > 0) { skipped++; continue }
        toUpdate.push({ id: r.id, 신청프로그램 })
      }
      next()
    })

  console.log(`[INFO] 합격 & 미연결: ${toUpdate.length}명 / 이미 연결됨: ${skipped}명`)

  let success = 0, fail = 0
  for (let i = 0; i < toUpdate.length; i += 10) {
    const batch = toUpdate.slice(i, i + 10)
    const updates = batch.map(s => {
      const pid = PROGRAM_MAP[s.신청프로그램]
      if (!pid) { console.warn(`  [WARN] 매핑 없음: "${s.신청프로그램}"`); fail++; return null }
      return { id: s.id, fields: { '교육프로그램': [pid] } }
    }).filter(Boolean) as { id: string; fields: Record<string, unknown> }[]

    if (!updates.length) continue
    try {
      await base('신청자').update(updates)
      success += updates.length
      console.log(`  [OK] ${i + 1}~${i + updates.length}번째 완료`)
    } catch (e) {
      console.error(`  [ERROR]`, e)
      fail += updates.length
    }
  }

  console.log(`\n[완료] 성공: ${success}명, 실패: ${fail}명`)
}

main().catch(console.error)
