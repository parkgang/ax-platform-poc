# AX 플랫폼 로컬 실행 단축 명령
# 실제 정의는 compose.yaml 과 services/*/ 의 compose 파일에 있다.
# 서비스 지정: make up s="qdrant neo4j" / make logs s=debezium-server

COMPOSE := docker compose
s ?=

.PHONY: help up down reset ps logs build config

help: ## 사용 가능한 명령 목록
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-8s\033[0m %s\n", $$1, $$2}'

up: ## 전체(또는 s=) 기동 — 초기화 작업 포함, healthy 될 때까지 대기
	$(COMPOSE) up -d --wait $(s)

down: ## 컨테이너 중지/삭제 (데이터 볼륨 유지)
	$(COMPOSE) down $(s)

reset: ## 데이터 볼륨(+ Qdrant bind mount)까지 삭제 후 처음부터 다시 기동
	$(COMPOSE) down -v
	rm -rf services/qdrant/qdrant_storage
	$(COMPOSE) up -d --wait

ps: ## 상태 확인
	$(COMPOSE) ps -a $(s)

logs: ## 로그 follow (s= 로 서비스 지정)
	$(COMPOSE) logs -f $(s)

build: ## 로컬 빌드 이미지 재빌드
	$(COMPOSE) build $(s)

config: ## 병합된 compose 설정 검증/출력
	$(COMPOSE) config
