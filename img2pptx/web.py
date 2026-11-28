"""Local-first HTTP service. Run: python -m img2pptx.web.

Jobs use opaque bearer capabilities; credentials exist only in the worker closure.
One process owns the bounded queue. Put authentication/TLS at a reverse proxy
before exposing this service outside a trusted machine.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, UnidentifiedImageError

from .orchestrate import ReplicateOptions, replicate
from .render import find_pdftoppm, find_soffice
from .slide_size import parse_slide_size
from .vision import OpenAICompatVision

MAX_BODY = 16 * 1024 * 1024
MAX_PIXELS = 24_000_000
STATIC = Path(__file__).parent / 'webui'


def decode_image(value):
    try:
        data = base64.b64decode(value, validate=True)
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError('图片不得超过 2400 万像素')
            if image.format not in {'PNG', 'JPEG', 'WEBP'}:
                raise ValueError('仅支持 PNG、JPEG、WebP')
            image.load()
            out = io.BytesIO()
            image.convert('RGB').save(out, format='PNG')
            return out.getvalue()
    except (binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError('无效或损坏的图片') from exc


class JobService:
    def __init__(self, root, workers=2, capacity=8, runner=replicate):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.slots = threading.BoundedSemaphore(capacity)
        self.lock = threading.Lock()
        self.jobs = {}
        self.runner = runner

    def submit(self, payload):
        key = payload.get('api_key', '')
        model = payload.get('model', '')
        api_base = payload.get('api_base', '').rstrip('/')
        if not all(isinstance(v, str) and v.strip() for v in (key, model, api_base)):
            raise ValueError('请填写 API Key、模型及访问地址')
        parsed = urlsplit(api_base)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('访问地址必须为不含密码或查询参数的 HTTP(S) Base URL')
        rounds = payload.get('max_rounds', 2)
        if type(rounds) is not int or not 0 <= rounds <= 5:
            raise ValueError('校正轮数范围为 0–5')
        slide_size = payload.get('slide_size')
        parse_slide_size(slide_size)
        image = decode_image(payload.get('image', ''))
        if not self.slots.acquire(blocking=False):
            raise OverflowError('队列已满，请稍后再试')
        job_id = secrets.token_urlsafe(24)
        directory = self.root / job_id
        try:
            directory.mkdir()
            source = directory / 'source.png'
            source.write_bytes(image)
            with self.lock:
                self.jobs[job_id] = {'status': 'queued', 'created': time.time()}
            self.pool.submit(self._run, job_id, source, key, api_base, model, rounds, slide_size)
        except Exception:
            self.slots.release()
            raise
        return job_id

    def _run(self, job_id, source, key, api_base, model, rounds, slide_size):
        try:
            with self.lock:
                self.jobs[job_id]['status'] = 'running'
            result = self.runner(str(source), ReplicateOptions(
                vision=OpenAICompatVision(api_base=api_base, api_key=key, model=model),
                store_root=str(source.parent / 'tasks'), out_dir=str(source.parent / 'deliver'),
                max_refine_rounds=rounds, score_l2=True,
                slide_size=slide_size,
            ))
            with self.lock:
                self.jobs[job_id].update(status='completed', result=result)
        except Exception:
            # Provider exceptions may contain echoed credentials or request bodies.
            with self.lock:
                self.jobs[job_id].update(status='failed', error='转换失败，请检查模型视觉能力、API 配置、额度与渲染依赖。')
        finally:
            self.slots.release()

    def get(self, job_id):
        with self.lock:
            row = self.jobs.get(job_id)
            return dict(row) if row else None

    def close(self):
        self.pool.shutdown(wait=True)


def make_handler(service, origins=()):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # URLs contain job capabilities; never write them to access logs.

        def allowed(self):
            origin = self.headers.get('Origin')
            same = f'http://{self.headers.get("Host", "")}'
            return not origin or origin in origins or origin == same

        def send(self, status, body, content_type='application/json'):
            self.send_response(status)
            origin = self.headers.get('Origin')
            if origin and self.allowed():
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Vary', 'Origin')
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def json(self, status, data):
            self.send(status, json.dumps(data, ensure_ascii=False).encode())

        def do_OPTIONS(self):
            if not self.allowed():
                return self.json(403, {'error': 'Origin 不在允许列表'})
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin', self.headers.get('Origin', ''))
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type')
            self.send_header('Vary', 'Origin')
            self.end_headers()

        def do_POST(self):
            if not self.allowed():
                return self.json(403, {'error': 'Origin 不在允许列表'})
            if self.path != '/api/jobs':
                return self.json(404, {'error': 'Not found'})
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.json(415, {'error': '需要 application/json'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= MAX_BODY:
                    return self.json(413, {'error': '请求不得超过 16 MB'})
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError('需要 JSON 对象')
                if not find_soffice() or not find_pdftoppm():
                    return self.json(503, {'error': '后端缺少 LibreOffice 或 pdftoppm'})
                self.json(202, {'id': service.submit(payload)})
            except OverflowError as exc:
                self.json(429, {'error': str(exc)})
            except (ValueError, TypeError) as exc:
                self.json(400, {'error': str(exc)})
            except Exception:
                self.json(500, {'error': '服务内部错误'})

        def do_GET(self):
            if not self.allowed():
                return self.json(403, {'error': 'Origin 不在允许列表'})
            path = urlsplit(self.path).path
            if path == '/api/health':
                return self.json(200, {'ready': bool(find_soffice() and find_pdftoppm())})
            if path in {'/', '/index.html', '/app.js', '/style.css'}:
                name = 'index.html' if path == '/' else path[1:]
                mime = {'html': 'text/html; charset=utf-8', 'js': 'text/javascript', 'css': 'text/css'}
                return self.send(200, (STATIC / name).read_bytes(), mime[name.split('.')[-1]])
            parts = path.strip('/').split('/')
            if len(parts) in {3, 4} and parts[:2] == ['api', 'jobs']:
                row = service.get(parts[2])
                if not row:
                    return self.json(404, {'error': '任务不存在或服务已重启'})
                result = row.pop('result', None)
                if len(parts) == 3:
                    if result:
                        row.update(gate=result.gate, warnings=result.warnings,
                                   metrics=result.metrics, timings=result.timings)
                    return self.json(200, row)
                if result:
                    files = {'pptx': (result.pptx, 'application/vnd.openxmlformats-officedocument.presentationml.presentation'),
                             'preview': (result.preview, 'image/png'),
                             'report': (result.delivery_report_path, 'application/json')}
                    if parts[3] in files:
                        filename, mime = files[parts[3]]
                        return self.send(200, Path(filename).read_bytes(), mime)
            self.json(404, {'error': 'Not found'})
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=7860)
    parser.add_argument('--root', default='output/web')
    parser.add_argument('--allow-origin', action='append', default=[])
    args = parser.parse_args()
    service = JobService(args.root)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(service, args.allow_origin))
    server.daemon_threads = True
    print(f'img2pptx Web UI: http://{args.host}:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.close()


if __name__ == '__main__':
    main()
