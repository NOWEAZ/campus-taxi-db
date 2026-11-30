# 대학 캠퍼스 택시 동승 매칭 및 정산 관리 시스템 — 의사결정·근거 및 프롬프트 정리

> **작성일**: 2026-11-30  
> **프로젝트**: `campus-carpool-db` (고려대학교 세종캠퍼스 택시 동승 매칭 및 1/N 정산 관리 시스템)  
> **개발 환경**: Windows + VS Code + MySQL 8.0 (Workbench GUI) + Python 3.14 (`uv` `.venv`) + Streamlit + PyMySQL + Pandas

---

## 1. 프로젝트 최종 구조 개요

### 1.1 파일 구성
| 경로 | 역할 |
| :--- | :--- |
| [README.md](file:///c:/DatabaseProj/README.md) | 프로젝트 초기 개요 및 에이전트 작업 가이드 |
| [.env.example](file:///c:/DatabaseProj/.env.example) | MySQL 접속 환경변수 템플릿 |
| [requirements.txt](file:///c:/DatabaseProj/requirements.txt) | `pymysql`, `cryptography`, `python-dotenv`, `pandas`, `streamlit` 의존성 목록 |
| [sql/01_schema.sql](file:///c:/DatabaseProj/sql/01_schema.sql) | 7개 핵심 테이블(`Users`, `Spots`, `CampusBuilding`, `Party`, `PartyMember`, `Settlement`, `MannerCheck`) 및 무결성 제약조건 정의 |
| [sql/02_seed.sql](file:///c:/DatabaseProj/sql/02_seed.sql) | 고려대 세종 5구역(21개 건물)·주변 13거점·샘플 회원/파티/정산/매너 체크 초기 데이터 |
| [sql/03_logic.sql](file:///c:/DatabaseProj/sql/03_logic.sql) | 정원 초과 방지·요금 자동 산출·완료 파티 매너 체크 트리거(6개), 트랜잭션 프로시저(4개), Workbench 멀티 탭 동시성 실습 시나리오 |
| [app/db.py](file:///c:/DatabaseProj/app/db.py) | `.env` 기반 PyMySQL 커넥션 및 `with get_connection() as conn:` 트랜잭션 컨텍스트 매니저 |
| [app/db_test.py](file:///c:/DatabaseProj/app/db_test.py) | MySQL 서버 접속, `campus_carpool` DB, 필수 7개 테이블 레코드·제약조건 점검 스크립트 |
| [app/main.py](file:///c:/DatabaseProj/app/main.py) | Streamlit 웹 애플리케이션 (모집중 파티 목록/나의 파티/새 파티 개설/1:N 정산/신뢰 지표·매너 체크/사이드바 사용자 등록) |
| [docs/PROJECT_DECISIONS_AND_PROMPTS.md](file:///c:/DatabaseProj/docs/PROJECT_DECISIONS_AND_PROMPTS.md) | 프로젝트 진행 간 의사결정·근거·트러블슈팅·사용 프롬프트 정리 문서 |

### 1.2 최종 데이터베이스 테이블 (7개)
1. **`Users`**: 회원 기본 정보(학번·이메일·연락처 UNIQUE, 계좌 쌍 일관성 CHECK)
2. **`Spots`**: 대표 택시 승하차 거점 18개(교내 5구역 + 주변 13개, 좌표 및 `is_out_of_city` 시계외 여부 포함)
3. **`CampusBuilding`**: 교내 21개 세부 건물/지점 → 5개 구역 대표 승하차 거점(`pickup_spot_id`) 자동 매핑
4. **`Party`**: 택시 동승 모집 파티 (출발≠도착, 정원 2~8명, 상태 `RECRUITING`/`FULL`/`COMPLETED`/`CANCELLED`)
5. **`PartyMember`**: 파티 참여자 및 참여/탈퇴 상태 (`JOINED`/`LEFT`, M:N 해소)
6. **`Settlement`**: 1/N 정산 및 납부 상태 (`(party_id, user_id)` 복합 FK → `PartyMember`)
7. **`MannerCheck`**: 운행 완료 동승자 원클릭 매너 체크 (`ON_TIME`/`FAST_PAY`/`KIND_MANNER`/`LATE_OR_NOSHOW`, 자기 자신 체크 금지)

---

## 2. 핵심 의사결정 사항 및 근거 (Decision Log)

### D1. 환경 분리 및 PyMySQL 트랜잭션 컨텍스트 매니저 도입
- **결정**:
  - `.env` 파일로 DB 접속 정보를 분리하고, MySQL 8.0 기본 인증(`caching_sha2_password`) 대응을 위해 `cryptography`를 `requirements.txt`에 포함.
  - [app/db.py](file:///c:/DatabaseProj/app/db.py)에 `with get_connection() as conn:` 컨텍스트 매니저를 구현해 정상 완료 시 `COMMIT`, 예외 시 `ROLLBACK`, 종료 시 `close()`를 자동 보장.
  - 스모크 테스트([app/db_test.py](file:///c:/DatabaseProj/app/db_test.py))에서 Windows MySQL의 `lower_case_table_names=1` 기본 동작을 고려해 `information_schema` 테이블명을 소문자 기준으로 비교.
- **근거**:
  - 비밀번호 등 민감정보의 코드 하드코딩을 방지하고, Python 코드 곳곳에서 커넥션 누수나 `ROLLBACK` 누락으로 락이 유지되는 사고를 원천 차단하기 위함.

### D2. 3NF/BCNF 정규화 및 MySQL 8.0 무결성 제약조건 설계
- **결정**:
  - `Party` 테이블에 `current_members` 같은 파생 속성을 두지 않고 `PartyMember`의 `JOINED` 상태 집계로 일관성 유지.
  - `CHECK` 제약조건에 포함된 컬럼을 참조하는 외래키(`Party.origin_spot_id`, `Party.dest_spot_id`, `MannerCheck.checker_id`, `MannerCheck.target_id`)는 모두 `ON UPDATE RESTRICT ON DELETE RESTRICT`로 설정.
  - `Settlement`와 `MannerCheck`는 `(party_id, user_id)` 복합 외래키로 `PartyMember`를 참조하도록 설계.
- **근거**:
  - 파생 속성 중복으로 인한 갱신 이상(Update Anomaly) 방지.
  - MySQL 8.0에서 `CHECK` 제약조건 컬럼에 `CASCADE`나 `SET NULL` FK 액션을 걸면 발생하는 **Error 3823** 회피.
  - 해당 파티에 실제 소속된 멤버만 정산 및 후기 대상이 될 수 있도록 DB 레벨에서 참조 무결성 강제.

### D3. DB 비즈니스 로직(트리거 + 스토어드 프로시저 + 동시성 제어)
- **결정**:
  - `PartyMember`에 `BEFORE/AFTER INSERT·UPDATE` 트리거 4개를 두어 정원(`max_members`) 초과 및 종료/취소 파티 참여를 차단하고, 정원 도달 시 `RECRUITING` ↔ `FULL` 상태를 자동 동기화.
  - `sp_join_party`, `sp_leave_party`, `sp_settle_party` 프로시저 내부에서 `START TRANSACTION` + `SELECT ... FOR UPDATE`로 대상 `Party` 행을 잠가 동시성 경합을 직렬화.
  - **1/N 나머지 원 단위 처리 규칙**: `estimated_fare DIV N`으로 균등 분할하고, 나머지(`MOD`) 1~(N-1)원은 방장(`LEADER`, 미참여 시 최선참 참여자)에게 합산해 `SUM(amount_due) = estimated_fare`를 1원 오차 없이 보장.
  - 요금 계산 프로시저는 `CREATE FUNCTION` 대신 `CREATE PROCEDURE (sp_estimate_taxi_fare)`로 구현하고, Python 호출 시 `while cur.nextset(): pass` 처리.
- **근거**:
  - 앱(Streamlit)뿐만 아니라 SQL 직접 삽입·동시 요청에서도 정원 초과와 정산 오차를 막기 위한 DB 방어선 구축.
  - `CREATE FUNCTION` 시 로컬 MySQL 환경에서 발생할 수 있는 `log_bin_trust_function_creators` / `SUPER` 권한 오류(Error 1418/1419)와 PyMySQL 다중 결과셋 `Commands out of sync` 오류를 사전에 차단.

### D4. MySQL Workbench GUI 중심 실습 및 기존 수업 DB 격리
- **결정**:
  - CLI(`mysql < ...`) 대신 MySQL Workbench GUI에서 바로 실행·검증할 수 있도록 `01_schema.sql`, `02_seed.sql`, `03_logic.sql` 말미에 **Result Grid 확인용 조회 쿼리**를 추가.
  - `02_seed.sql`과 `03_logic.sql`의 모든 `DELETE`/`UPDATE`에 PK 조건(`WHERE ..._id > 0` 등)을 명시해 Workbench 기본 `SQL_SAFE_UPDATES = 1` 모드에서도 `Error 1175` 없이 실행되도록 보완.
  - 모든 스크립트 상단에 `USE campus_carpool;`을 고정해 동일 `Local instance MySQL80` 서버 내 기존 수업 DB를 건드리지 않도록 격리(추가로 전용 계정 `carpool_user` 분리 가이드 제공).
- **근거**:
  - 사용자가 기존 수업 자료가 들어 있는 로컬 MySQL80 인스턴스에서 Workbench GUI로 테이블, 트리거, 프로시저, T1/T2 락 대기·데드락을 안전하고 직관적으로 관찰하길 원함.

### D5. 카풀(`CARPOOL`) 기능 삭제 및 택시 동승 전용화
- **결정**:
  - `Party.transport_type` 컬럼과 UI 내 `택시 / 카풀` 구분, 이동 수단 필터, 카풀 관련 시드·주석을 모두 제거해 **택시 동승 전용 시스템**으로 단일화.
  - 단, 기존 로컬 DB 연결 및 설정(`campus_carpool` DB명, `.env`, `README.md`)은 호환성을 위해 유지.
- **근거**:
  - 학생이 자차로 운전하는 카풀보다 캠퍼스~역·터미널 간 **택시 합승 및 1/N 정산**이 실제 핵심 시나리오에 부합하며, 불필요한 분기 제거로 UI·스키마가 명확해짐.

### D6. 사용자 등록 기능 추가 및 개인정보 노출 최소화
- **결정**:
  - 초기에는 5번째 탭(`👤 사용자 등록 및 목록`)을 추가했으나, 이후 **전체 회원 목록 표(학번·이메일·연락처·계좌번호 포함)를 웹 화면에서 제거**하고 **좌측 사이드바 `👤 현재 로그인 사용자` 아래 접이식 패널(`➕ 신규 사용자 등록`)**로 이동.
  - 신규 회원 등록 성공 시 `pending_selected_user_id`를 통해 즉시 로그인 사용자로 자동 전환.
- **근거**:
  - 타인의 학번·연락처·계좌번호 등 개인정보가 웹 화면에 노출되는 문제를 방지하고, 사이드바에서 회원 전환과 신규 등록을 한 흐름으로 처리해 화면 구성을 간결하게 유지하기 위함.

### D7. 수동 요금 입력 → 좌표 기반 세종시 중형택시 예상 요금 자동 계산
- **결정**:
  - 파티 개설 시 방장이 금액을 직접 입력하던 방식을 폐기하고, `Spots`의 위도·경도 좌표(Haversine 공식 × 도로 우회 보정 `1.3배`)와 출발 시각·시계외 여부를 이용한 **세종특별자치시 중형택시 기준 자동 산출**으로 전환.
  - **산출 기준**: 기본요금 `4,000원`(기본 `1.5km`) + 초과 거리 `97m`당 `100원` + 심야(`22:00~04:00`) `+30%` + 타지역 시계외(`is_out_of_city = 1`) `+20%`, 100원 단위 정수 반올림.
  - `app/main.py` 실시간 미리보기와 `sql/03_logic.sql`(`trg_party_before_insert_fare`, `sp_estimate_taxi_fare`)이 완전히 동일한 정수식을 공유. (하차 후 실제 미터기 요금이 다를 때만 방장 전용 관리에서 확정 수정 및 자동 요금 복원 가능)
- **근거**:
  - 초기에는 서울 기준(`4,800원 / 1.6km / 131m / 심야 20%`)과 예시 좌표를 적용했으나, 실제 서비스 대상지를 **고려대학교 세종캠퍼스**로 확정하면서 지역 현실성과 정합성을 맞추기 위해 세종시 택시 요금 체계로 고도화.

### D8. 고려대학교 세종캠퍼스 교내 5구역(21개 지점) 자동 매칭 및 주변 13개 거점 구성
- **결정**:
  - 교내 21개 건물/지점을 모두 개별 `Party` 거점으로 두지 않고, **`CampusBuilding` 테이블**을 신설해 **교내 5개 대표 택시 승하차 거점(`Spots` 1~5)**으로 자동 매칭:
    1. **과기2관·학술정보원 뒤**: 정의관, 진리관, 미래관, 자유관, 과학기술2관, 학술정보원
    2. **농심국제관 앞**: 과학기술1관, 약학대학연구실험동, 농심국제관, 산학협력관, 가속기ICT융합관
    3. **석원경상관 앞**: 공공정책관(공공정책대학), 행정관, 석원경상관, 문화융합관, 학생회관, 학군단
    4. **동문**: 동문, 체육과학관, 문화스포츠관
    5. **정문**: 정문
  - 주변 지역 거점은 기본 10개(`조치원역`, `오송역`, `대전역`, `욱일아파트`, `홍익대학교 세종캠퍼스`, `조치원 공영버스터미널`, `세종고속시외버스터미널`, `세종특별자치시청`, `세종 공동캠퍼스`, `청주국제공항`)에 **`나성동 중심상업지구`**, **`정부세종청사`**, **`세종충남대학교병원`** 3곳을 추가해 총 13개(`Spots` 6~18)로 구성.
- **근거**:
  - 인접 건물(`과학기술1관` vs `농심국제관`, `정의관` vs `자유관`) 간 검색·모집 분산(Fragmentation)을 방지하고, 보행자 전용 구간 건물 대신 실제 택시 정차 가능 지점으로 안내하여 합승 성사율을 높이기 위함.

### D9. Streamlit UI 간결화 (드롭다운 괄호 제거, 상단 KPI 축소)
- **결정**:
  - 출발/도착 선택 드롭다운의 `[교내] 정의관 (→ 고대세종 과기2관·학술정보원 뒤)` 표기에서 괄호를 빼고 **`[교내] 정의관`**으로 단순화(선택 시 하단 안내 캡션으로 매칭 거점 표시).
  - 상단 KPI 카드에서 `정산 납부율`과 `전체 평균 평점`을 제거하고 **`모집 중 파티`**와 **`전체 파티 수`** 2개만 표시.
- **근거**:
  - 정산 및 평점 정보는 각 전용 탭에서 상세 확인 가능하므로 상단은 핵심 파티 현황만 남기고, 드롭다운 가독성을 높이기 위함.

### D10. `🙋 나의 파티` 탭 추가
- **결정**:
  - 전체 파티 목록과 별도로 현재 로그인한 사용자가 `JOINED` 상태인 파티만 모아 보는 **`🙋 나의 파티`** 탭(2번째 탭)을 추가.
  - 내 역할, 내 정산액·납부 상태, 빠른 작업(`내 정산 납부 완료 처리`, `파티 탈퇴`, 방장용 `운행 완료`/`파티 취소`), 동승자 명단, 과거 `LEFT` 탈퇴 이력 제공.
- **근거**:
  - 사용자가 전체 목록에서 본인이 속한 파티와 미납 여부를 매번 찾아야 하는 불편을 해소하기 위함.

### D11. 모집 목록 테이블 행 클릭 상세 조회 및 `모집중(RECRUITING)` 전용 필터링
- **결정**:
  - 탭 1(`📋 파티 목록 및 참여/탈퇴`)에서 별도 드롭다운(`selectbox`)을 제거하고, `st.dataframe(selection_mode="single-row")`로 표 행 클릭 시 하단에 상세 정보·참여/탈퇴·방장 관리 패널이 뜨도록 개선.
  - 탭 1 조회 대상을 `RECRUITING` 상태로 고정하고 상태 필터를 제거했으며, UI 버튼에서도 `RECRUITING`이 아니거나 만석이면 참여 불가하도록 차단(`FULL`/`COMPLETED`/`CANCELLED` 내 파티는 `🙋 나의 파티`에서 확인).
- **근거**:
  - 참여가 불가능한 마감/완료/취소 파티가 모집 목록을 어지럽히는 문제를 없애고, 클릭 한 번으로 상세 화면을 여는 직관적 UX 제공.

### D12. 별점·서술형 후기(`Review`) 폐기 → 정산 신뢰도 + 원클릭 매너 체크(`MannerCheck`) 전환
- **결정**:
  - 주관적 1~5점 별점과 자유 서술 후기(`Review`)를 제거하고, `Settlement` 납부 데이터 기반 **자동 정산 완료율** + `COMPLETED` 파티 전용 **원클릭 매너 체크(`MannerCheck`: `ON_TIME`, `FAST_PAY`, `KIND_MANNER`, `LATE_OR_NOSHOW`)** 및 DB 트리거(`trg_manner_check_before_insert`)로 전환.
- **근거**:
  - 짧은 택시 합승 뒤 매번 별점·후기를 쓰는 피로도와 좁은 캠퍼스 사회 내 감정적 평판 분쟁 부담을 줄이고, 실제 합승에서 중요한 약속 이행·정산 신뢰도에 집중하기 위함. 복합 FK 2개와 자기 자신 체크 금지 `CHECK` 무결성 구조는 그대로 유지됨.

### D13. 구성원 신뢰 카드 시각화, 정산 권한 분리, `COMPLETED` 전용 후정산 라이프사이클 확립
- **결정**:
  - 탭 1(`📋 파티 목록`) 상세 영역 제목을 `파티 상세 정보`로 간결화하고, 각 구성원의 **정산 완료율 프로그레스 바 + 매너 체크 배지**를 시각적 카드로 표시.
  - `🙋 나의 파티` 동승자 명단에서 탈퇴(`LEFT`) 사용자를 제외하고, 방장용 **실제 결제 요금 확정** 기능 추가.
  - `💰 1/N 정산 및 납부 관리` 탭은 현재 사용자가 속한 **`COMPLETED`(운행 완료) 파티만 후정산 가능**하도록 UI 및 `sp_settle_party`를 일치시키고(`02_seed.sql`의 미운행 파티 사전 정산 데이터도 제거), 납부 상태 전환은 **본인 또는 해당 파티 방장**만 가능하도록 제한.
- **근거**:
  - `모집중(RECRUITING) → 정원마감(FULL) → 운행완료(COMPLETED, 요금 확정) → 1/N 후정산 및 납부 → 매너 체크`라는 명확한 상태 흐름을 확립해, 운행 전 인원·요금 변동으로 인한 환불·정합성 모순을 원천 차단하기 위함.

---

## 3. 실습·환경 트러블슈팅 기록

| 발생 상황 / 오류 | 원인 | 해결 방법 |
| :--- | :--- | :--- |
| Workbench 멀티 탭 T1/T2 실행 시 자동 커밋됨 | 같은 연결 안에서 `Ctrl+T`로 연 탭은 동일한 `CONNECTION_ID()`를 공유해 새 `START TRANSACTION` 시 직전 트랜잭션이 암묵적 커밋됨 | 홈(🏠)에서 연결을 다시 열어 **최상위 연결 탭 자체를 2~3개 분리**하고 `SELECT CONNECTION_ID();`가 다름을 확인 |
| `ModuleNotFoundError: No module named 'pymysql'` & `uv` `externally-managed-environment` (PEP 668) | `uv` 관리 전역 Python에 직접 패키지 설치가 제한됨 | 프로젝트 루트에 `uv venv`로 `.venv` 생성 후 `uv pip install -r requirements.txt` 설치 및 `.venv\Scripts\python.exe`로 실행 |
| 가상환경 설치 후 CMD 프롬프트 앞부분 미변경 | `uv pip install`이 활성화 없이 `.venv`를 자동 인식해 설치함 | `call .venv\Scripts\activate.bat` 또는 `.venv\Scripts\python.exe` 직접 실행, VS Code 인터프리터 `.venv` 선택 |
| `MySQL 서버 연결 실패 (코드: 1045)` | `.env`의 `DB_PASSWORD` 미설정/오타 또는 미저장 | `.env` 저장(`Ctrl+S`) 및 실제 MySQL 비밀번호 확인 (`#` 포함 시 작은따옴표 감싸기) |
| `[실패] 누락된 필수 테이블이 있습니다: CampusBuilding` | 스키마 변경 후 Workbench에 열려 있던 구버전 `01_schema.sql` 탭으로 재실행하거나 미실행 | Workbench 기존 SQL 탭을 닫고 수정된 `01_schema.sql` → `02_seed.sql` → `03_logic.sql`을 다시 열어 순차 실행 |

---

## 4. 단계별 사용 프롬프트 기록 (시간순)

1. **1~2단계 초기 파일 및 스키마·샘플 구축**
   > *"현재 워크스페이스는 대학 캠퍼스 카풀/택시 매칭 및 정산 관리 시스템 (`campus-carpool-db`) 프로젝트입니다. `README.md`의 지침과 아래 요구사항에 따라 단계적으로 구현을 진행해 주세요. (1. `.env.example`, `requirements.txt`, `app/db.py`, `app/db_test.py` / 2. `sql/01_schema.sql`, `sql/02_seed.sql` / 3. `sql/03_logic.sql` / 4. `app/main.py` — 먼저 1단계와 2단계 생성 후 실행 명령어 안내)"*
   - 결과: `.env.example`, `requirements.txt`, `app/db.py`, `app/db_test.py`, `sql/01_schema.sql`, `sql/02_seed.sql` 생성.

2. **MySQL Workbench GUI 중심 실습 및 3단계 로직 구축**
   > *"실습 및 검증은 PowerShell CLI 명령어 위주가 아니라 MySQL Workbench GUI에서 직관적으로 진행할 수 있도록 안내해 주세요. (`01_schema.sql`, `02_seed.sql`, `03_logic.sql` Result Grid 확인, 멀티 탭 T1/T2 동시성·락 대기·데드락 실습 순서, EER Diagram / Forward Engineer / `.mwb` 관리 정리)"*
   - 결과: `sql/03_logic.sql` 생성 및 `01_schema.sql`/`02_seed.sql` Safe Updates·Result Grid 확인 쿼리 보완, Workbench 실습 가이드 작성.

3. **기존 수업 DB 공존 여부 확인**
   > *"local instance mysql80에 기존에 수업듣던 내용들 들어있는데"*
   - 결과: `USE campus_carpool;` 스키마 격리 안내 및 전용 계정(`carpool_user`) 분리 방법 제공.

4. **Workbench 트랜잭션 자동 커밋 현상 해결**
   > *"계속 자동으로 커밋하는 거 같은데?"*
   - 결과: 동일 연결 내 `Ctrl+T` 탭의 세션 공유 원인 규명 및 홈(🏠)에서 최상위 연결 탭 분리(`SELECT CONNECTION_ID()`) 방법 안내.

5. **Python 패키지 설치 및 DB 연결 테스트(1045) 해결 → 4단계 착수**
   > *"Traceback ... ModuleNotFoundError: No module named 'pymysql'"*  
   > *"error: externally-managed-environment ... uv"*  
   > *"설치는 됐는데 프롬프트 앞부분이 안바뀜"*  
   > *"mySQL 서버 연결 실패(코드: 1045)"*  
   > *"테스트 통과했음 다음 단계로 가자"*
   - 결과: `.venv` 구성·`.env` 점검으로 `app/db_test.py` 통과 후 4단계 Streamlit 앱(`app/main.py`) 초기 구현 완료.

6. **도메인 단순화 및 회원 등록 기능 추가**
   > *"카풀 기능 삭제, 사용자 등록 기능 추가 필요할듯"*
   - 결과: `transport_type` 및 카풀 UI·데이터 제거, `Users` 신규 등록 및 중복 키 예외 처리 구현.

7. **요금 산정 방식 논의 및 좌표 기반 자동 계산 전환**
   > *"지금 금액 선정 기준이 자신이 선정하는 방식이지"*  
   > *"좌표기반 예상 요금 자동 계싼 방식으로 변경"*
   - 결과: Haversine 거리 + 도로 보정 기반 예상 요금 자동 계산(`app/main.py` 실시간 미리보기 + `sql/03_logic.sql` 트리거/프로시저) 구현.

8. **고려대학교 세종캠퍼스 실전 거점·교내 구역 매핑·세종시 요금 체계 반영**
   > *"지금 좌표 어떤 기준으로 선정한거야"*  
   > *"고려대학교 세종(정문/동문/행정관/농심국제관/석원경상관/문화스포츠관/공공정책관/문화융합관/과학기술1관/과학기술2관/산학협력관/약학대학연구실험동/가속기ICT융합관/학생회관/학술정보원/자유관/정의관/미래관/진리관/학군단) / 주변 지역(조치원역/오송역/대전역/욱일아파트/홍익대학교 세종/조치원 버스터미널/세종고속시외버스터미널/세종특별자치시청/공동캠퍼스/청주국제공항) 거점 변경 검토하고 이 외에 추가할만한 거점 있는지 제안해봐"*  
   > *"교내 거점은 교내를 구역으로 나눠서 같은 구역은 자동으로 특정 거점에 매칭되게 하는 방식은 어떤지"*  
   > *"과기 2관,학술정보원 뒤(정의관/진리관/미래관/자유관/과학기술 2관/학술정보원) / 농심국제관 앞(과학기술1관/약학대학연구실험동/농심국제관/산학협력관/가속기ICT융합관) / 석원 경상관 앞(공공정책대학/행정관/석원경상관/문화융합관/학생회관/학군단) / 동문(체육과학관/문화스포츠관) / 정문 — 이렇게 나누는게 좋을 것 같은데 어떤지"*  
   > *"1. 나성동 중심상업지구, 정부세종청사, 충남대 병원 추가 / 2. 세종시 중형택시 기준"*
   - 결과: `CampusBuilding` 테이블 추가, 교내 5구역(21개 건물) + 주변 13거점(총 18 `Spots`) 실제 좌표 적재, 세종시 중형택시 요금 공식(4,000원/1.5km/97m/심야 30%/시계외 20%) 적용, `app/db_test.py` 7개 테이블 점검 반영.

9. **DB 재초기화 확인 및 UI/UX 고도화**
   > *"[실패] 누락된 필수 테이블이 있습니다: CampusBuilding"*  
   > *"출발건물/거점, 도착건물/거점 드롭다운 메뉴에서 괄호 빼는게 낫지 않나"*  
   > *"등록된 회원 목록은 개인정보 포함하니까 웹에서 안보이는게 좋을 것 같고, 왼쪽의 현재 로그인 사용자에서 신규 사용자 등록을 할 수 있는게 깔끔할듯"*  
   > *"화면 상단의 카드 정산 납부율, 전체 평균 평점은 각 탭에서 볼 수 있으니까 모집중 파티랑/ 전체 파티 수만 볼 수 있으면 좋을 것같아"*  
   > *"나의 파티 탭을 추가해서 현재 내가 속한 파티 정보를 볼 수 있으면 좋을 듯"*
   - 결과: 드롭다운 괄호 제거, 개인정보 보호를 위한 회원 목록 표 삭제 및 사이드바 신규 등록 통합, 상단 KPI 2종 축소, `🙋 나의 파티` 탭 추가.

10. **프로젝트 의사결정 및 프롬프트 문서화**
    > *"현재까지 프로젝트 진행하면서 결정사항들과 그에대한 근거, 그리고 사용한 프롬프트 정리한 파일 만들어줘"*
    - 결과: 본 문서([docs/PROJECT_DECISIONS_AND_PROMPTS.md](file:///c:/DatabaseProj/docs/PROJECT_DECISIONS_AND_PROMPTS.md)) 작성.

11. **목록 행 클릭 상세, 모집중 전용 조회, 정산 신뢰도·매너 체크 전환**
    > *"파티목록및참여/탈퇴 탭에서 파티 목록 조회 및 필터링으로 나온 파티를 누르면 하단의 상세 정보가 뜨도록 수정"*  
    > *"정원마감/운행완료/취소됨 상태의 파티에는 참여가 불가능한게 나을 것 같고 굳이 목록 조회에 나오지 않아도 될 것 같아"*  
    > *"동승자 후기 및 평점 시스템이 꼭 필요할까? 검토해봐"* → *"안 A가 좋음"*
    - 결과: 표 단일 행 선택 상세 연동, 모집중(`RECRUITING`) 전용 목록·참여 제한, `Review` 폐기 및 `MannerCheck` + 정산 완료율 신뢰 지표 전환.

12. **신뢰 지표 카드 시각화, 정산 권한 분리, `COMPLETED` 전용 후정산 정리**
    > *"파티목록및참여/탈퇴 탭에서 상세 정보 뜰 때 '파티 상세 정보 및 참여 / 탈퇴'에서 '파티 상세 정보'로 간결하게 문구 수정하고 각 구성원의 신뢰지표및 매너체크도 시각적으로 볼 수 있었으면 좋겠음"*  
    > *"나의 파티 탭에서 동승자 명단에 탈퇴한 사용자는 안뜨도록 수정 / 1/N정산 및 납부 관리 탭에서 현재 사용자가 속한 파티만 볼 수 있도록 수정"*  
    > *"1/N 정산 및 납부 관리 탭에서 현재 사용자 본인의 납부 현황만 바꿀 수 있도록 수정"* → *"방장은 다른 참여자의 납부 현황 바꿀 수 있도록 해줘"*  
    > *"운행 완료 상태인 파티만 정산 가능하게 하는게 나으려나?"* → *"운행 완료 전용 후정산 방식으로 정리해줘"*
    - 결과: 구성원 신뢰 카드(`st.progress` + 매너 배지), 나의 파티 탈퇴자 제외 및 방장 요금 확정 추가, 정산 권한(본인+방장), `COMPLETED` 전용 후정산 UI/`sp_settle_party`/`02_seed.sql` 일괄 통일.
