-- CDC 동작 확인용 변경 SQL. 실행 후 Trino 로 iceberg.cdc.cdc_public_users 의 __op / __deleted 를 확인한다.
-- 실행: docker exec -i cdc-postgres-main psql -U postgres -d postgres < services/debezium/scripts/test-cdc.sql

-- 1) INSERT -> __op = 'c'
INSERT INTO public.users (name, email)
VALUES ('kim', 'kim@example.com');

-- 2) UPDATE -> __op = 'u' (PK 기준으로 같은 행이 최신 값으로 덮어써진다)
UPDATE public.users
SET email = 'kim.new@example.com'
WHERE name = 'kim';

-- 3) REPLICA IDENTITY FULL: WAL 에 변경 전 전체 컬럼을 남긴다 (sink 가 unwrap 해서 Iceberg 결과는 같다)
ALTER TABLE public.users REPLICA IDENTITY FULL;

UPDATE public.users
SET name = 'park'
WHERE email = 'kim.new@example.com';

-- 4) DELETE -> __op = 'd', __deleted = 'true' (upsert-keep-deletes 라 행이 남는다)
DELETE FROM public.users
WHERE name = 'park';

-- 5) Debezium 이 만든 Logical Replication Slot 상태 확인
SELECT slot_name, plugin, slot_type, active, restart_lsn, confirmed_flush_lsn
FROM pg_replication_slots;
