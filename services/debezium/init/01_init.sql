-- 컨테이너 최초 기동 시 자동 실행되어 초기 스냅샷(op: "r") 확인용 테이블/데이터 생성
CREATE TABLE IF NOT EXISTS public.users (
    id SERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    email VARCHAR(100) NOT NULL,
    resident_no VARCHAR(14),  -- 가짜 개인정보(마스킹 데모용)
    phone VARCHAR(13),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO public.users (name, email, resident_no, phone)
VALUES ('alice', 'alice@example.com', '950817-2123456', '010-1234-5678');
