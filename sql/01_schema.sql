-- ============================================================================
-- 대학 캠퍼스 택시 동승 매칭 및 정산 관리 시스템 (campus_carpool)
-- 01_schema.sql : 데이터베이스 및 6개 핵심 테이블(PK, FK, UNIQUE, CHECK) 정의
-- ----------------------------------------------------------------------------
-- 설계 원칙:
--   1. 제3정규형(3NF) 및 BCNF 준수:
--      - 현재 참여 인원 수(current_members) 같은 파생 속성을 Party에 중복 저장하지 않고
--        PartyMember 집계로 일관성을 보장합니다.
--      - 거점 정보(Spots)와 사용자 정보(Users)를 분리해 이행적 함수 종속을 제거했습니다.
--   2. 무결성 제약조건:
--      - 개체/도메인/참조 무결성을 위해 PK, FK, UNIQUE, CHECK, NOT NULL을 명시합니다.
--      - MySQL 8.0 CHECK 제약조건과 FK 참조 동작 충돌(Error 3823)을 방지하기 위해
--        CHECK에 참여하는 FK 컬럼은 ON UPDATE RESTRICT ON DELETE RESTRICT를 사용합니다.
-- ============================================================================

SET NAMES utf8mb4;

CREATE DATABASE IF NOT EXISTS campus_carpool
    DEFAULT CHARACTER SET utf8mb4
    DEFAULT COLLATE utf8mb4_unicode_ci;

USE campus_carpool;

-- 재실행(초기화) 시 참조 무결성 오류를 막기 위해 자식 테이블부터 역순 삭제
DROP TABLE IF EXISTS MannerCheck;
DROP TABLE IF EXISTS Review;
DROP TABLE IF EXISTS Settlement;
DROP TABLE IF EXISTS PartyMember;
DROP TABLE IF EXISTS Party;
DROP TABLE IF EXISTS CampusBuilding;
DROP TABLE IF EXISTS Spots;
DROP TABLE IF EXISTS Users;

-- ----------------------------------------------------------------------------
-- 1. Users : 캠퍼스 회원(학생/교직원) 기본 정보 및 정산 수령 계좌
-- ----------------------------------------------------------------------------
CREATE TABLE Users (
    user_id        INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '회원 고유 ID (PK)',
    student_no     VARCHAR(20)  NOT NULL COMMENT '학번 또는 교번 (고유)',
    name           VARCHAR(50)  NOT NULL COMMENT '회원 실명',
    email          VARCHAR(100) NOT NULL COMMENT '학교/개인 이메일 (고유)',
    phone          VARCHAR(20)  NOT NULL COMMENT '연락처 (고유)',
    department     VARCHAR(60)  NOT NULL COMMENT '소속 학과/부서',
    bank_name      VARCHAR(30)  NULL COMMENT '정산 계좌 은행명',
    account_number VARCHAR(50)  NULL COMMENT '정산 계좌 번호',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '가입 일시',

    CONSTRAINT pk_users PRIMARY KEY (user_id),
    CONSTRAINT uq_users_student_no UNIQUE (student_no),
    CONSTRAINT uq_users_email UNIQUE (email),
    CONSTRAINT uq_users_phone UNIQUE (phone),
    CONSTRAINT chk_users_student_no_len CHECK (CHAR_LENGTH(TRIM(student_no)) >= 4),
    CONSTRAINT chk_users_name_len CHECK (CHAR_LENGTH(TRIM(name)) >= 1),
    CONSTRAINT chk_users_email_format CHECK (email LIKE '%@%.%'),
    CONSTRAINT chk_users_bank_pair CHECK (
        (bank_name IS NULL AND account_number IS NULL)
        OR (bank_name IS NOT NULL AND account_number IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='캠퍼스 택시 동승 이용 회원 정보';

-- ----------------------------------------------------------------------------
-- 2. Spots : 캠퍼스 구역 대표 승하차 지점 및 주변 지역 거점 마스터 테이블
-- ----------------------------------------------------------------------------
CREATE TABLE Spots (
    spot_id        INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '거점 고유 ID (PK)',
    spot_name      VARCHAR(80)   NOT NULL COMMENT '거점 명칭 (고유)',
    category       ENUM('CAMPUS', 'STATION', 'TERMINAL', 'AIRPORT', 'ETC')
                                 NOT NULL DEFAULT 'CAMPUS' COMMENT '거점 유형',
    address        VARCHAR(200)  NOT NULL COMMENT '상세 위치 또는 도로명 주소',
    latitude       DECIMAL(9, 6) NULL COMMENT '위도 (-90 ~ 90)',
    longitude      DECIMAL(9, 6) NULL COMMENT '경도 (-180 ~ 180)',
    is_out_of_city TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '세종시 외곽 타지역 여부 (1: 시계외 할증 대상, 0: 세종시 내)',
    is_active      TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '사용 가능 여부 (1: 활성, 0: 비활성)',
    created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '등록 일시',

    CONSTRAINT pk_spots PRIMARY KEY (spot_id),
    CONSTRAINT uq_spots_name UNIQUE (spot_name),
    CONSTRAINT chk_spots_name_len CHECK (CHAR_LENGTH(TRIM(spot_name)) >= 1),
    CONSTRAINT chk_spots_latitude CHECK (latitude IS NULL OR (latitude BETWEEN -90.000000 AND 90.000000)),
    CONSTRAINT chk_spots_longitude CHECK (longitude IS NULL OR (longitude BETWEEN -180.000000 AND 180.000000)),
    CONSTRAINT chk_spots_out_of_city CHECK (is_out_of_city IN (0, 1)),
    CONSTRAINT chk_spots_active CHECK (is_active IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='출발지 및 도착지 대표 거점 마스터';

-- ----------------------------------------------------------------------------
-- 2-1. CampusBuilding : 교내 세부 건물/지점 -> 구역 대표 승하차 거점 자동 매핑
--      - 사용자가 세부 건물(예: 정의관, 학술정보원)을 선택해도 구역별 대표
--        택시 승하차 지점(pickup_spot_id)으로 자동 매칭되어 합승 분산을 방지합니다.
-- ----------------------------------------------------------------------------
CREATE TABLE CampusBuilding (
    building_id    INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '교내 건물 고유 ID (PK)',
    building_name  VARCHAR(80)  NOT NULL COMMENT '교내 건물/지점 명칭 (고유)',
    zone_name      VARCHAR(60)  NOT NULL COMMENT '소속 교내 구역명',
    pickup_spot_id INT UNSIGNED NOT NULL COMMENT '자동 매칭되는 구역 대표 거점 ID (FK)',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '등록 일시',

    CONSTRAINT pk_campus_building PRIMARY KEY (building_id),
    CONSTRAINT uq_campus_building_name UNIQUE (building_name),
    CONSTRAINT fk_cb_pickup_spot FOREIGN KEY (pickup_spot_id)
        REFERENCES Spots (spot_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_cb_name_len CHECK (CHAR_LENGTH(TRIM(building_name)) >= 1),
    CONSTRAINT chk_cb_zone_len CHECK (CHAR_LENGTH(TRIM(zone_name)) >= 1),

    INDEX idx_cb_pickup_spot (pickup_spot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='교내 건물별 구역 대표 택시 승하차 거점 매핑';

-- ----------------------------------------------------------------------------
-- 3. Party : 택시 동승 모집 파티 정보
-- ----------------------------------------------------------------------------
CREATE TABLE Party (
    party_id       INT UNSIGNED     NOT NULL AUTO_INCREMENT COMMENT '파티 고유 ID (PK)',
    leader_id      INT UNSIGNED     NOT NULL COMMENT '파티 개설자(방장) 회원 ID',
    origin_spot_id INT UNSIGNED     NOT NULL COMMENT '출발 거점 ID',
    dest_spot_id   INT UNSIGNED     NOT NULL COMMENT '도착 거점 ID',
    title          VARCHAR(100)     NOT NULL COMMENT '모집 게시글 제목',
    departure_time DATETIME         NOT NULL COMMENT '출발 예정 일시',
    max_members    TINYINT UNSIGNED NOT NULL DEFAULT 4 COMMENT '최대 탑승 정원 (2~8명)',
    estimated_fare INT UNSIGNED     NOT NULL COMMENT '예상 총 요금 (원)',
    party_status   ENUM('RECRUITING', 'FULL', 'COMPLETED', 'CANCELLED')
                                    NOT NULL DEFAULT 'RECRUITING' COMMENT '파티 진행 상태',
    memo           VARCHAR(300)     NULL COMMENT '탑승 위치 안내 등 메모',
    created_at     DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '생성 일시',
    updated_at     DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '수정 일시',

    CONSTRAINT pk_party PRIMARY KEY (party_id),
    CONSTRAINT fk_party_leader FOREIGN KEY (leader_id)
        REFERENCES Users (user_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_party_origin_spot FOREIGN KEY (origin_spot_id)
        REFERENCES Spots (spot_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_party_dest_spot FOREIGN KEY (dest_spot_id)
        REFERENCES Spots (spot_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_party_distinct_spots CHECK (origin_spot_id <> dest_spot_id),
    CONSTRAINT chk_party_max_members CHECK (max_members BETWEEN 2 AND 8),
    CONSTRAINT chk_party_estimated_fare CHECK (estimated_fare >= 0),
    CONSTRAINT chk_party_title_len CHECK (CHAR_LENGTH(TRIM(title)) >= 1),

    INDEX idx_party_filter (party_status, origin_spot_id, dest_spot_id, departure_time),
    INDEX idx_party_leader (leader_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='택시 동승 모집 파티';

-- ----------------------------------------------------------------------------
-- 4. PartyMember : 파티별 참여자 및 참여/탈퇴 상태 (M:N 해소 테이블)
-- ----------------------------------------------------------------------------
CREATE TABLE PartyMember (
    party_member_id INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '파티 멤버십 고유 ID (PK)',
    party_id        INT UNSIGNED NOT NULL COMMENT '파티 ID',
    user_id         INT UNSIGNED NOT NULL COMMENT '참여 회원 ID',
    role            ENUM('LEADER', 'MEMBER')
                                 NOT NULL DEFAULT 'MEMBER' COMMENT '파티 내 역할',
    member_status   ENUM('JOINED', 'LEFT')
                                 NOT NULL DEFAULT 'JOINED' COMMENT '참여 상태',
    joined_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '참여 일시',
    left_at         DATETIME     NULL COMMENT '탈퇴 일시 (LEFT 상태일 때 필수)',

    CONSTRAINT pk_party_member PRIMARY KEY (party_member_id),
    CONSTRAINT uq_party_member UNIQUE (party_id, user_id),
    CONSTRAINT fk_pm_party FOREIGN KEY (party_id)
        REFERENCES Party (party_id)
        ON UPDATE RESTRICT ON DELETE CASCADE,
    CONSTRAINT fk_pm_user FOREIGN KEY (user_id)
        REFERENCES Users (user_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_pm_left_consistency CHECK (
        (member_status = 'JOINED' AND left_at IS NULL)
        OR (member_status = 'LEFT' AND left_at IS NOT NULL)
    ),

    INDEX idx_pm_party_status (party_id, member_status),
    INDEX idx_pm_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='파티 참여자 명단 및 상태';

-- ----------------------------------------------------------------------------
-- 5. Settlement : 파티별 1/N 정산 내역 및 납부 상태
--    - (party_id, user_id)가 PartyMember를 복합 FK로 참조하여
--      실제 해당 파티 멤버에 대해서만 정산 레코드가 생성되도록 보장합니다.
-- ----------------------------------------------------------------------------
CREATE TABLE Settlement (
    settlement_id  INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '정산 내역 고유 ID (PK)',
    party_id       INT UNSIGNED NOT NULL COMMENT '파티 ID',
    user_id        INT UNSIGNED NOT NULL COMMENT '납부 대상 회원 ID',
    amount_due     INT UNSIGNED NOT NULL COMMENT '1/N 정산 청구 금액 (원)',
    payment_status ENUM('UNPAID', 'PAID')
                                NOT NULL DEFAULT 'UNPAID' COMMENT '납부 상태',
    paid_at        DATETIME     NULL COMMENT '납부 완료 일시 (PAID 상태일 때 필수)',
    note           VARCHAR(150) NULL COMMENT '정산 비고 (나머지 원 단위 분담 내역 등)',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '정산 생성 일시',
    updated_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '수정 일시',

    CONSTRAINT pk_settlement PRIMARY KEY (settlement_id),
    CONSTRAINT uq_settlement_party_user UNIQUE (party_id, user_id),
    CONSTRAINT fk_settlement_party_member FOREIGN KEY (party_id, user_id)
        REFERENCES PartyMember (party_id, user_id)
        ON UPDATE RESTRICT ON DELETE CASCADE,
    CONSTRAINT chk_settlement_amount CHECK (amount_due >= 0),
    CONSTRAINT chk_settlement_paid_consistency CHECK (
        (payment_status = 'UNPAID' AND paid_at IS NULL)
        OR (payment_status = 'PAID' AND paid_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='파티별 1/N 정산 및 납부 현황';

-- ----------------------------------------------------------------------------
-- 6. MannerCheck : 운행 완료 후 동승자 간 원클릭 매너 태그 체크
--    - checker_id, target_id 모두 동일 파티(party_id) 소속 멤버만 가능하도록
--      복합 FK를 설정하고 자기 자신 체크를 CHECK로 차단합니다.
-- ----------------------------------------------------------------------------
CREATE TABLE MannerCheck (
    check_id   INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '매너 체크 고유 ID (PK)',
    party_id   INT UNSIGNED NOT NULL COMMENT '파티 ID',
    checker_id INT UNSIGNED NOT NULL COMMENT '체크 작성자 회원 ID',
    target_id  INT UNSIGNED NOT NULL COMMENT '대상 동승자 회원 ID',
    manner_tag ENUM('ON_TIME', 'FAST_PAY', 'KIND_MANNER', 'LATE_OR_NOSHOW')
                            NOT NULL COMMENT '매너 태그 (정시도착/빠른정산/친절/지각·노쇼)',
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '등록 일시',

    CONSTRAINT pk_manner_check PRIMARY KEY (check_id),
    CONSTRAINT uq_manner_check_once UNIQUE (party_id, checker_id, target_id, manner_tag),
    CONSTRAINT fk_mc_checker FOREIGN KEY (party_id, checker_id)
        REFERENCES PartyMember (party_id, user_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_mc_target FOREIGN KEY (party_id, target_id)
        REFERENCES PartyMember (party_id, user_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_mc_no_self CHECK (checker_id <> target_id),

    INDEX idx_mc_target (target_id, manner_tag)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='운행 완료 동승자 원클릭 매너 체크';

-- ============================================================================
-- [MySQL Workbench 확인용 조회]
-- 스크립트 전체 실행(Ctrl+Shift+Enter) 후 하단 Result Grid에서 테이블과 제약조건을 확인합니다.
-- ============================================================================
SELECT TABLE_NAME       AS 테이블명,
       ENGINE           AS 스토리지엔진,
       TABLE_COLLATION  AS 문자정렬규칙,
       TABLE_COMMENT    AS 설명
  FROM information_schema.TABLES
 WHERE TABLE_SCHEMA = 'campus_carpool'
 ORDER BY TABLE_NAME;

SELECT TABLE_NAME      AS 테이블명,
       CONSTRAINT_TYPE AS 제약조건유형,
       COUNT(*)        AS 개수
  FROM information_schema.TABLE_CONSTRAINTS
 WHERE TABLE_SCHEMA = 'campus_carpool'
 GROUP BY TABLE_NAME, CONSTRAINT_TYPE
 ORDER BY TABLE_NAME, CONSTRAINT_TYPE;
