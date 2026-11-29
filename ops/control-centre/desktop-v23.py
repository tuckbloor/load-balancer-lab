"""Windows-hosted collector and restricted broker for the existing Docker Desktop lab."""
import concurrent.futures as cf
import contextlib
import datetime as dt
import gzip
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess as sp
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'storage/app/private/lab-dashboard-v23'
STATE = DATA / 'history.json'
STOPPED = DATA / 'stopped-replicas.json'
BACKUPS = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'LoadBalancerLab' / 'backups'
DOCKER = ['docker', '--context', 'desktop-linux']
COMPOSE = DOCKER + ['compose', '-f', 'compose.yaml', '-f', 'compose.override.yaml', '-f', 'compose.recovery.yaml']
NODES = ('01', '02', '03', '04')
DB = 'load_balancer_lab'
GATEWAY = 'http://127.0.0.1:8190/up'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOCK = threading.RLock()
ACTIVE = None
HISTORY = []
PROJECT = None
EXPECTED = 22
TARGETS = {**{a: NODES for a in ('app-start','app-stop','app-restart','db-start','db-stop','db-restart')},
           **{a: ('01','02') for a in ('lb-start','lb-stop')}}
GLOBAL = ('backup','restore-test','db-verify','rolling-restart')


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def call(*args, timeout=30, input=None):
    result = sp.run([str(x) for x in args], cwd=ROOT, input=input, text=True,
                    encoding='utf-8', errors='replace', stdout=sp.PIPE,
                    stderr=sp.PIPE, timeout=timeout)
    if result.returncode:
        # Avoid returning raw credentials or command output to the browser.
        raise RuntimeError(f'Command failed ({result.returncode}): {Path(str(args[0])).name}.')
    return result.stdout.strip()


def docker(*args, timeout=30, input=None):
    return call(*DOCKER, *args, timeout=timeout, input=input)


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + secrets.token_hex(8) + '.tmp')
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        for attempt in range(15):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 14:
                    raise
                time.sleep(.05)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default


def mysql(n, sql, timeout=12):
    return docker('exec','-i','lab-mysql-'+n,'sh','-c',
                  'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec mysql -uroot -N -B',
                  timeout=timeout, input=sql.rstrip()+'\n')


def inspect(name, fmt):
    return docker('inspect','--format',fmt,name,timeout=10)


def running(name):
    try:
        return inspect(name, '{{.State.Running}}') == 'true'
    except Exception:
        return False


def db_info(n):
    item = dict(name='mysql-'+n, online=False, role='Unknown', replication='Unknown',
                server_id=None, read_only=None, super_read_only=None, gtid_caught_up=None,
                receiver=None, applier=None, worker_errors=None, source_uuid=None, uuid=None)
    try:
        raw = mysql(n, "SELECT CONCAT_WS('|',@@server_id,@@read_only,@@super_read_only,@@server_uuid,@@GLOBAL.gtid_executed);")
        sid, ro, sro, server_uuid, gtid = raw.replace('\\n','').split('|',4)
        item.update(online=True, server_id=int(sid), read_only=ro=='1', super_read_only=sro=='1',
                    uuid=server_uuid, gtid=gtid,
                    role='Primary' if (ro,sro)==('0','0') else 'Replica' if (ro,sro)==('1','1') else 'Unknown')
        if item['role']=='Primary':
            item['replication']='Source'
        elif item['role']=='Replica':
            raw = mysql(n, """SELECT CONCAT_WS('|',
            (SELECT COUNT(*) FROM performance_schema.replication_connection_status WHERE SERVICE_STATE='ON' AND LAST_ERROR_NUMBER=0),
            (SELECT COUNT(*) FROM performance_schema.replication_applier_status WHERE SERVICE_STATE='ON'),
            (SELECT COUNT(*) FROM performance_schema.replication_applier_status_by_worker WHERE LAST_ERROR_NUMBER<>0),
            (SELECT COALESCE(MAX(SOURCE_UUID),'') FROM performance_schema.replication_connection_status WHERE SERVICE_STATE='ON'));""")
            receiver, applier, errors, source = raw.split('|',3)
            item.update(receiver=int(receiver), applier=int(applier), worker_errors=int(errors), source_uuid=source,
                        replication='Healthy' if (receiver,applier,errors)==('1','1','0') else 'Unhealthy')
    except Exception:
        pass
    return item


def valid_gtid(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[0-9a-fA-F:,.\-\s]*',value)) and len(value)<100000


def databases(check_gtid=True):
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        rows=list(ex.map(db_info,NODES))
    primary=[x for x in rows if x['online'] and x['role']=='Primary']
    if len(primary)==1:
        p=primary[0]
        for row in rows:
            if row['role']=='Replica' and row['source_uuid'] != p['uuid']:
                row['replication']='Wrong source' if row['source_uuid'] else 'Unhealthy'
        if check_gtid and valid_gtid(p.get('gtid')):
            def check(row):
                if row['role']=='Replica' and row['replication']=='Healthy':
                    try:
                        gtid=re.sub(r'\s+','',p['gtid'])
                        row['gtid_caught_up']=mysql(row['name'][-2:],f"SELECT GTID_SUBSET('{gtid}',@@GLOBAL.gtid_executed);")=='1'
                    except Exception:
                        pass
            with cf.ThreadPoolExecutor(max_workers=4) as ex:
                list(ex.map(check,rows))
    return rows


def redis_info(name):
    item=dict(name=name,online=False,role='Unknown')
    try:
        result=docker('exec',name,'sh','-c','export REDISCLI_AUTH="$REDIS_PASSWORD"; redis-cli --raw ROLE',timeout=8)
        role=result.splitlines()[0]
        if role in ('master','slave'):
            item.update(online=True,role='Primary' if role=='master' else 'Replica')
    except Exception:
        pass
    return item


def http_check():
    start=time.monotonic()
    try:
        with OPENER.open(GATEWAY,timeout=5) as response:
            status=response.status
    except urllib.error.HTTPError as err:
        status=err.code
    except Exception:
        return None,None
    return status,round((time.monotonic()-start)*1000,2)


def gateway():
    good=0
    for _ in range(20):
        if http_check()[0]==200:
            good+=1
            if good>=3:
                return
        else:
            good=0
        time.sleep(1)
    raise RuntimeError('Gateway readiness failed; recovery required.')


def project_config():
    global PROJECT, EXPECTED
    PROJECT=inspect('lab-php-01','{{index .Config.Labels "com.docker.compose.project"}}')
    if not PROJECT or PROJECT=='<no value>':
        raise RuntimeError('Cannot identify the existing Compose project.')
    names=call(*COMPOSE,'config','--services',timeout=30).splitlines()
    if not names:
        raise RuntimeError('Cannot determine expected Compose services.')
    EXPECTED=len(names)


def containers():
    raw=docker('ps','-a','--filter','label=com.docker.compose.project='+PROJECT,'--format','{{json .}}')
    rows=[]
    for line in raw.splitlines():
        item=json.loads(line)
        name=item['Names']
        if not name.startswith('lab-') or name.startswith('lab-mysql-candidate'):
            continue
        rows.append(dict(name=name,image=item['Image'],state=item['State'],status=item['Status'],cpu=None,memory=None,hostname=None))
    live=[r['name'] for r in rows if r['state']=='running']
    if live:
        try:
            stats={x['Name']:x for x in map(json.loads,docker('stats','--no-stream','--format','{{json .}}',*live,timeout=25).splitlines())}
            for row in rows:
                stat=stats.get(row['name'])
                if stat:
                    row.update(cpu=stat['CPUPerc'],memory=stat['MemUsage'])
        except Exception:
            pass
    for row in rows:
        if row['name'].startswith('lab-php-'):
            try:
                row['hostname']=inspect(row['name'],'{{.Config.Hostname}}')
            except Exception:
                pass
    return sorted(rows,key=lambda x:x['name'])


def inventory():
    if not BACKUPS.exists():
        return []
    return sorted((p.name for p in BACKUPS.iterdir() if p.is_dir() and re.fullmatch(r'\d{8}-\d{6}',p.name) and (p/'database.sql.gz').is_file()),reverse=True)[:30]


def snapshot():
    global PROJECT
    if not PROJECT:
        project_config()
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        c=ex.submit(containers)
        d=ex.submit(databases)
        h=ex.submit(http_check)
        redis=[ex.submit(redis_info,n) for n in ('lab-redis','lab-redis-02','lab-redis-03')]
        rows=c.result(); dbs=d.result(); status,ms=h.result()
        caches=[r.result() for r in redis]
    backups=inventory()
    result=dict(updated_at=now(),expected_containers=EXPECTED,running_containers=sum(x['state']=='running' for x in rows),
                containers=rows,mysql=dbs,redis=caches,mysql_primary_count=sum(x['online'] and x['role']=='Primary' for x in dbs),
                http_status=status,response_ms=ms,latest_backup=backups[0] if backups else None)
    atomic(DATA/'status.json',result)


def collect_loop():
    while True:
        try:
            snapshot()
        except Exception as e:
            print('Monitoring refresh failed:',type(e).__name__,str(e),flush=True)
        time.sleep(15)


def pair(n):
    return 'lab-php-'+n,'lab-nginx-'+n


def healthy_pair(n):
    try:
        if not all(running(x) for x in pair(n)):
            return False
        docker('exec','lab-nginx-'+n,'wget','-q','-T','5','-O','/dev/null','http://127.0.0.1/up',timeout=12)
        return True
    except Exception:
        return False


def wait_pair(n):
    for _ in range(30):
        if healthy_pair(n): return
        time.sleep(2)
    raise RuntimeError('Application pair did not pass readiness checks.')


def app(action,n):
    php,nginx=pair(n)
    if action=='app-start':
        docker('start',php,nginx); wait_pair(n); gateway(); return
    if sum(healthy_pair(x) for x in NODES if x!=n)<2:
        raise RuntimeError('Blocked: at least two other healthy application servers are required.')
    try:
        docker('stop','--time','15',nginx,timeout=35)
        gateway()
        docker('stop','--time','15',php,timeout=35)
        gateway()
        if action=='app-restart':
            docker('start',php,nginx); wait_pair(n); gateway()
    except Exception as error:
        try:
            docker('start',php,nginx); wait_pair(n); gateway()
        except Exception as recovery:
            raise RuntimeError('Application operation failed and recovery could not be verified.') from recovery
        raise RuntimeError('Application operation failed; original pair recovered.') from error


def verify_db(rows=None, require_gtid=True):
    rows=databases() if rows is None else rows
    if len([r for r in rows if r['online'] and r['role']=='Primary'])!=1:
        raise RuntimeError('Expected exactly one writable database.')
    if any(not r['online'] or r['role']=='Unknown' or (r['role']=='Replica' and (r['replication']!='Healthy' or (require_gtid and r['gtid_caught_up'] is not True))) for r in rows):
        raise RuntimeError('One or more replicas are unavailable, unhealthy or not caught up to the captured primary GTID.')
    return '; '.join(f"{r['name']}: {r['role']} / {r['replication']}" for r in rows)


def stopped_records():
    return read_json(STOPPED,{})


def db_stop(n):
    name='lab-mysql-'+n
    rows=databases()
    verify_db(rows)
    row=next(r for r in rows if r['name']=='mysql-'+n)
    if row['role']!='Replica' or row['read_only'] is not True or row['super_read_only'] is not True:
        raise RuntimeError('Blocked: only a confirmed read-only replica can be stopped. Primary shutdown is prohibited.')
    # The read-only flags must survive a container restart; never start a potential second writer.
    persisted=mysql(n,"SELECT CONCAT(LOWER(VARIABLE_NAME),'=',UPPER(VARIABLE_VALUE)) FROM performance_schema.persisted_variables WHERE LOWER(VARIABLE_NAME) IN ('read_only','super_read_only');")
    flags=dict(x.split('=',1) for x in persisted.splitlines() if '=' in x)
    if any(flags.get(k) not in ('ON','1') for k in ('read_only','super_read_only')):
        raise RuntimeError('Blocked: the replica read-only settings are not confirmed persistent. No database stopped.')
    ident=inspect(name,'{{.Id}}')
    records=stopped_records()
    records[n]=dict(id=ident,uuid=row['uuid'],stopped_at=now())
    atomic(STOPPED,records)
    try:
        docker('stop','--time','30',name,timeout=50)
        if running(name):
            raise RuntimeError('Replica is still running.')
        gateway()
    except Exception as e:
        # Restore the stopped replica if the basic entry-point check fails.
        try:
            db_start(n)
        except Exception as recovery:
            raise RuntimeError('Replica stop failed; recovery requires inspection. No primary was stopped.') from recovery
        raise RuntimeError('Replica stop failed; replica recovered.') from e
    return f'MySQL {n} stopped. Primary and two other replicas were verified before stop. Application database requests may still be affected.'


def db_start(n):
    name='lab-mysql-'+n
    records=stopped_records()
    record=records.get(n)
    if not record or inspect(name,'{{.Id}}')!=record.get('id'):
        raise RuntimeError('Blocked: no matching verified replica shutdown record. Start requires manual role verification.')
    started_here = not running(name)
    if started_here:
        other=databases(False)
        if sum(r['online'] and r['role']=='Primary' for r in other)!=1:
            raise RuntimeError('Blocked: one live primary must be confirmed before starting the replica.')
        docker('start',name,timeout=40)
    deadline=time.monotonic()+240
    while time.monotonic()<deadline:
        rows=databases()
        row=next(r for r in rows if r['name']=='mysql-'+n)
        if row['online'] and (row['uuid']!=record['uuid'] or row['role']!='Replica'):
            if started_here:
                docker('stop','--time','30',name,timeout=50)
                raise RuntimeError('Replica returned with an unexpected identity or writable role; stopped for safety.')
            raise RuntimeError('Blocked: the already running database has an unexpected role or identity. No shutdown issued.')
        if row['online'] and row['role']=='Replica' and row['replication']=='Healthy' and row['gtid_caught_up'] is True:
            records.pop(n,None); atomic(STOPPED,records); gateway()
            return f'MySQL {n} started, confirmed read-only and caught up to the sampled primary GTID.'
        time.sleep(2)
    raise RuntimeError('Replica start issued, but replication catch-up could not be verified. Inspect database status.')


def db_restart(n):
    db_stop(n)
    return db_start(n)


def backup():
    rows=databases(False)
    primary=[r for r in rows if r['online'] and r['role']=='Primary']
    if len(primary)!=1:
        raise RuntimeError('Blocked: backup requires one confirmed primary.')
    name='lab-mysql-'+primary[0]['name'][-2:]
    BACKUPS.mkdir(parents=True,exist_ok=True)
    stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    target=BACKUPS/stamp
    target.mkdir(exist_ok=False)
    partial=target/'database.sql.gz.part'
    try:
        # SQL only; never put database dumps or credentials in the PHP bind mount.
        args=DOCKER+['exec',name,'sh','-c','export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec mysqldump -uroot --single-transaction --quick --routines --triggers --events --no-tablespaces --set-gtid-purged=OFF --databases load_balancer_lab']
        with (target/'dump.stderr').open('wb') as err, gzip.open(partial,'wb') as out:
            proc=sp.Popen(args,cwd=ROOT,stdout=sp.PIPE,stderr=err)
            try:
                # A timer bounds the child execution without buffering the dump in memory.
                timer=threading.Timer(900,proc.kill); timer.start()
                try:
                    shutil.copyfileobj(proc.stdout,out,1024*1024)
                    if proc.wait()!=0: raise RuntimeError('MySQL dump failed.')
                finally: timer.cancel()
            finally:
                if proc.poll() is None: proc.kill(); proc.wait()
        size=0
        with gzip.open(partial,'rb') as source:
            for block in iter(lambda:source.read(1024*1024),b''): size+=len(block)
        if size<100: raise RuntimeError('Backup archive is unexpectedly empty.')
        atomic(target/'metadata.json',dict(created_at=now(),source=name,server_uuid=primary[0]['uuid'],database=DB,uncompressed_bytes=size,scope='SQL only'))
        os.replace(partial,target/'database.sql.gz')
        with contextlib.suppress(OSError): (target/'dump.stderr').unlink()
        return 'Database SQL backup created and gzip integrity verified: '+stamp+'. Run isolated restore test to verify recovery.'
    except Exception:
        with contextlib.suppress(OSError): partial.unlink()
        raise


def restore_test():
    backups=inventory()
    if not backups: raise RuntimeError('No Windows SQL backup exists. Run backup first.')
    archive=BACKUPS/backups[0]/'database.sql.gz'
    candidate='lab-mysql-candidate-'+secrets.token_hex(6)
    volume=candidate+'-data'
    label='com.load-balancer-lab.restore-test='+candidate
    # Use the same base MySQL version, not the primary image/config (which may have replication settings).
    version=docker('exec','lab-mysql-01','mysqld','--version').split('Ver ')[-1].split()[0]
    if not re.fullmatch(r'8\.4\.\d+',version): raise RuntimeError('Cannot identify MySQL 8.4 version for isolated restore.')
    base='mysql:8.4'
    # No pull, no external network, no host ports, no production volume.
    docker('image','inspect',base,timeout=15)
    password=secrets.token_hex(32)
    created=False; volume_created=False
    try:
        docker('volume','create','--label',label,volume); volume_created=True
        env=os.environ.copy(); env['MYSQL_ROOT_PASSWORD']=password
        result=sp.run(DOCKER+['run','-d','--pull','never','--network','none','--name',candidate,'--label',label,'-e','MYSQL_ROOT_PASSWORD','--mount',f'type=volume,src={volume},dst=/var/lib/mysql',base],cwd=ROOT,env=env,stdout=sp.PIPE,stderr=sp.PIPE,timeout=60)
        if result.returncode: raise RuntimeError('Isolated restore container could not be created.')
        created=True
        candidate_version=docker('exec',candidate,'mysqld','--version').split('Ver ')[-1].split()[0]
        if candidate_version!=version: raise RuntimeError('Local isolated MySQL image does not match the existing MySQL version.')
        sqlcmd='export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec mysql -uroot -N -B'
        for _ in range(60):
            try:
                if docker('exec','-i',candidate,'sh','-c',sqlcmd,input='SELECT 1;\n',timeout=5)=='1': break
            except Exception: pass
            time.sleep(2)
        else: raise RuntimeError('Isolated MySQL did not become ready.')
        proc=sp.Popen(DOCKER+['exec','-i',candidate,'sh','-c',sqlcmd],cwd=ROOT,stdin=sp.PIPE,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        timer=threading.Timer(900,proc.kill); timer.start()
        try:
            with gzip.open(archive,'rb') as source: shutil.copyfileobj(source,proc.stdin,1024*1024)
            proc.stdin.close()
            if proc.wait()!=0: raise RuntimeError('SQL import into isolated database failed.')
        finally:
            timer.cancel()
            if proc.poll() is None: proc.kill(); proc.wait()
        result=docker('exec','-i',candidate,'sh','-c',sqlcmd,input="SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='load_balancer_lab'; SELECT COUNT(*) FROM load_balancer_lab.users; SELECT COUNT(*) FROM load_balancer_lab.migrations;\n")
        tables,users,migrations=map(int,result.splitlines())
        if tables<1 or migrations<1: raise RuntimeError('Isolated restore missing expected Laravel tables or migrations.')
        return f'Isolated restore passed: {tables} tables, {users} users, {migrations} migrations. Live databases untouched.'
    finally:
        # Only resources generated by this operation, and only after label verification.
        if created:
            try:
                if inspect(candidate,'{{index .Config.Labels "com.load-balancer-lab.restore-test"}}')==candidate:
                    docker('rm','-f',candidate,timeout=40)
            except Exception: print('Isolated restore container requires cleanup:',candidate,flush=True)
        if volume_created:
            try:
                if docker('volume','inspect','--format','{{index .Labels "com.load-balancer-lab.restore-test"}}',volume)==candidate:
                    docker('volume','rm',volume,timeout=30)
            except Exception: print('Isolated restore volume requires cleanup:',volume,flush=True)


def execute(action,target,progress):
    if action=='db-verify': return verify_db()
    if action=='db-stop': return db_stop(target)
    if action=='db-start': return db_start(target)
    if action=='db-restart': return db_restart(target)
    if action=='backup': return backup()
    if action=='restore-test': return restore_test()
    if action in ('app-start','app-stop','app-restart'):
        app(action,target); return 'Application operation passed readiness checks.'
    if action=='rolling-restart':
        for n in NODES:
            progress('Restarting and checking application '+n); app('app-restart',n)
        return 'All four application pairs restarted and passed readiness checks.'
    if action in ('lb-start','lb-stop'):
        name='lab-haproxy-'+target
        if action=='lb-start': docker('start',name); gateway(); return 'Load balancer started; gateway readiness passed.'
        other='lab-haproxy-'+('02' if target=='01' else '01')
        if not running(other): raise RuntimeError('Blocked: other load balancer is offline.')
        try:
            docker('stop','--time','15',name,timeout=35); gateway()
        except Exception as e:
            try: docker('start',name); gateway()
            except Exception: raise RuntimeError('Load balancer stop failed and gateway recovery was not verified.') from e
            raise RuntimeError('Load balancer stop failed; original load balancer restarted.') from e
        return 'Load balancer stopped; gateway readiness passed.'
    raise RuntimeError('Unsupported operation.')


def save():
    atomic(STATE,HISTORY[-100:])


def worker(item):
    global ACTIVE
    def progress(detail):
        with LOCK: item['detail']=detail; save()
    try:
        with LOCK: item['state']='running'; save()
        detail=execute(item['action'],item['target'],progress)
        with LOCK: item.update(state='passed',detail=detail)
    except Exception as e:
        with LOCK: item.update(state='failed',detail=str(e)[:500] if isinstance(e,RuntimeError) else 'Operation failed or timed out; inspect the host and infrastructure.')
        print('Operation failed:',item['action'],type(e).__name__,flush=True)
    finally:
        with LOCK:
            item['finished_at']=now(); ACTIVE=None
            try: save()
            except Exception as e: print('History write failed:',type(e).__name__,flush=True)


def handle(data,ident):
    global ACTIVE
    if not isinstance(data,dict): return dict(accepted=False,message='Invalid request.')
    action=data.get('action'); target=data.get('target','')
    with LOCK:
        if action=='status':
            return dict(available=True,active=ACTIVE,history=list(reversed(HISTORY[-30:])),backups=inventory(),stopped_replicas=list(stopped_records()),version='2.3')
        if not isinstance(action,str) or not isinstance(target,str) or not ((action in GLOBAL and target=='') or (action in TARGETS and target in TARGETS[action])):
            return dict(accepted=False,message='Operation or target not allowed.')
        if any(x['id']==ident for x in HISTORY): return dict(accepted=True,id=ident)
        if ACTIVE: return dict(accepted=False,message='Another operation is running.')
        item=dict(id=ident,action=action,target=target,actor=str(data.get('actor',''))[:64],state='queued',detail='Waiting for host execution.',created_at=now())
        HISTORY.append(item); del HISTORY[:-100]; ACTIVE=ident
        try: save()
        except Exception:
            ACTIVE=None; HISTORY.remove(item); raise
        threading.Thread(target=worker,args=(item,),daemon=True).start()
        return dict(accepted=True,id=ident)


def main():
    global HISTORY
    DATA.mkdir(parents=True,exist_ok=True)
    # Lock lives for the process lifetime. No elevated privileges required.
    lockfile=open(DATA/'service.lock','a+b')
    lockfile.seek(0,os.SEEK_END)
    if lockfile.tell()==0: lockfile.write(b'0'); lockfile.flush()
    lockfile.seek(0)
    try: msvcrt.locking(lockfile.fileno(),msvcrt.LK_NBLCK,1)
    except OSError: raise SystemExit('V2.3 service is already running.')
    for d in ('requests','responses','processing'): (DATA/d).mkdir(exist_ok=True)
    # Never replay queued operations after a host service restart.
    for d in ('requests','responses','processing'):
        for path in (DATA/d).glob('*.json'):
            with contextlib.suppress(OSError): path.unlink()
    HISTORY=read_json(STATE,[])[-100:]
    for item in HISTORY:
        if item.get('state') in ('running','queued'):
            item.update(state='interrupted',detail='Host service restarted; inspect infrastructure before retrying.',finished_at=now())
    save()
    threading.Thread(target=collect_loop,daemon=True).start()
    print('Docker Desktop V2.3 collector and control broker running.',flush=True)
    while True:
        for path in (DATA/'requests').glob('*.json'):
            if not re.fullmatch(r'[a-f0-9]{32}',path.stem): continue
            claimed=DATA/'processing'/path.name
            try:
                os.replace(path,claimed)
            except OSError:
                continue
            try:
                if time.time()-claimed.stat().st_mtime>15 or claimed.stat().st_size>8192: continue
                data=read_json(claimed,{})
                result=handle(data,claimed.stem)
                atomic(DATA/'responses'/path.name,result)
            except Exception as e:
                print('Broker request failed:',type(e).__name__,flush=True)
                with contextlib.suppress(Exception): atomic(DATA/'responses'/path.name,dict(accepted=False,message='Control broker could not complete the request.'))
            finally:
                with contextlib.suppress(OSError): claimed.unlink()
        for path in (DATA/'responses').glob('*.json'):
            try:
                if time.time()-path.stat().st_mtime>60: path.unlink()
            except OSError: pass
        time.sleep(.15)


if __name__=='__main__': main()
