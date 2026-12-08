# PostgreSQL Playground

Docker Compose를 이용해 PostgreSQL을 실행하고 기본적인 데이터베이스 작업(CRUD)을 실습하는 프로젝트입니다.

PostgreSQL의 기본 사용법과 Docker Volume을 이용한 데이터 영속성(Persistence)을 확인할 수 있습니다.

## 1. 프로젝트 개요

### 핵심 학습 내용

- PostgreSQL 컨테이너 실행 및 관리
- 데이터베이스 및 테이블 생성
- SQL 기반 CRUD(Create, Read, Update, Delete)
- Docker Volume을 이용한 데이터 영속성
- 컨테이너 삭제 및 재생성 후 데이터 유지 확인

### 구성

| 구성 요소      | 설명                             |
| -------------- | -------------------------------- |
| PostgreSQL 18  | 관계형 데이터베이스              |
| Docker Compose | PostgreSQL 컨테이너 실행 및 관리 |
| Docker Volume  | PostgreSQL 데이터 영속성 보장    |

## 2. 실행 방법

### 사전 요구 사항

- Docker Desktop
- Docker Compose

### PostgreSQL 실행

```bash
docker compose up -d
```

실행 상태 확인:

```bash
docker compose ps
```

### PostgreSQL 접속

```bash
docker exec -it postgres-playground psql -U admin -d playground
```

접속에 성공하면 다음과 같은 프롬프트가 표시됩니다.

```text
playground=#
```

## 3. 데이터베이스 정보

| 항목     | 값          |
| -------- | ----------- |
| Host     | localhost   |
| Port     | 5432        |
| Database | playground  |
| Username | admin       |
| Password | password123 |

DBeaver, pgAdmin 등의 GUI 클라이언트를 이용해 접속할 수도 있습니다.

## 4. CRUD 실습

PostgreSQL에 접속한 상태에서 다음 SQL을 실행합니다.

### 4.1 테이블 생성 (CREATE)

```sql
CREATE TABLE users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    age INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### 4.2 데이터 추가 (INSERT)

```sql
INSERT INTO users (name, email, age)
VALUES
    ('Kim', 'kim@example.com', 25),
    ('Lee', 'lee@example.com', 30),
    ('Park', 'park@example.com', 28);
```

### 4.3 데이터 조회 (READ)

```sql
SELECT * FROM users;
```

조건 검색:

```sql
SELECT * FROM users
WHERE age >= 28;
```

### 4.4 데이터 수정 (UPDATE)

```sql
UPDATE users
SET age = 26
WHERE email = 'kim@example.com';
```

### 4.5 데이터 삭제 (DELETE)

```sql
DELETE FROM users
WHERE email = 'lee@example.com';
```

## 5. 데이터 영속성 확인

Docker Volume을 이용해 컨테이너의 생명주기와 데이터 저장소의 생명주기가 분리되는 것을 확인합니다.

### Volume 확인

```bash
docker volume ls
```

### 컨테이너 삭제

```bash
docker compose down
```

### PostgreSQL 재실행

```bash
docker compose up -d
```

### 기존 데이터 확인

```bash
docker exec -it postgres-playground psql -U admin -d playground
```

```sql
SELECT * FROM users;
```

컨테이너를 삭제하고 재생성했음에도 기존 데이터가 유지되는 것을 확인할 수 있습니다.

이는 PostgreSQL 데이터가 컨테이너 내부가 아닌 별도의 Docker Volume에 저장되기 때문입니다.

## 6. 컨테이너 관리

| 명령어                            | 설명                    |
| --------------------------------- | ----------------------- |
| `docker compose up -d`            | PostgreSQL 실행         |
| `docker compose stop`             | 컨테이너 중지           |
| `docker compose start`            | 컨테이너 시작           |
| `docker compose down`             | 컨테이너 삭제           |
| `docker compose logs -f postgres` | PostgreSQL 로그 확인    |
| `docker compose ps`               | 컨테이너 상태 확인      |
| `docker volume ls`                | Docker Volume 목록 확인 |

### 데이터까지 완전히 초기화

```bash
docker compose down -v
```

컨테이너와 연결된 Docker Volume까지 삭제합니다.

**주의:** Volume 삭제 시 PostgreSQL에 저장된 모든 데이터가 사라집니다.

## 7. 학습 결과

이 프로젝트를 통해 다음 개념을 확인할 수 있습니다.

- PostgreSQL은 관계형 데이터베이스로 SQL을 이용해 데이터를 관리합니다.
- 테이블의 데이터를 INSERT, SELECT, UPDATE, DELETE로 조작할 수 있습니다.
- Docker Container와 Volume은 독립적인 생명주기를 가집니다.
- Docker Volume을 사용하면 컨테이너를 삭제하고 재생성해도 데이터를 유지할 수 있습니다.

## 8. 참고 자료

- [PostgreSQL 공식 문서](https://www.postgresql.org/docs/)
- [Docker 공식 문서](https://docs.docker.com/)
- [Docker Compose 공식 문서](https://docs.docker.com/compose/)
