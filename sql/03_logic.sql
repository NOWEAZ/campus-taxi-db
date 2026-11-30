-- ============================================================================
-- 대학 캠퍼스 택시 동승 매칭 및 정산 관리 시스템 (campus_carpool)
-- 03_logic.sql : 정원 초과 방지·요금 자동 산출 트리거,
--                1/N 정산·참여/탈퇴·요금산출 프로시저,
--                MySQL Workbench 멀티 탭 동시성(FOR UPDATE / 락 대기 / 데드락) 실습
-- ----------------------------------------------------------------------------
-- 실행 방법 (MySQL Workbench):
--   1. `01_schema.sql`과 `02_seed.sql`을 먼저 실행하세요.
--   2. 이 파일 상단~설치 확인 조회까지 전체 실행(Ctrl+Shift+Enter)하면
--      트리거 6개와 스토어드 프로시저 4개가 생성되고 Result Grid로 확인됩니다.
--   3. 하단의 /* ... */ 주석 블록은 Workbench 탭을 여러 개(T1, T2, T3) 열어
--      동시성, 락 대기, 데드락을 단계별로 실습할 때 복사해 실행하세요.
-- ============================================================================

SET NAMES utf8mb4;

USE campus_carpool;

-- 재실행 시 깔끔하게 교체되도록 기존 트리거/프로시저 제거
DROP TRIGGER IF EXISTS trg_party_before_insert_fare;
DROP TRIGGER IF EXISTS trg_party_member_before_insert;
DROP TRIGGER IF EXISTS trg_party_member_before_update;
DROP TRIGGER IF EXISTS trg_party_member_after_insert;
DROP TRIGGER IF EXISTS trg_party_member_after_update;
DROP TRIGGER IF EXISTS trg_manner_check_before_insert;

DROP PROCEDURE IF EXISTS sp_estimate_taxi_fare;
DROP PROCEDURE IF EXISTS sp_join_party;
DROP PROCEDURE IF EXISTS sp_leave_party;
DROP PROCEDURE IF EXISTS sp_settle_party;

DELIMITER $$

-- ============================================================================
-- 0. 좌표 기반 예상 택시 요금 자동 계산 트리거 (BEFORE INSERT ON Party)
--    - Party INSERT 시 estimated_fare = 0 으로 들어온 경우,
--      출발/도착 거점(Spots)의 위도·경도와 시계외 여부, departure_time(심야 22~04시)을 이용해
--      세종특별자치시 중형택시 기준으로 예상 요금을 자동 계산합니다.
--      * 기본요금 4,000원(1.5km) + 초과 97m당 100원 (도로 우회 보정 1.3배)
--      * 심야(22:00~03:59) +30%, 타지역(시계외) +20%
-- ============================================================================
CREATE TRIGGER trg_party_before_insert_fare
BEFORE INSERT ON Party
FOR EACH ROW
BEGIN
    DECLARE v_lat1           DECIMAL(9, 6);
    DECLARE v_lon1           DECIMAL(9, 6);
    DECLARE v_out1           TINYINT(1) DEFAULT 0;
    DECLARE v_lat2           DECIMAL(9, 6);
    DECLARE v_lon2           DECIMAL(9, 6);
    DECLARE v_out2           TINYINT(1) DEFAULT 0;
    DECLARE v_a              DOUBLE;
    DECLARE v_straight_km    DOUBLE;
    DECLARE v_road_km        DOUBLE;
    DECLARE v_extra_meters   DOUBLE;
    DECLARE v_base_fare      INT UNSIGNED;
    DECLARE v_hour           INT;
    DECLARE v_multiplier_pct INT UNSIGNED DEFAULT 100;
    DECLARE v_not_found      TINYINT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;

    IF NEW.estimated_fare = 0 THEN
        SET v_not_found = 0;
        SELECT latitude, longitude, is_out_of_city
          INTO v_lat1, v_lon1, v_out1
          FROM Spots
         WHERE spot_id = NEW.origin_spot_id;

        IF v_not_found = 1 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '존재하지 않는 출발 거점입니다.';
        END IF;

        SET v_not_found = 0;
        SELECT latitude, longitude, is_out_of_city
          INTO v_lat2, v_lon2, v_out2
          FROM Spots
         WHERE spot_id = NEW.dest_spot_id;

        IF v_not_found = 1 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '존재하지 않는 도착 거점입니다.';
        END IF;

        IF v_lat1 IS NULL OR v_lon1 IS NULL OR v_lat2 IS NULL OR v_lon2 IS NULL THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '출발 또는 도착 거점에 위도/경도 좌표가 없어 예상 요금을 자동 계산할 수 없습니다.';
        END IF;

        SET v_a = POW(SIN(RADIANS(v_lat2 - v_lat1) / 2), 2)
                + COS(RADIANS(v_lat1)) * COS(RADIANS(v_lat2))
                * POW(SIN(RADIANS(v_lon2 - v_lon1) / 2), 2);
        SET v_straight_km  = 2 * 6371.0 * ASIN(SQRT(LEAST(1.0, v_a)));
        SET v_road_km      = v_straight_km * 1.3;
        SET v_extra_meters = GREATEST(0.0, (v_road_km - 1.5) * 1000.0);
        SET v_base_fare    = 4000 + CEIL(v_extra_meters / 97.0) * 100;
        SET v_hour         = HOUR(NEW.departure_time);

        SET v_multiplier_pct = 100;
        IF v_hour >= 22 OR v_hour < 4 THEN
            SET v_multiplier_pct = v_multiplier_pct + 30;
        END IF;
        IF v_out1 = 1 OR v_out2 = 1 THEN
            SET v_multiplier_pct = v_multiplier_pct + 20;
        END IF;

        SET NEW.estimated_fare = FLOOR((v_base_fare * v_multiplier_pct + 5000) / 10000) * 100;
    END IF;
END$$

-- ============================================================================
-- 1. 정원(max_members) 초과 방지 및 파티 상태 자동 동기화 트리거
-- ============================================================================

-- 1-1. 신규 참여(INSERT) 전 정원 및 파티 상태 검증
CREATE TRIGGER trg_party_member_before_insert
BEFORE INSERT ON PartyMember
FOR EACH ROW
BEGIN
    DECLARE v_max_members TINYINT UNSIGNED;
    DECLARE v_party_status VARCHAR(20);
    DECLARE v_joined_count INT DEFAULT 0;

    IF NEW.member_status = 'JOINED' THEN
        SELECT max_members, party_status
          INTO v_max_members, v_party_status
          FROM Party
         WHERE party_id = NEW.party_id;

        IF IFNULL(@bypass_party_status_trigger, 0) = 0
           AND v_party_status IN ('COMPLETED', 'CANCELLED') THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '종료되었거나 취소된 파티에는 참여할 수 없습니다.';
        END IF;

        SELECT COUNT(*)
          INTO v_joined_count
          FROM PartyMember
         WHERE party_id = NEW.party_id
           AND member_status = 'JOINED';

        IF v_joined_count >= v_max_members THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '파티 정원(max_members)을 초과하여 참여할 수 없습니다.';
        END IF;
    END IF;
END$$

-- 1-2. 재참여(LEFT -> JOINED UPDATE) 전 정원 및 파티 상태 검증
CREATE TRIGGER trg_party_member_before_update
BEFORE UPDATE ON PartyMember
FOR EACH ROW
BEGIN
    DECLARE v_max_members TINYINT UNSIGNED;
    DECLARE v_party_status VARCHAR(20);
    DECLARE v_joined_count INT DEFAULT 0;

    IF OLD.member_status <> 'JOINED' AND NEW.member_status = 'JOINED' THEN
        SELECT max_members, party_status
          INTO v_max_members, v_party_status
          FROM Party
         WHERE party_id = NEW.party_id;

        IF IFNULL(@bypass_party_status_trigger, 0) = 0
           AND v_party_status IN ('COMPLETED', 'CANCELLED') THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '종료되었거나 취소된 파티에는 재참여할 수 없습니다.';
        END IF;

        SELECT COUNT(*)
          INTO v_joined_count
          FROM PartyMember
         WHERE party_id = NEW.party_id
           AND member_status = 'JOINED';

        IF v_joined_count >= v_max_members THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '파티 정원(max_members)을 초과하여 재참여할 수 없습니다.';
        END IF;
    END IF;
END$$

-- 1-3. 신규 참여 후 정원 도달 시 Party.party_status -> FULL 자동 전환
CREATE TRIGGER trg_party_member_after_insert
AFTER INSERT ON PartyMember
FOR EACH ROW
BEGIN
    DECLARE v_max_members TINYINT UNSIGNED;
    DECLARE v_party_status VARCHAR(20);
    DECLARE v_joined_count INT DEFAULT 0;

    IF NEW.member_status = 'JOINED' THEN
        SELECT max_members, party_status
          INTO v_max_members, v_party_status
          FROM Party
         WHERE party_id = NEW.party_id;

        IF v_party_status = 'RECRUITING' THEN
            SELECT COUNT(*)
              INTO v_joined_count
              FROM PartyMember
             WHERE party_id = NEW.party_id
               AND member_status = 'JOINED';

            IF v_joined_count >= v_max_members THEN
                UPDATE Party
                   SET party_status = 'FULL'
                 WHERE party_id = NEW.party_id;
            END IF;
        END IF;
    END IF;
END$$

-- 1-4. 참여/탈퇴 상태 변경 후 FULL <-> RECRUITING 자동 동기화
CREATE TRIGGER trg_party_member_after_update
AFTER UPDATE ON PartyMember
FOR EACH ROW
BEGIN
    DECLARE v_max_members TINYINT UNSIGNED;
    DECLARE v_party_status VARCHAR(20);
    DECLARE v_joined_count INT DEFAULT 0;

    IF OLD.member_status <> NEW.member_status THEN
        SELECT max_members, party_status
          INTO v_max_members, v_party_status
          FROM Party
         WHERE party_id = NEW.party_id;

        IF v_party_status IN ('RECRUITING', 'FULL') THEN
            SELECT COUNT(*)
              INTO v_joined_count
              FROM PartyMember
             WHERE party_id = NEW.party_id
               AND member_status = 'JOINED';

            IF v_joined_count >= v_max_members AND v_party_status <> 'FULL' THEN
                UPDATE Party
                   SET party_status = 'FULL'
                 WHERE party_id = NEW.party_id;
            ELSEIF v_joined_count < v_max_members AND v_party_status <> 'RECRUITING' THEN
                UPDATE Party
                   SET party_status = 'RECRUITING'
                 WHERE party_id = NEW.party_id;
            END IF;
        END IF;
    END IF;
END$$

-- ============================================================================
-- 2. 트랜잭션 기반 파티 참여 / 탈퇴 스토어드 프로시저 (SELECT ... FOR UPDATE)
-- ============================================================================

-- 2-1. 파티 참여 신청 프로시저 (동시 신청 시 행 잠금으로 정원 초과 방지)
CREATE PROCEDURE sp_join_party(
    IN p_party_id INT UNSIGNED,
    IN p_user_id  INT UNSIGNED
)
BEGIN
    DECLARE v_max_members    TINYINT UNSIGNED;
    DECLARE v_party_status   VARCHAR(20);
    DECLARE v_joined_count   INT DEFAULT 0;
    DECLARE v_user_exists    INT DEFAULT 0;
    DECLARE v_existing_pm_id INT UNSIGNED DEFAULT NULL;
    DECLARE v_existing_stat  VARCHAR(20) DEFAULT NULL;
    DECLARE v_not_found      TINYINT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    -- 회원 존재 여부 검증
    SELECT COUNT(*)
      INTO v_user_exists
      FROM Users
     WHERE user_id = p_user_id;

    IF v_user_exists = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 회원입니다.';
    END IF;

    -- 대상 파티 행에 배타적 락(X-Lock) 획득하여 동시 참여 요청 직렬화
    SET v_not_found = 0;
    SELECT max_members, party_status
      INTO v_max_members, v_party_status
      FROM Party
     WHERE party_id = p_party_id
       FOR UPDATE;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 파티입니다.';
    END IF;

    IF v_party_status IN ('COMPLETED', 'CANCELLED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '종료되었거나 취소된 파티에는 참여할 수 없습니다.';
    END IF;

    -- 기존 참여/탈퇴 이력 확인
    SET v_not_found = 0;
    SELECT party_member_id, member_status
      INTO v_existing_pm_id, v_existing_stat
      FROM PartyMember
     WHERE party_id = p_party_id
       AND user_id = p_user_id
       FOR UPDATE;

    IF v_not_found = 0 AND v_existing_stat = 'JOINED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '이미 해당 파티에 참여 중인 회원입니다.';
    END IF;

    -- 현재 참여 인원 수 잠금 확인
    SELECT COUNT(*)
      INTO v_joined_count
      FROM PartyMember
     WHERE party_id = p_party_id
       AND member_status = 'JOINED'
       FOR UPDATE;

    IF v_joined_count >= v_max_members THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '파티 정원(max_members)을 초과하여 참여할 수 없습니다.';
    END IF;

    IF v_existing_pm_id IS NOT NULL THEN
        UPDATE PartyMember
           SET member_status = 'JOINED',
               joined_at     = NOW(),
               left_at       = NULL
         WHERE party_member_id = v_existing_pm_id;
    ELSE
        INSERT INTO PartyMember (
            party_id, user_id, role, member_status, joined_at, left_at
        ) VALUES (
            p_party_id, p_user_id, 'MEMBER', 'JOINED', NOW(), NULL
        );
    END IF;

    COMMIT;

    -- Workbench Result Grid 확인용 결과 반환
    SELECT p.party_id     AS 파티ID,
           p.title        AS 파티제목,
           p.party_status AS 파티상태,
           p.max_members  AS 정원,
           COUNT(CASE WHEN pm.member_status = 'JOINED' THEN 1 END) AS 현재인원
      FROM Party p
      LEFT JOIN PartyMember pm ON pm.party_id = p.party_id
     WHERE p.party_id = p_party_id
     GROUP BY p.party_id, p.title, p.party_status, p.max_members;
END$$

-- 2-2. 파티 탈퇴 프로시저 (방장 탈퇴 차단 + 미납 정산 정리)
CREATE PROCEDURE sp_leave_party(
    IN p_party_id INT UNSIGNED,
    IN p_user_id  INT UNSIGNED
)
BEGIN
    DECLARE v_leader_id     INT UNSIGNED;
    DECLARE v_party_status  VARCHAR(20);
    DECLARE v_pm_id         INT UNSIGNED DEFAULT NULL;
    DECLARE v_member_status VARCHAR(20) DEFAULT NULL;
    DECLARE v_not_found     TINYINT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SET v_not_found = 0;
    SELECT leader_id, party_status
      INTO v_leader_id, v_party_status
      FROM Party
     WHERE party_id = p_party_id
       FOR UPDATE;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 파티입니다.';
    END IF;

    IF v_leader_id = p_user_id THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '방장은 파티에서 탈퇴할 수 없습니다. 파티 취소를 이용해 주세요.';
    END IF;

    IF v_party_status IN ('COMPLETED', 'CANCELLED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '종료되었거나 취소된 파티에서는 탈퇴할 수 없습니다.';
    END IF;

    SET v_not_found = 0;
    SELECT party_member_id, member_status
      INTO v_pm_id, v_member_status
      FROM PartyMember
     WHERE party_id = p_party_id
       AND user_id = p_user_id
       FOR UPDATE;

    IF v_not_found = 1 OR v_member_status <> 'JOINED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '현재 해당 파티에 참여 중인 회원이 아닙니다.';
    END IF;

    UPDATE PartyMember
       SET member_status = 'LEFT',
           left_at       = NOW()
     WHERE party_member_id = v_pm_id;

    -- 탈퇴한 회원의 미납(UNPAID) 정산 청구 건은 정리
    DELETE FROM Settlement
     WHERE settlement_id > 0
       AND party_id = p_party_id
       AND user_id = p_user_id
       AND payment_status = 'UNPAID';

    COMMIT;

    -- Workbench Result Grid 확인용 결과 반환
    SELECT p.party_id     AS 파티ID,
           p.title        AS 파티제목,
           p.party_status AS 파티상태,
           p.max_members  AS 정원,
           COUNT(CASE WHEN pm.member_status = 'JOINED' THEN 1 END) AS 현재인원
      FROM Party p
      LEFT JOIN PartyMember pm ON pm.party_id = p.party_id
     WHERE p.party_id = p_party_id
     GROUP BY p.party_id, p.title, p.party_status, p.max_members;
END$$

-- ============================================================================
-- 3. 1/N 정산 생성 및 갱신 스토어드 프로시저
-- ----------------------------------------------------------------------------
-- 나머지 원 단위 처리 규칙:
--   - 총 예상 요금(estimated_fare)을 현재 JOINED 인원 수(N)로 나눈 몫을
--     기본 분담금(v_base_amount = estimated_fare DIV N)으로 책정합니다.
--   - 나누어 떨어지지 않는 나머지 금액(v_remainder = MOD(estimated_fare, N), 1 ~ N-1원)은
--     파티 방장(leader_id)이 JOINED 상태이면 방장에게, 예외적으로 방장이 없으면
--     가장 먼저 참여한 JOINED 멤버 1인에게 합산하여
--     SUM(amount_due) = estimated_fare가 1원 오차 없이 일치하도록 보장합니다.
--   - 이미 납부 완료(PAID)된 정산 레코드가 있는 경우, 금액/비고는 최신 1/N 기준으로
--     갱신하되 기존 payment_status='PAID'와 paid_at은 보존합니다.
-- ============================================================================
CREATE PROCEDURE sp_settle_party(
    IN p_party_id INT UNSIGNED
)
BEGIN
    -- 1) 로컬 변수 선언 (MySQL 규칙: 변수 -> 커서 -> 핸들러 순서 준수)
    DECLARE v_leader_id                INT UNSIGNED;
    DECLARE v_estimated_fare           INT UNSIGNED;
    DECLARE v_party_status             VARCHAR(20);
    DECLARE v_member_count             INT DEFAULT 0;
    DECLARE v_base_amount              INT UNSIGNED DEFAULT 0;
    DECLARE v_remainder                INT UNSIGNED DEFAULT 0;
    DECLARE v_remainder_target_user_id INT UNSIGNED DEFAULT NULL;
    DECLARE v_cur_user_id              INT UNSIGNED;
    DECLARE v_cur_role                 VARCHAR(20);
    DECLARE v_amount                   INT UNSIGNED;
    DECLARE v_note                     VARCHAR(150);
    DECLARE v_not_found                TINYINT DEFAULT 0;

    -- 2) 커서 선언
    DECLARE cur_members CURSOR FOR
        SELECT user_id, role
          FROM PartyMember
         WHERE party_id = p_party_id
           AND member_status = 'JOINED'
         ORDER BY party_member_id ASC;

    -- 3) 핸들러 선언
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    -- 파티 행 잠금 및 유효성 검증
    SET v_not_found = 0;
    SELECT leader_id, estimated_fare, party_status
      INTO v_leader_id, v_estimated_fare, v_party_status
      FROM Party
     WHERE party_id = p_party_id
       FOR UPDATE;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 파티입니다.';
    END IF;

    IF v_party_status <> 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '운행 완료(COMPLETED)된 파티만 1/N 정산을 생성할 수 있습니다.';
    END IF;

    -- 현재 JOINED 멤버 행 잠금 및 인원 수 계산
    SELECT COUNT(*)
      INTO v_member_count
      FROM PartyMember
     WHERE party_id = p_party_id
       AND member_status = 'JOINED'
       FOR UPDATE;

    IF v_member_count = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '현재 참여 중인 인원이 없어 1/N 정산을 생성할 수 없습니다.';
    END IF;

    -- 1/N 몫과 나머지 계산
    SET v_base_amount = v_estimated_fare DIV v_member_count;
    SET v_remainder   = MOD(v_estimated_fare, v_member_count);

    -- 나머지 원 단위 부담 대상자 결정 (방장 우선, 없으면 최선참 멤버)
    SET v_not_found = 0;
    SELECT user_id
      INTO v_remainder_target_user_id
      FROM PartyMember
     WHERE party_id = p_party_id
       AND member_status = 'JOINED'
     ORDER BY (user_id = v_leader_id) DESC, party_member_id ASC
     LIMIT 1;

    -- 이미 탈퇴(LEFT)한 회원의 미납(UNPAID) 정산 내역은 정리
    DELETE s
      FROM Settlement s
      JOIN PartyMember pm
        ON pm.party_id = s.party_id
       AND pm.user_id = s.user_id
     WHERE s.settlement_id > 0
       AND s.party_id = p_party_id
       AND pm.member_status = 'LEFT'
       AND s.payment_status = 'UNPAID';

    -- 참여 중인 모든 멤버에 대해 정산 레코드 생성 또는 금액 갱신
    OPEN cur_members;

    read_loop: LOOP
        SET v_not_found = 0;
        FETCH cur_members INTO v_cur_user_id, v_cur_role;

        IF v_not_found = 1 THEN
            LEAVE read_loop;
        END IF;

        IF v_remainder > 0 AND v_cur_user_id = v_remainder_target_user_id THEN
            SET v_amount = v_base_amount + v_remainder;
            SET v_note   = CONCAT('1/N 정산 (기본 ', FORMAT(v_base_amount, 0),
                                  '원 + 나머지 ', v_remainder, '원 부담)');
        ELSE
            SET v_amount = v_base_amount;
            SET v_note   = CONCAT('1/N 정산 (', v_member_count, '인 균등 분할)');
        END IF;

        INSERT INTO Settlement (
            party_id, user_id, amount_due, payment_status, paid_at, note
        ) VALUES (
            p_party_id, v_cur_user_id, v_amount, 'UNPAID', NULL, v_note
        )
        ON DUPLICATE KEY UPDATE
            amount_due = v_amount,
            note       = v_note;
    END LOOP;

    CLOSE cur_members;

    COMMIT;

    -- Workbench Result Grid 확인용 정산 명세 및 총합 검증 결과 반환
    SELECT s.settlement_id                       AS 정산ID,
           s.party_id                            AS 파티ID,
           u.user_id                             AS 회원ID,
           u.name                                AS 이름,
           pm.role                               AS 역할,
           s.amount_due                          AS 청구금액,
           s.payment_status                      AS 납부상태,
           s.paid_at                             AS 납부일시,
           s.note                                AS 비고,
           p.estimated_fare                      AS 파티예상요금,
           SUM(s.amount_due) OVER ()             AS 정산합계검증
      FROM Settlement s
      JOIN Party p       ON p.party_id = s.party_id
      JOIN Users u       ON u.user_id = s.user_id
      JOIN PartyMember pm
        ON pm.party_id = s.party_id
       AND pm.user_id = s.user_id
     WHERE s.party_id = p_party_id
     ORDER BY (pm.role = 'LEADER') DESC, pm.party_member_id ASC;
END$$

-- ============================================================================
-- 4. 좌표 기반 예상 택시 요금 조회 스토어드 프로시저 (세종시 중형택시 기준)
--    예: CALL sp_estimate_taxi_fare(5, 7, '2026-12-01 23:00:00');
-- ============================================================================
CREATE PROCEDURE sp_estimate_taxi_fare(
    IN p_origin_spot_id INT UNSIGNED,
    IN p_dest_spot_id   INT UNSIGNED,
    IN p_departure_time DATETIME
)
BEGIN
    DECLARE v_origin_name    VARCHAR(80);
    DECLARE v_dest_name      VARCHAR(80);
    DECLARE v_lat1           DECIMAL(9, 6);
    DECLARE v_lon1           DECIMAL(9, 6);
    DECLARE v_out1           TINYINT(1) DEFAULT 0;
    DECLARE v_lat2           DECIMAL(9, 6);
    DECLARE v_lon2           DECIMAL(9, 6);
    DECLARE v_out2           TINYINT(1) DEFAULT 0;
    DECLARE v_a              DOUBLE;
    DECLARE v_straight_km    DOUBLE;
    DECLARE v_road_km        DOUBLE;
    DECLARE v_extra_meters   DOUBLE;
    DECLARE v_base_fare      INT UNSIGNED;
    DECLARE v_hour           INT;
    DECLARE v_is_night       TINYINT DEFAULT 0;
    DECLARE v_is_out_of_city TINYINT DEFAULT 0;
    DECLARE v_multiplier_pct INT UNSIGNED DEFAULT 100;
    DECLARE v_estimated_fare INT UNSIGNED;
    DECLARE v_not_found      TINYINT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;

    IF p_origin_spot_id = p_dest_spot_id THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '출발 거점과 도착 거점은 서로 달라야 합니다.';
    END IF;

    SET v_not_found = 0;
    SELECT spot_name, latitude, longitude, is_out_of_city
      INTO v_origin_name, v_lat1, v_lon1, v_out1
      FROM Spots
     WHERE spot_id = p_origin_spot_id;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 출발 거점입니다.';
    END IF;

    SET v_not_found = 0;
    SELECT spot_name, latitude, longitude, is_out_of_city
      INTO v_dest_name, v_lat2, v_lon2, v_out2
      FROM Spots
     WHERE spot_id = p_dest_spot_id;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 도착 거점입니다.';
    END IF;

    IF v_lat1 IS NULL OR v_lon1 IS NULL OR v_lat2 IS NULL OR v_lon2 IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '출발 또는 도착 거점에 위도/경도 좌표가 없어 예상 요금을 계산할 수 없습니다.';
    END IF;

    SET v_a = POW(SIN(RADIANS(v_lat2 - v_lat1) / 2), 2)
            + COS(RADIANS(v_lat1)) * COS(RADIANS(v_lat2))
            * POW(SIN(RADIANS(v_lon2 - v_lon1) / 2), 2);
    SET v_straight_km  = 2 * 6371.0 * ASIN(SQRT(LEAST(1.0, v_a)));
    SET v_road_km      = v_straight_km * 1.3;
    SET v_extra_meters = GREATEST(0.0, (v_road_km - 1.5) * 1000.0);
    SET v_base_fare    = 4000 + CEIL(v_extra_meters / 97.0) * 100;
    SET v_hour         = HOUR(p_departure_time);

    SET v_is_night       = IF(v_hour >= 22 OR v_hour < 4, 1, 0);
    SET v_is_out_of_city = IF(v_out1 = 1 OR v_out2 = 1, 1, 0);
    SET v_multiplier_pct = 100 + IF(v_is_night = 1, 30, 0) + IF(v_is_out_of_city = 1, 20, 0);
    SET v_estimated_fare = FLOOR((v_base_fare * v_multiplier_pct + 5000) / 10000) * 100;

    SELECT v_origin_name                                   AS 출발지,
           v_dest_name                                     AS 도착지,
           ROUND(v_straight_km, 2)                         AS 직선거리_km,
           ROUND(v_road_km, 2)                             AS 예상도로거리_km,
           IF(v_is_night = 1, '심야(+30%)', '일반 주간')   AS 심야구분,
           IF(v_is_out_of_city = 1, '시계외(+20%)', '세종시 내') AS 시계외구분,
           CONCAT('+', v_multiplier_pct - 100, '%')        AS 총할증률,
           v_estimated_fare                                AS 자동산출예상요금;
END$$

-- ============================================================================
-- 5. 운행 완료(COMPLETED) 파티 전용 매너 체크 검증 트리거
-- ============================================================================
CREATE TRIGGER trg_manner_check_before_insert
BEFORE INSERT ON MannerCheck
FOR EACH ROW
BEGIN
    DECLARE v_party_status VARCHAR(20);
    DECLARE v_not_found    TINYINT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;

    SELECT party_status
      INTO v_party_status
      FROM Party
     WHERE party_id = NEW.party_id;

    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '존재하지 않는 파티입니다.';
    END IF;

    IF v_party_status <> 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '운행 완료(COMPLETED)된 파티에서만 매너 체크를 등록할 수 있습니다.';
    END IF;
END$$

DELIMITER ;

-- ============================================================================
-- [MySQL Workbench 확인용 조회]
-- 스크립트 전체 실행 후 Result Grid에서 트리거 6개와 프로시저 4개 생성 여부를 확인합니다.
-- ============================================================================
SELECT TRIGGER_NAME       AS 트리거명,
       EVENT_OBJECT_TABLE AS 대상테이블,
       ACTION_TIMING      AS 실행시점,
       EVENT_MANIPULATION AS 이벤트
  FROM information_schema.TRIGGERS
 WHERE TRIGGER_SCHEMA = 'campus_carpool'
 ORDER BY TRIGGER_NAME;

SELECT ROUTINE_NAME AS 프로시저명,
       ROUTINE_TYPE AS 유형,
       CREATED      AS 생성일시
  FROM information_schema.ROUTINES
 WHERE ROUTINE_SCHEMA = 'campus_carpool'
 ORDER BY ROUTINE_NAME;


/* ============================================================================
 * [MySQL Workbench 멀티 탭 동시성 / 락 대기 / 데드락 실습 시나리오]
 * ----------------------------------------------------------------------------
 * 사용법: 아래 시나리오의 각 블록(주석 제외)을 Workbench 쿼리 탭(T1, T2, T3)에
 *         나누어 붙여넣고, 안내된 순서대로 번갈아 실행(Ctrl+Enter)해 보세요.
 *         (각 탭에서 실행 전 `USE campus_carpool;`를 한 번 실행하세요.)
 * ============================================================================

-------------------------------------------------------------------------------
시나리오 1. 동시 참여 시 SELECT ... FOR UPDATE 락 대기 및 정원 초과 방지 관찰
  - 전제: 파티 1번(max_members = 4, 현재 JOINED = 2명: user 1, 4) -> 남은 자리 2자리
  - 실험: T1이 먼저 user 2를 참여시키고, T2가 user 3, T1(또는 별도 요청)이 정원을
          초과하게 만드는 대신, 파티 정원을 3명으로 가정하거나 user 2 + user 3을
          순차로 넣어 4번째 자리를 두고 경합시켜 봅니다.
          여기서는 가장 직관적인 확인을 위해:
          1) T1에서 user 2를 참여시켜 3/4명 상태로 만든 뒤 아직 COMMIT하지 않음(락 보유)
          2) T2에서 user 3과 user 5의 참여를 시도 -> T1의 X-Lock 때문에 대기(Waiting)!
          3) T3에서 락 대기 현황 조회 -> T1(보유) vs T2(대기) 실시간 확인!
-------------------------------------------------------------------------------

-- [Step 1] T1 탭에서 실행 (파티 1번 행 잠금 + 3번째 멤버 user 2 추가, 아직 COMMIT 안 함)
USE campus_carpool;
START TRANSACTION;
SELECT party_id, max_members, party_status
  FROM Party
 WHERE party_id = 1
   FOR UPDATE;

INSERT INTO PartyMember (party_id, user_id, role, member_status, joined_at, left_at)
VALUES (1, 2, 'MEMBER', 'JOINED', NOW(), NULL);
-- (아직 COMMIT 하지 말고 T2로 이동하세요!)


-- [Step 2] T2 탭에서 실행 (같은 파티 1번에 4번째 자리(user 3) + 5번째 자리(user 5) 동시 신청 시뮬레이션)
-- 실행하면 T1이 COMMIT할 때까지 Output 창이 'Running...' 상태로 대기합니다!
USE campus_carpool;
START TRANSACTION;
SELECT party_id, max_members, party_status
  FROM Party
 WHERE party_id = 1
   FOR UPDATE;
-- (T1이 COMMIT하기 전까지는 위 SELECT ... FOR UPDATE에서 락 대기 상태가 됩니다!)


-- [Step 3] T3(관찰용) 탭에서 실행 (현재 InnoDB 락 및 대기 관계 확인)
SELECT r.trx_id              AS 대기트랜잭션ID,
       r.trx_mysql_thread_id AS 대기세션ID,
       r.trx_query           AS 대기중쿼리,
       b.trx_id              AS 점유트랜잭션ID,
       b.trx_mysql_thread_id AS 점유세션ID,
       b.trx_started         AS 점유시작시각
  FROM performance_schema.data_lock_waits w
  JOIN information_schema.INNODB_TRX r ON r.trx_id = w.REQUESTING_ENGINE_TRANSACTION_ID
  JOIN information_schema.INNODB_TRX b ON b.trx_id = w.BLOCKING_ENGINE_TRANSACTION_ID;


-- [Step 4] T1 탭으로 돌아가 4번째 정원(user 3)까지 채우고 COMMIT 실행
            INSERT INTO PartyMember (party_id, user_id, role, member_status, joined_at, left_at)
            VALUES (1, 3, 'MEMBER', 'JOINED', NOW(), NULL);
            COMMIT;
-- 이제 파티 1번은 4/4명(FULL)이 되며, 동시에 대기 중이던 T2의 SELECT ... FOR UPDATE가 풀립니다!


-- [Step 5] T2 탭에서 이어서 user 5 참여 시도 (Result Grid / Output 에러 확인)
INSERT INTO PartyMember (party_id, user_id, role, member_status, joined_at, left_at)
VALUES (1, 5, 'MEMBER', 'JOINED', NOW(), NULL);
-- 예상 결과: Output 창에 Error Code: 1644. 파티 정원(max_members)을 초과하여 참여할 수 없습니다.
ROLLBACK;


-- [Step 6] T1 탭에서 시나리오 1 테스트 데이터 원복 (원래 2명 상태로 복구)
DELETE FROM PartyMember WHERE party_member_id > 0 AND party_id = 1 AND user_id IN (2, 3);
SELECT party_id, party_status FROM Party WHERE party_id = 1;


-------------------------------------------------------------------------------
시나리오 2. 요금 확정·운행 완료와 1/N 정산(sp_settle_party) 동시 실행 시 정합성 보장
  - 실험: T1이 파티 1번을 운행 완료(COMPLETED) 처리하며 최종 요금을 10,000원으로 확정하고
          아직 COMMIT하지 않은 상태에서 T2가 CALL sp_settle_party(1)을 호출하면,
          T1 커밋 전까지 안전하게 대기한 뒤 최신 확정 요금(10,000원) 기준으로 정산을 계산합니다.
-------------------------------------------------------------------------------

-- [Step 1] T1 탭에서 실행 (요금 확정 + 운행 완료 후 COMMIT 전 대기)
USE campus_carpool;
START TRANSACTION;
SELECT party_id, estimated_fare, party_status FROM Party WHERE party_id = 1 FOR UPDATE;
UPDATE Party
   SET estimated_fare = 10000,
       party_status   = 'COMPLETED'
 WHERE party_id = 1;
-- (COMMIT 하지 말고 T2로 이동!)


-- [Step 2] T2 탭에서 실행 (T1의 X-Lock 때문에 프로시저 내부 SELECT ... FOR UPDATE에서 대기)
USE campus_carpool;
CALL sp_settle_party(1);


-- [Step 3] T1 탭에서 COMMIT 실행 -> 즉시 T2 프로시저가 깨어나 10,000원 기준(5,000원 x 2명) 정산 출력!
COMMIT;


-- [Step 4] 테스트 후 파티 1번 원복 (모집중 상태, 예상 요금 9,100원, 미납 정산 삭제)
DELETE FROM Settlement WHERE settlement_id > 0 AND party_id = 1;
UPDATE Party
   SET estimated_fare = 9100,
       party_status   = 'RECRUITING'
 WHERE party_id = 1;


-------------------------------------------------------------------------------
시나리오 3. 교차 행 잠금 데드락(Error 1213) 재현 및 해결 패턴 실습
  - 원인: T1은 파티 1 -> 파티 2 순서로 락을 요청하고,
          T2는 파티 2 -> 파티 1 순서로 반대 방향으로 락을 요청할 때 순환 대기 발생!
-------------------------------------------------------------------------------

-- [Step 1] T1 탭에서 실행 (파티 1번 잠금 획득)
USE campus_carpool;
START TRANSACTION;
SELECT party_id, title FROM Party WHERE party_id = 1 FOR UPDATE;


-- [Step 2] T2 탭에서 실행 (파티 2번 잠금 획득)
USE campus_carpool;
START TRANSACTION;
SELECT party_id, title FROM Party WHERE party_id = 2 FOR UPDATE;


-- [Step 3] T1 탭에서 실행 (파티 2번 잠금 요청 -> T2가 잡고 있어 대기 상태 진입)
SELECT party_id, title FROM Party WHERE party_id = 2 FOR UPDATE;


-- [Step 4] T2 탭에서 실행 (파티 1번 잠금 요청 -> 데드락 감지!)
SELECT party_id, title FROM Party WHERE party_id = 1 FOR UPDATE;
-- 예상 결과:
--   InnoDB가 즉시 데드락을 감지하여 한쪽 트랜잭션을 희생(Victim)시키고 아래 오류를 반환합니다:
--   Error Code: 1213. Deadlock found when trying to get lock; try restarting transaction
--   동시에 대기 중이던 T1의 쿼리는 성공적으로 완료됩니다!


-- [Step 5] T1, T2 탭 모두 정리 (열린 트랜잭션 종료 및 데드락 로그 확인)
ROLLBACK; -- T1과 T2 양쪽 탭에서 각각 실행
SHOW ENGINE INNODB STATUS; -- LATEST DETECTED DEADLOCK 섹션에서 원인 확인 가능


-- [해결 패턴] 두 트랜잭션 모두 항상 PK 오름차순(ORDER BY party_id ASC)으로 잠그면 데드락이 발생하지 않습니다!
START TRANSACTION;
SELECT party_id, title
  FROM Party
 WHERE party_id IN (1, 2)
 ORDER BY party_id ASC
   FOR UPDATE;
COMMIT;

============================================================================ */
