# -*- coding: utf-8 -*-
"""Мост к ElevenLabs для ИИ-агентов: предел трат на агента, журнал вызовов, запись файлов только в папку агента.

Запуск:   python el_bridge.py bridge.json                 - сервер (по умолчанию http://127.0.0.1:8291)
          python el_bridge.py bridge.json --issue alpha   - выдать агенту клиент el.mjs и файл пропуска в его папку
          python el_bridge.py bridge.json --report        - сводка по журналу и сверка с учётом

Ключ ElevenLabs берётся только из переменной окружения ELEVENLABS_API_KEY и живёт в памяти этого процесса.
Агент ключа не видит: он предъявляет свой пропуск (заголовок X-Bridge-Pass), мост сам ходит в ElevenLabs.
Необязательный прокси - переменная HTTPS_PROXY. Адрес API можно подменить переменной ELEVENLABS_BASE_URL
(для проверки на локальной заглушке).

Трата вызова = разница subscription.character_count до и после (режим "subscription", по умолчанию),
или заголовок character-cost ответа ("header"), или оценка до вызова ("estimate").
Платные вызовы идут строго по одному. Перед вызовом - оценка цены; если остатка не хватает - отказ.
Только стандартная библиотека Python 3.8+.
"""
import hmac
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
MAX_BODY = 64 * 1024

DEFAULTS = {
    'host': '127.0.0.1',
    'port': 8291,
    'data_dir': 'bridge-data',             # ledger.json и calls.jsonl; путь от папки файла настроек
    'tts_model': 'eleven_multilingual_v2',
    'sfx_model': 'eleven_text_to_sound_v2',
    'output_format': 'mp3_44100_128',
    'max_text': 1000,
    'accounting': 'subscription',          # subscription | header | estimate
    'settle_seconds': 12,                  # сколько ждать, пока счёт подписки обновится после вызова
    'timeout_seconds': 300,
    'prices': {'sfx_per_second': 10, 'sfx_auto': 300},
    'voices': {'categories': ['premade', 'professional'], 'hide_own': True, 'hide_names': [],
               'standard_rate_only': True},
    'agents': {},
}

# права ключа, нужные для каждого запроса (ElevenLabs → Developers → API Keys → права ключа)
NEEDS = {'tts': 'Text to Speech', 'sfx': 'Sound Effects', 'voices': 'Voices - чтение', 'user': 'User - чтение',
         'models': 'Models - доступ'}


class BridgeError(Exception):
    """Ошибка, текст которой можно показать агенту как есть."""


# ------------------------------------------------------------------ настройки

def load_config(path):
    path = Path(path).resolve()
    try:
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        sys.exit(f'нет файла настроек {path}')
    except json.JSONDecodeError as e:
        sys.exit(f'файл настроек {path} - не JSON: {e}')
    cfg = json.loads(json.dumps(DEFAULTS))
    for k, v in raw.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k != 'agents':
            cfg[k].update(v)
        else:
            cfg[k] = v
    base = path.parent
    cfg['data_dir'] = (base / cfg['data_dir']).resolve()
    if cfg['accounting'] not in ('subscription', 'header', 'estimate'):
        sys.exit('accounting: subscription, header или estimate')
    if not cfg['agents']:
        sys.exit('в настройках нет ни одного агента (раздел "agents")')
    passes = set()
    for name, a in cfg['agents'].items():
        p = str(a.get('pass') or '')
        if len(p) < 12:
            sys.exit(f'агент {name}: пропуск "pass" должен быть не короче 12 знаков')
        if p in passes:
            sys.exit(f'агент {name}: пропуск совпадает с пропуском другого агента')
        passes.add(p)
        if not isinstance(a.get('limit'), (int, float)) or a['limit'] < 0:
            sys.exit(f'агент {name}: нужен предел "limit" в кредитах ElevenLabs (число)')
        dirs = a.get('dirs') or []
        if not dirs:
            sys.exit(f'агент {name}: нужен список папок "dirs", куда ему можно писать файлы')
        a['dirs'] = [Path(os.path.realpath(base / d)) for d in dirs]
    return cfg


CFG = None
LEDGER = CALLS = None
paid_lock = threading.Lock()               # платные вызовы - по одному
book_lock = threading.Lock()
_cache = {}


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')


def read_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8-sig'))
    except Exception:
        return default


def write_json(p, data):
    tmp = Path(str(p) + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    for _ in range(10):                    # на Windows антивирус может на миг держать файл
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.3)
    os.replace(tmp, p)


# ------------------------------------------------------------------ ElevenLabs

def api_base():
    return (os.environ.get('ELEVENLABS_BASE_URL') or 'https://api.elevenlabs.io').rstrip('/')


def api_key():
    k = (os.environ.get('ELEVENLABS_API_KEY') or '').strip()
    if not k:
        raise BridgeError('нет ключа: задай переменную окружения ELEVENLABS_API_KEY перед запуском моста')
    return k


def proxy():
    return os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or ''


def proxy_alive(p):
    hp = p.split('://', 1)[-1].split('/', 1)[0].rsplit('@', 1)[-1]
    host, _, port = hp.rpartition(':')
    try:
        with socket.create_connection((host or hp, int(port or 80)), timeout=3):
            return True
    except (OSError, ValueError):
        return False


def opener():
    base, p = api_base(), proxy()
    if base.startswith('https://') and p:
        if not proxy_alive(p):
            raise BridgeError(f'прокси {p} (HTTPS_PROXY) не отвечает - ElevenLabs недоступен. Запусти прокси и повтори.')
        return urllib.request.build_opener(urllib.request.ProxyHandler({'https': p}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))   # без прокси, даже если он задан для http


def explain(code, raw, need):
    try:
        d = json.loads(raw).get('detail')
    except Exception:
        d = None
    if isinstance(d, dict):
        msg, status = d.get('message') or '', d.get('status') or ''
    elif isinstance(d, list):
        msg, status = '; '.join(x.get('msg', '') for x in d if isinstance(x, dict)), ''
    else:
        msg, status = '', ''
    msg = (msg or raw[:200]).replace('\n', ' ')
    if code == 403 or (code == 401 and status in ('missing_permissions', 'permission_denied')):
        return f'у ключа ElevenLabs нет права «{NEEDS.get(need, need)}». Ответ сервиса: {msg}'
    if code in (402, 429) or status in ('quota_exceeded', 'too_many_concurrent_requests'):
        return f'ElevenLabs: кончились кредиты тарифа или лимита ключа, либо слишком много запросов ({code} {status}). Ответ: {msg}'
    if code == 401:
        return f'ElevenLabs не принял ключ (неверный или отозван). Ответ: {msg}'
    if code in (400, 422):
        return f'ElevenLabs отклонил запрос ({code}): {msg}'
    return f'ElevenLabs ответил {code}: {msg}'


def el_request(method, path, body=None, need='tts', accept='application/json', timeout=60):
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    req = urllib.request.Request(api_base() + path, data=data, method=method,
                                 headers={'xi-api-key': api_key(), 'Content-Type': 'application/json', 'Accept': accept})
    try:
        with opener().open(req, timeout=timeout) as r:
            return r.read(), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        raise BridgeError(explain(e.code, e.read().decode('utf-8', errors='replace')[:2000], need)) from None
    except urllib.error.URLError as e:
        raise BridgeError(f'нет связи с ElevenLabs ({api_base()}): {e.reason}') from None
    except (TimeoutError, socket.timeout):
        raise BridgeError(f'ElevenLabs не ответил за {timeout} с') from None


def el_json(path, need):
    raw, _ = el_request('GET', path, need=need)
    return json.loads(raw.decode('utf-8'))


def cached(key, fn, ttl=600):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def allowed_voices():
    vc = CFG['voices']
    hide = [s.lower() for s in vc.get('hide_names') or []]

    def load():
        out = []
        for v in el_json('/v1/voices', 'voices').get('voices', []):
            if vc.get('categories') and v.get('category') not in vc['categories']:
                continue
            if vc.get('hide_own') and v.get('is_owner'):
                continue                   # свои клоны голоса агентам не показываются и не даются
            name = v.get('name') or ''
            if any(h in name.lower() for h in hide):
                continue
            rate = (v.get('sharing') or {}).get('rate')
            if vc.get('standard_rate_only') and rate not in (None, 0, 1, 1.0):
                continue                   # голоса с повышенной ценой не даём
            lb = v.get('labels') or {}
            out.append({'id': v['voice_id'], 'name': name, 'gender': lb.get('gender'), 'age': lb.get('age'),
                        'accent': lb.get('accent'), 'language': lb.get('language'), 'use': lb.get('use_case'),
                        'about': (v.get('description') or lb.get('descriptive') or '')[:120]})
        return out
    return cached('voices', load)


def tts_models():
    def load():
        js = el_json('/v1/models', 'models')
        lst = js if isinstance(js, list) else js.get('models', [])
        return {m['model_id']: float((m.get('model_rates') or {}).get('character_cost_multiplier') or 1.0)
                for m in lst if m.get('can_do_text_to_speech')}
    return cached('models', load, 3600)


def used_count():
    return int(el_json('/v1/user/subscription', 'user')['character_count'])


def find_voice(q):
    vs = allowed_voices()
    ql = (q or '').strip().lower()
    if not ql:
        return None
    for v in vs:
        if v['id'] == q:
            return v
    exact = [v for v in vs if v['name'].lower() == ql or v['name'].lower().split(' - ')[0].strip() == ql]
    if exact:
        return exact[0]
    part = [v for v in vs if ql in v['name'].lower()]
    return part[0] if len(part) == 1 else None


# ------------------------------------------------------------------ агенты, учёт, журнал

def who(token):
    token = (token or '').strip()
    if not token:
        return None
    for name, a in CFG['agents'].items():
        if hmac.compare_digest(str(a['pass']).encode('utf-8'), token.encode('utf-8')):
            return name
    return None


def ledger():
    led = read_json(LEDGER, {})
    for n in CFG['agents']:
        led.setdefault(n, {'spent': 0, 'calls': 0})
    return led


def balance(name):
    e, lim = ledger()[name], CFG['agents'][name]['limit']
    return {'who': name, 'limit': lim, 'spent': e['spent'], 'left': lim - e['spent'], 'calls': e['calls'],
            'dirs': [str(d) for d in CFG['agents'][name]['dirs']],
            'prices': {'tts': 'знаки x множитель модели (список - команда voices)',
                       'sfx_per_second': CFG['prices']['sfx_per_second'], 'sfx_auto_estimate': CFG['prices']['sfx_auto']}}


def log_call(rec):
    with book_lock, open(CALLS, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')


def add_spent(name, credits, call=True):
    with book_lock:
        led = ledger()
        led[name]['spent'] += credits
        if call:
            led[name]['calls'] += 1
        write_json(LEDGER, led)


def ext_for(fmt):
    return '.mp3' if fmt.startswith('mp3') else '.wav' if fmt.startswith('wav') else '.opus' if fmt.startswith('opus') else '.pcm'


def out_path(name, out):
    if not out:
        raise ValueError('не задан --out (куда сохранить файл)')
    p = Path(out)
    if not p.is_absolute():
        raise ValueError('путь --out должен прийти абсолютным (клиент сам дописывает текущую папку)')
    p = Path(os.path.realpath(p))
    roots = CFG['agents'][name]['dirs']
    if not any(_inside(p, r) for r in roots):
        raise ValueError('файл можно писать только внутри своих папок: ' + ', '.join(str(r) for r in roots))
    want = ext_for(CFG['output_format'])
    if p.suffix.lower() != want:
        raise ValueError(f'файл должен быть {want}')
    p.parent.mkdir(parents=True, exist_ok=True)
    if Path(os.path.realpath(p.parent)) != p.parent:
        raise ValueError('путь через ссылку на другую папку не принимается')
    return p


def _inside(p, root):
    try:
        p.relative_to(root)
        return p != root
    except ValueError:
        return False


def save(dest, audio):
    if len(audio) < 500:
        raise BridgeError('ElevenLabs вернул пустой звук')
    tmp = dest.with_name(dest.name + '.part')
    tmp.write_bytes(audio)
    for _ in range(10):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            time.sleep(0.5)
    os.replace(tmp, dest)


def duration(p, nbytes):
    ff = shutil.which('ffprobe')
    if ff:
        try:
            r = subprocess.run([ff, '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(p)],
                               capture_output=True, text=True, timeout=30,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return round(float(r.stdout.strip()), 2)
        except Exception:
            pass
    parts = CFG['output_format'].split('_')            # mp3_44100_128 -> 128 кбит/с, длина примерно
    if parts[0] == 'mp3' and len(parts) == 3 and parts[2].isdigit():
        return round(nbytes * 8 / (int(parts[2]) * 1000), 2)
    return None


def paid(name, cmd, est, call, rec):
    """Платный вызов: оценка → отказ при нехватке → счёт до → вызов → счёт после → учёт → журнал."""
    rec = {'at': now(), 'who': name, 'cmd': cmd, 'estimate': est, **rec}
    mode = CFG['accounting']
    with paid_lock:
        b = balance(name)
        if est > b['left']:
            rec.update({'ok': False, 'credits': 0,
                        'error': f'не хватает кредитов: оценка {est}, осталось {b["left"]} из {b["limit"]}'})
            log_call(rec)
            return 402, {'ok': False, 'error': rec['error'], 'left': b['left']}
        before = None
        if mode == 'subscription':
            try:
                before = used_count()
            except BridgeError as e:
                rec.update({'ok': False, 'credits': 0, 'error': str(e)})
                log_call(rec)
                return 502, {'ok': False, 'error': str(e)}
        fail, hdr, audio, dest = None, {}, b'', None
        try:
            audio, hdr, dest = call()
        except (BridgeError, ValueError, OSError) as e:
            fail = str(e)
        hdr_cost = hdr.get('character-cost') or hdr.get('x-character-count')
        spent = 0
        if mode == 'subscription':
            deadline = time.time() + (CFG['settle_seconds'] if not fail else 3)
            while True:                    # счёт подписки обновляется не мгновенно
                try:
                    spent = used_count() - before
                except BridgeError:
                    pass
                if spent > 0 or time.time() >= deadline:
                    break
                time.sleep(1.5)
        if spent <= 0 and hdr_cost and mode in ('subscription', 'header'):
            try:
                spent = int(math.ceil(float(hdr_cost)))
            except ValueError:
                pass
        if mode == 'estimate' and not fail:
            spent = est
        spent = max(int(spent), 0)
        if fail:                           # даже неудачный вызов мог списать кредиты - учитываем
            if spent:
                add_spent(name, spent, call=False)
            rec.update({'ok': False, 'credits': spent, 'error': fail})
            log_call(rec)
            return 502, {'ok': False, 'error': fail, 'credits': spent}
        add_spent(name, spent)
        dur = duration(dest, len(audio))
        rec.update({'ok': True, 'credits': spent, 'header_cost': hdr_cost, 'file': str(dest), 'duration': dur,
                    'bytes': len(audio), 'request_id': hdr.get('request-id') or hdr.get('history-item-id')})
        log_call(rec)
        return 200, {'ok': True, 'file': str(dest), 'credits': spent, 'estimate': est, 'duration': dur,
                     'left': balance(name)['left']}


def refuse(name, cmd, a, err, code=400):
    log_call({'at': now(), 'who': name, 'cmd': cmd, 'text': str(a.get('text') or '')[:200], 'out': a.get('out'),
              'ok': False, 'credits': 0, 'error': err})
    return code, {'ok': False, 'error': err}


def do_sfx(name, a):
    text = str(a.get('text') or '').strip()
    mx = CFG['max_text']
    if not text or len(text) > mx:
        return refuse(name, 'sfx', a, f'нужно описание звука до {mx} знаков')
    pr = CFG['prices']
    body = {'text': text, 'model_id': CFG['sfx_model']}
    sec = a.get('seconds')
    try:
        if sec not in (None, ''):
            sec = float(sec)
            if not 0.5 <= sec <= 30:
                return refuse(name, 'sfx', a, '--seconds от 0.5 до 30')
            body['duration_seconds'] = sec
            est = math.ceil(sec * pr['sfx_per_second'])
        else:
            sec, est = None, int(pr['sfx_auto'])
        if a.get('loop'):
            body['loop'] = True
        if a.get('influence') not in (None, ''):
            inf = float(a['influence'])
            if not 0 <= inf <= 1:
                return refuse(name, 'sfx', a, '--influence от 0 до 1')
            body['prompt_influence'] = inf
        dest = out_path(name, a.get('out'))
    except ValueError as e:
        return refuse(name, 'sfx', a, str(e))

    def call():
        audio, hdr = el_request('POST', f'/v1/sound-generation?output_format={CFG["output_format"]}', body,
                                need='sfx', accept='audio/mpeg', timeout=CFG['timeout_seconds'])
        save(dest, audio)
        return audio, hdr, dest
    rec = {'text': text, 'seconds': sec, 'loop': bool(a.get('loop')), 'influence': body.get('prompt_influence')}
    return paid(name, 'sfx', est, call, rec)


def do_voice(name, a):
    text = str(a.get('text') or '').strip()
    mx = CFG['max_text']
    if not text or len(text) > mx:
        return refuse(name, 'voice', a, f'нужен текст реплики до {mx} знаков')
    v = find_voice(a.get('voice'))
    if not v:
        return refuse(name, 'voice', a, 'голос не найден среди доступных: смотри команду voices (id или точное имя)')
    models = tts_models()
    model = a.get('model') or CFG['tts_model']
    if model not in models:
        return refuse(name, 'voice', a, f'модель {model} не подходит; можно: {", ".join(models)}')
    try:
        dest = out_path(name, a.get('out'))
    except ValueError as e:
        return refuse(name, 'voice', a, str(e))
    est = math.ceil(len(text) * models[model])
    body = {'text': text, 'model_id': model}
    if a.get('language'):
        body['language_code'] = str(a['language'])

    def call():
        audio, hdr = el_request('POST', f'/v1/text-to-speech/{quote(v["id"], safe="")}?output_format={CFG["output_format"]}',
                                body, need='tts', accept='audio/mpeg', timeout=CFG['timeout_seconds'])
        save(dest, audio)
        return audio, hdr, dest
    rec = {'text': text, 'voice': f'{v["name"]} ({v["id"]})', 'model': model, 'chars': len(text)}
    return paid(name, 'voice', est, call, rec)


# ------------------------------------------------------------------ HTTP

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write('%s %s\n' % (now(), fmt % args))
        sys.stdout.flush()

    def reply(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/status':
            led = ledger()
            return self.reply(200, {'ok': True, 'port': CFG['port'], 'agents': {
                n: {'limit': a['limit'], 'spent': led[n]['spent'], 'left': a['limit'] - led[n]['spent'],
                    'calls': led[n]['calls']} for n, a in CFG['agents'].items()}})
        self.reply(404, {'ok': False, 'error': 'нет такого пути'})

    def do_POST(self):
        name = who(self.headers.get('X-Bridge-Pass'))
        if not name:
            log_call({'at': now(), 'who': None, 'cmd': None, 'ok': False, 'credits': 0, 'error': 'пропуск не принят'})
            return self.reply(403, {'ok': False, 'error': 'пропуск не принят: нет файла пропуска рядом с клиентом или он чужой'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if n > MAX_BODY:
                return self.reply(413, {'ok': False, 'error': 'слишком большой запрос'})
            a = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
            cmd = a.get('cmd')
            if cmd == 'balance':
                return self.reply(200, {'ok': True, **balance(name)})
            if cmd == 'voices':
                return self.reply(200, {'ok': True, 'default_model': CFG['tts_model'], 'models': tts_models(),
                                        'voices': allowed_voices()})
            if cmd == 'sfx':
                return self.reply(*do_sfx(name, a))
            if cmd == 'voice':
                return self.reply(*do_voice(name, a))
            return self.reply(400, {'ok': False, 'error': 'команды: balance, voices, voice, sfx'})
        except (ValueError, json.JSONDecodeError) as e:
            return self.reply(400, {'ok': False, 'error': str(e)})
        except BridgeError as e:
            return self.reply(502, {'ok': False, 'error': str(e)})
        except Exception as e:
            return self.reply(500, {'ok': False, 'error': f'сбой моста: {type(e).__name__}: {e}'})


# ------------------------------------------------------------------ выдача клиента и сводка

def issue(name):
    a = CFG['agents'].get(name)
    if not a:
        sys.exit(f'нет агента {name}; есть: {", ".join(CFG["agents"])}')
    tools = a['dirs'][0] / 'tools'
    tools.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / 'el.mjs', tools / 'el.mjs')
    url = f'http://{CFG["host"]}:{CFG["port"]}'
    (tools / '.el_bridge.json').write_text(json.dumps({'url': url, 'pass': a['pass']}, ensure_ascii=False, indent=1),
                                           encoding='utf-8')
    print(f'{name}: клиент {tools / "el.mjs"}, пропуск {tools / ".el_bridge.json"}')


def report():
    rows = []
    if CALLS.exists():
        for line in CALLS.read_text(encoding='utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    led = ledger()
    total = 0
    for n, a in CFG['agents'].items():
        mine = [r for r in rows if r.get('who') == n]
        ok = [r for r in mine if r.get('ok')]
        cr = sum(int(r.get('credits') or 0) for r in mine)
        total += cr
        same = 'сходится' if cr == led[n]['spent'] else f'НЕ сходится с учётом ({led[n]["spent"]})'
        print(f'{n}: вызовов {len(ok)} успешных, {len(mine) - len(ok)} отказов; кредитов по журналу {cr} '
              f'из {a["limit"]} - {same}')
        for cmd in ('voice', 'sfx'):
            k = [r for r in ok if r.get('cmd') == cmd]
            if k:
                print(f'   {cmd}: {len(k)} шт., {sum(int(r.get("credits") or 0) for r in k)} кр.')
    stray = [r for r in rows if r.get('who') is None]
    print(f'всего кредитов: {total}; запросов с чужим пропуском: {len(stray)}')


def main():
    global CFG, LEDGER, CALLS
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__)
        sys.exit(1)
    CFG = load_config(sys.argv[1])
    CFG['data_dir'].mkdir(parents=True, exist_ok=True)
    LEDGER, CALLS = CFG['data_dir'] / 'ledger.json', CFG['data_dir'] / 'calls.jsonl'
    if '--issue' in sys.argv:
        for n in sys.argv[sys.argv.index('--issue') + 1:]:
            issue(n)
        return
    if '--report' in sys.argv:
        report()
        return
    try:
        api_key()                          # нет ключа - падаем сразу с понятной ошибкой (сам ключ не печатается)
    except BridgeError as e:
        sys.exit(str(e))
    if not LEDGER.exists():
        write_json(LEDGER, ledger())
    srv = ThreadingHTTPServer((CFG['host'], int(CFG['port'])), H)
    lims = ', '.join(f'{n} {a["limit"]}' for n, a in CFG['agents'].items())
    print(f'{now()} мост ElevenLabs: http://{CFG["host"]}:{CFG["port"]}, учёт {CFG["accounting"]}, пределы: {lims}',
          flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
