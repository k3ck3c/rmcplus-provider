#!/usr/bin/env python3
"""Experimental public RMC+ metadata catalogue, version 0.1."""
import argparse
import json
import sqlite3
import sys
import time
from urllib.parse import urlsplit, parse_qsl, urlencode
from urllib.request import urlopen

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
    def warn(self, msg):
        self.warnings.append(msg)
        print('ATTENTION:', msg, file=sys.stderr)
    def get(self, endpoint, **params):
        u = urlsplit(endpoint)
        if u.scheme or u.netloc or u.path not in ('/page',) and not u.path.startswith('/composant/contenu/'):
            raise ValueError('Endpoint inattendu: ' + endpoint)
        q = dict(parse_qsl(u.query)); q.update(model='web', **params)
        if self.requests: time.sleep(self.delay)
        self.requests += 1
        with urlopen(BASE + u.path + '?' + urlencode(q), timeout=30) as r:
            return json.load(r)
    def paginate(self, first, endpoint):
        items = list(first['items']); total = int(first['total_items']); page = 1
        seen = {str(x['id']) for x in items}
        if len(items) != min(50, total) and len(items) < total:
            self.warn('Taille initiale inattendue: ' + endpoint)
        while len(items) < total:
            page += 1
            d = self.get(endpoint, page_number=page, page_size=50)
            batch = d['items']; new = {str(x['id']) for x in batch}
            if int(d['total_items']) != total: self.warn('Total variable: ' + endpoint)
            if not batch or not new - seen:
                self.warn('Pagination sans progression: ' + endpoint); break
            items.extend(batch); seen.update(new)
        if len(seen) != total or len(items) != total:
            self.warn(f'Pagination: {len(items)} occurrences, {len(seen)} uniques, {total} attendus: {endpoint}')
        return items

def merge(rows, r):
    key = r['id']; old = rows.setdefault(key, {})
    for k, v in r.items():
        if v is not None and v != '' and (k not in old or old[k] is None or old[k] == ''): old[k] = v

def update(db, args):
    c = Client(args.delay); start = time.monotonic(); failed = False
    for channel in ([args.channel] if args.channel else CHANNELS):
        rows = {}; programs = {}; count = 0; before = len(c.warnings)
        try:
            ep = '/composant/contenu/' + CHANNELS[channel] + '?source=cms&type=mosaique&page_id=accueil'
            for x in c.paginate(c.get(ep, page_number=1, page_size=50), ep): programs[str(x['id'])] = x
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
                                batch = c.paginate(s, s['endpoint'])
                            for e in batch: merge(rows, normalize(e, title, channel)); n += 1
                        if not n: c.warn('Aucun episode: ' + title)
                    count += 1
                except Exception as e: c.warn(f"Programme {x['id']}: {e}")
                print(f'  {i}/{len(programs)} : {len(rows)} videos', flush=True)
            if args.limit or len(c.warnings) != before:
                print('Catalogue partiel: ancien cache conserve; resultat non publie.', file=sys.stderr)
                failed = failed or len(c.warnings) != before
            else:
                with db:
                    db.execute('DELETE FROM videos WHERE channel=?', (channel,))
                    db.executemany('INSERT INTO videos VALUES (?,?,?)', [(channel, k, json.dumps(v, ensure_ascii=False)) for k,v in rows.items()])
            print(f'{channel}: {count} programmes traites, {len(rows)} videos', flush=True)
        except Exception as e:
            c.warn(f'{channel}: {e}'); failed = True
    print(f'Requetes: {c.requests}; avertissements: {len(c.warnings)}; duree: {time.monotonic()-start:.1f}s')
    return int(failed)

def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--db', default='rmcplus.sqlite'); p.add_argument('--version', action='version', version='0.1')
    sub = p.add_subparsers(dest='cmd', required=True)
    u = sub.add_parser('update'); u.add_argument('channel', nargs='?', choices=CHANNELS); u.add_argument('--delay', type=float, default=0.5); u.add_argument('--limit', type=int, default=0); u.add_argument('--enrich', action='store_true')
    l = sub.add_parser('list'); l.add_argument('channel', choices=CHANNELS); l.add_argument('query', nargs='?', default='')
    a = p.parse_args()
    with sqlite3.connect(a.db) as db:
        db.execute('CREATE TABLE IF NOT EXISTS videos(channel TEXT, id TEXT, data TEXT, PRIMARY KEY(channel,id))')
        if a.cmd == 'update':
            if a.delay < 0 or a.limit < 0: p.error('Valeur negative interdite')
            return update(db, a)
        for (data,) in db.execute('SELECT data FROM videos WHERE channel=? ORDER BY id', (a.channel,)):
            r = json.loads(data)
            if a.query.casefold() in (r.get('title','')+' '+r.get('subtitle','')).casefold():
                print('\t'.join(str(r.get(k) or '') for k in ('id','title','subtitle','season_episode','duration','date_diffusion','date_expiration')))
    return 0

if __name__ == '__main__': sys.exit(main())
