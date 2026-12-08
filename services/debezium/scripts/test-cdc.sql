-- 1) INSERT -> op: "c" (Create) 이벤트 발생
INSERT INTO public.users (name, email)
VALUES ('kim', 'kim@example.com');

-- 2) UPDATE (기본 REPLICA IDENTITY DEFAULT) -> op: "u" (before는 null)
UPDATE public.users
SET email = 'kim.new@example.com'
WHERE name = 'kim';

-- 3) REPLICA IDENTITY FULL 설정 후 UPDATE -> before에 변경 전 전체 컬럼 포함
ALTER TABLE public.users REPLICA IDENTITY FULL;

UPDATE public.users
SET name = 'park'
WHERE email = 'kim.new@example.com';

-- 4) DELETE -> op: "d" (Delete, 이후 tombstone null 이벤트 동반 가능)
DELETE FROM public.users
WHERE name = 'park';

-- 5) Debezium이 생성한 Logical Replication Slot 상태 확인
SELECT slot_name, plugin, slot_type, active, restart_lsn, confirmed_flush_lsn
FROM pg_replication_slots;
