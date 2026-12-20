# 테스트 결과 (2026-12-18 08:37, PostgreSQL 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1))

| ID | 결과 | 실제 결과 |
|---|---|---|
| TEST-01 | 통과 | job SUCCEEDED, charged 20. 원장 [('HOLD', -30), ('RELEASE', 10)]. 잔액 1570→1550 (차이 -20) |
| TEST-02 | 통과 | '잔액이 부족합니다 (필요 100, 잔액 50)'. job·원장 행 수 (1200, 2380)→(1200, 2380), 잔액 50→50 |
| TEST-03 | 통과 | est 0 → '예상 시간은 1~720분이어야 합니다', est 721 → '예상 시간은 1~720분이어야 합니다'. 인젝션 문자열 제목 그대로 저장=True, job 테이블 유지=True |
| TEST-04 | 통과 | 성공 1건, 실패 1건(잔액 부족). 잔액 60→0, 새 HOLD 1건 |
| TEST-05 | 통과 | 배정 4건, 서로 다른 작업 4개, RUNNING 4건, 워커당 최대 1건 |
| TEST-06 | 통과 | 배정 순서 ['park', 'kang', 'seo', 'lee']. 조회한 (단계, 순번) {'park': (1, 1), 'kang': (2, 2), 'seo': (3, 3), 'lee': (3, 4)} |
| TEST-07 | 통과 | RUNNING {'jung': 1, 'lee': 2}, lee 세 번째 작업 QUEUED, 4번째 워커 배정 결과 없음(상한으로 건너뜀) |
| TEST-08 | 통과 | '본인 작업의 긴급 신청은 승인·거절할 수 없습니다 (ck_no_self_approval)'. decision PENDING |
| TEST-09 | 통과 | 3건 등록 후 4번째 '이번 학기 긴급 신청 한도(3회)를 모두 사용했습니다'. priority_request 3행 |
| TEST-10 | 통과 | 5회 반복: SUCCEEDED·성공 1·RELEASE 1; CANCELLED·성공 1·RELEASE 1; CANCELLED·성공 1·RELEASE 1; CANCELLED·성공 1·RELEASE 1; CANCELLED·성공 1·RELEASE 1. 감사 불일치 0건 |
| TEST-11 | 통과 | gpu3 kill -9 → 회수 [(1201, 1, 2)]; gpu2 kill -9 → 회수 [(1201, 30)]. 최종 FAILED(SYSTEM), 시도 2회, 과금 0, 원장 [('HOLD', -30), ('RELEASE', 30)] |
| TEST-12 | 통과 | 강제 종료 직후 (상태, 잔액, RELEASE) ('RUNNING', 1540, 0)→('RUNNING', 1540, 0) (변화 없음). 재정산 1회차 '정산 성공 · 반환 15', 2회차 '작업 1201번은 이미 처리된 작업입니다 (취소·회수·정산 완료)'. 최종 ('SUCCEEDED', 1555, 1), 감사 불일치 0건 |
| TEST-13 | 통과 | 성공 1건·VersionConflict 1건. version 1→2, aging 120(한쪽 값만 반영) |
| TEST-14 | 통과 | 20회씩 동시 실행. 기대 잔액 2,970, 실제 2,970, 감사 불일치 0건 |
| TEST-15 | 통과 | 규칙(job→wallet) 20회: 교착 0건 {'신청 / 다른 작업/없음': 19, '신청 / 배정': 1}. 대조군(wallet→job) 5회: 교착 5건 → 잠금 순서 규칙이 교착을 막음을 확인 |
| TEST-16 | 통과 | 1회차 '대기·실행 중인 작업 1건이 남아 있어 마감할 수 없습니다', 변화 없음=True. 2회차: 9명 소멸, 소멸 전 잔액 합 26,855 = EXPIRE 합 26,855, 마감 후 잔액 합 0, closed_at 기록=True |
| TEST-17 | 통과 | 제출·배정·완료·취소·조정·강제 종료 시나리오 실행 후 작업 1,208건 감사: 잔액-원장 0건, 작업-원장 0건 |
| TEST-18 | 통과 | job 11,200행(최근 7일 931행). 없음: ->  Seq Scan on job j  (cost=0.00..428.00 rows=932 width=12)… Execution Time: 1.799 ms, Buffers: shared hit=204. 있음: Index Only Scan using ix_job_usage… Execution Time: 0.159 ms, Buffers: shared hit=13 |
| TEST-19 | 통과 | 취소 '작업 1201번은 없거나, 본인 작업이 아니거나, 이미 종료되었습니다', 조회 '작업 1201번을 찾을 수 없습니다'. 작업 상태 QUEUED 그대로 |
| TEST-20 | 통과 | 빈 DB gpuq_test 생성 → init '스키마 생성 완료 · 초기 데이터 입력 완료' → submit '작업 1201번 제출됨 · 예치 30 · 남은 잔액 1,540' → worker '[worker-gpu0] 완료: 작업 1201번 · 사용 20분 · 반환 10' → audit '지갑 9개 · 잔액-원장 불일치 0건' |
