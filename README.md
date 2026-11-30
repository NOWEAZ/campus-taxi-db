# 대학 캠퍼스 카풀/택시 매칭 및 정산 관리 시스템 (`campus-carpool-db`)

VS Code 환경에서 **MySQL + Python + Streamlit + PyMySQL + Pandas** 기반으로 구현하는 대학 캠퍼스 카풀/택시 모집·참여 매칭 및 1/N 정산 관리 시스템입니다.

---

## 0. 에이전트 작업 지침 (Agent Instructions)

- **현재 환경 상태**: 로컬 MySQL 서버가 **아직 시작되지 않은 상태**입니다. DB 연결·SQL 실행·앱 테스트 전에 먼저 MySQL 서비스 구동 및 접속 확인을 안내하거나 자동화 스크립트를 준비하세요.
- **언어 및 스타일**: 모든 설명, 주석, UI 문구는 **한국어**를 기본으로 작성합니다.
- **데이터베이스 설계 원칙**:
  - 정규화(3NF/BCNF) 및 무결성 제약조건(도메인·개체·참조 무결성, `PRIMARY KEY`, `FOREIGN KEY`, `CHECK`, `UNIQUE`)을 준수합니다.
  - 정원 초과 방지, 1/N 정산 계산, 동시성 제어(`START TRANSACTION`, `SELECT ... FOR UPDATE`, `COMMIT`/`ROLLBACK`)를 SQL 및 Python 트랜잭션 로직으로 구현합니다.
- **작업 방식**: 한 번에 모든 파일을 뭉뚱그려 덮어쓰기보다 `sql/` → `app/` 순으로 단계별 파일을 생성하고 실행 검증이 가능하도록 구성하세요.

---

## 1. 권장 디렉터리 구조

```text
campus-carpool-db/
├── README.md                 # 프로젝트 개요 및 에이전트 작업 가이드
├── .env                      # DB 접속 정보 (Git 제외 권장)
├── .env.example              # 환경변수 템플릿
├── requirements.txt          # Python 의존성 목록
├── sql/
│   ├── 01_schema.sql         # 데이터베이스 및 테이블(PK, FK, 제약조건) 정의
│   ├── 02_seed.sql           # 테스트용 초기 샘플 데이터
│   └── 03_logic.sql          # 1/N 정산 프로시저, 트리거, 동시성 제어 쿼리
└── app/
    ├── db.py                 # PyMySQL 커넥션 및 트랜잭션 헬퍼
    ├── db_test.py            # MySQL 서버 접속 및 테이블 조회 스모크 테스트
    └── main.py               # Streamlit 매칭 및 정산 웹 애플리케이션