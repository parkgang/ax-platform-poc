-- 컨테이너 최초 기동 시 자동 실행되어 초기 스냅샷(op: "r") 확인용 테이블/데이터 생성
CREATE TABLE IF NOT EXISTS public.users (
    id SERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    email VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO public.users (name, email) VALUES ('alice', 'alice@example.com');
