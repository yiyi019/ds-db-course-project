"""运行仅监听 127.0.0.1 的映单服务。无需联网或 SQL Server。"""
import argparse
import hashlib
import io
import json
import mimetypes
import sqlite3
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote,urlsplit

from local_ratings import RatingStore, DEFAULT_DB, Conflict
from prepare import ROOT, SHA, DEFAULT_BATCH, FIVE_BATCH

HOME = '01_双击演示.html'


def archive_data():
    path = next((d/'ml-100k.zip' for d in (ROOT,ROOT.parent.parent) if (d/'ml-100k.zip').is_file()),None)
    if not path:
        raise FileNotFoundError('缺少本地 ml-100k.zip')
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest()!=SHA:
        raise ValueError('原始压缩包摘要不匹配')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        scores = {}
        for row in z.read('ml-100k/u.data').splitlines():
            u,m,r,_ = map(int,row.split())
            scores[u,m] = r
    return blob,scores


def public_files():
    files = {'sql/04_ER.svg','src/stage3.py','src/db.py','experiments/database_page.py'}
    for folder in (ROOT/'web',ROOT/'web/lab',ROOT/'sql',DEFAULT_BATCH/'charts',DEFAULT_BATCH/'baseline'):
        files.update(p.relative_to(ROOT).as_posix() for p in folder.iterdir() if p.is_file()
                     and p.suffix in ('.css','.js','.html','.png','.sql'))
    for batch in (DEFAULT_BATCH,FIVE_BATCH):
        files.update((batch/'stage3'/name).relative_to(ROOT).as_posix() for name in ('database.json','batches.csv'))
    files.update(p.relative_to(ROOT).as_posix() for p in (FIVE_BATCH/'charts').glob('*.png'))
    return files


class LocalServer(ThreadingHTTPServer):
    # 一个页面会同时请求脚本、四张图表和数据。多窗口刷新时不要丢失资源请求。
    request_queue_size = 64


class Handler(BaseHTTPRequestHandler):
    def send(self,status,body,kind='application/json'):
        if kind=='application/json' and not isinstance(body,bytes):
            body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','SAMEORIGIN')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return self.headers.get('Host')==self.server.host and self.headers.get('Sec-Fetch-Site') in (None,'same-origin','none')

    def do_GET(self):
        if not self.allowed():
            return self.send(403,{'error':'仅允许本机访问'})
        name = unquote(urlsplit(self.path).path).lstrip('/')
        if name=='favicon.ico':
            return self.send(204,b'','image/x-icon')
        if name in ('',HOME):
            html = (ROOT/HOME).read_text(encoding='utf8')
            html = html.replace('<main>', '<main inert>').replace('<span id="storageState" role="status"></span>',
                '<span id="storageState" role="status">正在加载本机评分。若长时间无响应，请刷新页面。</span>')
            html = html.replace('<div id="storageMode" hidden>', '<div id="storageMode">')
            html = html.replace('</html>','<script src="web/local.js"></script></html>')
            return self.send(200,html.encode(),'text/html; charset=utf-8')
        if name=='api/archive':
            return self.send(200,self.server.blob,'application/zip')
        if name=='api/state':
            return self.send(200,self.server.store.state())
        if name in self.server.files:
            path = ROOT/name
            if path.is_file() and path.resolve().is_relative_to(ROOT) and not path.is_symlink():
                return self.send(200,path.read_bytes(),mimetypes.guess_type(name)[0] or 'text/plain; charset=utf-8')
        self.send(404,{'error':'没有此资源'})

    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin')!='http://'+self.server.host:
            return self.send(403,{'error':'来源错误'})
        if self.path!='/api/ratings':
            return self.send(404,{'error':'没有此资源'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if self.headers.get_content_type()!='application/json' or not 0<n<=2048:
                raise ValueError('请求格式或长度无效')
            state=self.server.store.apply(json.loads(self.rfile.read(n)))
        except Conflict as exc:
            return self.send(409,{'error':str(exc)})
        except (ValueError,RecursionError):
            return self.send(400,{'error':'无效改分或没有可撤销的记录'})
        except (sqlite3.Error,ArithmeticError,RuntimeError):
            return self.send(500,{'error':'本次提交失败，数据库已回滚'})
        self.send(200,state)


def server(path,port=0):
    blob,scores=archive_data()
    store=RatingStore(path,scores)
    files=public_files()
    http=LocalServer(('127.0.0.1',port),Handler)
    http.host='127.0.0.1:'+str(http.server_port)
    http.store,http.files,http.blob=store,files,blob
    return http


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,default=DEFAULT_DB)
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--open',action='store_true',help='启动成功后用默认浏览器打开')
    args=parser.parse_args()
    with server(args.db,args.port) as http:
        print(f'映单已启动 http://{http.host}/  SQLite {args.db}  按 Ctrl+C 退出',flush=True)
        if args.open:
            import webbrowser
            webbrowser.open('http://'+http.host+'/')
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
