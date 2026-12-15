// Озвучка и звуковые эффекты ElevenLabs через мост с пределом трат. Ключа здесь нет; пропуск - файл .el_bridge.json рядом.
// bun el.mjs balance                                         остаток кредитов, предел, твои папки для файлов, оценки цен
// bun el.mjs voices                                          готовые голоса (id, имя, пол, возраст, акцент, язык) и модели озвучки
// bun el.mjs voice "<текст реплики>" --voice <id или имя> [--model <id>] [--language ru] --out voice/line1.mp3
//     озвучка реплики: цена = число знаков x множитель модели (множители - в выводе voices).
// bun el.mjs sfx "<описание звука>" [--seconds N] [--loop] [--influence 0..1] --out sfx/boom.mp3
//     звуковой эффект: N от 0.5 до 30 с; без --seconds длину выбирает сервис, и мост закладывает оценку с запасом.
//     Описание лучше по-английски. --loop - бесшовная петля, --influence - насколько строго следовать описанию.
// Перед платным вызовом мост оценивает цену и откажет, если остатка не хватит. Вызовы всех агентов идут по одному -
// ответ может ждать очереди. Файлы пишутся только внутрь твоих папок; --out можно давать от текущей папки.
// Коды выхода: 0 - готово, 4 - мост отказал (причина в поле error), 2/3/5 - нет пропуска, плохой ответ, мост не запущен.
// Работает в bun и node 18+, без зависимостей. Адрес и пропуск можно задать и переменными EL_BRIDGE_URL, EL_BRIDGE_PASS.
import { request } from 'node:http';
import { readFileSync } from 'node:fs';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const HELP = readFileSync(fileURLToPath(import.meta.url), 'utf8').split(/\r?\n/)
  .filter(l => l.startsWith('//')).map(l => l.slice(3)).join('\n');
const argv = process.argv.slice(2);
const cmd = argv[0];
if (!cmd || ['-h', '--help', 'help'].includes(cmd)) { console.log(HELP); process.exit(cmd ? 0 : 1); }

let conf = {};
try { conf = JSON.parse(readFileSync(join(here, '.el_bridge.json'), 'utf8').replace(/^﻿/, '')); } catch {}
const pass = process.env.EL_BRIDGE_PASS || conf.pass || '';
const url = new URL(process.env.EL_BRIDGE_URL || conf.url || 'http://127.0.0.1:8291');
if (!pass) { console.error('нет пропуска: файла .el_bridge.json рядом с el.mjs (или переменной EL_BRIDGE_PASS)'); process.exit(2); }

const opt = {}, pos = [];
for (let i = 1; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--loop') opt.loop = true;
  else if (a.startsWith('--')) opt[a.slice(2)] = argv[++i];
  else pos.push(a);
}
const body = { cmd };
if (cmd === 'sfx' || cmd === 'voice') body.text = pos.join(' ');
if (opt.seconds !== undefined) body.seconds = Number(opt.seconds);
if (opt.loop) body.loop = true;
if (opt.influence !== undefined) body.influence = Number(opt.influence);
for (const k of ['voice', 'model', 'language']) if (opt[k] !== undefined) body[k] = opt[k];
if (opt.out !== undefined) body.out = resolve(process.cwd(), opt.out);
if ((cmd === 'sfx' || cmd === 'voice') && !body.out) { console.error('нужен --out, например --out sfx/boom.mp3'); process.exit(1); }

const data = Buffer.from(JSON.stringify(body));
const req = request({ host: url.hostname, port: url.port || 80, path: '/api', method: 'POST', timeout: 15 * 60 * 1000,
  headers: { 'Content-Type': 'application/json', 'Content-Length': data.length, 'X-Bridge-Pass': pass } }, res => {
  const chunks = [];
  res.on('data', c => chunks.push(c));
  res.on('end', () => {
    const text = Buffer.concat(chunks).toString('utf8');
    let j; try { j = JSON.parse(text); } catch { console.error('мост ответил не JSON:', text.slice(0, 300)); process.exit(3); }
    console.log(JSON.stringify(j, null, 1));
    process.exit(j.ok ? 0 : 4);
  });
});
req.on('timeout', () => { req.destroy(new Error('мост не ответил за 15 минут')); });
req.on('error', e => { console.error(`мост ElevenLabs (${url.host}) недоступен:`, e.message); process.exit(5); });
req.end(data);
