# Zion Stream - server local: extractie audio YouTube (yt-dlp) + releu audio HTTP
# pentru streamere Linkplay/Arylic + proxy de comenzi + auto-update din GitHub
# + logging cu upload optional in repo (token local in zion-config.json).
# Porneste cu: porneste-server.bat (sau automat, dupa instaleaza-autostart.bat)
import base64
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from flask import Flask, request, jsonify
import requests
import yt_dlp

VERSION = '1.24.0'
REPO = 'duchy-ctrl/zion-stream'
RAW = f'https://raw.githubusercontent.com/{REPO}/main'
FROZEN = bool(getattr(sys, 'frozen', False))

# cand rulam ca .exe (PyInstaller), fisierele impachetate sunt in _MEIPASS,
# iar folderul "de lucru" (config, loguri, update-uri) e langa .exe
if FROZEN:
    DIR = os.path.dirname(os.path.abspath(sys.executable))
    ASSET_DIR = sys._MEIPASS
else:
    DIR = os.path.dirname(os.path.abspath(__file__))
    ASSET_DIR = DIR

CONFIG = {}
try:
    with open(os.path.join(DIR, 'zion-config.json'), encoding='utf-8') as f:
        CONFIG = json.load(f)
except Exception:
    pass

# ---------- Auto-DJ: playlisturi predefinite + programare ----------
# Playlisturile sunt CAUTARI (nu linkuri fixe) ca sa nu moara niciodata:
# serverul ia mereu mixurile actuale de pe YouTube.
STATE_PATH = os.path.join(DIR, 'zion-state.json')
# Muzica proprie (MP3-uri urcate din aplicatie) + linkuri non-YouTube (TikTok)
MUSIC_DIR = os.path.join(DIR, 'muzica')
os.makedirs(MUSIC_DIR, exist_ok=True)
URLS_PATH = os.path.join(DIR, 'zion-urls.json')
_EXT_URLS = {}            # 'u:<hash>' -> {'url':..., 'dur':...}
try:
    with open(URLS_PATH, encoding='utf-8') as f:
        _EXT_URLS = json.load(f)
except Exception:
    pass
_FILE_DURS = {}           # nume fisier -> durata (secunde)
PRESETS = {
    # MIXURI LUNGI (asa vrea Duchy). Daca fluxul se rupe, serverul reia
    # mixul DE UNDE A RAMAS (nu de la inceput) - vezi autodj_loop.
    'pool': {'name': '🏊 Deep House Piscină', 'mix': True, 'shuffle': True,
             'query': 'deep house sunset pool party mix 2025'},
    'chill': {'name': '🌅 Dolce Far Niente', 'mix': True, 'shuffle': True,
              'query': 'bossa nova jazz lounge chillout dinner mix'},
    # Playlist COLABORATIV: oricine adauga piese in el, iar serverul verifica
    # lista la fiecare 10 minute si le preia automat.
    'staucdj': {'name': '🎧 Stauc DJ', 'mix': False, 'refresh': 600,
                'sources': ['https://music.youtube.com/playlist?list=PLda1zHZOq304']},
    # Lista fixa, luata din playlistul "March-May Recap '26" (Radu Stauceanu).
    # Serverul cauta fiecare piesa pe YouTube o singura data si tine minte rezultatul.
    'stauc': {'name': '👑 Stauc – Prințul cel Frumos', 'mix': False, 'tracks': [
        'Jonas Blue Malive Edge of Desire',
        'DJ Goja Lemon Tears It\'s Love',
        'Katy Perry Harleys In Hawaii',
        'Dj Dark Mose N Unbreak My Heart',
        'Bonnie Tyler Total Eclipse of the Heart',
        'CID Taylr Renee Fancy extended mix',
        'Delerium Sarah McLachlan Silence Dimension Remix',
        'DJ Project Ioana Ignat Supranatural',
        'Imazee You Didn\'t Stay',
        'Asadov Flying',
        'Niccko Lead The Way',
        'VAELORA We Are Moving as One',
        'Phil Collins Another Day In Paradise',
        'Calvin Harris Blessings Clementine Douglas',
        'Robert Georgescu White Watching Every Motion',
        'Mark Knopfler Boom Like That',
        'Topic HUGEL Arash I Adore You Daecolm',
        'oskar med k Make Me Feel',
        'Bernard Vereecke Born Again',
        'Snap Rhythm Is A Dancer',
        'SIDEPIECE Cry For You 2025',
        'Costa Mee Feel Your Lovin Paul Lock Remix',
        'Max Oazo Somebody Special',
        'Dirty Nano The Motans Inainte Sa Ne Fi Nascut remix',
        'Imanbek Summertime Sadness remix',
        'Tiga MEDUZA You Gonna Want Me I Know',
        'Layton Giordani Hold It Down DARE',
        'Zmeex Shadow',
        'Sofi Tukker Gorgon City House Arrest',
        'Marc Philippe So Alive',
        'Pascal Junior Wishes',
        'Tinlicker Helsloot Because You Move Me',
        'Dj Dark MD Dj Isla Bonita',
        'AYYBO Rizz Millero Remix',
        'HilalDeep Funked Me',
        'Sorcha Richardson Last Train Lexer Remix',
        'Shouse Into It',
        'Marten Lou Shouse Fight for You Devotion',
        'Paul Lock Stay Another Day',
        'Nando Fortunato Dark Space',
        'ASLN KOSTA OR1A Candela',
        'Nando Fortunato Baby Come to Me',
        'Max Oazo I Promise You',
        'Dirty Nano Catalin Crisan Daca pleci remix',
        'HUGEL Topic Arash I Adore You ARTBAT Remix',
        'RUFUS DU SOL On My Knees',
        'Max Oazo Camishe Set Me Free Starlike Remix',
        'NICCKO Better Now',
        'Sofi Tukker Nono Pick Up The Phone',
        'Duke Dumont Ocean Drive',
    ]},
}
# activ = ultima intrare a carei ora a trecut (ordine crescatoare)
SCHEDULE = [
    {'from': '09:00', 'preset': 'pool'},
    {'from': '19:30', 'preset': 'chill'},
]
AUTODJ = {'enabled': False, 'ip': '', 'override_until': 0,
          'forced': '', 'forced_until': 0}
# Cereri venite din aplicatie ("Reda ce am copiat"): se aud imediat / la rand
PENDING = []        # [{'vid':..., 'now':True/False}]
PENDING_LOCK = threading.Lock()

# ---------- memorie pentru piesele gasite pe YouTube (nume -> id video) ----------
TRACKS_PATH = os.path.join(DIR, 'zion-tracks.json')
_TRACK_IDS = {}
try:
    with open(TRACKS_PATH, encoding='utf-8') as _f:
        _TRACK_IDS = json.load(_f)
except Exception:
    pass


def _save_track_ids():
    try:
        with open(TRACKS_PATH, 'w', encoding='utf-8') as f:
            json.dump(_TRACK_IDS, f, ensure_ascii=False)
    except Exception:
        pass


def load_state():
    try:
        with open(STATE_PATH, encoding='utf-8') as f:
            s = json.load(f)
        AUTODJ['enabled'] = bool(s.get('autodj_enabled', False))
        AUTODJ['ip'] = s.get('streamer_ip', '') or ''
        AUTODJ['forced'] = s.get('forced', '') or ''
        AUTODJ['forced_until'] = float(s.get('forced_until', 0) or 0)
    except Exception:
        pass


def save_state():
    try:
        with open(STATE_PATH, 'w', encoding='utf-8') as f:
            json.dump({'autodj_enabled': AUTODJ['enabled'],
                       'streamer_ip': AUTODJ['ip'],
                       'forced': AUTODJ.get('forced', ''),
                       'forced_until': AUTODJ.get('forced_until', 0)}, f)
    except Exception:
        pass


# permite suprascrierea programului/presetelor din zion-config.json
if isinstance(CONFIG.get('presets'), dict):
    PRESETS.update(CONFIG['presets'])
if isinstance(CONFIG.get('schedule'), list) and CONFIG['schedule']:
    SCHEDULE = CONFIG['schedule']

# ---------- logging: fisier rotativ local + consola ----------
LOG_PATH = os.path.join(DIR, 'zion-log.txt')
logger = logging.getLogger('zion')
logger.setLevel(logging.INFO)
_fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
_fh = RotatingFileHandler(LOG_PATH, maxBytes=500_000, backupCount=1, encoding='utf-8')
_fh.setFormatter(_fmt)
_sh = logging.StreamHandler()
_sh.setFormatter(_fmt)
logger.addHandler(_fh)
logger.addHandler(_sh)
logging.getLogger('werkzeug').addHandler(_fh)

app = Flask(__name__)
# Clientii YouTube: GOL = lasam yt-dlp sa-si aleaga singur clientii impliciti.
# NU mai fixa o lista aici: lista veche (android,ios,tv,web_safari) a mers pana
# in dec. 2026, cand clientul "tv" a inceput sa dea "The page needs to be
# reloaded" si oprea TOATA extragerea, chiar si cu yt-dlp la zi. Implicitele
# sunt intretinute de yt-dlp si vin odata cu auto-update-ul zilnic.
YT_CLIENTS = ''
YT_ARGS = ['--extractor-args', 'youtube:player_client=' + YT_CLIENTS] if YT_CLIENTS else []
BASE = {'quiet': True, 'no_warnings': True, 'skip_download': True, 'socket_timeout': 15}
if YT_CLIENTS:
    BASE['extractor_args'] = {'youtube': {'player_client': YT_CLIENTS.split(',')}}
VID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')
PID_RE = re.compile(r'^[A-Za-z0-9_-]{10,50}$')
IP_RE = re.compile(r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')
CMD_RE = re.compile(r'^(getStatusEx|getPlayerStatus|setPlayerCmd:)')

AUDIO_CACHE = {}  # vid -> (url, expira_la, durata)
LAN_URL = ''


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'


def ffmpeg_path():
    # bundle langa exe / in sursa, altfel din PATH
    exe = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    for c in (os.path.join(ASSET_DIR, exe), os.path.join(DIR, exe)):
        if os.path.exists(c):
            return c
    return shutil.which('ffmpeg') or ''


def ytdlp_cmd():
    # Preferam copia PERSISTENTA din DIR (care se auto-actualizeaza),
    # apoi cea bundluita in exe, apoi PATH, apoi modulul Python (sursa).
    exe = 'yt-dlp.exe' if os.name == 'nt' else 'yt-dlp'
    for c in (os.path.join(DIR, exe), os.path.join(ASSET_DIR, exe)):
        if os.path.exists(c):
            return [c]
    w = shutil.which('yt-dlp')
    if w:
        return [w]
    return [sys.executable, '-m', 'yt_dlp']


NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def stream_mp3(vid, log_tag='audio', start=0, src=None):
    # yt-dlp DESCARCA sunetul (el trece de YouTube/TikTok) -> ffmpeg il face MP3.
    # start = secunda de la care porneste (pentru a RELUA un mix lung din
    # locul in care s-a rupt, nu de la inceput).
    # src = link complet (TikTok etc.); fara src, vid e un id de YouTube.
    yt = ytdlp_cmd()
    ff = ffmpeg_path()
    yurl = src or f'https://www.youtube.com/watch?v={vid}'
    ytargs = ['-q', '--no-warnings', '--no-part'] + YT_ARGS + [
              '-f', 'bestaudio/best', '-o', '-', yurl]
    # SALTUL (start>0) se face in ffmpeg-ul NOSTRU (-ss inainte de -i pipe:0),
    # NU cu "--downloader ffmpeg": acela descarca fara protectiile yt-dlp si
    # YouTube il sugruma la viteza mica => muzica se rupea la ~50s dupa reluare.
    # Asa, descarcarea ramane pe canalul dovedit, iar ffmpeg doar sare peste inceput.
    ff_seek = ['-ss', str(int(start))] if start and start > 5 else []
    p1 = subprocess.Popen(yt + ytargs,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
    p2 = subprocess.Popen([ff, '-hide_banner', '-loglevel', 'error'] + ff_seek
                          + ['-i', 'pipe:0',
                             '-vn', '-ar', '44100', '-ac', '2', '-b:a', '192k', '-f', 'mp3', '-'],
                          stdin=p1.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=NOWIN)
    p1.stdout.close()  # ca p1 sa primeasca SIGPIPE cand p2 se opreste
    logger.info(f'{log_tag}: yt-dlp|ffmpeg pornit pentru {vid}'
                + (f' (de la {int(start)}s)' if start and start > 5 else ''))

    def gen():
        sent = 0
        try:
            while True:
                chunk = p2.stdout.read(16384)
                if not chunk:
                    break
                sent += len(chunk)
                yield chunk
        finally:
            for p in (p2, p1):
                try:
                    p.kill()
                except Exception:
                    pass
            if sent < 16000:
                e1 = b''
                e2 = b''
                try:
                    e1 = p1.stderr.read()[-400:]
                except Exception:
                    pass
                try:
                    e2 = p2.stderr.read()[-400:]
                except Exception:
                    pass
                logger.warning(f'{log_tag}: {vid} audio gol. yt-dlp: {e1.decode(errors="replace")} | ffmpeg: {e2.decode(errors="replace")}')
    return gen()


SAFE_NAME_RE = re.compile(r'[^0-9A-Za-zĂÂÎȘȚăâîșț &()\[\].,\'_-]+')
MUSIC_EXTS = ('.mp3', '.m4a', '.aac', '.wav', '.flac', '.ogg', '.opus', '.wma')


def safe_music_name(name):
    name = os.path.basename(name or '').strip()
    name = SAFE_NAME_RE.sub('_', name)[:120]
    if not name or os.path.splitext(name)[1].lower() not in MUSIC_EXTS:
        return None
    return name


def file_duration(path):
    # durata unui fisier audio, citita din ffmpeg (nu avem ffprobe in exe)
    if path in _FILE_DURS:
        return _FILE_DURS[path]
    dur = 0
    try:
        p = subprocess.run([ffmpeg_path(), '-hide_banner', '-i', path],
                           capture_output=True, timeout=20, creationflags=NOWIN)
        m = re.search(rb'Duration: (\d+):(\d+):(\d+)', p.stderr)
        if m:
            h, mi, s = (int(x) for x in m.groups())
            dur = h * 3600 + mi * 60 + s
    except Exception:
        pass
    _FILE_DURS[path] = dur
    return dur


def stream_file_mp3(path, start=0):
    # fisier local -> MP3 pentru Arylic (transcodam mereu, ca sa fie sigur)
    ff_seek = ['-ss', str(int(start))] if start and start > 5 else []
    p = subprocess.Popen([ffmpeg_path(), '-hide_banner', '-loglevel', 'error'] + ff_seek
                         + ['-i', path,
                            '-vn', '-ar', '44100', '-ac', '2', '-b:a', '192k', '-f', 'mp3', '-'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    logger.info(f'audio: fisier local "{os.path.basename(path)}"'
                + (f' (de la {int(start)}s)' if start and start > 5 else ''))

    def gen():
        try:
            while True:
                chunk = p.stdout.read(16384)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                p.kill()
            except Exception:
                pass
    return gen()


def save_ext_urls():
    try:
        with open(URLS_PATH, 'w', encoding='utf-8') as f:
            json.dump(_EXT_URLS, f)
    except Exception:
        pass


# ---------- auto-update din GitHub ----------
def _restart():
    # La exe: iesim, iar "paznicul" (zion-watchdog.bat) porneste noua versiune
    # in cateva secunde. La sursa: ne repornim singuri.
    logger.info('Ies pentru update (paznicul repornește noua versiune)...')
    if FROZEN:
        os._exit(0)
    os.execv(sys.executable, [sys.executable, os.path.join(DIR, 'zion-server.py')])


def latest_version():
    # ultima versiune publicata (fara sa aplice nimic)
    try:
        if FROZEN:
            j = requests.get(f'https://api.github.com/repos/{REPO}/releases/latest', timeout=10).json()
            return (j.get('tag_name') or '').lstrip('v')
        return requests.get(RAW + '/version.txt', timeout=10).text.strip()
    except Exception:
        return ''


def _update_from_source():
    r = requests.get(RAW + '/version.txt', timeout=10)
    if not r.ok:
        return
    latest = r.text.strip()
    if latest == VERSION:
        return
    logger.info(f'Update disponibil: {VERSION} -> {latest}. Descarc fisierele...')
    for name in ('zion-server.py', 'zion-stream.html'):
        fr = requests.get(f'{RAW}/{name}', timeout=20)
        fr.raise_for_status()
        with open(os.path.join(DIR, name), 'wb') as f:
            f.write(fr.content)
    logger.info('Fisiere actualizate.')
    _restart()


def _update_frozen():
    r = requests.get(f'https://api.github.com/repos/{REPO}/releases/latest', timeout=10)
    if not r.ok:
        return
    j = r.json()
    latest = (j.get('tag_name') or '').lstrip('v')
    if not latest or latest == VERSION:
        return
    asset = next((a for a in j.get('assets', []) if a['name'].endswith('.exe')), None)
    if not asset:
        return
    logger.info(f'Update disponibil: {VERSION} -> {latest}. Descarc {asset["name"]}...')
    new_exe = os.path.join(DIR, 'ZionStream-new.exe')
    tmp = new_exe + '.part'
    with requests.get(asset['browser_download_url'], stream=True, timeout=120) as dl:
        dl.raise_for_status()
        with open(tmp, 'wb') as f:
            for chunk in dl.iter_content(1024 * 256):
                f.write(chunk)
    os.replace(tmp, new_exe)  # aparut integral doar cand descarcarea e gata
    logger.info('Versiune noua descarcata. Ies; paznicul o pune in loc si o pornește.')
    _restart()


def update_loop():
    time.sleep(10)
    while True:
        try:
            if CONFIG.get('auto_update', True):
                _update_frozen() if FROZEN else _update_from_source()
        except Exception as ex:
            logger.warning(f'Verificarea de update a esuat: {ex}')
        time.sleep(6 * 3600)


# ---------- upload loguri in GitHub (optional, token local) ----------
def logs_loop():
    token = CONFIG.get('github_token', '')
    if not token:
        logger.info('Fara github_token in zion-config.json - logurile raman doar locale.')
        return
    host = re.sub(r'[^A-Za-z0-9-]', '-', socket.gethostname()) or 'pc'
    api = f'https://api.github.com/repos/{REPO}/contents/logs/{host}.txt'
    headers = {'Authorization': 'Bearer ' + token,
               'Accept': 'application/vnd.github+json'}
    last = ''
    while True:
        time.sleep(CONFIG.get('log_upload_minutes', 10) * 60)
        try:
            with open(LOG_PATH, 'r', encoding='utf-8', errors='replace') as f:
                text = f.read()[-150_000:]
            if text == last:
                continue
            sha = None
            g = requests.get(api, headers=headers, timeout=15)
            if g.ok:
                sha = g.json().get('sha')
            body = {'message': f'loguri {host} ({time.strftime("%Y-%m-%d %H:%M")})',
                    'content': base64.b64encode(text.encode()).decode()}
            if sha:
                body['sha'] = sha
            p = requests.put(api, headers=headers, json=body, timeout=30)
            if p.ok:
                last = text
            else:
                logger.warning(f'Upload loguri esuat: HTTP {p.status_code}')
        except Exception as ex:
            logger.warning(f'Upload loguri esuat: {ex}')


def _ytdlp_update_once():
    # Tine yt-dlp mereu la zi (YouTube schimba des regulile).
    if FROZEN:
        # copie PERSISTENTA in DIR (scriibil), care se poate auto-actualiza
        exe = 'yt-dlp.exe' if os.name == 'nt' else 'yt-dlp'
        persistent = os.path.join(DIR, exe)
        bundled = os.path.join(ASSET_DIR, exe)
        try:
            if not os.path.exists(persistent) and os.path.exists(bundled):
                shutil.copy2(bundled, persistent)
            if os.path.exists(persistent):
                # yt-dlp se actualizeaza singur la ultima versiune stabila
                subprocess.run([persistent, '-U'], timeout=300,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=NOWIN)
                logger.info('yt-dlp verificat/actualizat (self-update).')
        except Exception as ex:
            logger.warning(f'Auto-update yt-dlp esuat: {ex}')
    else:
        try:
            subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet',
                            '--upgrade', 'yt-dlp', 'requests'], timeout=300,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def ytdlp_update_loop():
    while True:
        _ytdlp_update_once()
        time.sleep(24 * 3600)  # verifica zilnic


def _info_cli(vid, timeout):
    # Intreaba yt-dlp-ul PERSISTENT (cel care se auto-actualizeaza zilnic), nu
    # modulul Python inghetat in exe la data build-ului: cand YouTube schimba
    # regulile, modulul vechi da "The page needs to be reloaded" si TOATA
    # redarea se bloca, desi yt-dlp.exe de langa era la zi (bug-ul din dec. 2026).
    cmd = ytdlp_cmd() + ['-q', '--no-warnings', '--skip-download', '--no-playlist',
                         '--socket-timeout', '15'] + YT_ARGS + [
                         '-f', 'bestaudio[ext=m4a]/bestaudio/best', '-J',
                         f'https://www.youtube.com/watch?v={vid}']
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NOWIN)
    if r.returncode != 0:
        err = r.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(err[-1] if err else f'yt-dlp cod {r.returncode}')
    info = json.loads(r.stdout.decode('utf-8', 'replace'))
    if not info.get('url'):
        raise RuntimeError('yt-dlp nu a intors link audio')
    return info


def audio_url(vid, cli_timeout=30):
    # intoarce (url, durata, headere). Headerele (User-Agent etc.) sunt OBLIGATORII:
    # googlevideo da 403 daca ffmpeg nu le trimite -> altfel iese sunet gol.
    # cli_timeout: browserul asteapta 45s la /api/resolve; Auto-DJ poate mai mult.
    now = time.time()
    hit = AUDIO_CACHE.get(vid)
    if hit and hit[1] > now:
        return hit[0], hit[2], hit[3]
    try:
        info = _info_cli(vid, cli_timeout)
    except Exception as ex:
        logger.warning(f'yt-dlp (la zi) a esuat pentru {vid}: {ex} - incerc modulul intern')
        with yt_dlp.YoutubeDL({**BASE, 'format': 'bestaudio[ext=m4a]/bestaudio/best'}) as ydl:
            info = ydl.extract_info(f'https://www.youtube.com/watch?v={vid}', download=False)
    url = info['url']
    dur = info.get('duration') or 0
    hdrs = info.get('http_headers') or {}
    AUDIO_CACHE[vid] = (url, now + 3 * 3600, dur, hdrs)  # linkurile googlevideo tin ~6h
    return url, dur, hdrs


def ff_header_args(hdrs):
    # transforma headerele in argumente ffmpeg (-user_agent + -headers)
    args = []
    ua = hdrs.get('User-Agent')
    if ua:
        args += ['-user_agent', ua]
    rest = ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items() if k != 'User-Agent')
    if rest:
        args += ['-headers', rest]
    return args


@app.after_request
def cors(r):
    r.headers['Access-Control-Allow-Origin'] = '*'
    return r


@app.errorhandler(Exception)
def on_error(ex):
    logger.exception('Eroare neasteptata')
    return jsonify(error=str(ex)), 500


@app.get('/')
def index():
    # varianta actualizata (descarcata de auto-update) are prioritate fata de cea impachetata
    for base in (DIR, ASSET_DIR):
        p = os.path.join(base, 'zion-stream.html')
        if os.path.exists(p):
            with open(p, encoding='utf-8') as f:
                return f.read()
    return 'Pune zion-stream.html in acelasi folder cu zion-server.py', 404


@app.get('/api/ping')
def ping():
    return jsonify(ok=True, server='zion-stream', lan=LAN_URL, ver=VERSION)


@app.get('/api/update/check')
def update_check():
    latest = latest_version()
    return jsonify(current=VERSION, latest=latest,
                   update=bool(latest and latest != VERSION))


@app.get('/api/update/now')
def update_now():
    # descarca + aplica + repornire (paznicul pornește noua versiune)
    def go():
        try:
            _update_frozen() if FROZEN else _update_from_source()
        except Exception as ex:
            logger.warning(f'Update manual esuat: {ex}')
    threading.Thread(target=go, daemon=True).start()
    logger.info('Update pornit din buton.')
    return jsonify(ok=True)


@app.get('/api/logs')
def logs_view():
    try:
        with open(LOG_PATH, 'r', encoding='utf-8', errors='replace') as f:
            return app.response_class(f.read()[-100_000:], mimetype='text/plain')
    except FileNotFoundError:
        return app.response_class('(fara loguri inca)', mimetype='text/plain')


@app.get('/api/search')
def search():
    q = request.args.get('q', '')
    if not q:
        return jsonify([])
    try:
        with yt_dlp.YoutubeDL({**BASE, 'extract_flat': True}) as ydl:
            info = ydl.extract_info(f'ytsearch10:{q}', download=False)
    except Exception as ex:
        logger.warning(f'Cautare esuata "{q}": {ex}')
        return jsonify(error=str(ex)), 500
    items = []
    for e in (info or {}).get('entries') or []:
        if not e or not e.get('id'):
            continue
        thumbs = e.get('thumbnails') or [{}]
        items.append({
            'id': e['id'],
            'title': e.get('title') or '',
            'artist': e.get('uploader') or e.get('channel') or '',
            'duration': e.get('duration') or 0,
            'thumb': thumbs[-1].get('url', ''),
        })
    logger.info(f'Cautare "{q}": {len(items)} rezultate')
    return jsonify(items)


@app.get('/api/resolve/<vid>')
def resolve(vid):
    if not VID_RE.match(vid):
        return jsonify(error='id invalid'), 400
    try:
        url, dur, _ = audio_url(vid)
        return jsonify(url=url, duration=dur)
    except Exception as ex:
        logger.warning(f'Resolve esuat {vid}: {ex}')
        return jsonify(error=str(ex)), 500


@app.get('/api/audio/<vid>.mp3')
def audio_mp3(vid):
    # yt-dlp descarca sunetul (trece de YouTube), ffmpeg il face MP3 pentru Arylic.
    # ?t=SECUNDE => porneste din locul respectiv (reluare mix lung dupa o rupere)
    if not VID_RE.match(vid):
        return jsonify(error='id invalid'), 400
    try:
        start = int(float(request.args.get('t', '0') or 0))
    except Exception:
        start = 0
    return app.response_class(stream_mp3(vid, 'audio', start=max(0, start)),
                              mimetype='audio/mpeg')


def _start_arg():
    try:
        return max(0, int(float(request.args.get('t', '0') or 0)))
    except Exception:
        return 0


@app.get('/api/audio/file/<path:name>')
def audio_file(name):
    # MP3/M4A/etc. din sertarul de muzica (C:\ZionStream\muzica)
    name = safe_music_name(name)
    if not name:
        return jsonify(error='nume invalid'), 400
    path = os.path.join(MUSIC_DIR, name)
    if not os.path.isfile(path):
        return jsonify(error='fisierul nu exista'), 404
    return app.response_class(stream_file_mp3(path, start=_start_arg()),
                              mimetype='audio/mpeg')


@app.get('/api/audio/ext/<key>.mp3')
def audio_ext(key):
    # link extern (TikTok etc.) inregistrat prin /api/queue/add
    ent = _EXT_URLS.get('u:' + key) or {}
    if not ent.get('url'):
        return jsonify(error='link necunoscut'), 404
    return app.response_class(stream_mp3(key, 'audio-ext', start=_start_arg(),
                                         src=ent['url']),
                              mimetype='audio/mpeg')


@app.post('/api/music/upload')
def music_upload():
    # urci un MP3 din aplicatie (merge si de pe telefon)
    f = request.files.get('file')
    name = safe_music_name(f.filename if f else '')
    if not f or not name:
        return jsonify(error='Trimite un fisier audio (mp3, m4a, wav, flac, ogg).'), 400
    path = os.path.join(MUSIC_DIR, name)
    f.save(path)
    if os.path.getsize(path) > 300 * 1024 * 1024:
        os.remove(path)
        return jsonify(error='Fisier prea mare (max 300MB).'), 400
    dur = file_duration(path)
    logger.info(f'Muzica: am primit "{name}" ({dur}s)')
    return jsonify(ok=True, name=name, dur=dur)


@app.get('/api/music/list')
def music_list():
    out = []
    try:
        for n in sorted(os.listdir(MUSIC_DIR)):
            if os.path.splitext(n)[1].lower() in MUSIC_EXTS:
                out.append({'name': n})
    except Exception:
        pass
    return jsonify(files=out)


@app.get('/api/music/play')
def music_play():
    # pune un fisier din sertar la boxe: ?name=...&now=1
    name = safe_music_name(request.args.get('name', ''))
    if not name or not os.path.isfile(os.path.join(MUSIC_DIR, name)):
        return jsonify(error='fisierul nu exista'), 404
    now_flag = (request.args.get('now', '1') in ('1', 'true', 'on'))
    AUTODJ['enabled'] = True
    AUTODJ['override_until'] = 0
    if not AUTODJ['ip']:
        find_streamer_ip()
    save_state()
    with PENDING_LOCK:
        PENDING.append({'vid': 'f:' + name, 'now': now_flag})
    logger.info(f'Muzica: "{name}" ' + ('- acum' if now_flag else '- la rand'))
    return jsonify(ok=True, name=name, now=now_flag)


@app.get('/api/diag/<vid>')
def diag(vid):
    # Diagnostic: incearca lantul yt-dlp -> ffmpeg ~10s si raporteaza octeti + erori reale.
    if not VID_RE.match(vid):
        return app.response_class('id invalid', mimetype='text/plain'), 400
    out = []
    yt = ytdlp_cmd(); ff = ffmpeg_path()
    out.append(f'yt-dlp cmd: {yt}')
    out.append(f'ffmpeg: {ff}')
    yurl = f'https://www.youtube.com/watch?v={vid}'
    try:
        p1 = subprocess.Popen(yt + ['-q', '--no-warnings'] + YT_ARGS + [
                                    '-f', 'bestaudio/best', '-o', '-', yurl],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        p2 = subprocess.Popen([ff, '-hide_banner', '-loglevel', 'error', '-i', 'pipe:0',
                               '-vn', '-f', 'mp3', '-ab', '192k', '-'],
                              stdin=p1.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        p1.stdout.close()
        import time as _t
        start = _t.time(); total = 0
        while _t.time() - start < 10:
            ch = p2.stdout.read(16384)
            if not ch:
                break
            total += len(ch)
            if total > 300000:
                break
        for p in (p2, p1):
            try:
                p.kill()
            except Exception:
                pass
        e1 = b''; e2 = b''
        try:
            e1 = p1.stderr.read()[-600:]
        except Exception:
            pass
        try:
            e2 = p2.stderr.read()[-600:]
        except Exception:
            pass
        out.append(f'MP3 octeti produsi in 10s: {total}  ({"OK, are sunet" if total > 16000 else "GOL - nu merge"})')
        out.append(f'--- yt-dlp erori ---\n{e1.decode(errors="replace")}')
        out.append(f'--- ffmpeg erori ---\n{e2.decode(errors="replace")}')
    except Exception as ex:
        out.append('EXCEPTIE: ' + repr(ex))
    return app.response_class('\n'.join(out), mimetype='text/plain')


@app.get('/api/audio/<vid>')
def audio(vid):
    # Releu audio brut (fallback fara ffmpeg): trece sunetul de la YouTube mai departe.
    if not VID_RE.match(vid):
        return jsonify(error='id invalid'), 400
    try:
        url, _, hdrs = audio_url(vid)
    except Exception as ex:
        logger.warning(f'Audio esuat {vid}: {ex}')
        return jsonify(error=str(ex)), 500
    up_headers = dict(hdrs)  # headerele yt-dlp, ca googlevideo sa nu dea 403
    rng = request.headers.get('Range')
    if rng:
        up_headers['Range'] = rng
    try:
        upstream = requests.get(url, headers=up_headers, stream=True, timeout=20)
    except Exception as ex:
        logger.warning(f'Sursa audio inaccesibila {vid}: {ex}')
        return jsonify(error='nu pot accesa sursa audio: ' + str(ex)), 502

    def gen():
        try:
            for chunk in upstream.iter_content(64 * 1024):
                yield chunk
        finally:
            upstream.close()

    keep = ('content-type', 'content-length', 'content-range', 'accept-ranges')
    headers = {k: v for k, v in upstream.headers.items() if k.lower() in keep}
    return app.response_class(gen(), status=upstream.status_code, headers=headers)


@app.get('/api/cmd')
def devcmd():
    # Proxy de comenzi catre streamer: aplicatia poate CITI raspunsurile
    # (nume dispozitiv, volum, status redare), ceea ce browserul nu poate direct.
    ip = request.args.get('ip', '')
    c = request.args.get('c', '')
    if not IP_RE.match(ip):
        return jsonify(error='ip invalid'), 400
    if not CMD_RE.match(c):
        return jsonify(error='comanda respinsa'), 400
    try:
        r = requests.get(f'http://{ip}/httpapi.asp?command={c}', timeout=5)
        return app.response_class(r.text, mimetype='text/plain')
    except Exception as ex:
        logger.warning(f'Comanda catre {ip} esuata: {ex}')
        return jsonify(error=str(ex)), 502


@app.get('/api/discover')
def discover():
    # Scaneaza reteaua locala si gaseste streamerele Linkplay/Arylic
    import concurrent.futures
    base = lan_ip().rsplit('.', 1)[0]

    def probe(n):
        ipa = f'{base}.{n}'
        try:
            r = requests.get(f'http://{ipa}/httpapi.asp?command=getStatusEx', timeout=1.2)
            if r.ok:
                j = json.loads(r.text)
                name = j.get('DeviceName') or j.get('GroupName') or 'dispozitiv'
                return {'ip': ipa, 'name': name, 'firmware': j.get('firmware', '')}
        except Exception:
            pass
        return None

    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for res in ex.map(probe, range(1, 255)):
            if res:
                found.append(res)
    logger.info(f'Scanare retea: {len(found)} streamere gasite')
    return jsonify(found)


@app.get('/api/playlist/<pid>')
def playlist(pid):
    if not PID_RE.match(pid):
        return jsonify(error='id invalid'), 400
    try:
        with yt_dlp.YoutubeDL({**BASE, 'extract_flat': True}) as ydl:
            info = ydl.extract_info(f'https://www.youtube.com/playlist?list={pid}', download=False)
        tracks = []
        for e in (info or {}).get('entries') or []:
            if not e or not e.get('id'):
                continue
            tracks.append({
                'id': e['id'],
                'title': e.get('title') or '',
                'artist': e.get('uploader') or '',
                'duration': e.get('duration') or 0,
                'thumb': '',
            })
        return jsonify(name=info.get('title') or 'Playlist YouTube', tracks=tracks)
    except Exception as ex:
        logger.warning(f'Import playlist esuat {pid}: {ex}')
        return jsonify(error=str(ex)), 500


# ---------- Auto-DJ: redare autonoma pe server, cu programare ----------
def _now_hm():
    lt = time.localtime()
    return lt.tm_hour * 60 + lt.tm_min


def active_preset():
    # daca s-a apasat manual un buton de playlist, acela are prioritate
    f = AUTODJ.get('forced')
    if f and f in PRESETS and time.time() < AUTODJ.get('forced_until', 0):
        return f
    now = _now_hm()
    chosen = SCHEDULE[-1]['preset']  # inainte de prima ora = ultimul de aseara
    for s in SCHEDULE:
        h, m = s['from'].split(':')
        if now >= int(h) * 60 + int(m):
            chosen = s['preset']
    return chosen


_PRESET_CACHE = {}  # key -> (expira_la, [ids])


def resolve_track_name(name):
    # caut piesa pe YouTube o singura data; apoi o tin minte (zion-tracks.json)
    vid = _TRACK_IDS.get(name)
    if vid:
        return vid
    try:
        with yt_dlp.YoutubeDL({**BASE, 'extract_flat': True}) as ydl:
            info = ydl.extract_info(f'ytsearch1:{name}', download=False)
        for e in (info or {}).get('entries') or []:
            if e and e.get('id') and len(e['id']) == 11:
                _TRACK_IDS[name] = e['id']
                _save_track_ids()
                return e['id']
    except Exception as ex:
        logger.warning(f'Nu am gasit "{name}": {ex}')
    return ''


def _prefetch_tracks(names):
    # completeaza in fundal piesele inca negasite, ca lista sa fie intreaga
    missing = [n for n in names if not _TRACK_IDS.get(n)]
    if not missing:
        return
    logger.info(f'Caut in fundal {len(missing)} piese pe YouTube...')
    for n in missing:
        resolve_track_name(n)
        time.sleep(0.2)
    logger.info('Gata: lista de piese e completa.')


def prefetch_all_presets():
    time.sleep(25)  # lasam serverul sa porneasca liniștit
    for p in PRESETS.values():
        if p.get('tracks'):
            _prefetch_tracks(p['tracks'])


def _ids_from_url(url, limit=40):
    # extrage ID-uri de piese dintr-un playlist / canal / piesa YouTube(-Music)
    try:
        with yt_dlp.YoutubeDL({**BASE, 'extract_flat': True}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as ex:
        logger.warning(f'Preset: nu pot citi {url}: {ex}')
        return []
    out = []

    def add(vid):
        if vid and len(vid) == 11 and vid not in out:
            out.append(vid)

    def walk(node, depth=0):
        if not node or depth > 3:
            return
        ents = node.get('entries')
        if ents:
            for e in ents:
                if not e:
                    continue
                if e.get('entries'):
                    walk(e, depth + 1)
                elif e.get('id') and len(e['id']) == 11:
                    add(e['id'])
                elif e.get('url', '') and 'v=' in e['url']:
                    add(e['url'].split('v=')[1][:11])
        elif node.get('id') and len(node['id']) == 11:
            add(node['id'])
    walk(info)
    return out[:limit]


def preset_track_ids(key):
    now = time.time()
    hit = _PRESET_CACHE.get(key)
    if hit and hit[0] > now:
        return hit[1]
    p = PRESETS.get(key, {})
    ids = []
    # lista fixa de piese: le caut pe YouTube (o data) si le tin minte
    if p.get('tracks'):
        names = p['tracks']
        deadline = now + 25          # nu blocam butonul mai mult de ~25s
        for n in names:
            vid = _TRACK_IDS.get(n)
            if not vid and time.time() < deadline:
                vid = resolve_track_name(n)
            if vid:
                ids.append(vid)
        if len(ids) < len(names):
            # completam restul in fundal si reincercam repede lista intreaga
            threading.Thread(target=_prefetch_tracks, args=(names,), daemon=True).start()
            _PRESET_CACHE[key] = (now + 90, ids)
        else:
            _PRESET_CACHE[key] = (now + 12 * 3600, ids)
        logger.info(f'Preset {key}: {len(ids)}/{len(names)} piese gasite')
        return ids
    try:
        if p.get('sources'):
            # buton pe baza de playlist (inclusiv colaborativ) / canal / piesa
            for url in p['sources']:
                ids += _ids_from_url(url, limit=200)
                if len(ids) >= 200:
                    break
            # dedupe pastrand ordinea
            seen = set()
            ids = [i for i in ids if not (i in seen or seen.add(i))][:200]
            if p.get('shuffle'):
                import random
                random.shuffle(ids)
            logger.info(f'Preset {key}: {len(ids)} piese din playlist')
        elif p.get('query'):
            is_mix = p.get('mix', False)
            mind = p.get('mindur', 60)         # sarim intro-uri/clipuri scurte
            maxd = p.get('maxdur', 900)        # SARIM mixurile de ore (se rup)
            with yt_dlp.YoutubeDL({**BASE, 'extract_flat': True}) as ydl:
                info = ydl.extract_info(f'ytsearch40:{p["query"]}', download=False)
            for e in (info or {}).get('entries') or []:
                if not e or not e.get('id'):
                    continue
                d = e.get('duration') or 0
                if is_mix:
                    # sub 3 min nu e mix; peste 2h devine fragil la redare lunga
                    if d and (d < 180 or d > 7200):
                        continue
                elif d and (d < mind or d > maxd):
                    continue
                ids.append(e['id'])
            if p.get('shuffle'):
                import random
                random.shuffle(ids)
            ids = ids[:10 if is_mix else 25]
            logger.info(f'Preset {key}: {len(ids)} '
                        + ('mixuri lungi' if is_mix else f'piese ({mind}-{maxd}s)'))
    except Exception as ex:
        logger.warning(f'Auto-DJ: preset {key} esuat: {ex}')
        return []
    if ids:
        # 'refresh' = cat de des recitim lista (playlist colaborativ: 10 min)
        _PRESET_CACHE[key] = (now + p.get('refresh', 30 * 60), ids)
    return ids


def find_streamer_ip():
    if AUTODJ['ip'] and IP_RE.match(AUTODJ['ip']):
        return AUTODJ['ip']
    import concurrent.futures
    base = lan_ip().rsplit('.', 1)[0]

    def probe(n):
        ipa = f'{base}.{n}'
        try:
            r = requests.get(f'http://{ipa}/httpapi.asp?command=getStatusEx', timeout=1.0)
            if r.ok and 'DeviceName' in r.text:
                return ipa
        except Exception:
            pass
        return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for res in ex.map(probe, range(1, 255)):
            if res:
                AUTODJ['ip'] = res
                save_state()
                return res
    return ''


@app.get('/api/stream/live.mp3')
def live_stream():
    # Radio continuu: un SINGUR flux MP3 nesfarsit. Streamerul deschide o data
    # aceasta adresa si canta la infinit; comutarea de preset (ex. 19:30) se face
    # in interiorul aceluiasi flux, fara pauza si fara comenzi noi catre streamer.
    ff = ffmpeg_path()
    if not ff:
        return jsonify(error='ffmpeg lipseste'), 500

    def gen():
        fails = 0
        while True:
            preset = active_preset()
            ids = preset_track_ids(preset)
            if not ids:
                time.sleep(3)
                continue
            for vid in ids:
                if active_preset() != preset:
                    break  # a trecut ora programata -> schimbam preset-ul
                sent = 0
                for chunk in stream_mp3(vid, f'Radio[{preset}]'):
                    if active_preset() != preset:
                        break
                    sent += len(chunk)
                    yield chunk
                # GARDA: daca piesa n-a produs audio, nu ne repezim la urmatoarea
                if sent < 32000:
                    fails += 1
                    time.sleep(min(2 * fails, 20))
                    if fails > 6:
                        time.sleep(30)
                else:
                    fails = 0

    return app.response_class(gen(), mimetype='audio/mpeg')


def streamer_status(ip):
    try:
        r = requests.get(f'http://{ip}/httpapi.asp?command=getPlayerStatus', timeout=4)
        return json.loads(r.text).get('status', '')
    except Exception:
        return ''


def autodj_play_track(vid, ip, start=0):
    # O piesa pe rand, prin releul MP3. start>0 = continua din locul respectiv.
    # vid poate fi: id YouTube (11 caractere), 'f:<fisier>' (MP3 local) sau
    # 'u:<hash>' (link extern, ex. TikTok, tinut in _EXT_URLS).
    from urllib.parse import quote
    if vid.startswith('f:'):
        name = vid[2:]
        dur = file_duration(os.path.join(MUSIC_DIR, name))
        url = f'{LAN_URL}/api/audio/file/{quote(name)}'
    elif vid.startswith('u:'):
        ent = _EXT_URLS.get(vid) or {}
        if not ent.get('url'):
            logger.warning(f'Auto-DJ: link extern necunoscut {vid}')
            return 0
        dur = int(ent.get('dur') or 0)
        url = f'{LAN_URL}/api/audio/ext/{vid[2:]}.mp3'
    else:
        try:
            _, dur, _ = audio_url(vid, cli_timeout=45)
        except Exception as ex:
            logger.warning(f'Auto-DJ: resolve esuat {vid}: {ex}')
            return 0
        url = f'{LAN_URL}/api/audio/{vid}.mp3'
    if start and start > 5:
        url += ('&' if '?' in url else '?') + f't={int(start)}'
    try:
        requests.get(f'http://{ip}/httpapi.asp?command=setPlayerCmd:play:{quote(url, safe="")}',
                     timeout=6)
        if start and start > 5:
            logger.info(f'Auto-DJ: CONTINUI {vid} din {int(start)}s (total {dur}s)')
        else:
            logger.info(f'Auto-DJ: redau {vid} ({dur}s)')
        return dur
    except Exception as ex:
        logger.warning(f'Auto-DJ: comanda play esuata: {ex}')
        return 0


def _prefetch_audio(vid):
    # pregatim din timp linkul piesei urmatoare, ca trecerea sa fie scurta
    try:
        if not vid.startswith(('f:', 'u:')):
            audio_url(vid, cli_timeout=45)
    except Exception:
        pass


def autodj_loop():
    time.sleep(8)
    cur_key, tracks, idx, track_end, fails = None, [], 0, 0, 0
    pos0 = 0.0          # secunda din piesa de la care am pornit ultima data
    started = 0.0       # cand am dat play (ca sa stim cat s-a scurs din mix)
    resumes = 0         # cate reluari a cerut piesa curenta (total, nu la rand)
    next_check = 0      # cand verificam urmatoarea data daca streamerul chiar canta
    stall = 0           # de cate ori la rand l-am gasit oprit
    next_refresh = 0    # cand recitim playlistul colaborativ (piese noi)
    next_idle_log = 0   # ca sa nu umplem logul cand suntem inactivi
    next_beat = 0       # semn de viata in log, la 5 min
    while True:
        try:
            if not AUTODJ['enabled'] or time.time() < AUTODJ['override_until']:
                cur_key = None
                if time.time() > next_idle_log:
                    next_idle_log = time.time() + 300
                    if not AUTODJ['enabled']:
                        logger.info('Auto-DJ: OPRIT (apasa "Pornește" in aplicatie).')
                    else:
                        m = int((AUTODJ['override_until'] - time.time()) / 60) + 1
                        logger.info(f'Auto-DJ: pe pauza inca ~{m} min (control manual).')
                time.sleep(5)
                continue
            ip = find_streamer_ip()
            if not ip:
                logger.warning('Auto-DJ: niciun streamer gasit, reincerc.')
                time.sleep(30)
                continue
            want = active_preset()
            now = time.time()
            # CERERI din aplicatie ("Reda ce am copiat") - au prioritate
            if PENDING and tracks:
                with PENDING_LOCK:
                    req = PENDING.pop(0)
                v, imediat = req['vid'], req.get('now')
                tracks[idx + 1:idx + 1] = [v]
                if imediat:
                    track_end = now        # sarim la ea in urmatoarele secunde
                    logger.info(f'Cerere: {v} - o pun acum')
                else:
                    logger.info(f'Cerere: {v} - urmeaza dupa piesa curenta')
            if want != cur_key or not tracks:
                t = preset_track_ids(want)
                if not t:
                    time.sleep(30)
                    continue
                cur_key, tracks, idx = want, t, 0
                dur = autodj_play_track(tracks[idx], ip)
                track_end = now + (dur if dur > 0 else 300)
                fails = 0 if dur > 0 else fails + 1
                next_check, stall, resumes = now + 30, 0, 0
                pos0, started = 0.0, now
                next_refresh = now + PRESETS.get(want, {}).get('refresh', 0)
                if len(tracks) > 1:
                    threading.Thread(target=_prefetch_audio, args=(tracks[1],), daemon=True).start()
            elif now >= track_end - 1:
                # trecem la urmatoarea piesa (tranzitie scurta, doar la schimbare)
                idx += 1
                if idx >= len(tracks):
                    tracks = preset_track_ids(want) or tracks
                    idx = 0
                dur = autodj_play_track(tracks[idx], ip)
                track_end = now + (dur if dur > 0 else 300)
                fails = 0 if dur > 0 else fails + 1
                next_check, stall, resumes = now + 30, 0, 0
                pos0, started = 0.0, now
                nxt = tracks[(idx + 1) % len(tracks)]
                threading.Thread(target=_prefetch_audio, args=(nxt,), daemon=True).start()
            elif now >= next_check:
                # SUPRAVEGHERE: chiar canta streamerul? (altfel muzica moare in liniste)
                next_check = now + 20
                st = streamer_status(ip)
                if st in ('play', 'load'):
                    stall = 0
                    if now > next_beat:
                        next_beat = now + 300
                        logger.info(f'Auto-DJ: merge ({cur_key}), mai are ~{int(track_end-now)}s')
                else:
                    stall += 1
                    resumes += 1
                    # cat s-a scurs din mix pana s-a rupt
                    elapsed = pos0 + max(0.0, now - started)
                    if stall <= 3 and resumes <= 4 and elapsed > 30:
                        # CONTINUAM mixul din locul rupt (nu de la inceput!)
                        logger.warning(f'Streamerul nu reda (status="{st}") - continui din {int(elapsed)}s (reluarea {resumes})')
                        dur = autodj_play_track(tracks[idx], ip, start=elapsed)
                        pos0, started = elapsed, now
                        track_end = now + max(30, (dur - elapsed) if dur > elapsed else 300)
                    else:
                        # piesa asta cere prea multe reluari azi => mergem mai departe
                        idx = (idx + 1) % len(tracks)
                        stall, resumes = 0, 0
                        logger.warning(f'Piesa tot cade (status="{st}") - trec la urmatoarea.')
                        dur = autodj_play_track(tracks[idx], ip)
                        pos0, started = 0.0, now
                        track_end = now + (dur if dur > 0 else 300)
                    next_check = now + 30
            # PLAYLIST COLABORATIV: recitim lista si punem piesele noi la rand
            rf = PRESETS.get(cur_key, {}).get('refresh', 0)
            if cur_key and rf and now >= next_refresh:
                next_refresh = now + rf
                fresh = preset_track_ids(cur_key)
                if fresh:
                    noi = [v for v in fresh if v not in tracks]
                    if noi:
                        tracks[idx + 1:idx + 1] = noi   # se aud imediat dupa piesa curenta
                        logger.info(f'{cur_key}: {len(noi)} piese noi in playlist - le pun la rand')

            # GARDA anti-bucla: daca esueaza in lant, incetinim
            if fails > 3:
                logger.warning('Auto-DJ: esecuri repetate, astept 30s.')
                time.sleep(30)
                fails = 0
        except Exception:
            logger.exception('Auto-DJ: eroare in bucla')
        time.sleep(3)


@app.get('/favicon.ico')
def favicon():
    return ('', 204)


@app.get('/api/presets')
def presets_list():
    return jsonify(active=active_preset(),
                   presets=[{'key': k, 'name': v['name']} for k, v in PRESETS.items()],
                   schedule=SCHEDULE)


@app.get('/api/preset/<key>')
def preset_tracks(key):
    # pentru redare manuala din UI: intoarce piesele preset-ului
    if key not in PRESETS:
        return jsonify(error='preset necunoscut'), 404
    ids = preset_track_ids(key)
    if not ids:
        logger.warning(f'Preset {key}: 0 piese gasite')
        return jsonify(error='nu am gasit piese acum'), 502
    # NU cerem durata aici (ar dura zeci de secunde si expira in browser).
    # Durata se afla oricum la pornirea fiecarei piese.
    out = [{'id': vid, 'title': PRESETS[key]['name'], 'artist': '',
            'duration': 0, 'thumb': ''} for vid in ids]
    logger.info(f'Preset {key}: trimit {len(out)} piese catre aplicatie')
    return jsonify(name=PRESETS[key]['name'], tracks=out)


@app.get('/api/autodj')
def autodj_get():
    return jsonify(enabled=AUTODJ['enabled'], ip=AUTODJ['ip'],
                   active=active_preset(),
                   forced=(AUTODJ.get('forced') or ''),
                   override=max(0, int(AUTODJ['override_until'] - time.time())))


@app.get('/api/autodj/set')
def autodj_set():
    on = request.args.get('on')
    ip = request.args.get('ip', '')
    if IP_RE.match(ip):
        AUTODJ['ip'] = ip
    if on is not None:
        AUTODJ['enabled'] = on in ('1', 'true', 'on')
        AUTODJ['override_until'] = 0
    save_state()
    logger.info(f'Auto-DJ set: enabled={AUTODJ["enabled"]} ip={AUTODJ["ip"]}')
    # bucla autodj_loop preia in ~3s si porneste redarea pe rand
    return jsonify(ok=True, enabled=AUTODJ['enabled'], ip=AUTODJ['ip'])


@app.get('/api/autodj/pause')
def autodj_pause():
    # cand cineva redă manual din UI, punem Auto-DJ pe pauza temporar
    mins = int(request.args.get('min', '120') or 120)
    if AUTODJ['enabled']:
        AUTODJ['override_until'] = time.time() + mins * 60
    return jsonify(ok=True, override_min=mins)


@app.get('/api/autodj/play/<key>')
def autodj_play_preset(key):
    # Butoanele de playlist: redarea o face SERVERUL (merge si cu browserul inchis).
    if key not in PRESETS:
        return jsonify(error='preset necunoscut'), 404
    hours = float(request.args.get('h', '6') or 6)
    AUTODJ['enabled'] = True
    AUTODJ['override_until'] = 0          # oprim pauza, preluam noi
    AUTODJ['forced'] = key
    AUTODJ['forced_until'] = time.time() + hours * 3600
    if not AUTODJ['ip']:
        find_streamer_ip()
    save_state()
    logger.info(f'Pornesc playlistul "{PRESETS[key]["name"]}" pe server ({hours}h)')
    return jsonify(ok=True, playing=key, name=PRESETS[key]['name'], hours=hours)


@app.get('/api/autodj/program')
def autodj_program():
    # revenire la programul normal (09:00 piscina / 19:30 dolce far niente)
    AUTODJ['forced'] = ''
    AUTODJ['forced_until'] = 0
    AUTODJ['override_until'] = 0
    save_state()
    logger.info('Revin la programul normal.')
    return jsonify(ok=True, active=active_preset())


@app.get('/api/queue/add')
def queue_add():
    # "Reda ce am copiat": link YouTube (piesa/playlist) sau TikTok,
    # pus la boxe prin server. now=1 => se aude imediat.
    url = (request.args.get('url') or '').strip()
    now_flag = (request.args.get('now', '1') in ('1', 'true', 'on'))
    vids = []
    m = re.search(r'(?:v=|youtu\.be/|shorts/|/live/)([A-Za-z0-9_-]{11})', url)
    tik = re.match(r'https?://(?:www\.|vm\.|vt\.|m\.)?tiktok\.com/\S+', url)
    if m:
        vids = [m.group(1)]
    elif tik:
        # TikTok: tinem minte linkul sub o cheie scurta; yt-dlp stie sa-l redea
        import hashlib
        key = 'u:' + hashlib.sha1(url.encode()).hexdigest()[:12]
        dur = 0
        try:
            with yt_dlp.YoutubeDL({**BASE, 'quiet': True}) as ydl:
                info = ydl.extract_info(url, download=False)
            dur = int((info or {}).get('duration') or 0)
        except Exception as ex:
            logger.warning(f'TikTok: nu am putut citi linkul: {ex}')
            return jsonify(error='Nu am putut citi linkul TikTok (e public videoclipul?).'), 400
        _EXT_URLS[key] = {'url': url, 'dur': dur}
        save_ext_urls()
        vids = [key]
    else:
        pl = re.search(r'[?&]list=([A-Za-z0-9_-]{10,})', url)
        if pl and not pl.group(1).startswith('RD'):
            vids = _ids_from_url(url, limit=50)
    if not vids:
        return jsonify(error='Nu recunosc linkul (YouTube sau TikTok).'), 400
    AUTODJ['enabled'] = True
    AUTODJ['override_until'] = 0
    if not AUTODJ['ip']:
        find_streamer_ip()
    save_state()
    with PENDING_LOCK:
        for i, v in enumerate(vids):
            PENDING.append({'vid': v, 'now': now_flag and i == 0})
    logger.info(f'Cerere din aplicatie: {len(vids)} piese '
                + ('- se aud imediat' if now_flag else '- puse la rand'))
    return jsonify(ok=True, added=len(vids), now=now_flag)


if __name__ == '__main__':
    LAN_URL = f'http://{lan_ip()}:8321'
    load_state()
    logger.info(f'Zion Stream v{VERSION} pornit ({"exe" if FROZEN else "python"}) - {LAN_URL}')
    threading.Thread(target=ytdlp_update_loop, daemon=True).start()
    threading.Thread(target=update_loop, daemon=True).start()
    threading.Thread(target=logs_loop, daemon=True).start()
    threading.Thread(target=autodj_loop, daemon=True).start()
    threading.Thread(target=prefetch_all_presets, daemon=True).start()
    print('=' * 50)
    print(f'  Zion Stream v{VERSION} pornit!')
    print('  Deschide in browser (PC sau telefon, acelasi net):')
    print(f'  {LAN_URL}')
    print('=' * 50)
    app.run(host='0.0.0.0', port=8321, threaded=True)
