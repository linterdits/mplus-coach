"""Собирает data/archon.json: популярные у сильных игроков вещи, зачарования и камни по каждому спеку.

Источники:
- archon_raw.txt: выгрузка со страниц Archon (archon.gg, Mythic+, ключи 7+, последние 14 дней) по 40 спекам.
  Формат строки: спек_класс=G:Слот:ид36,процент;...|E:Слот:ид36,процент;...  (ид в base36, процент целый).
- WoWAnalyzer (src/common/ITEMS/midnight/enchants.ts и gems.ts): какой номер зачарования в журнале боя
  соответствует свитку зачарования, качество (ранг 1 или 2) и названия камней.

Запуск: python tools/build_archon.py путь/к/WoWAnalyzer путь/к/archon_raw.txt .
"""
import json
import os
import re
import sys

SLOTS = {'Head': 0, 'Shoulders': 2, 'Chest': 4, 'Belt': 5, 'Legs': 6, 'Feet': 7, 'Wrist': 8, 'Rings': 10,
         'Trinket': 12, 'Main-Hand': 15, 'Off-Hand': 16}
# Руны рыцаря смерти Archon отдаёт номером заклинания, а журнал боя пишет номер зачарования.
DK_RUNES = {53344: (3368, 'Rune of the Fallen Crusader'), 53343: (3370, 'Rune of Razorice'),
            62158: (3847, 'Rune of the Stoneskin Gargoyle'), 326805: (6241, 'Rune of Sanguination'),
            326855: (6242, 'Rune of Spellwarding'), 326911: (6243, 'Rune of Hysteria'),
            326977: (6244, 'Rune of Unending Thirst'), 327082: (6245, 'Rune of the Apocalypse')}
SPEC_IDS = {
    'blood_death-knight': 250, 'frost_death-knight': 251, 'unholy_death-knight': 252,
    'havoc_demon-hunter': 577, 'vengeance_demon-hunter': 581, 'devourer_demon-hunter': 1480,
    'balance_druid': 102, 'feral_druid': 103, 'guardian_druid': 104, 'restoration_druid': 105,
    'devastation_evoker': 1467, 'preservation_evoker': 1468, 'augmentation_evoker': 1473,
    'beast-mastery_hunter': 253, 'marksmanship_hunter': 254, 'survival_hunter': 255,
    'arcane_mage': 62, 'fire_mage': 63, 'frost_mage': 64,
    'brewmaster_monk': 268, 'windwalker_monk': 269, 'mistweaver_monk': 270,
    'holy_paladin': 65, 'protection_paladin': 66, 'retribution_paladin': 70,
    'discipline_priest': 256, 'holy_priest': 257, 'shadow_priest': 258,
    'assassination_rogue': 259, 'outlaw_rogue': 260, 'subtlety_rogue': 261,
    'elemental_shaman': 262, 'enhancement_shaman': 263, 'restoration_shaman': 264,
    'affliction_warlock': 265, 'demonology_warlock': 266, 'destruction_warlock': 267,
    'arms_warrior': 71, 'fury_warrior': 72, 'protection_warrior': 73,
}


def parse_ts(path):
    s = open(path, encoding='utf-8').read()
    out = {}
    for m in re.finditer(r"(\w+): \{\s*id: (\d+),\s*name: (['\"])(.*?)\3,(.*?)\n  \}", s, re.S):
        key, id_, _q, name, rest = m.groups()
        eff = re.search(r'effectId: (\d+)', rest)
        q = re.search(r'craftQuality: (\d+)', rest)
        fam = re.sub(r'_R\d$', '', key)
        out[int(id_)] = {'name': re.sub(r'^Enchant \w+ - ', '', name), 'eff': int(eff.group(1)) if eff else None,
                         'q': int(q.group(1)) if q else 0, 'fam': fam}
    return out


def main(wa, raw, out_dir):
    items = os.path.join(wa, 'src', 'common', 'ITEMS', 'midnight')
    ench = parse_ts(os.path.join(items, 'enchants.ts'))
    gems = parse_ts(os.path.join(items, 'gems.ts'))
    enchants = {}   # номер зачарования в журнале -> [название, качество, семейство]
    for it in ench.values():
        if it['eff']:
            enchants[it['eff']] = [it['name'], it['q'], it['fam']]
    for sid, (eff, name) in DK_RUNES.items():
        enchants[eff] = [name, 0, 'DK_' + str(eff)]
    gemtab = {gid: [g['name'], g['q'], g['fam']] for gid, g in gems.items()}
    specs = {}
    for ln in open(raw, encoding='utf-8'):
        ln = ln.strip()
        if not ln:
            continue
        slug, body = ln.split('=', 1)
        d = specs.setdefault(str(SPEC_IDS[slug]), {'gear': {}, 'ench': {}, 'gem_epic': [], 'gem': []})
        for part in body.split('|'):
            tag, slot, rows = part.split(':')
            pairs = [(int(a, 36), int(b)) for a, b in (r.split(',') for r in rows.split(';'))]
            if tag == 'G' and slot in SLOTS:
                d['gear'][str(SLOTS[slot])] = pairs
            elif tag == 'E' and slot == 'GemEpic':
                d['gem_epic'] = [[gemtab[i][2], p] for i, p in pairs if i in gemtab]
            elif tag == 'E' and slot == 'Gem':
                d['gem'] = [[gemtab[i][2], p] for i, p in pairs if i in gemtab]
            elif tag == 'E' and slot in SLOTS:
                fams = []
                for i, p in pairs:
                    if i in DK_RUNES:
                        fams.append(['DK_%d' % DK_RUNES[i][0], p, DK_RUNES[i][1]])
                    elif i in ench:
                        fams.append([ench[i]['fam'], p, ench[i]['name']])
                d['ench'][str(SLOTS[slot])] = fams
    data = {'source': 'Archon (archon.gg): Mythic+, keys +7 and higher, last 14 days; enchant and gem IDs from WoWAnalyzer',
            'collected': '2026-12-06', 'enchants': enchants, 'gems': gemtab, 'specs': specs}
    path = os.path.join(out_dir, 'data', 'archon.json')
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(',', ':'))
    print(path, os.path.getsize(path), 'bytes,', len(specs), 'specs')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], sys.argv[3])
