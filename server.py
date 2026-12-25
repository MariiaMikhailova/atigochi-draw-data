"""АТИгочи. Python 3.9+, only stdlib. Run from a dedicated GitHub Codespace."""
import csv, hashlib, io, json, os, queue, re, secrets, subprocess, threading, time, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
HEROES = ['Фурик','Рыжик','Пакетыч']
SPACE = os.getenv('CODESPACE_NAME')
DOMAIN = os.getenv('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN','app.github.dev')
def origin(port):
    return f'https://{SPACE}-{port}.{DOMAIN}' if SPACE else f'http://127.0.0.1:{port}'

def new_draw():
    return dict(room=secrets.token_hex(16), entries=[], wins=[])

def encode(d):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['Билет','Ник','Попутчик','Призовой рейс'])
    for n, (_,name,hero) in enumerate(d['entries'],1):
        w.writerow([n,name,HEROES[hero],d['wins'].index(n)//2+1 if n in d['wins'] else ''])
    return buf.getvalue()

def git(*args):
    return subprocess.run(['git',*args],check=True,capture_output=True,text=True,timeout=18,
        env={**os.environ,'GIT_TERMINAL_PROMPT':'0'}).stdout.strip()

def persist(d):
    # The random client token stays on the participant device. Only its digest is stored.
    files={'participants.csv': encode(d), 'draw.json':json.dumps(d,ensure_ascii=False,indent=2)+'\n'}
    for key,value in files.items():
        tmp=Path(key+'.tmp')
        tmp.write_text(value,encoding='utf-8')
        tmp.replace(key)
    git('add','--',*files)
    if git('diff','--cached','--name-only','--',*files):
        git('-c','user.name=Atigochi','-c','user.email=atigochi@users.noreply.github.com','commit','--only','-m','Обновить билеты и результаты','--',*files)
    git('push','origin','HEAD:refs/heads/main')

def view(d):
    link='https://mariiamikhailova.github.io/atigochi-draw/#join'
    return dict(id=d['room'],url=link,wins=d['wins'],list=[
        dict(n=i,name=name,hero=hero) for i,(_,name,hero) in enumerate(d['entries'],1)])

def apply(d,action,r):
    if r.get('room')!=d['room']:
        return {'error':'Сканируйте новый QR-код.'}
    if action=='join':
        raw=r.get('id')
        if type(raw)!=str or not re.fullmatch('[a-f0-9]{32}',raw) or r.get('consent') is not True:
            return {'error':'Подтвердите согласие на публикацию.'}
        key=hashlib.sha256((d['room']+raw).encode()).hexdigest()
        rows=d['entries']
        for n,(token,name,hero) in enumerate(rows,1):
            if key==token:return dict(ticket=dict(n=n,name=name,hero=hero))
        if d['wins']:return {'error':'Регистрация завершена'}
        name,hero=r.get('name'),r.get('hero')
        if type(name)!=str or type(hero)!=int or not 0<=hero<3:
            return {'error':'Проверьте заявку'}
        name=re.sub(' +',' ',unicodedata.normalize('NFC',name.strip()))
        if not re.fullmatch(r'[^\W_][\w .’-]{0,21}',name):
            return {'error':'Введите ник до 22 символов, начиная с буквы или цифры.'}
        if any(nick.casefold()==name.casefold() for _,nick,_ in rows):
            return {'error':'Ник занят. Добавьте букву или цифру.'}
        if len(rows)>=2000:return {'error':'Все билеты выданы'}
        rows.append([key,name,hero])
        return dict(ticket=dict(n=len(rows),name=name,hero=hero))
    if action=='round':
        if len(d['entries'])<6:return {'error':'Нужно 6 участников'}
        if r.get('step')==len(d['wins'])<6:
            pool=[i for i in range(1,len(d['entries'])+1) if i not in d['wins']]
            d['wins']+=secrets.SystemRandom().sample(pool,2)
    if action=='reset' and len(d['wins'])==6:
        d.update(new_draw())
    return view(d)

jobs=queue.Queue(256)
def writer():
    global current,healthy
    import copy
    while True:
        batch=[jobs.get()]
        time.sleep(.65)
        while not jobs.empty():batch.append(jobs.get_nowait())
        trial=copy.deepcopy(current)
        try:
            answers=[apply(trial,a,r) for a,r,_ in batch]
            if trial!=current or not healthy:
                # A failed push is retried before later batches can receive tickets.
                while True:
                    try:
                        persist(trial)
                        break
                    except Exception as exc:
                        healthy=False
                        print('GitHub sync failed:',type(exc).__name__,flush=True)
                        time.sleep(8)
                current=trial
                healthy=True
            for (_,_,q),result in zip(batch,answers):q.put(result)
        except Exception as exc:
            print('Invalid batch:',type(exc).__name__,flush=True)
            for _,_,q in batch:q.put({'error':'Не удалось обработать заявку'})

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(45)
    def reply(self,obj,code=200):
        html=isinstance(obj,bytes)
        body=obj if html else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
        if self.server.server_port == 8000 and self.path == '/status':
            self.send_header('Access-Control-Allow-Origin','https://mariiamikhailova.github.io')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        try:self.wfile.write(body)
        except OSError:pass
    def do_GET(self):
        if self.server.server_port == 8000 and self.path == '/status':
            draw = current
            return self.reply({'room': draw['room'], 'open': healthy and not draw['wins'], 'healthy': healthy})

        if self.path=='/host' and self.server.server_port==8001 or self.path=='/' and self.server.server_port==8000:
            return self.reply(PAGE)
        self.reply({},404)
    def do_POST(self):
        port=self.server.server_port
        if self.headers.get('Sec-Fetch-Site','same-origin')!='same-origin' or self.headers.get_content_type()!='application/json':
            return self.reply({},403)
        if self.path!='/join' and (port!=8001 or self.path not in ('/state','/round','/reset')):
            return self.reply({},403)
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=2048:return self.reply({},413)
            r=json.loads(self.rfile.read(size))
            if type(r)!=dict:raise ValueError()
        except (ValueError,RecursionError):return self.reply({},400)
        if self.path=='/state':
            return self.reply(view(current) if healthy else {'error':'Ожидаем запись в GitHub'})
        q=queue.Queue(1)
        try:
            jobs.put_nowait((self.path[1:],r,q))
            self.reply(q.get(timeout=38))
        except (queue.Empty,queue.Full):
            self.reply({'error':'GitHub ещё не подтвердил запись. Повторите с тем же ником.'},503)

class Server(ThreadingHTTPServer):
    request_queue_size=128

if __name__=='__main__':
    PAGE=Path('index.html').read_bytes()
    if git('branch','--show-current')!='main':raise SystemExit('Откройте ветку main')
    public=Server(('127.0.0.1',8000),Handler)
    private=Server(('127.0.0.1',8001),Handler)
    current=json.loads(Path('draw.json').read_text(encoding='utf-8')) if Path('draw.json').exists() else new_draw()
    persist(current)
    healthy=True
    threading.Thread(target=writer,daemon=True).start()
    threading.Thread(target=public.serve_forever,daemon=True).start()
    print('Host:',origin(8001)+'/host',flush=True)
    print('Registration:',origin(8000)+'/',flush=True)
    private.serve_forever()
