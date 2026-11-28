#!/usr/bin/env python3
import os
import re
import sys
import json
import time
import shutil
import sqlite3
import threading
import subprocess
from pathlib import Path
from datetime import datetime

APP = "mestreMp3"
VER = "2.0"
HOME = Path.home()
ROOT = HOME / ".mestreMp3"
TMP = ROOT / "tmp"
LOGS = ROOT / "logs"
CFG_FILE = ROOT / "config.json"
DB_FILE = ROOT / "dados.db"
LOG_FILE = LOGS / "execucao.log"

R = "\033[0m"
B = "\033[1m"
D = "\033[2m"
GRN = "\033[38;5;46m"
RED = "\033[38;5;196m"
YEL = "\033[38;5;220m"
CYN = "\033[38;5;51m"
MAG = "\033[38;5;201m"
WHT = "\033[38;5;255m"
BLU = "\033[38;5;39m"
GRY = "\033[38;5;244m"
ORG = "\033[38;5;208m"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 vid TEXT UNIQUE,
 title TEXT, artist TEXT, album TEXT,
 duration INTEGER DEFAULT 0,
 path TEXT, size INTEGER DEFAULT 0,
 bitrate TEXT, status TEXT DEFAULT 'ok',
 added TEXT
);
CREATE TABLE IF NOT EXISTS playlists(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT UNIQUE, created TEXT
);
CREATE TABLE IF NOT EXISTS playlist_items(
 pid INTEGER, tid INTEGER, pos INTEGER,
 PRIMARY KEY(pid, tid)
);
CREATE TABLE IF NOT EXISTS history(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 ts TEXT, vid TEXT, title TEXT, action TEXT, ok INTEGER, msg TEXT
);
CREATE TABLE IF NOT EXISTS queue(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 vid TEXT, url TEXT, title TEXT, artist TEXT, album TEXT,
 duration INTEGER DEFAULT 0, state TEXT DEFAULT 'pendente', added TEXT
);
"""


class Cancelled(Exception):
    pass


class Skip(Exception):
    pass


def w(s=""):
    sys.stdout.write(s + "\n")
    sys.stdout.flush()


def clr():
    sys.stdout.write("\033[H\033[J")
    sys.stdout.flush()


def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().isoformat(timespec='seconds')}] {msg}\n")
    except Exception:
        pass


def default_dir():
    for p in (HOME / "storage" / "downloads", HOME / "storage" / "music", HOME / "Downloads"):
        if p.parent.exists():
            return str(p / "MestreMp3")
    return str(HOME / "MestreMp3")


def _bootstrap():
    import importlib
    pkgs = {"yt_dlp": "yt-dlp", "mutagen": "mutagen"}
    miss = []
    for mod, pkg in pkgs.items():
        try:
            importlib.import_module(mod)
        except Exception:
            miss.append(pkg)
    if not miss:
        return
    w(f"{YEL}Preparando dependências...{R}")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", *miss])
    importlib.invalidate_caches()
    for mod in pkgs:
        try:
            importlib.import_module(mod)
        except Exception:
            w(f"{RED}Falha ao instalar {mod}.{R}")
            sys.exit(1)


_bootstrap()

import yt_dlp
from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, TDRC, APIC
from mutagen.mp3 import MP3


DEFAULTS = {
    "output_dir": "",
    "bitrate": "320",
    "workers": 3,
    "retries": 5,
    "template": "%(artist,uploader)s - %(title)s [%(id)s].%(ext)s",
    "embed_cover": True,
    "embed_meta": True,
    "normalize": False,
    "organize": True,
    "search_count": 10,
    "skip_existing": True,
    "min_free_mb": 150,
}

BOOL_KEYS = ("embed_cover", "embed_meta", "normalize", "organize", "skip_existing")
INT_KEYS = ("workers", "retries", "search_count", "min_free_mb")


class Config:
    def __init__(self):
        self.lock = threading.RLock()
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        with self.lock:
            if CFG_FILE.exists():
                try:
                    raw = json.loads(CFG_FILE.read_text(encoding="utf-8"))
                    for k in DEFAULTS:
                        if k in raw:
                            self.data[k] = raw[k]
                except Exception:
                    pass
            if not self.data["output_dir"]:
                self.data["output_dir"] = default_dir()

    def save(self):
        with self.lock:
            tmp = CFG_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, CFG_FILE)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        with self.lock:
            self.data[k] = v
        self.save()


class DB:
    def __init__(self):
        self.lock = threading.RLock()
        self.c = sqlite3.connect(str(DB_FILE), check_same_thread=False, timeout=30)
        self.c.row_factory = sqlite3.Row
        with self.lock:
            self.c.execute("PRAGMA journal_mode=WAL")
            self.c.execute("PRAGMA synchronous=NORMAL")
            self.c.executescript(SCHEMA)
            self.c.commit()

    def add_track(self, vid, title, artist, album, dur, path, size, br):
        with self.lock:
            self.c.execute(
                "INSERT INTO tracks(vid,title,artist,album,duration,path,size,bitrate,status,added)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(vid) DO UPDATE SET title=excluded.title, artist=excluded.artist,"
                " path=excluded.path, size=excluded.size, added=excluded.added",
                (vid, title, artist, album, dur, path, size, br, "ok",
                 datetime.now().isoformat(timespec="seconds")),
            )
            self.c.commit()

    def track_by_vid(self, vid):
        if not vid:
            return None
        with self.lock:
            return self.c.execute("SELECT * FROM tracks WHERE vid=?", (vid,)).fetchone()

    def tracks(self, q="", limit=20, off=0):
        with self.lock:
            if q:
                like = f"%{q}%"
                return self.c.execute(
                    "SELECT * FROM tracks WHERE title LIKE ? OR artist LIKE ?"
                    " ORDER BY added DESC LIMIT ? OFFSET ?", (like, like, limit, off)).fetchall()
            return self.c.execute(
                "SELECT * FROM tracks ORDER BY added DESC LIMIT ? OFFSET ?", (limit, off)).fetchall()

    def count_tracks(self, q=""):
        with self.lock:
            if q:
                like = f"%{q}%"
                return self.c.execute(
                    "SELECT COUNT(*) FROM tracks WHERE title LIKE ? OR artist LIKE ?",
                    (like, like)).fetchone()[0]
            return self.c.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]

    def del_track(self, tid):
        with self.lock:
            self.c.execute("DELETE FROM playlist_items WHERE tid=?", (tid,))
            self.c.execute("DELETE FROM tracks WHERE id=?", (tid,))
            self.c.commit()

    def stats(self):
        with self.lock:
            n, size, dur = self.c.execute(
                "SELECT COUNT(*), COALESCE(SUM(size),0), COALESCE(SUM(duration),0) FROM tracks").fetchone()
            ok = self.c.execute("SELECT COUNT(*) FROM history WHERE ok=1").fetchone()[0]
            fail = self.c.execute("SELECT COUNT(*) FROM history WHERE ok=0").fetchone()[0]
        return {"n": n, "size": size, "dur": dur, "ok": ok, "fail": fail}

    def top_artists(self, n=8):
        with self.lock:
            return self.c.execute(
                "SELECT artist, COUNT(*) c FROM tracks GROUP BY artist ORDER BY c DESC LIMIT ?",
                (n,)).fetchall()

    def hist(self, vid, title, action, ok, msg):
        with self.lock:
            self.c.execute(
                "INSERT INTO history(ts,vid,title,action,ok,msg) VALUES(?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), vid or "", title or "", action, 1 if ok else 0, msg or ""))
            self.c.commit()

    def hist_list(self, n=40):
        with self.lock:
            return self.c.execute("SELECT * FROM history ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    def add_queue(self, vid, url, title, artist, album, dur):
        with self.lock:
            cur = self.c.execute(
                "INSERT INTO queue(vid,url,title,artist,album,duration,state,added) VALUES(?,?,?,?,?,?,?,?)",
                (vid or "", url, title or url, artist or "", album or "", int(dur or 0), "pendente",
                 datetime.now().isoformat(timespec="seconds")))
            self.c.commit()
            return cur.lastrowid

    def pending(self):
        with self.lock:
            return self.c.execute("SELECT * FROM queue WHERE state='pendente' ORDER BY id").fetchall()

    def queue_rows(self):
        with self.lock:
            return self.c.execute(
                "SELECT * FROM queue WHERE state IN ('pendente','erro') ORDER BY id LIMIT 200").fetchall()

    def set_qstate(self, qid, state):
        with self.lock:
            self.c.execute("UPDATE queue SET state=? WHERE id=?", (state, qid))
            self.c.commit()

    def del_queue(self, qid):
        with self.lock:
            self.c.execute("DELETE FROM queue WHERE id=?", (qid,))
            self.c.commit()

    def clear_queue(self):
        with self.lock:
            self.c.execute("DELETE FROM queue")
            self.c.commit()

    def reset_errors(self):
        with self.lock:
            self.c.execute("UPDATE queue SET state='pendente' WHERE state='erro'")
            self.c.commit()

    def new_playlist(self, name):
        with self.lock:
            try:
                self.c.execute("INSERT INTO playlists(name,created) VALUES(?,?)",
                               (name, datetime.now().isoformat(timespec="seconds")))
                self.c.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def playlists(self):
        with self.lock:
            return self.c.execute("SELECT * FROM playlists ORDER BY name").fetchall()

    def del_playlist(self, pid):
        with self.lock:
            self.c.execute("DELETE FROM playlist_items WHERE pid=?", (pid,))
            self.c.execute("DELETE FROM playlists WHERE id=?", (pid,))
            self.c.commit()

    def add_to_pl(self, pid, tid):
        with self.lock:
            try:
                self.c.execute("INSERT INTO playlist_items(pid,tid,pos) VALUES(?,?,0)", (pid, tid))
                self.c.commit()
            except sqlite3.IntegrityError:
                pass

    def pl_tracks(self, pid):
        with self.lock:
            return self.c.execute(
                "SELECT t.* FROM tracks t JOIN playlist_items i ON i.tid=t.id"
                " WHERE i.pid=? ORDER BY t.artist, t.title", (pid,)).fetchall()

    def del_from_pl(self, pid, tid):
        with self.lock:
            self.c.execute("DELETE FROM playlist_items WHERE pid=? AND tid=?", (pid, tid))
            self.c.commit()


class Task:
    def __init__(self, engine, qid, row):
        self.engine = engine
        self.qid = qid
        self.vid = row["vid"] or ""
        self.url = row["url"]
        self.title = row["title"] or row["url"]
        self.artist = row["artist"] or ""
        self.album = row["album"] or ""
        self.duration = row["duration"] or 0
        self.state = "fila"
        self.pct = 0.0
        self.speed = ""
        self.eta = ""
        self.size = ""
        self.err = ""
        self.path = ""
        self.lock = threading.Lock()

    def progress(self, d):
        if self.engine.stop.is_set():
            raise Cancelled()
        st = d.get("status")
        if st == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            got = d.get("downloaded_bytes") or 0
            sp = d.get("speed") or 0
            eta = d.get("eta")
            with self.lock:
                self.state = "baixando"
                self.pct = (got / total * 100) if total else 0.0
                self.speed = f"{sp / 1048576:.2f} MB/s" if sp else ""
                self.size = f"{got / 1048576:.1f}/{total / 1048576:.1f} MB" if total else f"{got / 1048576:.1f} MB"
                self.eta = f"{int(eta) // 60:02d}:{int(eta) % 60:02d}" if eta else ""
        elif st == "finished":
            with self.lock:
                self.state = "processando"
                self.pct = 100.0
                self.speed = ""

    def post(self, d):
        if self.engine.stop.is_set():
            raise Cancelled()
        with self.lock:
            self.state = "convertendo"


class Engine:
    def __init__(self, app):
        self.app = app
        self.cfg = app.cfg
        self.db = app.db
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.tasks = {}
        self.finished = 0
        self.failed = 0
        self._painted = 0

    def load_pending(self):
        self.tasks = {}
        for r in self.db.pending():
            self.tasks[r["id"]] = Task(self, r["id"], r)
        return len(self.tasks)

    def _next(self):
        with self.lock:
            for t in sorted(self.tasks.values(), key=lambda x: x.qid):
                if t.state == "fila":
                    t.state = "iniciando"
                    return t
        return None

    def _bar(self, pct):
        n = int(max(0.0, min(100.0, pct)) / 5)
        return f"{GRN}{'█' * n}{GRY}{'░' * (20 - n)}{R}"

    def paint(self):
        with self.lock:
            rows = sorted(self.tasks.values(), key=lambda x: x.qid)
            fila = sum(1 for t in rows if t.state in ("fila", "iniciando"))
            lines = [
                f"{B}{CYN}mestreMp3{R} {GRY}v{VER}{R}   {GRN}ok {self.finished}{R}  "
                f"{RED}falhas {self.failed}{R}  {GRY}restantes {fila}{R}",
                "",
            ]
            for t in rows[:14]:
                title = t.title[:42]
                if t.state in ("ok", "existente"):
                    tag = f"{GRN}✔{R}"
                elif t.state == "erro":
                    tag = f"{RED}✖{R}"
                elif t.state in ("baixando", "convertendo", "processando", "iniciando"):
                    tag = f"{YEL}▼{R}"
                else:
                    tag = f"{GRY}•{R}"
                if t.state == "baixando":
                    lines.append(f"{tag} {title:<42} {self._bar(t.pct)} {t.pct:5.1f}% "
                                 f"{GRY}{t.speed} {t.size} {t.eta}{R}")
                elif t.state == "erro":
                    lines.append(f"{tag} {title:<42} {RED}{t.err[:38]}{R}")
                else:
                    lines.append(f"{tag} {title:<42} {GRY}{t.state}{R}")
        if self._painted:
            sys.stdout.write(f"\033[{self._painted}A")
        for ln in lines:
            sys.stdout.write("\033[2K" + ln + "\n")
        sys.stdout.flush()
        self._painted = len(lines)

    def _pps(self):
        pps = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                "preferredquality": str(self.cfg["bitrate"])}]
        if self.cfg["embed_meta"]:
            pps.append({"key": "FFmpegMetadata", "add_metadata": True})
        if self.cfg["embed_cover"]:
            pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
        return pps

    def _safe(self, name):
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")
        return name[:60] or "Sem artista"

    def _normalize(self, p):
        ff = shutil.which("ffmpeg")
        if not ff:
            return
        tmp = str(p) + ".nrm.mp3"
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(p),
                            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                            "-c:a", "libmp3lame", "-b:a", f"{self.cfg['bitrate']}k", tmp],
                           capture_output=True)
        if r.returncode == 0 and Path(tmp).exists() and Path(tmp).stat().st_size > 2048:
            os.replace(tmp, p)
        else:
            try:
                Path(tmp).unlink()
            except Exception:
                pass

    def _tag(self, p, t, thumb):
        try:
            try:
                tags = ID3(str(p))
            except ID3NoHeaderError:
                tags = ID3()
            tags.delete()
            if t.title:
                tags.add(TIT2(encoding=3, text=t.title))
            if t.artist:
                tags.add(TPE1(encoding=3, text=t.artist))
            if t.album:
                tags.add(TALB(encoding=3, text=t.album))
            tags.add(TDRC(encoding=3, text=str(datetime.now().year)))
            if thumb and Path(thumb).exists():
                ext = Path(thumb).suffix.lower()
                mime = "image/png" if ext == ".png" else "image/jpeg"
                tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover",
                              data=Path(thumb).read_bytes()))
            tags.save(str(p), v2_version=3)
        except Exception:
            pass

    def _one(self, t):
        out = Path(self.cfg["output_dir"])
        try:
            out.mkdir(parents=True, exist_ok=True)
            if t.vid and self.cfg["skip_existing"]:
                ex = self.db.track_by_vid(t.vid)
                if ex and Path(ex["path"]).exists():
                    with t.lock:
                        t.state = "existente"
                        t.path = ex["path"]
                    self.db.set_qstate(t.qid, "existente")
                    with self.lock:
                        self.finished += 1
                    return
            free = shutil.disk_usage(str(out)).free / 1048576
            if free < int(self.cfg["min_free_mb"]):
                raise RuntimeError(f"espaço insuficiente ({free:.0f} MB livres)")
            opts = {
                "format": "bestaudio/best",
                "outtmpl": self.cfg["template"],
                "paths": {"home": str(out), "temp": str(TMP)},
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
                "retries": int(self.cfg["retries"]),
                "fragment_retries": int(self.cfg["retries"]),
                "concurrent_fragment_downloads": 4,
                "writethumbnail": bool(self.cfg["embed_cover"]),
                "noplaylist": True,
                "continuedl": True,
                "socket_timeout": 30,
                "ignoreerrors": False,
                "progress_hooks": [t.progress],
                "postprocessor_hooks": [t.post],
                "postprocessors": self._pps(),
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(t.url, download=True)
                if not info:
                    raise RuntimeError("sem resposta do servidor")
                if info.get("entries"):
                    info = [e for e in info["entries"] if e][0]
                vid = info.get("id") or t.vid
                t.vid = vid
                t.title = info.get("track") or info.get("title") or t.title
                t.artist = info.get("artist") or info.get("creator") or info.get("uploader") or t.artist
                t.album = info.get("album") or t.album
                path = info.get("filepath") or ydl.prepare_filename(info)
            p = Path(path)
            if p.suffix.lower() != ".mp3":
                alt = p.with_suffix(".mp3")
                if alt.exists():
                    p = alt
            if not p.exists() and vid:
                cands = [x for x in out.rglob("*.mp3") if vid in x.name]
                if cands:
                    p = max(cands, key=lambda x: x.stat().st_mtime)
            if not p.exists():
                raise RuntimeError("arquivo final não encontrado")
            if self.cfg["normalize"]:
                self._normalize(p)
            stem = p.with_suffix("")
            thumbs = [x for x in stem.parent.glob(stem.name + ".*")
                      if x != p and x.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
            if self.cfg["embed_meta"] or self.cfg["embed_cover"]:
                self._tag(p, t, thumbs[0] if thumbs else None)
            for th in thumbs:
                try:
                    th.unlink()
                except Exception:
                    pass
            if self.cfg["organize"]:
                ddir = out / self._safe(t.artist or "Sem artista")
                ddir.mkdir(parents=True, exist_ok=True)
                dest = ddir / p.name
                if dest.exists() and dest != p:
                    dest = ddir / f"{p.stem}-{int(time.time())}{p.suffix}"
                shutil.move(str(p), str(dest))
                p = dest
            size = p.stat().st_size
            try:
                dur = int(MP3(str(p)).info.length)
            except Exception:
                dur = t.duration
            self.db.add_track(vid, t.title, t.artist, t.album, dur, str(p), size,
                              str(self.cfg["bitrate"]))
            with t.lock:
                t.state = "ok"
                t.pct = 100.0
                t.path = str(p)
            self.db.set_qstate(t.qid, "ok")
            self.db.hist(vid, t.title, "download", 1, str(p))
            log(f"OK {t.title} -> {p}")
            with self.lock:
                self.finished += 1
        except Cancelled:
            with t.lock:
                t.state = "fila"
            self.db.set_qstate(t.qid, "pendente")
        except Exception as e:
            msg = str(e).replace("\n", " ").strip()[:140] or "erro desconhecido"
            with t.lock:
                t.state = "erro"
                t.err = msg
            self.db.set_qstate(t.qid, "erro")
            self.db.hist(t.vid, t.title, "download", 0, msg)
            log(f"ERRO {t.title}: {msg}")
            with self.lock:
                self.failed += 1

    def _worker(self):
        while not self.stop.is_set():
            t = self._next()
            if t is None:
                with self.lock:
                    if all(x.state != "fila" for x in self.tasks.values()):
                        break
                time.sleep(0.12)
                continue
            self._one(t)

    def run(self):
        total = self.load_pending()
        if not total:
            w(f"{YEL}Nada pendente na fila.{R}")
            return
        self.stop.clear()
        self.finished = 0
        self.failed = 0
        self._painted = 0
        workers = max(1, min(int(self.cfg["workers"]), 8))
        ths = [threading.Thread(target=self._worker, daemon=True) for _ in range(workers)]
        for th in ths:
            th.start()
        try:
            while any(th.is_alive() for th in ths):
                self.paint()
                time.sleep(0.35)
        except KeyboardInterrupt:
            self.stop.set()
            w("")
            w(f"{YEL}Cancelando downloads ativos...{R}")
            for th in ths:
                th.join(timeout=20)
        self.paint()
        w("")
        w(f"{GRN}Concluídos: {self.finished}{R}   {RED}Falhas: {self.failed}{R}")


class App:
    def __init__(self):
        ROOT.mkdir(parents=True, exist_ok=True)
        TMP.mkdir(parents=True, exist_ok=True)
        LOGS.mkdir(parents=True, exist_ok=True)
        self.cfg = Config()
        self.db = DB()
        Path(self.cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
        self.engine = Engine(self)
        self.alive = True
        if shutil.which("termux-wake-lock"):
            subprocess.run(["termux-wake-lock"], capture_output=True)

    def ask(self, label):
        try:
            return input(f"{B}{CYN}{label}:{R} ").strip()
        except EOFError:
            return ""

    def pause(self):
        try:
            input(f"{D}enter para continuar{R}")
        except EOFError:
            pass

    def confirm(self, label):
        return self.ask(label + " (s/n)").lower() in ("s", "sim", "y", "1")

    def top(self, title):
        w(f"{B}{CYN}┌{'─' * 52}┐{R}")
        w(f"{B}{CYN}│{R} {B}{WHT}{title[:50]:<50}{R} {B}{CYN}│{R}")
        w(f"{B}{CYN}└{'─' * 52}┘{R}")

    def banner(self):
        w("")
        w(f"{B}{CYN}╔{'═' * 52}╗{R}")
        w(f"{B}{CYN}║{R}{B}{WHT}{'  MESTRE MP3':<40}{'v' + VER:>12}{R}{B}{CYN}║{R}")
        w(f"{B}{CYN}║{R}{GRY}{'  baixador de música · terminal':<52}{R}{B}{CYN}║{R}")
        w(f"{B}{CYN}╚{'═' * 52}╝{R}")

    def hms(self, s):
        s = int(s or 0)
        h, m, sec = s // 3600, (s % 3600) // 60, s % 60
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"

    def mb(self, b):
        b = float(b or 0)
        return f"{b / 1048576:.1f} MB" if b >= 1048576 else f"{b / 1024:.0f} KB"

    def _parse_sel(self, s, n):
        out = []
        for part in re.split(r"[,\s]+", s.strip()):
            if not part:
                continue
            if "-" in part:
                try:
                    a, b = part.split("-", 1)
                    a, b = int(a), int(b)
                except ValueError:
                    continue
                for i in range(a, b + 1):
                    if 1 <= i <= n and i not in out:
                        out.append(i)
            else:
                try:
                    i = int(part)
                except ValueError:
                    continue
                if 1 <= i <= n and i not in out:
                    out.append(i)
        return out

    def _search(self, q, n):
        opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
                "skip_download": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{q}", download=False)
        res = []
        for e in (info.get("entries") or []):
            if not e or not e.get("id"):
                continue
            vc = e.get("view_count") or 0
            views = f"{vc / 1000000:.1f}M" if vc >= 1000000 else (
                f"{vc / 1000:.0f}K" if vc >= 1000 else str(vc))
            res.append({
                "id": e["id"],
                "url": e.get("url") or f"https://www.youtube.com/watch?v={e['id']}",
                "title": e.get("title") or "?",
                "artist": e.get("uploader") or e.get("channel") or "",
                "duration": int(e.get("duration") or 0),
                "dur": self.hms(e.get("duration") or 0),
                "views": f"{views} views",
            })
        return res

    def _enqueue(self, vid, url, title, artist, album, dur):
        if not url:
            return
        self.db.add_queue(vid, url, title, artist, album, dur)

    def buscar(self):
        clr()
        self.top("BUSCAR")
        q = self.ask("Nome ou artista")
        if not q:
            return
        w(f"{GRY}Buscando...{R}")
        try:
            res = self._search(q, int(self.cfg["search_count"]))
        except Exception as e:
            w(f"{RED}Falha na busca: {e}{R}")
            self.pause()
            return
        if not res:
            w(f"{YEL}Nada encontrado.{R}")
            self.pause()
            return
        clr()
        self.top("RESULTADOS")
        for i, r in enumerate(res, 1):
            w(f"{B}{i:>2}{R} {WHT}{r['title'][:68]}{R}")
            w(f"   {GRY}{r['artist'][:38]} · {r['dur']} · {r['views']}{R}")
        sel = self.ask("Escolha (1,3,5-7 / 0 cancela)")
        ids = self._parse_sel(sel, len(res))
        if not ids:
            return
        for i in ids:
            r = res[i - 1]
            self._enqueue(r["id"], r["url"], r["title"], r["artist"], "", r["duration"])
        w(f"{GRN}{len(ids)} item(ns) adicionado(s) à fila.{R}")
        if self.confirm("Baixar agora?"):
            self.engine.run()
        self.pause()

    def por_link(self):
        clr()
        self.top("BAIXAR POR LINK")
        w(f"{GRY}Um link por linha, linha vazia para concluir.{R}")
        urls = []
        while True:
            u = self.ask("Link")
            if not u:
                break
            if u.startswith("http"):
                urls.append(u)
        if not urls:
            return
        w(f"{GRY}Resolvendo...{R}")
        for u in urls:
            try:
                opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                        "extract_flat": True, "noplaylist": True}
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(u, download=False)
                if not info:
                    raise RuntimeError("vazio")
                if info.get("entries"):
                    info = [e for e in info["entries"] if e][0]
                self._enqueue(info.get("id") or "", info.get("url") or u,
                              info.get("title") or u, info.get("uploader") or "",
                              info.get("album") or "", int(info.get("duration") or 0))
            except Exception as e:
                self._enqueue("", u, u, "", "", 0)
                w(f"{YEL}{u[:50]} → fila direta ({str(e)[:40]}){R}")
        w(f"{GRN}{len(urls)} item(ns) na fila.{R}")
        if self.confirm("Baixar agora?"):
            self.engine.run()
        self.pause()

    def playlist_link(self):
        clr()
        self.top("PLAYLIST POR LINK")
        url = self.ask("URL da playlist")
        if not url:
            return
        w(f"{GRY}Lendo playlist...{R}")
        try:
            opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
                    "skip_download": True}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            w(f"{RED}Erro: {e}{R}")
            self.pause()
            return
        if not info:
            w(f"{RED}Playlist vazia.{R}")
            self.pause()
            return
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            entries = [info]
        w(f"{WHT}{info.get('title') or 'playlist'}{R} · {len(entries)} item(ns)")
        if not self.confirm("Adicionar todos à fila?"):
            return
        for e in entries:
            self._enqueue(e.get("id") or "", e.get("url") or "", e.get("title") or "?",
                          e.get("uploader") or "", info.get("title") or "",
                          int(e.get("duration") or 0))
        w(f"{GRN}{len(entries)} na fila.{R}")
        if self.confirm("Baixar agora?"):
            self.engine.run()
        self.pause()

    def importar(self):
        clr()
        self.top("IMPORTAR LISTA")
        w(f"{GRY}Arquivo .txt com links ou 'artista - musica' por linha.{R}")
        p = Path(self.ask("Caminho do arquivo").strip("'\""))
        if not p.exists():
            w(f"{RED}Arquivo não encontrado.{R}")
            self.pause()
            return
        linhas = [l.strip() for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()]
        linhas = [l for l in linhas if l and not l.startswith("#")]
        if not linhas:
            w(f"{YEL}Arquivo vazio.{R}")
            self.pause()
            return
        n = 0
        for l in linhas:
            try:
                if l.startswith("http"):
                    self._enqueue("", l, l, "", "", 0)
                    n += 1
                else:
                    res = self._search(l, 1)
                    if res:
                        r = res[0]
                        self._enqueue(r["id"], r["url"], r["title"], r["artist"], "", r["duration"])
                        n += 1
            except Exception:
                continue
        w(f"{GRN}{n} item(ns) na fila.{R}")
        if n and self.confirm("Baixar agora?"):
            self.engine.run()
        self.pause()

    def fila(self):
        while True:
            clr()
            self.top("FILA")
            rows = self.db.queue_rows()
            if not rows:
                w(f"{GRY}Fila vazia.{R}")
            for r in rows:
                cor = RED if r["state"] == "erro" else WHT
                w(f"{B}{r['id']:>4}{R} {cor}{r['title'][:50]}{R} {GRY}{r['state']}{R}")
            w("")
            w(f"  {CYN}b{R} baixar  {CYN}r{R} reprocessar erros  {CYN}x{R} remover  "
              f"{CYN}l{R} limpar  {CYN}0{R} voltar")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "b":
                self.engine.run()
                self.pause()
            elif op == "r":
                self.db.reset_errors()
            elif op == "l":
                if self.confirm("Limpar fila inteira?"):
                    self.db.clear_queue()
            elif op == "x":
                i = self.ask("Número da linha")
                if i.isdigit():
                    self.db.del_queue(int(i))

    def biblioteca(self):
        page = 0
        q = ""
        per = 12
        while True:
            clr()
            self.top("BIBLIOTECA")
            total = self.db.count_tracks(q)
            rows = self.db.tracks(q, per, page * per)
            if not rows:
                w(f"{YEL}Nenhuma música aqui.{R}")
            for i, r in enumerate(rows, 1):
                w(f"{B}{i:>2}{R} {WHT}{r['title'][:48]}{R}")
                w(f"   {GRY}{r['artist'][:34]} · {self.hms(r['duration'])} · {self.mb(r['size'])}{R}")
            paginas = (total - 1) // per + 1 if total else 1
            w(f"{GRY}página {page + 1}/{paginas} · {total} música(s){R}")
            w("")
            w(f"  {CYN}n{R} próxima  {CYN}p{R} anterior  {CYN}b{R} buscar  {CYN}2{R} tocar  "
              f"{CYN}3{R} info  {CYN}4{R} remover  {CYN}5{R} exportar m3u  {CYN}0{R} voltar")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "n" and (page + 1) * per < total:
                page += 1
            elif op == "p" and page > 0:
                page -= 1
            elif op == "b":
                q = self.ask("Filtro")
                page = 0
            elif op in ("2", "3", "4"):
                i = self.ask("Número")
                if not i.isdigit() or not (1 <= int(i) <= len(rows)):
                    continue
                r = rows[int(i) - 1]
                if op == "2":
                    self.tocar(r["path"])
                elif op == "3":
                    w(f"{WHT}{r['title']}{R}")
                    w(f"{GRY}{r['artist']} · {self.hms(r['duration'])} · {self.mb(r['size'])}{R}")
                    w(f"{GRY}{r['path']}{R}")
                    self.pause()
                else:
                    if self.confirm("Remover da biblioteca? (o arquivo é mantido)"):
                        self.db.del_track(r["id"])
            elif op == "5":
                self.exportar_m3u(rows)

    def tocar(self, path):
        p = Path(path)
        if not p.exists():
            w(f"{RED}Arquivo ausente.{R}")
            self.pause()
            return
        try:
            if shutil.which("termux-open"):
                subprocess.Popen(["termux-open", str(p)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("am"):
                subprocess.Popen(["am", "start", "-a", "android.intent.action.VIEW",
                                  "-d", f"file://{p}"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                w(f"{YEL}Sem abridor disponível.{R}")
                self.pause()
        except Exception as e:
            w(f"{RED}{e}{R}")
            self.pause()

    def exportar_m3u(self, rows):
        if not rows:
            return
        dest = Path(self.cfg["output_dir"]) / f"playlist_{int(time.time())}.m3u8"
        try:
            with open(dest, "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n")
                for r in rows:
                    f.write(f"#EXTINF:{int(r['duration'])},{r['artist']} - {r['title']}\n{r['path']}\n")
            w(f"{GRN}Exportado: {dest}{R}")
        except Exception as e:
            w(f"{RED}{e}{R}")
        self.pause()

    def playlists(self):
        while True:
            clr()
            self.top("PLAYLISTS LOCAIS")
            rows = self.db.playlists()
            for i, p in enumerate(rows, 1):
                n = len(self.db.pl_tracks(p["id"]))
                w(f"{B}{i:>2}{R} {WHT}{p['name'][:44]}{R} {GRY}{n} música(s){R}")
            if not rows:
                w(f"{GRY}Nenhuma playlist.{R}")
            w("")
            w(f"  {CYN}c{R} criar  {CYN}número{R} abrir  {CYN}x{R} excluir  {CYN}0{R} voltar")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "c":
                nome = self.ask("Nome")
                if nome and not self.db.new_playlist(nome):
                    w(f"{YEL}Já existe.{R}")
                    self.pause()
            elif op == "x":
                i = self.ask("Número")
                if i.isdigit() and 1 <= int(i) <= len(rows):
                    if self.confirm("Excluir playlist?"):
                        self.db.del_playlist(rows[int(i) - 1]["id"])
            elif op.isdigit() and 1 <= int(op) <= len(rows):
                self.abrir_playlist(rows[int(op) - 1])

    def abrir_playlist(self, pl):
        while True:
            clr()
            self.top(f"PLAYLIST · {pl['name'][:36]}")
            rows = self.db.pl_tracks(pl["id"])
            for i, r in enumerate(rows, 1):
                w(f"{B}{i:>2}{R} {WHT}{r['title'][:44]}{R} {GRY}{r['artist'][:26]}{R}")
            if not rows:
                w(f"{GRY}Vazia.{R}")
            w("")
            w(f"  {CYN}a{R} adicionar da biblioteca  {CYN}x{R} remover  {CYN}e{R} exportar  "
              f"{CYN}0{R} voltar")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "a":
                q = self.ask("Buscar na biblioteca")
                res = self.db.tracks(q, 15, 0)
                for i, r in enumerate(res, 1):
                    w(f"{B}{i:>2}{R} {WHT}{r['title'][:44]}{R} {GRY}{r['artist'][:24]}{R}")
                sel = self._parse_sel(self.ask("Adicionar (1,2,3)"), len(res))
                for i in sel:
                    self.db.add_to_pl(pl["id"], res[i - 1]["id"])
            elif op == "x":
                i = self.ask("Número")
                if i.isdigit() and 1 <= int(i) <= len(rows):
                    self.db.del_from_pl(pl["id"], rows[int(i) - 1]["id"])
            elif op == "e":
                self.exportar_m3u(rows)

    def historico(self):
        clr()
        self.top("HISTÓRICO")
        for r in self.db.hist_list(40):
            cor = GRN if r["ok"] else RED
            marca = "ok" if r["ok"] else "falha"
            w(f"{GRY}{r['ts'][11:19]}{R} {cor}{marca:<5}{R} {WHT}{r['title'][:40]}{R}")
        self.pause()

    def estatisticas(self):
        clr()
        self.top("ESTATÍSTICAS")
        s = self.db.stats()
        w(f"  músicas        {B}{WHT}{s['n']}{R}")
        w(f"  tamanho        {B}{WHT}{self.mb(s['size'])}{R}")
        w(f"  duração total  {B}{WHT}{self.hms(s['dur'])}{R}")
        w(f"  downloads ok   {B}{GRN}{s['ok']}{R}")
        w(f"  falhas         {B}{RED}{s['fail']}{R}")
        w("")
        w(f"{GRY}artistas mais baixados{R}")
        for a, c in self.db.top_artists(8):
            w(f"  {WHT}{a or '?'}{R} {GRY}{c}{R}")
        self.pause()

    def config_menu(self):
        keys = ["output_dir", "bitrate", "workers", "retries", "search_count",
                "template", "embed_cover", "embed_meta", "normalize", "organize",
                "skip_existing", "min_free_mb"]
        while True:
            clr()
            self.top("CONFIGURAÇÕES")
            for i, k in enumerate(keys, 1):
                w(f"{B}{i:>2}{R} {WHT}{k:<14}{R} {GRY}{str(self.cfg[k])[:36]}{R}")
            w("")
            w(f"  {CYN}número{R} alterar  {CYN}d{R} padrões  {CYN}0{R} voltar")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "d":
                if self.confirm("Restaurar padrões?"):
                    for k, v in DEFAULTS.items():
                        self.cfg.data[k] = v
                    self.cfg.data["output_dir"] = default_dir()
                    self.cfg.save()
                continue
            if op.isdigit() and 1 <= int(op) <= len(keys):
                k = keys[int(op) - 1]
                val = self.ask(f"{k} (atual: {self.cfg[k]})")
                if not val:
                    continue
                try:
                    if k in BOOL_KEYS:
                        self.cfg[k] = val.lower() in ("1", "s", "sim", "true", "y", "on")
                    elif k in INT_KEYS:
                        self.cfg[k] = max(1, int(val))
                    elif k == "bitrate":
                        self.cfg[k] = val if val in ("128", "192", "256", "320") else "320"
                    else:
                        self.cfg[k] = val
                    if k == "output_dir":
                        Path(val).mkdir(parents=True, exist_ok=True)
                except Exception as e:
                    w(f"{RED}{e}{R}")
                    self.pause()

    def manutencao(self):
        while True:
            clr()
            self.top("MANUTENÇÃO")
            itens = [("1", "Limpar temporários"), ("2", "Limpar fila"),
                     ("3", "Otimizar banco"), ("4", "Verificar ffmpeg"),
                     ("5", "Preparar armazenamento"), ("6", "Abrir pasta"),
                     ("7", "Teste de rede"), ("0", "Voltar")]
            for k, v in itens:
                w(f"  {B}{CYN}{k}{R}  {WHT}{v}{R}")
            op = self.ask("Ação")
            if op == "0":
                return
            if op == "1":
                n = 0
                for x in TMP.rglob("*"):
                    try:
                        if x.is_file():
                            x.unlink()
                            n += 1
                    except Exception:
                        pass
                w(f"{GRN}{n} arquivo(s) removido(s).{R}")
                self.pause()
            elif op == "2":
                if self.confirm("Apagar toda a fila?"):
                    self.db.clear_queue()
            elif op == "3":
                self.db.c.execute("VACUUM")
                self.db.c.execute("PRAGMA optimize")
                w(f"{GRN}Banco otimizado.{R}")
                self.pause()
            elif op == "4":
                ff = shutil.which("ffmpeg")
                w(f"{GRN}{ff}{R}" if ff else f"{RED}ffmpeg ausente: pkg install ffmpeg{R}")
                self.pause()
            elif op == "5":
                if shutil.which("termux-setup-storage"):
                    subprocess.run(["termux-setup-storage"])
                w(f"{GRN}Concluído. Reinicie o app se mudou a pasta.{R}")
                self.pause()
            elif op == "6":
                d = Path(self.cfg["output_dir"])
                d.mkdir(parents=True, exist_ok=True)
                w(f"{WHT}{d}{R}")
                self.pause()
            elif op == "7":
                try:
                    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                           "skip_download": True}) as ydl:
                        ydl.extract_info("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                                         download=False)
                    w(f"{GRN}Rede e extração funcionando.{R}")
                except Exception as e:
                    w(f"{RED}Falha: {e}{R}")
                self.pause()

    def menu(self):
        w("")
        w(f"{GRY}──────────────────────────────────────────────────────{R}")
        itens = [("1", "Buscar e baixar"), ("2", "Baixar por link"),
                 ("3", "Baixar playlist por link"), ("4", "Importar lista de arquivo"),
                 ("5", "Fila de downloads"), ("6", "Biblioteca"),
                 ("7", "Playlists locais"), ("8", "Histórico"),
                 ("9", "Estatísticas"), ("10", "Configurações"),
                 ("11", "Manutenção"), ("0", "Sair")]
        for k, v in itens:
            w(f"  {B}{CYN}{k:>2}{R}  {WHT}{v}{R}")
        w(f"{GRY}──────────────────────────────────────────────────────{R}")
        w(f"{D}pasta: {self.cfg['output_dir']}{R}")

    def run(self):
        if not shutil.which("ffmpeg"):
            clr()
            self.top("FFMPEG AUSENTE")
            w(f"{YEL}Conversão para MP3 precisa do ffmpeg.{R}")
            w(f"  pkg install ffmpeg")
            self.pause()
        while self.alive:
            clr()
            self.banner()
            self.menu()
            op = self.ask("Opção")
            if op == "1":
                self.buscar()
            elif op == "2":
                self.por_link()
            elif op == "3":
                self.playlist_link()
            elif op == "4":
                self.importar()
            elif op == "5":
                self.fila()
            elif op == "6":
                self.biblioteca()
            elif op == "7":
                self.playlists()
            elif op == "8":
                self.historico()
            elif op == "9":
                self.estatisticas()
            elif op == "10":
                self.config_menu()
            elif op == "11":
                self.manutencao()
            elif op == "0":
                self.alive = False
        w("")
        w(f"{CYN}mestreMp3 encerrado.{R}")


def main():
    app = None
    try:
        app = App()
        app.run()
    except KeyboardInterrupt:
        w("")
        w(f"{YEL}Interrompido.{R}")
    finally:
        try:
            if app:
                app.engine.stop.set()
                app.db.c.close()
        except Exception:
            pass
        if shutil.which("termux-wake-unlock"):
            subprocess.run(["termux-wake-unlock"], capture_output=True)
        w(f"{R}")


if __name__ == "__main__":
    main()
