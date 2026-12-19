// node tests/log_parse.cjs - parser linii logu z gui/index.html
const assert = require('assert');
const html = require('fs').readFileSync(__dirname + '/../gui/index.html', 'utf8');
const src = html.slice(html.indexOf('function parseLogs'), html.indexOf('let lgRows'));
const parseLogs = new Function(src + 'return parseLogs;')();
const r = parseLogs([
  '2026-12-16 07:52:08,472 INFO [czas] tick: 3.3 s',
  '2026-12-16 07:53:07,062 WARNING multi: GeckoTerminal 429',
  '2026-12-16 07:53:08,000 ERROR Błąd w pętli',
  'Traceback (most recent call last):',
  '2026-12-16 07:53:09,000 CRITICAL koniec',
  'GUI: proces zakończony (kod 1)',
]);
assert.deepStrictEqual(r.map(x => [x.time, x.level, x.src]), [
  ['07:52:08', 'INFO', 'czas'], ['07:53:07', 'WARN', 'multi'], ['07:53:08', 'ERROR', 'bot'],
  ['07:53:09', 'ERROR', 'bot'], ['', 'INFO', 'panel'],
]);
assert.equal(r[0].msg, 'tick: 3.3 s');
assert.equal(parseLogs(['2026-12-16 07:54:39,896 INFO nobody: bezpieczeństwo -> x'])[0].src, 'bot');   // nazwa tokena to nie źródło
assert.ok(r[2].msg.includes('Traceback'));
console.log('ok');
