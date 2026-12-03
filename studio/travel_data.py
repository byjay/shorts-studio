"""여행 영상 팩토리 정적 카탈로그 — 도시 50 · 제주 해안도로 25 · 해외 관광지 44.

좌표는 소수 4자리(약 11 m)다. `validate()` 가 이상치(중복 키·범위 밖·랜드마크 60 km 초과)를
돌려주므로 테스트와 배치 생성 전에 반드시 확인한다.

    python3 -m studio.travel_data      # 검증 결과 출력
"""
from __future__ import annotations

import math

# key, 이름, 영문, ISO2, region, lat, lng, IATA, 공항명, 공항lat, 공항lng, 랜드마크, lat, lng, tags
_CITY_ROWS = [
    ("busan", "부산", "Busan", "KR", "domestic", 35.1796, 129.0756, "PUS", "김해국제공항", 35.1795, 128.9382,
     "광안대교", 35.1466, 129.1286, "coast,city,food"),
    ("jeju", "제주", "Jeju", "KR", "domestic", 33.4996, 126.5312, "CJU", "제주국제공항", 33.5069, 126.4931,
     "성산일출봉", 33.4586, 126.9425, "island,beach,nature"),
    ("seoul", "서울", "Seoul", "KR", "domestic", 37.5665, 126.9780, "GMP", "김포국제공항", 37.5580, 126.7944,
     "남산서울타워", 37.5512, 126.9882, "city,history,shopping"),
    ("incheon", "인천", "Incheon", "KR", "domestic", 37.4563, 126.7052, "ICN", "인천국제공항", 37.4602, 126.4407,
     "송도 센트럴파크", 37.3925, 126.6390, "city,coast"),
    ("gyeongju", "경주", "Gyeongju", "KR", "domestic", 35.8562, 129.2247, "KPO", "포항경주공항", 35.9878, 129.4200,
     "불국사", 35.7900, 129.3320, "history,nature"),
    ("gangneung", "강릉", "Gangneung", "KR", "domestic", 37.7519, 128.8761, "KAG", "강릉공항", 37.7536, 128.9439,
     "경포대", 37.8055, 128.9080, "coast,beach,food"),
    ("yeosu", "여수", "Yeosu", "KR", "domestic", 34.7604, 127.6622, "RSU", "여수공항", 34.8423, 127.6167,
     "돌산대교", 34.7407, 127.7520, "coast,night,island"),
    ("daegu", "대구", "Daegu", "KR", "domestic", 35.8714, 128.6014, "TAE", "대구국제공항", 35.8941, 128.6589,
     "동성로", 35.8700, 128.5960, "city,food"),
    ("daejeon", "대전", "Daejeon", "KR", "domestic", 36.3504, 127.3845, "CJJ", "청주국제공항", 36.7166, 127.4990,
     "엑스포과학공원", 36.3745, 127.3760, "city,nature"),
    ("gwangju", "광주", "Gwangju", "KR", "domestic", 35.1595, 126.8526, "KWJ", "광주공항", 35.1232, 126.8056,
     "무등산", 35.1340, 126.9880, "city,mountain,food"),
    ("tokyo", "도쿄", "Tokyo", "JP", "asia", 35.6762, 139.6503, "HND", "하네다공항", 35.5494, 139.7798,
     "도쿄타워", 35.6586, 139.7454, "city,shopping,food"),
    ("osaka", "오사카", "Osaka", "JP", "asia", 34.6937, 135.5023, "KIX", "간사이국제공항", 34.4347, 135.2440,
     "오사카성", 34.6873, 135.5262, "city,food,shopping"),
    ("fukuoka", "후쿠오카", "Fukuoka", "JP", "asia", 33.5904, 130.4017, "FUK", "후쿠오카공항", 33.5859, 130.4506,
     "후쿠오카타워", 33.5934, 130.4017, "city,food,coast"),
    ("sapporo", "삿포로", "Sapporo", "JP", "asia", 43.0618, 141.3545, "CTS", "신치토세공항", 42.7752, 141.6923,
     "오도리공원", 43.0606, 141.3477, "winter,city,food"),
    ("okinawa", "오키나와", "Okinawa", "JP", "asia", 26.2124, 127.6809, "OKA", "나하공항", 26.1958, 127.6459,
     "슈리성", 26.2170, 127.7192, "beach,island,history"),
    ("shanghai", "상하이", "Shanghai", "CN", "asia", 31.2304, 121.4737, "PVG", "푸둥국제공항", 31.1443, 121.8083,
     "동방명주", 31.2397, 121.4998, "city,shopping,night"),
    ("beijing", "베이징", "Beijing", "CN", "asia", 39.9042, 116.4074, "PEK", "서우두공항", 40.0799, 116.6031,
     "자금성", 39.9163, 116.3972, "history,city"),
    ("hongkong", "홍콩", "Hong Kong", "HK", "asia", 22.3193, 114.1694, "HKG", "홍콩국제공항", 22.3080, 113.9185,
     "빅토리아피크", 22.2759, 114.1455, "city,night,shopping"),
    ("taipei", "타이베이", "Taipei", "TW", "asia", 25.0330, 121.5654, "TPE", "타오위안공항", 25.0777, 121.2328,
     "타이베이101", 25.0339, 121.5645, "city,food,night"),
    ("bangkok", "방콕", "Bangkok", "TH", "asia", 13.7563, 100.5018, "BKK", "수완나품공항", 13.6900, 100.7501,
     "왓아룬", 13.7437, 100.4889, "city,food,night"),
    ("chiangmai", "치앙마이", "Chiang Mai", "TH", "asia", 18.7883, 98.9853, "CNX", "치앙마이공항", 18.7669, 98.9626,
     "도이수텝", 18.8048, 98.9219, "nature,history,food"),
    ("singapore", "싱가포르", "Singapore", "SG", "asia", 1.3521, 103.8198, "SIN", "창이공항", 1.3644, 103.9915,
     "마리나베이샌즈", 1.2834, 103.8607, "city,night,shopping"),
    ("danang", "다낭", "Da Nang", "VN", "asia", 16.0544, 108.2022, "DAD", "다낭공항", 16.0439, 108.1994,
     "용다리", 16.0614, 108.2274, "beach,city,food"),
    ("hanoi", "하노이", "Hanoi", "VN", "asia", 21.0278, 105.8342, "HAN", "노이바이공항", 21.2212, 105.8072,
     "호안끼엠호", 21.0287, 105.8524, "history,city,food"),
    ("bali", "발리", "Bali", "ID", "asia", -8.4095, 115.1889, "DPS", "응우라라이공항", -8.7482, 115.1672,
     "울루와투", -8.8291, 115.0849, "beach,island,nature"),
    ("cebu", "세부", "Cebu", "PH", "asia", 10.3157, 123.8854, "CEB", "막탄세부공항", 10.3075, 123.9794,
     "마젤란십자가", 10.2936, 123.9020, "beach,island,resort"),
    ("manila", "마닐라", "Manila", "PH", "asia", 14.5995, 120.9842, "MNL", "니노이아키노공항", 14.5086, 121.0198,
     "인트라무로스", 14.5896, 120.9750, "city,history,food"),
    ("kualalumpur", "쿠알라룸푸르", "Kuala Lumpur", "MY", "asia", 3.1390, 101.6869, "KUL", "쿠알라룸푸르공항", 2.7456, 101.7099,
     "페트로나스타워", 3.1579, 101.7116, "city,shopping,food"),
    ("sydney", "시드니", "Sydney", "AU", "oceania", -33.8688, 151.2093, "SYD", "시드니공항", -33.9399, 151.1753,
     "오페라하우스", -33.8568, 151.2153, "coast,city,beach"),
    ("melbourne", "멜버른", "Melbourne", "AU", "oceania", -37.8136, 144.9631, "MEL", "멜버른공항", -37.6690, 144.8410,
     "플린더스역", -37.8183, 144.9671, "city,coast,food"),
    ("london", "런던", "London", "GB", "europe", 51.5074, -0.1278, "LHR", "히스로공항", 51.4700, -0.4543,
     "빅벤", 51.5007, -0.1246, "city,history,shopping"),
    ("paris", "파리", "Paris", "FR", "europe", 48.8566, 2.3522, "CDG", "샤를드골공항", 49.0097, 2.5479,
     "에펠탑", 48.8584, 2.2945, "city,history,art"),
    ("rome", "로마", "Rome", "IT", "europe", 41.9028, 12.4964, "FCO", "피우미치노공항", 41.8003, 12.2389,
     "콜로세움", 41.8902, 12.4922, "history,city,food"),
    ("barcelona", "바르셀로나", "Barcelona", "ES", "europe", 41.3874, 2.1686, "BCN", "엘프라트공항", 41.2974, 2.0833,
     "사그라다파밀리아", 41.4036, 2.1744, "city,coast,art"),
    ("zurich", "취리히", "Zurich", "CH", "europe", 47.3769, 8.5417, "ZRH", "취리히공항", 47.4647, 8.5492,
     "취리히호", 47.3667, 8.5500, "nature,city,mountain"),
    ("prague", "프라하", "Prague", "CZ", "europe", 50.0755, 14.4378, "PRG", "바츨라프하벨공항", 50.1008, 14.2600,
     "카를교", 50.0865, 14.4114, "history,city"),
    ("vienna", "비엔나", "Vienna", "AT", "europe", 48.2082, 16.3738, "VIE", "비엔나공항", 48.1103, 16.5697,
     "성슈테판대성당", 48.2085, 16.3731, "history,city,art"),
    ("amsterdam", "암스테르담", "Amsterdam", "NL", "europe", 52.3676, 4.9041, "AMS", "스키폴공항", 52.3105, 4.7683,
     "담광장", 52.3731, 4.8926, "city,coast"),
    ("istanbul", "이스탄불", "Istanbul", "TR", "europe", 41.0082, 28.9784, "IST", "이스탄불공항", 41.2753, 28.7519,
     "아야소피아", 41.0086, 28.9802, "history,city,food"),
    ("dubai", "두바이", "Dubai", "AE", "middle_east", 25.2048, 55.2708, "DXB", "두바이공항", 25.2532, 55.3657,
     "부르즈할리파", 25.1972, 55.2744, "city,shopping,desert"),
    ("newyork", "뉴욕", "New York", "US", "americas", 40.7128, -74.0060, "JFK", "존에프케네디공항", 40.6413, -73.7781,
     "엠파이어스테이트빌딩", 40.7484, -73.9857, "city,shopping,art"),
    ("la", "로스앤젤레스", "Los Angeles", "US", "americas", 34.0522, -118.2437, "LAX", "LA공항", 33.9416, -118.4085,
     "그리피스천문대", 34.1184, -118.3004, "city,coast,film"),
    ("sf", "샌프란시스코", "San Francisco", "US", "americas", 37.7749, -122.4194, "SFO", "SFO공항", 37.6213, -122.3790,
     "금문교", 37.8199, -122.4783, "city,coast"),
    ("hawaii", "하와이", "Hawaii", "US", "americas", 21.3069, -157.8583, "HNL", "호놀룰루공항", 21.3245, -157.9251,
     "와이키키", 21.2767, -157.8272, "beach,island,resort"),
    ("vancouver", "밴쿠버", "Vancouver", "CA", "americas", 49.2827, -123.1207, "YVR", "밴쿠버공항", 49.1967, -123.1815,
     "스탠리파크", 49.3017, -123.1417, "nature,city,coast"),
    ("toronto", "토론토", "Toronto", "CA", "americas", 43.6532, -79.3832, "YYZ", "피어슨공항", 43.6777, -79.6248,
     "CN타워", 43.6426, -79.3871, "city,coast"),
    ("cairo", "카이로", "Cairo", "EG", "africa", 30.0444, 31.2357, "CAI", "카이로공항", 30.1219, 31.4056,
     "기자피라미드", 29.9792, 31.1342, "history,desert"),
    ("rio", "리우데자네이루", "Rio de Janeiro", "BR", "americas", -22.9068, -43.1729, "GIG", "갈레앙공항", -22.8100, -43.2506,
     "구세주상", -22.9519, -43.2105, "beach,city,nature"),
    ("capetown", "케이프타운", "Cape Town", "ZA", "africa", -33.9249, 18.4241, "CPT", "케이프타운공항", -33.9648, 18.6017,
     "테이블마운틴", -33.9628, 18.4098, "nature,coast,wine"),
    ("reykjavik", "레이캬비크", "Reykjavik", "IS", "europe", 64.1466, -21.9426, "KEF", "켈라비크공항", 63.9850, -22.6056,
     "할그림스키르캬", 64.1417, -21.9266, "nature,winter"),
]

#: 도시별 대표 스팟(상공·지상 컷) — 없으면 랜드마크를 쓴다.
_CITY_SPOTS = {
    "busan": [("해운대 해수욕장", 35.1587, 129.1604, "coast"), ("광안리", 35.1532, 129.1186, "coast"),
              ("감천문화마을", 35.0975, 129.0106, "city")],
    "jeju": [("함덕해수욕장", 33.5432, 126.6688, "beach"), ("월정리해변", 33.5562, 126.7934, "beach"),
             ("협재해수욕장", 33.3934, 126.2397, "beach")],
    "seoul": [("경복궁", 37.5796, 126.9770, "history"), ("명동", 37.5636, 126.9822, "city"),
              ("한강공원", 37.5186, 126.9248, "nature")],
    "tokyo": [("시부야 스크램블", 35.6595, 139.7005, "city"), ("도쿄 스카이트리", 35.7101, 139.8107, "city")],
    "osaka": [("도톤보리", 34.6687, 135.5013, "city"), ("유니버설시티", 34.6654, 135.4323, "resort")],
    "paris": [("루브르박물관", 48.8606, 2.3376, "art"), ("몽마르트르", 48.8867, 2.3431, "city")],
    "london": [("타워브리지", 51.5055, -0.0754, "city"), ("하이드파크", 51.5073, -0.1657, "nature")],
    "newyork": [("타임스스퀘어", 40.7580, -73.9855, "city"), ("센트럴파크", 40.7829, -73.9654, "nature")],
    "hawaii": [("와이키키해변", 21.2767, -157.8272, "beach"), ("다이아몬드헤드", 21.2619, -157.8048, "nature")],
}


def _city(row) -> dict:
    (key, ko, en, cc, region, lat, lng, iata, airport, alat, alng, land, llat, llng, tags) = row
    spots = [{"name": n, "lat": a, "lng": b, "kind": k} for n, a, b, k in _CITY_SPOTS.get(key, [])
             or [(land, llat, llng, "landmark")]]
    return {
        "key": key, "name_ko": ko, "name_en": en, "country": cc, "region": region,
        "lat": lat, "lng": lng,
        "airport": {"iata": iata, "name": airport, "lat": alat, "lng": alng},
        "landmark": {"name": land, "lat": llat, "lng": llng},
        "spots": spots,
        "tags": [t for t in tags.split(",") if t],
    }


CITIES: dict[str, dict] = {row[0]: _city(row) for row in _CITY_ROWS}
CITY_KEYS = [row[0] for row in _CITY_ROWS]

#: 제주 해안도로 — 시계방향(제주시 → 애월 → 서귀포 → 성산 → 제주시)
JEJU_COAST = [
    {"name": "이호테우해변", "lat": 33.4975, "lng": 126.4497, "kind": "beach", "note": "말등대와 노을"},
    {"name": "도두봉", "lat": 33.5065, "lng": 126.4746, "kind": "nature", "note": "비행기가 내려앉는 뷰"},
    {"name": "용담해안도로", "lat": 33.5155, "lng": 126.5005, "kind": "coast", "note": "제주시 바다 산책"},
    {"name": "한담해변", "lat": 33.4623, "lng": 126.3105, "kind": "coast", "note": "에메랄드빛 산책로"},
    {"name": "곽지해수욕장", "lat": 33.4512, "lng": 126.3055, "kind": "beach", "note": "서쪽의 긴 백사장"},
    {"name": "금능으뜸원해변", "lat": 33.3912, "lng": 126.2355, "kind": "beach", "note": "비양도가 보이는 뷰"},
    {"name": "협재해수욕장", "lat": 33.3934, "lng": 126.2397, "kind": "beach", "note": "투명한 물빛"},
    {"name": "수월봉", "lat": 33.2957, "lng": 126.1620, "kind": "nature", "note": "지질트레일의 정점"},
    {"name": "신창풍차해안도로", "lat": 33.3364, "lng": 126.1730, "kind": "coast", "note": "풍차와 바다"},
    {"name": "모슬포항", "lat": 33.2201, "lng": 126.2520, "kind": "city", "note": "남쪽 항구의 아침"},
    {"name": "송악산", "lat": 33.2078, "lng": 126.2890, "kind": "nature", "note": "형제섬이 보이는 능선"},
    {"name": "사계해변", "lat": 33.2372, "lng": 126.3120, "kind": "beach", "note": "현무암과 백사장"},
    {"name": "용머리해안", "lat": 33.2335, "lng": 126.3122, "kind": "nature", "note": "자연이 빚은 조각"},
    {"name": "산방산", "lat": 33.2445, "lng": 126.3125, "kind": "mountain", "note": "웅장한 암벽"},
    {"name": "대포주상절리", "lat": 33.2385, "lng": 126.4250, "kind": "nature", "note": "육각 돌기둥"},
    {"name": "중문색달해변", "lat": 33.2450, "lng": 126.4110, "kind": "beach", "note": "서퍼들의 성지"},
    {"name": "예래생태공원", "lat": 33.2458, "lng": 126.3980, "kind": "nature", "note": "숲길 산책"},
    {"name": "새연교", "lat": 33.2455, "lng": 126.5615, "kind": "city", "note": "서귀포 야경"},
    {"name": "정방폭포", "lat": 33.2435, "lng": 126.5710, "kind": "nature", "note": "바다로 떨어지는 폭포"},
    {"name": "표선해비치해변", "lat": 33.3245, "lng": 126.8350, "kind": "beach", "note": "드넓은 백사장"},
    {"name": "신산포구", "lat": 33.3680, "lng": 126.8950, "kind": "coast", "note": "조용한 어촌"},
    {"name": "성산일출봉", "lat": 33.4586, "lng": 126.9425, "kind": "nature", "note": "제주의 상징"},
    {"name": "광치기해변", "lat": 33.4560, "lng": 126.9240, "kind": "beach", "note": "일출봉 뷰 포인트"},
    {"name": "김녕해수욕장", "lat": 33.5590, "lng": 126.7550, "kind": "beach", "note": "푸른 바다"},
    {"name": "세화해변", "lat": 33.5250, "lng": 126.8340, "kind": "beach", "note": "당근밭과 바다"},
    {"name": "함덕해수욕장", "lat": 33.5432, "lng": 126.6688, "kind": "beach", "note": "제주 최고의 해변"},
]

#: 한국인이 많이 찾는 해외 관광지 — 100곳까지 같은 형식으로 늘리면 된다.
_ATTR_ROWS = [
    ("fuji", "후지산", "JP", "tokyo", 35.3606, 138.7274, "mountain,nature", "도쿄 근교 당일치기"),
    ("fushimi", "후시미이나리", "JP", "osaka", 34.9671, 135.7727, "history,photo", "주홍빛 토리이"),
    ("nara", "나라공원", "JP", "osaka", 34.6851, 135.8430, "nature,history", "사슴과 대불"),
    ("hakone", "하코네", "JP", "tokyo", 35.2324, 139.1069, "nature,onsen", "온천과 호수"),
    ("yufuin", "유후인", "JP", "fukuoka", 33.2647, 131.3686, "onsen,nature", "규슈 온천마을"),
    ("beppu", "벳푸", "JP", "fukuoka", 33.2794, 131.5003, "onsen", "지옥 온천"),
    ("churaumi", "추라우미수족관", "JP", "okinawa", 26.6940, 127.8780, "family,nature", "고래상어"),
    ("miyako", "미야코지마", "JP", "okinawa", 24.8055, 125.2811, "beach,island", "동양 최고의 해변"),
    ("halong", "하롱베이", "VN", "hanoi", 20.9100, 107.1839, "nature,boat", "유네스코 세계유산"),
    ("hoian", "호이안", "VN", "danang", 15.8801, 108.3380, "history,night", "등불 골목"),
    ("sapa", "사파", "VN", "hanoi", 22.3364, 103.8438, "mountain,nature", "계단식 논"),
    ("phuquoc", "푸꾸옥", "VN", "danang", 10.2899, 103.9840, "beach,resort", "베트남 최남단 휴양"),
    ("nhatrang", "나트랑", "VN", "danang", 12.2388, 109.1967, "beach,resort", "해변 휴양지"),
    ("phuket", "푸켓", "TH", "bangkok", 7.8804, 98.3923, "beach,resort", "안다만해 휴양"),
    ("phiphi", "피피섬", "TH", "bangkok", 7.7407, 98.7784, "beach,island", "절벽과 에메랄드 바다"),
    ("pattaya", "파타야", "TH", "bangkok", 12.9236, 100.8825, "beach,city", "방콕 근교"),
    ("chiangrai", "치앙라이", "TH", "chiangmai", 19.9105, 99.8406, "nature,history", "화이트템플"),
    ("jiufen", "지우펀", "TW", "taipei", 25.1096, 121.8442, "city,night", "산성 마을"),
    ("shifen", "스펀", "TW", "taipei", 25.0416, 121.7754, "city,nature", "하늘등"),
    ("kaohsiung", "가오슝", "TW", "taipei", 22.6273, 120.3014, "city,coast", "러브강"),
    ("hualien", "화롄", "TW", "taipei", 23.9911, 121.6112, "nature,coast", "타로코 협곡"),
    ("interlaken", "인터라켄", "CH", "zurich", 46.6863, 7.8632, "mountain,nature", "융프라우 가는 길"),
    ("jungfrau", "융프라우", "CH", "zurich", 46.5474, 7.9822, "mountain,winter", "유럽의 지붕"),
    ("venice", "베네치아", "IT", "rome", 45.4408, 12.3155, "city,history", "운하의 도시"),
    ("florence", "피렌체", "IT", "rome", 43.7696, 11.2558, "art,history", "르네상스"),
    ("amalfi", "아말피해안", "IT", "rome", 40.6340, 14.6027, "coast,nature", "절벽 해안도로"),
    ("nice", "니스", "FR", "paris", 43.7102, 7.2620, "coast,city", "코트다쥐르"),
    ("montsaintmichel", "몽생미셸", "FR", "paris", 48.6361, -1.5115, "history,island", "바다 위 수도원"),
    ("seville", "세비야", "ES", "barcelona", 37.3891, -5.9845, "history,city", "플라멩코"),
    ("granada", "그라나다", "ES", "barcelona", 37.1773, -3.5986, "history,art", "알함브라"),
    ("ceskykrumlov", "체스키크롬로프", "CZ", "prague", 48.8127, 14.3175, "history,city", "동화 마을"),
    ("oxford", "옥스퍼드", "GB", "london", 51.7520, -1.2577, "history,city", "대학 도시"),
    ("edinburgh", "에든버러", "GB", "london", 55.9533, -3.1883, "history,city", "성과 구시가"),
    ("lasvegas", "라스베이거스", "US", "la", 36.1699, -115.1398, "city,night", "사막의 불빛"),
    ("grandcanyon", "그랜드캐니언", "US", "la", 36.1069, -112.1129, "nature", "거대한 협곡"),
    ("yosemite", "요세미티", "US", "sf", 37.8651, -119.5383, "nature", "폭포와 화강암"),
    ("centralpark", "센트럴파크", "US", "newyork", 40.7829, -73.9654, "nature,city", "도시 속 숲"),
    ("maui", "마우이", "US", "hawaii", 20.7984, -156.3319, "beach,island", "하나 로드"),
    ("cancun", "칸쿤", "MX", "newyork", 21.1619, -86.8515, "beach,resort", "카리브해 휴양"),
    ("greatoceanroad", "그레이트오션로드", "AU", "melbourne", -38.6860, 143.3940, "coast,nature", "해안 절경 드라이브"),
    ("bondi", "본다이비치", "AU", "sydney", -33.8908, 151.2743, "beach,city", "서핑 성지"),
    ("queenstown", "퀸스타운", "NZ", "sydney", -45.0312, 168.6626, "mountain,nature", "남섬의 보석"),
    ("palmjumeirah", "팜주메이라", "AE", "dubai", 25.1124, 55.1390, "resort,island", "인공 섬"),
    ("abudhabi", "아부다비", "AE", "dubai", 24.4539, 54.3773, "city,culture", "셰이크자이드 모스크"),
    ("capofgoodhope", "희망봉", "ZA", "capetown", -34.3568, 18.4740, "nature,coast", "아프리카 남단"),
    ("luxor", "룩소르", "EG", "cairo", 25.6872, 32.6396, "history", "왕가의 계곡"),
]

ATTRACTIONS = [
    {"key": k, "name": n, "country": cc, "city_key": ck, "lat": lat, "lng": lng,
     "tags": [t for t in tags.split(",") if t], "note": note}
    for k, n, cc, ck, lat, lng, tags, note in _ATTR_ROWS
]

#: 노선 성격별 여행 준비물 태그 — travel_products.py 가 이 태그로 상품을 고른다.
ROUTE_PRODUCTS = {
    "domestic": ["carry_on", "neck_pillow", "power_bank"],
    "asia_short": ["adapter", "carry_on", "neck_pillow", "compression_bag"],
    "longhaul": ["adapter", "neck_pillow", "noise_canceling", "compression_bag", "power_bank"],
    "beach": ["dry_bag", "sunscreen", "carry_on", "resort_dress"],
    "winter": ["neck_pillow", "compression_bag", "hand_warmer"],
}


def city(key: str) -> dict:
    """도시 키 → 카탈로그 항목(없으면 빈 dict)."""
    return CITIES.get(key) or {}


def cities_by_region(region: str) -> list[dict]:
    return [c for c in CITIES.values() if c["region"] == region]


def jeju_spot(name: str) -> dict | None:
    return next((s for s in JEJU_COAST if s["name"] == name), None)


def attractions_by_country(cc: str) -> list[dict]:
    return [a for a in ATTRACTIONS if a["country"] == cc.upper()]


def all_attraction_countries() -> list[str]:
    return sorted({a["country"] for a in ATTRACTIONS})


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def validate() -> list[str]:
    """카탈로그 이상치 — 좌표 범위, 중복 키, 랜드마크 거리, 스팟 누락."""
    problems: list[str] = []
    for key, c in CITIES.items():
        if not (-90 <= c["lat"] <= 90 and -180 <= c["lng"] <= 180):
            problems.append(f"{key}: 좌표 범위 밖")
        if not c["spots"]:
            problems.append(f"{key}: spots 없음")
        d = haversine_km(c["lat"], c["lng"], c["landmark"]["lat"], c["landmark"]["lng"])
        if d > 60:
            problems.append(f"{key}: 랜드마크 {c['landmark']['name']} 이 {d:.0f} km 떨어짐")
    if len(CITIES) != 50:
        problems.append(f"도시 수 {len(CITIES)} (기대 50)")
    keys = [a["key"] for a in ATTRACTIONS]
    if len(keys) != len(set(keys)):
        problems.append("관광지 key 중복")
    for a in ATTRACTIONS:
        if not (-90 <= a["lat"] <= 90 and -180 <= a["lng"] <= 180):
            problems.append(f"관광지 {a['key']}: 좌표 범위 밖")
    return problems


if __name__ == "__main__":
    print(validate() or "OK")
