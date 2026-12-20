-- 연구실 공용 GPU 서버 작업 배분 시스템 (gpuq) 스키마
-- PostgreSQL 16 / 실행: psql -d gpuq -f sql/schema.sql
-- 잠금 순서 규칙: 한 트랜잭션에서 여러 행을 잠글 때는 항상 job → wallet → semester 순서로 잠근다 (교착 상태 예방).

BEGIN;

DROP TABLE IF EXISTS job_event, priority_request, credit_ledger, job, worker, gpu, wallet, semester, app_user CASCADE;

-- 사용자 (학생·관리자). user는 예약어라 app_user로 이름 붙임
CREATE TABLE app_user (
    user_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    login_name     text        NOT NULL UNIQUE CHECK (login_name ~ '^[a-z0-9_]{3,30}$'),
    display_name   text        NOT NULL CHECK (length(display_name) BETWEEN 1 AND 50),
    role           text        NOT NULL CHECK (role IN ('STUDENT', 'ADMIN')),
    password_hash  text        NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

-- 학기와 그 학기의 배분 규칙 설정값. version은 낙관적 잠금용
CREATE TABLE semester (
    semester_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                 text NOT NULL UNIQUE CHECK (code ~ '^[0-9]{4}-[12]$'),
    starts_on            date NOT NULL,
    ends_on              date NOT NULL,
    base_credit          int  NOT NULL CHECK (base_credit > 0),               -- 학기 지급 크레딧 (1크레딧 = GPU 1장 1분)
    max_running_per_user int  NOT NULL CHECK (max_running_per_user >= 1),     -- 1인 동시 실행 상한
    max_est_minutes      int  NOT NULL CHECK (max_est_minutes BETWEEN 1 AND 1440), -- 작업 1개 최대 예상 시간
    aging_minutes        int  NOT NULL CHECK (aging_minutes > 0),             -- 이 시간 이상 대기하면 2단계로 승격
    usage_window_days    int  NOT NULL CHECK (usage_window_days > 0),         -- '최근 사용량' 집계 기간
    lease_seconds        int  NOT NULL CHECK (lease_seconds >= 10),           -- 워커 점유 시간
    max_attempts         int  NOT NULL CHECK (max_attempts >= 1),             -- 회수 후 재시도 한도
    priority_limit       int  NOT NULL CHECK (priority_limit >= 0),           -- 학기당 긴급 신청 한도
    version              int  NOT NULL DEFAULT 1,
    updated_at           timestamptz NOT NULL DEFAULT now(),
    updated_by           bigint REFERENCES app_user (user_id),
    closed_at            timestamptz,                                          -- 학기 마감(크레딧 소멸) 시각
    CHECK (starts_on < ends_on),
    EXCLUDE USING gist (daterange(starts_on, ends_on, '[]') WITH &&)          -- 학기 기간 겹침 금지
);

-- 사용자의 학기별 사용 가능 잔액
CREATE TABLE wallet (
    wallet_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES app_user (user_id),
    semester_id  bigint NOT NULL REFERENCES semester (semester_id),
    balance      int    NOT NULL DEFAULT 0 CHECK (balance >= 0),
    UNIQUE (user_id, semester_id)
);

CREATE TABLE gpu (
    gpu_id     smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label      text    NOT NULL UNIQUE,
    is_active  boolean NOT NULL DEFAULT true
);

-- GPU 1장당 워커 1개
CREATE TABLE worker (
    worker_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gpu_id             smallint NOT NULL UNIQUE REFERENCES gpu (gpu_id),
    worker_name        text NOT NULL UNIQUE,
    started_at         timestamptz NOT NULL DEFAULT now(),
    last_heartbeat_at  timestamptz
);

-- 작업. 예치액 = est_minutes × 1크레딧이므로 따로 저장하지 않음
CREATE TABLE job (
    job_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id           bigint NOT NULL,
    semester_id       bigint NOT NULL,
    title             text   NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
    command           text   NOT NULL CHECK (length(command) BETWEEN 1 AND 500),  -- 모의 워커가 해석하는 명령
    est_minutes       int    NOT NULL CHECK (est_minutes > 0),
    status            text   NOT NULL DEFAULT 'QUEUED'
                      CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')),
    submitted_at      timestamptz NOT NULL DEFAULT now(),
    worker_id         bigint REFERENCES worker (worker_id),
    started_at        timestamptz,
    lease_expires_at  timestamptz,
    finished_at       timestamptz,
    attempt_count     int  NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    charged_minutes   int  CHECK (charged_minutes BETWEEN 0 AND est_minutes),  -- 과금된 분 = 공정성 계산의 '사용량'
    fail_reason       text CHECK (fail_reason IN ('USER', 'SYSTEM')),
    FOREIGN KEY (user_id, semester_id) REFERENCES wallet (user_id, semester_id),
    UNIQUE (job_id, user_id),                                                    -- priority_request 복합 FK 대상
    CHECK (status <> 'RUNNING' OR (worker_id IS NOT NULL AND started_at IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CHECK ((status IN ('SUCCEEDED', 'FAILED', 'CANCELLED')) = (finished_at IS NOT NULL AND charged_minutes IS NOT NULL)),
    CHECK ((status = 'FAILED') = (fail_reason IS NOT NULL))
);

-- 크레딧 변동 원장. 잔액 = 원장 합계
CREATE TABLE credit_ledger (
    entry_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    wallet_id   bigint NOT NULL REFERENCES wallet (wallet_id),
    job_id      bigint REFERENCES job (job_id),
    entry_type  text   NOT NULL CHECK (entry_type IN ('GRANT', 'HOLD', 'RELEASE', 'EXPIRE', 'ADJUST')),
    amount      int    NOT NULL CHECK (amount <> 0),
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  bigint REFERENCES app_user (user_id),
    memo        text,
    CHECK (   (entry_type IN ('GRANT', 'RELEASE') AND amount > 0)
           OR (entry_type IN ('HOLD', 'EXPIRE')   AND amount < 0)
           OR  entry_type = 'ADJUST'),
    CHECK ((entry_type IN ('HOLD', 'RELEASE')) = (job_id IS NOT NULL))
);

-- 긴급 신청. (job_id, requester_id) 복합 FK로 신청자가 실제 작업 주인임을 보장하고,
-- 같은 행의 CHECK로 본인 승인을 막는다
CREATE TABLE priority_request (
    request_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id        bigint NOT NULL UNIQUE,
    requester_id  bigint NOT NULL,
    reason        text   NOT NULL CHECK (length(reason) BETWEEN 10 AND 500),
    deadline_at   timestamptz NOT NULL,
    requested_at  timestamptz NOT NULL DEFAULT now(),
    decision      text   NOT NULL DEFAULT 'PENDING' CHECK (decision IN ('PENDING', 'APPROVED', 'REJECTED')),
    decided_by    bigint REFERENCES app_user (user_id),
    decided_at    timestamptz,
    FOREIGN KEY (job_id, requester_id) REFERENCES job (job_id, user_id),
    CONSTRAINT ck_no_self_approval CHECK (decided_by IS NULL OR decided_by <> requester_id),
    CHECK ((decision = 'PENDING') = (decided_by IS NULL AND decided_at IS NULL)),
    CHECK (deadline_at > requested_at)
);

-- 작업 상태 변경 이력
CREATE TABLE job_event (
    event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id         bigint NOT NULL REFERENCES job (job_id),
    from_status    text,
    to_status      text   NOT NULL,
    actor_type     text   NOT NULL CHECK (actor_type IN ('USER', 'WORKER', 'SYSTEM')),
    actor_user_id  bigint REFERENCES app_user (user_id),
    worker_id      bigint REFERENCES worker (worker_id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    memo           text
);

-- 무결성용 부분 UNIQUE 인덱스
CREATE UNIQUE INDEX ux_ledger_job_once    ON credit_ledger (job_id, entry_type) WHERE job_id IS NOT NULL; -- 작업당 HOLD·RELEASE 각 1건 (이중 정산 방지)
CREATE UNIQUE INDEX ux_job_running_worker ON job (worker_id) WHERE status = 'RUNNING';                -- 워커 1개는 작업 1개만 실행

-- 성능용 인덱스
CREATE INDEX ix_job_queue          ON job (semester_id, submitted_at) WHERE status = 'QUEUED';  -- 배정 후보 탐색
CREATE INDEX ix_job_usage          ON job (semester_id, finished_at) INCLUDE (user_id, charged_minutes); -- 최근 사용량 집계·기간별 통계 (index-only scan)
CREATE INDEX ix_job_user_submitted ON job (user_id, submitted_at DESC);                        -- 내 작업 목록
CREATE INDEX ix_job_lease          ON job (lease_expires_at) WHERE status = 'RUNNING';         -- 점유 만료 회수
CREATE INDEX ix_job_worker         ON job (worker_id);                                         -- GPU별 통계 (FK)
CREATE INDEX ix_ledger_wallet      ON credit_ledger (wallet_id, entry_id);                     -- 원장 조회·감사
CREATE INDEX ix_event_job          ON job_event (job_id, event_id);
CREATE INDEX ix_priority_pending   ON priority_request (deadline_at) WHERE decision = 'PENDING';

COMMIT;
