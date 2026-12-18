# Gemini-художник: берёт открытые пометки «Кто правит» = Flow из таблицы, рисует через Gemini API, кладёт результат в inbox/.
# Работает со способами «дорисовать на кадре» и «новый тайл» (нужны чистый кадр и маска в колонке T).
import base64, csv, io, json, os, re, sys, urllib.request, urllib.parse, urllib.error
from PIL import Image

SHEET = '1aa0JZYS3xaTuVA5fhl6hlz88-fa86G_IvEuhduoij_I'
MODEL = os.environ.get('GEMINI_IMAGE_MODEL') or 'gemini-2.5-flash-image'
KEY = os.environ['GEMINI_API_KEY']
MAX_NOTES = int(os.environ.get('MAX_NOTES', '3'))      # не больше стольких пометок за запуск
ONLY = os.environ.get('ONLY_NOTE', '').strip()      # номер пометки для ручного запуска
INBOX = 'inbox'
GREEN = (0, 255, 0)
STYLE = ('Игра NEON EXFIL: 2D, строго вид сбоку, здание в разрезе, чистый хай-тек будущего, ночь, '
         'тёмный металл, сине-бирюзовая неоновая подсветка. Без ржавчины, грязи, надписей и логотипов. '
         'Рисованный стиль с чёткими контурами — как на присланном кадре.')

def get(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=300) as r: return r.read()
    except urllib.error.HTTPError as e: raise RuntimeError('HTTP %s: %s' % (e.code, e.read()[:600].decode('utf-8', 'replace')))

def notes():
    url = 'https://docs.google.com/spreadsheets/d/%s/gviz/tq?tqx=out:csv&headers=0&sheet=%s&range=A2:T' % (SHEET, urllib.parse.quote('Пометки'))
    rows = list(csv.reader(io.StringIO(get(url).decode('utf-8'))))
    out = []
    for r in rows:
        r = (r + [''] * 20)[:20]
        if not r[0].strip().isdigit(): continue
        out.append(dict(num=int(r[0]), lvl=r[1].strip(), text=r[2], status=r[3].strip().lower(), reply=r[4],
                        box=[int(float(v.replace(',', '.') or 0)) for v in r[10:14]], who=r[17].strip(), mode=r[18].strip().lower(), orig=r[19]))
    return out

def drive(file_id):      # файл должен быть открыт по ссылке на чтение
    b = get('https://drive.usercontent.google.com/download?id=%s&export=download&confirm=t' % file_id)
    if b[:15].lstrip().lower().startswith((b'<!doctype', b'<html')): raise RuntimeError('Диск не отдал файл %s — он не открыт по ссылке' % file_id)
    return Image.open(io.BytesIO(b))

def b64png(im):
    b = io.BytesIO(); im.save(b, 'PNG'); return base64.b64encode(b.getvalue()).decode()

def gemini(prompt, images):
    parts = [{'text': prompt}] + [{'inline_data': {'mime_type': 'image/png', 'data': b64png(i)}} for i in images]
    body = json.dumps({'contents': [{'parts': parts}], 'generationConfig': {'responseModalities': ['TEXT', 'IMAGE']}}).encode()
    url = 'https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent' % MODEL
    res = json.loads(get(url, body, {'Content-Type': 'application/json', 'x-goog-api-key': KEY}))
    for p in res.get('candidates', [{}])[0].get('content', {}).get('parts', []):
        d = p.get('inlineData') or p.get('inline_data')
        if d: return Image.open(io.BytesIO(base64.b64decode(d['data'])))
    raise RuntimeError('Gemini не вернул картинку: ' + json.dumps(res)[:500])

def key_green(im):      # зелёный фон -> прозрачность (альфа 0, без полупрозрачной каймы)
    im = im.convert('RGBA'); px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if g > 150 and g > r * 1.5 and g > b * 1.5: px[x, y] = (0, 0, 0, 0)
            elif g > max(r, b): px[x, y] = (r, max(r, b), b, 255)      # убрать зелёный отсвет
    return im

def done(n): return any(f.startswith('fix_%s_%02d_' % (n['lvl'], n['num'])) for f in os.listdir(INBOX))

def work(n):
    ids = re.findall(r'/d/([\w-]{20,})', n['orig'])
    if len(ids) < 2: print('пометка', n['num'], '— нет оригиналов в колонке T, пропускаю'); return None
    clean, mask = drive(ids[0]).convert('RGB'), drive(ids[1]).convert('L')
    bb = mask.getbbox(); sw, sh = bb[2] - bb[0], bb[3] - bb[1]
    task = 'Задача пользователя: «%s».\nПояснение Claude: %s' % (n['text'], n['reply'] or '—')
    base = 'fix_%s_%02d_' % (n['lvl'], n['num'])
    if n['mode'] == 'дорисовать на кадре':
        prompt = (STYLE + '\n' + task + '\nПервая картинка — кадр уровня, вторая — маска (белое — где править). '
                  'Верни тот же кадр целиком, того же размера и кадрирования, исправив только место под белым на маске. '
                  'Всё остальное оставь как есть. Уже нарисованное внутри маски сохраняй, если задача не просит это убрать.')
        out = gemini(prompt, [clean, mask]).convert('RGB').resize(clean.size, Image.LANCZOS)
        res = clean.copy(); res.paste(out, (0, 0), mask)      # за маской — пиксель в пиксель исходный кадр
        name = base + 'frame.png'; res.save(os.path.join(INBOX, name)); return name
    if n['mode'] == 'новый тайл':
        ratio = max(1.0, sw / sh)
        prompt = (STYLE + '\n' + task + '\nКартинка — кадр уровня, место правки — под белым на маске (вторая картинка). '
                  'Нарисуй НОВЫЙ отдельный элемент для этого места: длинный горизонтальный тайл, соотношение сторон примерно %.1f:1, '
                  'левый и правый края должны стыковаться без шва при повторе. Строго вид сбоку, без перспективы. '
                  'Фон вокруг элемента — сплошной чисто-зелёный #00FF00 (будет вырезан), сам элемент без зелёного цвета.' % ratio)
        out = key_green(gemini(prompt, [clean, mask]))
        bb2 = out.getbbox() or (0, 0) + out.size; out = out.crop(bb2)
        out = out.resize((max(1, round(out.width * sh / out.height)), sh), Image.LANCZOS)
        a = out.getchannel('A').point(lambda v: 255 if v > 127 else 0); out.putalpha(a)
        name = base + 'new_tile.png'; out.save(os.path.join(INBOX, name)); return name
    print('пометка', n['num'], '— способ «%s» пока не умею, пропускаю' % n['mode']); return None

def main():
    os.makedirs(INBOX, exist_ok=True); made = []
    todo = [n for n in notes() if n['status'] == 'открыта' and n['who'].lower() == 'flow' and not done(n)]
    if ONLY: todo = [n for n in todo if str(n['num']) == ONLY]
    for n in todo[:MAX_NOTES]:
        try:
            name = work(n)
            if name:
                made.append(name)
                with open(os.path.join(INBOX, name[:-4] + '.md'), 'w') as f:
                    f.write('Пометка %d (%s), способ: %s\nМодель: %s\nЗадача: %s\n' % (n['num'], n['lvl'], n['mode'], MODEL, n['text']))
                print('готово', name)
        except Exception as e: print('пометка', n['num'], 'ошибка:', e)
    print('сделано:', ', '.join(made) or 'ничего')

if __name__ == '__main__': main()
