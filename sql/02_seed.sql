-- ============================================================================
-- 대학 캠퍼스 택시 동승 매칭 및 정산 관리 시스템 (campus_carpool)
-- 02_seed.sql : 고려대학교 세종캠퍼스 5구역·주변 13거점 및 테스트용 초기 샘플 데이터
-- ----------------------------------------------------------------------------
-- 특징:
--   - 반복 실행해도 동일 상태가 유지되도록 자식 테이블부터 정리 후 재삽입합니다.
--   - 교내 5개 대표 승하차 거점(Spots 1~5)과 21개 교내 건물 자동 매핑(CampusBuilding),
--     주변 지역 13개 거점(Spots 6~18, 타지역 시계외 할증 구분 포함)을 적재합니다.
--   - 계좌 미등록 회원(NULL/NULL), 탈퇴 이력(LEFT), 1/N 나머지 원 단위 정산(21,001원 ÷ 3),
--     완료 파티 원클릭 매너 체크 등 핵심 테스트 케이스를 포함합니다.
-- ============================================================================

SET NAMES utf8mb4;

USE campus_carpool;

-- 멱등 실행을 위한 기존 데이터 정리 (외래키 역순 + Workbench Safe Updates 모드 대응)
DELETE FROM MannerCheck    WHERE check_id > 0;
DELETE FROM Settlement     WHERE settlement_id > 0;
DELETE FROM PartyMember    WHERE party_member_id > 0;
DELETE FROM Party          WHERE party_id > 0;
DELETE FROM CampusBuilding WHERE building_id > 0;
DELETE FROM Spots          WHERE spot_id > 0;
DELETE FROM Users          WHERE user_id > 0;

ALTER TABLE MannerCheck AUTO_INCREMENT = 1;
ALTER TABLE Settlement AUTO_INCREMENT = 1;
ALTER TABLE PartyMember AUTO_INCREMENT = 1;
ALTER TABLE Party AUTO_INCREMENT = 1;
ALTER TABLE CampusBuilding AUTO_INCREMENT = 1;
ALTER TABLE Spots AUTO_INCREMENT = 1;
ALTER TABLE Users AUTO_INCREMENT = 1;

START TRANSACTION;

-- 1. 회원 샘플 데이터 (6명: 계좌 등록 5명, 계좌 미등록 1명)
INSERT INTO Users (user_id, student_no, name, email, phone, department, bank_name, account_number) VALUES
    (1, '20220001', '김민수', 'minsu.kim@korea.ac.kr',   '010-1111-0001', '컴퓨터융합소프트웨어학과', '카카오뱅크', '3333-01-1234567'),
    (2, '20220002', '이서연', 'seoyeon.lee@korea.ac.kr', '010-1111-0002', '빅데이터사이언스학부',     '토스뱅크',   '1000-02-2345678'),
    (3, '20230015', '박지훈', 'jihun.park@korea.ac.kr',  '010-1111-0003', '글로벌경영전공',           '국민은행',   '123401-04-567890'),
    (4, '20230042', '최수빈', 'subin.choi@korea.ac.kr',  '010-1111-0004', '전자및정보공학과',         '신한은행',   '110-456-789012'),
    (5, '20240019', '정우진', 'woojin.jung@korea.ac.kr', '010-1111-0005', '공공사회·통일외교학부',   '우리은행',   '1002-789-012345'),
    (6, '20240088', '한유진', 'yujin.han@korea.ac.kr',   '010-1111-0006', '문화콘텐츠전공',           NULL,         NULL);

-- 2. 거점 마스터 데이터 (고려대 세종 교내 5개 구역 대표 거점 + 주변 지역 13개 = 총 18개)
INSERT INTO Spots (spot_id, spot_name, category, address, latitude, longitude, is_out_of_city, is_active) VALUES
    -- 교내 5개 구역 대표 택시 승하차 지점 (세종시 조치원읍 서창리)
    (1,  '고대세종 과기2관·학술정보원 뒤', 'CAMPUS',   '세종특별자치시 조치원읍 세종로 2511 (기숙사·과기2관 방면 도로)', 36.612200, 127.284800, 0, 1),
    (2,  '고대세종 농심국제관 앞',         'CAMPUS',   '세종특별자치시 조치원읍 세종로 2511 (농심국제관 앞 차도)',        36.610950, 127.285650, 0, 1),
    (3,  '고대세종 석원경상관 앞',         'CAMPUS',   '세종특별자치시 조치원읍 세종로 2511 (석원경상관 앞 로터리)',      36.610250, 127.286950, 0, 1),
    (4,  '고대세종 동문',                  'CAMPUS',   '세종특별자치시 조치원읍 세종로 2511 (동문·구정문 진입로)',      36.610450, 127.289100, 0, 1),
    (5,  '고대세종 정문',                  'CAMPUS',   '세종특별자치시 조치원읍 세종로 2511 (신정문 택시승강장)',         36.609550, 127.287950, 0, 1),

    -- 주변 지역 주요 거점 13개 (is_out_of_city = 1은 세종시 외곽 시계외 할증 대상)
    (6,  '조치원역',                       'STATION',  '세종특별자치시 조치원읍 으뜸길 215',                            36.604336, 127.295428, 0, 1),
    (7,  '오송역',                         'STATION',  '충청북도 청주시 흥덕구 오송읍 오송가락로 123',                  36.620792, 127.327800, 1, 1),
    (8,  '대전역',                         'STATION',  '대전광역시 동구 중앙로 215',                                    36.332300, 127.434112, 1, 1),
    (9,  '욱일아파트',                     'ETC',      '세종특별자치시 조치원읍 충현로 159',                            36.602800, 127.293100, 0, 1),
    (10, '홍익대학교 세종캠퍼스',          'CAMPUS',   '세종특별자치시 조치원읍 세종로 2639',                           36.621500, 127.289900, 0, 1),
    (11, '조치원 공영버스터미널',          'TERMINAL', '세종특별자치시 조치원읍 조치원로 54',                           36.601700, 127.302800, 0, 1),
    (12, '세종고속시외버스터미널',         'TERMINAL', '세종특별자치시 갈매로 37-12 (대평동)',                          36.467888, 127.273370, 0, 1),
    (13, '세종특별자치시청',               'ETC',      '세종특별자치시 한누리대로 2130 (보람동)',                       36.480000, 127.289000, 0, 1),
    (14, '세종 공동캠퍼스',                'CAMPUS',   '세종특별자치시 집현북로 109 (집현동)',                          36.501179, 127.330108, 0, 1),
    (15, '청주국제공항',                   'AIRPORT',  '충청북도 청주시 청원구 오창대로 980',                           36.716389, 127.498889, 1, 1),
    (16, '나성동 중심상업지구',            'ETC',      '세종특별자치시 나성동 어반아트리움 일대',                       36.488291, 127.259810, 0, 1),
    (17, '정부세종청사',                   'ETC',      '세종특별자치시 도움6로 11 (어진동)',                            36.504074, 127.249486, 0, 1),
    (18, '세종충남대학교병원',             'ETC',      '세종특별자치시 보듬7로 20 (도담동)',                            36.521617, 127.259736, 0, 1);

-- 2-1. 교내 21개 건물/지점 -> 5개 구역 대표 승하차 거점 자동 매핑
INSERT INTO CampusBuilding (building_id, building_name, zone_name, pickup_spot_id) VALUES
    -- 구역 1: 과기2관·학술정보원 뒤 (6개)
    (1,  '정의관',                 '과기2관·학술정보원 뒤', 1),
    (2,  '진리관',                 '과기2관·학술정보원 뒤', 1),
    (3,  '미래관',                 '과기2관·학술정보원 뒤', 1),
    (4,  '자유관',                 '과기2관·학술정보원 뒤', 1),
    (5,  '과학기술2관',            '과기2관·학술정보원 뒤', 1),
    (6,  '학술정보원',             '과기2관·학술정보원 뒤', 1),

    -- 구역 2: 농심국제관 앞 (5개)
    (7,  '과학기술1관',            '농심국제관 앞',         2),
    (8,  '약학대학연구실험동',     '농심국제관 앞',         2),
    (9,  '농심국제관',             '농심국제관 앞',         2),
    (10, '산학협력관',             '농심국제관 앞',         2),
    (11, '가속기ICT융합관',        '농심국제관 앞',         2),

    -- 구역 3: 석원경상관 앞 (6개)
    (12, '공공정책관(공공정책대학)', '석원경상관 앞',       3),
    (13, '행정관',                 '석원경상관 앞',         3),
    (14, '석원경상관',             '석원경상관 앞',         3),
    (15, '문화융합관',             '석원경상관 앞',         3),
    (16, '학생회관',               '석원경상관 앞',         3),
    (17, '학군단',                 '석원경상관 앞',         3),

    -- 구역 4: 동문 (3개)
    (18, '동문',                   '동문',                  4),
    (19, '체육과학관',             '동문',                  4),
    (20, '문화스포츠관',           '동문',                  4),

    -- 구역 5: 정문 (1개)
    (21, '정문',                   '정문',                  5);

-- 3. 파티 샘플 데이터 (고대 세종 실전 경로 4개: RECRUITING, FULL, COMPLETED, CANCELLED)
INSERT INTO Party (
    party_id, leader_id, origin_spot_id, dest_spot_id,
    title, departure_time, max_members, estimated_fare, party_status, memo
) VALUES
    (
        1, 1, 5, 7,
        '오전 수업 후 오송역 KTX 타러 가실 분 (2자리 남음)',
        '2026-12-01 12:10:00', 4, 9100, 'RECRUITING',
        '정문 택시승강장 표지판 앞에서 12시 5분까지 모여요.'
    ),
    (
        2, 2, 1, 16,
        '과기2관·학술정보원 뒤 -> 나성동 중심상업지구 저녁 택시',
        '2026-11-30 19:20:00', 3, 21001, 'FULL',
        '21,001원(운행 완료 후 1/N 정산 시 나머지 1원 방장 부담) 테스트 파티입니다.'
    ),
    (
        3, 3, 2, 6,
        '농심국제관 앞 -> 조치원역 기차 시간 맞춤 동승',
        '2026-11-27 18:00:00', 3, 4200, 'COMPLETED',
        '농심국제관 앞 차도에서 바로 탑승했습니다. 정산 확인 부탁드려요.'
    ),
    (
        4, 4, 16, 5,
        '나성동 -> 고대세종 정문 심야 복귀 택시 (일정 취소)',
        '2026-11-26 22:30:00', 4, 27200, 'CANCELLED',
        '탑승 인원 미달 및 일정 변경으로 취소되었습니다.'
    );

-- 4. 파티 참여자 샘플 데이터 (JOINED / LEFT 이력 포함)
--    03_logic.sql 트리거 설치 후에도 시드 재실행이 가능하도록 우회 플래그 사용
SET @bypass_party_status_trigger = 1;

INSERT INTO PartyMember (party_member_id, party_id, user_id, role, member_status, joined_at, left_at) VALUES
    -- 파티 1 (RECRUITING, 정원 4명 중 현재 2명 JOINED, 1명 LEFT)
    (1,  1, 1, 'LEADER', 'JOINED', '2026-11-28 09:00:00', NULL),
    (2,  1, 4, 'MEMBER', 'JOINED', '2026-11-28 09:15:00', NULL),
    (3,  1, 6, 'MEMBER', 'LEFT',   '2026-11-28 09:20:00', '2026-11-28 09:40:00'),

    -- 파티 2 (FULL, 정원 3명 중 3명 JOINED)
    (4,  2, 2, 'LEADER', 'JOINED', '2026-11-28 08:00:00', NULL),
    (5,  2, 1, 'MEMBER', 'JOINED', '2026-11-28 08:10:00', NULL),
    (6,  2, 5, 'MEMBER', 'JOINED', '2026-11-28 08:18:00', NULL),

    -- 파티 3 (COMPLETED, 정원 3명 중 3명 JOINED)
    (7,  3, 3, 'LEADER', 'JOINED', '2026-11-26 14:00:00', NULL),
    (8,  3, 2, 'MEMBER', 'JOINED', '2026-11-26 14:25:00', NULL),
    (9,  3, 6, 'MEMBER', 'JOINED', '2026-11-26 15:10:00', NULL),

    -- 파티 4 (CANCELLED, 방장 참여 후 파티 취소)
    (10, 4, 4, 'LEADER', 'JOINED', '2026-11-26 20:00:00', NULL);

SET @bypass_party_status_trigger = 0;

-- 5. 정산 샘플 데이터 (운행 완료된 COMPLETED 파티 전용 후정산 정책 반영)
INSERT INTO Settlement (settlement_id, party_id, user_id, amount_due, payment_status, paid_at, note) VALUES
    -- 파티 3 (COMPLETED, 4,200원 ÷ 3명 = 1,400원 균등 정산, PAID/UNPAID 혼합)
    (1, 3, 3, 1400, 'PAID',   '2026-11-27 19:00:00', '방장 정산 완료'),
    (2, 3, 2, 1400, 'PAID',   '2026-11-27 19:12:00', '토스 송금 완료'),
    (3, 3, 6, 1400, 'UNPAID', NULL,                  '입금 대기 중');

-- 6. 원클릭 매너 체크 샘플 데이터 (완료된 파티 3번 참여자 간 상호 체크)
INSERT INTO MannerCheck (check_id, party_id, checker_id, target_id, manner_tag) VALUES
    (1, 3, 2, 3, 'ON_TIME'),
    (2, 3, 2, 3, 'FAST_PAY'),
    (3, 3, 6, 3, 'ON_TIME'),
    (4, 3, 6, 3, 'KIND_MANNER'),
    (5, 3, 3, 2, 'ON_TIME'),
    (6, 3, 3, 2, 'FAST_PAY');

COMMIT;

-- ============================================================================
-- [MySQL Workbench 확인용 조회]
-- 스크립트 실행 후 하단 Result Grid 탭에서 적재 건수와 구역 매핑, 파티 현황을 확인합니다.
-- ============================================================================
SELECT 'Users'          AS 테이블명, COUNT(*) AS 레코드건수 FROM Users
UNION ALL
SELECT 'Spots'          AS 테이블명, COUNT(*) AS 레코드건수 FROM Spots
UNION ALL
SELECT 'CampusBuilding' AS 테이블명, COUNT(*) AS 레코드건수 FROM CampusBuilding
UNION ALL
SELECT 'Party'          AS 테이블명, COUNT(*) AS 레코드건수 FROM Party
UNION ALL
SELECT 'PartyMember'    AS 테이블명, COUNT(*) AS 레코드건수 FROM PartyMember
UNION ALL
SELECT 'Settlement'     AS 테이블명, COUNT(*) AS 레코드건수 FROM Settlement
UNION ALL
SELECT 'MannerCheck'    AS 테이블명, COUNT(*) AS 레코드건수 FROM MannerCheck;

SELECT cb.zone_name       AS 교내구역,
       s.spot_name        AS 대표승하차거점,
       COUNT(*)           AS 건물수,
       GROUP_CONCAT(cb.building_name ORDER BY cb.building_id SEPARATOR ', ') AS 소속건물목록
  FROM CampusBuilding cb
  JOIN Spots s ON s.spot_id = cb.pickup_spot_id
 GROUP BY cb.zone_name, s.spot_id, s.spot_name
 ORDER BY s.spot_id;

SELECT p.party_id        AS 파티ID,
       p.title           AS 파티제목,
       so.spot_name      AS 출발지,
       sd.spot_name      AS 도착지,
       p.party_status    AS 상태,
       COUNT(CASE WHEN pm.member_status = 'JOINED' THEN 1 END) AS 현재인원,
       p.max_members     AS 정원,
       p.estimated_fare  AS 예상요금
  FROM Party p
  JOIN Spots so ON so.spot_id = p.origin_spot_id
  JOIN Spots sd ON sd.spot_id = p.dest_spot_id
  LEFT JOIN PartyMember pm ON pm.party_id = p.party_id
 GROUP BY p.party_id, p.title, so.spot_name, sd.spot_name,
          p.party_status, p.max_members, p.estimated_fare
 ORDER BY p.party_id;
