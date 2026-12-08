"""회사 홈페이지 만들기: site/index.html 의 {{...}} 칸을 채워 dist/ 에 올릴 파일을 만든다.

사용 예:
  python homepage/build.py --url https://회사주소.github.io --phone 010-0000-0000 \
      --blog https://blog.naver.com/블로그아이디 --naver-verify 네이버확인코드 --google-verify 구글확인코드

만들어지는 파일 (dist/ 폴더 전체를 홈페이지 저장소에 올린다):
  index.html  — 모든 정보가 글자(HTML)로 들어간 한 페이지 (AI·검색엔진이 읽을 수 있게, 통이미지 없음)
  og.png      — 카카오톡·문자로 주소를 보낼 때 보이는 미리보기 그림
  robots.txt, sitemap.xml — 검색엔진 안내
  .nojekyll   — GitHub Pages 가 파일을 그대로 쓰게
금액·사실은 data/company_facts.md 에 있는 것만 썼다. 바꿀 때는 그 파일과 site/index.html 을 같이 고친다.
"""
import argparse
import json
import re
import shutil
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONTS = [r"C:\Windows\Fonts\malgunbd.ttf", r"C:\Windows\Fonts\malgun.ttf",
         "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
         "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]


def og_image(target):
    from PIL import Image, ImageDraw, ImageFont
    font = next((f for f in FONTS if Path(f).exists()), None)
    big = ImageFont.truetype(font, 68) if font else ImageFont.load_default()
    mid = ImageFont.truetype(font, 36) if font else ImageFont.load_default()
    img = Image.new("RGB", (1200, 630), (31, 58, 95))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 560, 1200, 630], fill=(224, 102, 43))
    d.text((80, 150), "대구토탈홈서비스 로젠이사", font=big, fill="white")
    d.text((80, 270), "대구 포장이사 · 보관이사 · 사무실 이사", font=mid, fill=(223, 231, 242))
    d.text((80, 340), "11년째 대구 · 정직원 팀 · 직영 실내 보관창고", font=mid, fill=(223, 231, 242))
    d.text((80, 575), "방문견적 무료", font=mid, fill="white")
    img.save(target, "PNG")


def build(url, phone, blog="", naver_verify="", google_verify="", out=None):
    out = Path(out or HERE / "dist")
    url = url.rstrip("/")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    html = (HERE / "site" / "index.html").read_text(encoding="utf-8")
    verify = []
    if naver_verify:
        verify.append(f'<meta name="naver-site-verification" content="{naver_verify}">')
    if google_verify:
        verify.append(f'<meta name="google-site-verification" content="{google_verify}">')
    same_as = [blog] if blog else []
    values = {
        "SITE_URL": url, "PHONE": phone, "PHONE_TEL": re.sub(r"[^0-9+]", "", phone),
        "VERIFY_META": "\n".join(verify), "SAME_AS": ", ".join(json.dumps(s) for s in same_as),
        "BLOG_LINK": (f'<p style="margin-top:8px"><a href="{blog}" rel="noopener">이사 이야기 블로그 보기</a></p>' if blog else ""),
    }
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", value)
    left = re.findall(r"\{\{[A-Z_]+\}\}", html)
    if left:
        raise SystemExit(f"채우지 못한 칸이 있어요: {set(left)}")
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {url}/sitemap.xml\n", encoding="utf-8")
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{url}/</loc><lastmod>{date.today():%Y-%m-%d}</lastmod></url>\n</urlset>\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    og_image(out / "og.png")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--phone", required=True)
    ap.add_argument("--blog", default="")
    ap.add_argument("--naver-verify", default="")
    ap.add_argument("--google-verify", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    print("만들었어요:", build(a.url, a.phone, a.blog, a.naver_verify, a.google_verify, a.out or None))
