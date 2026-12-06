#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M+ Coach v0.26 — живой разбор пуллов по файлу WoWCombatLog.

Запуск:  python mplus_coach.py            окно поверх игры, читает свежий лог
         python mplus_coach.py --no-window --port 8765   только локальная страница, без окна
         python mplus_coach.py --report      выученные синонимы ID и удары не из базы
         python mplus_coach.py --check F  разобрать файл F и напечатать итог в консоль
Нужен только Python 3.9+ (стандартная библиотека). Программа ничего не пишет в игру
и читает только файл лога из папки World of Warcraft/_retail_/Logs.

Правила проекта (безопасный режим, их не отключить настройкой):
- во время боя окно показывает только статус и таймер, разбор появляется после пулла;
- программа не читает память клиента, не меняет файлы игры и ничего не нажимает за игрока;
- никаких звуков и подсказок во время боя;
- проект бесплатный, код открыт, пожертвования не принимаются.
Лицензия: GNU AGPL-3.0 (часть данных о способностях взята из WoWAnalyzer, AGPL-3.0).
"""
import glob
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter, defaultdict, deque

GAP = 5.0          # секунд без урона: пулл закончился
CLEAR_GAP = 1.5    # секунд после смерти последнего моба в бою: пулл закончился раньше GAP
PACK_GAP = 6.0     # секунд между первыми ударами по мобам: внутри одного пулла начался новый пак (чейнпул)
# Внешние защиты хилов и их кулдауны без сокращающих талантов (WoWAnalyzer). Берём самый длинный кулдаун,
# чтобы не писать «защита была готова», когда она на самом деле откатывалась.
# Жажда крови и её аналоги (баф на игроке), боевые и лечебные зелья Midnight, камень здоровья (ID из WoWAnalyzer)
LUST = {'2825', '32182', '80353', '264667', '390386', '386540'}
POTS = {'1236616', '1236994', '1236998', '1238443', '1239479', '1236648'}
HPOTS = {'1295247', '1234768', '1262857'}
HSTONE = {'6262', '452930'}
POT_CD, HS_CD = 300.0, 60.0
# групповые защиты: если кто-то умер, а такая защита была готова у тиммейта, это видно в разборе смерти
GROUP_DEF = {'97462': 180, '51052': 180, '145629': 180, '196718': 300, '62618': 180, '98008': 180, '31821': 150, '374227': 120}
EXT_CD = {'33206': 180, '47788': 180, '102342': 90, '6940': 120, '357170': 60, '116849': 120}
REM_ID, REM_CD, REM_CHARGES = '115151', 9.0, 2   # Renewing Mist у Mistweaver: 9 с перезарядки, 2 заряда
GRACE = 3.0        # пауза между нажатиями, которая ещё не считается простоем
CFG = os.path.join(os.path.expanduser('~'), '.mplus_coach.json')

CLASSES = {  # ключ: (название, сокращение, цвет плашки, цвет текста)
    'dk': ('Рыцарь смерти', 'РС', '#C41E3A', '#FFFFFF'), 'dh': ('Охотник на демонов', 'ОД', '#A330C9', '#FFFFFF'),
    'dru': ('Друид', 'ДР', '#FF7C0A', '#14161A'), 'evo': ('Пробудитель', 'ПР', '#33937F', '#FFFFFF'),
    'hun': ('Охотник', 'ОХ', '#AAD372', '#14161A'), 'mag': ('Маг', 'МГ', '#3FC7EB', '#14161A'),
    'mnk': ('Монах', 'МН', '#00FF98', '#14161A'), 'pal': ('Паладин', 'ПЛ', '#F48CBA', '#14161A'),
    'pri': ('Жрец', 'ЖР', '#FFFFFF', '#14161A'), 'rog': ('Разбойник', 'РЗ', '#FFF468', '#14161A'),
    'sha': ('Шаман', 'ШМ', '#0070DD', '#FFFFFF'), 'wlk': ('Чернокнижник', 'ЧК', '#8788EE', '#14161A'),
    'war': ('Воин', 'ВН', '#C69B6D', '#14161A'), '?': ('Игрок', '??', '#3A3F4B', '#FFFFFF'),
}
T, H, D = 'tank', 'healer', 'dps'
SPECS = {  # specID: (класс, спек, роль)
    250: ('dk', 'Кровь', T), 251: ('dk', 'Лёд', D), 252: ('dk', 'Нечестивость', D),
    577: ('dh', 'Истребление', D), 581: ('dh', 'Месть', T), 1480: ('dh', 'Пожиратель', D),
    102: ('dru', 'Баланс', D), 103: ('dru', 'Сила зверя', D), 104: ('dru', 'Страж', T), 105: ('dru', 'Исцеление', H),
    1467: ('evo', 'Опустошитель', D), 1468: ('evo', 'Хранитель', H), 1473: ('evo', 'Насыщатель', D),
    253: ('hun', 'Повелитель зверей', D), 254: ('hun', 'Стрельба', D), 255: ('hun', 'Выживание', D),
    62: ('mag', 'Тайная магия', D), 63: ('mag', 'Огонь', D), 64: ('mag', 'Лёд', D),
    268: ('mnk', 'Хмелевар', T), 269: ('mnk', 'Танцующий с ветром', D), 270: ('mnk', 'Ткач туманов', H),
    65: ('pal', 'Свет', H), 66: ('pal', 'Защита', T), 70: ('pal', 'Воздаяние', D),
    256: ('pri', 'Послушание', H), 257: ('pri', 'Свет', H), 258: ('pri', 'Тьма', D),
    259: ('rog', 'Ликвидация', D), 260: ('rog', 'Головорез', D), 261: ('rog', 'Скрытность', D),
    262: ('sha', 'Стихии', D), 263: ('sha', 'Совершенствование', D), 264: ('sha', 'Исцеление', H),
    265: ('wlk', 'Колдовство', D), 266: ('wlk', 'Демонология', D), 267: ('wlk', 'Разрушение', D),
    71: ('war', 'Оружие', D), 72: ('war', 'Неистовство', D), 73: ('war', 'Защита', T),
}
# Прерывания: spellID -> базовый кулдаун в секундах (сверено с таблицами WoWAnalyzer, кроме мага и чернокнижника)
KICKS = {'183752': 15, '6552': 15, '1766': 15, '47528': 15, '2139': 24, '57994': 12, '96231': 15,
         '106839': 15, '116705': 15, '147362': 24, '187707': 15, '351338': 20, '15487': 30,
         '78675': 60, '19647': 24, '119914': 30}
# Активная защита танков: spellID баффа (сверено с данными WoWAnalyzer)
MIT = {'203819': 'Демонические шипы', '132404': 'Блок щитом', '132403': 'Щит праведника',
       '192081': 'Железный мех', '215479': 'Шаркающий шаг', '195181': 'Костяной щит'}
# Расовые способности: spellID -> (название, тип, кулдаун). Тип: C усиление, D защита, U утилити.
# ID и кулдауны из открытых данных WoWAnalyzer; «Огненная кровь» и «Набор хитростей» взяты по памяти.
RACIALS = {
    '26297': ('Berserking', 'C', 180), '20572': ('Blood Fury', 'C', 120), '33697': ('Blood Fury', 'C', 120),
    '33702': ('Blood Fury', 'C', 120), '274738': ('Ancestral Call', 'C', 120), '255647': ("Light's Judgment", 'C', 150),
    '260364': ('Arcane Pulse', 'C', 180), '436344': ('Azerite Surge', 'C', 120), '1237885': ('Thorn Bloom', 'C', 180),
    '265221': ('Fireblood', 'C', 120), '312411': ('Bag of Tricks', 'C', 90),
    '20594': ('Stoneform', 'D', 120), '291944': ('Regeneratin', 'D', 150), '59545': ('Gift of the Naaru', 'D', 120),
    '59543': ('Gift of the Naaru', 'D', 120), '59548': ('Gift of the Naaru', 'D', 120), '121093': ('Gift of the Naaru', 'D', 120),
    '59542': ('Gift of the Naaru', 'D', 120), '59544': ('Gift of the Naaru', 'D', 120), '59547': ('Gift of the Naaru', 'D', 120),
    '28880': ('Gift of the Naaru', 'D', 120),
    '59752': ('Will to Survive', 'U', 180), '58984': ('Shadowmeld', 'U', 120), '20549': ('War Stomp', 'U', 90),
    '107079': ('Quaking Palm', 'U', 120), '287712': ('Haymaker', 'U', 150), '255654': ('Bull Rush', 'U', 120),
    '7744': ('Will of the Forsaken', 'U', 180), '68992': ('Darkflight', 'U', 120), '69179': ('Arcane Torrent', 'U', 120),
    '25046': ('Arcane Torrent', 'U', 120), '50613': ('Arcane Torrent', 'U', 120), '129597': ('Arcane Torrent', 'U', 120),
    '80483': ('Arcane Torrent', 'U', 120), '202719': ('Arcane Torrent', 'U', 120), '155145': ('Arcane Torrent', 'U', 120),
    '28730': ('Arcane Torrent', 'U', 120), '232633': ('Arcane Torrent', 'U', 120),
}
# Кулдауны и защитные способности по спекам: specID -> {spellID: [название, тип, кулдаун]}.
# Собрано из открытых таблиц WoWAnalyzer (github.com/WoWAnalyzer/WoWAnalyzer, лицензия AGPL-3.0), базовые кулдауны без талантов.
ABIL = {62:{"365350":["Arcane Surge","C",90],"12051":["Evocation","C",45],"205025":["Presence of Mind","C",45],"11426":["Ice Barrier","D",30],"235313":["Blazing Barrier","D",30],"235450":["Prismatic Barrier","D",30],"45438":["Ice Block","D",240]},63:{"153561":["Meteor","C",30],"190319":["Combustion","C",60],"11426":["Ice Barrier","D",30],"235313":["Blazing Barrier","D",30],"235450":["Prismatic Barrier","D",30],"45438":["Ice Block","D",240]},64:{"11426":["Ice Barrier","D",30],"235313":["Blazing Barrier","D",30],"235450":["Prismatic Barrier","D",30],"45438":["Ice Block","D",240]},65:{"498":["Divine Protection","D",60],"31884":["Avenging Wrath","C",120],"6940":["Blessing of Sacrifice","C",60],"375576":["Divine Toll","C",45],"31821":["Aura Mastery","C",150],"216331":["Avenging Crusader","C",60],"1289728":["Holy Armaments","C",60],"432472":["Sacred Weapon","C",60],"1241275":["Tyr's Deliverance","C",90]},66:{"432459":["Holy Armaments","C",60],"432472":["Sacred Weapon","C",60],"31850":["Ardent Defender","D",120],"86659":["Guardian of Ancient Kings","D",300],"212641":["Guardian of Ancient Kings","D",300],"31884":["Avenging Wrath","C",120],"389539":["Sentinel","C",120],"471195":["Lay on Hands","D",600],"204018":["Blessing of Spellwarding","D",180],"642":["Divine Shield","D",300],"633":["Lay on Hands","D",600],"375576":["Divine Toll","C",60]},70:{"255937":["Wake of Ashes","C",30],"31884":["Avenging Wrath","C",60],"343527":["Execution Sentence","C",60],"375576":["Divine Toll","C",30],"642":["Divine Shield","D",210],"403876":["Divine Protection","D",63]},71:{"107574":["Avatar","C",90],"97462":["Rallying Cry","D",180]},72:{"1719":["Recklessness","C",90],"446035":["Bladestorm","C",90],"107574":["Avatar","C",90],"376079":["Champion's Spear","C",90],"385059":["Odyn's Fury","C",45],"184364":["Enraged Regeneration","D",120],"97462":["Rallying Cry","D",180]},73:{"376079":["Champion's Spear","C",90],"1160":["Demoralizing Shout","D",45],"871":["Shield Wall","D",180],"107574":["Avatar","C",90],"228920":["Ravager","C",90],"385954":["Shield Charge","C",45],"436358":["Demolish","C",45]},102:{"205636":["Force of Nature","C",60],"202770":["Fury of Elune","C",60],"22842":["Frenzied Regeneration","D",36],"22812":["Barkskin","D",45],"108291":["Heart of the Wild","C",300],"108292":["Heart of the Wild","C",300],"108293":["Heart of the Wild","C",300],"108294":["Heart of the Wild","C",300],"29166":["Innervate","C",180]},103:{"102543":["Incarnation: Avatar of Ashamane","C",180],"106951":["Berserk","C",180],"391528":["Convoke the Spirits","C",60],"5217":["Tiger's Fury","C",30],"274837":["Feral Frenzy","C",30],"1243807":["Frantic Frenzy","C",45],"61336":["Survival Instincts","D",180],"22842":["Frenzied Regeneration","D",36],"22812":["Barkskin","D",45],"108291":["Heart of the Wild","C",300],"108292":["Heart of the Wild","C",300],"108293":["Heart of the Wild","C",300],"108294":["Heart of the Wild","C",300],"29166":["Innervate","C",180]},104:{"61336":["Survival Instincts","D",180],"50334":["Berserk","C",180],"102558":["Incarnation: Guardian of Ursoc","C",180],"155835":["Bristling Fur","C",40],"204066":["Lunar Beam","C",60],"1252871":["Red Moon","C",30],"22812":["Barkskin","D",45],"108291":["Heart of the Wild","C",300],"108292":["Heart of the Wild","C",300],"108293":["Heart of the Wild","C",300],"108294":["Heart of the Wild","C",300],"29166":["Innervate","C",180]},105:{"132158":["Nature's Swiftness","C",60],"102342":["Ironbark","C",90],"33891":["Incarnation: Tree of Life","C",180],"29166":["Innervate","C",180],"22842":["Frenzied Regeneration","D",36],"22812":["Barkskin","D",45],"108291":["Heart of the Wild","C",300],"108292":["Heart of the Wild","C",300],"108293":["Heart of the Wild","C",300],"108294":["Heart of the Wild","C",300]},250:{"48792":["Icebound Fortitude","D",120],"55233":["Vampiric Blood","D",90],"48707":["Anti-Magic Shell","D",40],"51052":["Anti-Magic Zone","D",180],"145629":["Anti-Magic Zone","D",180],"48743":["Death Pact","D",120],"49039":["Lichborne","D",120],"1263824":["Consumption","D",30]},251:{"51271":["Pillar of Frost","C",60],"47568":["Empower Rune Weapon","C",120],"1249658":["Breath of Sindragosa","C",120],"279302":["Frostwyrm's Fury","C",180],"439843":["Reaper's Mark","C",30],"48707":["Anti-Magic Shell","D",60],"48792":["Icebound Fortitude","D",120],"51052":["Anti-Magic Zone","D",180],"145629":["Anti-Magic Zone","D",180],"49039":["Lichborne","D",90]},252:{"1247378":["Putrefy","C",30],"1233448":["Dark Transformation","C",45],"42650":["Army of the Dead","C",90],"48792":["Icebound Fortitude","D",120],"48707":["Anti-Magic Shell","D",40],"51052":["Anti-Magic Zone","D",180],"145629":["Anti-Magic Zone","D",180],"49039":["Lichborne","D",120],"48743":["Death Pact","D",120]},253:{"19574":["Bestial Wrath","C",90],"186265":["Aspect of the Turtle","D",180],"109304":["Exhilaration","D",60],"264735":["Survival of the Fittest","D",120]},254:{"288613":["Trueshot","C",90],"109304":["Exhilaration","D",60],"186265":["Aspect of the Turtle","D",180],"264735":["Survival of the Fittest","D",120]},255:{"1253859":["Takedown","C",90],"109304":["Exhilaration","D",60],"264735":["Survival of the Fittest","D",120],"186265":["Aspect of the Turtle","D",180]},256:{"472433":["Evangelism","C",90],"421453":["Ultimate Penitence","C",240],"33206":["Pain Suppression","D",180],"19236":["Desperate Prayer","D",90],"62618":["Power Word: Barrier","C",180],"586":["Fade","D",30],"10060":["Power Infusion","C",120]},257:{"19236":["Desperate Prayer","D",90],"200183":["Apotheosis","C",120],"64843":["Divine Hymn","C",120],"64844":["Divine Hymn","C",120]},258:{"228260":["Voidform","C",120],"451235":["Voidwraith","C",180],"10060":["Power Infusion","C",120],"47585":["Dispersion","D",120],"19236":["Desperate Prayer","D",90],"586":["Fade","D",30]},259:{"385627":["Kingsbane","C",60]},260:{"13750":["Adrenaline Rush","C",180],"469779":["Thistle Tea","C",60],"1298826":["Thistle Tea","C",60],"271877":["Blade Rush","C",54],"51690":["Killing Spree","C",180],"1277933":["Preparation","C",240],"31224":["Cloak of Shadows","D",120],"185311":["Crimson Vial","D",30],"5277":["Evasion","D",120]},261:{"121471":["Shadow Blades","C",90],"426591":["Goremaw's Bite","C",45],"1856":["Vanish","C",120],"1264764":["Shuriken Tornado","C",60],"31224":["Cloak of Shadows","D",120],"185311":["Crimson Vial","D",30],"5277":["Evasion","D",120]},262:{"114050":["Ascendance","C",180],"191634":["Stormkeeper","C",60],"443454":["Ancestral Swiftness","C",30],"108271":["Astral Shift","D",120],"198103":["Earth Elemental","D",180]},263:{"197214":["Sundering","C",30],"384352":["Doom Winds","C",60],"114051":["Ascendance","C",180],"108271":["Astral Shift","D",120],"198103":["Earth Elemental","D",180]},264:{"114052":["Ascendance","C",180],"108280":["Healing Tide Totem","C",180],"98008":["Spirit Link Totem","C",180],"30884":["Nature's Guardian","D",45],"108271":["Astral Shift","D",120],"198103":["Earth Elemental","D",180]},265:{"1257052":["Dark Harvest","C",60],"205180":["Summon Darkglare","C",120],"442726":["Malevolence","C",60],"108416":["Dark Pact","D",45],"104773":["Unending Resolve","D",180]},266:{"265187":["Summon Demonic Tyrant","C",60],"264130":["Power Siphon","C",30],"1276452":["Grimoire: Imp Lord","C",120],"1276467":["Grimoire: Fel Ravager","C",120],"1276672":["Summon Doomguard","C",120],"108416":["Dark Pact","D",45],"104773":["Unending Resolve","D",180]},267:{"1122":["Summon Infernal","C",90],"442726":["Malevolence","C",60],"108416":["Dark Pact","D",45],"104773":["Unending Resolve","D",180]},269:{"122470":["Touch of Karma","D",90],"1249625":["Zenith","C",90],"123904":["Invoke Xuen, the White Tiger","C",90],"392983":["Strike of the Windlord","C",35],"1248989":["Celestial Conduit","C",90],"115203":["Fortifying Brew","D",120],"120954":["Fortifying Brew","D",120],"1243287":["Diffuse Magic","D",90]},270:{"116680":["Thunder Focus Tea","C",30],"322118":["Invoke Yu'lon, the Jade Serpent","C",60],"325197":["Invoke Chi-Ji, the Red Crane","C",60],"443028":["Celestial Conduit","C",90],"115310":["Revival","C",150],"388615":["Restoral","C",150],"116849":["Life Cocoon","C",75],"115203":["Fortifying Brew","D",90],"120954":["Fortifying Brew","D",90]},577:{"258860":["Essence Break","C",40],"198013":["Eye Beam","C",40],"452497":["Abyssal Gaze","C",40],"370965":["The Hunt","C",90],"198589":["Blur","D",60],"196718":["Darkness","D",300]},581:{"204021":["Fiery Brand","D",60],"196718":["Darkness","D",300]},1467:{"375087":["Dragonrage","C",120],"370553":["Tip the Scales","C",90],"363916":["Obsidian Scales","D",90]},1468:{"357170":["Time Dilation","D",60],"363534":["Rewind","C",180],"359816":["Dream Flight","C",120],"370537":["Stasis","C",90],"370564":["Stasis","C",90],"370553":["Tip the Scales","C",90],"363916":["Obsidian Scales","D",90]},1473:{"442204":["Breath of Eons","C",120],"403631":["Breath of Eons","C",120],"404977":["Time Skip","C",180],"408233":["Bestow Weyrnstone","C",60],"370553":["Tip the Scales","C",90],"363916":["Obsidian Scales","D",90]},1480:{"1245412":["Voidblade","C",30],"1245483":["Pierce the Veil","C",30],"1246167":["The Hunt","C",90],"1259431":["Predator's Wake","C",90],"198589":["Blur","D",60],"196718":["Darkness","D",300]}}
ABIL[581]['187827'] = ['Metamorphosis', 'D', 120]
ABIL[64].setdefault('12472', ['Icy Veins', 'C', 120])
ABIL[577].setdefault('191427', ['Metamorphosis', 'C', 120])
# Все защитные, контролирующие и вспомогательные способности всех спеков (по данным WoWAnalyzer): что нажимала группа.
UTIL = {"1247378":["Putrefy","C"],"1233448":["Dark Transformation","C"],"42650":["Army of the Dead","C"],"48792":["Icebound Fortitude","D"],"48707":["Anti-Magic Shell","D"],"51052":["Anti-Magic Zone","D"],"145629":["Anti-Magic Zone","D"],"49039":["Lichborne","D"],"48743":["Death Pact","D"],"444347":["Death Charge","U"],"47528":["Mind Freeze","U"],"48265":["Death's Advance","U"],"212552":["Wraith Walk","U"],"221562":["Asphyxiate","U"],"45524":["Chains of Ice","U"],"111673":["Control Undead","U"],"61999":["Raise Ally","U"],"49576":["Death Grip","U"],"56222":["Dark Command","U"],"207167":["Blinding Sleet","U"],"51271":["Pillar of Frost","C"],"47568":["Empower Rune Weapon","C"],"1249658":["Breath of Sindragosa","C"],"279302":["Frostwyrm's Fury","C"],"3714":["Path of Frost","U"],"55233":["Vampiric Blood","D"],"1263824":["Consumption","D"],"1263569":["Abomination Limb","U"],"122470":["Touch of Karma","D"],"1249625":["Zenith","C"],"123904":["Invoke Xuen, the White Tiger","C"],"392983":["Strike of the Windlord","C"],"1248989":["Celestial Conduit","C"],"116844":["Ring of Peace","U"],"119381":["Leg Sweep","U"],"115078":["Paralysis","U"],"116095":["Disable","U"],"109132":["Roll","U"],"115008":["Chi Torpedo","U"],"101545":["Flying Serpent Kick","U"],"116841":["Tiger's Lust","U"],"101643":["Transcendence","U"],"119996":["Transcendence: Transfer","U"],"116670":["Vivify","U"],"218164":["Detox","U"],"116705":["Spear Hand Strike","U"],"115546":["Provoke","U"],"115203":["Fortifying Brew","D"],"120954":["Fortifying Brew","D"],"1243287":["Diffuse Magic","D"],"116680":["Thunder Focus Tea","C"],"322118":["Invoke Yu'lon, the Jade Serpent","C"],"325197":["Invoke Chi-Ji, the Red Crane","C"],"443028":["Celestial Conduit","C"],"115310":["Revival","C"],"388615":["Restoral","C"],"116849":["Life Cocoon","C"],"115450":["Detox","U"],"199483":["Camouflage","U"],"1253859":["Takedown","C"],"109304":["Exhilaration","D"],"264735":["Survival of the Fittest","D"],"186265":["Aspect of the Turtle","D"],"186289":["Aspect of the Eagle","U"],"186257":["Aspect of the Cheetah","U"],"190925":["Harpoon","U"],"187707":["Muzzle","U"],"781":["Disengage","U"],"187650":["Freezing Trap","U"],"195645":["Wing Clip","U"],"34477":["Misdirection","U"],"257284":["Hunter's Mark","U"],"264667":["Primal Rage","U"],"272678":["Primal Rage","U"],"272682":["Master's Call","U"],"883":["Call Pet 1","U"],"83242":["Call Pet 2","U"],"83243":["Call Pet 3","U"],"83244":["Call Pet 4","U"],"83245":["Call Pet 5","U"],"2641":["Dismiss Pet","U"],"19577":["Intimidation","U"],"136":["Mend Pet","U"],"19574":["Bestial Wrath","C"],"5116":["Concussive Shot","U"],"147362":["Counter Shot","U"],"187698":["Tar Trap","U"],"5384":["Feign Death","U"],"1543":["Flare","U"],"288613":["Trueshot","C"],"19801":["Tranquilizing Shot","U"],"466904":["Harrier's Cry","U"],"474421":["Intimidation","U"],"853":["Hammer of Justice","U"],"642":["Divine Shield","D"],"498":["Divine Protection","D"],"4987":["Cleanse","U"],"633":["Lay on Hands","U"],"471195":["Lay on Hands","U"],"1044":["Blessing of Freedom","U"],"317920":["Concentration Aura","U"],"465":["Devotion Aura","U"],"32223":["Crusader Aura","U"],"10326":["Turn Evil","U"],"190784":["Divine Steed","U"],"96231":["Rebuke","U"],"115750":["Blinding Light","U"],"31884":["Avenging Wrath","C"],"1022":["Blessing of Protection","U"],"6940":["Blessing of Sacrifice","C"],"375576":["Divine Toll","C"],"53563":["Beacon of Light","U"],"31821":["Aura Mastery","C"],"216331":["Avenging Crusader","C"],"156910":["Beacon of Faith","U"],"1289728":["Holy Armaments","C"],"432472":["Sacred Weapon","C"],"1241275":["Tyr's Deliverance","C"],"432459":["Holy Armaments","C"],"31850":["Ardent Defender","D"],"86659":["Guardian of Ancient Kings","D"],"212641":["Guardian of Ancient Kings","D"],"389539":["Sentinel","C"],"204018":["Blessing of Spellwarding","D"],"213644":["Cleanse Toxins","U"],"62124":["Hand of Reckoning","U"],"391054":["Intercession","U"],"255937":["Wake of Ashes","C"],"343527":["Execution Sentence","C"],"403876":["Divine Protection","D"],"5502":["Sense Undead","U"],"185313":["Shadow Dance","C"],"121471":["Shadow Blades","C"],"426591":["Goremaw's Bite","C"],"280719":["Secret Technique","C"],"1856":["Vanish","C"],"1264764":["Shuriken Tornado","C"],"31224":["Cloak of Shadows","D"],"185311":["Crimson Vial","D"],"5277":["Evasion","D"],"1966":["Feint","D"],"36554":["Shadowstep","U"],"2983":["Sprint","U"],"57934":["Tricks of the Trade","U"],"2094":["Blind","U"],"1833":["Cheap Shot","U"],"1725":["Distract","U"],"1766":["Kick","U"],"408":["Kidney Shot","U"],"114018":["Shroud of Concealment","U"],"6770":["Sap","U"],"1804":["Pick Lock","U"],"921":["Pick Pocket","U"],"343160":["Premeditation","U"],"13750":["Adrenaline Rush","C"],"469779":["Thistle Tea","C"],"1298826":["Thistle Tea","C"],"271877":["Blade Rush","C"],"51690":["Killing Spree","C"],"381989":["Keep It Rolling","C"],"1277933":["Preparation","C"],"195457":["Grappling Hook","U"],"1776":["Gouge","U"],"5938":["Shiv","U"],"385627":["Kingsbane","C"],"357170":["Time Dilation","D"],"363534":["Rewind","C"],"359816":["Dream Flight","C"],"370537":["Stasis","C"],"370564":["Stasis","C"],"370553":["Tip the Scales","C"],"374251":["Cauterizing Flame","U"],"374227":["Zephyr","U"],"358385":["Landslide","U"],"365585":["Expunge","U"],"351338":["Quell","U"],"1264378":["Unravel","U"],"372048":["Oppressing Roar","U"],"370665":["Rescue","U"],"374968":["Time Spiral","U"],"406732":["Spatial Paradox","U"],"358267":["Hover","U"],"390386":["Fury of the Aspects","U"],"368970":["Tail Swipe","U"],"357214":["Wing Buffet","U"],"363916":["Obsidian Scales","D"],"442204":["Breath of Eons","C"],"403631":["Breath of Eons","C"],"404977":["Time Skip","C"],"408233":["Bestow Weyrnstone","C"],"375087":["Dragonrage","C"],"153561":["Meteor","C"],"190319":["Combustion","C"],"11426":["Ice Barrier","D"],"235313":["Blazing Barrier","D"],"235450":["Prismatic Barrier","D"],"45438":["Ice Block","D"],"113724":["Ring of Frost","U"],"212653":["Shimmer","U"],"475":["Remove Curse","U"],"30449":["Spellsteal","U"],"342245":["Alter Time","U"],"414664":["Mass Invisibility","U"],"55342":["Mirror Image","U"],"110959":["Greater Invisibility","U"],"383121":["Mass Polymorph","U"],"365350":["Arcane Surge","C"],"12051":["Evocation","C"],"205025":["Presence of Mind","C"],"472433":["Evangelism","C"],"421453":["Ultimate Penitence","C"],"33206":["Pain Suppression","D"],"19236":["Desperate Prayer","D"],"62618":["Power Word: Barrier","C"],"527":["Purify","U"],"32375":["Mass Dispel","U"],"528":["Dispel Magic","U"],"121536":["Angelic Feather","U"],"586":["Fade","D"],"73325":["Leap of Faith","U"],"605":["Mind Control","U"],"205364":["Dominate Mind","U"],"9484":["Shackle Horror","U"],"8122":["Psychic Scream","U"],"1706":["Levitate","U"],"10060":["Power Infusion","C"],"200183":["Apotheosis","C"],"64843":["Divine Hymn","C"],"64844":["Divine Hymn","C"],"47788":["Guardian Spirit","U"],"27827":["Spirit of Redemption","U"],"21562":["Power Word: Fortitude","U"],"228260":["Voidform","C"],"451235":["Voidwraith","C"],"47585":["Dispersion","D"],"15487":["Silence","U"],"15286":["Vampiric Embrace","U"],"453":["Mind Soothe","U"],"2096":["Mind Vision","U"],"213634":["Purify Disease","U"],"232698":["Shadowform","U"],"2006":["Resurrection","U"],"132158":["Nature's Swiftness","C"],"102342":["Ironbark","C"],"33891":["Incarnation: Tree of Life","C"],"29166":["Innervate","C"],"22842":["Frenzied Regeneration","D"],"5211":["Mighty Bash","U"],"99":["Incapacitating Roar","U"],"33786":["Cyclone","U"],"2637":["Hibernate","U"],"61391":["Typhoon","U"],"102359":["Mass Entanglement","U"],"339":["Entangling Roots","U"],"102793":["Ursol's Vortex","U"],"2908":["Soothe","U"],"22812":["Barkskin","D"],"102401":["Wild Charge","U"],"102383":["Wild Charge","U"],"49376":["Wild Charge","U"],"16979":["Wild Charge","U"],"102417":["Wild Charge","U"],"106898":["Stampeding Roar","U"],"77764":["Stampeding Roar","U"],"77761":["Stampeding Roar","U"],"108291":["Heart of the Wild","C"],"108292":["Heart of the Wild","C"],"108293":["Heart of the Wild","C"],"108294":["Heart of the Wild","C"],"2782":["Remove Corruption","U"],"20484":["Rebirth","U"],"6795":["Growl","U"],"22570":["Maim","U"],"106839":["Skull Bash","U"],"93985":["Skull Bash","U"],"1850":["Dash","U"],"252216":["Tiger Dash","U"],"61336":["Survival Instincts","D"],"50334":["Berserk","C"],"102558":["Incarnation: Guardian of Ursoc","C"],"155835":["Bristling Fur","C"],"204066":["Lunar Beam","C"],"1252871":["Red Moon","C"],"205636":["Force of Nature","C"],"202770":["Fury of Elune","C"],"78675":["Solar Beam","U"],"102543":["Incarnation: Avatar of Ashamane","C"],"106951":["Berserk","C"],"391528":["Convoke the Spirits","C"],"5217":["Tiger's Fury","C"],"274837":["Feral Frenzy","C"],"1243807":["Frantic Frenzy","C"],"1244258":["Chomp","C"],"5215":["Prowl","U"],"102547":["Prowl","U"],"50769":["Revive","U"],"193753":["Dreamwalk","U"],"202168":["Impending Victory","D"],"107574":["Avatar","C"],"386208":["Defensive Stance","D"],"23920":["Spell Reflection","D"],"97462":["Rallying Cry","D"],"384110":["Wrecking Throw","U"],"64382":["Shattering Throw","U"],"100":["Charge","U"],"52174":["Heroic Leap","U"],"3411":["Intervene","U"],"107570":["Storm Bolt","U"],"6552":["Pummel","U"],"18499":["Berserker Rage","U"],"57755":["Heroic Throw","U"],"5246":["Intimidating Shout","U"],"12323":["Piercing Howl","U"],"1715":["Hamstring","U"],"6673":["Battle Shout","U"],"355":["Taunt","U"],"1719":["Recklessness","C"],"385059":["Odyn's Fury","C"],"184364":["Enraged Regeneration","D"],"1244088":["Interpose","U"],"46968":["Shockwave","U"],"384100":["Berserker Shout","U"],"34428":["Victory Rush","U"],"2565":["Shield Block","D"],"147833":["Intervene","U"],"316531":["Intervene","U"],"1160":["Demoralizing Shout","D"],"386071":["Disrupting Shout","U"],"871":["Shield Wall","D"],"385954":["Shield Charge","C"],"1257052":["Dark Harvest","C"],"205180":["Summon Darkglare","C"],"442726":["Malevolence","C"],"111400":["Burning Rush","U"],"234153":["Drain Life","U"],"6789":["Mortal Coil","U"],"20707":["Soulstone","U"],"111771":["Demonic Gateway","U"],"108503":["Grimoire of Sacrifice","U"],"710":["Banish","U"],"6201":["Create Healthstone","U"],"29893":["Create Soulwell","U"],"1098":["Enslave Demon","U"],"126":["Eye of Kilrogg","U"],"5782":["Fear","U"],"1714":["Curse of Tongues","U"],"702":["Curse of Weakness","U"],"440057":["Curse of the Satyr","U"],"334275":["Curse of Exhaustion","U"],"755":["Health Funnel","U"],"688":["Summon Imp","U"],"697":["Summon Voidwalker","U"],"712":["Summon Succubus","U"],"691":["Summon Felhunter","U"],"30283":["Shadowfury","U"],"5697":["Unending Breath","U"],"5484":["Howl of Terror","U"],"119905":["Singe Magic","U"],"108416":["Dark Pact","D"],"104773":["Unending Resolve","D"],"333889":["Fel Domination","U"],"48018":["Demonic Circle Summon","U"],"48020":["Demonic Circle Teleport","U"],"385899":["Soulburn","U"],"265187":["Summon Demonic Tyrant","C"],"264130":["Power Siphon","C"],"1276452":["Grimoire: Imp Lord","C"],"1276467":["Grimoire: Fel Ravager","C"],"1276672":["Summon Doomguard","C"],"30146":["Summon Felguard","U"],"1122":["Summon Infernal","C"],"187827":["Metamorphosis","D"],"204021":["Fiery Brand","D"],"203720":["Demon Spikes","D"],"202137":["Sigil of Silence","U"],"202138":["Sigil of Chains","U"],"207407":["Soul Carver","U"],"189110":["Infernal Strike","U"],"204157":["Throw Glaive","U"],"183752":["Disrupt","U"],"185245":["Torment","U"],"188501":["Spectral Sight","U"],"179057":["Chaos Nova","U"],"278326":["Consume Magic","U"],"196718":["Darkness","D"],"207684":["Sigil of Misery","U"],"442294":["Reaver's Glaive","C"],"258860":["Essence Break","C"],"195072":["Fel Rush","U"],"198013":["Eye Beam","C"],"452497":["Abyssal Gaze","C"],"370965":["The Hunt","C"],"200166":["Metamorphosis","C"],"198589":["Blur","D"],"1234796":["Shift","U"],"1245412":["Voidblade","C"],"1245483":["Pierce the Veil","C"],"1246167":["The Hunt","C"],"1259431":["Predator's Wake","C"],"114052":["Ascendance","C"],"108280":["Healing Tide Totem","C"],"98008":["Spirit Link Totem","C"],"30884":["Nature's Guardian","D"],"212048":["Ancestral Vision","U"],"77130":["Purify Spirit","U"],"2825":["Bloodlust","U"],"32182":["Heroism","U"],"462854":["Skyfury","U"],"2645":["Ghost Wolf","U"],"108271":["Astral Shift","D"],"21169":["Reincarnation","D"],"198103":["Earth Elemental","D"],"57994":["Wind Shear","U"],"51886":["Cleanse Spirit","U"],"79206":["Spiritwalker's Grace","U"],"370":["Purge","U"],"378773":["Greater Purge","U"],"58875":["Spirit Walk","U"],"192063":["Gust of Wind","U"],"51514":["Hex","U"],"108287":["Totemic Projection","U"],"192058":["Capacitor Totem","U"],"8143":["Tremor Totem","U"],"192077":["Wind Rush Totem","U"],"51485":["Earthgrab Totem","U"],"383013":["Poison Cleansing Totem","U"],"2484":["Earthbind Totem","U"],"1221348":["Surging Totem Recall","U"],"114050":["Ascendance","C"],"191634":["Stormkeeper","C"],"196884":["Feral Lunge","U"],"197214":["Sundering","C"],"1218090":["Primordial Storm","C"],"384352":["Doom Winds","C"],"114051":["Ascendance","C"]}
# Опасные способности подземелий Midnight Season 2 по обзорам Wowhead (важные прерывания, рассеивания,
# развеивания, от чего уклоняться и что останавливать контролем). Названия приходят из лога на языке клиента.
DANGER_SRC = {
    'Murder Row': {'kick': (1216570, 1201554, 1264106, 1214922, 1214980, 474375), 'dispel': (1217633, 1228198, 474515, 474740, 1217973), 'purge': (1216970,), 'avoid': (1218347, 474234, 1217384, 1253811, 1295453, 474765, 1266241)},
    'The Blinding Vale': {'kick': (1301834, 1235616, 1238294, 1236658, 1239821, 1247669), 'avoid': (1261011, 1234850, 1236746)},
    'Voidscar Arena': {'kick': (1298899, 1299938, 1249621, 1233398, 1310324), 'dispel': (1250043, 1289258, 1263971), 'purge': (1310319,), 'avoid': (1222098, 1300259, 1226031, 1226120, 1227197, 1264191)},
    'Ruby Life Pools': {'kick': (372743, 372808, 1305955, 373017), 'dispel': (1305234, 392641, 381515, 381512), 'purge': (373972, 391031), 'avoid': (396044, 372851, 372107, 381525, 372820, 384773, 373087)},
    'Altar of Fangs': {'kick': (1294557, 1310358, 1307567), 'dispel': (1294569, 1296069, 1307571, 1307567), 'purge': (1306333,), 'avoid': (1296058, 1299130, 1301114, 1287811), 'cc': (1306385,)},
    'Den of Nalorakk': {'kick': (1239352, 1297696, 1309919, 1235829, 1297778), 'dispel': (1238801, 1234846, 1239860, 1235549), 'purge': (1238053, 1246865), 'avoid': (1234021, 1235129, 1235405, 1234314, 1297792)},
    'Temple of Sethraliss': {'kick': (1308100, 1314082, 267027, 1303535, 268013), 'dispel': (1308148, 1296052, 1310739), 'avoid': (264172, 264206, 1288864, 1289589, 1291815, 1290531, 1300684, 1302826, 1289602, 1289109)},
    "Kings' Rest": {'kick': (269972, 270920, 270901, 267763, 270492, 267273, 269369), 'dispel': (276031, 271564, 1298104, 270492, 1303490), 'purge': (269935, 269976, 1297763, 1296671, 270901), 'avoid': (1303267,)},
}
DANGER = {k: set() for k in ('kick', 'dispel', 'purge', 'avoid', 'cc')}
for _kinds in DANGER_SRC.values():
    for _k, _ids in _kinds.items():
        DANGER[_k].update(str(x) for x in _ids)
# Данные подземелий из Mythic Dungeon Tools (GPL-2.0) лежат отдельно в data/mdt: мобы, координаты, вклад в процент,
# прерываемые способности и карты. Программа только читает эти файлы.
VERSION = '0.26'
REPO = 'linterdits/mplus-coach'   # где лежат релизы на GitHub: по ним программа узнаёт о новой версии
# В собранном .exe файлы данных распаковываются во временную папку sys._MEIPASS.
HERE = getattr(sys, '_MEIPASS', None) or os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, 'data', 'mdt', 'season2.json'), encoding='utf-8') as _fh:
        MDT = json.load(_fh)['dungeons']
except (OSError, ValueError, KeyError):
    MDT = {}
MDT_KICKS = {str(k) for _d in MDT.values() for _m in _d['mobs'] for k in _m['kick']}
DMG = {'SWING_DAMAGE', 'SPELL_DAMAGE', 'SPELL_PERIODIC_DAMAGE', 'RANGE_DAMAGE', 'ENVIRONMENTAL_DAMAGE',
       'SPELL_BUILDING_DAMAGE', 'DAMAGE_SHIELD', 'DAMAGE_SPLIT'}
# Экипировка из COMBATANT_INFO: (предмет, уровень, (зачарования), (бонусы), (камни)), слоты идут по порядку инвентаря.
# Бонусы предмета, которые дают гнёзда (WoWAnalyzer: socketBonusId для Midnight и The War Within): бонус -> гнёзд.
SOCKET_BONUS = {523: 1, 563: 1, 564: 1, 565: 1, 572: 1, 608: 1, 1808: 1, 3475: 1, 3522: 1, 4802: 1, 6514: 1, 6672: 1, 6935: 1, 7576: 1, 7580: 1, 7935: 1, 8289: 1, 8780: 1, 8781: 2, 8782: 3, 8810: 1, 9413: 1, 9436: 1, 9438: 1, 9516: 1, 10397: 1, 10531: 1, 10589: 1, 10591: 1, 10596: 1, 10597: 1, 10601: 2, 10602: 2, 10608: 2, 10609: 2, 10615: 2, 10616: 2, 10622: 2, 10623: 2, 10629: 3, 10630: 3, 10636: 3, 10637: 3, 10643: 3, 10644: 3, 10650: 3, 10651: 3, 10657: 3, 10658: 3, 10659: 3, 10663: 3, 10666: 3, 10670: 3, 10674: 3, 10677: 3, 10681: 3, 10684: 3, 10688: 3, 10691: 3, 10695: 3, 10698: 3, 10702: 3, 10705: 3, 10709: 3, 10712: 3, 10716: 3, 10719: 3, 10733: 3, 10734: 3, 10735: 3, 10736: 3, 10737: 3, 10738: 3, 10739: 3, 10740: 3, 10741: 3, 10742: 3, 10743: 3, 10766: 3, 10767: 3, 10768: 3, 10769: 3, 10770: 3, 10771: 3, 10772: 3, 10773: 3, 10774: 3, 10775: 3, 10776: 3, 10835: 1, 10836: 2, 10838: 3, 10878: 1, 10879: 2, 10880: 3, 11145: 3, 11146: 3, 11147: 3, 11148: 3, 11149: 3, 11150: 3, 11151: 3, 11152: 3, 11153: 3, 11154: 3, 11307: 1, 12055: 1, 12056: 1, 13576: 1, 13579: 2}
JEWELBINDER_SLOTS = (0, 5, 8)   # Miasmic Jewelbinder: шлем, пояс, запястья (Midnight Season 2)
try:
    with open(os.path.join(HERE, 'data', 'archon.json'), encoding='utf-8') as _fh:
        ARCHON = json.load(_fh)
except (OSError, ValueError):
    ARCHON = {'enchants': {}, 'gems': {}, 'specs': {}}
GEAR = re.compile(r'\((\d+),(\d+),\(([\d,]*)\),\(([\d,]*)\),\(([\d,]*)\)\)')
ENCH_SLOTS = (4, 6, 7, 10, 11, 15)   # грудь, ноги, обувь, кольца, оружие: список слотов по данным WoWAnalyzer для Midnight
GEM_SLOTS = (1, 10, 11)              # шея и кольца: по одному гнезду
TS = re.compile(r'(\d+):(\d+):(\d+(?:\.\d+)?)')
GUIDP = ('Player-', 'Creature-', 'Pet-', 'Vehicle-', 'GameObject-', '0000000000000000')


def split_fields(s):
    parts = s.split(',')
    if '"' not in s:
        return parts
    out, buf = [], None
    for p in parts:
        if buf is None:
            if p.startswith('"') and not (len(p) > 1 and p.endswith('"')):
                buf = p
            else:
                out.append(p[1:-1] if p.startswith('"') else p)
        else:
            buf += ',' + p
            if p.endswith('"'):
                out.append(buf[1:-1])
                buf = None
    if buf is not None:
        out.append(buf.strip('"'))
    return out


def hx(s):
    try:
        return int(s, 16)
    except ValueError:
        return 0


def clock(sec):
    sec = max(0, int(sec))
    return '%d:%02d' % (sec // 60, sec % 60)


def short(n):
    if n >= 1e6:
        return '%.2fM' % (n / 1e6)
    if n >= 1e3:
        return '%.0fK' % (n / 1e3)
    return '%d' % n


def mobs_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return 'моб'
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return 'моба'
    return 'мобов'


# ---------- локализация ----------
LANGS = ('uk', 'en', 'de', 'it', 'fr', 'zh', 'ru')
LANG_NAMES = ('Українська', 'English', 'Deutsch', 'Italiano', 'Français', '简体中文', 'Русский')
LANG = 'en'


def _plural_slavic(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


TRASH = {
    'uk': lambda n, top: '%d %s · %s' % (n, _plural_slavic(n, 'моб', 'моби', 'мобів'), top),
    'ru': lambda n, top: '%d %s · %s' % (n, _plural_slavic(n, 'моб', 'моба', 'мобов'), top),
    'en': lambda n, top: '%d %s · %s' % (n, 'mob' if n == 1 else 'mobs', top),
    'de': lambda n, top: '%d Gegner · %s' % (n, top),
    'it': lambda n, top: '%d %s · %s' % (n, 'nemico' if n == 1 else 'nemici', top),
    'fr': lambda n, top: '%d %s · %s' % (n, 'ennemi' if n == 1 else 'ennemis', top),
    'zh': lambda n, top: '%d 个敌人 · %s' % (n, top),
}
# Строки в порядке LANGS: украинский, английский, немецкий, итальянский, французский, китайский, русский.
STR = {
    'kick': ('Переривання: %d (%s)', 'Interrupts: %d (%s)', 'Unterbrechungen: %d (%s)', 'Interruzioni: %d (%s)', 'Interruptions : %d (%s)', '打断：%d（%s）', 'Прерывания: %d (%s)'),
    'missed': ('Пройшло кастів при готовому перериванні: %d (%s)', 'Casts that went through with your interrupt ready: %d (%s)', 'Durchgekommene Zauber bei bereiter Unterbrechung: %d (%s)', 'Lanci andati a segno con interruzione pronta: %d (%s)', 'Sorts passés avec interruption disponible : %d (%s)', '打断就绪时漏断的施法：%d（%s）', 'Прошло кастов при готовом прерывании: %d (%s)'),
    'death_def': ('Смерть на %s при готовому захисті: %s', 'Died at %s with a defensive ready: %s', 'Tod bei %s trotz bereiter Defensivfähigkeit: %s', 'Morte a %s con difensivo pronto: %s', 'Mort à %s avec un défensif disponible : %s', '%s 死亡，减伤技能未使用：%s', 'Смерть на %s при готовой защите: %s'),
    'death': ('Смерть на %s', 'Died at %s', 'Tod bei %s', 'Morte a %s', 'Mort à %s', '%s 死亡', 'Смерть на %s'),
    'cds': ('Готові кулдауни не натиснуті за пул: %s', 'Ready cooldowns not used this pull: %s', 'Bereite Cooldowns in diesem Pull nicht genutzt: %s', 'Cooldown pronti non usati in questo pull: %s', 'Temps de recharge disponibles non utilisés sur ce pull : %s', '本波可用的爆发技能未使用：%s', 'Готовые кулдауны не нажаты за пулл: %s'),
    'mit': ('Активний захист %d%% часу, без нього %d с', 'Active mitigation up %d%% of the time, down for %d s', 'Aktive Schadensminderung %d%% der Zeit aktiv, %d s ohne', 'Mitigazione attiva per il %d%% del tempo, assente per %d s', 'Mitigation active %d%% du temps, absente pendant %d s', '主动减伤覆盖 %d%%，空窗 %d 秒', 'Активная защита %d%% времени, без неё %d с'),
    'aggro': ('Моби вдарили не танка %d разів', 'Mobs hit non-tank players %d times', 'Gegner haben %d-mal Nicht-Tanks getroffen', 'I nemici hanno colpito non-tank %d volte', 'Les ennemis ont frappé des non-tanks %d fois', '小怪攻击非坦克 %d 次', 'Мобы ударили не танка %d раз'),
    'active': ('Без простоїв', 'No downtime', 'Keine Leerlaufzeit', 'Nessun tempo morto', 'Aucun temps mort', '没有空转', 'Без простоев'),
    'idle': ('Простій без натискань %d с (%d%% бою)', 'Idle for %d s (%d%% of the fight)', '%d s Leerlauf (%d%% des Kampfes)', 'Inattività per %d s (%d%% del combattimento)', 'Inactivité de %d s (%d%% du combat)', '空转 %d 秒（占战斗 %d%%）', 'Простой без нажатий %d с (%d%% боя)'),
    'dispel': ('Розсіювання: %d', 'Dispels: %d', 'Bannungen: %d', 'Dissoluzioni: %d', 'Dissipations : %d', '驱散：%d', 'Рассеивания: %d'),
    'overcap': ('Перелив ресурсу %d разів', 'Resource overcapped %d times', 'Ressource %d-mal übergelaufen', 'Risorsa sprecata %d volte', 'Ressource gaspillée %d fois', '资源溢出 %d 次', 'Перелив ресурса %d раз'),
    'racial': ('%s (расова)', '%s (racial)', '%s (Volksfähigkeit)', '%s (razziale)', '%s (racial)', '%s（种族技能）', '%s (расовая)'),
    'q_mit': ('захист', 'mitigation', 'Minderung', 'mitigazione', 'mitigation', '减伤', 'защита'),
    'q_hps': ('лікування/с', 'healing/s', 'Heilung/s', 'cure/s', 'soins/s', '治疗/秒', 'лечение/с'),
    'q_dps': ('шкода/с', 'damage/s', 'Schaden/s', 'danni/s', 'dégâts/s', '伤害/秒', 'урон/с'),
    'q_kicks': ('переривання', 'interrupts', 'Unterbrech.', 'interruzioni', 'interruptions', '打断', 'прерывания'),
    'q_hp': ('мін. HP', 'min HP', 'min. LP', 'PV min', 'PV min', '最低生命', 'мин. HP'),
    'x_of_y': ('%d з %d', '%d of %d', '%d von %d', '%d su %d', '%d sur %d', '%d/%d', '%d из %d'),
    'tip_missed': ('Тримай фокус на кастерах: переривання було готове, коли каст пройшов.', 'Keep an eye on casters: your interrupt was ready when the cast went through.', 'Behalte die Zauberwirker im Blick: Deine Unterbrechung war bereit, als der Zauber durchkam.', "Tieni d'occhio gli incantatori: l'interruzione era pronta quando il lancio è passato.", 'Surveille les lanceurs de sorts : ton interruption était disponible quand le sort est passé.', '盯住施法怪：技能读完时你的打断是就绪的。', 'Держи фокус на кастерах: прерывание было готово, когда каст прошёл.'),
    'tip_death_def': ('Перед небезпечним моментом натискай захисну здібність, вона була готова.', 'Press a defensive before the dangerous moment, it was ready.', 'Nutze vor dem gefährlichen Moment eine Defensivfähigkeit, sie war bereit.', 'Usa un difensivo prima del momento pericoloso, era pronto.', 'Utilise un défensif avant le moment dangereux, il était disponible.', '危险时刻前先开减伤，当时技能是就绪的。', 'Перед опасным моментом нажимай защитную способность, она была готова.'),
    'tip_death': ('Подивись у стрічці, що було перед смертю, і тримай під цей момент захист.', 'Check the feed for what happened before the death and save a defensive for that moment.', 'Sieh im Verlauf nach, was vor dem Tod passiert ist, und halte dafür eine Defensivfähigkeit bereit.', 'Guarda nel registro cosa è successo prima della morte e tieni un difensivo per quel momento.', 'Regarde dans le journal ce qui a précédé la mort et garde un défensif pour ce moment.', '查看记录里死亡前发生了什么，并为那个时刻留好减伤。', 'Посмотри в ленте, что было перед смертью, и держи под этот момент защиту.'),
    'tip_cds': ('На великих пулах і босах натискай кулдауни на початку бою.', 'On big pulls and bosses, use your cooldowns at the start of the fight.', 'Nutze bei großen Pulls und Bossen deine Cooldowns zu Kampfbeginn.', 'Nei pull grandi e sui boss usa i cooldown a inizio combattimento.', 'Sur les gros pulls et les boss, utilise tes temps de recharge en début de combat.', '大波小怪和首领战，开场就交爆发技能。', 'На больших пуллах и боссах нажимай кулдауны в начале боя.'),
    'tip_mit': ('На великих пулах оновлюй активний захист до того, як він спаде.', 'On big pulls, refresh active mitigation before it drops.', 'Erneuere bei großen Pulls die aktive Schadensminderung, bevor sie ausläuft.', 'Nei pull grandi rinnova la mitigazione attiva prima che scada.', "Sur les gros pulls, renouvelle ta mitigation active avant qu'elle ne tombe.", '大波小怪时，在主动减伤消失前续上。', 'На больших пуллах обновляй активную защиту до того, как она спадёт.'),
    'tip_aggro': ('Збирай мобів до початку шкоди групи і повертай тих, хто пішов на союзників.', 'Gather the mobs before the group starts damage and pick up the ones that run to allies.', 'Sammle die Gegner, bevor die Gruppe Schaden macht, und hol dir die zurück, die auf Verbündete gehen.', 'Raduna i nemici prima che il gruppo inizi a fare danno e riprendi quelli che vanno sugli alleati.', 'Rassemble les ennemis avant que le groupe ne commence à frapper et récupère ceux qui partent sur tes alliés.', '在队友输出前聚好怪，并把跑向队友的怪拉回来。', 'Собирай мобов до начала урона группы и возвращай тех, кто ушёл на союзников.'),
    'overheal': ('Перелікування %d%%', 'Overhealing %d%%', 'Überheilung %d%%', 'Sovracura %d%%', 'Soins en excès %d%%', '过量治疗 %d%%', 'Перелечивание %d%%'),
    'oom': ('Мана закінчилась у пулі', 'Ran out of mana during the pull', 'Mana im Pull ausgegangen', 'Mana finito durante il pull', 'Plus de mana pendant le pull', '本波中法力耗尽', 'Мана закончилась в пулле'),
    'ext_ready': ('Помер %s, а %s був готовий', '%s died while %s was ready', '%s starb, obwohl %s bereit war', '%s è morto mentre %s era pronto', '%s est mort alors que %s était prêt', '%s 死亡时 %s 已就绪', 'Умер %s, а %s был готов'),
    'rem_ok': ('Renewing Mist без простою: %d разів', 'Renewing Mist kept rolling: %d casts', 'Renewing Mist ohne Leerlauf: %d Mal', 'Renewing Mist sempre in uso: %d lanci', 'Renewing Mist sans temps mort : %d fois', '复苏之雾持续使用：%d 次', 'Renewing Mist без простоя: %d раз'),
    'rem_low': ('Renewing Mist %d разів із ~%d можливих', 'Renewing Mist %d of ~%d possible casts', 'Renewing Mist %d von ~%d möglichen', 'Renewing Mist %d su ~%d possibili', 'Renewing Mist %d sur ~%d possibles', '复苏之雾 %d 次，可用约 %d 次', 'Renewing Mist %d раз из ~%d возможных'),
    'tip_overheal': ('Менше прехілу на повних гравців: краще бий або накопичуй ману.', 'Less pre-healing on full-health players: deal damage or save mana instead.', 'Weniger Vorheilung auf volle Spieler: lieber Schaden machen oder Mana sparen.', 'Meno cure su giocatori già pieni: meglio fare danno o risparmiare mana.', 'Moins de soins sur des joueurs pleins : frappe ou garde ton mana.', '少给满血队友预读治疗，改为输出或省蓝。', 'Меньше прехила на полных игроков: лучше бей или копи ману.'),
    'tip_oom': ('Стеж за маною на довгих пулах і бери відновлення мани до того, як вона закінчиться.', 'Watch your mana on long pulls and use mana recovery before you run dry.', 'Achte bei langen Pulls auf dein Mana und nutze Manaregeneration rechtzeitig.', 'Controlla il mana nei pull lunghi e usa il recupero prima di finirlo.', 'Surveille ton mana sur les longs pulls et récupère-le avant d’être à sec.', '长波次注意法力，在耗尽前使用回蓝技能。', 'Следи за маной на длинных пуллах и бери восстановление маны до того, как она кончится.'),
    'tip_ext_ready': ('Внешню защиту краще віддати раніше: вона рятує, поки гравець ще живий.', 'Use your external earlier: it only saves a player who is still alive.', 'Setze deine externe Verteidigung früher ein: sie rettet nur Lebende.', 'Usa la difesa esterna prima: salva solo chi è ancora vivo.', 'Utilise ta défense externe plus tôt : elle ne sauve que les vivants.', '更早使用外部减伤：只能救还活着的人。', 'Внешнюю защиту лучше отдать раньше: она спасает, пока игрок ещё жив.'),
    'tip_rem_low': ('Не тримай Renewing Mist на двох зарядах: кидай його щойно він відкатився.', 'Don’t sit on two Renewing Mist charges: cast it as soon as it’s back.', 'Sitz nicht auf zwei Ladungen Renewing Mist: wirk ihn, sobald er bereit ist.', 'Non tenere Renewing Mist a due cariche: lancialo appena è pronto.', 'Ne garde pas deux charges de Renewing Mist : lance-le dès qu’il revient.', '别让复苏之雾攒满两层，好了就放。', 'Не держи Renewing Mist на двух зарядах: кидай его, как только откатился.'),
    'tip_idle': ('Заповнюй паузи між натисканнями, особливо при переходах між цілями.', 'Fill the gaps between casts, especially when switching targets.', 'Fülle die Lücken zwischen deinen Zaubern, besonders beim Zielwechsel.', "Riempi le pause tra un lancio e l'altro, soprattutto quando cambi bersaglio.", 'Comble les pauses entre tes sorts, surtout lors des changements de cible.', '填满技能之间的空档，尤其是转火的时候。', 'Заполняй паузы между нажатиями, особенно при переходах между целями.'),
    'tip_overcap': ('Витрачай ресурс до того, як він упреться в максимум.', 'Spend your resource before it caps.', 'Gib deine Ressource aus, bevor sie voll ist.', 'Spendi la risorsa prima che raggiunga il massimo.', "Dépense ta ressource avant qu'elle n'atteigne le maximum.", '在资源满之前把它用掉。', 'Трать ресурс до того, как он упрётся в максимум.'),
    'tip_ok': ('Зауважень немає, тримай той самий темп.', 'Nothing to fix, keep the same pace.', 'Nichts zu verbessern, halte das Tempo.', 'Niente da correggere, mantieni questo ritmo.', 'Rien à corriger, garde ce rythme.', '没有问题，保持这个节奏。', 'Замечаний нет, держи тот же темп.'),
    'f_missed': ('Пройшов каст «%s» при готовому перериванні', '“%s” went through with your interrupt ready', '„%s“ kam durch, Unterbrechung war bereit', '«%s» è passato con interruzione pronta', '« %s » est passé avec interruption disponible', '漏断「%s」，打断已就绪', 'Прошёл каст «%s» при готовом прерывании'),
    'f_cast': ('Натиснуто: %s', 'Used: %s', 'Genutzt: %s', 'Usato: %s', 'Utilisé : %s', '使用：%s', 'Нажато: %s'),
    'f_kick': ('Перервано каст «%s»', 'Interrupted “%s”', '„%s“ unterbrochen', 'Interrotto «%s»', '« %s » interrompu', '打断「%s」', 'Прерван каст «%s»'),
    'f_dispel': ('Розсіювання «%s»', 'Dispelled “%s”', '„%s“ gebannt', 'Dissolto «%s»', '« %s » dissipé', '驱散「%s」', 'Рассеивание «%s»'),
    'f_death': ('Смерть', 'Death', 'Tod', 'Morte', 'Mort', '死亡', 'Смерть'),
    'no_log': ('Лог не знайдено: меню ⋯ → «Папка логів», потім /combatlog у грі', 'Log not found: menu ⋯ → “Logs folder”, then /combatlog in game', 'Log nicht gefunden: Menü ⋯ → „Log-Ordner“, dann /combatlog im Spiel', 'Log non trovato: menu ⋯ → «Cartella dei log», poi /combatlog in gioco', 'Journal introuvable : menu ⋯ → « Dossier des journaux », puis /combatlog en jeu', '未找到日志：菜单 ⋯ →「日志文件夹」，然后在游戏中输入 /combatlog', 'Лог не найден: меню ⋯ → «Папка логов», затем /combatlog в игре'),
    'done': ('завершено', 'finished', 'beendet', 'terminata', 'terminée', '已结束', 'завершён'),
    'parsing': ('розбір %d%%', 'parsing %d%%', 'Analyse %d%%', 'analisi %d%%', 'analyse %d%%', '解析 %d%%', 'разбор %d%%'),
    'fighting': ('у бою · пул %d · %s', 'in combat · pull %d · %s', 'im Kampf · Pull %d · %s', 'in combattimento · pull %d · %s', 'en combat · pull %d · %s', '战斗中 · 第 %d 波 · %s', 'в бою · пулл %d · %s'),
    'waiting': ('чекаю перший бій', 'waiting for the first fight', 'warte auf den ersten Kampf', 'in attesa del primo combattimento', 'en attente du premier combat', '等待第一场战斗', 'жду первый бой'),
    'first': ('Розбір з’явиться після першого пулу.', 'The breakdown appears after the first pull.', 'Die Auswertung erscheint nach dem ersten Pull.', "L'analisi appare dopo il primo pull.", "L'analyse apparaît après le premier pull.", '第一波结束后显示分析。', 'Разбор появится после первого пулла.'),
    'header': ('%s · пул %d з %d · %s', '%s · pull %d of %d · %s', '%s · Pull %d von %d · %s', '%s · pull %d di %d · %s', '%s · pull %d sur %d · %s', '%s · 第 %d/%d 波 · %s', '%s · пулл %d из %d · %s'),
    'feed_title': ('Стрічка пулу', 'Pull feed', 'Pull-Verlauf', 'Registro del pull', 'Journal du pull', '本波记录', 'Лента пулла'),
    'feed_empty': ('Подій з балами в цьому пулі немає.', 'No scored events in this pull.', 'Keine gewerteten Ereignisse in diesem Pull.', 'Nessun evento con punti in questo pull.', 'Aucun événement noté sur ce pull.', '本波没有计分事件。', 'Событий с баллами в этом пулле нет.'),
    'lost': ('Втрачено балів: %d', 'Points lost: %d', 'Punkte verloren: %d', 'Punti persi: %d', 'Points perdus : %d', '失分：%d', 'Потеряно баллов: %d'),
    'earned': ('Зароблено балів: %d', 'Points earned: %d', 'Punkte verdient: %d', 'Punti guadagnati: %d', 'Points gagnés : %d', '得分：%d', 'Заработано баллов: %d'),
    'tip_title': ('Порада на наступний пул', 'Tip for the next pull', 'Tipp für den nächsten Pull', 'Consiglio per il prossimo pull', 'Conseil pour le prochain pull', '下一波建议', 'Совет на следующий пулл'),
    'key_score': ('Живий лог ключа', 'Live key parse', 'Live-Parse des Schlüssels', 'Parse live della chiave', 'Parse en direct de la clé', '钥石实时评分', 'Живой лог ключа'),
    'combat_title': ('Іде бій', 'In combat', 'Im Kampf', 'In combattimento', 'En combat', '战斗中', 'Идёт бой'),
    'combat_note': ('Розбір і живий лог оновляться після пулу.', 'The breakdown and live parse update after the pull.', 'Auswertung und Live-Parse werden nach dem Pull aktualisiert.', "L'analisi e il parse live si aggiornano dopo il pull.", "L'analyse et le parse en direct se mettent à jour après le pull.", '本波结束后更新分析和实时评分。', 'Разбор и живой лог обновятся после пулла.'),
    'live_delta': ('лог за пул %+d', 'parse this pull %+d', 'Parse in diesem Pull %+d', 'parse in questo pull %+d', 'parse sur ce pull %+d', '本波评分 %+d', 'лог за пулл %+d'),
    'of100': ('%d зі 100', '%d of 100', '%d von 100', '%d su 100', '%d sur 100', '%d/100', '%d из 100'),
    'kn_missed': ('Каст пройшов при готовому перериванні', 'A cast went through with an interrupt ready', 'Zauber durch, obwohl Unterbrechung bereit', 'Lancio passato con interruzione pronta', 'Sort passé avec interruption prête', '打断就绪时读条成功', 'Каст прошёл при готовом прерывании'),
    'kn_avoid': ('Влучання в те, від чого ухиляються', 'Hit by avoidable abilities', 'Von vermeidbaren Fähigkeiten getroffen', 'Colpito da abilità evitabili', 'Touché par des capacités évitables', '被可躲避的技能命中', 'Попадания в то, от чего уклоняются'),
    'kn_death': ('Смерті', 'Deaths', 'Tode', 'Morti', 'Morts', '死亡', 'Смерти'),
    'kn_death_def': ('Смерть при готовому захисті', 'Death with a defensive ready', 'Tod mit bereiter Verteidigung', 'Morte con difensiva pronta', 'Mort avec défensive prête', '减伤就绪时死亡', 'Смерть при готовой защите'),
    'kn_cds': ('Не натиснуті кулдауни', 'Unused cooldowns', 'Ungenutzte Abklingzeiten', 'Cooldown non usati', 'Temps de recharge inutilisés', '未使用的冷却技能', 'Не нажатые кулдауны'),
    'kn_mit': ('Мало активного захисту', 'Low active mitigation', 'Wenig aktive Schadensminderung', 'Poca mitigazione attiva', 'Peu d’atténuation active', '主动减伤不足', 'Мало активной защиты'),
    'kn_aggro': ('Мобі били не танка', 'Mobs hitting non-tanks', 'Mobs schlagen Nicht-Tanks', 'Mob che colpiscono non tank', 'Monstres sur les non-tanks', '怪物攻击非坦克', 'Мобы били не танка'),
    'kn_idle': ('Простої без натискань', 'Downtime with no casts', 'Leerlauf ohne Zauber', 'Inattività senza lanci', 'Inactivité sans sorts', '无施法的空档', 'Простои без нажатий'),
    'kn_overcap': ('Перелив ресурсу', 'Resource overcap', 'Ressourcen-Überlauf', 'Risorsa sprecata', 'Ressource gaspillée', '资源溢出', 'Перелив ресурса'),
    'kn_overheal': ('Перелікування', 'Overhealing', 'Überheilung', 'Sovracura', 'Soins en excès', '过量治疗', 'Перелечивание'),
    'kn_oom': ('Закінчилась мана', 'Ran out of mana', 'Mana ausgegangen', 'Mana finito', 'Plus de mana', '法力耗尽', 'Закончилась мана'),
    'kn_ext_ready': ('Зовнішній захист не відданий', 'External defensive not used', 'Externe Verteidigung nicht genutzt', 'Difensiva esterna non usata', 'Défense externe non utilisée', '未使用外部减伤', 'Внешняя защита не отдана'),
    'kn_rem_low': ('Мало Renewing Mist', 'Too few Renewing Mist casts', 'Zu wenig Renewing Mist', 'Troppo pochi Renewing Mist', 'Trop peu de Renewing Mist', '复苏之雾太少', 'Мало Renewing Mist'),
    'sum_btn': ('Підсумки ключа', 'Key summary', 'Schlüssel-Übersicht', 'Riepilogo della chiave', 'Bilan de la clé', '钥石总结', 'Итоги ключа'),
    'sum_back': ('До пулів', 'Back to pulls', 'Zurück zu den Pulls', 'Torna ai pull', 'Retour aux pulls', '返回各波', 'К пуллам'),
    'sum_title': ('Підсумки ключа', 'Key summary', 'Schlüssel-Übersicht', 'Riepilogo della chiave', 'Bilan de la clé', '钥石总结', 'Итоги ключа'),
    'sum_timed': ('у таймер', 'timed', 'in der Zeit', 'a tempo', 'dans les temps', '限时完成', 'в таймер'),
    'sum_depleted': ('не в таймер', 'over time', 'über der Zeit', 'fuori tempo', 'hors temps', '超时', 'не в таймер'),
    'sum_running': ('ключ іде', 'in progress', 'läuft', 'in corso', 'en cours', '进行中', 'ключ идёт'),
    'sum_left': ('ключ покинуто', 'abandoned', 'abgebrochen', 'abbandonata', 'abandonnée', '已放弃', 'ключ брошен'),
    'sum_pulls': ('пулів', 'pulls', 'Pulls', 'pull', 'pulls', '波数', 'пуллов'),
    'sum_deaths': ('смертей', 'deaths', 'Tode', 'morti', 'morts', '死亡', 'смертей'),
    'sum_kicks': ('збито кастів', 'casts kicked', 'unterbrochen', 'lanci interrotti', 'sorts interrompus', '打断', 'сбито кастов'),
    'sum_group': ('Група', 'Group', 'Gruppe', 'Gruppo', 'Groupe', '队伍', 'Группа'),
    'sum_cols': ('лог ключа · Warcraft Logs · смерті', 'key parse · Warcraft Logs · deaths', 'Schlüssel-Parse · Warcraft Logs · Tode', 'parse chiave · Warcraft Logs · morti', 'parse clé · Warcraft Logs · morts', '钥石评分 · Warcraft Logs · 死亡', 'лог ключа · Warcraft Logs · смерти'),
    'sum_mistakes': ('Найдорожчі помилки групи', 'The group’s costliest mistakes', 'Die teuersten Fehler der Gruppe', 'Gli errori più costosi del gruppo', 'Les erreurs les plus coûteuses du groupe', '队伍代价最大的失误', 'Самые дорогие ошибки группы'),
    'sum_player': ('Для %s', 'For %s', 'Für %s', 'Per %s', 'Pour %s', '给 %s', 'Для %s'),
    'sum_best': ('Найкращий пул: №%d %s (%s)', 'Best pull: #%d %s (%s)', 'Bester Pull: #%d %s (%s)', 'Pull migliore: n.%d %s (%s)', 'Meilleur pull : n°%d %s (%s)', '最佳一波：#%d %s（%s）', 'Лучший пулл: №%d %s (%s)'),
    'sum_worst': ('Найгірший пул: №%d %s (%s)', 'Worst pull: #%d %s (%s)', 'Schlechtester Pull: #%d %s (%s)', 'Pull peggiore: n.%d %s (%s)', 'Pire pull : n°%d %s (%s)', '最差一波：#%d %s（%s）', 'Худший пулл: №%d %s (%s)'),
    'sum_none': ('Помилок, що коштували бали, немає.', 'No mistakes that cost points.', 'Keine Fehler, die Punkte gekostet haben.', 'Nessun errore che abbia fatto perdere punti.', 'Aucune erreur coûteuse en points.', '没有扣分的失误。', 'Ошибок, которые стоили баллов, нет.'),
    'sum_deaths_title': ('Смерті за ключ', 'Deaths in the key', 'Tode im Schlüssel', 'Morti nella chiave', 'Morts dans la clé', '本次钥石的死亡', 'Смерти за ключ'),
    'role_T': ('Танк', 'Tank', 'Tank', 'Tank', 'Tank', '坦克', 'Танк'),
    'role_H': ('Лікар', 'Healer', 'Heiler', 'Guaritore', 'Soigneur', '治疗', 'Лекарь'),
    'role_D': ('Шкода', 'Damage', 'Schaden', 'Danni', 'Dégâts', '输出', 'Урон'),
    'you': ('ти', 'you', 'du', 'tu', 'toi', '你', 'ты'),
    'sum_sub': ('M+ Coach · %s', 'M+ Coach · %s', 'M+ Coach · %s', 'M+ Coach · %s', 'M+ Coach · %s', 'M+ Coach · %s', 'M+ Coach · %s'),
    'sum_link': ('Натискання на назву відкриває маршрути цього підземелля на Keystone.guru', 'Click the name to open routes for this dungeon on Keystone.guru', 'Klick auf den Namen öffnet Routen für diesen Dungeon auf Keystone.guru', 'Clicca sul nome per aprire i percorsi di questo dungeon su Keystone.guru', 'Cliquez sur le nom pour ouvrir les itinéraires de ce donjon sur Keystone.guru', '点击名称在 Keystone.guru 打开此地下城的路线', 'Нажатие на название открывает маршруты этого подземелья на Keystone.guru'),
    'sum_line': ('Час %s · %s · пулів: %d · смертей у групі: %d, твоїх: %d', 'Time %s · %s · %d pulls · %d deaths in the group, %d yours', 'Zeit %s · %s · %d Pulls · %d Tode in der Gruppe, %d deine', 'Tempo %s · %s · %d pull · %d morti nel gruppo, %d tue', 'Temps %s · %s · %d pulls · %d morts dans le groupe, %d à toi', '时间 %s · %s · %d 波 · 队伍死亡 %d 次，你 %d 次', 'Время %s · %s · пуллов: %d · смертей в группе: %d, твоих: %d'),
    'sum_score_t': ('Живий лог ключа, зі 100', 'Live key parse, out of 100', 'Live-Parse des Schlüssels, von 100', 'Parse live della chiave, su 100', 'Parse en direct de la clé, sur 100', '钥石实时评分（满分 100）', 'Живой лог ключа, из 100'),
    'sum_score_d': ('Змінюється прямо під час ключа: +2 за переривання, −10 за смерть, підсумок пулу після бою', 'Changes during the key: +2 per interrupt, −10 per death, pull total after combat', 'Ändert sich im Schlüssel: +2 pro Unterbrechung, −10 pro Tod, Pull-Summe nach dem Kampf', 'Cambia durante la chiave: +2 per interruzione, −10 per morte, totale del pull dopo il combattimento', 'Change pendant la clé : +2 par interruption, −10 par mort, total du pull après le combat', '钥石中实时变化：打断 +2，死亡 −10，战斗后结算本波', 'Меняется прямо во время ключа: +2 за прерывание, −10 за смерть, итог пулла после боя'),
    'sum_avg': ('%s до середнього за %d ключів', '%s vs average of %d keys', '%s zum Schnitt von %d Schlüsseln', '%s rispetto alla media di %d chiavi', '%s par rapport à la moyenne de %d clés', '比 %d 个钥石平均 %s', '%s к среднему за %d ключей'),
    'sum_score_n': ('Рахує M+ Coach за діями і помилками. Перцентиль Warcraft Logs з’явиться після завантаження звіту.', 'Calculated by M+ Coach from actions and mistakes. The Warcraft Logs percentile appears after the report is uploaded.', 'Von M+ Coach aus Aktionen und Fehlern berechnet. Das Warcraft-Logs-Perzentil erscheint nach dem Hochladen.', 'Calcolato da M+ Coach su azioni ed errori. Il percentile di Warcraft Logs appare dopo il caricamento del report.', 'Calculé par M+ Coach d’après les actions et erreurs. Le percentile Warcraft Logs apparaît après l’envoi du rapport.', '由 M+ Coach 根据操作和失误计算。上传报告后显示 Warcraft Logs 百分位。', 'Считает M+ Coach по действиям и ошибкам. Перцентиль Warcraft Logs появится после загрузки отчёта.'),
    'cat_surv': ('Виживання', 'Survival', 'Überleben', 'Sopravvivenza', 'Survie', '生存', 'Выживаемость'),
    'cat_rot': ('Ротація і шкода', 'Rotation and output', 'Rotation und Leistung', 'Rotazione e resa', 'Rotation et rendement', '循环与输出', 'Ротация и урон'),
    'cat_util': ('Утиліті', 'Utility', 'Utility', 'Utilità', 'Utilitaire', '功能', 'Утилити'),
    'cat_mech': ('Механіки', 'Mechanics', 'Mechaniken', 'Meccaniche', 'Mécaniques', '机制', 'Механики'),
    'cs_deaths': ('Смертей: %d', 'Deaths: %d', 'Tode: %d', 'Morti: %d', 'Morts : %d', '死亡：%d', 'Смертей: %d'),
    'cs_minhp': ('Найнижче здоров’я: %d%%', 'Lowest health: %d%%', 'Niedrigste Gesundheit: %d%%', 'Salute minima: %d%%', 'Santé la plus basse : %d%%', '最低生命值：%d%%', 'Минимальное здоровье: %d%%'),
    'cs_mit': ('Активний захист: %d%% часу', 'Active mitigation: %d%% of the time', 'Aktive Schadensminderung: %d%% der Zeit', 'Mitigazione attiva: %d%% del tempo', 'Atténuation active : %d%% du temps', '主动减伤：%d%% 时间', 'Активная защита: %d%% времени'),
    'cs_mana': ('Найменше мани: %d%%', 'Lowest mana: %d%%', 'Niedrigstes Mana: %d%%', 'Mana minimo: %d%%', 'Mana le plus bas : %d%%', '最低法力：%d%%', 'Меньше всего маны: %d%%'),
    'cs_idle': ('Простій без натискань: %d с', 'Downtime with no casts: %d s', 'Leerlauf ohne Zauber: %d s', 'Inattività senza lanci: %d s', 'Inactivité sans sorts : %d s', '无施法空档：%d 秒', 'Простой без нажатий: %d с'),
    'cs_overcap': ('Перелив ресурсу: %d разів', 'Resource overcapped: %d times', 'Ressource übergelaufen: %d Mal', 'Risorsa sprecata: %d volte', 'Ressource gaspillée : %d fois', '资源溢出：%d 次', 'Перелив ресурса: %d раз'),
    'cs_rate': ('%s у середньому: %s', 'Average %s: %s', 'Durchschnitt %s: %s', 'Media %s: %s', 'Moyenne %s : %s', '平均%s：%s', '%s в среднем: %s'),
    'cs_kicks': ('Переривання: %d', 'Interrupts: %d', 'Unterbrechungen: %d', 'Interruzioni: %d', 'Interruptions : %d', '打断：%d', 'Прерывания: %d'),
    'cs_missed': ('Касти при готовому перериванні: %d', 'Casts through with interrupt ready: %d', 'Zauber durch, obwohl bereit: %d', 'Lanci passati con interruzione pronta: %d', 'Sorts passés avec interruption prête : %d', '打断就绪时读条成功：%d', 'Касты при готовом прерывании: %d'),
    'cs_dispels': ('Розсіювання: %d', 'Dispels: %d', 'Bannungen: %d', 'Dissoluzioni: %d', 'Dissipations : %d', '驱散：%d', 'Рассеивания: %d'),
    'cs_avoid': ('Влучання в те, від чого ухиляються: %d', 'Avoidable hits: %d', 'Vermeidbare Treffer: %d', 'Colpi evitabili: %d', 'Coups évitables : %d', '可躲避伤害命中：%d', 'Попадания в то, от чего уклоняются: %d'),
    'cs_avoid_n': ('Найчастіше: %s', 'Most often: %s', 'Am häufigsten: %s', 'Più spesso: %s', 'Le plus souvent : %s', '最常见：%s', 'Чаще всего: %s'),
    'cs_aggro': ('Моби на інших гравцях: %d ударів', 'Mobs on other players: %d hits', 'Mobs auf anderen Spielern: %d Treffer', 'Mob su altri giocatori: %d colpi', 'Monstres sur d’autres joueurs : %d coups', '怪物攻击其他玩家：%d 次', 'Мобы на других игроках: %d ударов'),
    'sum_pull': ('Пул %d · %s', 'Pull %d · %s', 'Pull %d · %s', 'Pull %d · %s', 'Pull %d · %s', '第 %d 波 · %s', 'Пулл %d · %s'),
    'sum_pull_n': ('Подія по секундах. Натискання на пак на карті або на рядок таблиці відкриває його пул.', 'Events by the second. Click a pack on the map or a table row to open its pull.', 'Ereignisse sekundengenau. Klick auf ein Paket auf der Karte oder eine Tabellenzeile öffnet den Pull.', 'Eventi al secondo. Clicca un gruppo sulla mappa o una riga della tabella per aprire il pull.', 'Événements à la seconde. Cliquez un pack sur la carte ou une ligne du tableau pour ouvrir le pull.', '按秒的事件。点击地图上的怪群或表格行打开该波。', 'События по секундам. Нажатие на пак на карте или на строку таблицы открывает его пулл.'),
    'f_lust': ('%s: час для зілля і кулдаунів', '%s: time for potion and cooldowns', '%s: Zeit für Trank und Cooldowns', '%s: momento per pozione e cooldown', '%s : moment pour la potion et les CD', '%s：喝药水、开爆发', '%s: время для зелья и кулдаунов'),
    'lust_pot': ('Бойове зілля під Жагу крові', 'Combat potion during Bloodlust', 'Kampftrank während Kampfrausch', 'Pozione da combattimento durante Brama di sangue', 'Potion de combat pendant Furie sanguinaire', '嗜血期间喝了战斗药水', 'Боевое зелье под Жажду крови'),
    'lust_nopot': ('Жага крові пройшла без бойового зілля', 'Bloodlust went by without a combat potion', 'Kampfrausch ohne Kampftrank', 'Brama di sangue senza pozione da combattimento', 'Furie sanguinaire sans potion de combat', '嗜血期间没有喝战斗药水', 'Жажда крови прошла без боевого зелья'),
    'tip_lust_nopot': ('Пий бойове зілля в перші секунди Жаги крові: ефекти складаються.', 'Drink your combat potion in the first seconds of Bloodlust: the effects stack.', 'Trink den Kampftrank in den ersten Sekunden von Kampfrausch: die Effekte addieren sich.', 'Bevi la pozione nei primi secondi di Brama di sangue: gli effetti si sommano.', 'Bois ta potion dans les premières secondes de Furie sanguinaire : les effets se cumulent.', '嗜血开始的头几秒喝战斗药水：效果叠加。', 'Пей боевое зелье в первые секунды Жажды крови: эффекты складываются.'),
    'kn_lust_nopot': ('Жага крові без зілля', 'Bloodlust without potion', 'Kampfrausch ohne Trank', 'Brama di sangue senza pozione', 'Furie sanguinaire sans potion', '嗜血没喝药', 'Жажда крови без зелья'),
    'it_hs': ('камінь здоров’я', 'Healthstone', 'Gesundheitsstein', 'Pietra della salute', 'Pierre de soins', '治疗石', 'камень здоровья'),
    'it_hpot': ('лікувальне зілля', 'healing potion', 'Heiltrank', 'pozione curativa', 'potion de soins', '治疗药水', 'лечебное зелье'),
    'c_hs': ('не використано: %s', 'not used: %s', 'nicht benutzt: %s', 'non usato: %s', 'non utilisé : %s', '未使用：%s', 'не использовано: %s'),
    'death_hs': ('Смерть на %s, а було доступно: %s', 'Death at %s while available: %s', 'Tod bei %s, verfügbar war: %s', 'Morte a %s, era disponibile: %s', 'Mort à %s, disponible : %s', '%s 死亡，当时可用：%s', 'Смерть на %s, а было доступно: %s'),
    'tip_death_hs': ('Коли здоров’я падає нижче половини, а захисти на відкаті, тисни камінь здоров’я або лікувальне зілля.', 'When health drops below half and defensives are on cooldown, use a Healthstone or healing potion.', 'Fällt die Gesundheit unter die Hälfte und Defensives sind auf Cooldown, nutze Gesundheitsstein oder Heiltrank.', 'Quando la salute scende sotto metà e i difensivi sono in ricarica, usa Pietra della salute o pozione curativa.', 'Quand ta vie passe sous la moitié et que tes défensifs sont en recharge, utilise une Pierre de soins ou une potion de soins.', '血量低于一半且减伤在冷却时，吃治疗石或治疗药水。', 'Когда здоровье ниже половины, а защиты на откате, жми камень здоровья или лечебное зелье.'),
    'kn_death_hs': ('Камінь або зілля не натиснуті', 'Healthstone or potion not used', 'Stein oder Trank nicht genutzt', 'Pietra o pozione non usate', 'Pierre ou potion non utilisée', '未用治疗石或药水', 'Камень или зелье не нажаты'),
    'c_gdef': ('групова защита була готова: %s', 'a group defensive was ready: %s', 'Gruppen-Defensive war bereit: %s', 'difensivo di gruppo pronto: %s', 'défensif de groupe disponible : %s', '团队减伤已就绪：%s', 'групповая защита была готова: %s'),
    'gdef_ready': ('Помер %s, а твій груповий захист був готовий: %s', '%s died while your group defensive was ready: %s', '%s starb, deine Gruppen-Defensive war bereit: %s', '%s è morto, il tuo difensivo di gruppo era pronto: %s', '%s est mort, ton défensif de groupe était prêt : %s', '%s 死亡时你的团队减伤已就绪：%s', 'Умер %s, а твоя групповая защита была готова: %s'),
    'tip_gdef_ready': ('Групову защиту тисни перед сильним ударом по всій групі, а не після смерті.', 'Use your group defensive before a big group-wide hit, not after a death.', 'Nutze die Gruppen-Defensive vor großem Gruppenschaden, nicht nach einem Tod.', 'Usa il difensivo di gruppo prima di un colpo forte su tutti, non dopo una morte.', 'Utilise ton défensif de groupe avant un gros dégât de groupe, pas après une mort.', '在全团大伤害之前开团队减伤，而不是死人之后。', 'Групповую защиту жми перед сильным ударом по всей группе, а не после смерти.'),
    'kn_gdef_ready': ('Групова защита не натиснута', 'Group defensive not used', 'Gruppen-Defensive nicht genutzt', 'Difensivo di gruppo non usato', 'Défensif de groupe non utilisé', '未使用团队减伤', 'Групповая защита не нажата'),
    'sum_kicks_t': ('Збиття по кастах', 'Interrupts by cast', 'Unterbrechungen nach Zauber', 'Interruzioni per lancio', 'Interruptions par sort', '按施法统计打断', 'Прерывания по кастам'),
    'th_cast': ('Каст', 'Cast', 'Zauber', 'Lancio', 'Sort', '施法', 'Каст'),
    'th_kicked': ('Збили', 'Interrupted by', 'Unterbrochen von', 'Interrotto da', 'Interrompu par', '打断者', 'Сбили'),
    'th_passed': ('Пройшло', 'Went through', 'Durchgekommen', 'Passati', 'Passés', '读条成功', 'Прошло'),
    'th_ready': ('Було готове у', 'Kick was ready for', 'Unterbrechung bereit bei', 'Interruzione pronta per', 'Interruption prête chez', '打断就绪者', 'Было готово у'),
    'th_forces': ('Сили', 'Forces', 'Kräfte', 'Forze', 'Forces', '进度', 'Силы'),
    'combat_forces': ('Сили ворога: %s за пул · всього %s', 'Enemy forces: %s this pull · %s total', 'Feindliche Kräfte: %s in diesem Pull · %s gesamt', 'Forze nemiche: %s in questo pull · %s in totale', 'Forces ennemies : %s ce pull · %s au total', '敌方进度：本波 %s · 总计 %s', 'Силы врага: %s за пулл · всего %s'),
    'cf_label': ('Моби, потрібні для ключа', 'Mobs needed for the key', 'Für den Schlüssel nötige Gegner', 'Mob necessari per la chiave', 'Monstres requis pour la clé', '钥石所需小怪', 'Мобы, нужные для ключа'),
    'cf_of': ('зі 100%', 'of 100%', 'von 100%', 'su 100%', 'sur 100%', '/ 100%', 'из 100%'),
    'cf_pull': ('Цей пул уже додав', 'This pull has added', 'Dieser Pull hat beigetragen', 'Questo pull ha aggiunto', 'Ce pull a ajouté', '本波已贡献', 'Этот пулл уже добавил'),
    'packs_t': ('Паки в цьому пулі', 'Packs in this pull', 'Gruppen in diesem Pull', 'Gruppi in questo pull', 'Packs dans ce pull', '本波包含的小怪组', 'Паки в этом пулле'),
    'pack_row': ('Пак %d · з %s: %s мобів для ключа', 'Pack %d · from %s: %s of the mobs needed', 'Gruppe %d · ab %s: %s der nötigen Gegner', 'Gruppo %d · da %s: %s dei mob necessari', 'Pack %d · à partir de %s : %s des monstres requis', '第 %d 组 · 自 %s：所需小怪 %s', 'Пак %d · с %s: %s мобов для ключа'),
    'route_packs': ('паків у пулі: %d', 'packs in this pull: %d', 'Gruppen im Pull: %d', 'gruppi nel pull: %d', 'packs dans le pull : %d', '本波小怪组：%d', 'паков в пулле: %d'),
    'sum_pull_why': ('З чого складається підсумок', 'What the total is made of', 'Woraus sich die Summe ergibt', 'Da cosa è composto il totale', 'De quoi se compose le total', '合计由什么组成', 'Из чего складывается итог'),
    'sum_pull_total': ('Підсумок пулу', 'Pull total', 'Pull-Summe', 'Totale del pull', 'Total du pull', '本波合计', 'Итог пулла'),
    'sum_pulls_t': ('Пули', 'Pulls', 'Pulls', 'Pull', 'Pulls', '各波', 'Пуллы'),
    'th_n': ('№', '#', '#', 'N.', 'N°', '#', '№'),
    'th_pull': ('Пул', 'Pull', 'Pull', 'Pull', 'Pull', '波次', 'Пулл'),
    'th_dur': ('Тривалість', 'Duration', 'Dauer', 'Durata', 'Durée', '时长', 'Длительность'),
    'th_pts': ('Бали', 'Points', 'Punkte', 'Punti', 'Points', '分数', 'Баллы'),
    'th_note': ('Головне зауваження', 'Main note', 'Wichtigster Hinweis', 'Nota principale', 'Remarque principale', '主要问题', 'Главное замечание'),
    'sum_fix': ('Що виправити в наступному ключі', 'What to fix in the next key', 'Was im nächsten Schlüssel verbessern', 'Cosa correggere nella prossima chiave', 'Quoi corriger à la prochaine clé', '下个钥石要改进的', 'Что исправить в следующем ключе'),
    'sum_fix_line': ('%s: повторів %d, коштувало %d балів. %s', '%s: %d times, cost %d points. %s', '%s: %d Mal, kostete %d Punkte. %s', '%s: %d volte, è costato %d punti. %s', '%s : %d fois, a coûté %d points. %s', '%s：%d 次，扣 %d 分。%s', '%s: повторов %d, стоило %d баллов. %s'),
    'sum_gear_t': ('Екіпірування', 'Gear', 'Ausrüstung', 'Equipaggiamento', 'Équipement', '装备', 'Экипировка'),
    'sum_back2': ('До пулів', 'Back to pulls', 'Zurück zu den Pulls', 'Torna ai pull', 'Retour aux pulls', '返回各波', 'К пуллам'),
    'sum_legend': ('Коло: треш · Квадрат: бос · Блакитний: пул у плюс · Рожевий: пул у мінус · Пунктир: шлях групи · Світіння: відкритий пул', 'Circle: trash · Square: boss · Blue: pull in plus · Pink: pull in minus · Dashed: group path · Glow: open pull', 'Kreis: Trash · Quadrat: Boss · Blau: Pull im Plus · Rosa: Pull im Minus · Gestrichelt: Gruppenweg · Leuchten: offener Pull', 'Cerchio: trash · Quadrato: boss · Blu: pull in positivo · Rosa: pull in negativo · Tratteggio: percorso · Bagliore: pull aperto', 'Cercle : trash · Carré : boss · Bleu : pull positif · Rose : pull négatif · Pointillés : trajet · Halo : pull ouvert', '圆：小怪 · 方：首领 · 蓝：加分波 · 粉：扣分波 · 虚线：路线 · 发光：当前波', 'Круг: треш · Квадрат: босс · Голубой: пулл в плюс · Розовый: пулл в минус · Пунктир: путь группы · Свечение: открытый пулл'),
    'x_what': ('Що це', 'What it is', 'Was es ist', 'Cos’è', 'Ce que c’est', '这是什么', 'Что это'),
    'x_how': ('Як працює', 'How it works', 'Wie es funktioniert', 'Come funziona', 'Comment ça marche', '如何运作', 'Как работает'),
    'x_do': ('Що треба було зробити', 'What should have happened', 'Was zu tun war', 'Cosa andava fatto', 'Ce qu’il fallait faire', '应该怎么做', 'Что нужно было сделать'),
    'x_tools': ('Чим міг %s', 'What %s had for it', 'Was %s dafür hatte', 'Cosa aveva %s', 'Ce que %s avait', '%s 可以用什么', 'Чем мог %s'),
    'x_tal': ('Твій талант', 'Your talent', 'Dein Talent', 'Il tuo talento', 'Ton talent', '你的天赋', 'Твой талант'),
    'x_gave': ('Що це дало в ключі', 'What it did in this key', 'Was es in diesem Schlüssel brachte', 'Cosa ha dato in questa chiave', 'Ce que ça a donné dans cette clé', '在本次钥石中的作用', 'Что это дало в ключе'),
    'x_alt': ('Якби талант був інший', 'If the talent were different', 'Wenn das Talent anders wäre', 'Se il talento fosse diverso', 'Si le talent était différent', '如果换个天赋', 'Если бы талант был другой'),
    'x_do_kick': ('Цей каст треба збивати. Якщо переривання готове, тисни його, щойно ворог почав каст.', 'This cast should be interrupted. If your interrupt is ready, press it as soon as the enemy starts casting.', 'Dieser Zauber sollte unterbrochen werden. Ist deine Unterbrechung bereit, drück sie, sobald der Gegner zaubert.', 'Questo lancio va interrotto. Se l’interruzione è pronta, usala appena il nemico inizia.', 'Ce sort doit être interrompu. Si ton interruption est prête, utilise-la dès que l’ennemi commence.', '这个读条需要打断。打断就绪时，敌人一读条就按。', 'Этот каст нужно сбивать. Если прерывание готово, жми его, как только враг начал каст.'),
    'x_do_avoid': ('Від цього ухиляються: вийди з зони або відійди до того, як удар прийде.', 'This is avoidable: step out of the area or move away before it lands.', 'Das ist vermeidbar: Verlass die Zone oder geh weg, bevor es trifft.', 'È evitabile: esci dall’area o spostati prima che colpisca.', 'C’est évitable : sors de la zone ou éloigne-toi avant l’impact.', '这是可躲避的：在命中前离开区域。', 'От этого уклоняются: выйди из зоны или отойди до того, как удар придёт.'),
    'x_do_cc': ('Цю здібність зупиняють контролем: оглушення, страх, відкидання.', 'This ability is stopped with crowd control: stun, fear, knockback.', 'Diese Fähigkeit stoppt man mit Kontrolle: Betäubung, Furcht, Rückstoß.', 'Questa abilità si ferma con il controllo: stordimento, paura, respinta.', 'Cette capacité s’arrête avec un contrôle : étourdissement, peur, repoussement.', '这个技能要用控制打断：昏迷、恐惧、击退。', 'Эту способность останавливают контролем: оглушение, страх, отбрасывание.'),
    'x_good': ('Так і треба.', 'That’s exactly right.', 'Genau richtig.', 'Esattamente così.', 'C’est exactement ça.', '做得对。', 'Так и надо.'),
    'x_used': ('Натиснуто за ключ: %d. Було готове до %d смертей із %d.', 'Pressed %d times in the key. It was ready for %d of %d deaths.', '%d Mal im Schlüssel gedrückt. Bei %d von %d Toden war es bereit.', 'Premuto %d volte nella chiave. Era pronto per %d morti su %d.', 'Utilisé %d fois dans la clé. Il était prêt pour %d morts sur %d.', '本次钥石按了 %d 次。%d 次死亡中有 %d 次它是就绪的。', 'Нажато за ключ: %d. Было готово к %d смертям из %d.'),
    'x_used2': ('Натиснуто за ключ: %d.', 'Pressed %d times in the key.', '%d Mal im Schlüssel gedrückt.', 'Premuto %d volte nella chiave.', 'Utilisé %d fois dans la clé.', '本次钥石按了 %d 次。', 'Нажато за ключ: %d.'),
    'x_loading': ('Завантажую опис з Wowhead…', 'Loading the description from Wowhead…', 'Beschreibung wird von Wowhead geladen…', 'Carico la descrizione da Wowhead…', 'Chargement de la description depuis Wowhead…', '正在从 Wowhead 加载说明…', 'Загружаю описание с Wowhead…'),
    'x_nodesc': ('Опис недоступний: немає зв’язку з Wowhead.', 'Description unavailable: no connection to Wowhead.', 'Beschreibung nicht verfügbar: keine Verbindung zu Wowhead.', 'Descrizione non disponibile: nessuna connessione a Wowhead.', 'Description indisponible : pas de connexion à Wowhead.', '无法获取说明：无法连接 Wowhead。', 'Описание недоступно: нет связи с Wowhead.'),
    'x_notal': ('Серед взятих талантів пов’язаних не знайшлося.', 'No related talents among the ones taken.', 'Keine passenden Talente unter den gewählten.', 'Nessun talento collegato tra quelli scelti.', 'Aucun talent lié parmi ceux choisis.', '已选天赋中没有相关天赋。', 'Среди взятых талантов связанных не нашлось.'),
    'x_choice': ('Замість «%s» у цьому вузлі можна взяти «%s»: %s', 'Instead of “%s” this node offers “%s”: %s', 'Statt „%s“ bietet dieser Knoten „%s“: %s', 'Invece di «%s» questo nodo offre «%s»: %s', 'À la place de « %s », ce nœud propose « %s » : %s', '这个节点可以用「%s」换成「%s」：%s', 'Вместо «%s» в этом узле можно взять «%s»: %s'),
    'x_nochoice': ('У цьому вузлі немає вибору між талантами.', 'This node has no talent choice.', 'Dieser Knoten bietet keine Wahl.', 'Questo nodo non offre scelta.', 'Ce nœud n’offre pas de choix.', '这个节点没有可选天赋。', 'В этом узле нет выбора между талантами.'),
    'x_kick': ('%s, відкат %d с', '%s, %d s cooldown', '%s, %d s Abklingzeit', '%s, ricarica %d s', '%s, recharge %d s', '%s，冷却 %d 秒', '%s, откат %d с'),
    'x_none': ('У цьому ключі такого не помічено.', 'Nothing like that was seen in this key.', 'In diesem Schlüssel nicht gesehen.', 'Niente del genere in questa chiave.', 'Rien de tel dans cette clé.', '本次钥石中没有发现。', 'В этом ключе такого не замечено.'),
    'cmp_btn': ('Порівняти з минулим ключем', 'Compare with the previous key', 'Mit dem letzten Schlüssel vergleichen', 'Confronta con la chiave precedente', 'Comparer avec la clé précédente', '与上一个钥石对比', 'Сравнить с прошлым ключом'),
    'cmp_hide': ('Сховати порівняння', 'Hide comparison', 'Vergleich ausblenden', 'Nascondi confronto', 'Masquer la comparaison', '隐藏对比', 'Скрыть сравнение'),
    'cmp_title': ('Порівняння з %s +%s, %s', 'Compared with %s +%s, %s', 'Vergleich mit %s +%s, %s', 'Confronto con %s +%s, %s', 'Comparaison avec %s +%s, %s', '对比 %s +%s，%s', 'Сравнение с %s +%s, %s'),
    'cmp_none': ('Минулих ключів у цьому підземеллі для цього гравця ще немає.', 'No previous keys in this dungeon for this player yet.', 'Noch keine früheren Schlüssel in diesem Dungeon für diesen Spieler.', 'Ancora nessuna chiave precedente in questo dungeon per questo giocatore.', 'Pas encore de clé précédente dans ce donjon pour ce joueur.', '这个玩家在此地下城还没有之前的钥石。', 'Прошлых ключей в этом подземелье у этого игрока ещё нет.'),
    'cmp_same': ('той самий рівень', 'same level', 'gleiche Stufe', 'stesso livello', 'même niveau', '同等级', 'тот же уровень'),
    'cmp_other': ('інший рівень, такого самого ще не було', 'different level, no key of the same level yet', 'andere Stufe, gleiche gab es noch nicht', 'livello diverso, nessuno dello stesso livello', 'autre niveau, aucun du même niveau', '不同等级，还没有同等级的', 'другой уровень, такого же ещё не было'),
    'cmp_up': ('Гравець росте', 'The player is improving', 'Der Spieler wird besser', 'Il giocatore migliora', 'Le joueur progresse', '玩家在进步', 'Игрок растёт'),
    'cmp_flat': ('Гравець стоїть на місці', 'The player is stagnating', 'Der Spieler stagniert', 'Il giocatore è fermo', 'Le joueur stagne', '玩家停滞不前', 'Игрок стоит на месте'),
    'cmp_down': ('Гравець просів', 'The player got worse', 'Der Spieler ist schlechter geworden', 'Il giocatore è peggiorato', 'Le joueur a régressé', '玩家退步了', 'Игрок просел'),
    'cmp_score': ('Живий лог ключа: було %s, стало %s', 'Live key parse: was %s, now %s', 'Live-Parse: vorher %s, jetzt %s', 'Parse live: prima %s, ora %s', 'Parse en direct : avant %s, maintenant %s', '钥石实时评分：之前 %s，现在 %s', 'Живой лог ключа: было %s, стало %s'),
    'cmp_cat': ('%s: було %d, стало %d', '%s: was %d, now %d', '%s: vorher %d, jetzt %d', '%s: prima %d, ora %d', '%s : avant %d, maintenant %d', '%s：之前 %d，现在 %d', '%s: было %d, стало %d'),
    'cmp_repeat': ('Повторюється', 'Repeating', 'Wiederholt sich', 'Si ripete', 'Se répète', '重复出现', 'Повторяется'),
    'cmp_fixed': ('Виправлено', 'Fixed', 'Behoben', 'Corretto', 'Corrigé', '已改正', 'Исправлено'),
    'cmp_new': ('Нове', 'New', 'Neu', 'Nuovo', 'Nouveau', '新出现', 'Новое'),
    'cmp_kind': ('%s: було −%d, стало −%d', '%s: was −%d, now −%d', '%s: vorher −%d, jetzt −%d', '%s: prima −%d, ora −%d', '%s : avant −%d, maintenant −%d', '%s：之前 −%d，现在 −%d', '%s: было −%d, стало −%d'),
    'btn_feed': ('Детальна стрічка пулу', 'Detailed pull feed', 'Detaillierter Pull-Verlauf', 'Registro dettagliato del pull', 'Journal détaillé du pull', '查看本波详细记录', 'Подробная лента пулла'),
    'btn_back': ('До підсумків пулу', 'Back to pull summary', 'Zur Pull-Übersicht', 'Torna al riepilogo del pull', 'Retour au résumé du pull', '返回本波总结', 'К итогам пулла'),
    'm_dir': ('Папка логів…', 'Logs folder…', 'Log-Ordner…', 'Cartella dei log…', 'Dossier des journaux…', '日志文件夹…', 'Папка логов…'),
    'm_file': ('Розібрати файл повністю…', 'Analyse a whole file…', 'Ganze Datei auswerten…', 'Analizza un file intero…', 'Analyser un fichier entier…', '解析整个文件…', 'Разобрать файл целиком…'),
    'm_lang': ('Мова', 'Language', 'Sprache', 'Lingua', 'Langue', '语言', 'Язык'),
    'm_close': ('Закрити', 'Close', 'Schließen', 'Chiudi', 'Fermer', '关闭', 'Закрыть'),
    'dlg_dir': ('Папка World of Warcraft/_retail_/Logs', 'World of Warcraft/_retail_/Logs folder', 'Ordner World of Warcraft/_retail_/Logs', 'Cartella World of Warcraft/_retail_/Logs', 'Dossier World of Warcraft/_retail_/Logs', 'World of Warcraft/_retail_/Logs 文件夹', 'Папка World of Warcraft/_retail_/Logs'),
    'bag_other_none': ('Сумки не видно: у гравця немає M+ Coach або ще не було /reload', 'Bags not visible: the player has no M+ Coach or there was no /reload yet', 'Taschen nicht sichtbar: kein M+ Coach beim Spieler oder noch kein /reload', 'Borse non visibili: il giocatore non ha M+ Coach o manca un /reload', 'Sacs invisibles : pas de M+ Coach chez ce joueur ou pas encore de /reload', '看不到背包：该玩家没有 M+ Coach，或尚未 /reload', 'Сумки не видно: у игрока нет M+ Coach или ещё не было /reload'),
    'upd_new': ('Вийшла версія %s', 'Version %s is out', 'Version %s ist da', 'È uscita la versione %s', 'La version %s est sortie', '新版本 %s 已发布', 'Вышла версия %s'),
    'upd_get': ('Завантажити', 'Download', 'Herunterladen', 'Scarica', 'Télécharger', '下载', 'Скачать'),
    'up_auto': ('Запускати Warcraft Logs Uploader', 'Start Warcraft Logs Uploader', 'Warcraft Logs Uploader starten', 'Avvia Warcraft Logs Uploader', 'Lancer Warcraft Logs Uploader', '启动 Warcraft Logs Uploader', 'Запускать Warcraft Logs Uploader'),
    'up_pick': ('Вказати Uploader…', 'Choose Uploader…', 'Uploader auswählen…', 'Scegli Uploader…', 'Choisir Uploader…', '选择 Uploader…', 'Указать Uploader…'),
    'up_running': ('Uploader працює', 'Uploader is running', 'Uploader läuft', 'Uploader in esecuzione', 'Uploader lancé', 'Uploader 正在运行', 'Uploader работает'),
    'up_started': ('Uploader запущено', 'Uploader started', 'Uploader gestartet', 'Uploader avviato', 'Uploader démarré', 'Uploader 已启动', 'Uploader запущен'),
    'up_missing': ('Uploader не знайдено: встанови його з warcraftlogs.com або вкажи шлях', 'Uploader not found: install it from warcraftlogs.com or choose its path', 'Uploader nicht gefunden: von warcraftlogs.com installieren oder Pfad wählen', 'Uploader non trovato: installalo da warcraftlogs.com o scegli il percorso', 'Uploader introuvable : installe-le depuis warcraftlogs.com ou choisis son chemin', '未找到 Uploader：请从 warcraftlogs.com 安装或选择路径', 'Uploader не найден: установи его с warcraftlogs.com или укажи путь'),
    'up_off': ('Автозапуск Uploader вимкнено', 'Uploader autostart is off', 'Uploader-Autostart aus', 'Avvio automatico di Uploader disattivato', 'Démarrage auto d’Uploader désactivé', 'Uploader 自动启动已关闭', 'Автозапуск Uploader выключен'),
    'dlg_up': ('Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe', 'Warcraft Logs Uploader.exe'),
    'dlg_file': ('Файл WoWCombatLog', 'WoWCombatLog file', 'WoWCombatLog-Datei', 'File WoWCombatLog', 'Fichier WoWCombatLog', 'WoWCombatLog 文件', 'Файл WoWCombatLog'),
    'gear': ('Екіпірування', 'Gear', 'Ausrüstung', 'Equipaggiamento', 'Équipement', '装备', 'Экипировка'),
    'gear_ilvl': ('рівень предметів %d', 'item level %d', 'Gegenstandsstufe %d', 'livello oggetti %d', "niveau d'objet %d", '装等 %d', 'уровень предметов %d'),
    'gear_ench': ('Немає зачарування: %s', 'Missing enchant: %s', 'Verzauberung fehlt: %s', 'Incantamento mancante: %s', 'Enchantement manquant : %s', '缺少附魔：%s', 'Нет зачарования: %s'),
    'gear_gem': ('Порожні гнізда: %s', 'Empty sockets: %s', 'Leere Sockel: %s', 'Incavi vuoti: %s', 'Châsses vides : %s', '空插槽：%s', 'Пустые гнёзда: %s'),
    'ench_low': ('%s: «%s» нижчої якості (ранг 1), ранг 2 сильніший', '%s: “%s” is the lower quality (rank 1), rank 2 is stronger', '%s: „%s“ in niedriger Qualität (Rang 1), Rang 2 ist stärker', '%s: «%s» di qualità inferiore (grado 1), il grado 2 è più forte', '%s : « %s » de qualité inférieure (rang 1), le rang 2 est plus fort', '%s：「%s」品质较低（1级），2级更强', '%s: «%s» низкого качества (ранг 1), ранг 2 сильнее'),
    'ench_rare': ('%s: «%s» бере %d%% сильних гравців цього спеку, частіше беруть «%s» (%d%%)', '%s: “%s” is used by %d%% of top players of this spec, “%s” is more common (%d%%)', '%s: „%s“ nutzen %d%% der starken Spieler dieser Spezialisierung, häufiger ist „%s“ (%d%%)', '%s: «%s» lo usa il %d%% dei migliori giocatori di questa specializzazione, più comune «%s» (%d%%)', '%s : « %s » est pris par %d%% des meilleurs joueurs de cette spé, « %s » est plus courant (%d%%)', '%s：「%s」只有 %d%% 的高手使用，更常见的是「%s」（%d%%）', '%s: «%s» берут %d%% сильных игроков этого спека, чаще берут «%s» (%d%%)'),
    'gem_no_epic': ('Немає епічного каменя: %s бере %d%% сильних гравців', 'No epic gem: %s is used by %d%% of top players', 'Kein epischer Edelstein: %s nutzen %d%% der starken Spieler', 'Nessuna gemma epica: %s la usa il %d%% dei migliori giocatori', 'Pas de gemme épique : %s est prise par %d%% des meilleurs joueurs', '没有史诗宝石：%d%% 的高手使用 %s', 'Нет эпического камня: %s берут %d%% сильных игроков'),
    'gem_low': ('Камінь «%s» нижчої якості (ранг 1)', 'Gem “%s” is the lower quality (rank 1)', 'Edelstein „%s“ in niedriger Qualität (Rang 1)', 'Gemma «%s» di qualità inferiore (grado 1)', 'Gemme « %s » de qualité inférieure (rang 1)', '宝石「%s」品质较低（1级）', 'Камень «%s» низкого качества (ранг 1)'),
    'gem_rare': ('Камінь «%s» рідко беруть, найчастіше «%s» (%d%%)', 'Gem “%s” is rarely used, the most common is “%s” (%d%%)', 'Edelstein „%s“ ist selten, am häufigsten „%s“ (%d%%)', 'Gemma «%s» poco usata, la più comune è «%s» (%d%%)', 'Gemme « %s » rarement prise, la plus courante est « %s » (%d%%)', '宝石「%s」很少有人用，最常见的是「%s」（%d%%）', 'Камень «%s» берут редко, чаще всего «%s» (%d%%)'),
    'socket_add': ('%s: «%s» без гнізда, а цю річ носять %d%% сильних гравців спеку. Гніздо додає Miasmic Jewelbinder (6 Thalassian Token of Merit у Vaultkeeper Elysa)', '%s: “%s” has no socket, and %d%% of top players of this spec wear it. Add one with a Miasmic Jewelbinder (6 Thalassian Token of Merit from Vaultkeeper Elysa)', '%s: „%s“ hat keinen Sockel, %d%% der starken Spieler tragen es. Sockel mit Miasmic Jewelbinder hinzufügen (6 Thalassian Token of Merit bei Vaultkeeper Elysa)', '%s: «%s» senza incavo, e lo indossa il %d%% dei migliori giocatori. Aggiungilo con Miasmic Jewelbinder (6 Thalassian Token of Merit da Vaultkeeper Elysa)', '%s : « %s » sans châsse, et %d%% des meilleurs joueurs le portent. Ajoutez-en une avec Miasmic Jewelbinder (6 Thalassian Token of Merit chez Vaultkeeper Elysa)', '%s：「%s」没有插槽，%d%% 的高手穿这件。可用 Miasmic Jewelbinder 添加（在 Vaultkeeper Elysa 处 6 个 Thalassian Token of Merit）', '%s: «%s» без гнезда, а эту вещь носят %d%% сильных игроков спека. Гнездо добавляет Miasmic Jewelbinder (6 Thalassian Token of Merit у Vaultkeeper Elysa)'),
    'gear_ok': ('Зачарування і камені на місці.', 'Enchants and gems are in place.', 'Verzauberungen und Edelsteine sind vollständig.', 'Incantamenti e gemme sono a posto.', 'Enchantements et gemmes sont en place.', '附魔和宝石齐全。', 'Зачарования и камни на месте.'),
    'gear_trinkets': ('Аксесуари: %s', 'Trinkets: %s', 'Schmuckstücke: %s', 'Monili: %s', 'Bijoux : %s', '饰品：%s', 'Аксессуары: %s'),
    'gear_none': ('Дані про екіпірування з’являться на початку ключа або бою з босом.', 'Gear data appears at the start of a key or a boss fight.', 'Ausrüstungsdaten erscheinen zu Beginn eines Schlüssels oder Bosskampfs.', "I dati sull'equipaggiamento appaiono all'inizio di una chiave o di un boss.", "Les données d'équipement apparaissent au début d'une clé ou d'un boss.", '装备数据会在钥石或首领战开始时出现。', 'Данные об экипировке появятся в начале ключа или боя с боссом.'),
    'slot_4': ('груди', 'chest', 'Brust', 'torso', 'torse', '胸甲', 'грудь'),
    'slot_6': ('ноги', 'legs', 'Beine', 'gambe', 'jambes', '腿部', 'ноги'),
    'slot_7': ('ступні', 'boots', 'Stiefel', 'stivali', 'bottes', '靴子', 'обувь'),
    'slot_10': ('кільце 1', 'ring 1', 'Ring 1', 'anello 1', 'anneau 1', '戒指 1', 'кольцо 1'),
    'slot_11': ('кільце 2', 'ring 2', 'Ring 2', 'anello 2', 'anneau 2', '戒指 2', 'кольцо 2'),
    'slot_15': ('зброя', 'weapon', 'Waffe', 'arma', 'arme', '武器', 'оружие'),
    'slot_0': ('голова', 'head', 'Kopf', 'testa', 'tête', '头部', 'голова'),
    'slot_2': ('плечі', 'shoulders', 'Schultern', 'spalle', 'épaules', '肩部', 'плечи'),
    'slot_5': ('пояс', 'waist', 'Taille', 'cintura', 'taille', '腰带', 'пояс'),
    'slot_8': ('зап’ястя', 'wrists', 'Handgelenke', 'polsi', 'poignets', '护腕', 'запястья'),
    'slot_9': ('кисті', 'hands', 'Hände', 'mani', 'mains', '手套', 'кисти рук'),
    'slot_12': ('аксесуар 1', 'trinket 1', 'Schmuck 1', 'monile 1', 'bijou 1', '饰品 1', 'аксессуар 1'),
    'slot_13': ('аксесуар 2', 'trinket 2', 'Schmuck 2', 'monile 2', 'bijou 2', '饰品 2', 'аксессуар 2'),
    'slot_14': ('плащ', 'back', 'Rücken', 'mantello', 'dos', '披风', 'плащ'),
    'slot_16': ('ліва рука', 'off hand', 'Nebenhand', 'mano secondaria', 'main gauche', '副手', 'левая рука'),
    'swap_key': ('Заміна перед ключем, %s: %s → %s', 'Swapped before the key, %s: %s → %s', 'Vor dem Schlüssel gewechselt, %s: %s → %s', 'Cambiato prima della chiave, %s: %s → %s', 'Changé avant la clé, %s : %s → %s', '钥石前更换 %s：%s → %s', 'Замена перед ключом, %s: %s → %s'),
    'swap_boss': ('Заміна посеред ключа, перед «%s» (хтось виходив з підземелля), %s: %s → %s', 'Swapped mid-key, before “%s” (someone left the dungeon), %s: %s → %s', 'Mitten im Schlüssel gewechselt, vor „%s“ (jemand hat den Dungeon verlassen), %s: %s → %s', 'Cambiato a metà chiave, prima di «%s» (qualcuno è uscito dal dungeon), %s: %s → %s', 'Changé en pleine clé, avant « %s » (quelqu’un a quitté le donjon), %s : %s → %s', '钥石中途在「%s」前更换（有人离开了地下城）%s：%s → %s', 'Замена посреди ключа, перед «%s» (кто-то выходил из подземелья), %s: %s → %s'),
    'slot_1': ('шия', 'neck', 'Hals', 'collo', 'cou', '项链', 'шея'),
    'bag_trinkets': ('Аксесуари в сумках: %s', 'Trinkets in bags: %s', 'Schmuckstücke in den Taschen: %s', 'Monili nelle borse: %s', 'Bijoux dans les sacs : %s', '背包中的饰品：%s', 'Аксессуары в сумках: %s'),
    'bag_better': ('У сумках є аксесуар вищого рівня: %s', 'A higher item level trinket is in your bags: %s', 'In den Taschen liegt ein Schmuckstück mit höherer Stufe: %s', 'Nelle borse c’è un monile di livello più alto: %s', 'Un bijou de niveau supérieur est dans tes sacs : %s', '背包里有更高装等的饰品：%s', 'В сумках есть аксессуар выше уровнем: %s'),
    'bag_none': ('Вміст сумок з’явиться після /reload у грі з увімкненим аддоном M+ Coach.', 'Bag contents appear after /reload in game with the M+ Coach addon enabled.', 'Der Tascheninhalt erscheint nach /reload im Spiel mit aktiviertem M+ Coach-Addon.', 'Il contenuto delle borse appare dopo /reload in gioco con l’addon M+ Coach attivo.', 'Le contenu des sacs apparaît après /reload en jeu avec l’addon M+ Coach activé.', '启用 M+ Coach 插件并在游戏中 /reload 后显示背包内容。', 'Содержимое сумок появится после /reload в игре с включённым аддоном M+ Coach.'),
    'th_bg': ('Колір фону', 'Background colour', 'Hintergrundfarbe', 'Colore dello sfondo', 'Couleur du fond', '背景颜色', 'Цвет фона'),
    'th_btn': ('Колір кнопок', 'Button colour', 'Farbe der Schaltflächen', 'Colore dei pulsanti', 'Couleur des boutons', '按钮颜色', 'Цвет кнопок'),
    'th_font': ('Шрифт', 'Font', 'Schriftart', 'Carattere', 'Police', '字体', 'Шрифт'),
    'th_reset': ('Скинути оформлення', 'Reset appearance', 'Darstellung zurücksetzen', 'Ripristina aspetto', 'Réinitialiser l’apparence', '恢复默认外观', 'Сбросить оформление'),
    'deaths': ('Смерті та вайпи', 'Deaths and wipes', 'Tode und Wipes', 'Morti e wipe', 'Morts et wipes', '死亡与团灭', 'Смерти и вайпы'),
    'wipe': ('Вайп: усе почалося зі смерті %s на %s', 'Wipe: it started with %s dying at %s', 'Wipe: Er begann mit dem Tod von %s bei %s', 'Wipe: è iniziato con la morte di %s a %s', 'Wipe : tout a commencé par la mort de %s à %s', '团灭：始于 %s 在 %s 的死亡', 'Вайп: всё началось со смерти %s на %s'),
    'd_cause': ('Імовірна причина: %s', 'Likely cause: %s', 'Wahrscheinliche Ursache: %s', 'Causa probabile: %s', 'Cause probable : %s', '可能原因：%s', 'Вероятная причина: %s'),
    'd_resp': ('Зона відповідальності: %s', 'Who should look at it: %s', 'Zuständig: %s', 'Chi deve guardarci: %s', 'À regarder par : %s', '相关责任：%s', 'Зона ответственности: %s'),
    'd_hits': ('Останні удари', 'Last hits taken', 'Letzte Treffer', 'Ultimi colpi subiti', 'Derniers coups reçus', '最后承受的伤害', 'Последние удары'),
    'd_nohits': ('У лозі немає шкоди за останні секунди перед смертю.', 'The log has no damage in the seconds before the death.', 'Im Log steht kein Schaden in den Sekunden vor dem Tod.', 'Nel log non ci sono danni nei secondi prima della morte.', "Le journal ne contient aucun dégât dans les secondes précédant la mort.", '日志中死亡前几秒没有伤害记录。', 'В логе нет урона за последние секунды перед смертью.'),
    'd_group': ('Що натискала група за 15 с до смерті', 'What the group pressed in the 15 s before the death', 'Was die Gruppe in den 15 s vor dem Tod gedrückt hat', 'Cosa ha premuto il gruppo nei 15 s prima della morte', 'Ce que le groupe a utilisé dans les 15 s avant la mort', '死亡前 15 秒队伍使用的技能', 'Что нажимала группа за 15 с до смерти'),
    'd_nothing': ('нічого із захисту, контролю та переривань', 'nothing defensive, no crowd control or interrupts', 'keine Defensive, keine Kontrolle, keine Unterbrechung', 'nessun difensivo, controllo o interruzione', 'aucun défensif, contrôle ni interruption', '没有使用减伤、控制或打断', 'ничего из защиты, контроля и прерываний'),
    'avoid': ('Влучання в те, від чого ухиляються: %d (%s)', 'Hit by avoidable abilities: %d (%s)', 'Von vermeidbaren Fähigkeiten getroffen: %d (%s)', 'Colpito da abilità evitabili: %d (%s)', 'Touché par des capacités évitables : %d (%s)', '被可躲避技能命中：%d（%s）', 'Попадания в то, от чего уклоняются: %d (%s)'),
    'tip_avoid': ('Стеж за землею і фронталями: ці удари можна уникнути.', 'Watch the ground and frontals: these hits can be avoided.', 'Achte auf den Boden und Frontalangriffe: Diese Treffer sind vermeidbar.', 'Guarda il terreno e gli attacchi frontali: questi colpi si possono evitare.', 'Surveille le sol et les frontaux : ces coups sont évitables.', '注意地面和正面技能：这些伤害可以躲开。', 'Следи за землёй и фронталами: эти удары можно избежать.'),
    'f_avoid': ('Влучання в «%s»: від цього ухиляються', 'Hit by “%s”: this can be avoided', 'Von „%s“ getroffen: vermeidbar', 'Colpito da «%s»: si può evitare', 'Touché par « %s » : évitable', '被「%s」命中：可以躲开', 'Попадание в «%s»: от этого уклоняются'),
    'f_cc': ('Пройшов «%s»: його зупиняють контролем', '“%s” went through: stop it with crowd control', '„%s“ kam durch: mit Kontrolle stoppen', '«%s» è passato: va fermato con il controllo', '« %s » est passé : à arrêter avec un contrôle', '「%s」读条完成：应该用控制打断', 'Прошёл «%s»: его останавливают контролем'),
    'c_dispel': ('висіло «%s», його треба зняти; могли: %s', '“%s” was on the player and should be dispelled; could: %s', '„%s“ lag auf dem Spieler und muss gebannt werden; konnten: %s', '«%s» era sul giocatore e va dissolto; potevano: %s', '« %s » était sur le joueur et doit être dissipé ; pouvaient : %s', '身上有「%s」，应驱散；可驱散者：%s', 'висело «%s», его нужно снимать; могли: %s'),
    'nobody': ('ніхто з цілителів', 'no healer', 'kein Heiler', 'nessun guaritore', 'aucun soigneur', '没有治疗', 'никто из лекарей'),
    'melee': ('удар у ближньому бою', 'melee hit', 'Nahkampftreffer', 'colpo in mischia', 'coup en mêlée', '近战攻击', 'удар в ближнем бою'),
    'c_kick': ('каст «%s» не збили, переривання було готове у: %s', '“%s” was not interrupted, interrupt was ready for: %s', '„%s“ wurde nicht unterbrochen, Unterbrechung bereit bei: %s', '«%s» non è stato interrotto, interruzione pronta per: %s', '« %s » n’a pas été interrompu, interruption disponible pour : %s', '「%s」未被打断，打断就绪的玩家：%s', 'каст «%s» не сбили, прерывание было готово у: %s'),
    'c_kick0': ('каст «%s» пройшов, готових переривань не було', '“%s” went through and no interrupt was ready', '„%s“ kam durch, keine Unterbrechung war bereit', '«%s» è passato e nessuna interruzione era pronta', '« %s » est passé et aucune interruption n’était disponible', '「%s」读条完成，当时没有可用的打断', 'каст «%s» прошёл, готовых прерываний не было'),
    'c_aggro': ('моби били не танка: %d ударів за останні секунди', 'mobs were hitting a non-tank: %d melee hits in the last seconds', 'Gegner schlugen auf einen Nicht-Tank: %d Nahkampftreffer in den letzten Sekunden', 'i nemici colpivano un non-tank: %d colpi in mischia negli ultimi secondi', 'les ennemis frappaient un non-tank : %d coups en mêlée dans les dernières secondes', '小怪在打非坦克：最后几秒 %d 次近战', 'мобы били не танка: %d ударов за последние секунды'),
    'c_def': ('не натиснуто готовий захист: %s', 'a ready defensive was not used: %s', 'bereite Defensivfähigkeit nicht genutzt: %s', 'difensivo pronto non usato: %s', 'défensif disponible non utilisé : %s', '就绪的减伤未使用：%s', 'не нажата готовая защита: %s'),
    'c_mit': ('активний захист танка не був активний', 'the tank’s active mitigation was down', 'die aktive Schadensminderung des Tanks war nicht aktiv', 'la mitigazione attiva del tank non era attiva', 'la mitigation active du tank n’était pas active', '坦克的主动减伤不在身上', 'активная защита танка не была активна'),
    'c_heal': ('не було лікування %d с', 'no healing received for %d s', '%d s lang keine Heilung erhalten', 'nessuna cura ricevuta per %d s', 'aucun soin reçu pendant %d s', '%d 秒没有受到治疗', 'не было лечения %d с'),
    'c_burst': ('велика шкода за короткий час: %s за %d с', 'heavy damage in a short time: %s in %d s', 'hoher Schaden in kurzer Zeit: %s in %d s', 'danno elevato in poco tempo: %s in %d s', 'gros dégâts en peu de temps : %s en %d s', '短时间内承受大量伤害：%s（%d 秒内）', 'большой урон за короткое время: %s за %d с'),
    'wcl_title': ('Лог Warcraft Logs', 'Warcraft Logs parse', 'Warcraft-Logs-Parse', 'Parse di Warcraft Logs', 'Parse Warcraft Logs', 'Warcraft Logs 评分', 'Лог Warcraft Logs'),
    'wcl_fc_wcl': ('прогноз за рейтингами Warcraft Logs', 'forecast from Warcraft Logs rankings', 'Prognose aus Warcraft-Logs-Ranglisten', 'previsione dalle classifiche di Warcraft Logs', 'prévision d’après les classements Warcraft Logs', '根据 Warcraft Logs 排名预测', 'прогноз по рейтингам Warcraft Logs'),
    'wcl_fc_own': ('прогноз за твоїми минулими ключами', 'forecast from your previous keys', 'Prognose aus deinen früheren Schlüsseln', 'previsione dalle tue chiavi precedenti', 'prévision d’après tes clés précédentes', '根据你之前的钥石预测', 'прогноз по твоим прошлым ключам'),
    'wcl_forecast': ('прогноз %d', 'forecast %d', 'Prognose %d', 'previsione %d', 'prévision %d', '预测 %d', 'прогноз %d'),
    'wcl_wait': ('з’явиться після завантаження звіту', 'appears after the report is uploaded', 'erscheint nach dem Hochladen des Berichts', 'appare dopo il caricamento del report', 'apparaît après l’envoi du rapport', '上传报告后显示', 'появится после загрузки отчёта'),
    'wcl_setup': ('додай ключ API у меню ⋯', 'add an API key in the ⋯ menu', 'API-Schlüssel im Menü ⋯ eintragen', 'aggiungi una chiave API nel menu ⋯', 'ajoute une clé API dans le menu ⋯', '在 ⋯ 菜单中添加 API 密钥', 'добавь ключ API в меню ⋯'),
    'wcl_noreport': ('свіжого звіту не знайдено', 'no fresh report found', 'kein aktueller Bericht gefunden', 'nessun report recente trovato', 'aucun rapport récent trouvé', '未找到最新报告', 'свежий отчёт не найден'),
    'wcl_err': ('помилка Warcraft Logs: %s', 'Warcraft Logs error: %s', 'Warcraft-Logs-Fehler: %s', 'errore di Warcraft Logs: %s', 'erreur Warcraft Logs : %s', 'Warcraft Logs 错误：%s', 'ошибка Warcraft Logs: %s'),
    'wcl_open': ('Відкрити у Warcraft Logs', 'Open in Warcraft Logs', 'In Warcraft Logs öffnen', 'Apri in Warcraft Logs', 'Ouvrir dans Warcraft Logs', '在 Warcraft Logs 中打开', 'Открыть в Warcraft Logs'),
    'wa_open': ('Відкрити у WoWAnalyzer', 'Open in WoWAnalyzer', 'In WoWAnalyzer öffnen', 'Apri in WoWAnalyzer', 'Ouvrir dans WoWAnalyzer', '在 WoWAnalyzer 中打开', 'Открыть в WoWAnalyzer'),
    'wcl_id': ('Warcraft Logs: Client ID', 'Warcraft Logs: Client ID', 'Warcraft Logs: Client ID', 'Warcraft Logs: Client ID', 'Warcraft Logs : Client ID', 'Warcraft Logs：Client ID', 'Warcraft Logs: Client ID'),
    'wcl_secret': ('Warcraft Logs: Client Secret', 'Warcraft Logs: Client Secret', 'Warcraft Logs: Client Secret', 'Warcraft Logs: Client Secret', 'Warcraft Logs : Client Secret', 'Warcraft Logs：Client Secret', 'Warcraft Logs: Client Secret'),
    'wcl_region': ('Регіон', 'Region', 'Region', 'Regione', 'Région', '地区', 'Регион'),
    'wcl_save': ('Зберегти ключ', 'Save key', 'Schlüssel speichern', 'Salva chiave', 'Enregistrer la clé', '保存密钥', 'Сохранить ключ'),
    'route_title': ('Карта маршруту', 'Route map', 'Routenkarte', 'Mappa del percorso', 'Carte de l’itinéraire', '路线图', 'Карта маршрута'),
    'route_forces': ('моби для ключа: цей пул %s%% · всього %s%% зі 100%%', 'mobs for the key: this pull %s%% · total %s%% of 100%%', 'Gegner für den Schlüssel: dieser Pull %s%% · gesamt %s%% von 100%%', 'mob per la chiave: questo pull %s%% · totale %s%% su 100%%', 'monstres pour la clé : ce pull %s%% · total %s%% sur 100%%', '钥石所需小怪：本波 %s%% · 总计 %s%% / 100%%', 'мобы для ключа: этот пулл %s%% · всего %s%% из 100%%'),
    'read_err': ('Помилка читання: %s', 'Read error: %s', 'Lesefehler: %s', 'Errore di lettura: %s', 'Erreur de lecture : %s', '读取错误：%s', 'Ошибка чтения: %s'),
}
# Названия классов и спеков. Для английского, немецкого, итальянского, французского и китайского взяты по памяти
# из клиента игры, для украинского это собственный перевод. Спек «Пожиратель» новый, его переводы стоит сверить.
CLS_ORDER = ('dk', 'dh', 'dru', 'evo', 'hun', 'mag', 'mnk', 'pal', 'pri', 'rog', 'sha', 'wlk', 'war')
_LATIN = ('DK', 'DH', 'DR', 'EV', 'HU', 'MA', 'MO', 'PA', 'PR', 'RO', 'SH', 'WL', 'WR')
CLS_ABBR = {'uk': ('ЛС', 'МД', 'ДР', 'ПР', 'МС', 'МГ', 'МН', 'ПЛ', 'ЖР', 'РЗ', 'ШМ', 'ЧК', 'ВН'),
            'ru': ('РС', 'ОД', 'ДР', 'ПР', 'ОХ', 'МГ', 'МН', 'ПЛ', 'ЖР', 'РЗ', 'ШМ', 'ЧК', 'ВН'),
            'en': _LATIN, 'de': _LATIN, 'it': _LATIN, 'fr': _LATIN, 'zh': _LATIN}
CLS_NAMES = {
    'uk': ('Лицар смерті', 'Мисливець на демонів', 'Друїд', 'Пробуджувач', 'Мисливець', 'Маг', 'Монах', 'Паладин', 'Жрець', 'Розбійник', 'Шаман', 'Чорнокнижник', 'Воїн'),
    'en': ('Death Knight', 'Demon Hunter', 'Druid', 'Evoker', 'Hunter', 'Mage', 'Monk', 'Paladin', 'Priest', 'Rogue', 'Shaman', 'Warlock', 'Warrior'),
    'de': ('Todesritter', 'Dämonenjäger', 'Druide', 'Rufer', 'Jäger', 'Magier', 'Mönch', 'Paladin', 'Priester', 'Schurke', 'Schamane', 'Hexenmeister', 'Krieger'),
    'it': ('Cavaliere della Morte', 'Cacciatore di Demoni', 'Druido', 'Evocatore', 'Cacciatore', 'Mago', 'Monaco', 'Paladino', 'Sacerdote', 'Ladro', 'Sciamano', 'Stregone', 'Guerriero'),
    'fr': ('Chevalier de la mort', 'Chasseur de démons', 'Druide', 'Évocateur', 'Chasseur', 'Mage', 'Moine', 'Paladin', 'Prêtre', 'Voleur', 'Chaman', 'Démoniste', 'Guerrier'),
    'zh': ('死亡骑士', '恶魔猎手', '德鲁伊', '唤魔师', '猎人', '法师', '武僧', '圣骑士', '牧师', '潜行者', '萨满祭司', '术士', '战士'),
    'ru': ('Рыцарь смерти', 'Охотник на демонов', 'Друид', 'Пробудитель', 'Охотник', 'Маг', 'Монах', 'Паладин', 'Жрец', 'Разбойник', 'Шаман', 'Чернокнижник', 'Воин'),
}
SPEC_ORDER = (250, 251, 252, 577, 581, 1480, 102, 103, 104, 105, 1467, 1468, 1473, 253, 254, 255, 62, 63, 64, 268, 269, 270,
              65, 66, 70, 256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 267, 71, 72, 73)
SPEC_NAMES = {
    'uk': ('Кров', 'Лід', 'Нечестивість', 'Винищення', 'Помста', 'Пожирач', 'Баланс', 'Сила звіра', 'Страж', 'Зцілення', 'Спустошувач', 'Хранитель', 'Посилювач', 'Повелитель звірів', 'Стрільба', 'Виживання', 'Таємна магія', 'Вогонь', 'Лід', 'Хмелевар', 'Танцюючий з вітром', 'Ткач туманів', 'Світло', 'Захист', 'Відплата', 'Послух', 'Світло', 'Темрява', 'Ліквідація', 'Головоріз', 'Скритність', 'Стихії', 'Вдосконалення', 'Зцілення', 'Чаклунство', 'Демонологія', 'Руйнування', 'Зброя', 'Шаленство', 'Захист'),
    'en': ('Blood', 'Frost', 'Unholy', 'Havoc', 'Vengeance', 'Devourer', 'Balance', 'Feral', 'Guardian', 'Restoration', 'Devastation', 'Preservation', 'Augmentation', 'Beast Mastery', 'Marksmanship', 'Survival', 'Arcane', 'Fire', 'Frost', 'Brewmaster', 'Windwalker', 'Mistweaver', 'Holy', 'Protection', 'Retribution', 'Discipline', 'Holy', 'Shadow', 'Assassination', 'Outlaw', 'Subtlety', 'Elemental', 'Enhancement', 'Restoration', 'Affliction', 'Demonology', 'Destruction', 'Arms', 'Fury', 'Protection'),
    'de': ('Blut', 'Frost', 'Unheilig', 'Verwüstung', 'Rachsucht', 'Verschlinger', 'Gleichgewicht', 'Wildheit', 'Wächter', 'Wiederherstellung', 'Verheerung', 'Bewahrung', 'Verstärkung', 'Tierherrschaft', 'Treffsicherheit', 'Überleben', 'Arkan', 'Feuer', 'Frost', 'Braumeister', 'Windläufer', 'Nebelwirker', 'Heilig', 'Schutz', 'Vergeltung', 'Disziplin', 'Heilig', 'Schatten', 'Meucheln', 'Gesetzlosigkeit', 'Täuschung', 'Elementar', 'Verstärkung', 'Wiederherstellung', 'Gebrechen', 'Dämonologie', 'Zerstörung', 'Waffen', 'Furor', 'Schutz'),
    'it': ('Sangue', 'Gelo', 'Empietà', 'Rovina', 'Vendetta', 'Divoratore', 'Equilibrio', 'Aggressore Ferino', 'Guardiano Ferino', 'Rigenerazione', 'Devastazione', 'Conservazione', 'Aumento', 'Affinità Animale', 'Precisione di Tiro', 'Sopravvivenza', 'Arcano', 'Fuoco', 'Gelo', 'Mastro Birraio', 'Impeto', 'Misticismo', 'Sacro', 'Protezione', 'Castigo', 'Disciplina', 'Sacro', 'Ombra', 'Assassinio', 'Fuorilegge', 'Scaltrezza', 'Elementale', 'Potenziamento', 'Rigenerazione', 'Afflizione', 'Demonologia', 'Distruzione', 'Armi', 'Furia', 'Protezione'),
    'fr': ('Sang', 'Givre', 'Impie', 'Dévastation', 'Vengeance', 'Dévoreur', 'Équilibre', 'Farouche', 'Gardien', 'Restauration', 'Dévastation', 'Préservation', 'Augmentation', 'Maîtrise des bêtes', 'Précision', 'Survie', 'Arcanes', 'Feu', 'Givre', 'Maître brasseur', 'Marche-vent', 'Tisse-brume', 'Sacré', 'Protection', 'Vindicte', 'Discipline', 'Sacré', 'Ombre', 'Assassinat', 'Hors-la-loi', 'Finesse', 'Élémentaire', 'Amélioration', 'Restauration', 'Affliction', 'Démonologie', 'Destruction', 'Armes', 'Fureur', 'Protection'),
    'zh': ('鲜血', '冰霜', '邪恶', '浩劫', '复仇', '噬灭', '平衡', '野性', '守护', '恢复', '湮灭', '恩护', '增辉', '野兽控制', '射击', '生存', '奥术', '火焰', '冰霜', '酒仙', '踏风', '织雾', '神圣', '防护', '惩戒', '戒律', '神圣', '暗影', '奇袭', '狂徒', '敏锐', '元素', '增强', '恢复', '痛苦', '恶魔学识', '毁灭', '武器', '狂怒', '防护'),
}


class L:
    """Строка, которая переводится в момент показа: язык можно сменить, и старые пуллы перерисуются."""
    __slots__ = ('key', 'args', 'sid')

    def __init__(self, key, *args, sid=None):
        self.key, self.args, self.sid = key, args, sid

    def __str__(self):
        if self.key == 'trash':
            return TRASH[LANG](*self.args)
        args = tuple(', '.join(str(x) for x in a) if isinstance(a, (list, tuple)) else (str(a) if isinstance(a, L) else a) for a in self.args)
        s = STR[self.key][LANGS.index(LANG)]
        return s % args if args else s.replace('%%', '%')


FEED_KIND = {'f_missed': 'kick', 'f_avoid': 'avoid', 'f_cc': 'cc', 'f_kick': 'kick_done', 'f_dispel': 'dispel_done', 'f_cast': 'own'}


def feed_ref(txt):
    """Номер заклинания и вид строки ленты для пояснения по нажатию."""
    if isinstance(txt, L) and txt.sid and txt.key in FEED_KIND:
        return (str(txt.sid), FEED_KIND[txt.key], str(txt.args[0]) if txt.args else '')
    return ('', '', '')


def forces_pct(cm, kills):
    """Вклад убитых мобов в счёт подземелья по данным MDT, в процентах. None, если подземелья нет в данных."""
    d = MDT.get(str(cm)) if cm else None
    if not d or not d.get('total'):
        return None
    cnt = {str(m['id']): m['count'] for m in d['mobs']}
    return 100.0 * sum(cnt.get(k, 0) for k in kills) / d['total']


def pct_s(x, plus=False):
    return ('+' if plus else '') + ('%.1f%%' % x).replace('.0%', '%')


def signed(n):
    return ('+%d' % n) if n >= 0 else ('−%d' % -n)


def tr(key, *args):
    return str(L(key, *args))


def cls_abbr(cls):
    return CLS_ABBR[LANG][CLS_ORDER.index(cls)] if cls in CLS_ORDER else '??'


def spec_name(pl):
    if LANG == 'ru' or pl.spec_id not in SPEC_ORDER:
        return pl.spec
    return SPEC_NAMES[LANG][SPEC_ORDER.index(pl.spec_id)]


def system_lang():
    try:
        import locale
        code = (locale.getlocale()[0] or '').lower()
    except Exception:
        code = ''
    for k, names in (('uk', ('uk', 'ukrainian')), ('ru', ('ru', 'russian')), ('de', ('de', 'german')), ('it', ('it', 'italian')),
                     ('fr', ('fr', 'french')), ('zh', ('zh', 'chinese'))):
        if code.startswith(names):
            return k
    return 'en'


class Player:
    def __init__(self, guid, name):
        self.guid, self.name = guid, name
        self.cls, self.spec, self.role = '?', '', None
        self.spec_id = 0
        self.prep = None   # dict(ilvl, ench=[слоты], gems=[слоты], trinkets=[(id, ilvl)])
        self.worn = None   # [(id, ilvl)] по слотам из последнего COMBATANT_INFO
        self.talents = []  # (узел, вариант, ранг) из COMBATANT_INFO
        self.swaps = []    # (время, перед боссом или '', слот, (id, ilvl) было, (id, ilvl) стало)

    @property
    def short(self):
        return self.name.split('-')[0]


class Stat:
    def __init__(self):
        self.dmg = self.heal = self.over = self.taken = 0
        self.kicks = self.dispels = self.overcap = self.melee = 0
        self.kick_names, self.missed, self.deaths, self.casts = [], [], [], []
        self.feed = []   # (время, баллы, текст) для подробной ленты
        self.mit = 0.0
        self.avoid = 0
        self.avoid_names = []
        self.minhp = None
        self.mana_min = None
        self.rem = 0
        self.px = self.py = 0.0
        self.pn = 0
        self.pots = []       # время боевых зелий
        self.death_hs = []   # (время смерти, [что не использовано: камень, лечебное зелье])


class Pull:
    def __init__(self, t):
        self.t0 = self.last = t
        self.t1 = t
        self.boss = False
        self.name = ''
        self.n = 0
        self.mobs = {}
        self.stats = defaultdict(Stat)
        self.res = {}   # guid -> dict(pts, lo, hi, lines, quick, tip, feed)
        self.kicked = self.passed = 0
        self.kills = []       # NPC ID убитых мобов: по ним пулл ставится на карту MDT
        self.kill_g = []      # (GUID, NPC ID) убитых мобов, по порядку
        self.first = {}       # GUID моба -> когда его впервые ударили или он ударил
        self.mob_dead = set() # GUID убитых мобов
        self.cleared = None   # когда умер последний моб, который был в бою
        self.packs = []       # [(секунда от начала пулла, [NPC ID убитых мобов пака])], если паков больше одного
        self.timeline = []    # (время, игрок, способность, тип): защита, контроль, прерывания и кулдауны всей группы
        self.deaths = []      # разборы смертей: кто, когда, вероятные причины, последние удары
        self.dead = set()
        self.wipe = False
        self.pos = None
        self.lust = None      # время Жажды крови в этом пулле
        self.ints = []        # (кто сбил, ID каста, название каста)
        self.passes = []      # (ID каста, название, [у кого было готово прерывание])

    @property
    def dur(self):
        return max(0.001, self.t1 - self.t0)


class Engine:
    def __init__(self, kickable=(), known=None, aliases=None):
        self.known = known if known is not None else {}   # guid -> {spellID: время последнего нажатия}
        self.names = {}
        self.players = {}
        self.pet_owner = {}
        self.me = None
        self.key = None
        self.pulls = []
        self.cur = None
        self.last_t = 0.0
        self.day = 0
        self.kickable = set(kickable) | DANGER['kick'] | MDT_KICKS
        self.debuffs = defaultdict(dict)   # опасные дебаффы на игроках, которые нужно снимать
        # Одна способность в логе часто идёт под несколькими ID: каст, урон, тик, дебафф, версия для Mythic+.
        # Если враг кастует способность из базы, а урон или дебафф с тем же названием приходит под другим ID,
        # этот ID запоминается как синоним. Названия сравниваются внутри одного лога, поэтому язык клиента не важен.
        self.aliases = dict(aliases or {})       # spellID -> вид ('avoid', 'dispel', 'kick' ...)
        for _id, _k in self.aliases.items():
            DANGER.setdefault(_k, set()).add(_id)
        self.danger_names = {}                   # название из лога -> (вид, время последнего каста)
        self.unknown = {}                        # (подземелье, spellID) -> [название, попаданий, урон]: сильные удары не из базы
        self.last_avoid = {}
        self.casting = {}
        self.kick = {}
        self.mit_since = {}
        self.mit_seen = set()
        self.melee_total = Counter()
        self.recent = defaultdict(lambda: deque(maxlen=14))   # последние удары по каждому игроку
        self.last_heal = {}
        self.active = set()     # игроки, замеченные в текущем ключе: прошлый состав не влияет на новый
        self.left = False       # после конца ключа группа ушла в другую зону
        self.key_seq = 0        # растёт при каждом сбросе, окно по нему возвращается к последнему пуллу
        self.last_pot = {}      # guid -> время последнего зелья (общий откат боевых и лечебных)
        self.last_hs = {}       # guid -> время последнего камня здоровья
        self.last_lust = -999.0
        self.version = 0
        self.errors = 0
        self.lines = 0

    # ---------- единицы ----------
    def _grp(self, guid, name, flags):
        if guid.startswith('Player-'):
            p = self.players.get(guid)
            fl = hx(flags)
            if p is None:
                if not fl & 0x7:
                    return None
                p = self.players[guid] = Player(guid, name)
                self.version += 1
            elif p.name == '?':
                p.name = name
            if self.me is None and fl & 0x1:
                self.me = guid
            self.active.add(guid)
            return guid
        o = self.pet_owner.get(guid)
        return o if o in self.players else None

    def _hostile(self, guid, flags):
        return guid.startswith(('Creature-', 'Vehicle-')) and guid not in self.pet_owner and bool(hx(flags) & 0x40)

    def _adv(self, f, off):
        """Находит блок расширенного журнала и возвращает индекс первого поля суффикса."""
        if len(f) < off + 14 or not f[off].startswith(GUIDP):
            return off
        for i in range(off + 8, min(off + 26, len(f) - 2)):
            a, b = f[i], f[i + 1]
            if '.' in a and '.' in b and '.' not in f[i + 2]:
                try:
                    x, y = float(a), float(b)
                    int(f[i + 2])
                except ValueError:
                    continue
                g = f[off]
                if g in self.players:
                    cur = self.cur
                    if cur is not None:
                        st = cur.stats[g]
                        try:
                            hp, mx = int(f[off + 2]), int(f[off + 3])
                            if mx > 0 and hp > 0:
                                pct = hp / mx
                                if st.minhp is None or pct < st.minhp:
                                    st.minhp = pct
                        except ValueError:
                            pass
                        st.px += x
                        st.py += y
                        st.pn += 1
                        try:
                            types, curs, mxs = f[off + 8].split('|'), f[off + 9].split('|'), f[off + 10].split('|')   # тип ресурса, текущий, максимум
                            if '0' in types:
                                k = types.index('0')
                                mp, mm = int(curs[k]), int(mxs[k])
                                if mm > 0:
                                    st.mana_min = mp / mm if st.mana_min is None else min(st.mana_min, mp / mm)
                        except (ValueError, IndexError):
                            pass
                elif g.startswith('Pet-') and f[off + 1].startswith('Player-'):
                    self.pet_owner[g] = f[off + 1]
                return i + 5
        return off

    def _touch(self, t):
        if self.cur is None:
            self.cur = Pull(t)
            self.version += 1
        self.cur.last = t
        return self.cur

    # ---------- строки лога ----------
    def feed(self, line):
        sp = line.find('  ')
        if sp < 0:
            return
        m = TS.search(line, 0, sp)
        if not m:
            return
        self.lines += 1
        t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) + self.day
        if t < self.last_t - 3600:
            self.day += 86400
            t += 86400
        self.last_t = t
        f = split_fields(line[sp + 2:].rstrip('\r\n'))
        cur = self.cur
        if cur is not None and not cur.boss and (t - cur.last > GAP or (cur.cleared is not None and t - cur.cleared >= CLEAR_GAP)):
            self._finalize(cur.last)
        try:
            if f[0] == 'COMBATANT_INFO':
                self._gear(f[1], line, t)
            self._event(f[0], f, t)
        except (IndexError, ValueError):
            self.errors += 1

    def _event(self, ev, f, t):
        if ev in DMG:
            off = 9 if ev[0] == 'S' and ev[1] == 'W' else (10 if ev[0] == 'E' else 12)
            suf = self._adv(f, off)
            amt = int(float(f[suf]))
            sg = self._grp(f[1], f[2], f[3])
            if sg and self._hostile(f[5], f[7]):
                cur = self._touch(t)
                cur.stats[sg].dmg += max(0, amt)
                cur.mobs.setdefault(f[5], f[6])
                if f[5] not in cur.first:
                    cur.first[f[5]] = t
                    cur.cleared = None
            elif f[5].startswith('Player-') and self._hostile(f[1], f[3]):
                dg = self._grp(f[5], f[6], f[7])
                if dg:
                    cur = self._touch(t)
                    if f[1].startswith('Creature-') and f[1] not in cur.first:
                        cur.first[f[1]] = t
                        cur.cleared = None
                    st = cur.stats[dg]
                    st.taken += max(0, amt)
                    self.recent[dg].append((t, f[2], None if off == 9 else (f[10] if off == 12 else f[9]), max(0, amt), f[9] if off == 12 else ''))
                    if off == 12 and f[9] not in DANGER['avoid']:
                        self._learn(f[9], f[10], t, max(0, amt))
                    if off == 12 and f[9] in DANGER['avoid'] and t - self.last_avoid.get((dg, f[9]), -99) > 2.5:
                        self.last_avoid[(dg, f[9])] = t
                        st.avoid += 1
                        st.avoid_names.append(f[10])
                        st.feed.append((t, -2, L('f_avoid', f[10], sid=f[9])))
                    if ev == 'SWING_DAMAGE':
                        st.melee += 1
                        self.melee_total[dg] += 1
        elif ev == 'SWING_DAMAGE_LANDED':
            self._adv(f, 9)
        elif ev == 'SPELL_CAST_SUCCESS':
            self._adv(f, 12)
            if f[1].startswith('Player-'):
                sg = self._grp(f[1], f[2], f[3])
                if sg:
                    if self.cur is not None:
                        self.cur.stats[sg].casts.append(t)
                    if f[9] in KICKS:
                        self.kick[sg] = (f[9], t)
                        self.names[f[9]] = f[10]
                    if f[9] in EXT_CD or f[9] in GROUP_DEF:
                        self.known.setdefault(sg, {})[f[9]] = t
                        self.names[f[9]] = f[10]
                    if f[9] in POTS or f[9] in HPOTS:
                        self.last_pot[sg] = t
                        if f[9] in POTS and self.cur is not None:
                            self.cur.stats[sg].pots.append(t)
                    if f[9] in HSTONE:
                        self.last_hs[sg] = t
                    if f[9] == REM_ID and self.cur is not None:
                        self.cur.stats[sg].rem += 1
                    if f[9] in RACIALS or f[9] in ABIL.get(self.players[sg].spec_id, ()):
                        self.known.setdefault(sg, {})[f[9]] = t
                        self.names[f[9]] = f[10]
                    kind = 'K' if f[9] in KICKS else (UTIL.get(f[9]) or RACIALS.get(f[9]) or (None, None))[1]
                    if kind and self.cur is not None:
                        self.cur.stats[sg].feed.append((t, 0, L('f_cast', f[10], sid=f[9])))
                        self.cur.timeline.append((t, sg, f[10], kind))
            else:
                self._remember_name(f[9], f[10], t)
                if f[9] in DANGER['cc'] and self.cur is not None:
                    for x in self.active:
                        self.cur.stats[x].feed.append((t, 0, L('f_cc', f[10], sid=f[9])))
                c = self.casting.pop(f[1], None)
                if c and c[0] == f[9] and f[9] in self.kickable and self.cur is not None:
                    self.cur.passed += 1
                    self.cur.passes.append((c[0], c[1], sorted(g for g, (sid, used) in self.kick.items() if t - used >= KICKS[sid] and g in self.active)))
                    for g, (sid, used) in self.kick.items():
                        if t - used >= KICKS[sid]:
                            st = self.cur.stats[g]
                            st.missed.append(c[1])
                            st.feed.append((t, -2, L('f_missed', c[1], sid=c[0])))
        elif ev == 'SPELL_CAST_START':
            if not f[1].startswith('Player-'):
                self._remember_name(f[9], f[10], t)
            if f[1].startswith('Player-'):
                sg = self._grp(f[1], f[2], f[3])
                if sg and self.cur is not None:
                    self.cur.stats[sg].casts.append(t)
            elif self._hostile(f[1], f[3]):
                self.casting[f[1]] = (f[9], f[10], t)
        elif ev in ('SPELL_HEAL', 'SPELL_PERIODIC_HEAL'):
            suf = self._adv(f, 12)
            sg = self._grp(f[1], f[2], f[3])
            if sg and self.cur is not None:
                amt, over = int(float(f[suf])), int(float(f[suf + 2]))
                if amt > over and f[5] in self.players:
                    self.last_heal[f[5]] = t
                st = self.cur.stats[sg]
                st.heal += max(0, amt - over)
                st.over += max(0, over)
        elif ev in ('SPELL_ENERGIZE', 'SPELL_PERIODIC_ENERGIZE'):
            suf = self._adv(f, 12)
            if f[1].startswith('Player-') and self.cur is not None and f[1] in self.players:
                if float(f[suf + 1]) > 0 and f[suf + 2].split('|')[0] != '0':
                    self.cur.stats[f[1]].overcap += 1
        elif ev == 'SPELL_INTERRUPT':
            sg = self._grp(f[1], f[2], f[3])
            self.casting.pop(f[5], None)
            if f[12] not in self.kickable:
                self.kickable.add(f[12])
            if sg:
                if f[1] == sg and f[9] in KICKS:
                    self.kick[sg] = (f[9], t)
                if self.cur is not None:
                    st = self.cur.stats[sg]
                    st.kicks += 1
                    st.kick_names.append(f[13])
                    st.feed.append((t, 2, L('f_kick', f[13], sid=f[12])))
                    self.cur.kicked += 1
                    self.cur.ints.append((sg, f[12], f[13]))
        elif ev == 'SPELL_DISPEL':
            sg = self._grp(f[1], f[2], f[3])
            if sg and self.cur is not None:
                self.cur.stats[sg].dispels += 1
                self.cur.stats[sg].feed.append((t, 1, L('f_dispel', f[13], sid=f[12])))
        elif ev in ('SPELL_AURA_APPLIED', 'SPELL_AURA_REMOVED'):
            if ev == 'SPELL_AURA_APPLIED' and f[9] in LUST and f[5] in self.players and t - self.last_lust > 60:
                self.last_lust = t
                cur = self._touch(t)
                cur.lust = t
                for x in self.active:
                    cur.stats[x].feed.append((t, 0, L('f_lust', f[10])))
            if ev == 'SPELL_AURA_APPLIED' and f[5] in self.players and not f[1].startswith('Player-') and f[9] not in DANGER['dispel']:
                k = self.danger_names.get(f[10])
                if k and k[0] in ('dispel', 'kick') and t - k[1] < 15 and f[9] not in DANGER['avoid']:
                    self._alias(f[9], 'dispel')
            if f[9] in DANGER['dispel'] and f[5] in self.players:
                if ev == 'SPELL_AURA_APPLIED':
                    self.debuffs[f[5]][f[9]] = (t, f[10])
                else:
                    self.debuffs[f[5]].pop(f[9], None)
            if f[9] in MIT and f[5] in self.players:
                g = f[5]
                if ev == 'SPELL_AURA_APPLIED':
                    self.mit_since[g] = t
                    self.mit_seen.add(g)
                else:
                    since = self.mit_since.pop(g, None)
                    if since is not None and self.cur is not None:
                        self.cur.stats[g].mit += t - max(since, self.cur.t0)
        elif ev == 'UNIT_DIED':
            g = f[5]
            if g in self.players:
                if self.cur is not None:
                    self.cur.stats[g].deaths.append(t)
                    self.cur.stats[g].feed.append((t, -10, L('f_death')))
                    self._death(g, t)
            else:
                self.casting.pop(g, None)
                if g.startswith(('Creature-', 'Vehicle-')) and g not in self.pet_owner and self.cur is not None:
                    parts = g.split('-')
                    if len(parts) > 5:
                        self.cur.kills.append(parts[5])
                        self.cur.kill_g.append((g, parts[5]))
                        cur = self.cur
                        cur.mob_dead.add(g)
                        if not cur.boss and all(m in cur.mob_dead for m in cur.first if m.startswith('Creature-')):
                            cur.cleared = t
        elif ev == 'SPELL_SUMMON':
            if f[1].startswith('Player-'):
                self.pet_owner[f[5]] = f[1]
        elif ev == 'COMBATANT_INFO':
            spec = None
            cand = [f[24]] + f[20:32] if len(f) > 24 else f[20:]
            for v in cand:
                if v.isdigit() and int(v) in SPECS:
                    spec = int(v)
                    break
            p = self.players.get(f[1])
            if p is None:
                p = self.players[f[1]] = Player(f[1], '?')
            if spec:
                p.cls, p.spec, p.role = SPECS[spec]
                p.spec_id = spec
            self.active.add(f[1])
            self.version += 1
        elif ev == 'ENCOUNTER_START':
            # треш, который танк дотащил до босса, остаётся отдельным пуллом, а босс начинает свой
            if self.cur is not None and not self.cur.boss:
                self._finalize(t)
            cur = self._touch(t)
            cur.boss, cur.name = True, f[2]
        elif ev == 'ENCOUNTER_END':
            if self.cur is not None:
                if len(f) > 5 and f[5] == '0':
                    self.cur.wipe = True
                self._finalize(t)
        elif ev == 'CHALLENGE_MODE_START':
            if self.cur is not None:
                self._finalize(self.cur.last)
            # Новый ключ или перезапуск того же: всё, что относится к прошлому забегу, сбрасывается.
            self.pulls = []
            self.key = {'name': f[1], 'inst': f[2], 'cm': f[3], 'level': f[4], 't0': t, 't1': None, 'ok': None}
            self.active, self.melee_total, self.casting, self.left = set(), Counter(), {}, False
            for _p in self.players.values():
                _p.swaps = []
            self.key_seq += 1
            self.version += 1
        elif ev == 'ZONE_CHANGE':
            k = self.key
            if k and f[1] != k['inst']:
                if k['t1'] is None:          # вышли из подземелья, не закончив ключ
                    if self.cur is not None:
                        self._finalize(self.cur.last)
                    k['t1'] = t
                self.left = True
                self.version += 1
        elif ev == 'CHALLENGE_MODE_END':
            if self.key and self.key['t1'] is None and t - self.key['t0'] > 30:
                if self.cur is not None:
                    self._finalize(self.cur.last)
                self.key['t1'], self.key['ok'] = t, f[2] == '1'
                self.version += 1

    def _gear(self, guid, raw, t=0.0):
        items = [(int(a), int(b), [x for x in c.split(',') if x and x != '0'], [x for x in e.split(',') if x and x != '0'],
                  [int(x) for x in d.split(',') if x]) for a, b, c, d, e in GEAR.findall(raw)]
        if len(items) < 16:
            return
        pl = self.players.get(guid)
        if pl is None:
            pl = self.players[guid] = Player(guid, '?')
        worn = [it for i, it in enumerate(items[:17]) if it[0] and i != 3]   # без рубашки
        pl.prep = {
            'ilvl': round(sum(it[1] for it in worn) / max(1, len(worn))),
            'ench': [i for i in ENCH_SLOTS if items[i][0] and not items[i][2]],
            'gems': [i for i in GEM_SLOTS if items[i][0] and not items[i][3]],
            'trinkets': [(it[0], it[1]) for it in items[12:14] if it[0]],
            'ids': {i: it[0] for i, it in enumerate(items[:17]) if it[0]},
            'ench_ids': {i: [int(x) for x in it[2]] for i, it in enumerate(items[:17]) if it[2]},
            'gem_ids': {i: [int(x) for x in it[3]] for i, it in enumerate(items[:17]) if it[3]},
            # сколько гнёзд у вещи по её бонусам; None, если бонусы не сказали ничего
            'sockets': {i: max([SOCKET_BONUS[b] for b in it[4] if b in SOCKET_BONUS] or [0]) for i, it in enumerate(items[:17]) if it[0]},
        }
        # пустые гнёзда считаем по бонусам вещи, если они известны
        known = [i for i in range(17) if items[i][0] and pl.prep['sockets'].get(i)]
        if known:
            pl.prep['gems'] = [i for i in known if pl.prep['sockets'][i] > len(items[i][3])]
        # Игра пишет COMBATANT_INFO в начале ключа и перед каждым боссом. Сравниваем с прошлой записью,
        # чтобы увидеть смену вещей: перед ключом (с прошлого ключа или босса) и между боссами.
        now = [(it[0], it[1]) for it in items[:17]]
        if pl.worn:
            boss = self.cur.name if (self.cur is not None and self.cur.boss) else ''
            before = len(pl.swaps)
            for i in range(17):
                if i == 3 or now[i] == pl.worn[i] or not (now[i][0] or pl.worn[i][0]):
                    continue
                # кольца и аксессуары могут просто поменяться местами: это не смена
                pair = {10: 11, 11: 10, 12: 13, 13: 12}.get(i)
                if pair is not None and now[i] == pl.worn[pair] and now[pair] == pl.worn[i]:
                    continue
                pl.swaps.append((t, str(boss), i, pl.worn[i], now[i]))
            if len(pl.swaps) > before and self.cur is not None and guid in self.players:
                for sw in pl.swaps[before:]:
                    self.cur.stats[guid].feed.append((t, 0, self.swap_text(sw)))
        pl.worn = now
        m = re.search(r'\[((?:\(\d+,\d+,\d+\),?)+)\]', raw)
        if m:
            pl.talents = [tuple(int(x) for x in t) for t in re.findall(r'\((\d+),(\d+),(\d+)\)', m.group(1))]
        self.version += 1

    @staticmethod
    def swap_text(sw, names=None):
        _t, boss, slot, old, new = sw
        def nm(x):
            if not x[0]:
                return '—'
            return '%s (%d)' % ((names or {}).get(x[0]) or '#%d' % x[0], x[1])
        if boss:
            return L('swap_boss', boss, L('slot_%d' % slot), nm(old), nm(new))
        return L('swap_key', L('slot_%d' % slot), nm(old), nm(new))

    def _remember_name(self, sid, name, t):
        for k in ('avoid', 'dispel', 'kick', 'cc'):
            if sid in DANGER[k]:
                self.danger_names[name] = (k, t)
                return

    def _alias(self, sid, kind):
        if self.aliases.get(sid) != kind:
            self.aliases[sid] = kind
            DANGER[kind].add(sid)

    def _learn(self, sid, name, t, amt):
        k = self.danger_names.get(name)
        if k and k[0] == 'avoid' and t - k[1] < 15:
            self._alias(sid, 'avoid')         # урон пришёл под другим ID, чем каст из базы
            return
        if self.key and amt > 0 and sid not in DANGER['dispel'] and sid not in DANGER['kick']:
            u = self.unknown.setdefault('%s|%s' % (self.key['name'], sid), [name, 0, 0])
            u[1] += 1
            u[2] += amt

    def idle(self):
        """Вызывается, когда файл давно не растёт: закрывает зависший пулл."""
        if self.cur is not None and not self.cur.boss:
            self._finalize(self.cur.last)

    def _packs(self, p):
        """Делит чейнпул на паки: новый пак начинается, когда моба, который идёт в счёт ключа,
        впервые ударили через PACK_GAP секунд после последнего «нового» моба текущего пака."""
        d = MDT.get(str((self.key or {}).get('cm'))) if self.key else None
        cnt = {str(m['id']): m['count'] for m in d['mobs']} if d else {}
        order = sorted(p.first.items(), key=lambda kv: kv[1])
        packs, last = [], None
        for g, t in order:
            parts = g.split('-')
            npc = parts[5] if len(parts) > 5 else ''
            counts = cnt.get(npc, 0) > 0 if cnt else True
            if counts and (last is None or t - last > PACK_GAP):
                packs.append([t, set()])
            if packs:
                packs[-1][1].add(g)
                if counts:
                    last = t
        if len(packs) < 2:
            return []
        out = []
        for t0, gs in packs:
            kills = [npc for g, npc in p.kill_g if g in gs]
            if kills:
                out.append((round(t0 - p.t0), kills))
        return out if len(out) > 1 else []

    # ---------- итог пулла ----------
    def tank(self):
        for g in sorted(self.active):
            if self.players[g].role == T:
                return g
        if self.melee_total:
            g, n = self.melee_total.most_common(1)[0]
            if n >= 0.6 * sum(self.melee_total.values()):
                return g
        return None

    def _finalize(self, t1):
        p, self.cur = self.cur, None
        p.t1 = max(t1, p.t0)
        for g, since in self.mit_since.items():
            p.stats[g].mit += p.t1 - max(since, p.t0)
        self.version += 1
        if not p.boss and (not p.mobs or p.dur < 3):
            return
        k = self.key
        if k and k['t1'] is not None and p.t0 >= k['t1']:
            if not self.left:
                return                      # бой в том же подземелье после конца ключа в разбор не идёт
            self.key, self.pulls, self.left = None, [], False   # началось что-то новое вне ключа
            self.active, self.melee_total = set(p.stats) & set(self.players), Counter()
            self.key_seq += 1
        p.n = len(self.pulls) + 1
        if not p.boss:
            top = Counter(p.mobs.values()).most_common(1)[0][0]
            n = len(p.mobs)
            p.name = L('trash', n, top)
        tank = self.tank()
        offtank = sum(st.melee for g, st in p.stats.items() if g != tank) if tank else 0
        for g, st in p.stats.items():
            if g in self.players and (st.dmg or st.heal or st.taken or st.casts):
                p.res[g] = self._score(self.players[g], st, p, g == tank, offtank)
        if tank and p.stats[tank].pn:
            st = p.stats[tank]
            p.pos = (st.px / st.pn, st.py / st.pn)
        if not p.boss:
            p.packs = self._packs(p)
        if len(p.dead) >= max(3, len(p.res) - 1):
            p.wipe = True
        self.pulls.append(p)

    def _death(self, g, t):
        """Разбор смерти в духе Wipefest: последние удары и вероятные причины. Это подсказка, а не приговор."""
        cur, pl, tank = self.cur, self.players[g], self.tank()
        hits = [e for e in self.recent[g] if t - e[0] <= 6]
        span = t - hits[0][0] if hits else 0
        causes, resp = [], []
        last = hits[-1] if hits else None
        if last and last[4] and last[4] in self.kickable:
            ready = sorted(self.players[x].short for x, (sid, used) in self.kick.items() if x in self.active and x not in cur.dead and t - used >= KICKS[sid])
            causes.append(L('c_kick', last[2], ready) if ready else L('c_kick0', last[2]))
            resp += ready
        swings = sum(1 for e in hits if e[2] is None)
        if tank and g != tank and swings >= 3 and swings * 2 >= len(hits):
            causes.append(L('c_aggro', swings))
            resp.append(self.players[tank].short)
        bad = [nm for since, nm in self.debuffs.get(g, {}).values() if t - since >= 2]
        if bad:
            dispellers = sorted(self.players[x].short for x in self.active if x != g and x not in cur.dead and self.players[x].role == H)
            causes.append(L('c_dispel', bad[:2], dispellers or [L('nobody')]))
            resp += dispellers
        unused = self._ready(pl, 'D', t)
        if unused:
            causes.append(L('c_def', unused[:3]))
            resp.append(pl.short)
        spare = []
        if any(self.players[x].cls == 'wlk' for x in self.active if x in self.players) and t - self.last_hs.get(g, -999) >= HS_CD:
            spare.append(L('it_hs'))
        if t - self.last_pot.get(g, -999) >= POT_CD:
            spare.append(L('it_hpot'))
        if spare and hits:
            causes.append(L('c_hs', spare))
            resp.append(pl.short)
            cur.stats[g].death_hs.append((t, spare))
        gdef = []
        for x in self.active:
            if x == g or x in cur.dead or x not in self.players:
                continue
            for sid, last in self.known.get(x, {}).items():
                if sid in GROUP_DEF and last + GROUP_DEF[sid] <= t:
                    gdef.append((x, self.names.get(sid, sid)))
        if gdef:
            causes.append(L('c_gdef', ['%s (%s)' % (nm, self.players[x].short) for x, nm in gdef[:3]]))
            resp += [self.players[x].short for x, _ in gdef]
        if g == tank and g in self.mit_seen and g not in self.mit_since:
            causes.append(L('c_mit'))
            resp.append(pl.short)
        healers = [self.players[x].short for x in self.active if self.players[x].role == H and x != g and x not in cur.dead]
        lh = self.last_heal.get(g)
        if hits and span >= 3 and healers and (lh is None or t - lh >= 4):
            causes.append(L('c_heal', round(span if lh is None else min(t - lh, 30))))
            resp += healers
        if not causes and hits:
            causes.append(L('c_burst', short(sum(e[3] for e in hits)), max(1, round(span))))
        cur.dead.add(g)
        group = {x: [(c[0], c[2]) for c in cur.timeline if c[1] == x and t - 15 <= c[0] <= t] for x in self.active if x in self.players}
        cur.deaths.append({'t': t, 'g': g, 'causes': causes, 'resp': sorted(set(resp)), 'hits': [(e[0], e[1], e[2], e[3]) for e in hits[-8:]], 'group': group})

    def _ready(self, pl, kinds, at, since=None):
        """Известные способности игрока нужного типа, готовые к моменту at (и не нажатые после since)."""
        out, spec = [], ABIL.get(pl.spec_id, {})
        for sid, last in self.known.get(pl.guid, {}).items():
            info = RACIALS.get(sid) or spec.get(sid)
            if not info or info[1] not in kinds:
                continue
            if since is not None and last >= since:
                continue
            if last + info[2] <= at:
                nm = self.names.get(sid, info[0])
                out.append(L('racial', nm) if sid in RACIALS else nm)
        return sorted(set(out), key=str)

    def _heal_rules(self, pl, st, p, lines, lo, hi, end):
        """Правила для хила: простои, перелечивание, мана, внешние защиты при смертях, Renewing Mist у Mistweaver."""
        dur = p.dur
        if st.casts and end - p.t0 >= 10:
            hi += 2
            lo += 4
            idle, prev = 0.0, p.t0
            for c in sorted(st.casts):
                if c > end:
                    break
                idle += max(0.0, c - prev - GRACE)
                prev = c
            idle += max(0.0, end - prev - GRACE)
            share = idle / (end - p.t0)
            if share < 0.08:
                lines.append((2, L('active'), 'active'))
            elif share >= 0.18:
                lines.append((-2 if share < 0.32 else -4, L('idle', round(idle), round(share * 100)), 'idle'))
        total = st.heal + st.over
        if dur >= 20 and total > 0:
            lo += 2
            share = st.over / total
            if share >= 0.6:
                lines.append((-1 if share < 0.7 else -2, L('overheal', round(share * 100)), 'overheal'))
        if st.mana_min is not None:
            lo += 2
            if st.mana_min < 0.05:
                lines.append((-2, L('oom'), 'oom'))
        # кто-то из группы умер, а внешняя защита хила была готова
        known = self.known.get(pl.guid, {})
        for g in self.active:
            if g == pl.guid:
                continue
            for d in p.stats[g].deaths if g in p.stats else ():
                ready = [self.names.get(sid, sid) for sid, last in known.items() if sid in EXT_CD and last + EXT_CD[sid] <= d]
                if ready:
                    lo += 3
                    nm = self.players[g].short if g in self.players else '?'
                    lines.append((-3, L('ext_ready', nm, ready[:2]), 'ext_ready'))
                    break
            else:
                continue
            break
        if pl.spec_id == 270 and dur >= 30:
            hi += 1
            lo += 2
            expect = REM_CHARGES + (end - p.t0) / REM_CD
            ratio = st.rem / expect
            if ratio >= 0.85:
                lines.append((1, L('rem_ok', st.rem), 'rem_ok'))
            elif ratio < 0.6:
                lines.append((-2, L('rem_low', st.rem, round(expect)), 'rem_low'))
        return lo, hi

    def _score(self, pl, st, p, is_tank, offtank):
        dur, lines, lo, hi = p.dur, [], 0, 0
        role = T if is_tank else (pl.role or D)
        if pl.guid in self.kick or st.kicks:
            hi += max(4, min(2 * st.kicks, 8))
            lo += 6
            if st.kicks:
                lines.append((min(2 * st.kicks, 8), L('kick', st.kicks, sorted(set(st.kick_names))[:3]), 'kick'))
            if st.missed:
                n = len(st.missed)
                lines.append((-min(2 * n, 6), L('missed', n, sorted(set(st.missed))[:3]), 'missed'))
        lo += 12
        for d in st.deaths:
            ready = self._ready(pl, 'D', d)
            if ready:
                lines.append((-12, L('death_def', clock(d - p.t0), ready[:3]), 'death_def'))
            else:
                lines.append((-10, L('death', clock(d - p.t0)), 'death'))
        for d, spare in st.death_hs:
            lines.append((-2, L('death_hs', clock(d - p.t0), spare), 'death_hs'))
        # тиммейт умер, а у этого игрока была готова групповая защита
        mine = self.known.get(pl.guid, {})
        for g2 in p.stats:
            if g2 == pl.guid or g2 not in self.players:
                continue
            hit = next(((d, [self.names.get(sid, sid) for sid, last in mine.items() if sid in GROUP_DEF and last + GROUP_DEF[sid] <= d])
                        for d in p.stats[g2].deaths), None)
            if hit and hit[1] and pl.guid not in p.dead:
                lo += 2
                lines.append((-2, L('gdef_ready', self.players[g2].short, hit[1][:2]), 'gdef_ready'))
                break
        # Жажда крови: боевое зелье в её окне у бойцов
        if p.lust is not None and role == D and not (st.deaths and min(st.deaths) < p.lust + 5):
            hi += 1
            lo += 2
            if any(p.lust - 8 <= x <= p.lust + 40 for x in st.pots):
                lines.append((1, L('lust_pot'), 'lust_pot'))
            else:
                lines.append((-2, L('lust_nopot'), 'lust_nopot'))
        if (p.boss or dur >= 40) and not st.deaths:
            held = self._ready(pl, 'C', p.t0, since=p.t0)
            spec_tab = ABIL.get(pl.spec_id, {})
            if any((RACIALS.get(k) or spec_tab.get(k, ('', '')))[1] == 'C' for k in self.known.get(pl.guid, {})):
                lo += 3
            if held:
                lines.append((-min(len(held), 3), L('cds', held[:4]), 'cds'))
        if is_tank and dur >= 10:
            if pl.guid in self.mit_seen:
                hi += 4
                lo += 5
                up = min(1.0, st.mit / dur)
                pts = 4 if up >= 0.8 else 1 if up >= 0.6 else -2 if up >= 0.45 else -5
                lines.append((pts, L('mit', round(up * 100), round(dur - st.mit)), 'mit'))
            lo += 5
            if offtank >= 3:
                lines.append((-min(offtank // 3, 5), L('aggro', offtank), 'aggro'))
        end = min(st.deaths) if st.deaths else p.t1
        if role != H and st.casts and end - p.t0 >= 10:
            hi += 3
            lo += 6
            idle, prev = 0.0, p.t0
            for c in sorted(st.casts):
                if c > end:
                    break
                idle += max(0.0, c - prev - GRACE)
                prev = c
            idle += max(0.0, end - prev - GRACE)
            share = idle / (end - p.t0)
            if share < 0.05:
                lines.append((3, L('active'), 'active'))
            elif share >= 0.12:
                lines.append((-3 if share < 0.25 else -6, L('idle', round(idle), round(share * 100)), 'idle'))
        if role == H:
            lo, hi = self._heal_rules(pl, st, p, lines, lo, hi, end)
        if st.dispels:
            pts = min(st.dispels, 4)
            hi += pts
            lines.append((pts, L('dispel', st.dispels), 'dispel'))
        lo += 4
        if st.avoid:
            lines.append((-min(2 * st.avoid, 6), L('avoid', st.avoid, sorted(set(st.avoid_names))[:3]), 'avoid'))
        if st.overcap >= 4:
            lo += 2
            lines.append((-1 if st.overcap < 8 else -2, L('overcap', st.overcap), 'overcap'))
        lines.sort(key=lambda x: x[0])
        quick = []
        if is_tank and pl.guid in self.mit_seen:
            quick.append((L('q_mit'), '%d%%' % round(min(1.0, st.mit / dur) * 100)))
        elif role == H:
            quick.append((L('q_hps'), short(st.heal / dur)))
        else:
            quick.append((L('q_dps'), short(st.dmg / dur)))
        total = p.kicked + p.passed
        quick.append((L('q_kicks'), L('x_of_y', st.kicks, total) if total else str(st.kicks)))
        quick.append((L('q_hp'), '—' if st.minhp is None else '%d%%' % round(st.minhp * 100)))
        tip = L('tip_' + lines[0][2]) if lines and lines[0][0] < 0 else L('tip_ok')
        feed = [(t - p.t0, pts, txt) for t, pts, txt in sorted(st.feed, key=lambda x: x[0]) if p.t0 <= t <= p.t1 + 1]
        return {'pts': sum(x[0] for x in lines), 'lo': lo, 'hi': hi, 'lines': lines, 'quick': quick, 'tip': tip, 'feed': feed}

    def key_score(self, guid):
        pts = lo = hi = n = 0
        for p in self.pulls:
            r = p.res.get(guid)
            if r:
                pts, lo, hi, n = pts + r['pts'], lo + r['lo'], hi + r['hi'], n + 1
        if not n or hi == 0:
            return None, pts
        return max(0, min(100, round(100 * (pts + lo) / (hi + lo)))), pts


# ---------- файл лога ----------
def find_log_dirs():
    out = []
    for drive in 'CDEFG':
        for mid in ('Program Files (x86)\\', 'Program Files\\', '', 'Games\\', 'Blizzard\\'):
            d = '%s:\\%sWorld of Warcraft\\_retail_\\Logs' % (drive, mid)
            if os.path.isdir(d):
                out.append(d)
    return out


def newest_log(d):
    files = glob.glob(os.path.join(d, 'WoWCombatLog*.txt'))
    return max(files, key=os.path.getmtime) if files else None


def load_cfg():
    try:
        with open(CFG, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_cfg(cfg):
    try:
        with open(CFG, 'w', encoding='utf-8') as fh:
            json.dump(cfg, fh, ensure_ascii=False)
    except OSError:
        pass


def resume_offset(path, window=96 << 20):
    """Если программу перезапустили посреди ключа, читаем лог с начала этого ключа, иначе с конца файла."""
    size = os.path.getsize(path)
    if time.time() - os.path.getmtime(path) > 1800:
        return size
    start = max(0, size - window)
    with open(path, 'rb') as fh:
        fh.seek(start)
        data = fh.read()
    i = data.rfind(b'  CHALLENGE_MODE_START,')
    if i < 0 or data.rfind(b'  CHALLENGE_MODE_END,') > i:
        return size
    return start + data.rfind(b'\n', 0, i) + 1


class Tail:
    def __init__(self, path, from_start, pos=None):
        self.path = path
        self.pos = pos if pos is not None else (0 if from_start else os.path.getsize(path))
        self.rest = b''

    def read(self, limit=8 << 20):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.pos:
            self.pos, self.rest = 0, b''
        if size == self.pos:
            return []
        with open(self.path, 'rb') as fh:
            fh.seek(self.pos)
            data = fh.read(min(size - self.pos, limit))
        self.pos += len(data)
        data = self.rest + data
        cut = data.rfind(b'\n')
        self.rest = data[cut + 1:]
        return data[:cut + 1].decode('utf-8', 'replace').split('\n')

    def progress(self):
        try:
            return self.pos / max(1, os.path.getsize(self.path))
        except OSError:
            return 1.0


# ---------- встроенный игровой аддон-компаньон ----------
# Программа сама кладёт его в Interface/AddOns. Он включает запись лога в подземельях и сохраняет
# надетые вещи и вещи из сумок в SavedVariables (файл обновляется при /reload и выходе из игры).
ADDON_VER = '2'
ADDON_TOC = '''## Interface: 120000, 120001, 120005, 120007, 120100, 120105
## Title: M+ Coach
## Notes: Combat logging in dungeons, gear export and trinket sharing for the M+ Coach desktop app
## Version: %s
## SavedVariables: MPlusCoachDB
MPlusCoach.lua
''' % ADDON_VER
ADDON_LUA = r'''MPlusCoachDB = MPlusCoachDB or {}
local f = CreateFrame("Frame")

local function scan()
  local name, realm = UnitFullName("player")
  if not name then return end
  realm = realm or GetNormalizedRealmName() or ""
  local items = {}
  local function add(link, where)
    if not link then return end
    local id, _, _, equipLoc = C_Item.GetItemInfoInstant(link)
    if not id or not equipLoc or equipLoc == "" or equipLoc == "INVTYPE_NON_EQUIP_IGNORE" or equipLoc == "INVTYPE_BAG" then return end
    local ilvl = C_Item.GetDetailedItemLevelInfo(link) or 0
    local iname = C_Item.GetItemInfo(link) or ""
    items[#items + 1] = table.concat({ where, equipLoc, id, ilvl, (iname:gsub("[|\"\\]", "")) }, "|")
  end
  for slot = 1, 17 do add(GetInventoryItemLink("player", slot), "E") end
  for bag = 0, 5 do
    for slot = 1, C_Container.GetContainerNumSlots(bag) do
      add(C_Container.GetContainerItemLink(bag, slot), "B")
    end
  end
  MPlusCoachDB[name .. "-" .. realm] = { time = time(), items = items }
end

-- Обмен аксессуарами с группой: если у других игроков тоже стоит M+ Coach, аддоны вне боя
-- передают друг другу надетые аксессуары и аксессуары в сумках. Программа видит их после /reload.
local PREFIX = "MPCoach"
C_ChatInfo.RegisterAddonMessagePrefix(PREFIX)
local lastSend = 0

local function trinkets()
  local out = {}
  local function add(link, where)
    if not link or #out >= 12 then return end
    local id, _, _, equipLoc = C_Item.GetItemInfoInstant(link)
    if id and equipLoc == "INVTYPE_TRINKET" then
      out[#out + 1] = where .. "," .. id .. "," .. (C_Item.GetDetailedItemLevelInfo(link) or 0)
    end
  end
  add(GetInventoryItemLink("player", 13), "E")
  add(GetInventoryItemLink("player", 14), "E")
  for bag = 0, 5 do
    for slot = 1, C_Container.GetContainerNumSlots(bag) do
      add(C_Container.GetContainerItemLink(bag, slot), "B")
    end
  end
  return table.concat(out, ";")
end

local function share(force)
  if InCombatLockdown() or not IsInGroup() then return end
  if not force and GetTime() - lastSend < 30 then return end
  lastSend = GetTime()
  local chan = IsInGroup(LE_PARTY_CATEGORY_INSTANCE) and "INSTANCE_CHAT" or "PARTY"
  pcall(C_ChatInfo.SendAddonMessage, PREFIX, "T1:" .. trinkets(), chan)
end

local function receive(msg, sender)
  if not sender or msg:sub(1, 3) ~= "T1:" then return end
  local me = UnitName("player")
  if sender == me or sender:match("^" .. me .. "%-") then return end
  if not sender:find("-", 1, true) then sender = sender .. "-" .. (GetNormalizedRealmName() or "") end
  local items = {}
  for where, id, ilvl in msg:sub(4):gmatch("([EB]),(%d+),(%d+)") do
    local iname = C_Item.GetItemInfo(tonumber(id)) or ""
    items[#items + 1] = table.concat({ where, "INVTYPE_TRINKET", id, ilvl, (iname:gsub("[|\"\\]", "")) }, "|")
  end
  MPlusCoachDB[sender] = { time = time(), items = items, party = true }
end

local function logging()
  local _, kind = IsInInstance()
  if kind == "party" and not LoggingCombat() then
    C_CVar.SetCVar("advancedCombatLogging", "1")
    LoggingCombat(true)
  end
end

for _, ev in ipairs({ "PLAYER_ENTERING_WORLD", "PLAYER_EQUIPMENT_CHANGED", "BAG_UPDATE_DELAYED", "PLAYER_LOGOUT", "ZONE_CHANGED_NEW_AREA", "GROUP_ROSTER_UPDATE", "CHAT_MSG_ADDON" }) do
  f:RegisterEvent(ev)
end
f:SetScript("OnEvent", function(_, ev, ...)
  if ev == "CHAT_MSG_ADDON" then
    local prefix, msg, _, sender = ...
    if prefix == PREFIX then receive(msg, sender) end
    return
  end
  if ev == "PLAYER_ENTERING_WORLD" or ev == "ZONE_CHANGED_NEW_AREA" then logging() end
  if not InCombatLockdown() then
    scan()
    share(ev == "GROUP_ROSTER_UPDATE" or ev == "PLAYER_ENTERING_WORLD")
  end
end)
'''
BAG_ITEM = re.compile(r'"([EB])\|(INVTYPE_\w+)\|(\d+)\|(\d+)\|([^"]*)"')
BAG_CHAR = re.compile(r'\["([^"\]]+)"\]\s*=\s*\{')


WH_LOCALE = {'en': 0, 'uk': 0, 'de': 3, 'it': 9, 'fr': 2, 'zh': 4, 'ru': 7}


class ItemNames:
    """Названия вещей по их номеру. В журнале боя у вещей только номер (item ID, тот же, что в адресе
    wowhead.com/item=номер). Название берётся из подсказок Wowhead на языке программы и хранится в настройках."""

    def __init__(self, cfg):
        self.cfg, self.queue, self.busy = cfg, [], False
        self.failed = set()   # не удалось загрузить в этом запуске: не спрашиваем снова до перезапуска

    def _store(self):
        return self.cfg.setdefault('item_names', {}).setdefault(str(WH_LOCALE.get(LANG, 0)), {})

    def get(self, iid):
        n = self._store().get(str(iid))
        if n is None:
            self.want(iid)
        return n or None

    def want(self, iid):
        if str(iid) in self._store() or iid in self.queue or iid in self.failed:
            return
        self.queue.append(iid)
        if not self.busy:
            self.busy = True
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            while self.queue:
                iid = self.queue.pop(0)
                loc = WH_LOCALE.get(LANG, 0)
                try:
                    req = urllib.request.Request('https://nether.wowhead.com/tooltip/item/%d?dataEnv=1&locale=%d' % (iid, loc),
                                                 headers={'User-Agent': 'MPlusCoach/' + VERSION})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        name = json.loads(r.read().decode('utf-8')).get('name') or ''
                except Exception:
                    name = ''
                if name:
                    self._store()[str(iid)] = name
                else:
                    self.failed.add(iid)
        finally:
            self.busy = False


try:
    with open(os.path.join(HERE, 'data', 'talents.json'), encoding='utf-8') as _fh:
        TALENTS_WA = json.load(_fh)   # номер варианта таланта -> [название, номер заклинания] (WoWAnalyzer)
except (OSError, ValueError):
    TALENTS_WA = {}
TAG = re.compile(r'<[^>]+>')


def tip_text(html):
    """Описание из подсказки Wowhead: блоки class="q", иначе весь текст без строк про стоимость и время."""
    parts = re.findall(r'<div class="q\d?"[^>]*>(.*?)</div>', html or '', re.S) or re.findall(r'<span class="q"[^>]*>(.*?)</span>', html or '', re.S)
    txt = ' '.join(parts) if parts else (html or '')
    txt = TAG.sub(' ', txt.replace('<br>', ' ').replace('<br />', ' '))
    txt = re.sub(r'&nbsp;', ' ', txt)
    txt = re.sub(r'&[a-z]+;', '', txt)
    return re.sub(r'\s+', ' ', txt).strip()


class SpellTips:
    """Описания заклинаний из подсказок Wowhead на языке программы, с кэшем в настройках."""

    def __init__(self, cfg):
        self.cfg, self.queue, self.busy, self.failed = cfg, [], False, set()

    def _store(self):
        return self.cfg.setdefault('spell_tips', {}).setdefault(str(WH_LOCALE.get(LANG, 0)), {})

    def get(self, sid):
        v = self._store().get(str(sid))
        if v is None:
            self.want(sid)
        return v

    def failed_for(self, sid):
        return int(sid) in self.failed

    def want(self, sid):
        sid = int(sid)
        if str(sid) in self._store() or sid in self.queue or sid in self.failed:
            return
        self.queue.append(sid)
        if not self.busy:
            self.busy = True
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            while self.queue:
                sid = self.queue.pop(0)
                try:
                    req = urllib.request.Request('https://nether.wowhead.com/tooltip/spell/%d?dataEnv=1&locale=%d' % (sid, WH_LOCALE.get(LANG, 0)),
                                                 headers={'User-Agent': 'MPlusCoach/' + VERSION})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        d = json.loads(r.read().decode('utf-8'))
                    self._store()[str(sid)] = [d.get('name') or '', tip_text(d.get('tooltip'))[:600]]
                except Exception:
                    self.failed.add(sid)
        finally:
            self.busy = False


class TalentTree:
    """Деревья талантов Raidbots: какой вариант к какому узлу относится и что можно взять вместо него.
    Загружается один раз и хранится в папке пользователя. Без него названия талантов берутся из WoWAnalyzer."""
    URL = 'https://www.raidbots.com/static/data/live/talents.json'

    def __init__(self):
        self.entries, self.busy = {}, False
        self.path = os.path.join(os.path.dirname(CFG), '.mplus_coach_talents.json')

    def ensure(self):
        if self.entries or self.busy:
            return
        self.busy = True
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            data = None
            if os.path.exists(self.path) and time.time() - os.path.getmtime(self.path) < 7 * 86400:
                with open(self.path, encoding='utf-8') as fh:
                    data = json.load(fh)
            if data is None:
                req = urllib.request.Request(self.URL, headers={'User-Agent': 'MPlusCoach/' + VERSION})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode('utf-8'))
                with open(self.path, 'w', encoding='utf-8') as fh:
                    json.dump(data, fh)
            out = {}
            for tree in data:
                for key in ('classNodes', 'specNodes', 'heroNodes'):
                    for node in tree.get(key) or []:
                        ents = [(e.get('id'), e.get('name') or '', e.get('spellId')) for e in node.get('entries') or []]
                        for e in ents:
                            out[e[0]] = {'name': e[1], 'spell': e[2], 'choice': node.get('type') == 'choice',
                                         'alts': [x for x in ents if x[0] != e[0]]}
            self.entries = out
        except Exception:
            pass
        finally:
            self.busy = False

    def info(self, entry):
        if entry in self.entries:
            return self.entries[entry]
        wa = TALENTS_WA.get(str(entry))
        return {'name': wa[0], 'spell': wa[1], 'choice': False, 'alts': []} if wa else None


UPLOADER_EXE = 'Warcraft Logs Uploader.exe'


def ver_tuple(v):
    return tuple(int(x) for x in re.findall(r'\d+', v or '')[:3]) or (0,)


def check_update():
    """Спрашивает GitHub, есть ли релиз новее текущей версии. Возвращает {'ver', 'url'} или None."""
    try:
        req = urllib.request.Request('https://api.github.com/repos/%s/releases/latest' % REPO,
                                     headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'MPlusCoach/' + VERSION})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode('utf-8'))
        tag = data.get('tag_name') or ''
        if ver_tuple(tag) > ver_tuple(VERSION):
            return {'ver': tag.lstrip('v'), 'url': data.get('html_url') or 'https://github.com/%s/releases' % REPO}
    except Exception:
        pass
    return None


def find_uploader(cfg):
    """Путь к официальной программе загрузки Warcraft Logs: сохранённый вручную или стандартные места установки."""
    p = cfg.get('wcl_uploader')
    if p and os.path.isfile(p):
        return p
    roots = [os.environ.get('LOCALAPPDATA', ''), os.environ.get('ProgramFiles', ''), os.environ.get('ProgramFiles(x86)', '')]
    for r in filter(None, roots):
        for cand in (os.path.join(r, 'Programs', 'Warcraft Logs Uploader', UPLOADER_EXE), os.path.join(r, 'Warcraft Logs Uploader', UPLOADER_EXE)):
            if os.path.isfile(cand):
                return cand
        for cand in glob.glob(os.path.join(r, 'Programs', '*', '*Warcraft Logs*.exe')):
            if 'uninstall' not in os.path.basename(cand).lower():
                return cand
    return None


def uploader_running(exe):
    if os.name != 'nt':
        return False
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq %s' % os.path.basename(exe), '/NH'], capture_output=True, text=True,
                             timeout=5, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        return os.path.basename(exe).lower() in out.lower()
    except Exception:
        return False


def start_uploader(cfg):
    """Запускает Warcraft Logs Uploader, если он установлен и ещё не открыт. Сам ничего не загружает:
    вход в аккаунт и живую загрузку настраивают в самом Uploader один раз."""
    if not cfg.get('wcl_autostart', True):
        return 'up_off'
    exe = find_uploader(cfg)
    if not exe:
        return 'up_missing'
    if uploader_running(exe):
        return 'up_running'
    try:
        flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=flags, close_fds=True)
        return 'up_started'
    except Exception:
        return 'up_missing'


def install_addon(logs_dir):
    """Кладёт аддон в папку игры рядом с Logs. Возвращает True, если файлы на месте."""
    base = os.path.dirname(os.path.normpath(logs_dir or ''))
    addons = os.path.join(base, 'Interface', 'AddOns')
    if not logs_dir or not os.path.isdir(addons):
        return False
    d = os.path.join(addons, 'MPlusCoach')
    try:
        os.makedirs(d, exist_ok=True)
        for name, body in (('MPlusCoach.toc', ADDON_TOC), ('MPlusCoach.lua', ADDON_LUA)):
            path = os.path.join(d, name)
            old = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if old != body:
                with open(path, 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(body)
        return True
    except OSError:
        return False


def read_bags(logs_dir):
    """Читает SavedVariables аддона: {'имя-мир' в нижнем регистре: [(где, слот, id, ilvl, название)]}."""
    base = os.path.dirname(os.path.normpath(logs_dir or ''))
    out = {}
    for path in glob.glob(os.path.join(base, 'WTF', 'Account', '*', 'SavedVariables', 'MPlusCoach.lua')):
        try:
            text = open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        marks = [(m.start(), m.group(1)) for m in BAG_CHAR.finditer(text) if m.group(1) != 'items']
        for n, (pos, who) in enumerate(marks):
            end = marks[n + 1][0] if n + 1 < len(marks) else len(text)
            items = [(a, b, int(c), int(d), e) for a, b, c, d, e in BAG_ITEM.findall(text[pos:end])]
            if items:
                out[who.lower().replace(' ', '')] = items
    return out


# ---------- Warcraft Logs ----------
# Связь с настоящим логом: программа берёт перцентили из публичного API Warcraft Logs (v2, OAuth client credentials).
# Нужен свой клиент: warcraftlogs.com → API Clients → Create Client, затем Client ID и Client Secret в меню программы.
# Отчёт должен быть загружен на Warcraft Logs (их программа загрузки, лучше с живой загрузкой) и быть публичным.
WCL_TOKEN = 'https://www.warcraftlogs.com/oauth/token'
WCL_API = 'https://www.warcraftlogs.com/api/v2/client'
Q_REPORTS = 'query($n:String,$s:String,$r:String){characterData{character(name:$n,serverSlug:$s,serverRegion:$r){recentReports(limit:5){data{code startTime endTime}}}}}'
Q_ZONES = 'query{worldData{zones{id name encounters{id name}}}}'
Q_CRANK = ('query($e:Int,$c:String,$s:String,$m:CharacterRankingMetricType,$b:Int,$p:Int){worldData{encounter(id:$e)'
           '{characterRankings(className:$c,specName:$s,metric:$m,bracket:$b,page:$p)}}}')
WCL_PCTS = (99, 95, 90, 75, 50, 25, 10)
Q_RANKS = 'query($c:String){reportData{report(code:$c){fights{id encounterID keystoneLevel name} dps:rankings(playerMetric:dps) hps:rankings(playerMetric:hps)}}}'


def server_slug(realm):
    out = re.sub(r"[\'`’]", '', realm.strip().lower())
    return re.sub(r'[^a-z0-9а-яё]+', '-', out).strip('-')


def wcl_parse_rankings(data):
    """Достаёт из ответа rankings перцентили по именам: {имя: (перцентиль, ID боя)}. Берёт лучший бой ключа."""
    out = {}
    for blob in (data.get('dps'), data.get('hps')):
        items = (blob or {}).get('data') or []
        for it in items:
            fid = it.get('fightID')
            roles = it.get('roles') or {}
            for role in roles.values():
                for ch in (role or {}).get('characters') or []:
                    name, pct = ch.get('name'), ch.get('rankPercent')
                    if name is None or pct is None:
                        continue
                    if name not in out or pct > out[name][0]:
                        out[name] = (round(pct), fid)
    return out


class WCL:
    def __init__(self, cfg):
        self.cfg = cfg
        self.token, self.token_until = None, 0
        self.result = {}         # имя -> (перцентиль, ID боя)
        self.code = None
        self.status = ''
        self.busy = False
        self.last_try = 0

    def ready(self):
        return bool(self.cfg.get('wcl_id') and self.cfg.get('wcl_secret'))

    def _post(self, url, data, headers):
        import urllib.request
        req = urllib.request.Request(url, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode('utf-8'))

    def _token(self):
        import base64
        if self.token and time.time() < self.token_until - 60:
            return self.token
        auth = base64.b64encode(('%s:%s' % (self.cfg['wcl_id'], self.cfg['wcl_secret'])).encode()).decode()
        r = self._post(WCL_TOKEN, b'grant_type=client_credentials', {'Authorization': 'Basic ' + auth, 'Content-Type': 'application/x-www-form-urlencoded'})
        self.token, self.token_until = r['access_token'], time.time() + float(r.get('expires_in', 3600))
        return self.token

    def _q(self, query, variables):
        body = json.dumps({'query': query, 'variables': variables}).encode('utf-8')
        r = self._post(WCL_API, body, {'Authorization': 'Bearer ' + self._token(), 'Content-Type': 'application/json'})
        if r.get('errors'):
            raise RuntimeError(r['errors'][0].get('message', 'GraphQL error'))
        return r['data']

    def _encounter(self, english):
        """ID подземелья в рейтингах Warcraft Logs: ищем последнюю зону Mythic+ и подземелье с тем же названием."""
        cache = self.cfg.setdefault('wcl_enc', {})
        if english in cache:
            return cache[english]
        zones = [z for z in (self._q(Q_ZONES, {}).get('worldData') or {}).get('zones') or [] if 'mythic+' in (z.get('name') or '').lower()]
        for z in sorted(zones, key=lambda z: -z['id']):
            for enc in z.get('encounters') or []:
                if norm_name(enc['name']) == norm_name(english):
                    cache[english] = enc['id']
                    return enc['id']
        return None

    def thresholds(self, english, cls_slug, spec_slug, level, metric):
        """Сколько урона или лечения в секунду нужно для 99, 95, 90, 75, 50, 25 и 10 перцентиля
        в этом подземелье, на этом уровне ключа и для этого спека. Берётся из рейтингов Warcraft Logs, кэш на сутки."""
        key = '%s|%s|%s|%s|%s' % (english, cls_slug, spec_slug, level, metric)
        store = self.cfg.setdefault('wcl_thr', {})
        hit = store.get(key)
        if hit and time.time() - hit['at'] < 86400:
            return hit['pts']
        enc = self._encounter(english)
        if not enc:
            return None
        var = {'e': enc, 'c': cls_slug, 's': spec_slug, 'm': metric, 'b': int(level)}

        def page(n):
            r = (((self._q(Q_CRANK, dict(var, p=n)).get('worldData') or {}).get('encounter') or {}).get('characterRankings')) or {}
            return r
        first = page(1)
        count = first.get('count') or 0
        if not count:
            return None
        pages, pts = {1: first}, []
        for pct in WCL_PCTS:
            rank = max(1, int(-(-(100 - pct) * count // 100)))
            n, idx = (rank - 1) // 100 + 1, (rank - 1) % 100
            if n not in pages:
                pages[n] = page(n)
            rows = pages[n].get('rankings') or []
            if idx < len(rows) and rows[idx].get('amount'):
                pts.append([pct, round(rows[idx]['amount'])])
        store[key] = {'at': time.time(), 'pts': pts}
        return pts

    def prefetch(self, jobs):
        """В начале ключа подгружает пороги перцентилей для всех спеков группы в фоновом потоке."""
        if not self.ready() or getattr(self, '_pref_busy', False):
            return
        self._pref_busy = True

        def work():
            try:
                for j in jobs:
                    self.thresholds(*j)
            except Exception as ex:
                self.status = 'wcl_err:%s' % str(ex)[:80]
            finally:
                self._pref_busy = False
        threading.Thread(target=work, daemon=True).start()

    def fetch(self, me_name, since_epoch):
        """Ищет свежий отчёт персонажа и забирает перцентили. Выполняется в фоновом потоке."""
        if self.busy or not self.ready() or not me_name:
            return
        self.busy, self.last_try = True, time.time()

        def work():
            try:
                name, _, realm = me_name.partition('-')
                region = self.cfg.get('wcl_region', 'eu')
                d = self._q(Q_REPORTS, {'n': name, 's': server_slug(realm or self.cfg.get('wcl_realm', '')), 'r': region})
                ch = (d.get('characterData') or {}).get('character')
                reps = ((ch or {}).get('recentReports') or {}).get('data') or []
                reps = [x for x in reps if x.get('endTime', 0) / 1000 >= since_epoch - 600]
                if not reps:
                    self.status = 'wcl_noreport'
                    return
                code = max(reps, key=lambda x: x.get('endTime', 0))['code']
                rep_ = (self._q(Q_RANKS, {'c': code}).get('reportData') or {}).get('report') or {}
                res = wcl_parse_rankings(rep_)
                self.code, self.result = code, res
                self.status = 'wcl_ok' if res else 'wcl_pending'
            except Exception as ex:   # сеть, неверный ключ, закрытый отчёт
                self.status = 'wcl_err:%s' % str(ex)[:80]
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()


def norm_name(s):
    return re.sub(r'[^a-z0-9]', '', (s or '').lower())


def wcl_from_thresholds(pts, rate):
    """pts: [[перцентиль, урон в секунду], ...] из рейтингов Warcraft Logs. Интерполирует перцентиль по текущему урону."""
    pts = sorted((a, p) for p, a in pts if a)
    if len(pts) < 2 or rate <= 0:
        return None
    if rate <= pts[0][0]:
        return max(1, round(pts[0][1] * rate / pts[0][0]))
    for (a0, p0), (a1, p1) in zip(pts, pts[1:]):
        if a0 <= rate <= a1:
            return round(p0 + (p1 - p0) * (rate - a0) / max(1e-9, a1 - a0))
    return 99 if rate < pts[-1][0] * 1.05 else 100


def wcl_predict(calib, spec, dps):
    """Прогноз перцентиля Warcraft Logs по урону или лечению в секунду: по прошлым ключам этого спека."""
    pts = sorted((d, p) for sp, d, p in calib if sp == spec and d > 0)
    if len(pts) < 3 or dps <= 0:
        return None
    if dps <= pts[0][0]:
        return max(0, round(pts[0][1] * dps / pts[0][0]))
    for (d0, p0), (d1, p1) in zip(pts, pts[1:]):
        if d0 <= dps <= d1:
            return round(p0 + (p1 - p0) * (dps - d0) / max(1e-9, d1 - d0))
    return min(99, round(pts[-1][1]))



# ---------- окно ----------
# Окно — это страница по утверждённому макету. Программа отдаёт её с локального адреса
# и открывает в отдельном окне без вкладок (Microsoft Edge в режиме приложения), поверх игры.
RUNES = "data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22400%22 height=%22480%22 viewBox=%220 0 400 480%22 fill=%22none%22 stroke=%22%23E8EEFF%22 stroke-opacity=%220.16%22 stroke-width=%221.3%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Cpath d=%22M0 120C60 120 92 62 150 70S232 172 292 150S360 120 400 120%22/%3E%3Cpath d=%22M262 0C262 52 198 92 210 152S302 252 250 322S262 432 262 480%22/%3E%3Cpath d=%22M150 70C150 40 180 22 202 34a12 12 0 1 1-15 12%22/%3E%3Cpath d=%22M250 322C218 340 188 374 196 412a14 14 0 1 0 19-12%22/%3E%3Cpath d=%22M210 152C180 170 150 190 140 214%22/%3E%3Cpath d=%22M292 150C320 176 338 226 334 268%22/%3E%3Cpath d=%22M156.0 269.4A46 46 0 1 1 114.4 210.1A35.9 35.9 0 0 0 156.0 269.4z%22/%3E%3Cpath d=%22M307.0 289.9A27 27 0 1 1 328.2 326.7A21.1 21.1 0 0 0 307.0 289.9z%22/%3E%3Cpath d=%22M58.1 416.7A15 15 0 1 1 80.3 408.6A11.7 11.7 0 0 0 58.1 416.7z%22/%3E%3Cpath d=%22M352.9 41.0A13 13 0 1 1 333.6 48.0A10.1 10.1 0 0 0 352.9 41.0z%22/%3E%3Cpath d=%22M198.8 244.6A9 9 0 1 1 203.6 231.2A7.0 7.0 0 0 0 198.8 244.6z%22/%3E%3Cpath d=%22M106.4 319.8A64 64 0 0 1 59.6 219.3%22/%3E%3Cpath d=%22M74.0 321.8A76 76 0 0 1 37.2 242.8%22/%3E%3Cpath d=%22M353.0 263.6A42 42 0 0 1 364.2 327.0%22/%3E%3Cpath d=%22M378.8 273.0A54 54 0 0 1 382.7 318.5%22/%3E%3Cpath d=%22M66 389C60 350 80 318 100 302%22/%3E%3Cpath d=%22M346 65C350 84 372 100 400 104%22/%3E%3Cpath d=%22M0 104C10 106 20 112 26 120%22/%3E%3Cpath d=%22M52.0 55.0v10.0M47.0 60.0h10.0%22/%3E%3Cpath d=%22M300.0 416.0v8.0M296.0 420.0h8.0%22/%3E%3Cpath d=%22M168.0 326.5v7.0M164.5 330.0h7.0%22/%3E%3Cpath d=%22M376.0 205.0v6.0M373.0 208.0h6.0%22/%3E%3Ccircle cx=%2266.7%22 cy=%22210.7%22 r=%221.4%22/%3E%3Ccircle cx=%2278.1%22 cy=%22201.7%22 r=%221.9%22/%3E%3Ccircle cx=%2292.2%22 cy=%22195.1%22 r=%222.4%22/%3E%3Ccircle cx=%22108.7%22 cy=%22192.1%22 r=%222.9%22/%3E%3Ccircle cx=%22357.9%22 cy=%22333.1%22 r=%222.6%22/%3E%3Ccircle cx=%22349.1%22 cy=%22338.4%22 r=%222.1%22/%3E%3Ccircle cx=%22339.3%22 cy=%22341.4%22 r=%221.6%22/%3E%3Ccircle cx=%22329.8%22 cy=%22341.9%22 r=%221.2%22/%3E%3Ccircle cx=%22232.0%22 cy=%22418.0%22 r=%221.6%22/%3E%3Ccircle cx=%22120.0%22 cy=%22150.0%22 r=%221.5%22/%3E%3Ccircle cx=%2230.0%22 cy=%22300.0%22 r=%221.3%22/%3E%3Ccircle cx=%22372.0%22 cy=%22372.0%22 r=%221.5%22/%3E%3Ccircle cx=%22214.0%22 cy=%2296.0%22 r=%221.3%22/%3E%3C/svg%3E"
PAGE = r'''<!doctype html>
<html><head><meta charset="utf-8"><title>M+ Coach</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 400;  src: url(/font/el-messiri-cyrillic-400-normal.woff2) format('woff2');  unicode-range: U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 400;  src: url(/font/el-messiri-latin-ext-400-normal.woff2) format('woff2');  unicode-range: U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 400;  src: url(/font/el-messiri-latin-400-normal.woff2) format('woff2');  unicode-range: U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 600;  src: url(/font/el-messiri-cyrillic-600-normal.woff2) format('woff2');  unicode-range: U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 600;  src: url(/font/el-messiri-latin-ext-600-normal.woff2) format('woff2');  unicode-range: U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 600;  src: url(/font/el-messiri-latin-600-normal.woff2) format('woff2');  unicode-range: U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 700;  src: url(/font/el-messiri-cyrillic-700-normal.woff2) format('woff2');  unicode-range: U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 700;  src: url(/font/el-messiri-latin-ext-700-normal.woff2) format('woff2');  unicode-range: U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF;}
@font-face {  font-family: 'El Messiri';  font-style: normal;  font-display: swap;  font-weight: 700;  src: url(/font/el-messiri-latin-700-normal.woff2) format('woff2');  unicode-range: U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD;}
</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Jost:wght@400;500;600;700&family=Nunito:wght@400;600;700;800&family=Comfortaa:wght@400;600;700&family=Philosopher:wght@400;700&family=Cormorant+Garamond:wght@500;600;700&family=Tenor+Sans&display=swap">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Montserrat+Alternates:wght@400;600;700&family=Raleway:wght@400;600;700&family=Manrope:wght@400;600;700&family=Rubik:wght@400;600;700&family=Golos+Text:wght@400;600;700&family=Onest:wght@400;600;700&display=swap">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Poiret+One&family=Marmelad&family=Forum&family=El+Messiri:wght@400;600;700&family=Alegreya+Sans:wght@400;700&family=Lora:wght@400;600;700&display=swap">
<style>
html,body{margin:0;min-height:100%}
html{background:#2A1E44}
body{font-family:var(--font),'Segoe UI',system-ui,sans-serif;color:#F4F0FB;font-variant-numeric:tabular-nums;min-height:100vh;user-select:none;
background:url("__RUNES__") 0 0/400px 480px,linear-gradient(180deg,rgb(var(--top)) 0%,rgb(var(--mid)) 42%,rgb(var(--bot)) 100%);background-attachment:scroll,fixed}
:root{--top:217,209,235;--mid:156,134,201;--bot:48,37,67;--panel:40,30,60;--btn:42,24,64;--btn-text:#F4F0FB;--btn-plus:#B8E3F2;--btn-minus:#F2A0B7;--head:#2A2238;--head-muted:#4A4160;--big-plus:#1F5B7A;--big-minus:#9A2F52;--accent:#D8C2F5;--font:'El Messiri'}
.wrap{padding:16px 18px 20px;display:flex;flex-direction:column;gap:14px;min-height:100vh;box-sizing:border-box}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;color:var(--head)}
.brand{font-weight:800;font-size:15px}
.status{font-size:12px;color:var(--head-muted);margin-top:2px;line-height:1.35}
.status.live{color:var(--head);font-weight:700}
.glass{border:0;background:linear-gradient(135deg,rgba(255,255,255,.26) 0%,rgba(255,255,255,.06) 46%,rgba(255,255,255,0) 100%),rgba(var(--btn),.46);
backdrop-filter:blur(18px) saturate(165%);-webkit-backdrop-filter:blur(18px) saturate(165%);
box-shadow:inset 0 1px 0 rgba(255,255,255,.5),inset 1px 0 0 rgba(255,255,255,.14),inset 0 -1px 0 rgba(255,255,255,.08),0 8px 24px rgba(20,12,36,.22);
color:var(--btn-text);font:inherit;cursor:pointer;transition:background .15s}
.glass:hover{background:linear-gradient(135deg,rgba(255,255,255,.34) 0%,rgba(255,255,255,.1) 46%,rgba(255,255,255,.02) 100%),rgba(var(--btn),.5)}
.icons{display:flex;gap:6px}
.icon{width:34px;height:34px;border-radius:10px;font-size:16px;line-height:1}
.party{display:flex;gap:6px}
.tile{flex:1;min-height:66px;border-radius:10px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;padding:6px 0}
.tile.sel{background:linear-gradient(135deg,rgba(255,255,255,.2) 0%,rgba(255,255,255,.04) 46%,rgba(255,255,255,0) 100%),rgba(var(--btn),.8);box-shadow:inset 0 1px 0 rgba(255,255,255,.5),inset 0 -3px 0 var(--accent),0 8px 24px rgba(20,12,36,.26)}
.badge{position:relative;width:30px;height:30px;border-radius:8px;overflow:hidden;font-size:10px;font-weight:800;display:flex;align-items:center;justify-content:center}
.badge img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.pts{font-size:12px;font-weight:700}
.tile .pts.plus{color:var(--btn-plus)}.tile .pts.minus{color:var(--btn-minus)}.tile .pts.muted{color:var(--btn-text);opacity:.7}
.plus{color:#B8E3F2}.minus{color:#F2A0B7}.muted{color:#D6CEE8}
.head{display:flex;justify-content:space-between;align-items:center;gap:12px;color:var(--head)}
.head small{display:block;font-size:12px;color:var(--head-muted)}
.head h1{margin:2px 0 0;font-size:18px;font-weight:700}
.big{font-size:36px;font-weight:800;white-space:nowrap}
.big.plus{color:var(--big-plus)}.big.minus{color:var(--big-minus)}
.stats{display:flex;gap:8px}
.stat{flex:1;background:rgba(var(--panel),.72);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:2px;min-width:0}
.stat span{font-size:11px;color:#D6CEE8}.stat b{font-size:16px;font-weight:700}
.panel{background:rgba(var(--panel),.72);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px}
.panel h2{margin:0;font-size:13px;font-weight:700}
.panel small{font-size:12px;color:#D6CEE8}
.row{display:flex;gap:10px;font-size:14px;line-height:1.35}.row span:first-child{flex:1}.row b{font-weight:700;white-space:nowrap}
.row i{font-style:normal;color:#D6CEE8;min-width:34px}
.row > i + span{flex:1}
details summary{cursor:pointer;font-size:14px;line-height:1.35;list-style:none;display:flex;gap:8px}
details summary::-webkit-details-marker{display:none}
details summary::before{content:'\25B8';color:#D6CEE8}
details[open] summary::before{content:'\25BE'}
details>div,details>small{margin-top:8px}
details small{display:block}
.wcl .wclv{font-size:26px;font-weight:800}
.links{display:flex;gap:8px;flex-wrap:wrap}
.lnk .dot{width:8px;height:8px;border-radius:50%;margin-right:8px;flex:none}
.lnk{flex:1;min-height:36px;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;text-decoration:none;padding:0 10px}
.menu input[type=text],.menu input[type=password]{font:inherit;font-size:12px;color:#F4F0FB;background:rgba(255,255,255,.1);border:0;border-radius:8px;padding:6px 8px;width:130px}
.mapbox{position:relative;width:100%;aspect-ratio:3/2;border-radius:10px;overflow:hidden}
.mapbox img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;filter:saturate(.75) brightness(.85)}
.mapbox svg{position:absolute;inset:0;width:100%;height:100%}
.mapbox polyline{fill:none;stroke:rgba(255,255,255,.75);stroke-width:1.5;stroke-dasharray:4 4}
.pin{position:absolute;transform:translate(-50%,-50%);width:22px;height:22px;border-radius:50%;border:2px solid rgba(20,12,36,.9);font:700 11px/1 var(--font),sans-serif;color:#1d1530;cursor:pointer;padding:0}
.pin.boss{border-radius:6px}.pin.pos{background:#B8E3F2}.pin.neg{background:#F2A0B7}
.pin.sel{width:28px;height:28px;z-index:2;box-shadow:0 0 0 4px rgba(255,255,255,.45),0 0 18px 6px var(--accent)}
.bottom{margin-top:auto;display:flex;flex-direction:column;gap:8px}
.scoreline{display:flex;justify-content:space-between;font-size:12px;color:#D6CEE8}.scoreline b{color:#F4F0FB}
.bar{height:6px;background:rgba(255,255,255,.14);border-radius:3px}.bar div{height:6px;border-radius:3px;background:linear-gradient(90deg,rgba(255,255,255,.22) 0%,var(--accent) 72%,#fff 100%);transition:width .4s}
.btn{min-height:44px;border-radius:10px;font-weight:700;font-size:14px}
.menu{position:absolute;right:18px;top:58px;background:rgb(var(--panel));border-radius:12px;padding:6px;display:none;flex-direction:column;z-index:100;min-width:210px;box-shadow:0 10px 30px rgba(20,12,36,.35)}
.menu.open{display:flex}
.sum{display:flex;flex-direction:column;gap:20px;max-width:1280px;margin:0 auto;width:100%}
.sum h2{margin:0;font-size:18px;font-weight:600}
.shead{display:flex;flex-wrap:wrap;gap:20px;align-items:center;justify-content:space-between;color:var(--head)}
.stitle{display:flex;flex-direction:column;gap:6px}
.stitle h1{margin:0;font-size:30px;font-weight:700}
.stitle h1 a{color:inherit;text-decoration:underline;text-decoration-style:dotted;text-decoration-thickness:2px;text-underline-offset:6px}
.smuted{font-size:13px;color:var(--head-muted)}
.sline{font-size:14px;font-weight:700;color:var(--head-muted)}
.sscore{display:flex;align-items:center;gap:18px;color:#F4F0FB;background:rgba(var(--panel),.72);backdrop-filter:blur(10px);border-radius:12px;padding:16px 22px;flex:0 1 560px}
.snum{font-size:56px;font-weight:700;line-height:1;color:var(--accent)}
.sscore-t{display:flex;flex-direction:column;gap:4px}
.sdot{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:600}
.sdot:before{content:'';width:8px;height:8px;border-radius:50%;background:#F2A0B7;box-shadow:0 0 0 4px rgba(242,160,183,.25)}
.ssm{font-size:13px;color:#D6CEE8}.ssm.plus{color:#B8E3F2}
.sparty{display:flex;flex-wrap:wrap;gap:12px}
.sp{flex:1 1 200px;display:flex;align-items:center;gap:12px;min-height:60px;padding:8px 14px;border-radius:10px;text-align:left}
.sp.sel{background:linear-gradient(135deg,rgba(255,255,255,.26) 0%,rgba(255,255,255,.06) 46%,rgba(255,255,255,0) 100%),rgba(var(--btn),.8);box-shadow:inset 0 1px 0 rgba(255,255,255,.5),inset 0 -3px 0 var(--accent),0 8px 24px rgba(20,12,36,.22)}
.sbadge{position:relative;width:36px;height:36px;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:12px;flex:0 0 36px}
.sbadge img{position:absolute;inset:0;width:100%;height:100%}
.spn{display:flex;flex-direction:column;gap:2px;flex:1;min-width:0}.spn b{font-size:14px;font-weight:600}.spn span{font-size:12px;opacity:.75}
.sps{font-size:18px;font-weight:700}
.scats{display:flex;flex-wrap:wrap;gap:16px}
.scat{flex:1 1 220px;background:rgba(var(--panel),.72);backdrop-filter:blur(10px);border-radius:12px;padding:20px;display:flex;flex-direction:column;gap:10px}
.scat-h{display:flex;align-items:center;gap:10px;font-size:13px;font-weight:600}
.scat-i{width:30px;height:30px;border-radius:9px;display:flex;align-items:center;justify-content:center}
.scat-n{font-size:28px;font-weight:700}
.sbar{height:6px;background:rgba(255,255,255,.14);border-radius:3px}.sbar div{height:6px;border-radius:3px}
.scat-l{font-size:13px;color:#D6CEE8;line-height:1.5}
.smid{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start}
.spanel{background:rgba(var(--panel),.72);backdrop-filter:blur(10px);border-radius:12px;padding:20px;display:flex;flex-direction:column;gap:12px;min-width:0}
.stat,.panel,.sscore,.scat,.spanel{background:linear-gradient(140deg,rgba(255,255,255,.22) 0%,rgba(255,255,255,.08) 36%,rgba(255,255,255,.02) 100%),rgba(var(--panel),.5);backdrop-filter:blur(24px) saturate(160%);-webkit-backdrop-filter:blur(24px) saturate(160%);border:1px solid rgba(255,255,255,.22);box-shadow:inset 0 1px 0 rgba(255,255,255,.34),inset 0 -1px 0 rgba(255,255,255,.06),0 12px 32px rgba(28,16,52,.30);border-radius:16px}
.cforces{align-self:stretch;margin-top:16px;padding-top:14px;border-top:1px solid rgba(255,255,255,.14);display:flex;flex-direction:column;gap:10px;text-align:left}
.cf-head{display:flex;align-items:baseline;gap:12px}.cf-label{flex:1;font-size:13px;color:#D6CEE8;letter-spacing:.3px}
.cf-foot{display:flex;align-items:center;gap:8px;font-size:13px;color:#D6CEE8}.cf-foot b{color:#B8E3F2;font-size:15px}.cf-dot{width:10px;height:10px;border-radius:3px;background:#B8E3F2;box-shadow:0 0 6px rgba(184,227,242,.8)}.cf-total small{font-size:13px;font-weight:400;color:#D6CEE8}
.cf-total{font-size:22px;font-weight:700;color:#F4F0FB}.cf-total.full{color:#BFE8C8}
.cf-bar{position:relative;height:8px;border-radius:4px;background:rgba(255,255,255,.12);overflow:hidden}
.cf-bar i{position:absolute;top:0;bottom:0;border-radius:4px}.cf-done{left:0;background:linear-gradient(90deg,#9C86C9,#D8C2F5)}
.cf-now{background:#B8E3F2;box-shadow:0 0 8px rgba(184,227,242,.8)}
.pin.sub,.spin.sub b{font-size:10px;letter-spacing:-.3px}
.swhy{display:flex;flex-direction:column;gap:6px;margin-top:10px;padding-top:10px;border-top:1px solid rgba(255,255,255,.12)}.swhy .srow{grid-template-columns:1fr auto}.smap{flex:999 1 560px}.sfeed{flex:1 1 340px}
.smapbox{position:relative;border-radius:10px;overflow:hidden;background:rgba(0,0,0,.22)}
.smapbox img{display:block;width:100%}
.smapbox svg{position:absolute;inset:0;width:100%;height:100%}
.smapbox polyline{fill:none;stroke:#D6CEE8;stroke-width:2;stroke-dasharray:6 6}
.spin{position:absolute;transform:translate(-50%,-50%);width:40px;height:40px;border-radius:50%;border:3px solid #1A102A;color:#14161A;display:flex;flex-direction:column;align-items:center;justify-content:center;font:inherit;line-height:1.05;cursor:pointer;opacity:.8;padding:0}
.spin b{font-size:13px}.spin span{font-size:10px;font-weight:600}
.spin.pos{background:#A8D8EE}.spin.neg{background:#EE9DB4}.spin.boss{border-radius:10px}
.spin.sel{opacity:1;width:50px;height:50px;z-index:2;border-color:var(--accent);box-shadow:0 0 0 5px rgba(255,255,255,.4),0 0 26px 8px var(--accent)}
.slegend{font-size:13px;color:#D6CEE8}
.srow{display:flex;gap:12px;font-size:14px;line-height:1.4}.srow i{font-style:normal;color:#D6CEE8;width:40px;flex:0 0 40px}.srow span{flex:1}.srow b{font-weight:600;white-space:nowrap}
.stotal{font-weight:700;border-top:1px solid rgba(255,255,255,.1);padding-top:8px}
.sum table{border-collapse:collapse;width:100%}
.sum th{text-align:left;font-weight:500;color:#D6CEE8;font-size:12px;padding:8px 12px;border-bottom:1px solid rgba(255,255,255,.14)}
.sum td{padding:12px;border-bottom:1px solid rgba(255,255,255,.1);font-size:14px}
.sum tbody tr{cursor:pointer}.sum tbody tr:hover,.sum tbody tr.sel{background:rgba(255,255,255,.08)}
.sbot{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start}.sfix{flex:2 1 420px}.sgear{flex:1 1 340px}
.sfix ol{margin:0;padding-left:20px;display:flex;flex-direction:column;gap:8px;font-size:14px;line-height:1.45}
.slinks{display:flex;flex-wrap:wrap;gap:10px}.slnk{display:flex;align-items:center;gap:8px;min-height:40px;padding:0 14px;border-radius:8px;text-decoration:none;font-size:13px;font-weight:600}
.slnk .dot{width:8px;height:8px;border-radius:50%}
.minus{color:#F2A0B7}.plus{color:#B8E3F2}.muted{color:#D6CEE8}
.xd summary{list-style:none;cursor:pointer}.xd summary::marker{content:''}.xd summary::before{content:none!important}.xd summary::-webkit-details-marker{display:none}
.xd u{text-decoration:underline;text-decoration-style:dotted;text-underline-offset:4px}
.xbox{margin:8px 0 8px 52px;padding:12px 14px;border-radius:10px;background:rgba(255,255,255,.07);display:flex;flex-direction:column;gap:8px;font-size:13px;line-height:1.45}
.xh{font-size:11px;color:#D6CEE8;text-transform:uppercase;letter-spacing:.04em}
.scmp{display:flex;flex-direction:column;gap:8px;margin-top:6px;padding:14px 16px;border-radius:10px;background:rgba(255,255,255,.07);position:relative}
.scmp>h2{padding-right:160px}
.scmp-hide{position:absolute;top:12px;right:16px;font-size:12px;font-weight:400;opacity:.5;cursor:pointer;text-decoration:none}.scmp-hide:hover{opacity:.85;text-decoration:underline}
.slnk.sacc{background:rgba(255,255,255,.16);box-shadow:inset 0 -3px 0 var(--accent);font-weight:700}
.xh.minus{color:#F2A0B7}.xh.plus{color:#B8E3F2}
.btnrow{display:flex;gap:8px}.btnrow .btn{flex:1}
.grow{display:flex;align-items:center;gap:8px;width:100%;background:none;border:0;padding:6px 4px;border-radius:8px;color:inherit;font:inherit;cursor:pointer;text-align:left}
.grow.sel{background:rgba(255,255,255,.08)}
.badge.sm{width:26px;height:26px;font-size:10px}
.gname{flex:0 0 84px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.gbar{flex:1;height:6px;border-radius:3px;background:rgba(255,255,255,.12);overflow:hidden}
.gbar span{display:block;height:100%;border-radius:3px;background:linear-gradient(90deg,var(--accent),#fff)}
.gnum{flex:0 0 34px;text-align:right}
.lnkrow{display:block;width:100%;background:none;border:0;padding:5px 0;color:inherit;font:inherit;font-size:14px;line-height:1.35;text-align:left;cursor:pointer}
.lnkrow:hover{text-decoration:underline}
.menu label{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:13px;padding:6px 10px}
.menu input[type=color]{width:44px;height:28px;border:0;border-radius:8px;background:transparent;padding:0;cursor:pointer}
.menu select{font:inherit;font-size:13px;color:#F4F0FB;background:rgba(255,255,255,.1);border:0;border-radius:8px;padding:6px 8px;max-width:150px}
.menu select option{color:#241B36}
.menu button{background:transparent;border:0;color:#F4F0FB;font:inherit;font-size:13px;text-align:left;padding:8px 10px;border-radius:8px;cursor:pointer}
.menu button:hover{background:rgba(255,255,255,.1)}
.menu hr{border:0;border-top:1px solid rgba(255,255,255,.12);margin:4px 6px}
.empty{color:var(--head);font-size:14px}
</style></head>
<body><div class="wrap" id="app"></div>
<script>
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cls = n => n < 0 ? 'minus' : n > 0 ? 'plus' : 'muted';
const sign = n => (n > 0 ? '+' : n < 0 ? '−' : '+') + Math.abs(n);
let menuOpen = false, last = '';
const badIcons = new Set();
// Цвета перцентилей как на Warcraft Logs: серый, зелёный, синий, фиолетовый, оранжевый, розовый, золотой.
const wclColor = v => v >= 100 ? '#e5cc80' : v >= 99 ? '#e268a8' : v >= 95 ? '#ff8000' : v >= 75 ? '#a335ee' : v >= 50 ? '#0070ff' : v >= 25 ? '#1eff00' : '#9d9d9d';
const openDeaths = new Set();
document.addEventListener('toggle', e => { const id = e.target.dataset && e.target.dataset.d; if (id) { e.target.open ? openDeaths.add(id) : openDeaths.delete(id); } }, true);
const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mix = (a, b, k) => a.map((x, i) => Math.round(x * (1 - k) + b[i] * k));
const lum = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
let themeKey = '';
function applyTheme(t) {
  const k = t.bg + t.btn + t.font;
  if (k === themeKey) return;
  themeKey = k;
  const bg = hex(t.bg), btn = hex(t.btn), top = mix(bg, [255, 255, 255], .62), r = document.documentElement.style;
  const light = lum(mix(top, bg, .35)) > .3;
  r.setProperty('--top', top.join(','));
  r.setProperty('--mid', bg.join(','));
  r.setProperty('--bot', mix(bg, [18, 10, 34], .78).join(','));
  r.setProperty('--panel', mix(bg, [14, 8, 28], .82).join(','));
  r.setProperty('--btn', btn.join(','));
  const darkText = lum(mix(mix(top, bg, .5), btn, .5)) > .36;
  r.setProperty('--btn-text', darkText ? '#241B36' : '#F4F0FB');
  r.setProperty('--btn-plus', darkText ? '#1F5B7A' : '#B8E3F2');
  r.setProperty('--btn-minus', darkText ? '#9A2F52' : '#F2A0B7');
  r.setProperty('--head', light ? '#2A2238' : '#F4F0FB');
  r.setProperty('--head-muted', light ? '#4A4160' : '#D6CEE8');
  r.setProperty('--big-plus', light ? '#1F5B7A' : '#B8E3F2');
  r.setProperty('--big-minus', light ? '#9A2F52' : '#F2A0B7');
  r.setProperty('--accent', 'rgb(' + mix(bg, [255, 255, 255], .5).join(',') + ')');
  r.setProperty('--font', "'" + t.font + "'");
}
let wasWide = false, narrowSize = null, combatSize = null;
const openX = new Set(), xCache = {};
function feedRow(f, g, klass) {
  const pts = f[2] ? '<b class="' + cls(f[2]) + '">' + sign(f[2]) + '</b>' : '';
  if (!f[3]) return '<div class="' + klass + '"><i>' + f[0] + '</i><span>' + esc(f[1]) + '</span>' + pts + '</div>';
  const key = f[3] + '|' + f[4] + '|' + g + '|' + f[5], x = xCache[key], row = key + '|' + f[0];
  const body = x ? x.blocks.map(b => '<div><div class="xh">' + esc(b[0]) + '</div><div>' + esc(b[1]) + '</div></div>').join('') : '<div class="xh">…</div>';
  return '<details class="xd" data-x="' + esc(row) + '"' + (openX.has(row) ? ' open' : '') + '><summary class="' + klass + '"><i>' + f[0] + '</i><span>' + (f[5] && esc(f[1]).includes(esc(f[5])) ? esc(f[1]).replace(esc(f[5]), '<u>' + esc(f[5]) + '</u>') : esc(f[1])) + '</span>' + pts + '</summary><div class="xbox">' + body + '</div></details>';
}
async function loadX(row) {
  const [sid, kind, g, n] = row.split('|'), key = [sid, kind, g, n].join('|');
  try {
    const x = await (await fetch('/x?' + new URLSearchParams({sid, kind, g, n}))).json();
    xCache[key] = x; last = '';
    if (!x.ready || x.blocks.some(b => b[1].endsWith('…'))) setTimeout(() => { if (openX.has(row)) loadX(row); }, 1500);
    call('/state');
  } catch (e) {}
}
document.addEventListener('toggle', e => {
  const d = e.target;
  if (!d.dataset || !d.dataset.x) return;
  if (d.open) { openX.add(d.dataset.x); loadX(d.dataset.x); } else openX.delete(d.dataset.x);
}, true);
function badIcon(img) { badIcons.add(img.getAttribute('src')); img.remove(); last = ''; }
function render(s) {
  applyTheme(s.theme);
  if (menuOpen && document.querySelector('.menu.open') && last) return;   // пока открыто меню, страницу не перерисовываем
  const key = JSON.stringify(s) + menuOpen;
  if (key === last) return;
  last = key;
  let h = '<div class="top"><div><div class="brand">M+ Coach</div><div class="status' + (s.fighting ? ' live' : '') + '">' + esc(s.status) + '</div></div>'
    + '<div class="icons"><button class="glass icon" data-a="do=prev" aria-label="prev">‹</button><button class="glass icon" data-a="do=next" aria-label="next">›</button>'
    + '<button class="glass icon" data-m="1" aria-label="menu">⋯</button></div></div>';
  h += '<div class="menu' + (menuOpen ? ' open' : '') + '"><button data-a="do=dir">' + esc(s.t.m_dir) + '</button><button data-a="do=file">' + esc(s.t.m_file) + '</button><hr>'
    + s.langs.map(l => '<button data-a="do=lang&v=' + l[0] + '">' + (l[0] === s.lang ? '• ' : '   ') + esc(l[1]) + '</button>').join('') + '<hr>'
    + '<label>' + esc(s.t.th_bg) + '<input type="color" data-th="bg" value="' + s.theme.bg + '"></label>'
    + '<label>' + esc(s.t.th_btn) + '<input type="color" data-th="btn" value="' + s.theme.btn + '"></label>'
    + '<label>' + esc(s.t.th_font) + '<select data-th="font">' + s.fonts.map(f => '<option' + (f === s.theme.font ? ' selected' : '') + '>' + esc(f) + '</option>').join('') + '</select></label>'
    + '<button data-a="do=theme_reset">' + esc(s.t.th_reset) + '</button><hr>'
    + '<label>' + esc(s.t.wcl_id) + '<input type="text" id="wid" value="' + esc(s.wcl_cfg.id) + '"></label>'
    + '<label>' + esc(s.t.wcl_secret) + '<input type="password" id="wsec" placeholder="' + (s.wcl_cfg.has_secret ? '••••••' : '') + '"></label>'
    + '<label>' + esc(s.t.wcl_region) + '<select id="wreg">' + ['eu', 'us', 'kr', 'tw', 'cn'].map(r => '<option' + (r === s.wcl_cfg.region ? ' selected' : '') + '>' + r + '</option>').join('') + '</select></label>'
    + '<button data-w="1">' + esc(s.t.wcl_save) + '</button>'
    + '<button data-a="do=up_auto">' + (s.up.auto ? '• ' : '   ') + esc(s.t.up_auto) + '</button>'
    + '<button data-a="do=uploader">' + esc(s.t.up_pick) + '</button>'
    + (s.up.status ? '<small style="padding:2px 10px;opacity:.75">' + esc(s.up.status) + '</small>' : '') + '</div>';
  if (s.update) h += '<div class="panel" style="flex-direction:row;align-items:center;justify-content:space-between;padding:8px 12px"><small>' + esc(s.update.text) + '</small><button class="glass btn" data-a="do=update">' + esc(s.t.upd_get) + '</button></div>';
  if (s.combat) {
    h += '<div class="panel" style="align-items:center;text-align:center;padding:20px 16px"><h2 style="font-size:18px">' + esc(s.t.combat_title) + '</h2><small>' + esc(s.t.combat_note) + '</small>' + (s.forces ? '<div class="cforces"><div class="cf-head"><span class="cf-label">' + esc(s.t.cf_label) + '</span><span class="cf-total' + (s.forces.frac >= 1 ? ' full' : '') + '">' + esc(s.forces.total) + ' <small>' + esc(s.t.cf_of) + '</small></span></div>'
      + '<div class="cf-bar"><i class="cf-done" style="width:' + (s.forces.done * 100) + '%"></i><i class="cf-now" style="left:' + (s.forces.done * 100) + '%;width:' + ((s.forces.frac - s.forces.done) * 100) + '%"></i></div>'
      + '<div class="cf-foot"><span class="cf-dot"></span>' + esc(s.t.cf_pull) + ' <b>' + esc(s.forces.pull) + '</b></div></div>' : '') + '</div>';
  } else if (!s.pull) {
    h += '<div class="empty">' + esc(s.t.first) + '</div>';
  } else if (s.show_sum && s.summary) {
    const S = s.summary, w = S.wcl;
    const ICONS = {shield: '<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/>', flame: '<path d="M12 3c1 3 4 5 4 9a4 4 0 0 1-8 0c0-1.5.6-2.6 1.5-3.5C10 10 11.5 7 12 3z"/>',
                   bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>', warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v5"/><path d="M12 18h.01"/>'};
    const badge = r => '<span class="sbadge" style="background:' + r.bg + ';color:' + r.fg + '">' + esc(r.abbr) + (src => src ? '<img src="' + src + '" alt="" onerror="badIcon(this)">' : '')(r.icons.find(u => !badIcons.has(u))) + '</span>';
    h += '<div class="sum">';
    h += '<header class="shead"><div class="stitle"><div class="smuted">' + esc(S.sub) + '</div><h1>' + (S.link ? '<a href="' + S.link + '" target="_blank" rel="noopener">' + esc(S.title) + '</a>' : esc(S.title)) + '</h1>'
      + '<div class="smuted">' + esc(s.t.sum_link) + '</div><div class="sline">' + esc(S.line) + '</div></div>'
      + '<div class="sscore"><div class="snum">' + S.score + '</div><div class="sscore-t"><div class="sdot">' + esc(s.t.sum_score_t) + '</div><div class="ssm">' + esc(s.t.sum_score_d) + '</div>'
      + (S.avg ? '<div class="ssm plus">' + esc(S.avg) + '</div>' : '')
      + (w.value !== null ? '<div class="ssm">Warcraft Logs: <b style="color:' + wclColor(w.value) + '">' + (w.forecast ? '≈' : '') + w.value + '</b>' + (w.note ? ' · ' + esc(w.note) : '') + '</div>' : '<div class="ssm">' + esc(s.t.sum_score_n) + '</div>')
      + '</div></div></header>';
    h += '<nav class="sparty">' + S.party.map(r => '<button class="glass sp' + (r.sel ? ' sel' : '') + '" data-a="do=sumpick&g=' + encodeURIComponent(r.g) + '">' + badge(r)
      + '<span class="spn"><b>' + esc(r.name) + '</b><span>' + esc(r.sub) + '</span></span><b class="sps">' + r.score + '</b></button>').join('') + '</nav>';
    h += '<section class="scats">' + S.cats.map(c => '<div class="scat"><div class="scat-h" style="color:' + c.color + '"><span class="scat-i" style="background:' + c.color + '2e"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="' + c.color + '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + ICONS[c.icon] + '</svg></span>' + esc(c.title) + '</div>'
      + '<div class="scat-n">' + c.score + '</div><div class="sbar"><div style="width:' + c.score + '%;background:linear-gradient(90deg,rgba(255,255,255,.22) 0%,' + c.color + ' 72%,#fff 100%)"></div></div>'
      + '<div class="scat-l">' + c.lines.map(esc).join('<br>') + '</div></div>').join('') + '</section>';
    const rt = S.route;
    h += '<section class="smid"><div class="spanel smap"><h2>' + esc(rt ? rt.title : s.t.sum_pulls_t) + '</h2>';
    if (rt && rt.pulls.length) {
      const pts = rt.pulls.filter(q => q.placed).flatMap(q => q.subs.length ? q.subs : [q]).map(q => q.x * 8 + ',' + q.y * 4.5).join(' ');
      h += '<div class="smapbox"><img src="' + rt.img + '" alt=""><svg viewBox="0 0 800 450" preserveAspectRatio="none"><polyline points="' + pts + '"/></svg>'
        + rt.pulls.filter(q => q.placed).map(q => q.subs.length
          ? q.subs.map((u, k) => '<button class="spin sub ' + (q.pts < 0 ? 'neg' : 'pos') + (q.sel ? ' sel' : '') + '" style="left:' + u.x + '%;top:' + u.y + '%" data-a="do=sumpull&i=' + q.n + '"><b>' + q.n + '.' + (k + 1) + '</b>' + (k === q.subs.length - 1 ? '<span>' + sign(q.pts) + '</span>' : '') + '</button>').join('')
          : '<button class="spin ' + (q.pts < 0 ? 'neg' : 'pos') + (q.sel ? ' sel' : '') + (q.boss ? ' boss' : '') + '" style="left:' + q.x + '%;top:' + q.y + '%" data-a="do=sumpull&i=' + q.n + '"><b>' + q.n + '</b><span>' + sign(q.pts) + '</span></button>').join('') + '</div>'
        + '<div class="slegend">' + esc(s.t.sum_legend) + '</div>';
    }
    h += '</div><div class="spanel sfeed"><h2>' + esc(S.pull_title) + '</h2><div class="ssm">' + esc(s.t.sum_pull_n) + '</div>'
      + (S.packs && S.packs.length ? '<div class="swhy"><div class="xh">' + esc(s.t.packs_t) + '</div>' + S.packs.map(x => '<div class="srow"><span>' + esc(x) + '</span></div>').join('') + '</div>' : '')
      + S.feed.map(f => feedRow(f, s.sel, 'srow')).join('')
      + (S.pull_lines && S.pull_lines.length ? '<div class="swhy"><div class="xh">' + esc(s.t.sum_pull_why) + '</div>' + S.pull_lines.map(l => '<div class="srow"><span>' + esc(l[1]) + '</span><b class="' + cls(l[0]) + '">' + sign(l[0]) + '</b></div>').join('') + '</div>' : '')
      + '<div class="srow stotal"><span>' + esc(s.t.sum_pull_total) + '</span><b class="' + cls(S.pull_pts) + '">' + sign(S.pull_pts) + '</b></div></div></section>';
    h += '<section class="spanel"><h2>' + esc(s.t.sum_pulls_t) + '</h2><table><thead><tr><th>' + esc(s.t.th_n) + '</th><th>' + esc(s.t.th_pull) + '</th><th>' + esc(s.t.th_dur) + '</th><th>' + esc(s.t.th_forces) + '</th><th>' + esc(s.t.th_pts) + '</th><th>' + esc(s.t.th_note) + '</th></tr></thead><tbody>'
      + S.rows.map(r => '<tr class="' + (r.sel ? 'sel' : '') + '" data-a="do=sumpull&i=' + r.n + '"><td>' + r.n + '</td><td>' + esc(r.name) + '</td><td>' + r.dur + '</td><td>' + esc(r.forces) + '</td><td class="' + cls(r.pts) + '">' + sign(r.pts) + '</td><td>' + esc(r.note) + '</td></tr>').join('') + '</tbody></table></section>';
    if (S.kicks && S.kicks.length) h += '<section class="spanel"><h2>' + esc(s.t.sum_kicks_t) + '</h2><table class="ktab"><thead><tr><th>' + esc(s.t.th_cast) + '</th><th>' + esc(s.t.th_kicked) + '</th><th>' + esc(s.t.th_passed) + '</th><th>' + esc(s.t.th_ready) + '</th></tr></thead><tbody>'
      + S.kicks.map(r => '<tr><td>' + esc(r.name) + '</td><td>' + esc(r.by) + '</td><td class="' + (r.passed ? 'minus' : '') + '">' + r.passed + '</td><td>' + esc(r.ready) + '</td></tr>').join('') + '</tbody></table></section>';
    h += '<section class="sbot"><div class="spanel sfix"><h2>' + esc(s.t.sum_fix) + '</h2>' + (S.fixes.length ? '<ol>' + S.fixes.map(f => '<li>' + esc(f) + '</li>').join('') + '</ol>' : '<div class="ssm">' + esc(s.t.sum_none) + '</div>')
      + '<div class="slinks"><button class="glass slnk sacc" data-a="do=sum">' + esc(s.t.sum_back2) + '</button>' + w.links.map((l, i) => '<a class="glass slnk" href="' + l[1] + '" target="_blank" rel="noopener"><span class="dot" style="background:' + (i ? '#FAB700' : '#BFD3E6') + '"></span>' + (i ? 'WoWAnalyzer' : 'Warcraft Logs') + '</a>').join('')
      + (S.cmp_open ? '' : '<button class="glass slnk" data-a="do=cmp">' + esc(s.t.cmp_btn) + '</button>') + '</div>'
      + (S.cmp ? '<div class="scmp"><a class="scmp-hide" data-a="do=cmp">' + esc(s.t.cmp_hide) + '</a>' + (S.cmp.none ? '<div class="ssm">' + esc(S.cmp.none) + '</div>' : '<h2>' + esc(S.cmp.verdict) + '</h2><div class="ssm">' + esc(S.cmp.title) + '</div>'
          + S.cmp.lines.map(l => '<div class="srow"><span>' + esc(l) + '</span></div>').join('')
          + (S.cmp.repeat.length ? '<div class="xh minus">' + esc(s.t.cmp_repeat) + '</div>' + S.cmp.repeat.map(l => '<div class="srow"><span>' + esc(l) + '</span></div>').join('') : '')
          + (S.cmp.fixed.length ? '<div class="xh plus">' + esc(s.t.cmp_fixed) + '</div><div class="srow"><span>' + esc(S.cmp.fixed.join(', ')) + '</span></div>' : '')
          + (S.cmp.fresh.length ? '<div class="xh minus">' + esc(s.t.cmp_new) + '</div><div class="srow"><span>' + esc(S.cmp.fresh.join(', ')) + '</span></div>' : '')) + '</div>' : '')
      + '</div>'
      + '<div class="spanel sgear"><h2>' + esc(s.t.sum_gear_t) + '</h2>' + S.gear.map(g => '<div class="srow"><span class="' + g[0] + '">' + esc(g[1]) + '</span></div>').join('') + '</div></section>';
    h += '</div>';
  } else {
    h += '<div class="party">' + s.roster.map(r => '<button class="glass tile' + (r.sel ? ' sel' : '') + '" data-a="do=pick&g=' + encodeURIComponent(r.g) + '" aria-label="' + esc(r.name) + '">'
      + '<span class="badge" style="background:' + r.bg + ';color:' + r.fg + '">' + esc(r.abbr) + (src => src ? '<img src="' + src + '" alt="" onerror="badIcon(this)">' : '')(r.icons.find(u => !badIcons.has(u))) + '</span><span class="pts ' + cls(r.pts) + '">' + sign(r.pts) + '</span></button>').join('') + '</div>';
    const p = s.pull;
    h += '<div class="head"><div><small>' + esc(p.header) + '</small><h1>' + esc(p.name) + '</h1></div><div class="big ' + (p.pts < 0 ? 'minus' : 'plus') + '">' + sign(p.pts) + '</div></div>';
    h += '<div class="stats">' + p.quick.map(q => '<div class="stat"><span>' + esc(q[0]) + '</span><b>' + esc(q[1]) + '</b></div>').join('') + '</div>';
    if (p.deaths.length && !s.show_feed) {
      h += '<div class="panel"><h2 class="minus">' + esc(p.deaths_title) + '</h2>' + (p.wipe ? '<div class="row"><span>' + esc(p.wipe) + '</span></div>' : '')
        + p.deaths.map(d => '<details data-d="' + d.id + '"' + (openDeaths.has(d.id) ? ' open' : '') + '><summary><span><b>' + esc(d.title) + '</b>' + (d.cause ? '<br>' + esc(d.cause) : '') + '</span></summary>'
          + (d.resp ? '<small>' + esc(d.resp) + '</small>' : '') + '<small>' + esc(d.hits.length ? s.t.d_hits : s.t.d_nohits) + '</small>'
          + d.hits.map(x => '<div class="row"><i>' + x[0] + '</i><span>' + esc(x[1]) + '</span><b>' + esc(x[2]) + '</b></div>').join('')
          + '<small>' + esc(s.t.d_group) + '</small>' + d.group.map(x => '<div class="row"><span><b>' + esc(x[0]) + '</b>: <span class="' + (x[2] ? '' : 'muted') + '">' + esc(x[1]) + '</span></span></div>').join('') + '</details>').join('') + '</div>';
    }
    if (s.show_feed) {
      h += '<div class="panel"><h2 class="muted">' + esc(s.t.feed_title) + '</h2>' + (p.feed.length ? p.feed.map(f => feedRow(f, s.sel, 'row')).join('') : '<small>' + esc(s.t.feed_empty) + '</small>') + '</div>';
    } else {
      for (const blk of [p.lost, p.earned]) if (blk.items.length)
        h += '<div class="panel"><h2 class="' + blk.cls + '">' + esc(blk.title) + '</h2>' + blk.items.map(x => '<div class="row"><span>' + esc(x[0]) + '</span><b class="' + blk.cls + '">' + sign(x[1]) + '</b></div>').join('') + '</div>';
      h += '<div class="panel"><small>' + esc(s.t.tip_title) + '</small><div class="row"><span>' + esc(p.tip) + '</span></div></div>';
    }
    const rt = p.route;
    if (rt && rt.pulls.length && !s.show_feed) {
      const pts = rt.pulls.filter(q => q.placed).flatMap(q => q.subs.length ? q.subs : [q]).map(q => q.x * 3.64 + ',' + q.y * 2.43).join(' ');
      h += '<div class="panel route"><div class="row"><span><b>' + esc(rt.title) + '</b><br><small>' + esc(rt.forces) + '</small></span></div>'
        + '<div class="mapbox"><img src="' + rt.img + '" alt=""><svg viewBox="0 0 364 243" preserveAspectRatio="none"><polyline points="' + pts + '"/></svg>'
        + rt.pulls.filter(q => q.placed).flatMap(q => q.subs.length ? q.subs.map((u, k) => Object.assign({}, q, u, {lab: q.n + '.' + (k + 1), sub: true})) : [Object.assign({}, q, {lab: '' + q.n})]).map(q => '<button class="pin ' + (q.pts < 0 ? 'neg' : 'pos') + (q.sel ? ' sel' : '') + (q.boss ? ' boss' : '') + (q.sub ? ' sub' : '') + '" style="left:' + q.x + '%;top:' + q.y + '%" data-a="do=pullsel&i=' + q.n + '" aria-label="' + q.lab + '">' + q.lab + '</button>').join('')
        + '</div></div>';
    }
    const w = p.wcl;
    h += '<div class="panel wcl"><div class="row"><span><b>' + esc(s.t.wcl_title) + '</b>' + (w.note ? '<br><small>' + esc(w.note) + '</small>' : '') + '</span>'
      + (w.value !== null ? '<b class="wclv" style="color:' + wclColor(w.value) + '">' + (w.forecast ? '≈' : '') + w.value + '</b>' : '') + '</div>'
      + (w.links.length ? '<div class="links">' + w.links.map((l, i) => '<a class="glass lnk" title="' + esc(l[0]) + '" href="' + l[1] + '" target="_blank" rel="noopener"><span class="dot" style="background:' + (i ? '#FAB700' : '#BFD3E6') + '"></span>' + (i ? 'WoWAnalyzer' : 'Warcraft Logs') + '</a>').join('') + '</div>' : '') + '</div>';
    h += '<div class="bottom"><div class="scoreline"><span>' + esc(s.t.key_score) + '</span><b>' + esc(p.score_text) + '</b></div><div class="bar"><div style="width:' + p.score + '%"></div></div>'
      + '<div class="btnrow"><button class="glass btn" data-a="do=feed">' + esc(s.show_feed ? s.t.btn_back : s.t.btn_feed) + '</button><button class="glass btn" data-a="do=sum">' + esc(s.t.sum_btn) + '</button></div></div>';
  }
  document.getElementById('app').innerHTML = h;
  const wantWide = !!(s.show_sum && s.summary);
  if (wantWide !== wasWide) {
    wasWide = wantWide;
    try {
      if (wantWide) { narrowSize = [window.outerWidth, window.outerHeight]; window.resizeTo(Math.min(1280, screen.availWidth), Math.min(1000, screen.availHeight)); }
      else if (narrowSize) window.resizeTo(narrowSize[0], narrowSize[1]);
    } catch (e) {}
  }
  // в бою окно ужимается по высоте до плашки, после боя возвращается прежний размер
  try {
    if (s.combat) {
      if (!combatSize) combatSize = [window.outerWidth, window.outerHeight];
      const kids = [...document.querySelectorAll('.wrap > *')];
      const bottom = Math.max(...kids.map(el => el.getBoundingClientRect().bottom)) + 18;
      const want = Math.round(bottom + (window.outerHeight - window.innerHeight));
      if (Math.abs(window.outerHeight - want) > 6) window.resizeTo(window.outerWidth, want);
    } else if (combatSize) {
      window.resizeTo(combatSize[0], combatSize[1]);
      combatSize = null;
    }
  } catch (e) {}
}
async function call(q) { try { render(await (await fetch(q)).json()); } catch (e) {} }
let themeTimer = 0;
document.addEventListener('input', e => {
  const k = e.target.dataset && e.target.dataset.th;
  if (!k) return;
  clearTimeout(themeTimer);
  const q = '/a?do=theme&' + k + '=' + encodeURIComponent(e.target.value);
  themeTimer = setTimeout(() => fetch(q).then(r => r.json()).then(s => applyTheme(s.theme)), 60);
});
document.addEventListener('click', e => {
  const wb = e.target.closest('[data-w]');
  if (wb) {
    const q = new URLSearchParams({do: 'wcl', wcl_id: document.getElementById('wid').value, wcl_secret: document.getElementById('wsec').value, wcl_region: document.getElementById('wreg').value});
    menuOpen = false; last = ''; call('/a?' + q.toString()); return;
  }
  if (e.target.closest('.menu') && !e.target.closest('[data-a]')) return;   // выбор цвета и шрифта не закрывает меню
  if (e.target.closest('details')) return;                                  // раскрытие разбора смерти страницу не перерисовывает
  const m = e.target.closest('[data-m]'), a = e.target.closest('[data-a]');
  if (m) { menuOpen = !menuOpen; last = ''; call('/state'); return; }
  if (menuOpen) { menuOpen = false; last = ''; }
  if (a) call('/a?' + a.dataset.a); else call('/state');
});
setInterval(() => call('/state'), 500);
call('/state');
</script></body></html>
'''.replace('__RUNES__', RUNES)

# Официальные значки классов не хранятся в программе: окно загружает их с Wowhead, запасной адрес у Blizzard.
# Если значок не загрузился, на его месте остаётся текстовая плашка.
ICON_URLS = ('https://wow.zamimg.com/images/wow/icons/large/classicon_%s.jpg',      # Wowhead
             'https://render.worldofwarcraft.com/us/icons/56/classicon_%s.jpg')  # сервер Blizzard, запасной
CLASS_ICON = {'dk': 'deathknight', 'dh': 'demonhunter', 'dru': 'druid', 'evo': 'evoker', 'hun': 'hunter', 'mag': 'mage', 'mnk': 'monk',
              'pal': 'paladin', 'pri': 'priest', 'rog': 'rogue', 'sha': 'shaman', 'wlk': 'warlock', 'war': 'warrior'}
FONTS = ('Jost', 'Nunito', 'Comfortaa', 'Philosopher', 'Cormorant Garamond', 'Tenor Sans',
         'Poiret One', 'Montserrat Alternates', 'Raleway', 'Manrope', 'Rubik', 'Marmelad', 'Forum', 'El Messiri', 'Alegreya Sans', 'Golos Text', 'Onest', 'Lora')
THEME = {'bg': '#9C86C9', 'btn': '#2A1840', 'font': 'El Messiri'}
HEX = re.compile(r'^#[0-9a-fA-F]{6}$')
STATIC_KEYS = ('wcl_title', 'wcl_open', 'wa_open', 'wcl_id', 'wcl_secret', 'wcl_region', 'wcl_save', 'd_group', 'combat_title', 'combat_note', 'd_hits', 'd_nohits', 'th_bg', 'th_btn', 'th_font', 'th_reset', 'm_dir', 'm_file', 'first', 'feed_title', 'feed_empty', 'tip_title', 'key_score', 'btn_feed', 'btn_back', 'cmp_btn', 'cmp_hide', 'cmp_repeat', 'cmp_fixed', 'cmp_new', 'role_T', 'role_H', 'role_D', 'you', 'sum_link', 'sum_score_t', 'sum_score_d', 'sum_score_n', 'cat_surv', 'cat_rot', 'cat_util', 'cat_mech', 'sum_pull_n', 'sum_pull_total', 'sum_pull_why', 'packs_t', 'cf_label', 'cf_of', 'cf_pull', 'sum_kicks_t', 'th_cast', 'th_kicked', 'th_passed', 'th_ready', 'th_forces', 'sum_pulls_t', 'th_n', 'th_pull', 'th_dur', 'th_pts', 'th_note', 'sum_fix', 'sum_gear_t', 'sum_back2', 'sum_legend',  'sum_btn', 'sum_back', 'sum_title', 'sum_group', 'sum_cols', 'sum_mistakes', 'sum_deaths_title', 'sum_none', 'up_auto', 'up_pick', 'upd_get')


class Controller:
    def __init__(self):
        self.lock = threading.RLock()
        self.cfg = load_cfg()
        self.dir = self.cfg.get('dir') or (find_log_dirs() or [None])[0]
        self.engine = self._new_engine()
        self.tail = None
        self.replay = False
        self.sel_player = None
        self.sel_pull = None      # None = следить за последним
        self.show_feed = False
        self.dialog = None        # 'dir' или 'file': окно выбора открывает главный поток
        self.err = None
        self.bags = {}
        self.sum_pull = None
        self.names = ItemNames(self.cfg)
        self.tips = SpellTips(self.cfg)
        self.tree = TalentTree()
        self.last_data = time.time()
        self.last_scan = self.last_bags = 0
        self.last_seen = None     # когда страница последний раз спрашивала состояние
        self.key_seq = 0
        self.wcl = WCL(self.cfg)
        self.wcl_key = None
        self.set_lang(self.cfg.get('lang') or system_lang())
        self.open_live()

    def _known(self):
        """Способности, которые игроки уже нажимали в прошлых сессиях: считаем их готовыми."""
        return {g: {sid: -1e9 for sid in ids} for g, ids in self.cfg.get('known', {}).items()}

    def _new_engine(self):
        old = getattr(self, 'engine', None)
        if old is not None:
            self.cfg['aliases'] = old.aliases
            self._merge_unknown(old)
        return Engine(self.cfg.get('kickable', ()), self._known(), self.cfg.get('aliases', {}))

    def _merge_unknown(self, eng):
        base = self.cfg.setdefault('unknown_hits', {})
        for key, (name, n, dmg) in eng.unknown.items():
            b = base.setdefault(key, [name, 0, 0])
            b[1] += n
            b[2] += dmg
        eng.unknown = {}

    def set_lang(self, code):
        global LANG
        LANG = code if code in LANGS else 'en'
        self.cfg['lang'] = LANG

    def open_live(self):
        self.replay = False
        path = newest_log(self.dir) if self.dir else None
        self.tail = Tail(path, False, resume_offset(path)) if path else None
        self.addon = install_addon(self.dir)

    def use_dir(self, d):
        self.dir = self.cfg['dir'] = d
        self.engine = self._new_engine()
        self.sel_pull = None
        self.open_live()

    def use_file(self, f):
        self.engine = self._new_engine()
        self.sel_pull = None
        self.tail, self.replay = Tail(f, True), True

    def save(self):
        self.cfg['kickable'] = sorted(self.engine.kickable)
        self.cfg['known'] = {g: sorted(v) for g, v in self.engine.known.items()}
        self.cfg['aliases'] = self.engine.aliases
        self._merge_unknown(self.engine)
        save_cfg(self.cfg)

    def tick(self):
        now = time.time()
        with self.lock:
            try:
                if not self.replay and self.dir and now - self.last_scan > 3:
                    self.last_scan = now
                    path = newest_log(self.dir)
                    if path and (self.tail is None or path != self.tail.path):
                        self.tail = Tail(path, self.tail is not None)
                if self.dir and now - self.last_bags > 5:
                    self.last_bags = now
                    self.bags = read_bags(self.dir)
                lines = self.tail.read() if self.tail else []
                if lines:
                    self.last_data = now
                    feed = self.engine.feed
                    for ln in lines:
                        feed(ln)
                elif now - self.last_data > (CLEAR_GAP + 0.5 if self.engine.cur is not None and self.engine.cur.cleared is not None else 12):
                    self.engine.idle()
                if self.engine.key_seq != self.key_seq:      # новый ключ или перезапуск: показываем последний пулл
                    self.key_seq, self.sel_pull, self.show_feed = self.engine.key_seq, None, False
                    self.show_sum, self.sum_shown = False, False
                k = self.engine.key
                if k and k['t1'] is not None and k['ok'] is not None and not getattr(self, 'sum_shown', False):
                    self.show_sum = self.sum_shown = True   # ключ закончился: один раз сами открываем итоги
                    self.sum_pull = None
                    hist = self.cfg.setdefault('key_hist', {})
                    for g in self.engine.active:
                        sc, _t = self.engine.key_score(g)
                        q_ = self.engine.players.get(g)
                        if sc is not None and q_:
                            hist.setdefault(q_.name, []).append([k['t0'], sc])
                            hist[q_.name] = hist[q_.name][-20:]
                    self._save_record()
                    save_cfg(self.cfg)
                    self.wcl.result, self.wcl.code, self.wcl.status = {}, None, ''
                    self._prefetched = False
                if not getattr(self, '_prefetched', True) and self.engine.key and self.engine.active:
                    self._prefetched = True
                    self.wcl.prefetch(self._thr_jobs())
                self._wcl_tick(now)
                self.err = None
            except Exception as e:  # окно должно жить, даже если строка лога неожиданная
                self.err = tr('read_err', e)

    def _wcl_tick(self, now):
        """Ключ закончился: раз в минуту, до 20 минут, спрашиваем Warcraft Logs, пока не придут перцентили."""
        e, k = self.engine, self.engine.key
        if not (k and k['t1'] and self.wcl.ready() and e.me in e.players) or self.wcl.result:
            return
        if self.wcl_key != (k['name'], k['t0']):
            self.wcl_key, self.wcl_started = (k['name'], k['t0']), now
        if now - self.wcl_started > 1200 or now - self.wcl.last_try < 60:
            return
        self.wcl.fetch(e.players[e.me].name, self.wcl_started - (k['t1'] - k['t0']) - 300)

    def _wcl_store(self):
        """Пары «урон в секунду → перцентиль WCL» по спекам: из них строится прогноз лога во время следующих ключей."""
        e = self.engine
        if not self.wcl.result or getattr(self, '_stored_for', None) == self.wcl.code:
            return
        self._stored_for = self.wcl.code
        calib = self.cfg.setdefault('wcl_calib', [])
        for g, pl in e.players.items():
            r = self.wcl.result.get(pl.short)
            if r and pl.spec_id and g in e.active:
                dps = self._key_rate(g, pl)
                if dps:
                    calib.append([pl.spec_id, round(dps), r[0]])
        self.cfg['wcl_calib'] = calib[-600:]
        save_cfg(self.cfg)

    def _route(self):
        """Ставит пуллы на карту MDT: для каждого убитого моба берёт ближайшую ещё не занятую точку этого моба."""
        e, k = self.engine, self.engine.key
        d = MDT.get(str(k.get('cm'))) if k else None
        if not d:
            return None
        by_id = {}
        for m in d['mobs']:
            by_id.setdefault(str(m['id']), []).append(m)
        used, pos, pulls, done = set(), list(d['entrance'] or [420, -280]), [], 0
        for p in e.pulls:
            groups = [kl for _, kl in p.packs] if p.packs else [p.kills]
            subs, all_pts, all_forces = [], [], 0
            for kl in groups:
                pts, forces = self._place(kl, by_id, used, pos)
                if pts:
                    pos = [sum(c[0] for c in pts) / len(pts), sum(c[1] for c in pts) / len(pts)]
                    subs.append({'x': round(pos[0] / 840 * 100, 2), 'y': round(-pos[1] / 560 * 100, 2),
                                 'forces': round(100 * forces / d['total'], 1) if d['total'] else 0})
                all_pts += pts
                all_forces += forces
            done += all_forces
            if all_pts:
                pos = [sum(c[0] for c in all_pts) / len(all_pts), sum(c[1] for c in all_pts) / len(all_pts)]
            pulls.append({'n': p.n, 'x': round(pos[0] / 840 * 100, 2), 'y': round(-pos[1] / 560 * 100, 2), 'placed': bool(all_pts),
                          'forces': round(100 * all_forces / d['total'], 1) if d['total'] else 0, 'boss': p.boss,
                          'subs': subs if len(subs) > 1 else []})
        return {'img': '/map/%s.jpg' % d['key'], 'pulls': pulls, 'total': round(100 * done / d['total'], 1) if d['total'] else 0}

    @staticmethod
    def _place(kills, by_id, used, pos):
        pts, forces = [], 0
        for npc in kills:
            best = None
            for m in by_id.get(npc, ()):
                for ci, c in enumerate(m['clones']):
                    key_ = (m['id'], ci)
                    if key_ in used:
                        continue
                    dist = (c[0] - pos[0]) ** 2 + (c[1] - pos[1]) ** 2
                    if best is None or dist < best[0]:
                        best = (dist, key_, c, m['count'])
            if best:
                used.add(best[1])
                pts.append(best[2])
                forces += best[3]
        return pts, forces

    def _thr_jobs(self):
        e, k = self.engine, self.engine.key
        d = MDT.get(str(k.get('cm'))) if k else None
        if not d:
            return []
        jobs = []
        for g in e.active:
            pl = e.players.get(g)
            if pl and pl.spec_id in SPEC_ORDER and pl.cls in CLS_ORDER:
                cls_slug = CLS_NAMES['en'][CLS_ORDER.index(pl.cls)].replace(' ', '')
                spec_slug = SPEC_NAMES['en'][SPEC_ORDER.index(pl.spec_id)].replace(' ', '')
                jobs.append((d['name'], cls_slug, spec_slug, k['level'], 'hps' if pl.role == H else 'dps'))
        return jobs

    def _wcl_forecast(self, pl):
        """Прогноз перцентиля Warcraft Logs по рейтингам самого Warcraft Logs, иначе по прошлым ключам игрока."""
        e, k = self.engine, self.engine.key
        d = MDT.get(str(k.get('cm'))) if k else None
        if not k or not e.pulls:
            return None, ''
        elapsed = max(1.0, (k['t1'] or e.last_t) - k['t0'])
        heal = pl.role == H
        rate = sum((p.stats[pl.guid].heal if heal else p.stats[pl.guid].dmg) for p in e.pulls if pl.guid in p.stats) / elapsed
        if d and pl.spec_id in SPEC_ORDER and pl.cls in CLS_ORDER:
            key = '%s|%s|%s|%s|%s' % (d['name'], CLS_NAMES['en'][CLS_ORDER.index(pl.cls)].replace(' ', ''),
                                      SPEC_NAMES['en'][SPEC_ORDER.index(pl.spec_id)].replace(' ', ''), k['level'], 'hps' if heal else 'dps')
            hit = self.cfg.get('wcl_thr', {}).get(key)
            if hit and hit['pts']:
                v = wcl_from_thresholds(hit['pts'], rate)
                if v is not None:
                    return v, 'wcl'
        v = wcl_predict(self.cfg.get('wcl_calib', []), pl.spec_id, self._key_rate(pl.guid, pl))
        return v, ('own' if v is not None else '')

    def _key_rate(self, g, pl):
        e = self.engine
        heal = pl.role == H
        tot = sum((p.stats[g].heal if heal else p.stats[g].dmg) for p in e.pulls if g in p.stats)
        dur = sum(p.dur for p in e.pulls if g in p.stats)
        return tot / dur if dur > 5 else 0

    def action(self, q):
        do = q.get('do', [''])[0]
        with self.lock:
            n = len(self.engine.pulls)
            if do == 'prev' and n:
                self.sel_pull = max(0, (n - 1 if self.sel_pull is None else self.sel_pull) - 1)
            elif do == 'next' and self.sel_pull is not None:
                self.sel_pull += 1
                if self.sel_pull >= n - 1:
                    self.sel_pull = None
            elif do == 'pullsel':
                self.show_sum = False
                try:
                    i = int(q.get('i', ['0'])[0]) - 1
                    self.sel_pull = None if i >= n - 1 else max(0, i)
                except ValueError:
                    pass
            elif do == 'pick':
                self.sel_player = q.get('g', [''])[0]
            elif do == 'feed':
                self.show_feed = not self.show_feed
                self.show_sum = False
            elif do == 'sum':
                self.show_sum = not getattr(self, 'show_sum', False)
                self.show_feed = False
            elif do == 'sumpick':
                self.sel_player = q.get('g', [''])[0]
            elif do == 'cmp':
                self.show_cmp = not getattr(self, 'show_cmp', False)
            elif do == 'sumpull':
                try:
                    self.sum_pull = max(0, min(n - 1, int(q.get('i', ['1'])[0]) - 1))
                except ValueError:
                    pass
            elif do == 'lang':
                self.set_lang(q.get('v', ['en'])[0])
            elif do == 'theme':
                th = dict(THEME, **self.cfg.get('theme', {}))
                for k in ('bg', 'btn'):
                    v = q.get(k, [''])[0]
                    if HEX.match(v):
                        th[k] = v
                if q.get('font', [''])[0] in FONTS:
                    th['font'] = q['font'][0]
                self.cfg['theme'] = th
                save_cfg(self.cfg)
            elif do == 'theme_reset':
                self.cfg['theme'] = dict(THEME)
                save_cfg(self.cfg)
            elif do == 'wcl':
                for k in ('wcl_id', 'wcl_secret', 'wcl_region'):
                    v = q.get(k, [''])[0].strip()
                    if v:
                        self.cfg[k] = v
                self.wcl.token = None
                self.wcl.last_try = 0
                save_cfg(self.cfg)
            elif do in ('dir', 'file', 'uploader'):
                self.dialog = do
            elif do == 'update' and getattr(self, 'update', None):
                webbrowser.open(self.update['url'])
            elif do == 'up_auto':
                self.cfg['wcl_autostart'] = not self.cfg.get('wcl_autostart', True)
                save_cfg(self.cfg)
                self.up_status = start_uploader(self.cfg) if os.name == 'nt' else 'up_missing'

    def status(self):
        e = self.engine
        if self.err:
            return self.err, False
        if self.tail is None:
            return tr('no_log'), False
        s = []
        if e.key:
            k = e.key
            s.append('%s +%s' % (k['name'], k['level']))
            s.append(clock((k['t1'] or e.last_t) - k['t0']) + (' · ' + tr('done') if k['t1'] else ''))
        if self.replay and self.tail.progress() < 1:
            s.append(tr('parsing', round(self.tail.progress() * 100)))
        if e.cur is not None:
            s.append(tr('fighting', len(e.pulls) + 1, clock(e.cur.last - e.cur.t0)))
        elif not e.pulls and not e.key:
            s.append(tr('waiting'))
        return ' · '.join(s), e.cur is not None

    def explain(self, sid, kind, g, nm=''):
        """Пояснение к строке ленты: что это за способность, что надо было сделать, чем мог игрок,
        для своих способностей: связанный талант, что она дала в ключе и что было бы с другим талантом."""
        e = self.engine
        pl = e.players.get(g)
        self.tree.ensure()
        tip = self.tips.get(sid)
        blocks, ready = [], True
        if tip is None:
            desc = tr('x_nodesc') if self.tips.failed_for(sid) else tr('x_loading')
            ready = self.tips.failed_for(sid)
        else:
            desc = tip[1] or tr('x_nodesc')
        name = (tip or [''])[0] or nm or e.names.get(str(sid)) or '#%s' % sid
        logname = nm or e.names.get(str(sid)) or name   # название на языке клиента игры, как в журнале
        if kind in ('kick', 'avoid', 'cc'):
            blocks.append((tr('x_what'), desc))
            blocks.append((tr('x_do'), tr({'kick': 'x_do_kick', 'avoid': 'x_do_avoid', 'cc': 'x_do_cc'}[kind])))
            if pl:
                spec = ABIL.get(pl.spec_id, {})
                known = e.known.get(g, {})
                if kind == 'kick':
                    tools = [tr('x_kick', e.names.get(k_) or k_, cd) for k_, cd in KICKS.items() if k_ in e.kick.get(g, ('',))[:1] or k_ in known]
                elif kind == 'avoid':
                    tools = sorted({v[0] for k_, v in spec.items() if v[1] == 'D'} | {RACIALS[k_][0] for k_ in known if k_ in RACIALS and RACIALS[k_][1] == 'D'})
                else:
                    seen = {nm for p in e.pulls for t, gg, nm, kd in p.timeline if gg == g and kd == 'U'}
                    tools = sorted(seen)
                blocks.append((tr('x_tools', pl.short), ', '.join(tools) if tools else tr('x_none')))
        elif kind in ('kick_done', 'dispel_done'):
            blocks.append((tr('x_what'), desc))
            blocks.append((tr('x_do'), tr('x_good')))
        else:
            blocks.append((tr('x_how'), desc))
            if pl:
                # таланты: сам талант этой способности и взятые таланты, в описании которых она упоминается
                related, alts = [], []
                for node, entry, rank in pl.talents:
                    info = self.tree.info(entry)
                    if not info:
                        continue
                    if str(info.get('spell')) == str(sid):
                        related.append((info['name'], ''))
                        alts += [(info['name'], a) for a in info.get('alts', [])]
                        continue
                    ttip = self.tips.get(info['spell']) if info.get('spell') else None
                    if ttip and name and (name.lower() in ttip[1].lower() or logname.lower() in ttip[1].lower()):
                        related.append((info['name'], ttip[1][:220]))
                        alts += [(info['name'], a) for a in info.get('alts', [])]
                blocks.append((tr('x_tal'), ' · '.join(n_ + (': ' + d_ if d_ else '') for n_, d_ in related[:2]) if related else tr('x_notal')))
                casts = sorted(t for p in e.pulls for t, gg, nm_, kd in p.timeline if gg == g and nm_ == logname)
                cd = (ABIL.get(pl.spec_id, {}).get(str(sid)) or RACIALS.get(str(sid)) or UTIL.get(str(sid)) or [None, None, None])
                cd = cd[2] if len(cd) > 2 else None
                dts = [d['t'] for p in e.pulls for d in p.deaths if d['g'] == g]
                if cd and dts:
                    rdy = sum(1 for dt in dts if not any(dt - cd < c <= dt for c in casts))
                    blocks.append((tr('x_gave'), tr('x_used', len(casts), rdy, len(dts))))
                else:
                    blocks.append((tr('x_gave'), tr('x_used2', len(casts))))
                if alts:
                    lines = []
                    for base, a in alts[:2]:
                        at = self.tips.get(a[2]) if a[2] else None
                        lines.append(tr('x_choice', base, a[1], (at[1][:200] if at else tr('x_loading'))))
                    blocks.append((tr('x_alt'), ' '.join(lines)))
                else:
                    blocks.append((tr('x_alt'), tr('x_nochoice')))
        return {'name': name, 'ready': ready, 'blocks': blocks}

    def item_name(self, iid):
        return self.names.get(iid)

    def archon_rows(self, pl):
        """Сравнение с тем, что берут сильные игроки этого спека (Archon, ключи +7 и выше)."""
        prep, rows = pl.prep, []
        spec = ARCHON['specs'].get(str(pl.spec_id))
        if not prep or not spec:
            return rows
        E, G = ARCHON['enchants'], ARCHON['gems']
        for slot, effs in sorted(prep['ench_ids'].items()):
            for eff in effs:
                info = E.get(str(eff))
                if not info:
                    continue
                name, q, fam = info
                if q == 1 and any(v[2] == fam and v[1] == 2 for v in E.values()):
                    rows.append(('minus', tr('ench_low', tr('slot_%d' % slot), name)))
                top = spec['ench'].get(str(10 if slot == 11 else 16 if slot == 16 else slot))
                if top:
                    mine = next((x for x in top if x[0] == fam), None)
                    pop = mine[1] if mine else 0
                    if top[0][0] != fam and top[0][1] >= 30 and pop < 10:
                        rows.append(('minus', tr('ench_rare', tr('slot_%d' % slot), name, pop, top[0][2], top[0][1])))
        gems = [(slot, g) for slot, gs in prep['gem_ids'].items() for g in gs]
        epic = [x for x in spec['gem_epic'] if x[1] >= 20]
        have_epic = any(str(g) in G and G[str(g)][2].endswith('EVERSONG_DIAMOND') for _s, g in gems)
        sockets = sum(prep['sockets'].values()) or len(gems)
        if epic and sockets and not have_epic:
            rows.append(('minus', tr('gem_no_epic', self._gem_name(epic[0][0]), epic[0][1])))
        top = [x for x in spec['gem'] if x[1] >= 25]
        for slot, g in gems:
            info = G.get(str(g))
            if not info:
                continue
            name, q, fam = info
            if q == 1 and any(v[2] == fam and v[1] == 2 for v in G.values()):
                rows.append(('minus', tr('gem_low', name)))
            if not fam.endswith('EVERSONG_DIAMOND') and top and fam not in [x[0] for x in spec['gem']]:
                rows.append(('muted', tr('gem_rare', name, self._gem_name(top[0][0]), top[0][1])))
        # гнездо Miasmic Jewelbinder: только на вещах, которые сильные игроки этого спека действительно носят
        for slot in JEWELBINDER_SLOTS:
            iid = prep['ids'].get(slot)
            if not iid or prep['sockets'].get(slot):
                continue
            pop = dict((a, b) for a, b in spec['gear'].get(str(slot), ())).get(iid, 0)
            if pop >= 10:
                self.names.want(iid)
                rows.append(('minus', tr('socket_add', tr('slot_%d' % slot), self.item_name(iid) or '#%d' % iid, pop)))
        return rows

    @staticmethod
    def _gem_name(fam):
        for v in ARCHON['gems'].values():
            if v[2] == fam:
                return v[0]
        return fam.title().replace('_', ' ')

    def gear_rows(self, pl):
        prep, rows = pl.prep, []
        if prep:
            if prep['ench']:
                rows.append(('minus', tr('gear_ench', ', '.join(tr('slot_%d' % i) for i in prep['ench']))))
            if prep['gems']:
                rows.append(('minus', tr('gear_gem', ', '.join(tr('slot_%d' % i) for i in prep['gems']))))
            rows += self.archon_rows(pl)
            if not rows:
                rows.append(('plus', tr('gear_ok')))
        mine = self.bags.get(pl.name.lower().replace(' ', ''))
        worn = [x for x in mine or () if x[0] == 'E' and x[1] == 'INVTYPE_TRINKET']
        spare = [x for x in mine or () if x[0] == 'B' and x[1] == 'INVTYPE_TRINKET']
        if worn:
            rows.append(('', tr('gear_trinkets', ' · '.join('%s (%d)' % (x[4] or '#%d' % x[2], x[3]) for x in worn))))
        elif prep and prep['trinkets']:
            rows.append(('', tr('gear_trinkets', ' · '.join('%s (%d)' % (self.item_name(x[0]) or '#%d' % x[0], x[1]) for x in prep['trinkets']))))
        if spare:
            low = min((x[3] for x in worn), default=0)
            better = [x for x in spare if x[3] > low]
            if better:
                rows.append(('minus', tr('bag_better', ' · '.join('%s (%d)' % (x[4] or '#%d' % x[2], x[3]) for x in better))))
            rest = [x for x in spare if x not in better]
            if rest:
                rows.append(('muted', tr('bag_trinkets', ' · '.join('%s (%d)' % (x[4] or '#%d' % x[2], x[3]) for x in rest))))
        elif pl.guid == self.engine.me and mine is None:
            rows.append(('muted', tr('bag_none')))
        elif mine is None:
            rows.append(('muted', tr('bag_other_none')))
        if pl.swaps:
            names = {x[2]: x[4] for x in mine or () if x[4]}
            for sw in pl.swaps[-4:]:
                for it in (sw[3], sw[4]):
                    if it[0] and it[0] not in names and self.item_name(it[0]):
                        names[it[0]] = self.item_name(it[0])
                rows.append(('', str(Engine.swap_text(sw, names))))
        if not rows:
            rows.append(('muted', tr('gear_none')))
        return rows

    def _route_view(self, i):
        r = self._route()
        if not r:
            return None
        for k_, p in enumerate(r['pulls']):
            p['sel'] = k_ == i
            # паки одного пулла часто стоят рядом: раздвигаем точки, чтобы номера не накрывали друг друга
            for a_, sb in enumerate(p['subs'][1:], 1):
                pv = p['subs'][a_ - 1]
                if abs(sb['x'] - pv['x']) < 8 and abs(sb['y'] - pv['y']) < 10:
                    sb['x'] = round(pv['x'] + 8, 2)
            p['pts'] = self.engine.pulls[k_].res.get(self.sel_player, {}).get('pts', 0)
        r['title'] = tr('route_title')
        r['forces'] = tr('route_forces', r['pulls'][i]['forces'], r['total']) if r['pulls'] else ''
        if r['pulls'] and r['pulls'][i]['subs']:
            r['forces'] += ' · ' + tr('route_packs', len(r['pulls'][i]['subs']))
        return r

    def _wcl_view(self, pl):
        w = self.wcl
        self._wcl_store()
        out = {'value': None, 'note': '', 'links': []}
        r = w.result.get(pl.short)
        if r:
            out['value'] = r[0]
            out['links'] = [(tr('wcl_open'), 'https://www.warcraftlogs.com/reports/%s#fight=%s' % (w.code, r[1] or 'last')),
                            (tr('wa_open'), 'https://wowanalyzer.com/report/%s/%s' % (w.code, r[1] or ''))]
            return out
        guess, src = self._wcl_forecast(pl)
        if not w.ready():
            out['note'] = tr('wcl_setup')
        elif w.status.startswith('wcl_err:'):
            out['note'] = tr('wcl_err', w.status[8:])
        elif w.status == 'wcl_noreport':
            out['note'] = tr('wcl_noreport')
        else:
            out['note'] = tr('wcl_wait')
        if guess is not None:
            out['value'] = guess
            out['forecast'] = True
            out['note'] = tr('wcl_fc_wcl' if src == 'wcl' else 'wcl_fc_own') + (' · ' + out['note'] if out['note'] else '')
        if w.code:
            out['links'] = [(tr('wcl_open'), 'https://www.warcraftlogs.com/reports/%s' % w.code), (tr('wa_open'), 'https://wowanalyzer.com/report/%s' % w.code)]
        else:
            # отчёта ещё нет: ведём на страницу персонажа, там видны все его загруженные ключи
            name, _, realm = pl.name.partition('-')
            region = self.cfg.get('wcl_region', 'eu')
            slug = server_slug(re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', realm)) if realm else ''
            if name and slug:
                out['links'] = [(tr('wcl_open'), 'https://www.warcraftlogs.com/character/%s/%s/%s' % (region, slug, name.lower())),
                                (tr('wa_open'), 'https://wowanalyzer.com/character/%s/%s/%s' % (region.upper(), slug, name))]
        return out

    def state(self):
        with self.lock:
            self.last_seen = time.time()
            e = self.engine
            st, fighting = self.status()
            out = {'sel': self.sel_player or '', 'update': ({'text': tr('upd_new', self.update['ver'])} if getattr(self, 'update', None) else None),
                   'up': {'auto': self.cfg.get('wcl_autostart', True), 'status': tr(getattr(self, 'up_status', 'up_off')) if getattr(self, 'up_status', None) else ''},
                   'wcl_cfg': {'id': self.cfg.get('wcl_id', ''), 'has_secret': bool(self.cfg.get('wcl_secret')), 'region': self.cfg.get('wcl_region', 'eu')},
                   'theme': dict(THEME, **self.cfg.get('theme', {})), 'fonts': FONTS, 'lang': LANG, 'langs': list(zip(LANGS, LANG_NAMES)), 't': {k: tr(k) for k in STATIC_KEYS},
                   'status': st, 'fighting': fighting, 'show_feed': self.show_feed, 'pull': None, 'roster': []}
            if fighting:
                # Безопасный режим: пока идёт бой, окно получает только статус и таймер.
                # Баллы, разбор и живой лог обновляются после окончания пулла.
                out['combat'] = True
                cm = (e.key or {}).get('cm')
                now = forces_pct(cm, e.cur.kills) if e.cur is not None else None
                if now is not None:
                    done = sum(forces_pct(cm, q.kills) or 0 for q in e.pulls)
                    tot = min(100.0, done + now)
                    out['forces'] = {'pull': pct_s(now, True), 'total': pct_s(tot), 'frac': round(tot / 100, 4), 'done': round(min(100.0, done) / 100, 4)}
                return out
            if not e.pulls:
                return out
            i = len(e.pulls) - 1 if self.sel_pull is None else min(self.sel_pull, len(e.pulls) - 1)
            p = e.pulls[i]
            order = {T: 0, H: 1}
            roster = sorted(p.res, key=lambda g: (order.get(e.players[g].role, 2), e.players[g].short))
            if self.sel_player not in p.res:
                self.sel_player = e.me if e.me in p.res else (roster[0] if roster else None)
            for g in roster:
                pl = e.players[g]
                out['roster'].append({'g': g, 'name': pl.short, 'abbr': cls_abbr(pl.cls), 'icons': [u % CLASS_ICON[pl.cls] for u in ICON_URLS] if pl.cls in CLASS_ICON else [], 'bg': CLASSES[pl.cls][2], 'fg': CLASSES[pl.cls][3],
                                      'pts': p.res[g]['pts'], 'sel': g == self.sel_player})
            r = p.res.get(self.sel_player)
            if r is None:
                return out
            pl = e.players[self.sel_player]
            neg = [x for x in r['lines'] if x[0] < 0]
            pos = [x for x in reversed(r['lines']) if x[0] > 0]
            score, _total = e.key_score(self.sel_player)
            out['pull'] = {
                'header': tr('header', pl.short, p.n, len(e.pulls), clock(p.dur)), 'name': str(p.name), 'pts': r['pts'],
                'quick': [(str(a), str(b)) for a, b in r['quick']],
                'lost': {'title': tr('lost', -sum(x[0] for x in neg)), 'cls': 'minus', 'items': [(str(x[1]), x[0]) for x in neg]},
                'earned': {'title': tr('earned', sum(x[0] for x in pos)), 'cls': 'plus', 'items': [(str(x[1]), x[0]) for x in pos]},
                'tip': str(r['tip']), 'feed': [(clock(t), str(txt), pts) + feed_ref(txt) for t, pts, txt in r['feed'][-40:]],
                'gear_title': tr('gear') + (' · ' + tr('gear_ilvl', pl.prep['ilvl']) if pl.prep else ''), 'gear': self.gear_rows(pl),
                'deaths_title': tr('deaths'),
                'wipe': tr('wipe', e.players[p.deaths[0]['g']].short, clock(p.deaths[0]['t'] - p.t0)) if p.wipe and p.deaths else '',
                'deaths': [{'id': '%d-%d' % (p.n, k), 'title': '%s · %s' % (clock(d['t'] - p.t0), e.players[d['g']].short),
                            'cause': tr('d_cause', '; '.join(str(c) for c in d['causes'])) if d['causes'] else '',
                            'resp': tr('d_resp', ', '.join(d['resp'])) if d['resp'] else '',
                            'hits': [(clock(h[0] - p.t0), '%s · %s' % (h[1], h[2] if h[2] is not None else tr('melee')), short(h[3])) for h in d['hits']],
                            'group': [(e.players[x].short, ', '.join('%s %s' % (nm, clock(tt - p.t0)) for tt, nm in casts) or tr('d_nothing'), bool(casts))
                                      for x, casts in sorted(d['group'].items(), key=lambda kv: (kv[0] != d['g'], e.players[kv[0]].short))]}
                           for k, d in enumerate(p.deaths)],
                'wcl': self._wcl_view(pl),
                'route': self._route_view(i),
                'score': score or 0, 'score_text': '—' if score is None else tr('of100', score),
            }
            out['show_sum'] = bool(getattr(self, 'show_sum', False))
            if out['show_sum']:
                out['summary'] = self._summary()
            return out

    CATS = (('surv', ('death', 'death_def', 'death_hs', 'mit', 'ext_ready', 'gdef_ready', 'oom'), '#B8E3F2', 'shield'),
            ('rot', ('active', 'idle', 'overcap', 'cds', 'overheal', 'rem_ok', 'rem_low', 'lust_pot', 'lust_nopot'), '#F2A0B7', 'flame'),
            ('util', ('kick', 'missed', 'dispel'), '#F0D9A0', 'bolt'),
            ('mech', ('avoid', 'aggro'), '#BFE8C8', 'warn'))

    def _pstats(self, g):
        """Короткая сводка игрока за ключ: живой лог, четыре категории, потери по видам ошибок."""
        e = self.engine
        kind_cat = {kd: c[0] for c in self.CATS for kd in c[1]}
        cat_p, cat_n, cost = defaultdict(int), defaultdict(int), defaultdict(int)
        n = 0
        for p in e.pulls:
            r = p.res.get(g)
            if not r:
                continue
            n += 1
            for pts, _txt, kind in r['lines']:
                c = kind_cat.get(kind)
                if c:
                    if pts > 0:
                        cat_p[c] += pts
                    else:
                        cat_n[c] -= pts
                if pts < 0:
                    cost[kind] -= pts
        score, _t = e.key_score(g)
        cats = {c[0]: round(100 * (cat_p[c[0]] + 2 * n) / max(1, cat_p[c[0]] + cat_n[c[0]] + 2 * n)) for c in self.CATS}
        return {'score': score, 'cats': cats, 'cost': dict(cost)}

    def _save_record(self):
        """Запоминает итоги закончившегося ключа, чтобы потом сравнить с ним следующий ключ того же подземелья."""
        e, k = self.engine, self.engine.key
        if not k:
            return
        rec = {'t0': k['t0'], 'cm': str(k.get('cm')), 'name': k['name'], 'level': str(k['level']), 'ok': k['ok'],
               'date': time.strftime('%d.%m.%Y'), 'players': {}}
        for g in e.active:
            q = e.players.get(g)
            if q:
                rec['players'][q.name] = self._pstats(g)
        recs = [r for r in self.cfg.get('key_records', []) if r.get('t0') != k['t0']]
        recs.append(rec)
        self.cfg['key_records'] = recs[-60:]

    def _compare(self, pl):
        e, k = self.engine, self.engine.key
        if not k:
            return None
        prev = [r for r in self.cfg.get('key_records', []) if r.get('cm') == str(k.get('cm')) and r.get('t0') != k['t0'] and pl.name in r.get('players', {})]
        if not prev:
            return {'title': '', 'verdict': '', 'lines': [], 'none': tr('cmp_none')}
        same = [r for r in prev if r['level'] == str(k['level'])]
        r = (same or prev)[-1]
        old, new = r['players'][pl.name], self._pstats(pl.guid)
        lines = [tr('cmp_score', '—' if old['score'] is None else old['score'], '—' if new['score'] is None else new['score'])]
        for c in self.CATS:
            lines.append(tr('cmp_cat', tr('cat_' + c[0]), old['cats'].get(c[0], 0), new['cats'].get(c[0], 0)))
        kn = lambda kd: tr('kn_' + kd) if ('kn_' + kd) in STR else kd
        rep_ = [tr('cmp_kind', kn(kd), old['cost'][kd], new['cost'][kd]) for kd in sorted(set(old['cost']) & set(new['cost']), key=lambda x: -new['cost'][x])]
        fixed = [kn(kd) for kd in old['cost'] if kd not in new['cost']]
        fresh = [kn(kd) for kd in new['cost'] if kd not in old['cost']]
        d = (new['score'] or 0) - (old['score'] or 0)
        verdict = tr('cmp_up') if d >= 4 else tr('cmp_down') if d <= -4 else tr('cmp_flat')
        if d > -4 and d < 4 and rep_:
            verdict = tr('cmp_flat')
        return {'title': tr('cmp_title', r['name'], r['level'], r['date']) + ' · ' + tr('cmp_same' if same else 'cmp_other'),
                'verdict': '%s (%s)' % (verdict, signed(d)), 'lines': lines, 'repeat': rep_, 'fixed': fixed, 'fresh': fresh, 'none': ''}

    def _summary(self):
        """Итоги ключа в утверждённом шаблоне: шапка, группа, четыре категории, карта и пулл, таблица пуллов,
        что исправить и экипировка. Всё для выбранного игрока."""
        e, k = self.engine, self.engine.key
        me = self.sel_player
        pl = e.players.get(me)
        if pl is None:
            return None
        n = len(e.pulls)
        if self.sum_pull is None or self.sum_pull >= n:
            self.sum_pull = n - 1
        deaths_all = [(d, p) for p in e.pulls for d in p.deaths]
        mine_d = sum(1 for d, _p in deaths_all if d['g'] == me)
        if k is None:
            res, time_s, title = '', clock(e.pulls[-1].t1 - e.pulls[0].t0), ''
        else:
            end = k['t1'] if k['t1'] is not None else e.last_t
            res = tr('sum_running') if k['t1'] is None else tr('sum_timed') if k['ok'] else tr('sum_depleted') if k['ok'] is False else tr('sum_left')
            time_s, title = clock(end - k['t0']), '%s +%s' % (k['name'], k['level'])
        role_key = {T: 'role_T', H: 'role_H'}.get(pl.role, 'role_D')
        cls_n = CLS_NAMES[LANG][CLS_ORDER.index(pl.cls)] if pl.cls in CLS_ORDER else ''
        score, _tot = e.key_score(me)
        hist = [x for x in self.cfg.get('key_hist', {}).get(pl.name, []) if x[0] != (k or {}).get('t0')][-10:]
        avg = ''
        if score is not None and hist:
            a = sum(x[1] for x in hist) / len(hist)
            avg = tr('sum_avg', signed(round(score - a)), len(hist))
        w = self._wcl_view(pl)
        order = {T: 0, H: 1}
        guids = sorted({g for p in e.pulls for g in p.res}, key=lambda g: (order.get(e.players[g].role, 2), e.players[g].short))
        party = []
        for g in guids:
            q = e.players[g]
            sc, _t = e.key_score(g)
            cn = CLS_NAMES[LANG][CLS_ORDER.index(q.cls)] if q.cls in CLS_ORDER else ''
            party.append({'g': g, 'name': q.short + (' · ' + tr('you') if g == e.me else ''), 'abbr': cls_abbr(q.cls),
                          'bg': CLASSES[q.cls][2] if q.cls in CLASSES else '#888', 'fg': CLASSES[q.cls][3] if q.cls in CLASSES else '#000',
                          'icons': [u % CLASS_ICON[q.cls] for u in ICON_URLS] if q.cls in CLASS_ICON else [],
                          'sub': '%s · %s' % (tr({T: 'role_T', H: 'role_H'}.get(q.role, 'role_D')), (cn + ', ' + spec_name(q)) if q.role != T else spec_name(q)),
                          'score': '—' if sc is None else sc, 'sel': g == me})
        # агрегаты по выбранному игроку за весь ключ
        agg = {'kicks': 0, 'missed': 0, 'dispels': 0, 'avoid': 0, 'overcap': 0, 'dmg': 0, 'heal': 0, 'dur': 0.0, 'mit': 0.0, 'minhp': None, 'mana': None}
        names, idle, aggro = Counter(), 0, 0
        cat_p, cat_n = defaultdict(int), defaultdict(int)
        kind_cat = {kd: c[0] for c in self.CATS for kd in c[1]}
        cost, count = defaultdict(int), Counter()
        for p in e.pulls:
            st = p.stats.get(me)
            r = p.res.get(me)
            if st is None or r is None:
                continue
            agg['kicks'] += st.kicks
            agg['missed'] += len(st.missed)
            agg['dispels'] += st.dispels
            agg['avoid'] += st.avoid
            agg['overcap'] += st.overcap
            agg['dmg'] += st.dmg
            agg['heal'] += st.heal
            agg['dur'] += p.dur
            agg['mit'] += st.mit
            names.update(st.avoid_names)
            if st.minhp is not None:
                agg['minhp'] = st.minhp if agg['minhp'] is None else min(agg['minhp'], st.minhp)
            if st.mana_min is not None:
                agg['mana'] = st.mana_min if agg['mana'] is None else min(agg['mana'], st.mana_min)
            for pts, txt, kind in r['lines']:
                c = kind_cat.get(kind)
                if c:
                    if pts > 0:
                        cat_p[c] += pts
                    else:
                        cat_n[c] -= pts
                if kind == 'idle' and isinstance(txt, L) and txt.args:
                    idle += txt.args[0]
                if kind == 'aggro' and isinstance(txt, L) and txt.args:
                    aggro += txt.args[0]
                if pts < 0:
                    cost[kind] += pts
                    count[kind] += 1
        dur = max(1.0, agg['dur'])
        heal = pl.role == H
        details = {
            'surv': [tr('cs_deaths', mine_d), tr('cs_minhp', round((agg['minhp'] or 1) * 100))]
                    + ([tr('cs_mit', round(min(1, agg['mit'] / dur) * 100))] if pl.role == T and me in e.mit_seen else
                       [tr('cs_mana', round(agg['mana'] * 100))] if heal and agg['mana'] is not None else []),
            'rot': [tr('cs_idle', round(idle)), tr('cs_overcap', agg['overcap']),
                    tr('cs_rate', tr('q_hps') if heal else tr('q_dps'), short((agg['heal'] if heal else agg['dmg']) / dur))],
            'util': [tr('cs_kicks', agg['kicks']), tr('cs_missed', agg['missed']), tr('cs_dispels', agg['dispels'])],
            'mech': [tr('cs_avoid', agg['avoid'])] + ([tr('cs_avoid_n', ', '.join(x for x, _ in names.most_common(2)))] if names else [])
                    + ([tr('cs_aggro', aggro)] if pl.role == T else [tr('cs_deaths', mine_d)]),
        }
        cats = []
        for key, _kinds, color, icon in self.CATS:
            base = 2 * n
            sc = round(100 * (cat_p[key] + base) / max(1, cat_p[key] + cat_n[key] + base))
            cats.append({'title': tr('cat_' + key), 'score': sc, 'color': color, 'icon': icon, 'lines': details[key]})
        # выбранный пулл: лента событий
        i = self.sum_pull
        p = e.pulls[i]
        r = p.res.get(me) or {'feed': [], 'pts': 0, 'lines': []}
        # одинаковые события пулла сворачиваются в одну строку: время первого, «×N», сумма баллов
        groups = {}
        for t, pts, txt in r['feed']:
            gk = (str(txt), pts)
            if gk in groups:
                groups[gk][1] += 1
            else:
                groups[gk] = [t, 1, txt, pts]
        # баллы здесь не показываем: итог пулла считается по правилам (с потолками), его раскладка идёт ниже
        feed = [(clock(t), str(txt) + (' · ×%d' % n if n > 1 else ''), 0) + feed_ref(txt)
                for t, n, txt, pts in sorted(groups.values(), key=lambda g: g[0])][-30:]
        pull_lines = [(x[0], str(x[1])) for x in r['lines'] if x[0]]
        rv = self._route_view(i)
        subs = rv['pulls'][i]['subs'] if rv and i < len(rv['pulls']) else []
        packs = [tr('pack_row', k_ + 1, clock(t_), pct_s(sb['forces'], True)) for k_, ((t_, _), sb) in enumerate(zip(p.packs, subs))] if len(subs) == len(p.packs) else []
        rows = []
        for q in e.pulls:
            rr = q.res.get(me)
            if not rr:
                continue
            neg = [x for x in rr['lines'] if x[0] < 0]
            pos = [x for x in rr['lines'] if x[0] > 0]
            note = str(min(neg, key=lambda x: x[0])[1]) if neg else (str(max(pos, key=lambda x: x[0])[1]) if pos else '')
            fp = forces_pct(k.get('cm') if k else None, q.kills)
            rows.append({'n': q.n, 'name': str(q.name), 'dur': clock(q.dur), 'pts': rr['pts'], 'note': note, 'sel': q.n - 1 == i,
                         'forces': pct_s(fp, True) if fp else '—'})
        # прерывания по кастам за весь ключ: кто сбивал, сколько прошло, у кого прерывание было готово
        kt = {}
        for q in e.pulls:
            for g2, sid, nm in q.ints:
                r2 = kt.setdefault(sid, {'name': str(nm), 'by': Counter(), 'passed': 0, 'ready': Counter()})
                if g2 in e.players:
                    r2['by'][e.players[g2].short] += 1
            for sid, nm, ready in q.passes:
                r2 = kt.setdefault(sid, {'name': str(nm), 'by': Counter(), 'passed': 0, 'ready': Counter()})
                r2['passed'] += 1
                for g2 in ready:
                    if g2 in e.players:
                        r2['ready'][e.players[g2].short] += 1
        kicks = [{'sid': sid, 'name': r2['name'], 'by': ', '.join('%s %d' % x for x in r2['by'].most_common()) or '—',
                  'passed': r2['passed'], 'ready': ', '.join('%s %d' % x for x in r2['ready'].most_common()) or '—'}
                 for sid, r2 in sorted(kt.items(), key=lambda kv: -(kv[1]['passed'] * 100 + sum(kv[1]['by'].values())))]
        fixes = [tr('sum_fix_line', tr('kn_' + kd) if ('kn_' + kd) in STR else kd, count[kd], -v, tr('tip_' + kd) if ('tip_' + kd) in STR else '')
                 for kd, v in sorted(cost.items(), key=lambda kv: kv[1])[:3]]
        return {
            'sub': tr('sum_sub', '%s «%s»' % (cls_n, spec_name(pl)) if cls_n else spec_name(pl)),
            'title': title, 'link': 'https://keystone.guru/search?dungeon=' + urllib.parse.quote((MDT.get(str(k.get('cm'))) or {}).get('name', k['name'])) if k else '',
            'line': tr('sum_line', time_s, res, n, len(deaths_all), mine_d), 'ok': k['ok'] if k else None,
            'score': '—' if score is None else score, 'avg': avg,
            'wcl': w,
            'party': party, 'cats': cats,
            'route': rv,
            'packs': packs,
            'pull_title': tr('sum_pull', p.n, str(p.name)), 'feed': feed, 'pull_pts': r['pts'], 'pull_lines': pull_lines, 'kicks': kicks,
            'rows': rows, 'fixes': fixes, 'gear': self.gear_rows(pl),
            'cmp': self._compare(pl) if getattr(self, 'show_cmp', False) else None, 'cmp_open': bool(getattr(self, 'show_cmp', False)),
        }


def make_handler(ctl):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == '/':
                body, kind = PAGE.encode('utf-8'), 'text/html; charset=utf-8'
            elif u.path == '/x':
                q = urllib.parse.parse_qs(u.query)
                with ctl.lock:
                    data = ctl.explain(q.get('sid', [''])[0], q.get('kind', [''])[0], q.get('g', [''])[0], q.get('n', [''])[0])
                body, kind = json.dumps(data, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8'
            elif u.path in ('/state', '/a'):
                if u.path == '/a':
                    ctl.action(urllib.parse.parse_qs(u.query))
                body, kind = json.dumps(ctl.state(), ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8'
            elif u.path.startswith('/map/') and re.match(r'^/map/[A-Za-z]+\.jpg$', u.path):
                path = os.path.join(HERE, 'data', 'mdt', 'maps', u.path[5:])
                if not os.path.exists(path):
                    self.send_error(404)
                    return
                body, kind = open(path, 'rb').read(), 'image/jpeg'
            elif re.match(r'^/font/[a-z0-9-]+\.woff2$', u.path):
                path = os.path.join(HERE, 'data', 'fonts', u.path[6:])
                if not os.path.exists(path):
                    self.send_error(404)
                    return
                body, kind = open(path, 'rb').read(), 'font/woff2'
            elif u.path == '/favicon.ico':
                self.send_response(204)
                self.end_headers()
                return
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
    return Handler


def open_window(url):
    """Открывает страницу отдельным окном без вкладок и закрепляет его поверх остальных (Windows)."""
    exe = None
    for root in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LocalAppData')):
        for rel in ('Microsoft\\Edge\\Application\\msedge.exe', 'Google\\Chrome\\Application\\chrome.exe'):
            path = os.path.join(root or '', rel)
            if root and os.path.exists(path):
                exe = exe or path
    if not exe:
        webbrowser.open(url)
        return
    profile = os.path.join(os.path.expanduser('~'), '.mplus_coach_window')
    subprocess.Popen([exe, '--app=' + url, '--window-size=400,920', '--window-position=40,80', '--user-data-dir=' + profile, '--no-first-run'])

    def topmost():
        import ctypes
        from ctypes import wintypes
        user = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            buf = ctypes.create_unicode_buffer(64)
            user.GetWindowTextW(hwnd, buf, 64)
            if buf.value.startswith('M+ Coach') and user.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True
        for _ in range(60):
            user.EnumWindows(each, 0)
            if found:
                user.SetWindowPos(found[0], -1, 0, 0, 0, 0, 0x0003)   # HWND_TOPMOST, без смены места и размера
                return
            time.sleep(0.25)
    if os.name == 'nt':
        threading.Thread(target=topmost, daemon=True).start()


def run(open_ui=True, port=0):
    ctl = Controller()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), make_handler(ctl))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % server.server_address[1]
    print('M+ Coach:', url)
    if open_ui:
        open_window(url)
    if os.name == 'nt':
        ctl.up_status = start_uploader(ctl.cfg)

    def upd():
        ctl.update = check_update()
    threading.Thread(target=upd, daemon=True).start()
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
    except Exception:
        root = filedialog = None
    try:
        while True:
            ctl.tick()
            if ctl.dialog and root is not None:
                kind, ctl.dialog = ctl.dialog, None
                root.attributes('-topmost', True)
                if kind == 'dir':
                    d = filedialog.askdirectory(title=tr('dlg_dir'), parent=root)
                    if d:
                        with ctl.lock:
                            ctl.use_dir(d)
                elif kind == 'uploader':
                    f = filedialog.askopenfilename(title=tr('dlg_up'), filetypes=[('exe', '*.exe')], parent=root)
                    if f:
                        with ctl.lock:
                            ctl.cfg['wcl_uploader'] = f
                            ctl.cfg['wcl_autostart'] = True
                            save_cfg(ctl.cfg)
                            ctl.up_status = start_uploader(ctl.cfg)
                else:
                    f = filedialog.askopenfilename(title=tr('dlg_file'), initialdir=ctl.dir or '', filetypes=[('WoWCombatLog', '*.txt')], parent=root)
                    if f:
                        with ctl.lock:
                            ctl.use_file(f)
            if root is not None:
                root.update()
            if open_ui and ctl.last_seen and time.time() - ctl.last_seen > 15:
                break   # окно закрыли: страница перестала спрашивать состояние
            time.sleep(0.15 if ctl.replay and ctl.tail and ctl.tail.progress() < 1 else 0.4)
    except KeyboardInterrupt:
        pass
    ctl.save()


def check(path, lang='ru'):
    global LANG
    LANG = lang if lang in LANGS else 'ru'
    e = Engine()
    with open(path, encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            e.feed(ln)
    e.idle()
    print('строк %d, ошибок разбора %d, игроков %d, пуллов %d' % (e.lines, e.errors, len(e.players), len(e.pulls)))
    if e.key:
        print('ключ: %s +%s' % (e.key['name'], e.key['level']))
    for p in e.pulls:
        print('\nПулл %d · %s · %s' % (p.n, p.name, clock(p.dur)))
        for g, r in p.res.items():
            pl = e.players[g]
            print('  %-14s %-18s %+3d  %s' % (pl.short, spec_name(pl) or '?', r['pts'], '; '.join('%+d %s' % (x[0], x[1]) for x in r['lines'])))
    for g, pl in e.players.items():
        if pl.prep:
            print('экипировка %-12s ilvl %d, без зачарования %s, пустые гнёзда %s, аксессуары %s' % (pl.short, pl.prep['ilvl'], [tr('slot_%d' % i) for i in pl.prep['ench']], [tr('slot_%d' % i) for i in pl.prep['gems']], pl.prep['trinkets']))
        s, tot = e.key_score(g)
        print('итог %-14s оценка %s сумма %+d' % (pl.short, s, tot))
    return e


def report():
    """Печатает выученные синонимы ID и сильные удары не из базы: по ним обновляется DANGER_SRC."""
    cfg = load_cfg()
    print('Синонимы ID, выученные по логам:')
    for sid, kind in sorted(cfg.get('aliases', {}).items()):
        print('  %s -> %s' % (sid, kind))
    print('\nСильные удары по игрокам, которых нет в базе (подземелье | ID | название | попаданий | урон):')
    rows = sorted(cfg.get('unknown_hits', {}).items(), key=lambda kv: -kv[1][2])[:60]
    for key, (name, n, dmg) in rows:
        dn, sid = key.split('|', 1)
        print('  %s | %s | %s | %d | %s' % (dn, sid, name, n, short(dmg)))


def main():
    args = sys.argv[1:]
    if args[:1] == ['--report']:
        report()
        return
    if len(args) > 1 and args[0] == '--check':
        check(args[1], args[2] if len(args) > 2 else 'ru')
        return
    run(open_ui='--no-window' not in args, port=int(args[args.index('--port') + 1]) if '--port' in args else 0)


if __name__ == '__main__':
    main()
