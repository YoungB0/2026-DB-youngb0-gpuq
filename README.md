# gpuq: 연구실 공용 GPU 작업 배분 시스템

데이터베이스체제 텀프로젝트 · youngb0 (1인 팀) · 조정민

GPU 서버 한 대를 여러 명이 나눠 쓰는 연구실을 위한 작업 대기열 프로그램입니다.
메신저나 엑셀로 순번을 정하던 일을 크레딧과 3단계 배정 규칙(긴급 승인 → 오래 기다린 작업 → 최근에 덜 쓴 사람)으로 바꾸고, 동시에 요청이 몰리거나 프로그램이 중간에 꺼져도 크레딧과 작업 상태가 어긋나지 않게 PostgreSQL의 트랜잭션, 행 잠금, 제약조건으로 처리합니다.
GPU 연산은 실제로 하지 않고 모의 워커가 시간만 흉내 냅니다. 등장하는 사용자와 사용 기록은 모두 가상입니다.

- 시연 동영상: https://youtu.be/5d6122xnPmY
- 최종 보고서: [docs/youngb0_report.pdf](docs/youngb0_report.pdf)
- 발표자료: [slides/youngb0_slides.pdf](slides/youngb0_slides.pdf)

## 주요 기능

- 작업 제출, 취소, 조회. 제출할 때 예상 시간만큼 크레딧을 맡기고 끝나면 쓴 만큼만 차감
- 3단계 규칙에 따른 작업 배정과 대기 순번 조회, 긴급 신청과 조교 승인
- 워커가 죽은 작업의 회수, 사용량 통계, 잔액과 거래 내역이 맞는지 확인하는 감사

## 실행 환경

- PostgreSQL 16
- Python 3.10 이상 (3.13에서 테스트), psycopg 3
- Linux, macOS, WSL. Windows에서는 `./gpuq` 대신 `python run_gpuq.py`를 씁니다.

## 실행 절차

### 1. 저장소 받기와 패키지 설치

```bash
git clone https://github.com/YoungB0/2026-DB-youngb0-gpuq.git
cd 2026-DB-youngb0-gpuq
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
chmod +x gpuq
```

### 2. 스키마 생성과 초기 데이터 입력

로컬 PostgreSQL을 쓸 때의 예입니다. 이미 받은 DB가 있으면 `createdb`는 건너뛰고 접속 정보만 바꿉니다.

```bash
createdb -h localhost -U postgres gpuq
psql -h localhost -U postgres -d gpuq -f sql/schema.sql
psql -h localhost -U postgres -d gpuq -f sql/seed.sql
```

### 3. 접속 정보 설정

```bash
cp .env.example .env
```

`.env`를 열어 `GPUQ_DSN`과 `PGPASSWORD`를 채운 뒤 환경변수로 불러옵니다.

```bash
set -a; source .env; set +a
export GPUQ_PASSWORD=pass1234
```

`GPUQ_PASSWORD`는 DB 비밀번호가 아니라 초기 데이터에 들어 있는 가상 사용자들의 로그인 비밀번호입니다. 설정하지 않으면 명령마다 입력을 받습니다.

### 4. 프로그램 실행

```bash
./gpuq stats users --as ta_kim
./gpuq submit --as lee --title "ResNet 학습" --cmd sim:ok:40 --est 60
./gpuq worker run gpu0 --once
./gpuq wallet --as lee
```

관리자 계정은 `ta_kim`, 학생 계정은 `lee park choi jung kang yoon han seo`입니다.
`./gpuq init`을 실행하면 스키마와 초기 데이터를 다시 넣어 처음 상태로 돌아갑니다.

## 시연 상황별 실행 방법

동영상에서 보여 준 명령입니다. 작업 번호가 아래와 같게 나오도록 매번 `./gpuq init`으로 시작합니다.

### 1. 정상 실행과 결과 검증

```bash
./gpuq init
./gpuq submit --as lee --title "ResNet 학습" --cmd sim:ok:40 --est 60
./gpuq wallet --as lee
./gpuq worker run gpu0 --once
./gpuq ledger --as lee | head -4
./gpuq audit --as ta_kim
```

60을 맡기고 40분만 써서 20을 돌려받습니다. 잔액은 1,570 → 1,510 → 1,530이 되고, 감사 결과 불일치가 0건이어야 합니다.

### 2. 동시 트랜잭션

```bash
./gpuq init
python scripts/demo_concurrent.py submit --user choi --est 60 --n 2 --set-balance 60
python scripts/demo_concurrent.py cancel_vs_complete
python scripts/demo_concurrent.py priority_vs_claim --n 10
python scripts/demo_concurrent.py priority_vs_claim --n 3 --unsafe
python scripts/demo_concurrent.py claim --n 4 --prepare 10
```

| 명령 | 확인할 것 |
|---|---|
| `submit` | 잔액 60에서 60짜리 작업 2개를 동시에 제출하면 1건만 성공하고 잔액은 0 |
| `cancel_vs_complete` | 취소와 완료 보고가 겹치면 먼저 커밋한 쪽만 반영되고 반환은 1번 |
| `priority_vs_claim` | 잠금 순서를 지키면 교착 0건 |
| `priority_vs_claim --unsafe` | 잠금 순서를 일부러 뒤집으면 교착이 생기고 PostgreSQL이 한쪽을 취소 |
| `claim` | 워커 4개가 서로 다른 작업 4개를 가져감. GPU를 모두 잡은 채 끝나므로 마지막에 실행 |

### 3. 잘못된 입력

```bash
./gpuq init
./gpuq submit --as choi --title x --est 721
./gpuq submit --as choi --title "'; DROP TABLE job; --" --est 5
./gpuq jobs --as choi --keyword DROP
./gpuq submit --as ta_kim --title mine --est 10
./gpuq priority request --as ta_kim 1202 --reason "조교 본인 실험 마감" --deadline "2027-01-31 09:00"
./gpuq admin priority approve --as ta_kim 1
```

예상 시간 721분은 거부되고, SQL 조각은 글자 그대로 제목에 저장됩니다. 조교가 자기 신청을 승인하려는 마지막 명령은 `ck_no_self_approval` 제약조건이 막습니다.

### 4. 실행 중 중단과 롤백

```bash
./gpuq init
python scripts/demo_crash.py
```

정산 도중(잔액은 돌려줬지만 거래 내역은 아직 안 쓴 시점)에 프로세스를 강제로 끕니다. 잔액은 1,540 그대로이고, 다시 정산하면 15가 한 번만 반환되어 1,555가 됩니다.

### 인덱스 전후 실행 계획 비교

```bash
python scripts/explain_compare.py --index ix_job_usage --extra 10000
```

## 테스트

```bash
python tests/run_tests.py
```

명세서의 TEST-01~20을 실행하고 결과를 `tests/results.md`에 저장합니다. 테스트마다 DB를 초기화하므로 보관할 데이터가 있는 DB에서는 실행하지 마세요. TEST-20은 새 DB를 만들었다 지우기 때문에 DB 생성 권한이 필요합니다. 권한이 없으면 `python tests/run_tests.py 01 04 15`처럼 번호를 골라 실행합니다.

## 폴더 구조

```
docs/       사용자 시나리오, ERD, 명세서, 최종 보고서(tex, pdf)와 그림
sql/        schema.sql, seed.sql
src/gpuq/   프로그램 소스
scripts/    동시성, 강제 종료, 실행 계획 비교 스크립트
tests/      자동 테스트와 결과
tools/      명세서의 SQL로 src/gpuq/queries.py를 만드는 도구
slides/     발표자료
```
