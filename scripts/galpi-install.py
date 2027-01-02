#!/usr/bin/python3.12 -I
"""Bootstrap a verified offline Galpi bundle. Run with python3.12 -I."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile


class Stop(Exception):
    pass


def need(ok, message):
    if not ok:
        raise Stop(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def run(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True, stdin=subprocess.DEVNULL)


def unpack(a, root):
    print('1/4 반입 파일 및 온편집 판본 대조', flush=True)
    with a.bundle.open('rb') as f:
        need(hashlib.file_digest(f, 'sha256').hexdigest() == a.sha256, '승인한 설치 묶음 지문과 다릅니다.')
        if a.apply:
            root.mkdir(mode=0o700)
        f.seek(0)
        with tarfile.open(fileobj=f, mode='r:gz') as tar:
            tar.extractall(root, filter='data')
    app = root / 'galpi'
    run('sha256sum', '--quiet', '--strict', '-c', 'SHA256SUMS', cwd=app)
    current = app / '.onedit/current'
    stamp = app / 'dist/onedit.json'
    version = json.loads(stamp.read_text())['version']
    pin = json.loads((app / 'galpi/onedit/live-kits.json').read_text())[version]
    need(current.readlink() == Path('releases') / version and
         stamp.read_bytes() == (current / 'release.json').read_bytes() and
         digest(current / 'sdk.tgz') == pin['sdk'] and
         (app / 'dist/onedit-live.app').read_text().strip() == pin['app'] and
         digest(app / '.onedit/onedit-link-workspace.tar.gz') == pin['server'],
         '온편집 SDK·런타임·공동편집 판본을 확인하세요.')
    print('2/4 동봉된 Python 패키지 설치 · 온편집', version, flush=True)
    py = app / '.venv/bin/python'
    run(sys.executable, '-I', '-m', 'venv', app / '.venv')
    pip = [py, '-I', '-m', 'pip', '--disable-pip-version-check', '--no-cache-dir']
    run(*pip, 'install', '-q', '--no-compile', '--no-index', '--only-binary=:all:', '--find-links', 'wheels',
        '-r', 'requirements.lock', '-r', 'requirements-link.txt', cwd=app)
    run(*pip, 'check', cwd=app)
    entry = ("import runpy, sys; sys.argv.pop(0); "
             "runpy.run_path(sys.argv[0],run_name='__provision__')")
    run(py, '-I', '-B', '-c', entry, Path(__file__).resolve(), *sys.argv[1:], cwd=app)


def verify_db(db, a):
    row = db.execute("""SELECT current_database(), current_user, pg_is_in_recovery(),
        has_database_privilege(current_database(),'CREATE'),
        EXISTS(SELECT FROM pg_extension WHERE extname='pg_trgm' AND extnamespace='public'::regnamespace)
        """).fetchone()
    need(db.info.server_version // 10000 == 16 and row == (a.db, a.owner, False, True, True),
         'PostgreSQL 16 대상 DB·설치 계정·쓰기 권한·public.pg_trgm을 확인하세요.')
    need(not db.execute("""SELECT 1 FROM pg_namespace WHERE nspname NOT LIKE 'pg_%'
        AND nspname NOT IN ('public','information_schema')
        UNION ALL SELECT 1 FROM pg_class c WHERE relnamespace='public'::regnamespace
        AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid='pg_class'::regclass
          AND d.objid=c.oid AND d.deptype='e') LIMIT 1""").fetchone(),
         '대상 DB에 기존 스키마나 자료가 있습니다. 전용 빈 DB를 지정하세요.')
    need(db.execute("""SELECT 1 FROM pg_roles WHERE rolname=%s AND rolcanlogin
        AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
        AND NOT has_database_privilege(oid,current_database(),'CREATE')
        AND NOT has_schema_privilege(oid,'public','CREATE')
        AND has_database_privilege(oid,current_database(),'TEMP')
        AND NOT pg_has_role(oid,current_user,'MEMBER')""", (a.web,)).fetchone(),
         '웹 계정의 로그인·임시 테이블 권한, 설치 계정과의 분리 및 과도한 권한을 점검하세요.')


def select_store(db, root, schema):
    from galpi import pg_primary
    from galpi.backend.postgres import select_schema

    pg_primary.check_work_store(root)
    marker = json.loads((root / pg_primary.MARKER).read_bytes())
    need(marker["schema"] == schema, '승인한 대상 스키마와 복원 표식이 다릅니다.')
    select_schema(db, marker)
    need(db.execute("SELECT current_schema()").fetchone() == (schema,), 'DB 대상 스키마를 확인하세요.')


def prepare_forms(db, root, schema):
    """Only called inside --apply on the new, isolated destination."""
    from scripts.check_form_schema import MIGRATION, COLUMNS, check_form_schema

    with db.transaction():
        select_store(db, root, schema)
        if any(db.execute("SELECT to_regclass(%s)", (schema + "." + name,)).fetchone()[0] is None
               for name in COLUMNS):
            # Keep DDL and postconditions in one transaction, even on a partial restore.
            migration = MIGRATION.read_text().strip()
            need(migration.startswith('BEGIN;') and migration.endswith('COMMIT;'),
                 '서식 DB 전환 파일을 확인하세요.')
            db.execute(migration.removeprefix('BEGIN;').removesuffix('COMMIT;'))
        check_form_schema(db)


def prepare_connectors(db, root, schema):
    """Apply the same idempotent DDL on a verified restore destination only."""
    from galpi.pg_primary import CONNECTORS_FILE
    from scripts.check_connector_schema import check_connector_schema

    with db.transaction():
        select_store(db, root, schema)
        db.execute(CONNECTORS_FILE.read_text(encoding="utf-8"))
        check_connector_schema(db)


def verify_web(db, root, schema, role):
    from scripts.check_connector_schema import check_connector_schema
    from scripts.check_form_schema import check_form_schema

    need(db.execute('SELECT current_user').fetchone() == (role,), '웹 계정 인증 오류')
    select_store(db, root, schema)
    need(not db.execute("SELECT has_table_privilege('_galpi_primary','UPDATE')").fetchone()[0],
         '저장소 표식 변경 권한을 해제하세요.')
    check_form_schema(db)
    check_connector_schema(db)


def grants(db, schemas, role):
    from psycopg import sql
    for schema in schemas:
        for stmt in ('GRANT USAGE ON SCHEMA {} TO {}',
                     'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}',
                     'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}',
                     'REVOKE UPDATE ON {}.galpi_forms FROM {}',
                     'REVOKE UPDATE ON {}.galpi_form_grants FROM {}',
                     'REVOKE INSERT, UPDATE, DELETE ON {}._galpi_primary FROM {}'):
            db.execute(sql.SQL(stmt).format(sql.Identifier(schema), sql.Identifier(role)))
    ops = sql.Identifier(schemas[0] + '_ops')
    db.execute(sql.SQL('CREATE SCHEMA {}').format(ops))
    db.execute(sql.SQL('GRANT USAGE, CREATE ON SCHEMA {} TO {}').format(ops, sql.Identifier(role)))


def provision(a, root):
    app = root / 'galpi'
    sys.path.insert(0, str(app))
    from galpi import pg_backup, pg_primary, standalone
    from galpi.storage import manifest
    from galpi.pg_transfer import postgres
    from galpi.closed_env import validate_environment
    from galpi.onedit.assets import Config
    from scripts.stage_onedit import read_workspace_archive, unpack_local_tree
    from scripts.check_form_schema import MIGRATION

    need(MIGRATION.is_file() and not MIGRATION.is_symlink(), '서식 DB 전환 파일이 없습니다.')

    for artifact in ('galpi/connectors.sql', 'scripts/galpi_connectors_upgrade.sql',
                     'scripts/check_connector_schema.py', 'docs/CONNECTORS.md', 'docs/CONNECTOR-TOOLS.md'):
        path = app / artifact
        need(not path.is_symlink() and path.is_file() and path.stat().st_size,
             '커넥터 설치 파일을 확인하세요. ' + artifact)

    data = root / 'data'
    settings = dict(GALPI_HOME=str(data), GALPI_CLOSED_MODE='1', GALPI_OPS='1',
                    GALPI_CONNECTORS_MODE='closed', GALPI_AUTH_MODE='local',
                    GALPI_ACCOUNT_DELIVERY='screen', GALPI_ONEDIT_HOST_ORIGIN=a.host,
                    GALPI_ONEDIT_EDITOR_ORIGIN=a.editor, CHATNEXT_EMBEDDING='lexical',
                    HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                    GALPI_BUILD_SHA=(app / 'REVISION').read_text().strip())
    os.environ.update(settings)
    validate_environment()
    Config.configured()
    link = root / 'link'
    unpack_local_tree(read_workspace_archive(app / '.onedit/onedit-link-workspace.tar.gz'), link)
    run('sha256sum', '--quiet', '-c', 'SHA256SUMS', cwd=link)
    print('3/4 전용 DB · 계정 · 백업 사전 검사', flush=True)
    work = 'galpi_work01'
    if a.restore:
        receipt = a.restore / 'manifest.json'
        need(not receipt.is_symlink() and digest(receipt) == a.manifest_sha and
             manifest(a.restore) == json.loads(receipt.read_bytes()), '승인 백업 지문 또는 내용이 다릅니다.')
        work = json.loads((a.restore / 'work' / pg_primary.MARKER).read_bytes())['schema']
        need(re.fullmatch('galpi_[a-z0-9_]{1,48}', work), '회원 스키마 이름을 확인하세요.')
        need(Path('/usr/lib/postgresql/16/bin/pg_restore').is_file() or
             Path('/usr/bin/pg_restore').is_file(), 'PostgreSQL 16 클라이언트가 필요합니다.')
    guest = 'galpi_guest02' if work == 'galpi_guest01' else 'galpi_guest01'
    web = {k:v for k,v in os.environ.items() if k in DB_KEYS}
    web['PGUSER'] = a.web
    web['PGPASSFILE'] = str(a.web_passfile or (root / 'web.pgpass'))
    with postgres() as db:
        verify_db(db, a)
        import psycopg
        with psycopg.connect('', user=a.web, passfile=web['PGPASSFILE'], connect_timeout=5) as live:
            need(live.execute('SELECT current_user').fetchone() == (a.web,), '웹 계정 인증 오류')
        if not a.apply:
            print('사전 검사 통과 · DB 변경 없음. 실제 설치에는 --apply를 추가하세요.')
            return
        need(db.execute('SELECT pg_try_advisory_lock(706220212)').fetchone()[0], '설치 진행 중')
        db.commit()
        verify_db(db, a)
        print('4/4 회원 복원 및 게스트 신규 생성' if a.restore else '4/4 회원·게스트 저장소 신규 생성', flush=True)
        with open('/dev/tty', 'w', encoding='utf-8') as terminal:
            if a.restore:
                pg_backup.restore(a.restore, data, a.manifest_sha)
                with tempfile.TemporaryDirectory(dir=root) as temp:
                    boot = Path(temp) / 'boot'
                    os.environ['GALPI_HOME'] = str(boot)
                    codes = standalone.initialize()
                    for item in ('access.json', 'empty.json'):
                        (boot / item).rename(data / item)
                    os.environ['GALPI_HOME'] = str(data)
            else:
                codes = standalone.initialize()
                pg_primary.initialize(data / 'work', db, work)
            pg_primary.initialize(data / 'preview', db, guest)
            prepare_forms(db, data / 'work', work)
            prepare_connectors(db, data / 'work', work)
            grants(db, (work, guest), a.web)
            db.commit()
            os.environ.update(web)
            with postgres() as live:
                for area, schema in (('work', work), ('preview', guest)):
                    verify_web(live, data / area, schema, a.web)
            (root / 'web.env').write_text(''.join(f'{k}={v}\n' for k,v in {**settings, **web}.items()))
            launcher = root / 'run-web'
            launcher.write_text(LAUNCHER)
            launcher.chmod(0o700)
            terminal.write(f"보관 대화 열람 코드 {codes['archive']}\n회원가입 코드 {codes['invite']}\n")
    print('설치 완료 · 코드는 보안 터미널에만 표시됩니다. web.env 확인 후', launcher, '실행')
    print('내부 HTTPS 연결과 관리자 지정 후', a.host + '/work/ops/closed')


LAUNCHER = """#!/bin/bash
set -eu
umask 077
cd -- "$(dirname -- "$0")"
root=$PWD
mapfile -t cfg <web.env
cd galpi
exec /usr/bin/env -i HOME="$root" LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin:/bin "${cfg[@]}" \\
  GALPI_CLOSED_MODE=1 GALPI_CONNECTORS_MODE=closed .venv/bin/python -B -m uvicorn \\
  galpi.standalone:create_site --factory --host 127.0.0.1 --port 8000 --workers 1 \\
  --timeout-graceful-shutdown 30 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log
"""
DB_KEYS = {'PGHOST', 'PGPORT', 'PGDATABASE', 'PGUSER', 'PGSSLMODE', 'PGSSLROOTCERT'}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description='폐쇄망 설치 · 기본 동작은 사전 검사')
    p.add_argument('--bundle', type=Path, default=Path('galpi-offline.tar.gz'))
    for key in ('sha256', 'host', 'editor', 'db', 'owner', 'web', 'pg-host'):
        p.add_argument('--' + key, required=True)
    p.add_argument('--port', default='5432', type=int)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--web-passfile', type=Path)
    p.add_argument('--restore', type=Path)
    p.add_argument('--manifest-sha')
    p.add_argument('--apply', action='store_true')
    a = p.parse_args()
    if __name__ == '__provision__':
        provision(a, Path.cwd().parent)
        return
    need(os.geteuid() != 0 and sys.version_info[:2] == (3,12), '서비스 계정 및 Python 3.12로 실행하세요.')
    need(bool(a.restore) == bool(a.manifest_sha), '백업 경로와 승인 지문을 함께 지정하세요.')
    need(all(re.fullmatch('[a-z_][a-z0-9_]{0,62}', k) for k in (a.owner, a.web, a.db))
         and a.db not in ('postgres','template0','template1') and a.owner != a.web,
         '전용 DB와 별도 설치·웹 역할 이름을 확인하세요.')
    need(a.root.is_absolute() and a.root.parent.is_dir() and not os.path.lexists(a.root),
         '이미 사용 중인 경로는 건드리지 않습니다. 존재하는 상위 폴더 아래 새 절대 경로를 지정하세요.')
    for path in (a.root, a.restore, a.web_passfile):
        if path:
            need(path.is_absolute() and re.fullmatch(r'/[a-zA-Z0-9_./-]+', str(path)) and '..' not in path.parts,
                 '공백이나 상위 이동이 없는 절대 경로를 지정하세요.')
    need(not a.restore or not a.root.resolve().is_relative_to(a.restore.resolve()), '백업과 설치 경로를 분리하세요.')
    need(re.fullmatch(r'[a-zA-Z0-9_./-]+', a.pg_host) and 0 < a.port <= 65535, 'DB 주소 또는 포트 오류')
    if a.web_passfile:
        need(a.web_passfile.is_file() and not a.web_passfile.stat().st_mode & 0o077,
             '웹 DB 전용 인증 파일 경로와 읽기 권한을 확인하세요.')
    remote = not a.pg_host.startswith('/')
    ca = os.getenv('PGSSLROOTCERT', '')
    if remote:
        need(re.fullmatch(r'/[a-zA-Z0-9_./-]+', ca) and Path(ca).is_file(), '원격 DB는 PGSSLROOTCERT가 필요합니다.')
    clean = {k:v for k,v in os.environ.items() if k in ('HOME','PGPASSFILE','PATH')}
    os.environ.clear()
    os.environ.update(clean, LANG='C.UTF-8', PGUSER=a.owner, PGDATABASE=a.db, PGHOST=a.pg_host,
                      PGPORT=str(a.port), PGSSLMODE='verify-full' if remote else 'disable',
                      PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX='1')
    if remote:
        os.environ['PGSSLROOTCERT'] = ca
    if a.apply:
        with open('/dev/tty', 'w'):
            pass
        unpack(a, a.root)
    else:
        with tempfile.TemporaryDirectory(dir=a.root.parent) as tmp:
            unpack(a, Path(tmp))


if __name__ in ('__main__', '__provision__'):
    try:
        main()
    except Stop as e:
        sys.exit(str(e))
    except Exception as e:
        sys.exit(f'설치 중지 ({type(e).__name__}). 경로·인증·권한을 확인하세요. 생성된 대상은 격리하고 덮어쓰지 마세요.')
