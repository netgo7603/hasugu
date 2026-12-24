#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 블로그 RSS 피드(hasugu80, hasugu2118, lymin80)를 주기적으로 조회하여
새로 작성된 하수구 관련 블로그 글이 있으면 blog_crawler.py로 크롤링하고,
process_seo_geo_all.py로 SEO/GEO·인덱스·사이트맵·RSS를 갱신한 뒤
Cloudflare Pages(Git push)로 안전하게 자동 배포하는 스크립트입니다.

- hasugu80 / hasugu2118: 신규 글 즉시 전체 동기화
- lymin80: 인테리어/페인트 글 제외, 하수구/배관 글만 선별하여 하루 1건씩 자동 동기화
"""

import os
import re
import sys
import json
import xml.etree.ElementTree as ET
import urllib.request
import urllib.error
import subprocess
from datetime import datetime
from email.utils import parsedate_to_datetime

# ============================================================
# 설정
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BLOG_DIR = os.path.join(BASE_DIR, "blog")
STATE_FILE = os.path.join(BASE_DIR, "lymin80_sync_state.json")

PRIMARY_RSS_URLS = [
    "https://rss.blog.naver.com/hasugu80.xml",
    "https://rss.blog.naver.com/hasugu2118.xml",
]
DAILY_LYMIN80_RSS_URL = "https://rss.blog.naver.com/lymin80.xml"
DAILY_LYMIN80_LIMIT = 1

CLOUDFLARE_SAFE_FILE_LIMIT = 19500

EXCLUDED_CATEGORIES = ("인테리어", "페인트", "주얼리", "쿠팡")
EXCLUDED_TITLE_KEYWORDS = (
    "페인트", "탄성코트", "중문", "도장", "유럽미장", "규조토",
    "아트월", "결로 방지", "결로 페인트", "리폼", "인테리어", "주얼리",
)
HASUGU_INCLUDE_KEYWORDS = (
    "하수구", "하수도", "배관", "싱크대", "씽크대", "변기", "배수구",
    "배수관", "오수관", "맨홀", "역류", "고압세척", "누수", "개수대",
    "세탁실", "화장실", "욕실", "통수", "막힘", "뚫음", "뚫는", "스케일링",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.blog.naver.com/",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}


# ============================================================
# 1. RSS 피드 읽어오기 & 파싱
# ============================================================
def fetch_rss(url):
    print(f"📡 RSS 피드 가져오는 중: {url}")
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as e:
        print(f"⚠️ urllib 요청 실패({e}), curl 폴백 시도...")
        res = subprocess.run(
            ["curl", "-s", "-m", "15", url],
            capture_output=True,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout
        print(f"❌ [오류] RSS 피드 요청 실패: {url}")
        return None


def parse_rss_items(xml_data):
    if not xml_data:
        return []

    try:
        root = ET.fromstring(xml_data)
    except ET.ParseError as e:
        print(f"❌ [오류] XML 파싱 실패: {e}")
        return []

    items = []
    for item in root.findall(".//item"):
        title_elem = item.find("title")
        link_elem = item.find("link")
        guid_elem = item.find("guid")
        pub_date_elem = item.find("pubDate")
        cat_elem = item.find("category")

        title = title_elem.text.strip() if title_elem is not None and title_elem.text else ""
        category = cat_elem.text.strip() if cat_elem is not None and cat_elem.text else ""
        link = ""
        if link_elem is not None and link_elem.text:
            link = link_elem.text.strip()
        elif guid_elem is not None and guid_elem.text:
            link = guid_elem.text.strip()

        pub_date = pub_date_elem.text.strip() if pub_date_elem is not None and pub_date_elem.text else ""

        log_no = ""
        if link:
            path_match = re.search(r"blog\.naver\.com/[a-zA-Z0-9_-]+/(\d+)", link)
            if path_match:
                log_no = path_match.group(1)
            else:
                query_match = re.search(r"[?&]logNo=(\d+)", link)
                if query_match:
                    log_no = query_match.group(1)
                else:
                    digits = re.findall(r"\d+", link)
                    if digits:
                        log_no = digits[-1]

        if log_no:
            items.append({
                "title": title,
                "category": category,
                "link": link,
                "log_no": log_no,
                "pub_date": pub_date,
            })

    return items


def is_hasugu_post(post):
    """lymin80 블로그에서 하수구/배관 관련 글만 선별 (인테리어/페인트 등 제외)"""
    cat = post.get("category", "")
    title = post.get("title", "")
    for ex_cat in EXCLUDED_CATEGORIES:
        if ex_cat in cat:
            return False
    for ex_kw in EXCLUDED_TITLE_KEYWORDS:
        if ex_kw in title:
            return False
    return any(kw in title for kw in HASUGU_INCLUDE_KEYWORDS)


def get_existing_html_ids():
    existing = set()
    if not os.path.isdir(BLOG_DIR):
        return existing
    for fname in os.listdir(BLOG_DIR):
        if fname.endswith(".html") and fname != "index.html":
            m = re.search(r"(\d{9,})\.html$", fname)
            if m:
                existing.add(m.group(1))
    return existing


def load_daily_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_daily_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def backfill_rss_date(log_no, pub_date):
    if not pub_date:
        return
    json_path = os.path.join(BLOG_DIR, f"{log_no}.json")
    if not os.path.exists(json_path):
        return
    try:
        dt = parsedate_to_datetime(pub_date)
        formatted = f"{dt.year}. {dt.month}. {dt.day}. {dt.hour}:{dt.minute:02d}"
        with open(json_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        cur = str(meta.get("date", "")).strip()
        if not cur or "전" in cur:
            meta["date"] = formatted
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"  ⚠️ 날짜 보정 실패 ({log_no}): {e}")


# ============================================================
# 2. Cloudflare Pages(Git Push) 배포
# ============================================================
def _collect_referenced_assets():
    """posts.json 및 모든 blog/*.html에서 실제 참조하는 이미지 경로만 수집"""
    posts_json_path = os.path.join(BLOG_DIR, "posts.json")
    referenced = set()
    html_files = []

    if os.path.exists(posts_json_path):
        with open(posts_json_path, "r", encoding="utf-8") as f:
            posts = json.load(f)
        for p in posts:
            slug = p.get("slug", "")
            if slug:
                rel_html = f"blog/{slug}.html"
                if os.path.exists(os.path.join(BASE_DIR, rel_html)):
                    html_files.append(rel_html)
            cover = p.get("cover_image", "").lstrip("/")
            if cover:
                rel_img = f"blog/{cover}" if not cover.startswith("blog/") else cover
                if os.path.exists(os.path.join(BASE_DIR, rel_img)):
                    referenced.add(rel_img)

    for rel_html in html_files:
        abs_html = os.path.join(BASE_DIR, rel_html)
        with open(abs_html, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        for img in re.findall(r"images/[^\"'\s<>]+", txt):
            rel_img = f"blog/{img}"
            if os.path.exists(os.path.join(BASE_DIR, rel_img)):
                referenced.add(rel_img)

    return html_files, sorted(referenced)


def deploy_to_cloudflare_pages(new_count):
    print("\n☁️ Cloudflare Pages 자동 배포(Git commit & push) 시작...")
    env = os.environ.copy()
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + env.get("PATH", "")

    def run_git(args):
        return subprocess.run(
            ["git"] + args,
            cwd=BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
        )

    html_files, referenced_imgs = _collect_referenced_assets()

    # 1. 기존 추적 파일 변경/삭제 반영 (구 오폭 HTML 삭제 등)
    run_git(["add", "-u", "blog", "sitemap.xml", "rss.xml", "robots.txt"])

    # 2. 인덱스·피드·신규 HTML·참조 이미지만 선별 스테이징 (Cloudflare 20,000 파일 한도 보호)
    core_files = [
        "blog/index.html",
        "blog/posts.json",
        "sitemap.xml",
        "rss.xml",
        "robots.txt",
    ]
    to_stage = [f for f in core_files if os.path.exists(os.path.join(BASE_DIR, f))]
    to_stage.extend(html_files)
    to_stage.extend(referenced_imgs)

    batch_size = 500
    for idx in range(0, len(to_stage), batch_size):
        res = run_git(["add", "--"] + to_stage[idx : idx + batch_size])
        if res.returncode != 0:
            print(f"  ❌ git add 실패: {res.stderr.strip()[:300]}")
            return False

    # 3. 변경 사항 여부 확인
    diff_res = run_git(["diff", "--cached", "--quiet"])
    if diff_res.returncode == 0:
        print("  ℹ️ 커밋할 변경 사항이 없습니다.")
        return True

    # 4. Cloudflare 20,000 파일 제한 안전 점검
    ls_res = run_git(["ls-files"])
    tracked_count = len(ls_res.stdout.splitlines())
    print(f"  📦 배포 예정 총 Git 추적 파일 수: {tracked_count}개")
    if tracked_count >= CLOUDFLARE_SAFE_FILE_LIMIT:
        print(f"  ❌ [중단] 추적 파일 수({tracked_count})가 안전 상한({CLOUDFLARE_SAFE_FILE_LIMIT})을 초과했습니다.")
        return False

    # 5. 커밋 & 푸시 (dev / main 동시 반영)
    commit_msg = f"feat(blog): 네이버 블로그 신규 포스트 {new_count}건 자동 동기화 및 SEO/인덱스 갱신"
    commit_res = run_git(["commit", "-m", commit_msg])
    if commit_res.returncode != 0:
        print(f"  ❌ git commit 실패: {commit_res.stderr.strip()[:300]}")
        return False
    print(f"  ✅ 커밋 완료: {commit_msg}")

    for push_args in [["push", "origin", "HEAD:dev"], ["push", "origin", "HEAD:main"]]:
        push_res = run_git(push_args)
        if push_res.returncode != 0:
            print(f"  ⚠️ git {' '.join(push_args)} 실패: {push_res.stderr.strip()[:300]}")
            return False
        print(f"  ✅ git {' '.join(push_args)} 성공")

    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    if branch_res.stdout.strip() != "main":
        run_git(["branch", "-f", "main", "HEAD"])

    print("  🚀 Cloudflare Pages 자동 배포 트리거 완료!")
    return True


# ============================================================
# 메인 제어 루프
# ============================================================
def main():
    daily_limit = DAILY_LYMIN80_LIMIT
    skip_deploy = "--no-deploy" in sys.argv
    if "--limit" in sys.argv:
        try:
            idx = sys.argv.index("--limit")
            daily_limit = int(sys.argv[idx + 1])
        except Exception:
            pass

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    print(f"\n[{now.strftime('%Y-%m-%d %H:%M:%S')}] 블로그 자동화 스크립트 실행 시작")
    existing_ids = get_existing_html_ids()
    print(f"📂 현재 로컬 보유 포스트 수: {len(existing_ids)}개")

    new_crawled_count = 0
    crawler_script = os.path.join(BASE_DIR, "blog_crawler.py")

    def crawl_post(post):
        nonlocal new_crawled_count
        log_no = post["log_no"]
        title = post["title"]
        print(f"  🚀 크롤링 시작: {title} (log_no: {log_no})")
        cmd = [sys.executable, crawler_script, post["link"]]
        result = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True)
        if result.returncode == 0:
            print("      ✅ 크롤링 성공")
            backfill_rss_date(log_no, post.get("pub_date", ""))
            existing_ids.add(log_no)
            new_crawled_count += 1
            return True
        else:
            print(f"      ❌ 크롤링 실패 (Exit Code: {result.returncode})")
            print(f"      에러 로그: {result.stderr.strip()[:500]}")
            return False

    # 1) hasugu80, hasugu2118: 신규 글 즉시 동기화
    for rss_url in PRIMARY_RSS_URLS:
        xml_data = fetch_rss(rss_url)
        posts = parse_rss_items(xml_data)
        print(f"📝 RSS 피드({rss_url})에서 총 {len(posts)}개의 포스트 발견")
        for post in posts:
            if post["log_no"] in existing_ids:
                continue
            crawl_post(post)

    # 2) lymin80: 하수구 글만 선별하여 하루 daily_limit건(기본 1건)씩 자동 동기화
    state = load_daily_state()
    synced_today = state.get(today_str, [])
    remaining_quota = max(0, daily_limit - len(synced_today))

    if remaining_quota <= 0:
        print(f"ℹ️ lymin80 오늘({today_str}) 할당량({daily_limit}건) 이미 동기화 완료됨: {synced_today}")
    else:
        xml_data = fetch_rss(DAILY_LYMIN80_RSS_URL)
        posts = parse_rss_items(xml_data)
        candidates = [
            p for p in posts
            if p["log_no"] not in existing_ids and is_hasugu_post(p)
        ]
        print(f"📝 RSS 피드({DAILY_LYMIN80_RSS_URL}) 하수구 후보 {len(candidates)}건 (오늘 잔여 할당: {remaining_quota}건)")
        for post in candidates[:remaining_quota]:
            if crawl_post(post):
                synced_today.append(post["log_no"])
                state[today_str] = synced_today
                # 최근 30일 기록만 유지
                for k in sorted(state.keys())[:-30]:
                    del state[k]
                save_daily_state(state)

    if new_crawled_count > 0:
        print(f"\n🎉 {new_crawled_count}개의 새로운 포스트가 추가되었습니다.")
        print("\n🔄 SEO/GEO 최적화 및 사이트맵/목록 페이지 갱신 중...")
        seo_script = os.path.join(BASE_DIR, "process_seo_geo_all.py")
        seo_result = subprocess.run([sys.executable, seo_script], cwd=BASE_DIR, capture_output=True, text=True)
        if seo_result.returncode == 0:
            print("  ✅ SEO/GEO 최적화 및 사이트맵 갱신 완료!")
            if not skip_deploy:
                deploy_to_cloudflare_pages(new_crawled_count)
        else:
            print("  ❌ [오류] SEO/GEO 최적화 실패 (배포 중단)")
            print(seo_result.stderr[:1000])
    else:
        print("\n✨ 새로운 포스트가 없습니다. 최적화 및 배포 단계를 생략합니다.")

    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 자동화 스크립트 실행 종료\n")


if __name__ == "__main__":
    main()
