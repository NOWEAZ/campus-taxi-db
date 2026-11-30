"""MySQL 데이터베이스 연결 및 트랜잭션 관리 헬퍼 모듈.

프로젝트 루트의 `.env` 파일에서 접속 설정을 읽어 PyMySQL 커넥션을 생성하고,
`with get_connection() as conn:` 형태의 트랜잭션 컨텍스트 매니저를 제공합니다.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Any, Iterator

from dotenv import load_dotenv
import pymysql
from pymysql.cursors import DictCursor

# 프로젝트 루트(.env 파일 위치) 자동 탐색 및 환경변수 로드
ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


def get_db_config(include_database: bool = True) -> dict[str, Any]:
    """`.env` 및 환경변수에서 MySQL 접속 설정 딕셔너리를 생성합니다.

    Args:
        include_database: `True`이면 `database` 항목을 포함합니다.
            데이터베이스 생성 전 서버 연결 테스트 시 `False`로 지정합니다.

    Returns:
        `pymysql.connect()`에 전달할 설정 딕셔너리.

    Raises:
        ValueError: `DB_PORT` 값이 올바른 정수가 아니거나 유효 범위를 벗어난 경우.
    """
    raw_port = os.getenv("DB_PORT", "3306").strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError(
            f"환경변수 DB_PORT 값이 올바른 정수가 아닙니다: {raw_port!r}"
        ) from exc

    if not (1 <= port <= 65535):
        raise ValueError(
            f"환경변수 DB_PORT는 1~65535 범위여야 합니다: {port}"
        )

    config: dict[str, Any] = {
        "host": os.getenv("DB_HOST", "127.0.0.1").strip(),
        "port": port,
        "user": os.getenv("DB_USER", "root").strip(),
        "password": os.getenv("DB_PASSWORD", ""),
        "charset": os.getenv("DB_CHARSET", "utf8mb4").strip() or "utf8mb4",
        "cursorclass": DictCursor,
        "connect_timeout": 5,
    }

    if include_database:
        config["database"] = os.getenv("DB_NAME", "campus_carpool").strip() or "campus_carpool"

    return config


def create_connection(
    include_database: bool = True,
    autocommit: bool = False,
) -> pymysql.connections.Connection:
    """MySQL 연결 객체를 생성해 반환합니다.

    Args:
        include_database: 특정 데이터베이스(`DB_NAME`) 선택 여부.
        autocommit: 자동 커밋 활성화 여부. 기본값은 `False`(명시적 트랜잭션 제어).

    Returns:
        열려 있는 `pymysql.connections.Connection` 인스턴스.
    """
    config = get_db_config(include_database=include_database)
    config["autocommit"] = autocommit
    return pymysql.connect(**config)


@contextmanager
def get_connection(
    include_database: bool = True,
    autocommit: bool = False,
) -> Iterator[pymysql.connections.Connection]:
    """트랜잭션을 자동 관리하는 MySQL 커넥션 컨텍스트 매니저.

    블록 내부가 정상 완료되면 `COMMIT`을 수행하고, 예외가 발생하면 `ROLLBACK` 후
    예외를 그대로 다시 발생시킵니다. 블록 종료 시 커넥션은 항상 닫힙니다.

    사용 예:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")

    Args:
        include_database: 특정 데이터베이스(`DB_NAME`) 선택 여부.
        autocommit: 자동 커밋 활성화 여부. `False`일 때만 `COMMIT`/`ROLLBACK` 수행.

    Yields:
        `pymysql.connections.Connection` 객체.
    """
    conn = create_connection(include_database=include_database, autocommit=autocommit)
    try:
        yield conn
        if not autocommit and conn.open:
            conn.commit()
    except Exception:
        if not autocommit and conn.open:
            conn.rollback()
        raise
    finally:
        if conn.open:
            conn.close()


def fetch_all(sql: str, params: Any = None) -> list[dict[str, Any]]:
    """단일 SELECT 쿼리를 실행하고 모든 결과 행을 딕셔너리 리스트로 반환합니다."""
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            return list(rows)


def fetch_one(sql: str, params: Any = None) -> dict[str, Any] | None:
    """단일 SELECT 쿼리를 실행하고 첫 번째 결과 행(없으면 None)을 반환합니다."""
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()
