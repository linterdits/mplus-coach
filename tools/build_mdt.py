"""Собирает данные подземелий Season 2 из Mythic Dungeon Tools (GPL-2.0) в отдельную папку data/mdt.

Запуск: python build_mdt.py <папка MythicDungeonTools> <папка релиза>
Результат: data/mdt/season2.json (мобы, координаты, вклад в процент, прерываемые способности)
и data/mdt/maps/<подземелье>.jpg (склеенные плитки карты). Это отдельная работа под GPL-2.0,
программа только читает её файлы.
"""
import json
import os
import re
import sys

from PIL import Image

DUNGEONS = ['AltarOfFangs', 'DenOfNalorakk', 'MurderRow', 'TheBlindingVale', 'VoidscarArena',
            'RubyLifePools', 'TempleOfSethraliss', 'KingsRest']


def lua_table(src, start):
    """Простой разбор таблицы Lua в стиле MDT начиная с позиции открывающей скобки."""
    i = start
    assert src[i] == '{'
    i += 1
    out, arr = {}, []
    while True:
        while src[i] in ' \t\r\n,':
            i += 1
        if src[i:i + 2] == '--':
            i = src.index('\n', i)
            continue
        if src[i] == '}':
            return (out if out else arr), i + 1
        key = None
        m = re.match(r'\[\s*"([^"]*)"\s*\]\s*=\s*|\[\s*(-?\d+)\s*\]\s*=\s*|([A-Za-z_]\w*)\s*=\s*', src[i:])
        if m:
            key = m.group(1) if m.group(1) is not None else (int(m.group(2)) if m.group(2) is not None else m.group(3))
            i += m.end()
        if src[i] == '{':
            val, i = lua_table(src, i)
        else:
            m2 = re.match(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'|(-?\d+(?:\.\d+)?(?:e-?\d+)?)|(true|false|nil)|([^,}\n]+)', src[i:])
            i += m2.end()
            if m2.group(1) is not None or m2.group(2) is not None:
                val = m2.group(1) if m2.group(1) is not None else m2.group(2)
            elif m2.group(3):
                val = float(m2.group(3)) if any(c in m2.group(3) for c in '.e') else int(m2.group(3))
            elif m2.group(4):
                val = {'true': True, 'false': False, 'nil': None}[m2.group(4)]
            else:
                val = m2.group(5).strip()
        if key is None:
            arr.append(val)
        else:
            out[key] = val


def block(src, name):
    i = src.index(name)
    return lua_table(src, src.index('{', i))[0]


def main(mdt, out):
    data = {'source': 'Mythic Dungeon Tools by Nnoggie, https://github.com/Nnoggie/MythicDungeonTools, GPL-2.0',
            'map_units': [840, 555], 'dungeons': {}}
    os.makedirs(os.path.join(out, 'data', 'mdt', 'maps'), exist_ok=True)
    for d in DUNGEONS:
        src = open(os.path.join(mdt, 'Midnight', d + '.lua'), encoding='utf-8').read()
        info = block(src, 'MDT.mapInfo[dungeonIndex]')
        enemies = block(src, 'MDT.dungeonEnemies[dungeonIndex]')
        total = block(src, 'MDT.dungeonTotalCount[dungeonIndex]')
        pois = block(src, 'MDT.mapPOIs[dungeonIndex]')
        ent = None
        for p in (pois.get(1) or {}).values() if isinstance(pois, dict) else []:
            if isinstance(p, dict) and p.get('type') == 'dungeonEntrance':
                ent = [p['x'], p['y']]
        mobs = []
        for e in (enemies.values() if isinstance(enemies, dict) else enemies):
            spells = e.get('spells') or {}
            mobs.append({
                'id': e['id'], 'name': e['name'], 'count': e.get('count', 0), 'boss': bool(e.get('isBoss')),
                'kick': sorted(int(k) for k, v in (spells.items() if isinstance(spells, dict) else []) if isinstance(v, dict) and v.get('interruptible')),
                'clones': [[round(c['x'], 1), round(c['y'], 1), c.get('g')] for c in ((e.get('clones') or {}).values() if isinstance(e.get('clones'), dict) else e.get('clones') or [])
                           if c.get('sublevel', 1) == 1],
            })
        data['dungeons'][str(info['mapID'])] = {'key': d, 'name': info['englishName'], 'total': total.get('normal'),
                                                'entrance': ent, 'mobs': mobs, 'map': 'maps/%s.jpg' % d}
        tiles = os.path.join(mdt, 'Midnight', 'Textures', d)
        img = Image.new('RGB', (15 * 128, 10 * 128))
        for r in range(10):
            for c in range(15):
                t = Image.open(os.path.join(tiles, '1_%d.png' % (r * 15 + c + 1))).convert('RGB')
                img.paste(t, (c * 128, r * 128))
        img = img.resize((1200, 800), Image.LANCZOS)
        img.save(os.path.join(out, 'data', 'mdt', 'maps', d + '.jpg'), quality=82, optimize=True)
        print(d, info['mapID'], len(mobs), 'mobs', sum(len(m['clones']) for m in mobs), 'clones', 'kick', sum(len(m['kick']) for m in mobs))
    with open(os.path.join(out, 'data', 'mdt', 'season2.json'), 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(',', ':'))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
