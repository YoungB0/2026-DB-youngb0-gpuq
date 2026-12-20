# 사용자 시나리오 — 연구실 공용 GPU 서버 작업 배분 시스템 (gpuq)

| 항목 | 내용 |
|---|---|
| 팀명 | youngb0 (1인 팀) |
| 팀원 (이름/학번) | 조정민 (학번은 이클래스 제출본에 기재) |
| 제출일 | 2026-12-18 (v1: 2026-11-30) |
| 문서 버전 | v2 (최종) |

관련 문서: `youngb0_spec.xlsx`(REQ·FEAT·FUNC·QRY·TEST), `youngb0_erd.pdf`(ERD). 이 문서의 테이블 이름, QRY 번호, REQ 번호는 두 문서와 같습니다.

## 1. 프로젝트 개요

가상의 학과 연구실에서 GPU 4장이 달린 서버 한 대를 학생 여럿이 나눠 쓰는 상황을 가정합니다. 실제 연구실에서는 메신저나 공유 엑셀로 순번을 정하다가 독점, 새치기, 마감 직전 몰림으로 다툼이 생기곤 합니다. gpuq는 학생이 작업을 대기열에 제출하면 학기마다 똑같이 받은 크레딧(1크레딧 = GPU 1장 1분)을 예치하고, 정해진 배분 규칙에 따라 GPU를 배정한 뒤 실제 사용분만 정산합니다.

핵심 아이디어는 두 가지입니다. 첫째, **누가 먼저 쓰는가**를 선착순·사용량·마감 사이의 형평성 판단으로 정하고, 그 판단을 SQL 정렬식과 제약조건으로 옮깁니다(6장 설계 결정 기록). 둘째, 크레딧과 작업 상태는 동시 요청, 워커 중단, 프로그램 강제 종료가 일어나도 어긋나지 않도록 트랜잭션, 행 잠금, 조건부 갱신, 제약조건으로 보장합니다. 실제 GPU 연산은 하지 않고 모의 워커 프로세스로 대신합니다.

## 2. 사용자

| 사용자 | 설명 | 데이터 접근 범위 |
|---|---|---|
| 학생 (STUDENT) | 학습·렌더링 작업을 제출하고 결과를 기다리는 연구실 구성원 | 본인 작업 등록·취소·조회, 본인 지갑·원장 조회, 본인 작업 긴급 신청 |
| 관리자 (ADMIN, 조교) | 서버 운영을 맡은 조교. 본인도 GPU를 쓰는 학생이므로 학생 기능을 모두 사용 | 학생 기능 + 사용자 등록, 학기 생성·지급·마감, 규칙 설정 변경, 크레딧 조정, 긴급 승인·거절(본인 작업 제외), 전체 통계·감사 |
| 워커 (외부 시스템) | GPU 1장당 1개씩 뜨는 모의 실행 프로세스 | 대기 작업 배정, 실행 중 작업의 점유 연장, 완료·실패 보고 |
| 시스템 배치 | 주기적으로 도는 정리 프로세스 | 점유 만료 작업 회수(대기열 복귀 또는 실패 처리) |

### 2.1 유스케이스 다이어그램

```mermaid
flowchart TB
    S((학생))
    A((관리자<br/>조교))
    W((워커<br/>외부 시스템))
    B((시스템<br/>배치))

    subgraph gpuq [gpuq 시스템]
        direction TB
        subgraph g1 [학생 기능]
            direction TB
            UC1([작업 제출])
            UC2([작업 취소])
            UC3([내 작업·이력 조회])
            UC4([대기 순번 조회])
            UC5([잔액·원장 조회])
            UC6([긴급 신청])
        end
        subgraph g2 [관리자 기능]
            direction TB
            UC7([긴급 승인·거절])
            UC8([사용자 등록])
            UC9([학기 생성·크레딧 지급])
            UC10([학기 마감·소멸])
            UC11([규칙 설정 변경])
            UC12([크레딧 조정])
            UC13([통계·무결성 감사])
        end
        subgraph g3 [워커·배치 기능]
            direction TB
            UC14([작업 배정])
            UC15([점유 연장])
            UC16([완료·실패 정산])
            UC17([점유 만료 회수])
        end
        UCL([로그인·권한 확인])
    end

    S --- UC1 & UC2 & UC3 & UC4 & UC5 & UC6
    A --- UC7 & UC8 & UC9 & UC10 & UC11 & UC12 & UC13
    A -. "일반화(학생 기능 사용)" .-> S
    UC14 & UC15 & UC16 --- W
    UC17 --- B
    g1 -. include .-> UCL
    g2 -. include .-> UCL
    UC17 -. include .-> UC16
```

> 관리자는 학생을 일반화한 행위자입니다(점선: 학생 기능 상속). 학생·관리자 기능은 모두 로그인·권한 확인을 포함합니다.

## 3. 시나리오

시나리오는 유형별로 나눴습니다. 최종 시연에서 요구하는 항목은 아래 시나리오가 맡습니다.

| 유형 | 시나리오 | 시연 요구 항목 |
|---|---|---|
| 정상 | SC-01 ~ SC-04 | 정상 실행과 결과 검증 |
| 형평성 | SC-05 ~ SC-10 | (배분 규칙의 판단 근거) |
| 예외(잘못된 입력) | SC-07, SC-08, SC-11 | 잘못된 입력 |
| 동시성 | SC-12 ~ SC-15 | 동시 트랜잭션, 갱신 손실, 교착 상태 |
| 중단·롤백 | SC-16, SC-17 | 실행 중 중단(롤백) |
| 관리자 | SC-18 ~ SC-20 | 재현·통계·감사 |

> 실행 예시의 `./gpuq`는 Python CLI입니다. 모든 명령은 `--as <로그인 이름>`으로 사용자를 지정하고 비밀번호를 입력받습니다(예시에서는 비밀번호 줄을 생략). 숫자는 `seed.sql` 기준 예시이고, 워커의 시작 메시지는 생략했습니다. 최근 사용량은 초기 데이터를 넣은 시각에 따라 조금 달라집니다.

### SC-01. 작업 제출

- **사용자**: 학생 lee
- **상황**: 논문 실험용 모델 학습을 GPU에서 돌려야 함
- **목표**: 작업을 대기열에 올리고 크레딧을 예치함 (REQ-01, REQ-19)

**진행 흐름**

1. lee가 제목, 모의 명령, 예상 시간(60분)을 입력한다.
2. 현재 학기 설정을 읽어 예상 시간이 `max_est_minutes`(720) 이하인지 확인한다. (`semester` 조회, QRY-04)
3. 트랜잭션을 시작한다. 잔액이 60 이상일 때만 60을 차감한다. (`wallet` 조건부 UPDATE, QRY-05)
4. 작업을 `QUEUED`로 등록하고, 원장에 `HOLD -60`, 이력에 `→QUEUED`를 남긴 뒤 커밋한다. (`job`, `credit_ledger`, `job_event` INSERT, QRY-06~08)

**실행 예시**

```bash
$ ./gpuq submit --as lee --title "ResNet 학습" --cmd sim:ok:40 --est 60
Password:
작업 1201번 제출됨 · 예치 60 · 남은 잔액 1,510
```

**결과**: `job` 1행(QUEUED), `credit_ledger` 1행(HOLD -60), `job_event` 1행이 추가되고 `wallet.balance`가 60 줄어든다.

### SC-02. 작업 배정, 실행, 완료 정산

- **사용자**: 워커 worker-gpu0
- **상황**: GPU0이 비어서 다음 작업을 가져감
- **목표**: 규칙대로 작업을 배정받아 실행하고, 실제 사용분만 정산함 (REQ-03, REQ-06)

**진행 흐름**

1. 워커가 3단계 정렬식으로 후보 1건을 `FOR UPDATE SKIP LOCKED`로 잠근다. (QRY-21)
2. 그 학생의 지갑 행을 잠그고 실행 중 작업 수가 상한 미만인지 다시 확인한다. (QRY-16, QRY-22)
3. 작업을 `RUNNING`으로 바꾸고 점유 만료 시각(30초 뒤)을 기록한 뒤 커밋한다. (QRY-23, QRY-08)
4. 실행 중에는 10초마다 점유를 연장한다. (QRY-24, QRY-25)
5. 40분 만에 끝나면 한 트랜잭션에서 `SUCCEEDED`, 과금 40으로 바꾸고, 남은 20을 지갑에 돌려주고 원장 `RELEASE +20`을 남긴다. (QRY-26, QRY-10, QRY-07, QRY-08)

**실행 예시**

```bash
$ ./gpuq worker run gpu0 --once
[worker-gpu0] 배정: 작업 1201번 (user_id=2, 예상 60분, 시도 1, 명령 sim:ok:40)
[worker-gpu0] 완료: 작업 1201번 · 사용 40분 · 반환 20
```

**결과**: `job` 1201번이 SUCCEEDED, `charged_minutes` = 40이 된다. 지갑은 SC-01 대비 +20(최종적으로 제출 전보다 40 감소)이다. 원장은 HOLD -60, RELEASE +20 두 줄이다.

### SC-03. 내 작업, 잔액, 원장 조회

- **사용자**: 학생 lee
- **상황**: 이번 주 작업이 어떻게 됐는지, 크레딧이 얼마 남았는지 확인
- **목표**: 조건 검색과 페이지 나누기로 본인 데이터만 조회 (REQ-13, REQ-16, REQ-20)

**진행 흐름**

1. 상태·제목 키워드·기간 조건으로 본인 작업 목록을 조회한다. `user_id`는 세션에서 넣으므로 남의 작업은 나오지 않는다. (`job` LEFT JOIN `priority_request`, QRY-11)
2. 작업 하나의 상태 이력을 조회한다. (`job_event` JOIN `job`, QRY-48)
3. 잔액, 예치 중 금액, 원장(누적 잔액 포함)을 조회한다. (QRY-13, QRY-14)

**실행 예시**

```bash
$ ./gpuq jobs --as lee --status SUCCEEDED --keyword resnet --sort submitted --page 1
 job_id | title       | status    | est | charged | submitted        | finished         | priority
--------+-------------+-----------+-----+---------+------------------+------------------+----------
 1201   | ResNet 학습 | SUCCEEDED | 60  | 40      | 2026-12-20 21:55 | 2026-12-20 21:55 |
(1행)
$ ./gpuq wallet --as lee
학기 2026-2 · 잔액 1,530 · 예치 중 0 · 학기 지급 6,000
```

**결과**: 조회만 하므로 데이터 변화는 없다. 키워드에 `%`, `'` 같은 문자가 있어도 매개변수 바인딩과 이스케이프 때문에 문자열로만 처리된다.

### SC-04. 대기 중인 작업 취소

- **사용자**: 학생 park
- **상황**: 하이퍼파라미터를 잘못 넣은 걸 배정 전에 발견
- **목표**: 작업을 취소하고 예치금을 전액 돌려받음 (REQ-08)

**진행 흐름**

1. 본인 작업이면서 `QUEUED` 또는 `RUNNING`인 행만 잠그며 `CANCELLED`로 바꾼다. 대기 중이었으므로 과금은 0이다. (QRY-09)
2. 같은 트랜잭션에서 예치금 전액을 지갑에 돌려주고 원장 `RELEASE`, 이력을 남긴다. (QRY-10, QRY-07, QRY-08)

**실행 예시**

```bash
$ ./gpuq cancel --as park 1203
작업 1203번 취소됨 · 과금 0분 · 반환 30
```

**결과**: `job`은 CANCELLED(과금 0)이 되고, 원장은 HOLD -30, RELEASE +30이며, 잔액은 제출 전과 같다.

### SC-05. 사용량이 적은 학생이 먼저 배정됨

- **사용자**: 학생 lee, seo / 시스템(워커)
- **상황**: 최근 7일 동안 lee는 385분, seo는 155분을 썼다. 두 사람이 비슷한 시각에 일반 작업을 제출했고 GPU는 1장만 비어 있다.
- **목표**: "덜 쓴 사람 먼저" 규칙대로 seo가 먼저 배정되고, lee는 이유를 확인할 수 있음 (REQ-03, REQ-13)

**진행 흐름**

1. 두 작업 모두 3단계(일반)이다. 같은 단계 안에서는 최근 사용량이 적은 순으로 정렬한다. (QRY-21)
2. lee가 순번 조회를 하면 배정과 같은 정렬식으로 단계, 순번, 본인의 최근 사용량을 보여 준다. (QRY-12)

**실행 예시**

```bash
$ ./gpuq queue --as lee 1203
작업 1203번 · 단계 3(일반) · 대기 순번 2 · 최근 사용량 385분
$ ./gpuq queue --as seo 1204
작업 1204번 · 단계 3(일반) · 대기 순번 1 · 최근 사용량 155분
```

**결과**: seo의 작업이 RUNNING, lee의 작업은 QUEUED로 남는다. lee의 작업이 180분 이상 기다리면 2단계로 올라가므로 무한정 밀리지는 않는다(SC-09).

### SC-06. 긴급 신청, 조교 승인, 우선 배정

- **사용자**: 학생 park, 관리자 ta_kim
- **상황**: park의 학회 논문 마감이 이틀 뒤인데 대기열이 길다.
- **목표**: 사유와 마감을 근거로 우선 배정받음 (REQ-10, REQ-03)

**진행 흐름**

1. park이 대기 중인 작업에 사유와 마감 시각을 적어 신청한다. 작업 행(1순위) → 지갑 행(2순위) 순서로 잠그고, 이번 학기 신청 횟수가 3회 미만인지 확인한 뒤 등록한다. (QRY-15, QRY-16, QRY-17, QRY-18)
2. ta_kim이 승인 대기 목록을 마감 순으로 보고 승인한다. (QRY-19, QRY-20)
3. 다음 배정에서 이 작업은 1단계로 분류되어 가장 먼저 배정된다. (QRY-21)

**실행 예시**

```bash
$ ./gpuq priority request --as park 1205 --reason "ICML 워크숍 마감 12/22 09:00" --deadline "2026-12-22 09:00"
긴급 신청 1번 등록 · 이번 학기 사용 1/3회
$ ./gpuq admin priority list --as ta_kim
 req | job  | user | title     | est | reason                       | deadline         | requested
-----+------+------+-----------+-----+------------------------------+------------------+------------------
 1   | 1205 | park | 논문 실험 | 30  | ICML 워크숍 마감 12/22 09:00 | 2026-12-22 09:00 | 2026-12-20 21:55
(1행)
$ ./gpuq admin priority approve --as ta_kim 1
신청 1번 승인됨
```

**결과**: `priority_request` 1행(APPROVED, decided_by = ta_kim)이 생긴다. 요금은 일반 작업과 같다(설계 결정 D2).

### SC-07. 조교가 본인 작업을 긴급 승인하려다 거부됨 (예외)

- **사용자**: 관리자 ta_kim
- **상황**: 조교 본인도 마감이 급해 자기 작업을 긴급 신청하고 스스로 승인하려 한다.
- **기대 동작**: 이해충돌이므로 DB 제약조건이 거부하고, 신청은 대기 상태로 남아 다른 관리자의 심사를 기다린다. (REQ-10, REQ-20)

**진행 흐름**

1. ta_kim의 긴급 신청은 일반 학생과 똑같이 등록된다.
2. 승인 UPDATE가 `CONSTRAINT ck_no_self_approval CHECK (decided_by <> requester_id)`를 위반한다. 응용은 이 오류를 "본인 작업은 승인할 수 없음"으로 바꿔 보여 주고 ROLLBACK한다. (QRY-20)

**실행 예시**

```bash
$ ./gpuq admin priority approve --as ta_kim 8
오류: 본인 작업의 긴급 신청은 승인·거절할 수 없습니다 (ck_no_self_approval)
```

**결과**: `priority_request` 8번은 PENDING 그대로이고, 다른 변화는 없다. 응용에서 검사를 빠뜨려도 DB가 막는다.

### SC-08. 학기 긴급 신청 한도를 넘어 거부됨 (예외)

- **사용자**: 학생 choi
- **상황**: 이번 학기에 이미 3번 신청했다(1번은 거절됨).
- **기대 동작**: 4번째 신청은 거부한다. 거절된 신청도 횟수에 들어간다(남발 방지, 설계 결정 D1). (REQ-10)

**진행 흐름**

1. 작업 행과 지갑 행을 잠근 뒤 학기 신청 횟수를 센다. 지갑 잠금 덕분에 두 창에서 동시에 신청해도 횟수를 둘 다 2로 읽는 일이 없다. (QRY-15, QRY-16, QRY-17)
2. 3 이상이면 등록하지 않고 ROLLBACK한다.

**실행 예시**

```bash
$ ./gpuq priority request --as choi 1220 --reason "졸업 논문 심사 자료" --deadline "2026-12-10 18:00"
오류: 이번 학기 긴급 신청 한도(3회)를 모두 사용했습니다
```

**결과**: `priority_request` 행 수 변화 없음.

### SC-09. 오래 기다린 작업이 승격됨

- **사용자**: 시스템(워커), 학생 kang
- **상황**: kang은 최근 사용량이 많아 계속 3단계 뒤쪽으로 밀렸고, 제출한 지 3시간이 지났다.
- **목표**: 굶주림(starvation) 없이 언젠가는 배정됨 (REQ-03)

**진행 흐름**

1. 배정 정렬식에서 `submitted_at`이 `aging_minutes`(180분)보다 오래된 작업은 2단계가 된다. 2단계 안에서는 사용량을 보지 않고 제출 순으로 정렬한다. (QRY-21)
2. 따라서 새로 들어온 3단계 작업보다 먼저 배정된다.

**실행 예시**

```bash
$ ./gpuq queue --as kang 1205
작업 1205번 · 단계 2(장기 대기) · 대기 순번 1 · 최근 사용량 161분
```

**결과**: kang의 작업이 다음 배정 대상이 된다. 사용량 기준 규칙의 한계(많이 쓰는 사람이 계속 밀림)를 이 단계가 보완한다.

### SC-10. 동시 실행 상한에 걸린 학생은 건너뛰고 배정

- **사용자**: 워커, 학생 lee, jung
- **상황**: `max_running_per_user` = 2. lee의 작업 2개가 이미 실행 중이고, lee의 세 번째 작업이 정렬상 맨 앞이다.
- **목표**: 한 사람이 GPU를 독점하지 못하게 lee의 작업을 건너뛰고 jung의 작업을 배정 (REQ-05)

**진행 흐름**

1. 후보를 고를 때 실행 수가 상한 이상인 사용자의 작업은 제외한다. (QRY-21)
2. 후보를 잠근 뒤 해당 사용자의 지갑 행을 잠그고 실행 수를 다시 센다. 1번은 잠금 전 스냅샷이므로, 두 워커가 동시에 lee의 작업을 잡는 경우를 여기서 걸러 낸다. 상한이면 그 작업을 제외 목록에 넣고 다음 후보를 찾는다. (QRY-16, QRY-22)

**실행 예시**

```bash
$ ./gpuq worker run gpu2 --once
[worker-gpu2] 배정: 작업 1204번 (user_id=5, 예상 5분, 시도 1, 명령 sim:ok:1)
[worker-gpu2] 완료: 작업 1204번 · 사용 1분 · 반환 4
$ ./gpuq worker run gpu2 --once
[worker-gpu2] 대기 작업 없음
```

**결과**: 1204번(jung)이 배정된다. lee의 세 번째 작업 1203번은 대기열에 있지만 상한에 걸려 배정되지 않고, RUNNING 작업은 계속 2개이다.

### SC-11. 잘못된 제출 (예외: 잔액 부족, 허용 범위 밖 입력)

- **사용자**: 학생 choi
- **상황**: 잔액이 50인데 100분 작업을 제출한다. 예상 시간 0분, 721분, SQL 조각이 들어간 제목도 시도한다.
- **기대 동작**: 모두 거부하거나 안전하게 저장하고, 반쯤 반영된 데이터는 남지 않는다. (REQ-01, REQ-02, REQ-05, REQ-16)

**진행 흐름**

1. 예상 시간이 1~720 범위를 벗어나면 트랜잭션 전에 거부한다. 하한은 `CHECK (est_minutes > 0)`로도 막힌다.
2. 잔액 부족이면 조건부 UPDATE가 0행을 반환하므로 즉시 ROLLBACK한다. 작업 행은 아직 만들지 않았다. (QRY-05)
3. 제목은 매개변수로 바인딩되므로 SQL로 해석되지 않는다.

**실행 예시**

```bash
$ ./gpuq submit --as choi --title test --cmd sim:ok:10 --est 100
오류: 잔액이 부족합니다 (필요 100, 잔액 50)
$ ./gpuq submit --as choi --title test --cmd sim:ok:10 --est 721
오류: 예상 시간은 1~720분이어야 합니다
$ ./gpuq submit --as choi --title "'; DROP TABLE job; --" --cmd sim:ok:1 --est 5
작업 1240번 제출됨 · 예치 5 · 남은 잔액 45
```

**결과**: 앞의 두 명령 뒤에는 `job`·`credit_ledger`·`wallet`에 변화가 없다. 세 번째는 제목이 문자열 그대로 저장되고 `job` 테이블은 멀쩡하다.

### SC-12. 같은 학생이 두 창에서 동시에 제출 (동시성)

- **사용자**: 학생 choi (터미널 2개)
- **상황**: 잔액 60에서 60분짜리 작업 2개를 동시에 제출한다.
- **기대 동작**: 1건만 성공하고 잔액은 0 미만이 되지 않는다. (REQ-02)

**진행 흐름**

1. 두 트랜잭션이 같은 `wallet` 행에 조건부 UPDATE(`balance >= 60`)를 실행한다. (QRY-05)
2. 먼저 도착한 쪽이 행 잠금을 잡고 차감한다. 뒤쪽은 잠금을 기다린다.
3. 앞쪽이 커밋하면 READ COMMITTED에서 뒤쪽은 바뀐 행(잔액 0)으로 조건을 다시 평가하므로 0행이 되고, 잔액 부족으로 ROLLBACK한다.
4. 만약 응용이 "읽고 계산하고 쓰기" 방식이었다면 둘 다 60을 읽어 갱신 손실이 생겼을 것이다. `CHECK (balance >= 0)`가 마지막 방어선이다.

**실행 예시**

```bash
$ python scripts/demo_concurrent.py submit --user choi --est 60 --n 2 --set-balance 60
[1] 작업 1201번 제출됨 · 남은 잔액 0
[2] 오류: 잔액이 부족합니다 (필요 60, 잔액 0)
결과: 성공 1 / 실패 1 · 잔액 60 → 0 · 새 HOLD 원장 1건
```

**결과**: `job` 1행, `credit_ledger` HOLD 1행, 잔액 0.

### SC-13. 워커 4개가 동시에 대기열을 조회 (동시성)

- **사용자**: 워커 4개
- **상황**: 대기 작업 10건이 있고 4개 워커가 동시에 배정을 요청한다.
- **기대 동작**: 서로 다른 작업 4개가 배정되고, 같은 작업을 두 워커가 실행하지 않는다. 워커끼리 서로 기다리지도 않는다. (REQ-04)

**진행 흐름**

1. 각 워커가 같은 정렬식으로 후보를 찾지만 `FOR UPDATE SKIP LOCKED` 때문에 다른 워커가 잠근 행은 건너뛰고 다음 행을 잠근다. (QRY-21)
2. `RUNNING`으로 바꿀 때 `WHERE status = 'QUEUED'`를 다시 확인한다. 워커당 실행 작업 1개는 부분 UNIQUE 인덱스 `ux_job_running_worker`가 보장한다. (QRY-23)

**실행 예시**

```bash
$ python scripts/demo_concurrent.py claim --n 4 --prepare 10
[gpu0] 작업 1205번  [gpu1] 작업 1207번  [gpu2] 작업 1210번  [gpu3] 작업 1202번
결과: 배정 4건 · 서로 다른 작업 4개 · RUNNING 4건 · 워커당 최대 1건
```

**결과**: RUNNING 4건, 각 작업의 `worker_id`가 서로 다르다.

### SC-14. 실행 중 취소와 완료 보고가 동시에 들어옴 (동시성, 교착 예방)

- **사용자**: 학생 seo, 워커 worker-gpu1
- **상황**: seo가 작업을 취소하는 순간 워커도 완료를 보고한다.
- **기대 동작**: 먼저 커밋된 하나만 반영되고 정산(RELEASE)은 한 번만 일어난다. 교착 상태도 생기지 않는다. (REQ-08, REQ-17)

**진행 흐름**

1. 취소는 `status IN ('QUEUED','RUNNING')`인 행을 `FOR UPDATE`로 잠그고, 완료는 `status = 'RUNNING'`인 행을 UPDATE한다. 둘 다 `job` 행 → `wallet` 행 순서로 잠근다(잠금 순서 규칙). (QRY-09, QRY-26)
2. 늦게 온 쪽은 앞쪽 커밋 뒤 조건을 다시 평가하므로 0행이 되고 "이미 처리됨"을 받는다.
3. 그래도 코드 버그로 반환을 두 번 기록하려 하면 `ux_ledger_job_once`(작업당 RELEASE 1건)가 막는다.

**실행 예시**

```bash
$ python scripts/demo_concurrent.py cancel_vs_complete
[cancel] 성공 · 과금 1분 · 반환 29
[complete] 작업 1202번은 이미 처리된 작업입니다 (취소·회수·정산 완료)
결과: 최종 상태 CANCELLED · RELEASE 원장 1건 · 감사 불일치 0건
(먼저 커밋한 쪽이 이기므로 실행마다 SUCCEEDED가 될 수도 있음. 어느 쪽이든 RELEASE는 1건)
```

**결과**: 작업은 CANCELLED 또는 SUCCEEDED 중 하나이고, 원장 RELEASE는 정확히 1건이다.

### SC-15. 관리자 설정 변경·크레딧 지급과 학생 제출이 동시에 (동시성, 갱신 손실)

- **사용자**: 관리자 ta_kim, 관리자 2(가정), 학생 lee
- **상황**: (a) 두 관리자가 같은 화면에서 설정을 읽고 서로 다른 값으로 저장한다. (b) 관리자가 lee에게 보너스 100을 주는 순간 lee가 작업을 제출한다.
- **기대 동작**: (a)는 나중 저장이 앞 저장을 몰래 덮지 않고 충돌로 알린다. (b)는 두 변경이 모두 반영된다. (REQ-12)

**진행 흐름**

1. (a) 설정 변경은 `WHERE version = 읽은 version`일 때만 성공하고 version을 1 올린다(낙관적 잠금). 뒤쪽은 0행이므로 "다른 관리자가 먼저 변경함, 다시 읽어 주세요"를 받는다. (QRY-38)
2. (b) 크레딧 조정은 `balance = balance + 100`, 제출은 `balance = balance - 30`처럼 둘 다 현재 값 기준의 상대 갱신이다. 행 잠금으로 순서만 정해질 뿐 어느 쪽도 사라지지 않는다. (QRY-37, QRY-05)

**실행 예시**

```bash
$ python scripts/demo_concurrent.py policy
[admin1] 설정 저장됨 · version 2
[admin2] 오류: 다른 관리자가 먼저 변경했습니다 (읽은 version 1, 현재 2) — 다시 읽고 시도하세요
$ python scripts/demo_concurrent.py adjust --user lee --delta 100 --est 30 --repeat 20
결과: 시작 1,570 + 조정 2,000 - 예치 600 = 2,970 · 실제 잔액 2,970 · 감사 불일치 0건
```

**결과**: 설정은 admin1의 값만 반영된다(값이 섞이지 않음). 잔액은 계산값과 일치한다.

### SC-16. 워커 중단 → 점유 만료 → 회수 → 재배정 (중단)

- **사용자**: 워커 worker-gpu3, 시스템 배치
- **상황**: GPU3 워커가 실행 도중 죽었다(kill -9, 서버 재부팅 등).
- **기대 동작**: 작업이 영원히 RUNNING으로 남지 않고 다시 대기열로 돌아간다. 계속 실패하면 시스템 책임으로 전액 환불한다. (REQ-09, REQ-07)

**진행 흐름**

1. 워커가 죽으면 점유 연장이 멈춘다. 30초 뒤 `lease_expires_at`이 지난다.
2. 회수 배치가 만료 작업을 `FOR UPDATE SKIP LOCKED`로 잠근다. 배치를 여러 개 띄워도 같은 작업을 두 번 처리하지 않는다. (QRY-28)
3. 시도 횟수가 `max_attempts`(3) 미만이면 `QUEUED`로 되돌린다. 예치금은 그대로 둔다. (QRY-29)
4. 3회째도 만료되면 `FAILED(SYSTEM)`로 바꾸고 예치금을 전액 돌려준다. (QRY-27, QRY-10, QRY-07)
5. 죽었던 워커가 뒤늦게 살아나 점유 연장이나 완료 보고를 하면 `worker_id`가 맞지 않아 0행이 되므로 무시된다. (QRY-24, QRY-26)

**실행 예시**

```bash
$ kill -9 $(pgrep -f "worker run gpu3")
$ sleep 31 && ./gpuq reclaim
회수: 작업 1252번 → QUEUED (시도 1/3)
$ ./gpuq worker run gpu0 --once
[worker-gpu0] 배정: 작업 1252번 (user_id=9, 예상 30분, 시도 2, 명령 sim:hang)
```

**결과**: 작업이 대기열로 복귀하고 `attempt_count`가 증가한다. 마지막 실패 시 HOLD -30, RELEASE +30, 과금 0이 된다.

### SC-17. 정산 도중 프로그램 강제 종료 (중단·롤백)

- **사용자**: 워커 worker-gpu0
- **상황**: 완료 정산 트랜잭션에서 지갑 반환 UPDATE까지 실행한 직후, 원장 기록 전에 프로세스가 강제 종료된다.
- **기대 동작**: 반쯤 반영된 데이터(잔액만 늘고 원장은 없음)가 남지 않는다. 다시 정산하면 정확히 한 번만 반영된다. (REQ-17, REQ-06)

**진행 흐름**

1. `complete_job`은 한 트랜잭션에서 QRY-26 → QRY-10 → QRY-07 → QRY-08을 실행한다.
2. 커밋 전에 연결이 끊기면 PostgreSQL이 트랜잭션 전체를 ROLLBACK한다. 작업은 RUNNING, 잔액은 이전 값 그대로다.
3. 워커를 다시 띄워 같은 정산을 보내면 1회차는 성공한다. 2회차는 `status = 'RUNNING'` 조건 때문에 0행이 되어 "이미 처리됨"을 받는다.

**실행 예시**

```bash
$ python scripts/demo_crash.py
[before] 작업 1201번 = RUNNING · 잔액 1,540 · RELEASE 원장 0건
[crash] 정산 트랜잭션 진행 중: after_refund_update (SUCCEEDED 변경 + 지갑 +15 실행, 원장 기록 전)
[crash] 프로세스 727 강제 종료 (SIGKILL) · 커밋되지 않음
[check] 작업 1201번 = RUNNING · 잔액 1,540 (변화 0) · RELEASE 원장 0건
[retry 1] 정산 성공 · 반환 15
[retry 2] 작업 1201번은 이미 처리된 작업입니다 (취소·회수·정산 완료)
[check] 작업 1201번 = SUCCEEDED · 잔액 1,555 (정산 반환 +15) · RELEASE 원장 1건 · 감사 불일치 0건
```

**결과**: 중단 직후에는 변화가 없고, 재정산 뒤에는 정확히 1회만 반영된다.

### SC-18. 학기 크레딧 일괄 지급과 학기 말 소멸

- **사용자**: 관리자 ta_kim, 시스템
- **상황**: (a) 새 학기 시작 / (b) 학기 종료
- **목표**: (a) 모든 사용자에게 같은 크레딧을 한 번만 지급 / (b) 남은 크레딧을 이월 없이 소멸 (REQ-11)

**진행 흐름**

1. (a) 학기와 규칙 설정값을 만든다. 기간이 겹치는 학기는 `EXCLUDE` 제약이 막는다. (QRY-31)
2. (a) 지갑이 없는 사용자에게만 지갑을 만들고 지급을 원장에 남긴다. 한 문장이므로 원자적이고, 다시 실행해도 0명 지급이다. (QRY-32)
3. (b) 학기 지갑을 ID 순으로 모두 잠근 뒤 대기·실행 작업이 있는지 확인한다. 있으면 거부한다. (QRY-33, QRY-34)
4. (b) 남은 잔액을 0으로 만들고 같은 금액을 `EXPIRE` 원장에 남기고 학기를 마감한다. (QRY-35, QRY-36)

**실행 예시**

```bash
$ ./gpuq admin semester grant --as ta_kim 2026-2
지급 완료: 9명 × 6,000
$ ./gpuq admin semester grant --as ta_kim 2026-2
지급 완료: 0명 (이미 지급됨)
$ ./gpuq admin semester close --as ta_kim 2026-2
오류: 대기·실행 중인 작업 3건이 남아 있어 마감할 수 없습니다
```

**결과**: (a) `wallet` 9행, GRANT 원장 9행. (b) 거부 시 변화 없음, 성공 시 모든 잔액 0, EXPIRE 합계 = 소멸 전 잔액 합.

### SC-19. 사용자별·기간별 사용량과 공정성 지표

- **사용자**: 관리자 ta_kim
- **상황**: 학기 중간에 배분 규칙이 실제로 공정하게 돌아가는지 점검
- **목표**: 사용량 집계와 평균 대기 시간으로 규칙을 평가하고, 대표 조회의 인덱스 효과를 확인 (REQ-14, REQ-18)

**진행 흐름**

1. 사용자별 성공·실패·취소 건수와 과금 분을 집계한다. (QRY-39)
2. 주 단위 사용량을 집계한다. (QRY-40)
3. 사용자·긴급 여부별 평균·최대 대기 시간을 계산한다. 특정 사용자만 대기가 길면 규칙 설정값을 조정할 근거가 된다. (QRY-41)
4. 배정 질의가 매번 실행하는 "최근 사용량 집계"를 인덱스 유무로 EXPLAIN ANALYZE 비교한다. (QRY-47)

**실행 예시**

```bash
$ ./gpuq stats fairness --as ta_kim
 user   | priority | jobs | avg_wait_min | max_wait_min
--------+----------+------+--------------+--------------
 ta_kim | False    | 100  | 47.0         | 89.0
 choi   | False    | 200  | 46.2         | 89.0
 seo    | False    | 100  | 45.4         | 88.0
 ...
(9행)
$ python scripts/explain_compare.py --index ix_job_usage --extra 10000
job 전체 11,200행 · 최근 7일 종료 931행 · 비교 인덱스 ix_job_usage
[인덱스 없음]  ->  Seq Scan on job j … Buffers: shared hit=204 … Execution Time: 2.359 ms
[인덱스 있음]  ->  Index Only Scan using ix_job_usage on job j … Buffers: shared hit=13 … Execution Time: 0.258 ms
```

**결과**: 조회만 하므로 데이터 변화는 없다. 실행 계획 비교는 비교용 10,000행을 넣고 VACUUM ANALYZE한 뒤, 인덱스를 트랜잭션 안에서 지웠다가 ROLLBACK으로 되살리고, 끝나면 비교용 행을 지운다. 인덱스로 읽는 버퍼가 204 → 13, 실행 시간이 약 9분의 1로 줄었다(TEST-18).

### SC-20. 잔액과 원장 합계가 맞는지 감사

- **사용자**: 관리자 ta_kim
- **상황**: 시연 전후, 또는 장애 뒤에 데이터가 맞는지 확인
- **목표**: "잔액 = 원장 합계", "작업 예치·반환 = 상태·과금"이 모든 행에서 성립함을 보임 (REQ-15)

**진행 흐름**

1. REPEATABLE READ 읽기 전용 트랜잭션을 열어 한 시점의 스냅샷에서 감사한다(감사 도중 정산이 끼어들어 생기는 가짜 불일치를 막음).
2. 지갑별 잔액과 원장 합계를 비교한다. (QRY-43)
3. 작업별 HOLD = -예상 시간인지, 종료 작업의 RELEASE = 예상 - 과금인지, 진행 중 작업에 RELEASE가 없는지 확인한다. (QRY-44)

**실행 예시**

```bash
$ ./gpuq audit --as ta_kim
지갑 9개 · 잔액-원장 불일치 0건
작업 1,250개 · 작업-원장 불일치 0건
```

**결과**: 데이터 변화는 없다. 불일치가 있으면 지갑·작업 ID 목록이 출력된다.

## 4. 시스템 구조

### 4.1 구성 요소

```
[학생·관리자] ──명령──▶ [gpuq CLI (Python 3 / psycopg 3)] ──SQL(매개변수 바인딩)──▶ [PostgreSQL 16]
                              │  run_tx: BEGIN … COMMIT / 오류 시 ROLLBACK                     └─ DB: gpuq
                              │          교착(40P01)·직렬화 실패(40001)는 최대 3회 재시도
[모의 워커 ×4 (GPU당 1개)] ──배정·점유 연장·완료/실패 보고──▶ (같은 DB)
[회수 배치 (10초 주기)] ──점유 만료 작업 회수──▶ (같은 DB)
```

| 구성 요소 | 역할 | 사용 기술 |
|---|---|---|
| gpuq CLI | 학생·관리자 명령 처리, 인증·권한 검사, 트랜잭션 경계 설정 | Python 3.10+, psycopg 3, argparse |
| 모의 워커 | 작업 배정, 점유 연장, 모의 실행(sim:ok / sim:fail / sim:hang), 결과 보고 | Python 3, psycopg 3 (워커마다 별도 연결) |
| 회수 배치 | 점유 만료 작업을 대기열로 되돌리거나 실패 처리 | Python 3, psycopg 3 |
| 시연 스크립트 | 동시 요청·강제 종료·실행 계획 비교 재현 | Python threading.Barrier, signal |
| PostgreSQL | 데이터 저장, 제약조건, 잠금, 트랜잭션 | PostgreSQL 16 |

### 4.2 테이블 구성

| 테이블 | 설명 | 기본키 | 외래키 | 주요 제약조건 (UNIQUE, CHECK, NOT NULL) |
|---|---|---|---|---|
| `app_user` | 사용자(학생·관리자) | `user_id` | - | `UNIQUE(login_name)`, `CHECK(role IN ('STUDENT','ADMIN'))`, 로그인 이름 형식 CHECK |
| `semester` | 학기와 그 학기의 배분 규칙 설정값 | `semester_id` | `updated_by → app_user` | `UNIQUE(code)`, `CHECK(starts_on < ends_on)`, 설정값별 범위 CHECK, `EXCLUDE`(기간 겹침 금지), `version`(낙관적 잠금) |
| `wallet` | 사용자의 학기별 사용 가능 잔액 | `wallet_id` | `user_id → app_user`, `semester_id → semester` | `UNIQUE(user_id, semester_id)`, `CHECK(balance >= 0)` |
| `gpu` | GPU 장치 | `gpu_id` | - | `UNIQUE(label)` |
| `worker` | GPU당 워커와 마지막 신호 시각 | `worker_id` | `gpu_id → gpu` | `UNIQUE(gpu_id)`, `UNIQUE(worker_name)` |
| `job` | 작업과 현재 상태 | `job_id` | `(user_id, semester_id) → wallet`, `worker_id → worker` | 상태 CHECK, `CHECK(est_minutes > 0)`, `CHECK(charged_minutes BETWEEN 0 AND est_minutes)`, 실행 중이면 워커·시작·점유 NOT NULL, 종료면 종료 시각·과금 NOT NULL, `FAILED ⇔ fail_reason`, 부분 UNIQUE(워커당 RUNNING 1건) |
| `credit_ledger` | 크레딧 변동 원장(GRANT, HOLD, RELEASE, EXPIRE, ADJUST) | `entry_id` | `wallet_id → wallet`, `job_id → job`, `created_by → app_user` | `CHECK(amount <> 0)`, 유형별 부호 CHECK, `HOLD·RELEASE ⇔ job_id`, 부분 UNIQUE(작업당 HOLD·RELEASE 각 1건) |
| `priority_request` | 긴급 신청과 심사 결과 | `request_id` | `(job_id, requester_id) → job(job_id, user_id)`, `decided_by → app_user` | `UNIQUE(job_id)`, `CHECK(decided_by <> requester_id)`, `PENDING ⇔ 심사자 없음`, `CHECK(deadline_at > requested_at)` |
| `job_event` | 작업 상태 변경 이력 | `event_id` | `job_id → job`, `actor_user_id → app_user`, `worker_id → worker` | `CHECK(actor_type IN ('USER','WORKER','SYSTEM'))` |

- 정규화 수준: **3NF**. 모든 비키 속성이 각 테이블의 기본키에만 함수 종속합니다.
  - `job`에 예치액 열을 두지 않았습니다. 예치액은 `est_minutes × 1`로 결정되므로, 두면 이행 종속과 불일치 위험이 생깁니다.
  - 긴급 신청의 사유·마감·심사자는 작업이 아니라 신청에 종속하므로 `priority_request`로 분리했습니다.
  - `wallet.balance`는 원장 합계로 계산할 수 있는 값이지만 의도적으로 저장합니다. 매번 원장을 합산하면 잔액 검사와 행 잠금 대상이 없어지기 때문입니다. 불일치는 감사 질의(QRY-43)로 검증합니다.
  - `priority_request.requester_id`는 `job.user_id`와 중복이지만, 복합 FK로 항상 같도록 강제하고 본인 승인 금지 CHECK를 같은 행에서 걸기 위해 둡니다.
  - 최근 사용량 합계 열은 두지 않았습니다(반정규화 검토 후 미채택, 설계 결정 D7).

### 4.3 트랜잭션·동시성 처리

기본 격리 수준은 **READ COMMITTED**입니다. 경쟁이 생기는 곳은 조건부 UPDATE(조건을 커밋된 최신 행으로 다시 평가), 행 잠금, SKIP LOCKED, 제약조건 조합으로 막습니다. SERIALIZABLE을 쓰지 않은 이유는 대기열처럼 충돌이 잦은 작업에서 직렬화 실패와 재시도가 많아지기 때문이고, 위 방법만으로 필요한 규칙을 모두 보장할 수 있기 때문입니다.

**잠금 순서 규칙**: 한 트랜잭션이 여러 행을 잠글 때는 항상 `job` → `wallet` → `semester` 순서로 잠급니다. 한 질의로 여러 행을 잠글 때는 ID 오름차순으로 잠급니다. 그래도 교착(40P01)이 나면 `run_tx`가 ROLLBACK 후 재시도합니다.

| 작업 | 트랜잭션 범위 (포함되는 질의 ID) | 격리 수준 · 잠금 방식 | 사용 이유 |
|---|---|---|---|
| 작업 제출 | QRY-04 → QRY-05 → QRY-06 → QRY-07 → QRY-08 | READ COMMITTED + 조건부 UPDATE(wallet 행 잠금) | 예치와 등록 중 하나만 반영되는 일 방지. 동시 제출로 잔액 초과 예치 방지 |
| 작업 배정 | QRY-04 → QRY-21 → QRY-16 → QRY-22 → QRY-23 → QRY-08 | READ COMMITTED + `FOR UPDATE SKIP LOCKED`(job) → `FOR UPDATE`(wallet) | 중복 배정 방지, 워커끼리 대기하지 않음. 지갑 잠금으로 1인 실행 상한 재확인 |
| 완료 정산 | QRY-26 → QRY-10 → QRY-07 → QRY-08 | READ COMMITTED + 조건부 UPDATE(job) → wallet 행 잠금 | 과금·반환·기록의 원자성. 중단 시 전체 롤백, 재실행 시 1회만 반영 |
| 실패 정산 | QRY-27 → QRY-10 → QRY-07 → QRY-08 | 위와 같음 | 사유별 환불의 원자성 |
| 작업 취소 | QRY-09 → QRY-10 → QRY-07 → QRY-08 | READ COMMITTED + `FOR UPDATE`(job) → wallet | 완료 보고와의 경쟁에서 하나만 반영 |
| 점유 만료 회수 | QRY-28 → (QRY-29 또는 QRY-27 → QRY-10 → QRY-07) → QRY-08 | READ COMMITTED + `FOR UPDATE SKIP LOCKED` | 회수 배치 여러 개가 같은 작업을 중복 처리하지 않음 |
| 긴급 신청 | QRY-15 → QRY-16 → QRY-04 → QRY-17 → QRY-18 | READ COMMITTED + `FOR UPDATE`(job) → `FOR UPDATE`(wallet) | 동시 신청으로 학기 한도 초과 방지. job을 먼저 잠가 배정과 교착 방지(D6) |
| 긴급 심사 | QRY-20 | READ COMMITTED + 조건부 UPDATE | 두 관리자의 동시 심사 중 하나만 반영. 본인 승인은 CHECK가 차단 |
| 규칙 설정 변경 | QRY-38 | READ COMMITTED + 낙관적 잠금(`version`) | 화면에서 읽고 오래 고민한 뒤 저장하는 작업이라 잠금을 오래 쥐지 않고 충돌만 감지 |
| 크레딧 조정 | QRY-01 → QRY-37 → QRY-07 | READ COMMITTED + 상대 갱신(wallet 행 잠금) | 학생 제출과 동시에 일어나도 갱신 손실 없음 |
| 학기 지급 | QRY-32 (한 문장) | READ COMMITTED + `ON CONFLICT DO NOTHING` | 원자적·멱등 지급 |
| 학기 마감 | QRY-33 → QRY-34 → QRY-35 → QRY-36 | READ COMMITTED + 지갑 전체 `FOR UPDATE`(ID 순) → semester | 마감 중 새 예치가 끼어드는 것 방지, 활성 작업 있으면 전체 롤백 |
| 무결성 감사 | QRY-43, QRY-44 | REPEATABLE READ, READ ONLY | 두 질의가 같은 스냅샷을 보도록 해 가짜 불일치 방지 |

**검증 중 발견한 교착 경로 (D6)**: 처음 설계에서는 긴급 신청이 `wallet`을 먼저 잠그고 `priority_request`를 INSERT했습니다. 이 INSERT는 FK 검사로 `job` 행에 공유 잠금(KEY SHARE)을 겁니다. 배정은 반대로 `job`을 먼저 `FOR UPDATE`하고 `wallet`을 잠급니다. 같은 학생의 같은 작업에 두 요청이 겹치면 서로를 기다리는 교착이 생길 수 있었습니다. 그래서 긴급 신청도 `job`부터 잠그도록(QRY-15) 바꾸고, 잠금 순서 규칙을 전체에 적용했습니다. TEST-15에서 20회 반복으로 교착 0건을 확인합니다.

```mermaid
sequenceDiagram
    autonumber
    actor S as 학생 lee
    participant A as gpuq CLI
    participant DB as PostgreSQL
    Note over S,DB: SC-01 작업 제출 (트랜잭션)
    S->>A: submit --title "ResNet 학습" --est 60
    A->>DB: QRY-01 사용자 조회 + 해시 검증
    A->>DB: QRY-04 현재 학기 설정
    DB-->>A: max_est_minutes = 720
    A->>A: 1 ≤ 60 ≤ 720 확인
    A->>DB: BEGIN
    A->>DB: QRY-05 UPDATE wallet SET balance = balance - 60<br/>WHERE … AND balance >= 60
    alt 1행 갱신 (잔액 충분)
        DB-->>A: wallet_id, 남은 잔액 1,510
        A->>DB: QRY-06 INSERT job (QUEUED)
        A->>DB: QRY-07 INSERT credit_ledger (HOLD -60)
        A->>DB: QRY-08 INSERT job_event (→QUEUED)
        A->>DB: COMMIT
        A-->>S: 작업 1201번 제출됨 · 남은 잔액 1,510
    else 0행 (잔액 부족)
        DB-->>A: 0 rows
        A->>DB: ROLLBACK
        A-->>S: 오류: 잔액이 부족합니다
    else 제약조건 위반·연결 끊김
        DB-->>A: 오류
        A->>DB: ROLLBACK (연결이 끊기면 서버가 자동 롤백)
        A-->>S: 오류 메시지, 데이터 변화 없음
    end
```

```mermaid
sequenceDiagram
    autonumber
    participant W1 as 워커 gpu0
    participant W2 as 워커 gpu1
    participant DB as PostgreSQL
    Note over W1,DB: SC-13 동시 배정 (SKIP LOCKED)
    par 동시에 배정 요청
        W1->>DB: BEGIN · QRY-21 SELECT … ORDER BY 단계, 마감, 사용량, 제출<br/>LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        DB-->>W1: 작업 1250번 (행 잠금 획득)
    and
        W2->>DB: BEGIN · QRY-21 (같은 질의)
        Note right of DB: 1250번은 W1이 잠금 → 기다리지 않고 건너뜀
        DB-->>W2: 작업 1251번 (행 잠금 획득)
    end
    W1->>DB: QRY-16 wallet 행 잠금 · QRY-22 실행 수 재확인
    W1->>DB: QRY-23 UPDATE job SET status='RUNNING' … WHERE status='QUEUED'
    W1->>DB: QRY-08 이력 · COMMIT
    W2->>DB: QRY-16 · QRY-22 · QRY-23 · QRY-08 · COMMIT
    loop 10초마다
        W1->>DB: QRY-24 점유 연장 (0행이면 실행 중단)
    end
```

```mermaid
sequenceDiagram
    autonumber
    actor S as 학생 seo
    participant A as gpuq CLI
    participant W as 워커 gpu1
    participant DB as PostgreSQL
    Note over S,DB: SC-14 실행 중 취소 vs 완료 보고
    S->>A: cancel 1251
    A->>DB: BEGIN · QRY-09 … status IN ('QUEUED','RUNNING') FOR UPDATE
    DB-->>A: job 행 잠금 획득
    W->>DB: BEGIN · QRY-26 UPDATE job SET status='SUCCEEDED' … WHERE status='RUNNING'
    Note right of DB: 같은 job 행 → 잠금 대기
    A->>DB: QRY-10 wallet 반환 · QRY-07 RELEASE · QRY-08 · COMMIT
    A-->>S: 취소됨 · 반환 27
    DB-->>W: 잠금 해제 → 조건 재평가: status = 'CANCELLED' → 0행
    W->>DB: ROLLBACK
    Note over W: '이미 처리됨' → 실행 중단
```

### 4.4 인덱스

| 인덱스 | 테이블(컬럼) | 사용하는 질의 ID | 이유 |
|---|---|---|---|
| `ix_job_queue` | `job(semester_id, submitted_at) WHERE status = 'QUEUED'` | QRY-21, QRY-12 | 배정마다 대기 작업만 훑음. 대부분의 행(종료 작업)은 인덱스에 들어가지 않는 부분 인덱스 |
| `ix_job_usage` | `job(semester_id, finished_at) INCLUDE (user_id, charged_minutes)` | QRY-21, QRY-12, QRY-40, QRY-47 | 배정마다 실행되는 "최근 N일 사용량" 집계를 테이블 접근 없이 처리(Index Only Scan). 실행 계획 비교 대상 |
| `ix_job_user_submitted` | `job(user_id, submitted_at DESC)` | QRY-11 | 내 작업 목록을 최신순으로 페이지 나누기 |
| `ix_job_lease` | `job(lease_expires_at) WHERE status = 'RUNNING'` | QRY-28 | 회수 배치가 만료 작업만 빠르게 찾음 |
| `ix_job_worker` | `job(worker_id)` | QRY-42 | GPU별 집계, FK 조인 |
| `ix_ledger_wallet` | `credit_ledger(wallet_id, entry_id)` | QRY-14, QRY-43 | 원장 조회(누적 잔액)와 감사 |
| `ix_event_job` | `job_event(job_id, event_id)` | QRY-48, QRY-41 | 작업별 이력 조회 |
| `ix_priority_pending` | `priority_request(deadline_at) WHERE decision = 'PENDING'` | QRY-19 | 승인 대기 목록을 마감 순으로 |
| `ux_ledger_job_once` | `credit_ledger(job_id, entry_type) WHERE job_id IS NOT NULL` (UNIQUE) | QRY-07, QRY-44 | 무결성용: 작업당 HOLD·RELEASE 각 1건(이중 정산 차단) |
| `ux_job_running_worker` | `job(worker_id) WHERE status = 'RUNNING'` (UNIQUE) | QRY-23 | 무결성용: 워커당 실행 작업 1건 |

### 4.5 실행 환경과 초기화 절차

- PostgreSQL 버전: 16 (개발 확인 16.15)
- 응용: Python 3.10 이상 (개발 확인 3.13), psycopg 3 (`pip install -r requirements.txt`)
- 접속 정보: 환경변수 `GPUQ_DSN` (예: `export GPUQ_DSN="host=localhost dbname=gpuq user=gpuq"`), 비밀번호는 `PGPASSWORD` 또는 `~/.pgpass`로 분리
- 스키마 생성: `createdb gpuq && psql -d gpuq -f sql/schema.sql`
- 초기 데이터 입력: `psql -d gpuq -f sql/seed.sql` (가상 사용자 9명, 학기 2026-2, GPU·워커 4개, 과거 작업 1,200건과 원장. 비밀번호는 모두 `pass1234`)
- 한 번에 초기화: `./gpuq init` (위 두 스크립트를 차례로 실행)
- 프로그램 실행: `./gpuq <명령> --as <로그인 이름> …` / 워커: `./gpuq worker run gpu0` ~ `gpu3` / 회수 배치: `./gpuq reclaim --every 10`
- 시연 스크립트: `python scripts/demo_concurrent.py <시나리오>`, `python scripts/demo_crash.py`, `python scripts/explain_compare.py`
- 전체 테스트: `python tests/run_tests.py` (TEST-01~20, 테스트마다 DB를 init으로 초기화, 결과는 `tests/results.md`)

## 5. 역할 분담

| 팀원 | 담당 |
|---|---|
| 조정민 (1인 팀) | 전체: 요구 분석·설계 결정(REQ-01~20, D1~D8), ERD·스키마, FEAT-01~22 구현, 테스트·시연(TEST-01~20), 발표 |

## 6. 기타 메모 — 설계 결정 기록

배분 규칙처럼 정답이 하나가 아닌 문제는 판단 기준을 세우고 선택지를 비교해 결정했습니다. 알고도 받아들인 한계도 함께 적었습니다.

### D1. 배분 규칙: 누가 먼저 GPU를 쓰는가 (REQ-03, REQ-10)

| 기준 (왜 중요한가) | A. 선착순 | B. 사용량 적은 순 | C. 마감 빠른 순 | **D. 3단계 혼합 (채택)** |
|---|---|---|---|---|
| 형평성 (공용 자원, 독점 방지) | ✗ 작업 50개를 올리면 독점 | ✓ | △ | ✓ |
| 긴급성 대응 (마감 임박 구제) | ✗ | ✗ | ✓ | ✓ 승인된 경우만 |
| 악용 방지 (거짓 마감, 작업 쪼개기) | △ | △ | ✗ 누구나 "내일 마감" 주장 | ✓ 승인 + 학기 3회 한도 |
| 설명 가능성 ("왜 밀렸나"에 한 문장으로 답) | ✓ | △ 남의 사용량에 따라 순서 변동 | ✓ | ✓ 단계 → 사용량 → 제출 순 |

- **결정적 기준**: 악용 방지와 설명 가능성. 가중치 점수식(예: 사용량×0.3 + 대기×0.7)은 "왜 0.3인가"를 설명할 근거가 없어 버렸고, 단계식은 SQL `ORDER BY` 한 줄로 옮겨져 그대로 보여 줄 수 있습니다(QRY-21).
- 짧은 작업 우선(SJF)은 평균 대기를 줄이지만, 예상 시간을 속여 쓸 수 있어 순서 기준에서 제외했습니다. 대신 예상 시간을 강제 종료 상한으로 써서 속이면 본인이 손해 보게 했습니다(REQ-05).
- 긴급 신청 횟수에는 거절된 신청도 포함합니다. 거절돼도 손해가 없으면 일단 신청부터 하는 남발이 생기기 때문입니다.
- **알려진 한계**: 최근 사용량이 많은 학생은 대개 연구를 가장 열심히 하는 사람입니다. 이 규칙은 그런 사람을 뒤로 미룹니다(평등 vs 성과의 충돌). 2단계(장기 대기 승격)가 무한정 밀리는 것만은 막아 줍니다. 대기 시간 통계(QRY-41)로 실제 영향을 측정해 `aging_minutes`, `usage_window_days`를 조정할 수 있게 했습니다.
- **결론이 바뀌는 조건**: 연구실을 성과 중심으로 운영한다면 지도교수 지정 우선이 더 맞습니다. 구현 부담이 너무 크면 선착순 + 독점 제한으로 줄입니다.

### D2. 크레딧 규칙 (REQ-01, REQ-02, REQ-07, REQ-11)

| 항목 | 결정 | 이유 |
|---|---|---|
| 단위 | 1크레딧 = GPU 1장 1분, 정수 | 소수 반올림 오차로 잔액이 어긋나는 것 방지 |
| 지급 | 학기 시작에 모두 같은 양(6,000). 학기 중 가입자는 남은 기간 비율만큼 | 출발선을 같게. 늦게 온 사람이 기간 대비 더 많이 받지 않게 |
| 이월 | **이월 없음, 학기 말 소멸** | 이월을 허용하면 모아 둔 사람(선배)이 유리해짐. 학기 말 몰림은 사용량 기준 규칙이 완화 |
| 예치 | 제출 시 예상 시간만큼 예치, 예상 시간 도달 시 강제 종료 | 예치액을 넘는 과금이 구조적으로 불가능 → 잔액 음수 불가 |
| 실패 환불 | USER(코드 오류·시간 초과): 사용분 과금 / SYSTEM(워커 중단·장애): 전액 환불 | 책임 있는 쪽이 비용 부담. 사유는 워커가 보고, 점유 만료는 SYSTEM |
| 긴급 요금 | 일반과 같음(할증 없음) | 할증하면 크레딧이 적은 학생이 긴급 신청을 못 함. 악용은 승인·한도로 이미 막음 |
| 사용량 정의 | 과금된 분(`charged_minutes`) | SYSTEM 실패로 환불받은 시간은 그 학생 책임이 아니므로 공정성 계산에서도 제외 |

### D3. 작업 상태 흐름 (REQ-08, REQ-09)

```mermaid
stateDiagram-v2
    [*] --> QUEUED: 제출(예치)
    QUEUED --> RUNNING: 배정
    QUEUED --> CANCELLED: 학생 취소(전액 반환)
    RUNNING --> SUCCEEDED: 완료(사용분 과금)
    RUNNING --> FAILED: 실패(USER 과금 / SYSTEM 전액 환불)
    RUNNING --> CANCELLED: 학생 취소(경과분 과금)
    RUNNING --> QUEUED: 점유 만료 회수(시도 < 한도)
    SUCCEEDED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```

- 실행 중 취소를 허용했습니다. 학생 입장에서 당연한 기능이고, 완료 보고와의 경쟁(SC-14)이 동시성 검증 사례가 됩니다.
- 긴급 여부는 작업 상태가 아닌 별도 테이블(`priority_request`)로 뒀습니다. 상태에 섞으면 상태 수가 두 배가 되고 신청 사유·심사자가 작업에 종속되지 않기 때문입니다.

### D4. 서버 구성

GPU 4장, GPU 1장당 워커 1개, 작업 1개 = GPU 1장. 여러 GPU를 묶는 작업은 범위에서 제외했습니다. 배정 로직만 복잡해지고 DB 측면에서 새로 보여 줄 것이 없기 때문입니다.

### D5. 긴급 승인자 (REQ-10, REQ-20)

조교(관리자)가 승인하되 본인 작업은 승인할 수 없게 했습니다. 조교도 GPU 사용자라 이해충돌이 실제로 있습니다. 지도교수 역할을 따로 두는 안도 있었지만, 역할이 늘어나는 것에 비해 형평성 측면의 이득이 작았습니다. 이 규칙은 응용 검사뿐 아니라 `CHECK (decided_by <> requester_id)`로 DB에 넣어, 응용 코드를 우회해도 지켜지게 했습니다.

### D6. 잠금 순서와 교착 상태 (4.3 참고)

`job → wallet → semester`, 한 질의로 여러 행을 잠글 때는 ID 오름차순. SQL을 실제로 돌려 검증하는 과정에서 긴급 신청과 배정 사이의 교착 경로를 발견해 이 규칙을 정했습니다. 재시도(`run_tx`)는 예방이 실패했을 때의 안전망입니다.

**검증 결과 (TEST-15)**: 두 요청이 잠금 사이에 0.3초씩 머물러 경쟁이 확실히 생기도록 만든 뒤 비교했습니다. 규칙대로(job → wallet) 20회 실행하면 교착 0건, 일부러 순서를 뒤집은 대조군(wallet → job)은 5회 중 5회 모두 PostgreSQL이 교착(40P01)을 감지했습니다. `python scripts/demo_concurrent.py priority_vs_claim --n 20` 과 `--unsafe` 옵션으로 직접 재현할 수 있습니다.

### D7. 최근 사용량을 따로 저장할까 (반정규화 검토)

| | (a) 배정 때마다 `job`에서 집계 (채택) | (b) 사용자별 합계 열 저장 |
|---|---|---|
| 정합성 | 항상 정확 | 정산·취소·회수마다 같이 갱신해야 하고, 빠뜨리면 어긋남 |
| 잠금 범위 | 늘지 않음 | 합계 행이 모든 정산의 경합 지점이 됨 |
| 성능 | 인덱스(`ix_job_usage`)로 Index Only Scan | 빠름 |

성능 문제는 인덱스로 해결할 수 있으므로 정규화를 유지했습니다. 실제 효과는 TEST-18에서 EXPLAIN ANALYZE로 비교합니다. 데이터가 수십만 건 이상으로 커지면 (b)나 머티리얼라이즈드 뷰를 다시 검토합니다.

### D8. 규칙 설정값 저장 방식

키-값 테이블 대신 `semester`의 열로 두었습니다. 값마다 자료형과 CHECK 범위를 걸 수 있고, `version` 열 하나로 낙관적 잠금을 적용할 수 있습니다. 설정 변경은 사람이 화면을 보고 고민하는 시간이 길어서 행 잠금을 쥐고 있기보다 충돌을 감지하는 방식이 맞다고 판단했습니다(SC-15).

### 구현·검증 결과 (v2)

- 명세서의 질의(QRY-01~49)는 `tools/spec_data.py` 한 곳에서 관리하고, 코드의 `src/gpuq/queries.py`는 그 파일에서 자동 생성합니다. 문서와 코드의 SQL이 다를 수 없습니다.
- TEST-01~20을 `python tests/run_tests.py`로 실제 PostgreSQL 16에서 실행해 모두 통과했습니다. 결과는 명세서 Test 시트의 '실제 결과·통과 여부'와 `tests/results.md`에 있습니다.
- v1 대비 바뀐 점: 학기 코드 조회 질의 QRY-49 추가, 일부 질의의 RETURNING 열 추가(코드에서 따로 조회하지 않도록), 본인 승인 금지 제약에 이름(`ck_no_self_approval`) 부여, seed의 과거 작업 시각을 실행 시점 기준 최근 84일로 변경(언제 시연해도 '최근 사용량'이 생기도록).

### 가정과 범위

- 연구실, 인물, 사용 이력은 모두 가상입니다. 실제 GPU 연산과 결제는 하지 않습니다.
- 응용은 CLI입니다. 웹 화면은 만들지 않았습니다.
