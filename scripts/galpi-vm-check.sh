#!/bin/sh
# Local inventory only. No outbound requests, DB connections or configuration changes.
set -u
export LC_ALL=C
have() { command -v "$1" >/dev/null 2>&1; }
probe() {
    if have "$1"; then printf '  %-18s %s\n' "$1" '있음'
    else printf '  %-18s %s\n' "$1" '찾지 못함'; fi
}
echo '갈피 폐쇄망 VM 사전 진단 · 서버 변경 및 접속 시험 없음'
if [ -r /etc/os-release ]; then grep -E '^(ID|VERSION_ID)=' /etc/os-release; fi
uname -sm
getconf GNU_LIBC_VERSION 2>/dev/null || echo 'glibc 확인 필요'
printf 'CPU 수 '; getconf _NPROCESSORS_ONLN 2>/dev/null || echo '?'
if [ -r /proc/meminfo ]; then awk '/^MemTotal:/ {printf "메모리 %.1f GiB\n",$2/1048576}' /proc/meminfo; fi
df -Pk -- "${1:-.}" 2>/dev/null | awk 'NR==2 {printf "지정 경로 여유 %.1f GiB\n",$4/1048576}'
echo '[기본 설치] Ubuntu 24.04 x86_64 · Python 3.12 기준'
if have python3.12; then
    python3.12 -I -B -c 'import venv, ensurepip, ssl, sys; print("  Python",sys.version.split()[0],"venv + ensurepip + TLS OK")' 2>/dev/null || echo '  python3.12-venv 및 SSL 모듈 확인 필요'
else
    echo '  python3.12 설치 필요'
fi
probe sha256sum
echo '[DB] 로컬 서버가 없으면 기관 공용 PostgreSQL 16 전용 DB 사용 가능'
for tool in postgres psql pg_dump pg_restore; do
    if [ -x "/usr/lib/postgresql/16/bin/$tool" ]; then "/usr/lib/postgresql/16/bin/$tool" --version
    elif have "$tool"; then "$tool" --version 2>/dev/null || echo "  $tool 버전 확인 필요"
    else echo "  $tool 찾지 못함"; fi
done
if [ -f /usr/share/postgresql/16/extension/pg_trgm.control ]; then echo '  pg_trgm 설치 파일 있음'; fi
echo '  DB 담당자 확인 필요 — 전용 빈 DB, pg_trgm 활성화, 설치·웹 계정 분리, 접속 허용'
echo '[공동편집·파일 합치기·자료 취합] Node.js 22 권장, npm 빌드 불필요'
if have node; then
    node --version
    node --permission --disable-wasm-trap-handler -e 'process.exit(0)' >/dev/null 2>&1 || echo '  필요한 실행 옵션 미지원'
else echo '  Node.js 찾지 못함'; fi
for tool in prlimit nice pdftotext pdftoppm pdfimages google-chrome chromium chromium-browser fc-list; do probe "$tool"; done
/usr/bin/python3 -I -B -c 'import gi; gi.require_version("Rsvg","2.0"); from gi.repository import Rsvg' 2>/dev/null && echo '  Rsvg 있음' || echo '  Python GI/Rsvg 확인 필요'
if have fc-list; then fc-list :lang=ko 2>/dev/null | awk 'END {print "  한국어 글꼴 항목",NR}'; fi
echo '[운영] 내부 DNS·HTTPS 호스트 2개, 프록시, 외부 송신 차단, 백업은 별도 확인'
for tool in systemctl nginx apache2 httpd; do probe "$tool"; done
echo '명령 검색 결과만 표시합니다. 서비스 실행 상태·DB 권한·실제 사용 가능 여부는 별도 검사해야 합니다.'
