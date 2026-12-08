# SeaweedFS Object Storage

SeaweedFS를 활용한 S3 호환 Object Storage 컨셉 구현 프로젝트.

AX 플랫폼의 데이터 레이크에서 원천 데이터와 가공 데이터를 저장하는 Object Storage 계층을 구현한다.

SeaweedFS를 S3 호환 스토리지로 구축하고 AWS CLI를 통해 Bucket 및 Object를 관리한다.

## 1. 프로젝트 목적

이 프로젝트는 AX 플랫폼에서 Object Storage가 담당하는 역할과 동작 방식을 이해하기 위한 컨셉 구현이다.

주요 구현 목표:

- SeaweedFS 기반 Object Storage 구축
- S3 API를 통한 Bucket 및 Object 관리
- 파일 업로드, 다운로드, 조회, 삭제 구현
- Object Storage의 데이터 영속성 확인
- Apache Iceberg 등 외부 데이터 플랫폼과 연동할 수 있는 기반 마련

### 핵심 개념

| 개념           | 설명                                               |
| -------------- | -------------------------------------------------- |
| Object Storage | 파일을 Object 단위로 저장하는 스토리지             |
| Bucket         | Object를 논리적으로 그룹화하는 저장 공간           |
| Object         | 실제 저장되는 파일 데이터                          |
| S3 API         | 외부 애플리케이션이 스토리지에 접근하는 인터페이스 |
| Master         | Volume Server 및 데이터 저장 위치 관리             |
| Volume Server  | 실제 데이터 저장                                   |
| Filer          | 파일 및 디렉터리 메타데이터 관리                   |
| S3 Gateway     | S3 API 요청 처리                                   |

## 2. 아키텍처

```text
                  Application
                       |
                    S3 API
                       |
                SeaweedFS S3 Gateway
                       |
                     Filer
                       |
                    Master
                       |
                 Volume Server
                       |
                 Object Storage
```

### 구성 요소

- Master: 스토리지 클러스터와 Volume 관리
- Volume Server: 실제 Object 데이터 저장
- Filer: 파일 시스템 인터페이스 및 메타데이터 관리
- S3 Gateway: AWS S3 호환 API 제공

본 프로젝트는 로컬 개발 환경에서 단일 노드로 실행한다.

## 3. 기술 스택

| 구분                    | 기술                     |
| ----------------------- | ------------------------ |
| Object Storage          | SeaweedFS                |
| Container               | Docker                   |
| Container Orchestration | Docker Compose           |
| Storage API             | Amazon S3 Compatible API |
| CLI                     | AWS CLI                  |

## 4. 실행 방법

### 사전 요구 사항

- Docker Desktop
- Docker Compose
- Homebrew

AWS CLI 설치:

```bash
brew install awscli
```

설치 확인:

```bash
aws --version
```

### SeaweedFS 실행

```bash
docker compose up -d
```

컨테이너 상태 확인:

```bash
docker compose ps
```

로그 확인:

```bash
docker compose logs -f
```

### 접속 정보

| 서비스        | 주소                  | 설명                       |
| ------------- | --------------------- | -------------------------- |
| Master UI     | http://localhost:9333 | Master 상태 및 Volume 관리 |
| Volume Server | http://localhost:8080 | Volume 정보                |
| Filer         | http://localhost:8888 | 파일 탐색                  |
| S3 API        | http://localhost:8333 | S3 호환 API                |

## 5. AWS CLI 설정

SeaweedFS의 S3 Gateway에 AWS CLI로 접근하기 위한 설정이다.

### 5.1 AWS CLI 프로필 생성

```bash
aws configure --profile seaweedfs
```

입력값:

```text
AWS Access Key ID: admin
AWS Secret Access Key: secret
Default region name: us-east-1
Default output format: json
```

위 인증 정보는 별도의 S3 인증 설정을 하지 않은 로컬 실습 환경의 예시다.

### 5.2 환경 변수 설정

반복적으로 사용하는 옵션을 환경 변수로 설정한다.

```bash
export AWS_PROFILE=seaweedfs
export AWS_ENDPOINT_URL=http://localhost:8333
```

이후 AWS CLI 명령에서 `--profile`과 `--endpoint-url`을 매번 지정하지 않아도 된다.

## 6. Bucket CRUD 실습

### 6.1 Bucket 생성 (Create)

```bash
aws s3 mb s3://raw
```

### 6.2 Bucket 조회 (Read)

전체 Bucket 조회:

```bash
aws s3 ls
```

특정 Bucket 상세 확인:

```bash
aws s3api head-bucket --bucket raw
```

### 6.3 Bucket 삭제 (Delete)

```bash
aws s3 rb s3://raw
```

Bucket 내부에 Object가 존재하면 삭제되지 않는다.

내부 Object까지 삭제:

```bash
aws s3 rb s3://raw --force
```

## 7. Object CRUD 실습

테스트 디렉터리 생성:

```bash
mkdir -p samples
```

테스트 파일 생성:

```bash
echo '{"id": 1, "name": "AX Platform"}' > samples/sample.json
```

### 7.1 Object 업로드 (Create)

```bash
aws s3 cp samples/sample.json s3://raw/sample.json
```

### 7.2 Object 조회 (Read)

Bucket 내부 Object 조회:

```bash
aws s3 ls s3://raw/
```

Object 상세 정보:

```bash
aws s3api head-object \
  --bucket raw \
  --key sample.json
```

### 7.3 Object 다운로드 (Read)

```bash
aws s3 cp s3://raw/sample.json ./downloaded.json
```

내용 확인:

```bash
cat downloaded.json
```

### 7.4 Object 수정 (Update)

원본 파일 수정:

```bash
echo '{"id": 1, "name": "Updated AX Platform"}' > samples/sample.json
```

다시 업로드:

```bash
aws s3 cp samples/sample.json s3://raw/sample.json
```

동일한 Object Key로 업로드하면 기존 Object가 새로운 데이터로 대체된다.

다시 다운로드해서 바뀐 내용을 확인해보세요!

### 7.5 Object 삭제 (Delete)

```bash
aws s3 rm s3://raw/sample.json
```

삭제 확인:

```bash
aws s3 ls s3://raw/
```

## 8. S3 API 직접 호출

AWS CLI는 내부적으로 S3 API를 호출한다.

`aws s3`는 파일 업로드 및 다운로드 같은 고수준 명령을 제공하고, `aws s3api`는 S3 API 작업을 세밀하게 제어할 수 있다.

예를 들어 Bucket 생성은 다음 두 가지 방식으로 가능하다.

```bash
aws s3 mb s3://raw
```

```bash
aws s3api create-bucket --bucket raw
```

Object 조회도 마찬가지다.

```bash
aws s3 ls s3://raw/
```

```bash
aws s3api list-objects-v2 --bucket raw
```

두 인터페이스의 차이를 이해하는 것이 S3 API 학습의 핵심이다.

## 9. 데이터 영속성 확인

Docker Volume을 사용하여 컨테이너 재시작 후에도 데이터가 유지되는지 확인한다.

컨테이너 중지 및 삭제:

```bash
docker compose down
```

다시 실행:

```bash
docker compose up -d
```

Bucket 및 Object 확인:

```bash
aws s3 ls
aws s3 ls s3://raw/
```

기존 데이터가 유지되면 정상이다.

데이터까지 완전히 삭제:

```bash
docker compose down -v
```

주의: `-v` 옵션은 Docker Volume에 저장된 실습 데이터까지 삭제한다.

## 10. AX 플랫폼 연계

본 프로젝트는 향후 AX 플랫폼의 데이터 레이크에서 Object Storage 계층으로 활용할 수 있다.

```text
PostgreSQL
    |
 Debezium
    |
  Kafka
    |
  Consumer
    |
 Apache Iceberg
    |
  SeaweedFS
    |
 Object Storage
```

각 구성 요소의 역할:

| 구성 요소      | 역할                                    |
| -------------- | --------------------------------------- |
| PostgreSQL     | 원천 데이터 저장                        |
| Debezium       | 데이터 변경 사항 감지                   |
| Kafka          | 변경 이벤트 전달                        |
| Consumer       | 이벤트 처리 및 데이터 적재              |
| Apache Iceberg | 데이터 레이크 테이블 관리               |
| SeaweedFS      | Parquet 및 Iceberg 메타데이터 파일 저장 |

Apache Iceberg는 테이블의 스키마, 스냅샷, 메타데이터 등을 관리한다.

실제 데이터 파일과 Iceberg 메타데이터 파일은 SeaweedFS에 저장할 수 있다.

현재 프로젝트는 Object Storage의 독립적인 동작을 검증하는 단계이며, Iceberg 및 Kafka 연동은 후속 프로젝트에서 진행한다.

## 11. 주요 명령어

| 명령어                      | 설명                      |
| --------------------------- | ------------------------- |
| `docker compose up -d`      | SeaweedFS 실행            |
| `docker compose down`       | 컨테이너 중지 및 삭제     |
| `docker compose logs -f`    | 로그 확인                 |
| `aws s3 ls`                 | Bucket 목록               |
| `aws s3 mb s3://raw`        | Bucket 생성               |
| `aws s3 rb s3://raw`        | Bucket 삭제               |
| `aws s3 cp`                 | Object 업로드 및 다운로드 |
| `aws s3 rm`                 | Object 삭제               |
| `aws s3api head-object`     | Object 메타데이터 조회    |
| `aws s3api list-objects-v2` | Object 목록 조회          |

## 12. 참고 자료

- [SeaweedFS GitHub](https://github.com/seaweedfs/seaweedfs)
- [SeaweedFS Documentation](https://github.com/seaweedfs/seaweedfs/wiki)
- [AWS CLI Documentation](https://docs.aws.amazon.com/cli/)
- [Amazon S3 API Documentation](https://docs.aws.amazon.com/AmazonS3/latest/API/Welcome.html)
