import datetime
import http.cookiejar
import json
import os
import re
import smtplib
import time
import urllib.request
from email.header import Header
from email.mime.text import MIMEText

TRAIN_DATE = "2026-12-26"
STOP_DATE_KST = datetime.date(2026, 12, 18)  # 12/18(한국시간)까지 감시 후 자동 종료
FROM_STATION = "HBB"  # 哈尔滨 (하얼빈)
TO_STATION = "YSB"    # 亚布力西 (야부리서)
TARGETS = [
    ("D7951", "07:55"),
    ("D8515", "08:04"),
]
MIN_SEATS = 2
CHECK_INTERVAL_SEC = 120  # 2분마다 체크
MAX_CHECKS_PER_RUN = 7    # 1회 실행당 최대 7회 (약 12~14분 유지 후 다음 스케줄에 인계)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://kyfw.12306.cn/otn/leftTicket/init",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def now_kst() -> datetime.datetime:
    return datetime.datetime.utcnow() + datetime.timedelta(hours=9)


def is_available(seat_text: str) -> bool:
    t = (seat_text or "").strip()
    return t == "有" or (t.isdigit() and int(t) >= MIN_SEATS)


def send_mail(subject: str, body: str) -> None:
    gmail_user = os.environ["GMAIL_USER"].strip()
    gmail_app_pw = os.environ["GMAIL_APP_PW"].replace(" ", "").strip()
    to_emails = [e.strip() for e in os.environ["TO_EMAIL"].split(",") if e.strip()]

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = gmail_user
    msg["To"] = ", ".join(to_emails)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(gmail_user, gmail_app_pw)
        smtp.sendmail(gmail_user, to_emails, msg.as_string())
    print(f"[MAIL SENT] -> {to_emails}", flush=True)


def fetch_trains():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    init_req = urllib.request.Request(
        "https://kyfw.12306.cn/otn/leftTicket/init", headers=HEADERS
    )
    with opener.open(init_req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    m = re.search(r"CLeftTicketUrl\s*=\s*'([^']+)'", html)
    query_path = m.group(1) if m else "leftTicket/queryG"

    api_url = (
        f"https://kyfw.12306.cn/otn/{query_path}"
        f"?leftTicketDTO.train_date={TRAIN_DATE}"
        f"&leftTicketDTO.from_station={FROM_STATION}"
        f"&leftTicketDTO.to_station={TO_STATION}"
        f"&purpose_codes=ADULT"
    )
    api_req = urllib.request.Request(api_url, headers=HEADERS)
    with opener.open(api_req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("data", {}).get("result", [])


def check_once() -> bool:
    rows = None
    for attempt in range(1, 4):
        try:
            rows = fetch_trains()
            break
        except Exception as e:
            print(f"[RETRY {attempt}/3] 12306 조회 실패: {e}", flush=True)
            time.sleep(2)

    if rows is None:
        print("[WARN] 이번 회차 12306 조회 3회 실패 — 다음 2분 뒤 재시도", flush=True)
        return False

    ts = now_kst().strftime("%m-%d %H:%M:%S")
    hits = []
    for row in rows:
        p = row.split("|")
        if len(p) <= 31:
            continue
        train_no = p[3]
        depart = p[8]
        arrive = p[9]
        first_class = p[31]  # 一等座
        second_class = p[30]  # 二等座

        if (train_no, depart) in TARGETS:
            print(
                f"[{ts} KST] {train_no} ({depart}->{arrive}) 일등석={first_class} / 이등석={second_class}",
                flush=True,
            )
            if is_available(first_class):
                hits.append(f"- {train_no} ({depart} 출발 → {arrive} 도착) 일등석: {first_class}석")

    if hits:
        body = (
            f"🎉 {TRAIN_DATE} 하얼빈 → 야부리 일등석 {MIN_SEATS}석 이상 빈자리 발생!\n\n"
            + "\n".join(hits)
            + "\n\n바로 예매하기: https://kyfw.12306.cn/otn/leftTicket/init"
        )
        send_mail("🎉 [12306] 하얼빈→야부리 일등석 2석 이상 발생!", body)
        return True

    return False


def main():
    if os.environ.get("TEST_MODE", "").lower() == "true":
        send_mail(
            "[테스트] 12306 일등석 알람 정상 작동!",
            "GitHub Actions -> 카카오메일 알림 테스트가 정상 도착했습니다!",
        )
        return

    if now_kst().date() > STOP_DATE_KST:
        print(f"감시 종료일({STOP_DATE_KST})이 지나 자동 종료합니다.", flush=True)
        return

    for i in range(1, MAX_CHECKS_PER_RUN + 1):
        if now_kst().date() > STOP_DATE_KST:
            print(f"감시 종료일({STOP_DATE_KST})이 지나 자동 종료합니다.", flush=True)
            return

        print(f"--- [{i}/{MAX_CHECKS_PER_RUN}] 조회 시작 ---", flush=True)
        if check_once():
            print("빈자리 알림 발송 완료! 이번 루프를 종료합니다.", flush=True)
            return

        if i < MAX_CHECKS_PER_RUN:
            time.sleep(CHECK_INTERVAL_SEC)

    print("이번 루프(7회, 2분 간격) 완료 — 다음 스케줄로 이어집니다.", flush=True)


if __name__ == "__main__":
    main()
