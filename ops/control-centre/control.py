#!/usr/bin/env python3
"""Single-host lab control broker. No arbitrary commands or client supplied paths."""
import datetime, fcntl, json, os, pathlib, socketserver, subprocess, threading, uuid
ROOT = pathlib.Path('/opt/load-balancer-deploy')
SOCKET = pathlib.Path('/var/lib/load-balancer-lab-dashboard/control.sock')
STATE = pathlib.Path('/var/lib/load-balancer-lab-control/history.json')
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
                'curl', '-fsS',
                '--max-time', '5',
                '-o', '/dev/null',
                'http://127.0.0.1:8090/up',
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
    return cmd('bash',str(ROOT/'verify-db-roles.sh'),timeout=180)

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
        cmd('systemctl','start','load-balancer-lab-backup.service',timeout=900)
    elif action == 'restore-test':
        cmd('systemctl','start','load-balancer-lab-restore.service',timeout=900)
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
            except subprocess.SubprocessError:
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
            fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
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
            return {'available':True,'active':active,'history':list(reversed(history[-30:])), 'backups': sorted([p.name for p in pathlib.Path('/var/backups/load-balancer-lab').glob('[0-9]'*8+'-'+'[0-9]'*6) if p.is_dir() and (p/'database.sql.gz').is_file()],reverse=True)[:30]}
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

if __name__=='__main__':
    os.umask(0o077)
    STATE.parent.mkdir(mode=0o700,exist_ok=True)
    save()
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET),Handler) as server:
        # The socket is accessible only to processes able to reach this host directory.
        # Existing PHP containers mount that directory read-only; connecting needs no write mount.
        gid = int(cmd('docker','exec','lab-php-01','id','-g','www-data'))
        os.chown(SOCKET, 0, gid)
        os.chmod(SOCKET,0o660)
        server.serve_forever()
