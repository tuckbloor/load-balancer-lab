#!/usr/bin/env python3
"""Single-host lab control broker. No arbitrary commands or client supplied paths."""
import datetime, json, os, pathlib, socketserver, subprocess, threading, uuid
ROOT = pathlib.Path('E:/load-balancer-lab/ops/control-centre')
SOCKET = pathlib.Path('E:/load-balancer-lab/storage/app/private/lab-dashboard/control.sock')
STATE = pathlib.Path('E:/load-balancer-lab/storage/app/private/lab-dashboard/history.json')
lock = threading.Lock()
active = None
history = []
if STATE.exists():
    history = json.loads(STATE.read_text())[-100:]
    for item in history:
        if item['state'] in ('running', 'queued'):
            item['state'] = 'interrupted'
            item['detail'] = 'Host service restarted; inspect infrastructure before retrying.'

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def save():
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(history[-100:]))
    os.chmod(tmp, 0o600)
    tmp.replace(STATE)

def cmd(*args, timeout=180):
    if args[0] == 'docker': args = ('docker', '--context', 'desktop-linux', *args[1:])
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout).stdout.strip()

def running(name):
    try:
        return cmd('docker', 'inspect', '--format', '{{.State.Running}}', name) == 'true'
    except subprocess.SubprocessError:
        return False

def pair(n):
    return ('lab-php-'+n, 'lab-nginx-'+n)

def healthy_pair(n):
    try:
        return all(running(x) for x in pair(n)) and cmd('docker','exec','lab-nginx-'+n,'wget','-q','-T','5','-O','/dev/null','http://127.0.0.1/up',timeout=12) == ''
    except subprocess.SubprocessError:
        return False

def wait_pair(n):
    import time
    for _ in range(30):
        if healthy_pair(n): return
        time.sleep(2)
    raise RuntimeError('Application pair did not pass readiness checks.')

def gateway():
    import time

    last_error = None
    consecutive = 0

    for attempt in range(20):
        try:
            cmd(
                'curl.exe', '-fsS',
                '--max-time', '5',
                '-o', 'NUL',
                'http://127.0.0.1:8190/up',
                timeout=8
            )

            consecutive += 1

            if consecutive >= 3:
                return

        except subprocess.SubprocessError as error:
            last_error = error
            consecutive = 0

        time.sleep(2)

    raise RuntimeError(
        'Gateway did not recover after repeated health checks.'
    ) from last_error


def require_capacity(n):
    available = sum(
        healthy_pair(x)
        for x in ('01', '02', '03', '04')
        if x != n
    )

    if available < 2:
        raise RuntimeError(
            'Blocked: at least two other healthy '
            'application servers are required.'
        )


def app(action, n):
    php, nginx = pair(n)

    if action == 'app-start':
        cmd('docker', 'start', php, nginx)
        wait_pair(n)
        gateway()
        return

    require_capacity(n)
    stage = 'Stopping Nginx'

    try:
        cmd('docker', 'stop', '--time', '15', nginx)

        stage = 'Waiting for traffic redistribution'
        gateway()

        stage = 'Stopping PHP'
        cmd('docker', 'stop', '--time', '15', php)

        stage = 'Checking remaining application servers'
        gateway()

        if action == 'app-restart':
            stage = 'Starting application server'
            cmd('docker', 'start', php, nginx)

            stage = 'Checking application readiness'
            wait_pair(n)

            stage = 'Checking gateway recovery'
            gateway()

    except Exception as error:
        try:
            cmd('docker', 'start', php, nginx)
            wait_pair(n)
            gateway()
        except Exception as recovery:
            raise RuntimeError(
                f'Failed during {stage}: {error}. '
                f'Automatic recovery also failed: {recovery}'
            ) from recovery

        raise RuntimeError(
            f'Failed during {stage}: {error}. '
            'Application server recovered successfully.'
        ) from error


def verify_db():
    rows = []
    primary_count = 0
    for n in ('01', '02', '03', '04'):
        sql = """
        SELECT CONCAT_WS('|',
            @@read_only,
            @@super_read_only,
            (SELECT COUNT(*) FROM performance_schema.replication_connection_status
             WHERE SERVICE_STATE='ON' AND LAST_ERROR_NUMBER=0),
            (SELECT COUNT(*) FROM performance_schema.replication_applier_status
             WHERE SERVICE_STATE='ON'),
            (SELECT COUNT(*) FROM performance_schema.replication_applier_status_by_worker
             WHERE LAST_ERROR_NUMBER<>0)
        );
        """
        result = subprocess.run(
            ['docker', '--context', 'desktop-linux', 'exec', '-i',
             'lab-mysql-'+n, 'sh', '-c',
             'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec mysql -uroot -N -B'],
            input=sql, text=True, capture_output=True,
            check=True, timeout=15
        ).stdout.strip().split('|')
        if result[:2] == ['0', '0']:
            primary_count += 1
            rows.append(f'MySQL {n}: READ-WRITE')
        elif result == ['1', '1', '1', '1', '0']:
            rows.append(f'MySQL {n}: READ-ONLY')
        else:
            raise RuntimeError(f'MySQL {n}: role or replication check failed.')
    if primary_count != 1:
        raise RuntimeError('Expected exactly one writable database.')
    return '\n'.join(rows)

def database_role(n):
    data = json.loads((SOCKET.parent/'status.json').read_text())
    stamp = datetime.datetime.fromisoformat(data['updated_at'].replace('Z','+00:00'))
    if (datetime.datetime.now(datetime.timezone.utc)-stamp).total_seconds()>60:
        raise RuntimeError('Database status is stale.')
    row = next((r for r in data['mysql'] if r['name'] in ('mysql-'+n,'lab-mysql-'+n)),None)
    if not row or not row['online'] or row['role'] != 'Replica' or data['mysql_primary_count'] != 1:
        raise RuntimeError('Only a confirmed read-only database can be restarted.')

def execute(action,target,progress):
    if action == 'backup':
        raise RuntimeError('Windows backup integration is not configured.')
    elif action == 'restore-test':
        raise RuntimeError('Windows isolated restore integration is not configured.')
    elif action == 'db-verify': verify_db()
    elif action in ('app-start','app-stop','app-restart'): app(action,target)
    elif action == 'rolling-restart':
        for n in ('01','02','03','04'):
            progress('Restarting and checking application server '+n)
            app('app-restart',n)
    elif action in ('lb-start','lb-stop'):
        name = 'lab-haproxy-'+target
        if action == 'lb-stop':
            other = 'lab-haproxy-'+('02' if target=='01' else '01')
            if not running(other): raise RuntimeError('Blocked: other load balancer is offline.')
            cmd('docker','stop','--time','15',name)
            try: gateway()
            except Exception:
                cmd('docker','start',name)
                raise RuntimeError('Gateway check failed; stopped load balancer restarted.')
        else: cmd('docker','start',name); gateway()
    elif action == 'db-restart':
        database_role(target)
        if f'MySQL {target}: READ-ONLY' not in verify_db().splitlines():
            raise RuntimeError('Live role verification did not confirm a read-only database.')
        cmd('docker','restart','--time','30','lab-mysql-'+target)
        import time
        for _ in range(30):
            try: verify_db(); return
            except subprocess.SubprocessError: time.sleep(2)
        raise RuntimeError('Database restarted; replication verification did not pass.')
    else: raise RuntimeError('Unsupported operation.')

def worker(item):
    global active
    def progress(detail):
        with lock:
            item['detail']=detail; save()
    try:
        with open(ROOT/'deploy.lock','a') as guard:
            pass
            with lock:
                item['state']='running'; save()
            execute(item['action'],item['target'],progress)
        with lock:
            item['state']='passed'; item['detail']='Operation completed successfully.'
    except Exception as error:
        with lock:
            item['state']='failed'
            item['detail']=str(error) if isinstance(error,RuntimeError) else ('Deployment or operation lock busy.' if isinstance(error,BlockingIOError) else 'Command failed or timed out. Inspect host service and infrastructure.')
    finally:
        with lock:
            item['finished_at']=now(); active=None; save()

TARGETS = {'app-start':('01','02','03','04'),'app-stop':('01','02','03','04'),'app-restart':('01','02','03','04'),'lb-start':('01','02'),'lb-stop':('01','02'),'db-restart':('01','02','03','04')}
GLOBAL = ('backup','restore-test','db-verify','rolling-restart')

def handle(data):
    global active
    action=data.get('action'); target=data.get('target','')
    with lock:
        if action=='status':
            return {'available':True,'active':active,'history':list(reversed(history[-30:])), 'backups': sorted([p.name for p in pathlib.Path('E:/load-balancer-lab/storage/app/private/lab-backups').glob('[0-9]'*8+'-'+'[0-9]'*6) if p.is_dir() and (p/'database.sql.gz').is_file()],reverse=True)[:30]}
        if not isinstance(action,str) or not isinstance(target,str) or not ((action in GLOBAL and target=='') or (action in TARGETS and target in TARGETS[action])):
            return {'accepted':False,'message':'Operation or target not allowed.'}
        if active: return {'accepted':False,'message':'Another operation is running.'}
        item={'id':uuid.uuid4().hex,'action':action,'target':target,'actor':str(data.get('actor',''))[:64],'state':'queued','detail':'Waiting for host execution.','created_at':now()}
        history.append(item); del history[:-100]; active=item['id']; save()
        threading.Thread(target=worker,args=(item,),daemon=True).start()
        return {'accepted':True,'id':active}

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            data=json.loads(self.rfile.readline(8192)); result=handle(data) if isinstance(data,dict) else {'accepted':False}
        except Exception: result={'accepted':False,'message':'Invalid request.'}
        self.wfile.write((json.dumps(result)+'\n').encode())



if __name__ == '__main__':
    import time
    import msvcrt
    import re

    STATE.parent.mkdir(parents=True, exist_ok=True)

    instance = open(STATE.parent / 'broker.lock', 'a+b')
    instance.seek(0)
    try:
        msvcrt.locking(instance.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        raise SystemExit('Control broker already running.')

    save()

    requests = STATE.parent / 'requests'
    responses = STATE.parent / 'responses'

    requests.mkdir(exist_ok=True)
    responses.mkdir(exist_ok=True)

    # Discard queued requests from previous sessions.
    for path in requests.glob('*.json'):
        path.unlink(missing_ok=True)

    print('Docker Desktop control broker running', flush=True)

    while True:
        for path in requests.glob('*.json'):
            if not re.fullmatch(r'[a-f0-9]{32}', path.stem):
                continue

            try:
                if time.time() - path.stat().st_mtime > 15:
                    path.unlink(missing_ok=True)
                    continue

                data = json.loads(path.read_text(encoding='utf-8'))
                path.unlink()

                result = handle(data)

                destination = responses / path.name
                temporary = destination.with_suffix('.tmp')
                temporary.write_text(
                    json.dumps(result),
                    encoding='utf-8'
                )
                os.replace(temporary, destination)

            except Exception:
                path.unlink(missing_ok=True)

        for path in responses.glob('*.json'):
            try:
                if time.time() - path.stat().st_mtime > 60:
                    path.unlink(missing_ok=True)
            except OSError:
                pass

        time.sleep(0.2)