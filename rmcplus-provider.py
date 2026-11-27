#!/usr/bin/env python3
"""Experimental public RMC+ metadata catalogue, version 0.6."""
import argparse
import subprocess
import shutil
import json
import sqlite3
import sys
import time
from urllib.parse import urlsplit, parse_qsl, urlencode
from urllib.request import urlopen
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead, RemoteDisconnected

BASE = 'https://bff.rmcplus.fr/v1'
CHANNELS = {'RMC Story': 'carrou-hybrid-tous-les-replays-rmc-story-1', 'RMC Découverte': 'hybrid-carrou-rmc-decouverte-tous-les-programmes', 'RMC Life': 'carrou-hybrid-tous-les-replays-rmc-life'}

def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values(): yield from walk(v)
    elif isinstance(o, list):
        for v in o: yield from walk(v)

def action(x, kind):
    return next((a for a in x.get('call_to_actions', []) if a.get('type') == kind and a.get('endpoint')), {})

def normalize(x, parent='', channel=''):
    e = x.get('etiquette') or {}
    a = action(x, 'regarder') or action(x, 'lien')
    title = x.get('titre') or x.get('sous_titre') or (x.get('background_image') or {}).get('alt', '')
    r = dict(id=str(x['id']), channel=channel, title=parent or title, subtitle=title if parent else '', duration=e.get('duree'), season_episode=e.get('saison_episode'), description=x.get('description'), url=a.get('url'), endpoint=a.get('endpoint'), authent=x.get('authent'))
    for k in ('info_publication', 'info_diffusion'):
        d = x.get(k) or {}
        t = d.get('texte', '').casefold()
        if 'diffusé' in t: r['date_diffusion'] = d.get('date')
        elif 'disponible jusqu' in t: r['date_expiration'] = d.get('date')
    return r

class Client:
    def __init__(self, delay):
        self.delay = delay
        self.requests = 0
        self.warnings = []
        self.errors = []
    def warn(self, msg):
        self.warnings.append(msg)
        print('ATTENTION:', msg, file=sys.stderr)
    def error(self, msg):
        self.errors.append(msg)
        print("ERREUR:", msg, file=sys.stderr)
    def get(self, endpoint, **params):
        u = urlsplit(endpoint)
        if u.scheme or u.netloc or u.path not in ('/page',) and not u.path.startswith('/composant/contenu/'):
            raise ValueError('Endpoint inattendu: ' + endpoint)
        q = dict(parse_qsl(u.query)); q.update(model='web', **params)
        for attempt in range(3):
            if self.requests: time.sleep(self.delay)
            self.requests += 1
            try:
                with urlopen(BASE + u.path + '?' + urlencode(q), timeout=30) as r:
                    return json.load(r)
            except HTTPError as e:
                if e.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                    raise
                wait = 2 ** (attempt + 1)
                retry_after = e.headers.get('Retry-After') if e.headers else None
                if retry_after:
                    if not retry_after.isdigit() or int(retry_after) > 120:
                        raise
                    wait = max(wait, int(retry_after))
                reason = str(e)
            except (URLError, TimeoutError, ConnectionError, IncompleteRead, RemoteDisconnected) as e:
                if attempt == 2: raise
                wait = 2 ** (attempt + 1)
                reason = str(e)
            print(f'REESSAI HTTP: {endpoint}: {reason}; attente {wait}s', file=sys.stderr)
            time.sleep(wait)
    def paginate(self, first, endpoint, size=50):
        sizes = (size,) + tuple(n for n in (150, 100, 75, 50) if n < size)
        had_incomplete = False
        for attempt, size in enumerate(sizes):
            if attempt:
                first = self.get(endpoint, page_number=1, page_size=size)
            total = int(first['total_items'])
            if total < 0: raise ValueError('Total negatif')
            items = list(first['items'])
            changed = False
            missing = len(items) != min(size, total)
            for page in range(2, (total + size - 1)//size + 1):
                d = self.get(endpoint, page_number=page, page_size=size)
                batch = d['items']
                changed |= int(d['total_items']) != total
                missing |= len(batch) != min(size, total - (page-1)*size)
                items.extend(batch)
            unique = len({str(x['id']) for x in items})
            msg = f'Pagination: taille={size}, {len(items)} occurrences, {unique} uniques, {total} attendus: {endpoint}'
            if not changed and not missing and unique == total:
                print(msg, file=sys.stderr)
                return items
            had_incomplete |= missing or changed
            if attempt < len(sizes) - 1:
                print('REESSAI:', msg, file=sys.stderr)
            elif had_incomplete:
                self.error(msg + ' (pages incompletes ou total variable)')
            else:
                self.warn(msg)
        return items

def merge(rows, r):
    key = r['id']; old = rows.setdefault(key, {})
    for k, v in r.items():
        if v is not None and v != '' and (k not in old or old[k] is None or old[k] == ''): old[k] = v

def update(db, args):
    c = Client(args.delay); start = time.monotonic(); failed = False
    for channel in ([args.channel] if args.channel else CHANNELS):
        rows = {}; programs = {}; count = 0; before = len(c.warnings); errors_before = len(c.errors)
        try:
            ep = '/composant/contenu/' + CHANNELS[channel] + '?source=cms&type=mosaique&page_id=accueil'
            for x in c.paginate(c.get(ep, page_number=1, page_size=200), ep, 200): programs[str(x['id'])] = x
            print(f'{channel}: {len(programs)} programmes', flush=True)
            for i, x in enumerate(programs.values(), 1):
                if args.limit and i > args.limit: break
                try:
                    a = action(x, 'regarder')
                    if a:
                        r = normalize(x, channel=channel)
                        if args.enrich:
                            d = c.get(a['endpoint'])
                            s = next(s for s in d['sections'] if s.get('type') == 'player')
                            for k,v in normalize(s, channel=channel).items():
                                if v is not None and v != '': r[k] = v
                        merge(rows, r)
                    else:
                        a = action(x, 'lien'); d = c.get(a['endpoint'])
                        title = d.get('titre') or normalize(x)['title']; n = 0
                        for s in walk(d):
                            if s.get('type_tuile') != 'episode' or 'items' not in s: continue
                            batch = s['items']
                            if len(batch) < s.get('total_items', len(batch)):
                                # The embedded rail contains only the first 50 items.
                                # Fetch a fresh first page before changing page size.
                                ep = s['endpoint']
                                batch = c.paginate(c.get(ep, page_number=1, page_size=100), ep, 100)
                            for e in batch: merge(rows, normalize(e, title, channel)); n += 1
                        if not n: c.error('Aucun episode: ' + title)
                    count += 1
                except Exception as e: c.error(f"Programme {x['id']}: {e}")
                print(f'  {i}/{len(programs)} : {len(rows)} videos : {normalize(x)["title"]}', flush=True)
            if args.limit or len(c.errors) != errors_before or (len(c.warnings) != before and not args.allow_partial):
                print('Catalogue partiel: ancien cache conserve; resultat non publie.', file=sys.stderr)
                failed = failed or len(c.warnings) != before or len(c.errors) != errors_before
            else:
                if len(c.warnings) != before:
                    print("Catalogue partiel accepte explicitement.", file=sys.stderr)
                    failed = True
                with db:
                    db.execute('DELETE FROM videos WHERE channel=?', (channel,))
                    db.executemany('INSERT INTO videos VALUES (?,?,?)', [(channel, k, json.dumps(v, ensure_ascii=False)) for k,v in rows.items()])
            print(f'{channel}: {count} programmes traites, {len(rows)} videos', flush=True)
        except Exception as e:
            c.error(f'{channel}: {e}'); failed = True
    print(f'Requetes: {c.requests}; avertissements: {len(c.warnings)}; erreurs: {len(c.errors)}; duree: {time.monotonic()-start:.1f}s')
    return int(failed)

def info(db, args):
    row = db.execute('SELECT data FROM videos WHERE channel=? AND id=?',
                     (args.channel, args.id)).fetchone()
    if row is None:
        print('ERREUR: Video introuvable dans le cache', file=sys.stderr)
        return 1
    r = json.loads(row[0])
    if args.refresh:
        try:
            d = Client(0.5).get(r['endpoint'])
            players = [x for x in d['sections'] if x.get('type') == 'player'
                       and str(x.get('id')) == args.id]
            if len(players) != 1:
                raise ValueError('Section player correspondante introuvable ou ambigue')
            x = players[0]
            fresh = normalize(x, channel=args.channel)
            for k in ('duration', 'season_episode', 'description', 'authent',
                      'date_diffusion', 'date_expiration'):
                if fresh.get(k) is not None and fresh[k] != '':
                    r[k] = fresh[k]
            for k in ('metadata', 'etiquette', 'info_publication', 'info_diffusion'):
                if k in x:
                    r[k] = x[k]
            # Preserve catalogue title, subtitle, URL and navigation endpoint.
            # Refresh is read-only: no change to the SQLite catalogue.
        except Exception as e:
            print(f'ERREUR: {e}', file=sys.stderr)
            return 1
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0

def media(db, args):
    try:
        row = db.execute('SELECT data FROM videos WHERE channel=? AND id=?',
                         (args.channel, args.id)).fetchone()
        if row is None:
            raise ValueError('Video introuvable dans le cache')
        r = json.loads(row[0])
        d = Client(0.5).get(r['endpoint'])
        players = [x for x in d['sections'] if x.get('type') == 'player'
                   and str(x.get('id')) == args.id]
        if len(players) != 1:
            raise ValueError('Section player introuvable ou ambigue')
        x = players[0]
        if x.get('authent') is not False:
            raise ValueError('Contenu non confirme public: authentification requise ou inconnue')
        v = x.get('video') or {}
        if v.get('is_live') is not False:
            raise ValueError('Flux direct ou type inconnu non pris en charge')
        url = (v.get('stream') or {}).get('dash')
        if not isinstance(url, str) or urlsplit(url).scheme != 'https':
            raise ValueError('Manifest DASH HTTPS absent')
        exe = shutil.which(args.ytdlp)
        if not exe:
            raise ValueError('yt-dlp introuvable: ' + args.ytdlp)
        cmd = [exe, '--ignore-config', '--no-playlist']
        if args.cmd == 'formats':
            cmd += ['-F']
        else:
            cmd += ['--no-overwrites', '--abort-on-unavailable-fragments',
                    '-f', 'bestvideo+bestaudio', '--merge-output-format', 'mp4',
                    '-o', args.output or ('RMC-' + args.id + '.%(ext)s'),
                    '--print', 'after_move:filepath', '--no-simulate', '--progress']
        return subprocess.run(cmd + ['--', url], check=False).returncode
    except Exception as e:
        print(f'ERREUR: {e}', file=sys.stderr)
        return 1

def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--db', default='rmcplus.sqlite'); p.add_argument('--version', action='version', version='0.6')
    sub = p.add_subparsers(dest='cmd', required=True)
    u = sub.add_parser('update'); u.add_argument('channel', nargs='?', choices=CHANNELS); u.add_argument('--delay', type=float, default=0.5); u.add_argument('--limit', type=int, default=0); u.add_argument('--enrich', action='store_true'); u.add_argument('--allow-partial', action='store_true', help='Accepter uniquement les doublons persistants; retour 1 si partiel')
    l = sub.add_parser('list'); l.add_argument('channel', choices=CHANNELS); l.add_argument('query', nargs='?', default='')
    i = sub.add_parser('info'); i.add_argument('channel', choices=CHANNELS); i.add_argument('id'); i.add_argument('--refresh', action='store_true', help='Consulter les metadonnees distantes sans modifier le cache')
    for name in ('formats', 'get'):
        m = sub.add_parser(name)
        m.add_argument('channel', choices=CHANNELS)
        m.add_argument('id')
        m.add_argument('--ytdlp', default='yt-dlp')
        if name == 'get': m.add_argument('-o', '--output')
    a = p.parse_args()
    with sqlite3.connect(a.db) as db:
        db.execute('CREATE TABLE IF NOT EXISTS videos(channel TEXT, id TEXT, data TEXT, PRIMARY KEY(channel,id))')
        if a.cmd == 'update':
            if a.delay < 0 or a.limit < 0: p.error('Valeur negative interdite')
            return update(db, a)
        if a.cmd == 'info': return info(db, a)
        if a.cmd in ('formats', 'get'): return media(db, a)
        for (data,) in db.execute('SELECT data FROM videos WHERE channel=? ORDER BY id', (a.channel,)):
            r = json.loads(data)
            if a.query.casefold() in (r.get('title','')+' '+r.get('subtitle','')).casefold():
                print('\t'.join(str(r.get(k) or '') for k in ('id','title','subtitle','season_episode','duration','date_diffusion','date_expiration')))
    return 0

if __name__ == '__main__': sys.exit(main())
