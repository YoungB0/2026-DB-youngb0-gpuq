-- 초기 데이터 (모든 인물은 가상). 실행: psql -d gpuq -f sql/seed.sql  (schema.sql 다음에 실행)
-- 모든 사용자의 비밀번호: pass1234 (시연용)
-- 결과: 사용자 9명, 학기 1개, GPU 4장·워커 4개, 과거 작업 1,200건(상태 이력·원장 포함)

BEGIN;

INSERT INTO app_user (login_name, display_name, role, password_hash)
SELECT v.login, v.name, v.role,
       'scrypt$16384$8$1$a1b2c3d4e5f60718293a4b5c6d7e8f90$6efd4ce545f9cdabd070dfb4995418738682c52c57e214650749ded805eb5ba1'
FROM (VALUES ('ta_kim',   '김조교', 'ADMIN'),
             ('lee',      '이학생', 'STUDENT'),
             ('park',     '박학생', 'STUDENT'),
             ('choi',     '최학생', 'STUDENT'),
             ('jung',     '정학생', 'STUDENT'),
             ('kang',     '강학생', 'STUDENT'),
             ('yoon',     '윤학생', 'STUDENT'),
             ('han',      '한학생', 'STUDENT'),
             ('seo',      '서학생', 'STUDENT')) AS v(login, name, role);

-- 2026-2학기 (겨울방학 포함). 규칙 설정값은 관리자가 바꿀 수 있음
INSERT INTO semester (code, starts_on, ends_on, base_credit, max_running_per_user, max_est_minutes,
                      aging_minutes, usage_window_days, lease_seconds, max_attempts, priority_limit, updated_by)
SELECT '2026-2', DATE '2026-09-01', DATE '2027-02-28', 6000, 2, 720, 180, 7, 30, 3, 3, user_id
FROM app_user WHERE login_name = 'ta_kim';

INSERT INTO gpu (label) VALUES ('gpu0'), ('gpu1'), ('gpu2'), ('gpu3');
INSERT INTO worker (gpu_id, worker_name) SELECT gpu_id, 'worker-' || label FROM gpu;

-- 학기 크레딧 일괄 지급 (QRY-32와 같은 문장)
WITH s AS (SELECT semester_id, base_credit FROM semester WHERE code = '2026-2'),
w AS (INSERT INTO wallet (user_id, semester_id, balance)
      SELECT u.user_id, s.semester_id, s.base_credit FROM app_user u CROSS JOIN s
      ON CONFLICT (user_id, semester_id) DO NOTHING
      RETURNING wallet_id, balance)
INSERT INTO credit_ledger (wallet_id, entry_type, amount, created_by, memo, created_at)
SELECT wallet_id, 'GRANT', balance, (SELECT user_id FROM app_user WHERE login_name = 'ta_kim'), '학기 지급',
       TIMESTAMPTZ '2026-09-01 09:00+09'
FROM w;

-- 과거 작업 1,200건 (성능 비교·통계·공정성 시연용). 사용자별 사용량이 고르지 않도록 분포를 치우침.
-- 시각은 실행 시점 기준 최근 84일에 퍼지게 만들어, 언제 실행해도 '최근 7일 사용량'이 생긴다
CREATE TEMP TABLE tmp_hist ON COMMIT DROP AS
SELECT g AS n,
       (SELECT user_id FROM app_user WHERE login_name =
            (ARRAY['lee','lee','park','park','choi','choi','jung','kang','yoon','han','seo','ta_kim'])[1 + (g * 7) % 12]) AS user_id,
       10 + (g * 37) % 51                                                        AS est,
       date_trunc('hour', now()) - interval '84 days' + make_interval(mins => g * 100) AS submitted_at, -- 마지막 작업이 실행 전날쯤 끝나도록 상대 시각 사용
       (g * 13) % 90                                                             AS wait_min,
       CASE WHEN g % 20 = 0 THEN 'FAILED' WHEN g % 25 = 0 THEN 'CANCELLED' ELSE 'SUCCEEDED' END AS status
FROM generate_series(1, 1200) g;

INSERT INTO job (user_id, semester_id, title, command, est_minutes, status, submitted_at, worker_id,
                 started_at, finished_at, attempt_count, charged_minutes, fail_reason)
SELECT t.user_id, s.semester_id, '과거 작업 #' || t.n, 'sim:ok', t.est, t.status, t.submitted_at,
       (SELECT worker_id FROM worker ORDER BY worker_id OFFSET t.n % 4 LIMIT 1),
       t.submitted_at + make_interval(mins => t.wait_min),
       t.submitted_at + make_interval(mins => t.wait_min + t.est * 2 / 3),
       1,
       CASE t.status WHEN 'SUCCEEDED' THEN t.est * 2 / 3 WHEN 'CANCELLED' THEN t.est / 3
                     ELSE CASE WHEN t.n % 40 = 0 THEN 0 ELSE t.est END END,
       CASE WHEN t.status = 'FAILED' THEN CASE WHEN t.n % 40 = 0 THEN 'SYSTEM' ELSE 'USER' END END
FROM tmp_hist t CROSS JOIN semester s
WHERE s.code = '2026-2'
ORDER BY t.n;

INSERT INTO job_event (job_id, from_status, to_status, actor_type, worker_id, created_at)
SELECT job_id, NULL, 'QUEUED', 'USER', NULL, submitted_at FROM job
UNION ALL
SELECT job_id, 'QUEUED', 'RUNNING', 'WORKER', worker_id, started_at FROM job
UNION ALL
SELECT job_id, 'RUNNING', status, CASE WHEN status = 'CANCELLED' THEN 'USER' ELSE 'WORKER' END, worker_id, finished_at FROM job;

-- 과거 작업의 예치·반환 원장과 잔액 (잔액 = 원장 합계가 되도록)
INSERT INTO credit_ledger (wallet_id, job_id, entry_type, amount, memo, created_at)
SELECT w.wallet_id, j.job_id, 'HOLD', -j.est_minutes, '작업 제출 예치', j.submitted_at
FROM job j JOIN wallet w ON w.user_id = j.user_id AND w.semester_id = j.semester_id;

INSERT INTO credit_ledger (wallet_id, job_id, entry_type, amount, memo, created_at)
SELECT w.wallet_id, j.job_id, 'RELEASE', j.est_minutes - j.charged_minutes, '정산 반환', j.finished_at
FROM job j JOIN wallet w ON w.user_id = j.user_id AND w.semester_id = j.semester_id
WHERE j.est_minutes - j.charged_minutes > 0;

UPDATE wallet w SET balance = l.total
FROM (SELECT wallet_id, SUM(amount) AS total FROM credit_ledger GROUP BY wallet_id) l
WHERE l.wallet_id = w.wallet_id;

COMMIT;
