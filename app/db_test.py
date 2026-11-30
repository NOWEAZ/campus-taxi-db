"""로컬 MySQL 서버 접속, 데이터베이스 및 테이블/제약조건 상태를 점검하는 스모크 테스트 스크립트.

실행 방법 (프로젝트 루트에서):
    python app/db_test.py
    또는
    python -m app.db_test
"""

from __future__ import annotations

from pathlib import Path
import sys

import pymysql

# `python app/db_test.py` 직접 실행 시에도 `app.db` 임포트가 가능하도록 루트 경로 추가
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db import ENV_PATH, get_connection, get_db_config

# 시스템 필수 테이블 목록 (스키마 정의 기준)
REQUIRED_TABLES = (
    "Users",
    "Spots",
    "CampusBuilding",
    "Party",
    "PartyMember",
    "Settlement",
    "MannerCheck",
)


def print_operational_error_guide(exc: pymysql.err.OperationalError) -> None:
    """MySQL OperationalError 코드별 한국어 해결 가이드를 출력합니다."""
    err_code = exc.args[0] if exc.args else None
    err_msg = exc.args[1] if len(exc.args) > 1 else str(exc)

    print(f"[오류] MySQL 서버 연결 실패 (코드: {err_code})")
    print(f"       상세 메시지: {err_msg}")

    if err_code == 2003:
        print("\n[해결 안내] MySQL 서버가 실행 중이지 않거나 호스트/포트에 접근할 수 없습니다.")
        print("  1. Windows 서비스(services.msc) 또는 관리자 PowerShell에서 MySQL 서비스를 시작하세요.")
        print("     예: Start-Service MySQL80")
        print("  2. `.env`의 DB_HOST(기본 127.0.0.1)와 DB_PORT(기본 3306)가 실제 설정과 일치하는지 확인하세요.")
    elif err_code == 1045:
        print("\n[해결 안내] MySQL 사용자 계정 또는 비밀번호 인증에 실패했습니다.")
        print("  1. `.env` 파일의 DB_USER와 DB_PASSWORD 값을 확인하세요.")
        print("  2. `.env`에 예시 비밀번호(`your_mysql_password_here`)가 그대로 남아 있지 않은지 확인하세요.")
    elif err_code == 1049:
        print("\n[해결 안내] 지정한 데이터베이스가 아직 생성되지 않았습니다.")
        print("  `sql/01_schema.sql`을 먼저 실행해 데이터베이스와 테이블을 생성하세요.")
    else:
        print("\n[해결 안내] MySQL 서버 상태와 `.env` 접속 설정을 다시 확인해 주세요.")


def main() -> int:
    """연결 테스트 → DB 존재 확인 → 테이블·레코드·제약조건 점검을 순차 실행합니다."""
    print("=" * 68)
    print("캠퍼스 카풀/택시 DB (campus_carpool) 연결 및 스키마 상태 점검")
    print("=" * 68)

    # 1. .env 파일 및 설정 확인 (비밀번호는 절대 출력하지 않음)
    if ENV_PATH.exists():
        print(f"[확인] 환경설정 파일 감지됨: {ENV_PATH}")
    else:
        print(f"[주의] `.env` 파일이 없습니다: {ENV_PATH}")
        print("       `.env.example`을 `.env`로 복사한 뒤 DB_PASSWORD를 설정하는 것을 권장합니다.")
        print("       현재는 기본값 또는 OS 환경변수로 접속을 시도합니다.")

    try:
        config = get_db_config(include_database=True)
    except ValueError as exc:
        print(f"[오류] 환경설정 오류: {exc}")
        return 1

    db_name = str(config["database"])
    print(
        f"[대상] {config['user']}@{config['host']}:{config['port']} "
        f"/ DB='{db_name}' (charset={config['charset']})"
    )

    # 2. MySQL 서버 자체 접속 점검 (DB 선택 전)
    print("\n[1/3] MySQL 서버 연결 확인 중...")
    try:
        with get_connection(include_database=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT VERSION() AS version, USER() AS connected_user, NOW() AS server_time"
                )
                server_info = cur.fetchone()
    except pymysql.err.OperationalError as exc:
        print_operational_error_guide(exc)
        return 1
    except Exception as exc:
        print(f"[오류] 예상치 못한 연결 오류가 발생했습니다: {exc}")
        return 1

    print(
        f"[성공] MySQL 서버 연결 완료! "
        f"(버전: {server_info['version']}, 접속 계정: {server_info['connected_user']}, "
        f"서버 시각: {server_info['server_time']})"
    )

    # 3. 대상 데이터베이스 존재 여부 점검
    print(f"\n[2/3] '{db_name}' 데이터베이스 존재 여부 확인 중...")
    try:
        with get_connection(include_database=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SHOW DATABASES LIKE %s", (db_name,))
                db_exists = cur.fetchone() is not None
    except pymysql.MySQLError as exc:
        print(f"[오류] 데이터베이스 목록 조회 실패: {exc}")
        return 1

    if not db_exists:
        print(f"[실패] '{db_name}' 데이터베이스가 존재하지 않습니다.")
        print("       먼저 `sql/01_schema.sql` 및 `sql/02_seed.sql`을 실행해 주세요.")
        return 1

    print(f"[성공] '{db_name}' 데이터베이스가 존재합니다.")

    # 4. 필수 테이블(6종) 존재 여부, 레코드 건수, 제약조건 점검
    print(f"\n[3/3] '{db_name}' 테이블 및 제약조건 상태 점검 중...")
    missing_tables: list[str] = []

    try:
        with get_connection(include_database=True) as conn:
            with conn.cursor() as cur:
                # Windows MySQL(lower_case_table_names=1)을 고려해 소문자 기준으로 매핑
                cur.execute(
                    """
                    SELECT TABLE_NAME AS table_name
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = %s
                    """,
                    (db_name,),
                )
                existing_map: dict[str, str] = {
                    row["table_name"].lower(): row["table_name"]
                    for row in cur.fetchall()
                }

                print("\n  [테이블별 레코드 건수]")
                for table_name in REQUIRED_TABLES:
                    actual_name = existing_map.get(table_name.lower())
                    if actual_name is None:
                        missing_tables.append(table_name)
                        print(f"    - {table_name:<12}: [누락됨]")
                        continue

                    # REQUIRED_TABLES 화이트리스트와 information_schema 실제 테이블명만 사용
                    safe_ident = actual_name.replace("`", "``")
                    cur.execute(f"SELECT COUNT(*) AS cnt FROM `{safe_ident}`")
                    row_count = cur.fetchone()["cnt"]
                    print(f"    - {table_name:<12}: 존재함 (현재 {row_count}건)")

                # 제약조건 요약 출력
                cur.execute(
                    """
                    SELECT CONSTRAINT_TYPE AS constraint_type, COUNT(*) AS cnt
                    FROM information_schema.TABLE_CONSTRAINTS
                    WHERE TABLE_SCHEMA = %s
                    GROUP BY CONSTRAINT_TYPE
                    ORDER BY CONSTRAINT_TYPE
                    """,
                    (db_name,),
                )
                constraints = cur.fetchall()
                if constraints:
                    print("\n  [스키마 제약조건 요약]")
                    for item in constraints:
                        print(f"    - {item['constraint_type']:<15}: {item['cnt']}개")
    except pymysql.MySQLError as exc:
        print(f"[오류] 테이블 점검 중 SQL 오류가 발생했습니다: {exc}")
        return 1

    print("\n" + "=" * 68)
    if missing_tables:
        print(f"[실패] 누락된 필수 테이블이 있습니다: {', '.join(missing_tables)}")
        print("       `sql/01_schema.sql`을 실행하여 스키마를 초기화해 주세요.")
        return 1

    print("[완료] 모든 MySQL 연결 및 테이블 점검을 정상적으로 통과했습니다!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
