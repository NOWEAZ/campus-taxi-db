"""대학 캠퍼스 택시 동승 매칭 및 1/N 정산 관리 시스템 Streamlit 웹 애플리케이션."""

from __future__ import annotations

from datetime import datetime, time
import math
from pathlib import Path
import sys
from typing import Any, Callable

import pandas as pd
import pymysql
import streamlit as st

# `streamlit run app/main.py` 실행 시 프로젝트 루트 기준 `app.db` 임포트 보장
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db import fetch_all, fetch_one, get_connection

STATUS_LABELS: dict[str, str] = {
    "RECRUITING": "모집중",
    "FULL": "정원마감",
    "COMPLETED": "운행완료",
    "CANCELLED": "취소됨",
}

ROLE_LABELS: dict[str, str] = {
    "LEADER": "방장",
    "MEMBER": "참여자",
}

MEMBER_STATUS_LABELS: dict[str, str] = {
    "JOINED": "참여중",
    "LEFT": "탈퇴",
}

PAYMENT_LABELS: dict[str, str] = {
    "UNPAID": "미납",
    "PAID": "납부완료",
}

MANNER_TAG_LABELS: dict[str, str] = {
    "ON_TIME": "⏰ 정시 도착",
    "FAST_PAY": "💸 빠른 정산",
    "KIND_MANNER": "😊 친절한 동승",
    "LATE_OR_NOSHOW": "⚠️ 지각/노쇼",
}

# 좌표 기반 세종특별자치시 중형택시 예상 요금 산출 상수
EARTH_RADIUS_KM = 6371.0
ROAD_DETOUR_FACTOR = 1.3
TAXI_BASE_FARE = 4000
TAXI_BASE_DISTANCE_KM = 1.5
TAXI_UNIT_METERS = 97.0
TAXI_UNIT_FARE = 100
NIGHT_SURCHARGE_PCT = 30
OUT_OF_CITY_SURCHARGE_PCT = 20


def calculate_taxi_fare(
    origin_spot: dict[str, Any],
    dest_spot: dict[str, Any],
    departure_dt: datetime,
) -> dict[str, Any]:
    """출발·도착 거점 좌표, 시계외 여부, 출발 시각으로 세종시 중형택시 예상 요금을 산출합니다."""
    lat1 = origin_spot.get("latitude")
    lon1 = origin_spot.get("longitude")
    lat2 = dest_spot.get("latitude")
    lon2 = dest_spot.get("longitude")
    if lat1 is None or lon1 is None or lat2 is None or lon2 is None:
        raise ValueError("출발 또는 도착 거점에 위도/경도 좌표가 없어 예상 요금을 자동 계산할 수 없습니다.")

    lat1_f, lon1_f = float(lat1), float(lon1)
    lat2_f, lon2_f = float(lat2), float(lon2)
    phi1, phi2 = math.radians(lat1_f), math.radians(lat2_f)
    dphi = math.radians(lat2_f - lat1_f)
    dlambda = math.radians(lon2_f - lon1_f)

    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    straight_km = 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, a)))
    road_km = straight_km * ROAD_DETOUR_FACTOR

    extra_meters = max(0.0, (road_km - TAXI_BASE_DISTANCE_KM) * 1000.0)
    base_and_distance_fare = TAXI_BASE_FARE + math.ceil(extra_meters / TAXI_UNIT_METERS) * TAXI_UNIT_FARE

    is_night = departure_dt.hour >= 22 or departure_dt.hour < 4
    is_out_of_city = bool(origin_spot.get("is_out_of_city")) or bool(dest_spot.get("is_out_of_city"))

    multiplier_pct = 100
    if is_night:
        multiplier_pct += NIGHT_SURCHARGE_PCT
    if is_out_of_city:
        multiplier_pct += OUT_OF_CITY_SURCHARGE_PCT

    # MySQL FLOOR((v_base_fare * v_multiplier_pct + 5000) / 10000) * 100과 동일한 100원 단위 반올림
    estimated_fare = ((base_and_distance_fare * multiplier_pct + 5000) // 10000) * 100

    return {
        "straight_km": round(straight_km, 2),
        "road_km": round(road_km, 2),
        "is_night": is_night,
        "is_out_of_city": is_out_of_city,
        "surcharge_pct": multiplier_pct - 100,
        "base_and_distance_fare": base_and_distance_fare,
        "estimated_fare": estimated_fare,
    }


def format_mysql_error(exc: Exception) -> str:
    """MySQL/애플리케이션 예외를 사용자 친화적인 한국어 메시지로 변환합니다."""
    if isinstance(exc, pymysql.MySQLError):
        err_code = exc.args[0] if exc.args else None
        err_msg = exc.args[1] if len(exc.args) > 1 else str(exc)

        if err_code == 1644:
            return str(err_msg)
        if err_code == 1305:
            return (
                "DB 스토어드 프로시저가 아직 설치되지 않았습니다. "
                "MySQL Workbench에서 `sql/03_logic.sql`을 먼저 실행해 주세요."
            )
        if err_code == 1062:
            err_lower = str(err_msg).lower()
            if "uq_users_student_no" in err_lower:
                return "이미 등록된 학번입니다. 다른 학번을 입력해 주세요."
            if "uq_users_email" in err_lower:
                return "이미 등록된 이메일 주소입니다. 다른 이메일을 입력해 주세요."
            if "uq_users_phone" in err_lower:
                return "이미 등록된 연락처입니다. 다른 연락처를 입력해 주세요."
            if "uq_manner_check_once" in err_lower:
                return "해당 파티에서 이미 같은 동승자에게 동일한 매너 항목을 체크했습니다."
            if "uq_party_member" in err_lower:
                return "이미 해당 파티에 등록된 참여자입니다."
            return "이미 동일한 항목(중복 학번/이메일/연락처/참여 또는 매너 체크)이 등록되어 있습니다."
        if err_code == 3819:
            return f"입력값이 데이터베이스 제약조건(CHECK)을 만족하지 않습니다. ({err_msg})"
        if err_code == 1452:
            return "참조 대상(회원, 거점 또는 파티 멤버)이 존재하지 않습니다."
        if err_code == 2003:
            return "MySQL 서버에 연결할 수 없습니다. 로컬 MySQL 서비스 실행 상태를 확인해 주세요."
        if err_code == 1045:
            return "MySQL 로그인 인증에 실패했습니다. `.env` 파일의 DB_USER/DB_PASSWORD를 확인해 주세요."
        if err_code == 1049:
            return "대상 데이터베이스(`campus_carpool`)가 없습니다. `sql/01_schema.sql`을 먼저 실행해 주세요."
        return f"데이터베이스 오류가 발생했습니다 (코드 {err_code}): {err_msg}"

    return f"처리 중 오류가 발생했습니다: {exc}"


def set_flash(kind: str, message: str) -> None:
    """다음 rerun 시 화면 상단에 표시할 알림 메시지를 저장합니다."""
    st.session_state["flash_notice"] = (kind, message)


def render_flash() -> None:
    """고정 슬롯에 저장된 알림 메시지를 출력하고 비워 하위 탭 인덱스가 밀리지 않게 합니다."""
    flash_slot = st.empty()
    notice = st.session_state.pop("flash_notice", None)
    if not notice:
        return
    kind, message = notice
    with flash_slot.container():
        if kind == "success":
            st.success(message)
        elif kind == "warning":
            st.warning(message)
        else:
            st.error(message)


def run_db_action(action: Callable[[], str]) -> None:
    """DB 쓰기 작업을 실행하고 성공/실패 알림을 설정한 뒤 화면을 갱신합니다."""
    try:
        success_msg = action()
    except Exception as exc:
        set_flash("error", format_mysql_error(exc))
    else:
        set_flash("success", success_msg)
    st.rerun()


def call_procedure(proc_name: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
    """트랜잭션을 지원하는 스토어드 프로시저를 호출하고 첫 결과셋을 반환합니다."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.callproc(proc_name, args)
            rows = list(cur.fetchall())
            # 프로시저 내부 추가 결과셋이 남아 커넥션 상태가 꼬이지 않도록 비움
            while cur.nextset():
                pass
            return rows


# ----------------------------------------------------------------------------
# 데이터 조회 함수
# ----------------------------------------------------------------------------


def load_users() -> list[dict[str, Any]]:
    """전체 회원 목록과 자동 정산 신뢰도·매너 체크 집계를 조회합니다."""
    return fetch_all(
        """
        SELECT u.user_id,
               u.student_no,
               u.name,
               u.email,
               u.phone,
               u.department,
               u.bank_name,
               u.account_number,
               COALESCE(st_agg.total_settlements, 0) AS total_settlements,
               COALESCE(st_agg.paid_settlements, 0)  AS paid_settlements,
               COALESCE(mc_agg.on_time_cnt, 0)       AS on_time_cnt,
               COALESCE(mc_agg.fast_pay_cnt, 0)      AS fast_pay_cnt,
               COALESCE(mc_agg.kind_cnt, 0)          AS kind_cnt,
               COALESCE(mc_agg.warn_cnt, 0)          AS warn_cnt
          FROM Users u
          LEFT JOIN (
              SELECT user_id,
                     COUNT(*) AS total_settlements,
                     SUM(CASE WHEN payment_status = 'PAID' THEN 1 ELSE 0 END) AS paid_settlements
                FROM Settlement
               GROUP BY user_id
          ) st_agg ON st_agg.user_id = u.user_id
          LEFT JOIN (
              SELECT target_id,
                     SUM(CASE WHEN manner_tag = 'ON_TIME' THEN 1 ELSE 0 END)        AS on_time_cnt,
                     SUM(CASE WHEN manner_tag = 'FAST_PAY' THEN 1 ELSE 0 END)       AS fast_pay_cnt,
                     SUM(CASE WHEN manner_tag = 'KIND_MANNER' THEN 1 ELSE 0 END)    AS kind_cnt,
                     SUM(CASE WHEN manner_tag = 'LATE_OR_NOSHOW' THEN 1 ELSE 0 END) AS warn_cnt
                FROM MannerCheck
               GROUP BY target_id
          ) mc_agg ON mc_agg.target_id = u.user_id
         ORDER BY u.user_id ASC
        """
    )


def load_spots() -> list[dict[str, Any]]:
    """활성화된 출발/도착 거점 목록(좌표·시계외 여부 포함)을 조회합니다."""
    return fetch_all(
        """
        SELECT spot_id, spot_name, category, address, latitude, longitude, is_out_of_city
          FROM Spots
         WHERE is_active = 1
         ORDER BY spot_id ASC
        """
    )


def load_campus_buildings() -> list[dict[str, Any]]:
    """교내 건물별 구역 대표 거점 자동 매핑 목록을 조회합니다."""
    return fetch_all(
        """
        SELECT cb.building_id,
               cb.building_name,
               cb.zone_name,
               cb.pickup_spot_id,
               s.spot_name AS pickup_spot_name
          FROM CampusBuilding cb
          JOIN Spots s ON s.spot_id = cb.pickup_spot_id
         WHERE s.is_active = 1
         ORDER BY s.spot_id ASC, cb.building_id ASC
        """
    )


def build_location_options(
    spots: list[dict[str, Any]],
    buildings: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """교내 건물(자동 구역 매칭)과 주변 지역 거점을 통합한 선택지 사전을 생성합니다."""
    options: dict[str, dict[str, Any]] = {}
    campus_spot_ids = {int(b["pickup_spot_id"]) for b in buildings}

    for b in buildings:
        key = f"B:{b['building_id']}"
        options[key] = {
            "key": key,
            "spot_id": int(b["pickup_spot_id"]),
            "pickup_spot_name": b["pickup_spot_name"],
            "is_building": True,
            "building_name": b["building_name"],
            "zone_name": b["zone_name"],
            "label": f"[교내] {b['building_name']}",
        }

    for s in spots:
        sid = int(s["spot_id"])
        if sid in campus_spot_ids:
            continue
        prefix = "[타지역·시계외]" if s.get("is_out_of_city") else "[주변]"
        key = f"S:{sid}"
        options[key] = {
            "key": key,
            "spot_id": sid,
            "pickup_spot_name": s["spot_name"],
            "is_building": False,
            "building_name": None,
            "zone_name": None,
            "label": f"{prefix} {s['spot_name']}",
        }

    return options


def load_kpi_summary() -> dict[str, Any]:
    """상단 대시보드 KPI 지표를 조회합니다."""
    row = fetch_one(
        """
        SELECT (SELECT COUNT(*) FROM Party) AS total_parties,
               (SELECT COUNT(*) FROM Party WHERE party_status = 'RECRUITING') AS recruiting_parties
        """
    )
    return row or {}


def load_parties(
    origin_spot_id: int | None = None,
    dest_spot_id: int | None = None,
    party_status: str | None = None,
) -> list[dict[str, Any]]:
    """필터 조건에 맞는 파티 목록과 현재 JOINED 인원 수를 조회합니다."""
    conditions: list[str] = []
    params: list[Any] = []

    if origin_spot_id is not None:
        conditions.append("p.origin_spot_id = %s")
        params.append(origin_spot_id)
    if dest_spot_id is not None:
        conditions.append("p.dest_spot_id = %s")
        params.append(dest_spot_id)
    if party_status:
        conditions.append("p.party_status = %s")
        params.append(party_status)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    sql = f"""
        SELECT p.party_id,
               p.leader_id,
               u.name AS leader_name,
               u.bank_name AS leader_bank_name,
               u.account_number AS leader_account_number,
               p.origin_spot_id,
               so.spot_name AS origin_spot_name,
               p.dest_spot_id,
               sd.spot_name AS dest_spot_name,
               p.title,
               p.departure_time,
               p.max_members,
               p.estimated_fare,
               p.party_status,
               p.memo,
               COUNT(CASE WHEN pm.member_status = 'JOINED' THEN 1 END) AS current_members
          FROM Party p
          JOIN Users u  ON u.user_id = p.leader_id
          JOIN Spots so ON so.spot_id = p.origin_spot_id
          JOIN Spots sd ON sd.spot_id = p.dest_spot_id
          LEFT JOIN PartyMember pm ON pm.party_id = p.party_id
         {where_clause}
         GROUP BY p.party_id, p.leader_id, u.name, u.bank_name, u.account_number,
                  p.origin_spot_id, so.spot_name, p.dest_spot_id, sd.spot_name,
                  p.title, p.departure_time,
                  p.max_members, p.estimated_fare, p.party_status, p.memo
         ORDER BY FIELD(p.party_status, 'RECRUITING', 'FULL', 'COMPLETED', 'CANCELLED'),
                  p.departure_time ASC,
                  p.party_id DESC
    """
    return fetch_all(sql, tuple(params) if params else None)


def load_party_members(party_id: int) -> list[dict[str, Any]]:
    """특정 파티의 참여자(정산 신뢰도·매너 체크 집계 포함) 목록을 조회합니다."""
    return fetch_all(
        """
        SELECT pm.party_member_id,
               pm.user_id,
               u.name,
               u.student_no,
               u.department,
               u.phone,
               pm.role,
               pm.member_status,
               pm.joined_at,
               pm.left_at,
               COALESCE(st_agg.total_settlements, 0) AS total_settlements,
               COALESCE(st_agg.paid_settlements, 0)  AS paid_settlements,
               COALESCE(mc_agg.on_time_cnt, 0)       AS on_time_cnt,
               COALESCE(mc_agg.fast_pay_cnt, 0)      AS fast_pay_cnt,
               COALESCE(mc_agg.kind_cnt, 0)          AS kind_cnt,
               COALESCE(mc_agg.warn_cnt, 0)          AS warn_cnt
          FROM PartyMember pm
          JOIN Users u ON u.user_id = pm.user_id
          LEFT JOIN (
              SELECT user_id,
                     COUNT(*) AS total_settlements,
                     SUM(CASE WHEN payment_status = 'PAID' THEN 1 ELSE 0 END) AS paid_settlements
                FROM Settlement
               GROUP BY user_id
          ) st_agg ON st_agg.user_id = pm.user_id
          LEFT JOIN (
              SELECT target_id,
                     SUM(CASE WHEN manner_tag = 'ON_TIME' THEN 1 ELSE 0 END)        AS on_time_cnt,
                     SUM(CASE WHEN manner_tag = 'FAST_PAY' THEN 1 ELSE 0 END)       AS fast_pay_cnt,
                     SUM(CASE WHEN manner_tag = 'KIND_MANNER' THEN 1 ELSE 0 END)    AS kind_cnt,
                     SUM(CASE WHEN manner_tag = 'LATE_OR_NOSHOW' THEN 1 ELSE 0 END) AS warn_cnt
                FROM MannerCheck
               GROUP BY target_id
          ) mc_agg ON mc_agg.target_id = pm.user_id
         WHERE pm.party_id = %s
         ORDER BY (pm.member_status = 'JOINED') DESC,
                  (pm.role = 'LEADER') DESC,
                  pm.party_member_id ASC
        """,
        (party_id,),
    )


def load_settlements(party_id: int) -> list[dict[str, Any]]:
    """특정 파티의 1/N 정산 및 납부 내역을 조회합니다."""
    return fetch_all(
        """
        SELECT s.settlement_id,
               s.party_id,
               s.user_id,
               u.name,
               u.student_no,
               pm.role,
               pm.member_status,
               s.amount_due,
               s.payment_status,
               s.paid_at,
               s.note
          FROM Settlement s
          JOIN Users u ON u.user_id = s.user_id
          JOIN PartyMember pm
            ON pm.party_id = s.party_id
           AND pm.user_id = s.user_id
         WHERE s.party_id = %s
         ORDER BY (pm.role = 'LEADER') DESC, pm.party_member_id ASC
        """,
        (party_id,),
    )


def load_my_parties(user_id: int) -> list[dict[str, Any]]:
    """현재 사용자가 JOINED 상태로 속한 파티 상세 정보 및 내 정산 상태를 조회합니다."""
    return fetch_all(
        """
        SELECT p.party_id,
               p.leader_id,
               leader.name AS leader_name,
               leader.bank_name AS leader_bank_name,
               leader.account_number AS leader_account_number,
               so.spot_name AS origin_spot_name,
               sd.spot_name AS dest_spot_name,
               p.title,
               p.departure_time,
               p.max_members,
               p.estimated_fare,
               p.party_status,
               p.memo,
               pm_me.role AS my_role,
               pm_me.joined_at AS my_joined_at,
               (
                   SELECT COUNT(*)
                     FROM PartyMember pm_cnt
                    WHERE pm_cnt.party_id = p.party_id
                      AND pm_cnt.member_status = 'JOINED'
               ) AS current_members,
               s.settlement_id AS my_settlement_id,
               s.amount_due AS my_amount_due,
               s.payment_status AS my_payment_status,
               s.paid_at AS my_paid_at,
               s.note AS my_settlement_note
          FROM PartyMember pm_me
          JOIN Party p      ON p.party_id = pm_me.party_id
          JOIN Users leader ON leader.user_id = p.leader_id
          JOIN Spots so     ON so.spot_id = p.origin_spot_id
          JOIN Spots sd     ON sd.spot_id = p.dest_spot_id
          LEFT JOIN Settlement s
            ON s.party_id = p.party_id
           AND s.user_id = pm_me.user_id
         WHERE pm_me.user_id = %s
           AND pm_me.member_status = 'JOINED'
         ORDER BY FIELD(p.party_status, 'RECRUITING', 'FULL', 'COMPLETED', 'CANCELLED'),
                  p.departure_time ASC,
                  p.party_id DESC
        """,
        (user_id,),
    )


def load_my_left_parties(user_id: int) -> list[dict[str, Any]]:
    """현재 사용자가 과거에 탈퇴한(LEFT) 파티 이력을 조회합니다."""
    return fetch_all(
        """
        SELECT p.party_id,
               p.title,
               so.spot_name AS origin_spot_name,
               sd.spot_name AS dest_spot_name,
               p.departure_time,
               p.party_status,
               pm.left_at
          FROM PartyMember pm
          JOIN Party p  ON p.party_id = pm.party_id
          JOIN Spots so ON so.spot_id = p.origin_spot_id
          JOIN Spots sd ON sd.spot_id = p.dest_spot_id
         WHERE pm.user_id = %s
           AND pm.member_status = 'LEFT'
         ORDER BY pm.left_at DESC, p.party_id DESC
        """,
        (user_id,),
    )


def update_party_status(party_id: int, target_status: str) -> str:
    """파티 상태를 FOR UPDATE 잠금 검증 후 COMPLETED 또는 CANCELLED로 변경합니다."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT party_status FROM Party WHERE party_id = %s FOR UPDATE",
                (party_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError("존재하지 않는 파티입니다.")
            if row["party_status"] in ("COMPLETED", "CANCELLED"):
                raise ValueError("이미 종료되었거나 취소된 파티입니다.")
            cur.execute(
                "UPDATE Party SET party_status = %s WHERE party_id = %s",
                (target_status, party_id),
            )
    if target_status == "COMPLETED":
        return f"파티 #{party_id}를 운행 완료 상태로 변경했습니다."
    return f"파티 #{party_id}를 취소 처리했습니다."


def load_user_completed_parties(user_id: int) -> list[dict[str, Any]]:
    """현재 사용자가 JOINED 상태로 참여했고 운행 완료(COMPLETED)된 파티 목록을 조회합니다."""
    return fetch_all(
        """
        SELECT p.party_id,
               p.title,
               p.departure_time,
               so.spot_name AS origin_spot_name,
               sd.spot_name AS dest_spot_name
          FROM PartyMember pm
          JOIN Party p  ON p.party_id = pm.party_id
          JOIN Spots so ON so.spot_id = p.origin_spot_id
          JOIN Spots sd ON sd.spot_id = p.dest_spot_id
         WHERE pm.user_id = %s
           AND pm.member_status = 'JOINED'
           AND p.party_status = 'COMPLETED'
         ORDER BY p.departure_time DESC, p.party_id DESC
        """,
        (user_id,),
    )


def load_existing_manner_tags(party_id: int, checker_id: int, target_id: int) -> set[str]:
    """특정 파티에서 이미 체크한 매너 태그 집합을 조회합니다."""
    rows = fetch_all(
        """
        SELECT manner_tag
          FROM MannerCheck
         WHERE party_id = %s
           AND checker_id = %s
           AND target_id = %s
        """,
        (party_id, checker_id, target_id),
    )
    return {str(r["manner_tag"]) for r in rows}


def load_recent_manner_checks() -> list[dict[str, Any]]:
    """최근 동승자 원클릭 매너 체크 기록을 조회합니다."""
    return fetch_all(
        """
        SELECT mc.check_id,
               mc.party_id,
               p.title AS party_title,
               checker.name AS checker_name,
               target.name AS target_name,
               mc.manner_tag,
               mc.created_at
          FROM MannerCheck mc
          JOIN Party p       ON p.party_id = mc.party_id
          JOIN Users checker ON checker.user_id = mc.checker_id
          JOIN Users target  ON target.user_id = mc.target_id
         ORDER BY mc.created_at DESC, mc.check_id DESC
        """
    )


# ----------------------------------------------------------------------------
# UI 렌더링 함수
# ----------------------------------------------------------------------------


def render_sidebar_user_registration(expanded: bool = False) -> None:
    """사이드바 접이식 영역에 신규 사용자 등록 폼을 렌더링합니다."""
    with st.sidebar.expander("➕ 신규 사용자 등록", expanded=expanded):
        st.caption("등록 즉시 현재 로그인 사용자로 자동 전환됩니다.")
        with st.form("sidebar_register_user_form", clear_on_submit=True):
            student_no = st.text_input("학번 / 교번 (4자 이상) *", max_chars=20, placeholder="20250001")
            name = st.text_input("이름 *", max_chars=50, placeholder="홍길동")
            email = st.text_input("이메일 *", max_chars=100, placeholder="gildong@korea.ac.kr")
            phone = st.text_input("연락처 *", max_chars=20, placeholder="010-1234-5678")
            department = st.text_input("소속 학과 / 부서 *", max_chars=60, placeholder="컴퓨터융합소프트웨어학과")
            bank_name = st.text_input("정산 은행명 (선택)", max_chars=30, placeholder="카카오뱅크")
            account_number = st.text_input("계좌번호 (선택)", max_chars=50, placeholder="3333-01-0000000")
            submitted = st.form_submit_button("회원 등록하기", type="primary", width="stretch")

        if submitted:
            cleaned_student_no = student_no.strip()
            cleaned_name = name.strip()
            cleaned_email = email.strip()
            cleaned_phone = phone.strip()
            cleaned_department = department.strip()
            cleaned_bank_name = bank_name.strip() or None
            cleaned_account_number = account_number.strip() or None

            if not all([cleaned_student_no, cleaned_name, cleaned_email, cleaned_phone, cleaned_department]):
                st.error("필수 입력 항목(학번, 이름, 이메일, 연락처, 소속 학과)을 모두 입력해 주세요.")
            elif len(cleaned_student_no) < 4:
                st.error("학번 / 교번은 공백 제외 4자 이상이어야 합니다.")
            elif "@" not in cleaned_email or "." not in cleaned_email.split("@")[-1]:
                st.error("올바른 이메일 주소 형식(예: user@korea.ac.kr)으로 입력해 주세요.")
            elif bool(cleaned_bank_name) != bool(cleaned_account_number):
                st.error("정산 계좌는 은행명과 계좌번호를 함께 입력하거나 둘 다 비워 두세요.")
            else:
                def _register_user() -> str:
                    with get_connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO Users (
                                    student_no, name, email, phone, department, bank_name, account_number
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                                """,
                                (
                                    cleaned_student_no,
                                    cleaned_name,
                                    cleaned_email,
                                    cleaned_phone,
                                    cleaned_department,
                                    cleaned_bank_name,
                                    cleaned_account_number,
                                ),
                            )
                            new_user_id = cur.lastrowid
                    st.session_state["pending_selected_user_id"] = new_user_id
                    return (
                        f"신규 회원 '{cleaned_name}' (학번 {cleaned_student_no})님을 등록하고 "
                        "현재 사용자로 전환했습니다."
                    )

                run_db_action(_register_user)


def render_sidebar(users: list[dict[str, Any]]) -> dict[str, Any]:
    """사이드바에서 현재 테스트/사용 회원 계정을 선택하고 프로필을 표시합니다."""
    st.sidebar.header("👤 현재 로그인 사용자")
    user_map = {u["user_id"]: u for u in users}

    pending_uid = st.session_state.pop("pending_selected_user_id", None)
    if pending_uid in user_map:
        st.session_state["sidebar_user_id"] = pending_uid

    selected_user_id = st.sidebar.selectbox(
        "사용할 회원 선택",
        options=list(user_map.keys()),
        key="sidebar_user_id",
        format_func=lambda uid: f"{user_map[uid]['name']} ({user_map[uid]['student_no']})",
        help="다른 회원 시점으로 파티 개설, 참여/탈퇴, 정산, 매너 체크를 테스트할 수 있습니다.",
    )
    current_user = user_map[selected_user_id]

    total_st = int(current_user["total_settlements"])
    paid_st = int(current_user["paid_settlements"])
    settle_text = (
        f"{(paid_st / total_st * 100):.0f}% ({paid_st}/{total_st}건)"
        if total_st > 0
        else "정산 이력 없음"
    )
    pos_cnt = (
        int(current_user["on_time_cnt"])
        + int(current_user["fast_pay_cnt"])
        + int(current_user["kind_cnt"])
    )
    warn_cnt = int(current_user["warn_cnt"])
    manner_text = f"긍정 {pos_cnt}건 · 지각/노쇼 {warn_cnt}건"

    bank_text = (
        f"{current_user['bank_name']} {current_user['account_number']}"
        if current_user["bank_name"] and current_user["account_number"]
        else "미등록"
    )

    st.sidebar.info(
        f"**이름**: {current_user['name']} ({current_user['department']})\n\n"
        f"**연락처**: {current_user['phone']}\n\n"
        f"**정산 계좌**: {bank_text}\n\n"
        f"**정산 완료율**: {settle_text}\n\n"
        f"**매너 체크**: {manner_text}"
    )

    render_sidebar_user_registration(expanded=False)

    if st.sidebar.button("🔄 DB 데이터 새로고침", width="stretch"):
        st.rerun()

    st.sidebar.caption(
        "모든 참여/탈퇴/정산 작업은 MySQL InnoDB 트랜잭션(`FOR UPDATE`) 및 "
        "스토어드 프로시저(`03_logic.sql`)를 통해 처리됩니다."
    )
    return current_user


def render_kpi_header(kpi: dict[str, Any]) -> None:
    """상단 핵심 파티 현황 지표 2종을 표시합니다."""
    col1, col2 = st.columns(2)
    col1.metric("모집 중 파티", f"{int(kpi.get('recruiting_parties') or 0)}개")
    col2.metric("전체 파티 수", f"{int(kpi.get('total_parties') or 0)}개")


def render_member_trust_cards(members: list[dict[str, Any]], current_user_id: int) -> None:
    """파티 구성원별 정산 신뢰도와 원클릭 매너 체크 현황을 시각적 카드로 표시합니다."""
    joined_members = [m for m in members if m["member_status"] == "JOINED"]
    left_members = [m for m in members if m["member_status"] == "LEFT"]

    if joined_members:
        st.markdown("**구성원 신뢰 지표 및 매너 체크**")
        cols = st.columns(2)
        for idx, m in enumerate(joined_members):
            with cols[idx % 2]:
                with st.container(border=True):
                    role_badge = "👑 방장" if m["role"] == "LEADER" else "🙋 참여자"
                    me_tag = " · **(나)**" if m["user_id"] == current_user_id else ""
                    st.markdown(f"**{m['name']}**{me_tag} &nbsp; | &nbsp; {role_badge} · {m['department']}")

                    total_st = int(m.get("total_settlements") or 0)
                    paid_st = int(m.get("paid_settlements") or 0)
                    if total_st > 0:
                        ratio = paid_st / total_st
                        st.progress(
                            ratio,
                            text=f"정산 완료율 {ratio * 100:.0f}% ({paid_st}/{total_st}건)",
                        )
                    else:
                        st.progress(0.0, text="정산 이력 없음 (신규 참여)")

                    on_time = int(m.get("on_time_cnt") or 0)
                    fast_pay = int(m.get("fast_pay_cnt") or 0)
                    kind = int(m.get("kind_cnt") or 0)
                    warn = int(m.get("warn_cnt") or 0)
                    warn_text = f":red[⚠️ 지각/노쇼 {warn}]" if warn > 0 else "⚠️ 지각/노쇼 0"

                    st.markdown(
                        f"`⏰ 정시 {on_time}` &nbsp; "
                        f"`💸 빠른정산 {fast_pay}` &nbsp; "
                        f"`😊 친절 {kind}` &nbsp; "
                        f"{warn_text}"
                    )
                    st.caption(f"참여일시: {m['joined_at'].strftime('%Y-%m-%d %H:%M')}")

    if left_members:
        with st.expander(f"이전 탈퇴한 참여자 ({len(left_members)}명)", expanded=False):
            left_df = pd.DataFrame(
                [
                    {
                        "이름": m["name"],
                        "학과": m["department"],
                        "참여일시": m["joined_at"].strftime("%Y-%m-%d %H:%M"),
                        "탈퇴일시": m["left_at"].strftime("%Y-%m-%d %H:%M") if m["left_at"] else "-",
                    }
                    for m in left_members
                ]
            )
            st.dataframe(left_df, width="stretch", hide_index=True)


def render_party_list_tab(
    current_user: dict[str, Any],
    spots: list[dict[str, Any]],
    buildings: list[dict[str, Any]],
) -> None:
    """탭 1: 모집중(RECRUITING) 파티 목록 필터링, 상세 조회, 참여/탈퇴 및 방장 관리 기능을 렌더링합니다."""
    st.subheader("모집 중 파티 목록 조회 및 필터링")
    st.caption(
        "현재 참여 가능한 **모집중** 파티만 표시됩니다. "
        "정원마감·운행완료·취소된 내 파티는 `🙋 나의 파티` 탭에서 확인할 수 있습니다."
    )

    location_map = build_location_options(spots, buildings)
    location_keys: list[str | None] = [None] + list(location_map.keys())

    f_col1, f_col2 = st.columns(2)
    with f_col1:
        origin_key = st.selectbox(
            "출발지 필터",
            options=location_keys,
            format_func=lambda key: "전체 출발지" if key is None else location_map[key]["label"],
            help="교내 건물을 선택하면 해당 구역의 대표 승하차 거점 기준으로 자동 필터링됩니다.",
        )
    with f_col2:
        dest_key = st.selectbox(
            "도착지 필터",
            options=location_keys,
            format_func=lambda key: "전체 도착지" if key is None else location_map[key]["label"],
            help="교내 건물을 선택하면 해당 구역의 대표 승하차 거점 기준으로 자동 필터링됩니다.",
        )

    origin_filter = location_map[origin_key]["spot_id"] if origin_key else None
    dest_filter = location_map[dest_key]["spot_id"] if dest_key else None

    mapping_notes: list[str] = []
    if origin_key and location_map[origin_key]["is_building"]:
        item = location_map[origin_key]
        mapping_notes.append(f"출발 '{item['building_name']}' → **{item['pickup_spot_name']}**")
    if dest_key and location_map[dest_key]["is_building"]:
        item = location_map[dest_key]
        mapping_notes.append(f"도착 '{item['building_name']}' → **{item['pickup_spot_name']}**")
    if mapping_notes:
        st.caption("📍 자동 구역 매칭 필터 적용: " + " / ".join(mapping_notes))

    parties = load_parties(
        origin_spot_id=origin_filter,
        dest_spot_id=dest_filter,
        party_status="RECRUITING",
    )

    if not parties:
        st.info("선택한 조건에 해당하는 모집 중 파티가 없습니다. 필터를 변경하거나 새 파티를 개설해 보세요.")
        return

    party_df = pd.DataFrame(
        [
            {
                "파티ID": p["party_id"],
                "상태": STATUS_LABELS.get(p["party_status"], p["party_status"]),
                "파티 제목": p["title"],
                "출발지": p["origin_spot_name"],
                "도착지": p["dest_spot_name"],
                "출발 시각": p["departure_time"].strftime("%Y-%m-%d %H:%M"),
                "인원": f"{p['current_members']} / {p['max_members']}명",
                "예상 요금": f"{p['estimated_fare']:,}원",
                "1인 예상": (
                    f"{p['estimated_fare'] // p['current_members']:,}원"
                    if p["current_members"] > 0
                    else "-"
                ),
                "방장": p["leader_name"],
            }
            for p in parties
        ]
    )
    st.caption("목록에서 파티 행(체크박스)을 클릭하면 하단에 상세 정보와 참여/탈퇴 메뉴가 표시됩니다.")
    selection_event = st.dataframe(
        party_df,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="party_list_table",
    )

    selected_rows = (
        selection_event.selection.rows
        if selection_event and hasattr(selection_event, "selection")
        else []
    )
    if not selected_rows or selected_rows[0] >= len(parties):
        st.info("👆 위 파티 목록에서 행을 클릭하면 상세 정보 및 참여/탈퇴 메뉴가 표시됩니다.")
        return

    party = parties[selected_rows[0]]
    selected_party_id = int(party["party_id"])

    st.divider()
    st.subheader(f"파티 상세 정보 — #{selected_party_id} {party['title']}")
    members = load_party_members(selected_party_id)

    current_member_row = next(
        (m for m in members if m["user_id"] == current_user["user_id"]),
        None,
    )
    is_joined = current_member_row is not None and current_member_row["member_status"] == "JOINED"
    is_leader = party["leader_id"] == current_user["user_id"]

    info_col, action_col = st.columns([2, 1])
    with info_col:
        account_info = (
            f"{party['leader_bank_name']} {party['leader_account_number']}"
            if party["leader_bank_name"] and party["leader_account_number"]
            else "계좌 미등록"
        )
        st.markdown(
            f"- **경로**: {party['origin_spot_name']} → {party['dest_spot_name']}\n"
            f"- **출발 시각**: {party['departure_time'].strftime('%Y-%m-%d %H:%M')}\n"
            f"- **방장**: {party['leader_name']} (`{account_info}`)\n"
            f"- **예상 총 요금**: {party['estimated_fare']:,}원 (현재 {party['current_members']}/{party['max_members']}명)\n"
            f"- **안내 메모**: {party['memo'] or '없음'}"
        )

    with action_col:
        st.markdown("**내 참여 상태**")
        if is_leader:
            st.success("현재 이 파티의 방장(LEADER)입니다.")
        elif is_joined:
            st.success("현재 이 파티에 참여 중입니다.")
        elif current_member_row and current_member_row["member_status"] == "LEFT":
            st.warning("이전에 탈퇴한 이력이 있습니다. 다시 참여할 수 있습니다.")
        else:
            st.info("아직 참여하지 않은 파티입니다.")

        can_join = (
            (not is_joined)
            and (party["party_status"] == "RECRUITING")
            and (int(party["current_members"]) < int(party["max_members"]))
        )
        can_leave = (
            is_joined
            and (not is_leader)
            and (party["party_status"] not in ("COMPLETED", "CANCELLED"))
        )

        btn_col1, btn_col2 = st.columns(2)
        with btn_col1:
            if st.button(
                "파티 참여하기",
                type="primary",
                disabled=not can_join,
                width="stretch",
                key=f"join_btn_{selected_party_id}",
            ):
                def _join() -> str:
                    call_procedure("sp_join_party", (selected_party_id, current_user["user_id"]))
                    return f"파티 #{selected_party_id}에 참여했습니다."

                run_db_action(_join)

        with btn_col2:
            if st.button(
                "파티 탈퇴하기",
                disabled=not can_leave,
                width="stretch",
                key=f"leave_btn_{selected_party_id}",
            ):
                def _leave() -> str:
                    call_procedure("sp_leave_party", (selected_party_id, current_user["user_id"]))
                    return f"파티 #{selected_party_id}에서 탈퇴했습니다."

                run_db_action(_leave)

    if members:
        render_member_trust_cards(members, current_user["user_id"])

    # 방장 전용 관리 기능 (실제 미터기 요금 확정 / 운행 완료 / 파티 취소)
    if is_leader:
        spot_by_id = {s["spot_id"]: s for s in spots}
        origin_spot_obj = spot_by_id.get(party["origin_spot_id"])
        dest_spot_obj = spot_by_id.get(party["dest_spot_id"])
        auto_fare_info: dict[str, Any] | None = None
        if origin_spot_obj and dest_spot_obj:
            try:
                auto_fare_info = calculate_taxi_fare(
                    origin_spot_obj,
                    dest_spot_obj,
                    party["departure_time"],
                )
            except ValueError:
                auto_fare_info = None

        with st.expander("🛠️ 방장 전용 관리 (실제 요금 확정 / 파티 상태 변경)", expanded=False):
            m_col1, m_col2, m_col3 = st.columns([2, 1, 1])
            with m_col1:
                new_fare = st.number_input(
                    "실제 결제 요금 확정 (하차 후 미터기 금액, 원)",
                    min_value=0,
                    max_value=1_000_000,
                    step=100,
                    value=int(party["estimated_fare"]),
                    key=f"fare_input_{selected_party_id}",
                )
                f_btn_col1, f_btn_col2 = st.columns(2)
                with f_btn_col1:
                    if st.button("확정 요금 저장", width="stretch", key=f"save_fare_{selected_party_id}"):
                        def _update_fare() -> str:
                            with get_connection() as conn:
                                with conn.cursor() as cur:
                                    cur.execute(
                                        "SELECT party_id FROM Party WHERE party_id = %s FOR UPDATE",
                                        (selected_party_id,),
                                    )
                                    if cur.fetchone() is None:
                                        raise ValueError("존재하지 않는 파티입니다.")
                                    cur.execute(
                                        "UPDATE Party SET estimated_fare = %s WHERE party_id = %s",
                                        (int(new_fare), selected_party_id),
                                    )
                            st.session_state.pop(f"fare_input_{selected_party_id}", None)
                            return f"파티 #{selected_party_id}의 요금을 {int(new_fare):,}원으로 수정했습니다."

                        run_db_action(_update_fare)

                with f_btn_col2:
                    if auto_fare_info is not None:
                        auto_fare_val = int(auto_fare_info["estimated_fare"])
                        if st.button(
                            f"자동 예상 요금 복원 ({auto_fare_val:,}원)",
                            width="stretch",
                            key=f"restore_fare_{selected_party_id}",
                        ):
                            def _restore_fare(target_fare: int = auto_fare_val) -> str:
                                with get_connection() as conn:
                                    with conn.cursor() as cur:
                                        cur.execute(
                                            "SELECT party_id FROM Party WHERE party_id = %s FOR UPDATE",
                                            (selected_party_id,),
                                        )
                                        if cur.fetchone() is None:
                                            raise ValueError("존재하지 않는 파티입니다.")
                                        cur.execute(
                                            "UPDATE Party SET estimated_fare = %s WHERE party_id = %s",
                                            (target_fare, selected_party_id),
                                        )
                                st.session_state.pop(f"fare_input_{selected_party_id}", None)
                                return (
                                    f"파티 #{selected_party_id}의 요금을 좌표 기준 자동 산출 금액"
                                    f"({target_fare:,}원)으로 복원했습니다."
                                )

                            run_db_action(_restore_fare)

            with m_col2:
                st.write("")
                st.write("")
                if st.button(
                    "✅ 운행 완료(COMPLETED)",
                    disabled=party["party_status"] in ("COMPLETED", "CANCELLED"),
                    width="stretch",
                    key=f"complete_btn_{selected_party_id}",
                ):
                    run_db_action(lambda pid=selected_party_id: update_party_status(pid, "COMPLETED"))

            with m_col3:
                st.write("")
                st.write("")
                if st.button(
                    "🚫 파티 취소(CANCELLED)",
                    disabled=party["party_status"] in ("COMPLETED", "CANCELLED"),
                    width="stretch",
                    key=f"cancel_btn_{selected_party_id}",
                ):
                    run_db_action(lambda pid=selected_party_id: update_party_status(pid, "CANCELLED"))


def render_my_parties_tab(current_user: dict[str, Any]) -> None:
    """탭 2: 현재 로그인한 사용자가 속한 파티 목록·정산 상태·동승자 정보를 렌더링합니다."""
    st.subheader(f"🙋 {current_user['name']}님의 참여 파티")

    my_parties = load_my_parties(current_user["user_id"])
    left_parties = load_my_left_parties(current_user["user_id"])

    leader_cnt = sum(1 for p in my_parties if p["my_role"] == "LEADER")
    member_cnt = len(my_parties) - leader_cnt
    active_cnt = sum(1 for p in my_parties if p["party_status"] in ("RECRUITING", "FULL"))
    unpaid_total = sum(
        int(p["my_amount_due"])
        for p in my_parties
        if p["my_settlement_id"] is not None and p["my_payment_status"] == "UNPAID"
    )

    k1, k2, k3 = st.columns(3)
    k1.metric("참여 중인 파티", f"{len(my_parties)}개", delta=f"방장 {leader_cnt} · 참여자 {member_cnt}")
    k2.metric("진행 중(모집/마감)", f"{active_cnt}개")
    k3.metric("내 미납 정산액", f"{unpaid_total:,}원")

    if not my_parties:
        st.info(
            "현재 참여 중인 파티가 없습니다. `📋 파티 목록 및 참여/탈퇴` 탭에서 참여하거나 "
            "`➕ 새 파티 개설` 탭에서 파티를 만들어 보세요."
        )
    else:
        my_df = pd.DataFrame(
            [
                {
                    "파티ID": p["party_id"],
                    "내 역할": ROLE_LABELS.get(p["my_role"], p["my_role"]),
                    "상태": STATUS_LABELS.get(p["party_status"], p["party_status"]),
                    "파티 제목": p["title"],
                    "출발지": p["origin_spot_name"],
                    "도착지": p["dest_spot_name"],
                    "출발 시각": p["departure_time"].strftime("%Y-%m-%d %H:%M"),
                    "인원": f"{p['current_members']} / {p['max_members']}명",
                    "총 예상요금": f"{int(p['estimated_fare']):,}원",
                    "내 정산액": (
                        f"{int(p['my_amount_due']):,}원"
                        if p["my_amount_due"] is not None
                        else "미정산"
                    ),
                    "내 납부상태": (
                        PAYMENT_LABELS.get(p["my_payment_status"], p["my_payment_status"])
                        if p["my_payment_status"] is not None
                        else "-"
                    ),
                }
                for p in my_parties
            ]
        )
        st.dataframe(my_df, width="stretch", hide_index=True)

        st.divider()
        st.subheader("선택한 내 파티 상세 정보")

        my_party_map = {p["party_id"]: p for p in my_parties}
        selected_pid = st.selectbox(
            "상세 확인할 내 파티 선택",
            options=list(my_party_map.keys()),
            key="my_party_select",
            format_func=lambda pid: (
                f"[#{pid} · {ROLE_LABELS[my_party_map[pid]['my_role']]} · "
                f"{STATUS_LABELS[my_party_map[pid]['party_status']]}] "
                f"{my_party_map[pid]['title']}"
            ),
        )
        party = my_party_map[selected_pid]
        members = load_party_members(selected_pid)

        info_col, action_col = st.columns([2, 1])
        with info_col:
            account_info = (
                f"{party['leader_bank_name']} {party['leader_account_number']}"
                if party["leader_bank_name"] and party["leader_account_number"]
                else "계좌 미등록"
            )
            settle_text = (
                f"{int(party['my_amount_due']):,}원 "
                f"({PAYMENT_LABELS.get(party['my_payment_status'], party['my_payment_status'])})"
                if party["my_settlement_id"] is not None
                else "아직 1/N 정산 생성 전"
            )
            st.markdown(
                f"- **내 역할**: {ROLE_LABELS.get(party['my_role'], party['my_role'])} "
                f"(참여일시: {party['my_joined_at'].strftime('%Y-%m-%d %H:%M')})\n"
                f"- **경로**: {party['origin_spot_name']} → {party['dest_spot_name']}\n"
                f"- **출발 시각**: {party['departure_time'].strftime('%Y-%m-%d %H:%M')}\n"
                f"- **방장 / 정산 계좌**: {party['leader_name']} (`{account_info}`)\n"
                f"- **파티 요금 / 내 정산액**: 총 {int(party['estimated_fare']):,}원 / **{settle_text}**\n"
                f"- **안내 메모**: {party['memo'] or '없음'}"
            )

        with action_col:
            st.markdown("**빠른 작업**")
            is_leader = party["my_role"] == "LEADER"
            is_active = party["party_status"] in ("RECRUITING", "FULL")

            if party["my_settlement_id"] is not None and party["my_payment_status"] == "UNPAID":
                sid = int(party["my_settlement_id"])
                if st.button(
                    "💳 내 정산 납부 완료 처리",
                    type="primary",
                    width="stretch",
                    key=f"my_party_pay_{sid}",
                ):
                    def _mark_paid(target_sid: int = sid) -> str:
                        with get_connection() as conn:
                            with conn.cursor() as cur:
                                cur.execute(
                                    "SELECT payment_status FROM Settlement WHERE settlement_id = %s FOR UPDATE",
                                    (target_sid,),
                                )
                                row = cur.fetchone()
                                if row is None:
                                    raise ValueError("존재하지 않는 정산 레코드입니다.")
                                if row["payment_status"] == "PAID":
                                    return "이미 납부 완료 처리된 정산입니다."
                                cur.execute(
                                    "UPDATE Settlement SET payment_status = 'PAID', paid_at = NOW() WHERE settlement_id = %s",
                                    (target_sid,),
                                )
                        return f"파티 #{selected_pid}의 본인 정산을 납부 완료로 변경했습니다."

                    run_db_action(_mark_paid)

            if not is_leader and is_active:
                if st.button(
                    "🚪 파티 탈퇴하기",
                    width="stretch",
                    key=f"my_party_leave_{selected_pid}",
                ):
                    def _leave_my_party(pid: int = selected_pid) -> str:
                        call_procedure("sp_leave_party", (pid, current_user["user_id"]))
                        return f"파티 #{pid}에서 탈퇴했습니다."

                    run_db_action(_leave_my_party)

            if is_leader and is_active:
                if st.button(
                    "✅ 운행 완료(COMPLETED)",
                    width="stretch",
                    key=f"my_party_complete_{selected_pid}",
                ):
                    run_db_action(lambda pid=selected_pid: update_party_status(pid, "COMPLETED"))
                if st.button(
                    "🚫 파티 취소(CANCELLED)",
                    width="stretch",
                    key=f"my_party_cancel_{selected_pid}",
                ):
                    run_db_action(lambda pid=selected_pid: update_party_status(pid, "CANCELLED"))

            if not is_active and (
                party["my_settlement_id"] is None or party["my_payment_status"] == "PAID"
            ):
                st.caption("진행이 종료된 파티입니다.")

        joined_members = [m for m in members if m["member_status"] == "JOINED"]
        if joined_members:
            member_df = pd.DataFrame(
                [
                    {
                        "이름": f"{m['name']} (나)" if m["user_id"] == current_user["user_id"] else m["name"],
                        "학과": m["department"],
                        "역할": ROLE_LABELS.get(m["role"], m["role"]),
                        "참여일시": m["joined_at"].strftime("%Y-%m-%d %H:%M"),
                    }
                    for m in joined_members
                ]
            )
            st.caption("현재 동승자 명단")
            st.dataframe(member_df, width="stretch", hide_index=True)

        if is_leader and party["party_status"] != "CANCELLED":
            with st.expander("🛠️ 방장 요금 확정 (실제 미터기 금액 반영)", expanded=False):
                f_col1, f_col2 = st.columns([2, 1])
                with f_col1:
                    my_new_fare = st.number_input(
                        "실제 결제 요금 확정 (원)",
                        min_value=0,
                        max_value=1_000_000,
                        step=100,
                        value=int(party["estimated_fare"]),
                        key=f"my_party_fare_input_{selected_pid}",
                    )
                with f_col2:
                    st.write("")
                    st.write("")
                    if st.button(
                        "확정 요금 저장",
                        width="stretch",
                        key=f"my_party_save_fare_{selected_pid}",
                    ):
                        def _update_my_party_fare(
                            pid: int = selected_pid,
                            target_fare: int = int(my_new_fare),
                        ) -> str:
                            with get_connection() as conn:
                                with conn.cursor() as cur:
                                    cur.execute(
                                        "SELECT party_id FROM Party WHERE party_id = %s FOR UPDATE",
                                        (pid,),
                                    )
                                    if cur.fetchone() is None:
                                        raise ValueError("존재하지 않는 파티입니다.")
                                    cur.execute(
                                        "UPDATE Party SET estimated_fare = %s WHERE party_id = %s",
                                        (target_fare, pid),
                                    )
                            st.session_state.pop(f"my_party_fare_input_{pid}", None)
                            st.session_state.pop(f"fare_input_{pid}", None)
                            return f"파티 #{pid}의 요금을 {target_fare:,}원으로 확정했습니다."

                        run_db_action(_update_my_party_fare)

    if left_parties:
        with st.expander(f"📜 이전 탈퇴한 파티 이력 ({len(left_parties)}건)", expanded=False):
            left_df = pd.DataFrame(
                [
                    {
                        "파티ID": lp["party_id"],
                        "상태": STATUS_LABELS.get(lp["party_status"], lp["party_status"]),
                        "파티 제목": lp["title"],
                        "경로": f"{lp['origin_spot_name']} → {lp['dest_spot_name']}",
                        "출발 시각": lp["departure_time"].strftime("%Y-%m-%d %H:%M"),
                        "탈퇴 일시": lp["left_at"].strftime("%Y-%m-%d %H:%M") if lp["left_at"] else "-",
                    }
                    for lp in left_parties
                ]
            )
            st.dataframe(left_df, width="stretch", hide_index=True)


def render_create_party_tab(
    current_user: dict[str, Any],
    spots: list[dict[str, Any]],
    buildings: list[dict[str, Any]],
) -> None:
    """탭 2: 새 파티 개설(교내 구역 자동 매칭 + 세종시 좌표 기반 예상 요금 자동 계산)을 렌더링합니다."""
    st.subheader("새 택시 동승 파티 개설")
    st.caption(
        f"현재 선택된 사용자 **{current_user['name']}**님이 방장(LEADER)으로 자동 등록됩니다. "
        "교내 건물을 선택하면 해당 구역의 대표 승하차 거점으로 자동 매칭되며, 세종시 중형택시 기준으로 예상 요금이 자동 산출됩니다."
    )

    if len(spots) < 2:
        st.warning("출발지/도착지로 선택할 활성 거점이 최소 2개 이상 필요합니다.")
        return

    if st.session_state.pop("reset_create_party_inputs", False):
        st.session_state["create_party_title"] = ""
        st.session_state["create_party_memo"] = ""

    spot_by_id = {int(s["spot_id"]): s for s in spots}
    location_map = build_location_options(spots, buildings)
    location_keys = list(location_map.keys())
    default_origin_idx = 0
    default_dest_idx = next(
        (idx for idx, key in enumerate(location_keys) if not location_map[key]["is_building"]),
        1 if len(location_keys) > 1 else 0,
    )

    title = st.text_input(
        "파티 제목 *",
        max_chars=100,
        key="create_party_title",
        placeholder="예: 오후 수업 후 오송역 KTX 택시 동승 모집",
    )

    col1, col2 = st.columns(2)
    with col1:
        origin_key = st.selectbox(
            "출발 건물 / 거점 *",
            options=location_keys,
            index=default_origin_idx,
            key="create_party_origin",
            format_func=lambda key: location_map[key]["label"],
        )
        origin_meta = location_map[origin_key]
        if origin_meta["is_building"]:
            st.caption(
                f"📍 자동 매칭 승하차 거점: **{origin_meta['pickup_spot_name']}** "
                f"({origin_meta['zone_name']} 구역)"
            )
        dep_date = st.date_input(
            "출발 날짜 *",
            value=datetime.now().date(),
            key="create_party_date",
        )
        max_members = st.number_input(
            "최대 정원 (2~8명) *",
            min_value=2,
            max_value=8,
            value=4,
            key="create_party_max_members",
        )

    with col2:
        dest_key = st.selectbox(
            "도착 건물 / 거점 *",
            options=location_keys,
            index=default_dest_idx,
            key="create_party_dest",
            format_func=lambda key: location_map[key]["label"],
        )
        dest_meta = location_map[dest_key]
        if dest_meta["is_building"]:
            st.caption(
                f"📍 자동 매칭 승하차 거점: **{dest_meta['pickup_spot_name']}** "
                f"({dest_meta['zone_name']} 구역)"
            )
        dep_time = st.time_input(
            "출발 시각 *",
            value=time(18, 0),
            key="create_party_time",
        )
        st.text_input(
            "요금 산정 방식",
            value="세종시 중형택시 · 좌표 기반 자동 계산",
            disabled=True,
            help="기본 4,000원(1.5km) + 97m당 100원, 심야(22~04시) +30%, 타지역(시계외) +20% 자동 반영",
        )

    origin_spot_id = origin_meta["spot_id"]
    dest_spot_id = dest_meta["spot_id"]
    departure_dt = datetime.combine(dep_date, dep_time)
    fare_info: dict[str, Any] | None = None
    fare_error: str | None = None

    if origin_spot_id == dest_spot_id:
        if origin_meta["is_building"] and dest_meta["is_building"]:
            fare_error = (
                f"선택하신 두 지점 모두 '{origin_meta['pickup_spot_name']}' 구역에 속해 있습니다. "
                "서로 다른 구역 또는 주변 거점을 선택해 주세요."
            )
        else:
            fare_error = "출발 거점과 도착 거점은 서로 달라야 합니다."
    else:
        try:
            fare_info = calculate_taxi_fare(
                spot_by_id[origin_spot_id],
                spot_by_id[dest_spot_id],
                departure_dt,
            )
        except ValueError as exc:
            fare_error = str(exc)

    if fare_error:
        st.warning(fare_error)
    elif fare_info is not None:
        surcharge_tags: list[str] = []
        if fare_info["is_night"]:
            surcharge_tags.append("심야 +30%")
        if fare_info["is_out_of_city"]:
            surcharge_tags.append("시계외 +20%")
        surcharge_text = " · ".join(surcharge_tags) if surcharge_tags else "할증 없음 (일반)"

        st.markdown("**📍 세종시 기준 좌표 기반 예상 요금 자동 산출 결과**")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("직선 거리", f"{fare_info['straight_km']:.2f} km")
        m2.metric("예상 도로 거리", f"{fare_info['road_km']:.2f} km")
        m3.metric("적용 할증", surcharge_text)
        m4.metric(
            "자동 산출 예상 요금",
            f"{fare_info['estimated_fare']:,}원",
            delta=f"만석({int(max_members)}명) 기준 1인 약 {fare_info['estimated_fare'] // int(max_members):,}원",
        )
        st.caption(
            "산출 기준: 세종시 중형택시 기본요금 4,000원(1.5km) + 초과 97m당 100원 "
            "(직선거리 × 도로 보정 1.3배, 심야 22:00~04:00 +30%, 타지역 시계외 +20%, 100원 단위 반올림)"
        )

    memo = st.text_area(
        "탑승 안내 메모 (선택)",
        max_chars=300,
        key="create_party_memo",
        placeholder="예: 세부 탑승 위치(예: 정의관 앞 5분 전 집합)를 적어 주세요.",
    )

    if st.button(
        "파티 개설하기",
        type="primary",
        disabled=fare_info is None,
        key="create_party_submit",
    ):
        cleaned_title = title.strip()
        if not cleaned_title:
            st.error("파티 제목을 입력해 주세요.")
            return
        if fare_info is None:
            st.error(fare_error or "유효한 출발/도착 거점을 선택해 주세요.")
            return

        auto_fare = int(fare_info["estimated_fare"])
        extra_building_notes: list[str] = []
        if origin_meta["is_building"]:
            extra_building_notes.append(f"출발건물: {origin_meta['building_name']}")
        if dest_meta["is_building"]:
            extra_building_notes.append(f"도착건물: {dest_meta['building_name']}")
        base_memo = memo.strip()
        if extra_building_notes:
            building_tag = f"[{' / '.join(extra_building_notes)}]"
            cleaned_memo = f"{building_tag} {base_memo}".strip() if base_memo else building_tag
        else:
            cleaned_memo = base_memo or None

        def _create_party() -> str:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO Party (
                            leader_id, origin_spot_id, dest_spot_id,
                            title, departure_time,
                            max_members, estimated_fare, party_status, memo
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'RECRUITING', %s)
                        """,
                        (
                            current_user["user_id"],
                            origin_spot_id,
                            dest_spot_id,
                            cleaned_title,
                            departure_dt,
                            int(max_members),
                            auto_fare,
                            cleaned_memo,
                        ),
                    )
                    new_party_id = cur.lastrowid
                    cur.execute(
                        """
                        INSERT INTO PartyMember (
                            party_id, user_id, role, member_status, joined_at, left_at
                        ) VALUES (%s, %s, 'LEADER', 'JOINED', NOW(), NULL)
                        """,
                        (new_party_id, current_user["user_id"]),
                    )
            st.session_state["reset_create_party_inputs"] = True
            return (
                f"새 파티 #{new_party_id} ('{cleaned_title}')를 개설했습니다. "
                f"({origin_meta['pickup_spot_name']} → {dest_meta['pickup_spot_name']}, "
                f"예상 요금 {auto_fare:,}원)"
            )

        run_db_action(_create_party)

    if buildings:
        with st.expander("🗺️ 고려대 세종 교내 5개 구역별 자동 매칭 거점 안내", expanded=False):
            zone_groups: dict[str, dict[str, Any]] = {}
            for b in buildings:
                zname = b["zone_name"]
                if zname not in zone_groups:
                    zone_groups[zname] = {
                        "교내 구역": zname,
                        "대표 승하차 거점": b["pickup_spot_name"],
                        "buildings": [],
                    }
                zone_groups[zname]["buildings"].append(b["building_name"])

            zone_df = pd.DataFrame(
                [
                    {
                        "교내 구역": info["교내 구역"],
                        "대표 승하차 거점": info["대표 승하차 거점"],
                        "포함 건물/지점": ", ".join(info["buildings"]),
                    }
                    for info in zone_groups.values()
                ]
            )
            st.dataframe(zone_df, width="stretch", hide_index=True)


def render_settlement_tab(current_user: dict[str, Any]) -> None:
    """탭 4: 현재 사용자가 속한 운행 완료(COMPLETED) 파티의 1/N 후정산 및 납부 관리 기능을 렌더링합니다."""
    st.subheader("1/N 정산 실행 및 납부 관리")
    st.caption(
        "실제 요금과 탑승 인원이 확정된 **운행완료(COMPLETED)** 파티만 1/N 후정산을 진행할 수 있습니다. "
        "(아직 진행 중인 파티는 `🙋 나의 파티` 탭에서 방장이 `✅ 운행 완료` 처리 후 정산하세요.)"
    )

    parties = [
        p
        for p in load_my_parties(current_user["user_id"])
        if p["party_status"] == "COMPLETED"
    ]
    if not parties:
        st.info("정산 가능한 운행 완료(COMPLETED) 파티가 없습니다.")
        return

    party_map = {p["party_id"]: p for p in parties}
    selected_party_id = st.selectbox(
        "정산 대상 파티 선택",
        options=list(party_map.keys()),
        format_func=lambda pid: (
            f"[#{pid} · {STATUS_LABELS[party_map[pid]['party_status']]}] "
            f"{party_map[pid]['title']} "
            f"(예상요금 {party_map[pid]['estimated_fare']:,}원 / {party_map[pid]['current_members']}명 참여)"
        ),
        key="settlement_party_select",
    )
    party = party_map[selected_party_id]
    joined_count = int(party["current_members"])
    fare = int(party["estimated_fare"])

    info_col, btn_col = st.columns([3, 1])
    with info_col:
        if joined_count > 0:
            base_amt = fare // joined_count
            rem_amt = fare % joined_count
            rem_note = (
                f"나머지 **{rem_amt:,}원**은 방장(**{party['leader_name']}**)에게 합산됩니다."
                if rem_amt > 0
                else "1원 단위 나머지 없이 균등 분할됩니다."
            )
            st.info(
                f"총 요금 **{fare:,}원** ÷ 현재 참여 인원 **{joined_count}명** = "
                f"기본 **{base_amt:,}원** / {rem_note}"
            )
        else:
            st.warning("현재 참여 중인 인원이 0명입니다.")

    with btn_col:
        st.write("")
        if st.button(
            "💳 1/N 정산 실행 / 재계산",
            type="primary",
            disabled=party["party_status"] != "COMPLETED" or joined_count == 0,
            width="stretch",
            key=f"run_settle_{selected_party_id}",
        ):
            def _settle() -> str:
                call_procedure("sp_settle_party", (selected_party_id,))
                return f"파티 #{selected_party_id}의 1/N 정산을 생성/갱신했습니다."

            run_db_action(_settle)

    settlements = load_settlements(selected_party_id)
    if not settlements:
        st.caption("아직 생성된 정산 내역이 없습니다. 위 `1/N 정산 실행 / 재계산` 버튼을 눌러 주세요.")
        return

    total_due = sum(int(s["amount_due"]) for s in settlements)
    paid_sum = sum(int(s["amount_due"]) for s in settlements if s["payment_status"] == "PAID")
    unpaid_sum = total_due - paid_sum

    m1, m2, m3 = st.columns(3)
    m1.metric("총 정산 청구액", f"{total_due:,}원", delta="예상 요금과 일치" if total_due == fare else f"차액 {total_due - fare:,}원")
    m2.metric("납부 완료 금액", f"{paid_sum:,}원")
    m3.metric("미납 잔액", f"{unpaid_sum:,}원")

    st.divider()
    st.markdown("**참여자별 정산 내역 및 납부 상태 전환**")
    is_party_leader = int(party["leader_id"]) == int(current_user["user_id"])
    if is_party_leader:
        st.caption("👑 이 파티의 방장 권한으로 모든 참여자의 납부 상태를 변경할 수 있습니다.")
    else:
        st.caption("본인의 납부 상태만 변경할 수 있습니다. (방장은 전체 참여자 납부 확인·변경 가능)")

    for row in settlements:
        is_paid = row["payment_status"] == "PAID"
        c1, c2, c3, c4, c5 = st.columns([2, 1.3, 1.5, 2.2, 1.8])
        with c1:
            me_tag = " (나)" if row["user_id"] == current_user["user_id"] else ""
            st.markdown(f"**{row['name']}{me_tag}** · {ROLE_LABELS.get(row['role'], row['role'])}")
            st.caption(f"학번 {row['student_no']}")
        with c2:
            st.markdown(f"**{int(row['amount_due']):,}원**")
        with c3:
            if is_paid:
                st.success(PAYMENT_LABELS["PAID"])
            else:
                st.warning(PAYMENT_LABELS["UNPAID"])
        with c4:
            paid_time = row["paid_at"].strftime("%Y-%m-%d %H:%M") if row["paid_at"] else "-"
            st.caption(f"납부시각: {paid_time}\n\n{row['note'] or ''}")
        with c5:
            is_me = int(row["user_id"]) == int(current_user["user_id"])
            can_toggle = is_me or is_party_leader
            if not can_toggle:
                st.caption("본인 또는 방장만 변경 가능")
            else:
                next_label = "미납으로 되돌리기" if is_paid else "납부 완료로 변경"
                btn_type = "secondary" if is_paid else "primary"
                if st.button(
                    next_label,
                    type=btn_type,
                    width="stretch",
                    key=f"toggle_pay_{row['settlement_id']}",
                ):
                    settlement_id = int(row["settlement_id"])
                    actor_user_id = int(current_user["user_id"])
                    target_name = str(row["name"])

                    def _toggle_payment(
                        sid: int = settlement_id,
                        actor_id: int = actor_user_id,
                        member_name: str = target_name,
                    ) -> str:
                        with get_connection() as conn:
                            with conn.cursor() as cur:
                                cur.execute(
                                    """
                                    SELECT s.payment_status, s.user_id, p.leader_id
                                      FROM Settlement s
                                      JOIN Party p ON p.party_id = s.party_id
                                     WHERE s.settlement_id = %s
                                       FOR UPDATE
                                    """,
                                    (sid,),
                                )
                                current = cur.fetchone()
                                if current is None:
                                    raise ValueError("존재하지 않는 정산 레코드입니다.")
                                if (
                                    int(current["user_id"]) != actor_id
                                    and int(current["leader_id"]) != actor_id
                                ):
                                    raise ValueError("본인 또는 파티 방장만 납부 상태를 변경할 수 있습니다.")
                                if current["payment_status"] == "PAID":
                                    cur.execute(
                                        "UPDATE Settlement SET payment_status = 'UNPAID', paid_at = NULL WHERE settlement_id = %s",
                                        (sid,),
                                    )
                                    return f"{member_name}님의 납부 상태를 '미납'으로 변경했습니다."
                                cur.execute(
                                    "UPDATE Settlement SET payment_status = 'PAID', paid_at = NOW() WHERE settlement_id = %s",
                                    (sid,),
                                )
                                return f"{member_name}님의 납부 상태를 '납부완료'로 변경했습니다."

                    run_db_action(_toggle_payment)


def render_trust_tab(current_user: dict[str, Any]) -> None:
    """탭 5: 자동 정산 신뢰도 현황 및 운행 완료 파티 원클릭 매너 체크를 렌더링합니다."""
    st.subheader("🤝 동승자 원클릭 매너 체크 (운행 완료 파티)")
    st.caption(
        "주관적인 별점·장문 후기 대신 운행 완료(`COMPLETED`)된 파티의 동승자에게 "
        "간편 매너 항목만 원클릭으로 체크할 수 있으며, 정산 완료율은 DB에서 자동 집계됩니다."
    )

    completed_parties = load_user_completed_parties(current_user["user_id"])
    if not completed_parties:
        st.info("운행 완료(`COMPLETED`)된 참여 파티가 없어 아직 매너 체크를 등록할 수 없습니다.")
    else:
        party_map = {p["party_id"]: p for p in completed_parties}
        selected_party_id = st.selectbox(
            "운행 완료된 파티 선택",
            options=list(party_map.keys()),
            format_func=lambda pid: (
                f"[#{pid}] {party_map[pid]['title']} "
                f"({party_map[pid]['origin_spot_name']} → {party_map[pid]['dest_spot_name']})"
            ),
            key="trust_party_select",
        )
        members = load_party_members(selected_party_id)
        candidates = [
            m
            for m in members
            if m["member_status"] == "JOINED" and m["user_id"] != current_user["user_id"]
        ]

        if not candidates:
            st.warning("선택한 파티에 본인을 제외한 참여 중(JOINED)인 동승자가 없습니다.")
        else:
            cand_map = {c["user_id"]: c for c in candidates}
            target_id = st.selectbox(
                "체크할 동승자 선택",
                options=list(cand_map.keys()),
                format_func=lambda uid: (
                    f"{cand_map[uid]['name']} "
                    f"({ROLE_LABELS.get(cand_map[uid]['role'], cand_map[uid]['role'])})"
                ),
                key="trust_target_select",
            )

            existing_tags = load_existing_manner_tags(
                selected_party_id,
                current_user["user_id"],
                int(target_id),
            )
            if existing_tags:
                checked_labels = ", ".join(
                    MANNER_TAG_LABELS[t] for t in MANNER_TAG_LABELS if t in existing_tags
                )
                st.success(f"이미 체크한 항목: {checked_labels}")

            remaining_tags = [t for t in MANNER_TAG_LABELS if t not in existing_tags]
            if not remaining_tags:
                st.info("해당 동승자에게 체크 가능한 모든 매너 항목을 이미 등록했습니다.")
            else:
                st.markdown("**추가로 체크할 매너 항목 선택 (원클릭 다중 선택)**")
                cols = st.columns(len(remaining_tags))
                selected_tags: list[str] = []
                for idx, tag in enumerate(remaining_tags):
                    with cols[idx]:
                        if st.checkbox(
                            MANNER_TAG_LABELS[tag],
                            key=f"mc_{selected_party_id}_{target_id}_{tag}",
                        ):
                            selected_tags.append(tag)

                if st.button(
                    "선택한 매너 체크 저장",
                    type="primary",
                    disabled=not selected_tags,
                    key=f"save_mc_{selected_party_id}_{target_id}",
                ):
                    tags_to_insert = list(selected_tags)

                    def _insert_manner_checks() -> str:
                        with get_connection() as conn:
                            with conn.cursor() as cur:
                                for tag_code in tags_to_insert:
                                    cur.execute(
                                        """
                                        INSERT INTO MannerCheck (
                                            party_id, checker_id, target_id, manner_tag
                                        ) VALUES (%s, %s, %s, %s)
                                        """,
                                        (
                                            selected_party_id,
                                            current_user["user_id"],
                                            int(target_id),
                                            tag_code,
                                        ),
                                    )
                        saved_names = ", ".join(MANNER_TAG_LABELS[t] for t in tags_to_insert)
                        return f"{cand_map[target_id]['name']}님에게 매너 체크({saved_names})를 등록했습니다."

                    run_db_action(_insert_manner_checks)

    st.divider()
    left_col, right_col = st.columns([1.3, 1.4])

    with left_col:
        st.markdown("**회원별 정산 신뢰도 및 매너 체크 현황**")
        users = load_users()
        trust_df = pd.DataFrame(
            [
                {
                    "이름": u["name"],
                    "학과": u["department"],
                    "정산 완료율": (
                        f"{(int(u['paid_settlements']) / int(u['total_settlements']) * 100):.0f}% "
                        f"({int(u['paid_settlements'])}/{int(u['total_settlements'])})"
                        if int(u["total_settlements"]) > 0
                        else "-"
                    ),
                    "⏰ 정시": int(u["on_time_cnt"]),
                    "💸 정산": int(u["fast_pay_cnt"]),
                    "😊 친절": int(u["kind_cnt"]),
                    "⚠️ 지각/노쇼": int(u["warn_cnt"]),
                }
                for u in users
            ]
        )
        st.dataframe(trust_df, width="stretch", hide_index=True)

    with right_col:
        st.markdown("**최근 매너 체크 기록**")
        checks = load_recent_manner_checks()
        if not checks:
            st.info("아직 등록된 매너 체크가 없습니다.")
        else:
            checks_df = pd.DataFrame(
                [
                    {
                        "파티": f"#{c['party_id']} {c['party_title']}",
                        "체크한 사람": c["checker_name"],
                        "대상자": c["target_name"],
                        "항목": MANNER_TAG_LABELS.get(c["manner_tag"], c["manner_tag"]),
                        "일시": c["created_at"].strftime("%Y-%m-%d %H:%M"),
                    }
                    for c in checks
                ]
            )
            st.dataframe(checks_df, width="stretch", hide_index=True)


def main() -> None:
    """Streamlit 애플리케이션 진입점."""
    st.set_page_config(
        page_title="캠퍼스 택시 동승 매칭 및 정산",
        page_icon="🚕",
        layout="wide",
    )

    st.title("🚕 대학 캠퍼스 택시 동승 매칭 및 정산 관리 시스템")
    st.caption("MySQL + PyMySQL 트랜잭션 기반 택시 동승 모집·참여·1/N 정산·신뢰 지표 관리")

    render_flash()

    try:
        users = load_users()
        spots = load_spots()
        buildings = load_campus_buildings()
        kpi = load_kpi_summary()
    except Exception as exc:
        st.error(format_mysql_error(exc))
        st.info("먼저 `python app/db_test.py`로 DB 연결과 테이블 상태를 점검해 주세요.")
        return

    if not users:
        st.sidebar.header("👤 현재 로그인 사용자")
        render_sidebar_user_registration(expanded=True)
        st.warning(
            "등록된 회원이 없습니다. 좌측 사이드바의 `➕ 신규 사용자 등록`에서 첫 회원을 등록하거나 "
            "`sql/02_seed.sql`을 실행해 주세요."
        )
        return

    current_user = render_sidebar(users)
    render_kpi_header(kpi)

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        [
            "📋 파티 목록 및 참여/탈퇴",
            "🙋 나의 파티",
            "➕ 새 파티 개설",
            "💰 1/N 정산 및 납부 관리",
            "🤝 신뢰 지표 및 매너 체크",
        ],
        key="main_tabs",
        on_change="rerun",
    )

    with tab1:
        if tab1.open:
            render_party_list_tab(current_user, spots, buildings)
    with tab2:
        if tab2.open:
            render_my_parties_tab(current_user)
    with tab3:
        if tab3.open:
            render_create_party_tab(current_user, spots, buildings)
    with tab4:
        if tab4.open:
            render_settlement_tab(current_user)
    with tab5:
        if tab5.open:
            render_trust_tab(current_user)


if __name__ == "__main__":
    main()
