'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fsp = require('node:fs/promises');
const path = require('node:path');
const http = require('node:http');
const { randomUUID } = require('node:crypto');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { once } = require('node:events');
const { createServer } = require('../tools/server.cjs');
const C = require('../dist/survey-core.js');
const QA = path.resolve(__dirname, '../.local-runtime/qa/otklik');
const SERVER_FILE = path.resolve(__dirname, '../tools/server.cjs');
const execute = promisify(execFile);
const definition = (title = 'Проверка') => ({ title, reviewer: { kind: 'human', name: 'Автор' }, questions: [
  { id: 'q1', title: 'Ваш ответ', type: 'text', required: true, options: [] },
] });
async function fixture(t) {
  await fsp.mkdir(QA, { recursive: true });
  const dir = await fresh('server-');
  const dataFile = path.join(dir, 'store.json');
  let server;
  async function start() {
    server = createServer({ dataFile, staticDir: dir });
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
    return 'http://127.0.0.1:' + server.address().port;
  }
  async function stop() {
    if (!server || !server.listening) return;
    server.closeAllConnections();
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  }
  let url = await start();
  t.after(stop);
  return {
    dir, dataFile,
    stop,
    get url() { return url; },
    async restart() { await stop(); url = await start(); },
    async call(route, method = 'GET', body, headers = {}) {
      const response = await fetch(url + route, { method, headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers }, body: body === undefined ? undefined : JSON.stringify(body) });
      return { status: response.status, headers: response.headers, value: await response.json() };
    },
  };
}
function submission(survey, changes = {}) {
  return { id: randomUUID(), surveyId: survey.id, surveyRevision: survey.revision, respondent: { kind: 'agent', name: 'QA' }, answers: { q1: { text: 'Сохранённый ответ' } }, ...changes };
}
function rawRequest(url, headers) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { headers }, res => { res.resume(); res.on('end', () => resolve(res.statusCode)); });
    req.on('error', reject);
  });
}
function chunkedPost(url, body) {
  return new Promise((resolve, reject) => {
    const req = http.request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' } }, res => { res.resume(); res.on('end', () => resolve(res.statusCode)); });
    req.on('error', reject);
    for (let i = 0; i < body.length; i += 65536) req.write(body.slice(i, i + 65536));
    req.end();
  });
}
async function childOwner(t, dataFile) {
  const code = `
    try {
      const server = require(process.argv[1]).createServer({dataFile: process.argv[2]});
      server.listen(0, '127.0.0.1', () => console.log(JSON.stringify({port: server.address().port, pid: process.pid})));
      process.on('message', value => { if (value === 'close') server.close(() => process.exit(0)); });
    } catch (error) { console.error(error.code + ': ' + error.message); process.exit(1); }
  `;
  const child = spawn(process.execPath, ['-e', code, SERVER_FILE, dataFile], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe', 'ipc'] });
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit');
      child.kill('SIGKILL');
      await exited;
    }
  });
  const ready = await new Promise((resolve, reject) => {
    let stdout = '';
    const timer = setTimeout(() => reject(new Error('Child did not start: ' + stderr)), 10_000);
    child.once('error', error => { clearTimeout(timer); reject(error); });
    child.once('exit', () => { clearTimeout(timer); reject(new Error(stderr || 'Child exited before readiness')); });
    child.stdout.on('data', chunk => {
      stdout += chunk;
      if (stdout.includes('\n')) { clearTimeout(timer); resolve(JSON.parse(stdout.split('\n')[0])); }
    });
  });
  return { child, ...ready };
}

test('persisted results keep their snapshot, revision and request identity across restart', async t => {
  const f = await fixture(t);
  assert.deepEqual((await f.call('/api/health')).value, { app: 'otklik', version: '3.0.0' });
  await assert.rejects(fsp.stat(f.dataFile), { code: 'ENOENT' });
  const created = await f.call('/api/surveys', 'POST', definition());
  assert.equal(created.status, 201);
  const survey = created.value, request = submission(survey);
  const first = await f.call('/api/results', 'POST', request);
  assert.equal(first.status, 201);
  assert.deepEqual(first.value.surveySnapshot, survey);
  const update = await f.call('/api/surveys/' + survey.id, 'PUT', { expectedRevision: 1, survey: definition('Новая редакция') });
  assert.equal(update.status, 200);
  assert.equal(update.value.revision, 2);
  assert.equal((await f.call('/api/results', 'POST', submission(survey))).status, 409);
  assert.equal((await f.call('/api/surveys/' + survey.id, 'PUT', { expectedRevision: 1, survey: definition('Устарела') })).status, 409);
  assert.equal((await f.call('/api/results', 'POST', { ...request, respondent: { kind: 'human', name: 'Другое имя' } })).status, 409);
  await f.restart();
  const repeat = await f.call('/api/results', 'POST', request);
  assert.equal(repeat.status, 200);
  assert.deepEqual(repeat.value, first.value);
  assert.equal((await f.call('/api/surveys/' + survey.id)).value.title, 'Новая редакция');
  const result = (await f.call('/api/results/' + first.value.id)).value;
  assert.equal(result.surveySnapshot.title, 'Проверка');
  assert.equal(result.surveyRevision, 1);
  assert.deepEqual((await f.call('/api/results?surveyId=' + survey.id)).value, [first.value]);
  assert.deepEqual((await f.call('/api/results?surveyId=' + randomUUID())).value, []);
});

test('simultaneous creates and updates serialize without lost records', async t => {
  const f = await fixture(t);
  const creates = await Promise.all(Array.from({ length: 16 }, (_, i) => f.call('/api/surveys', 'POST', definition('Опрос ' + i))));
  assert.ok(creates.every(value => value.status === 201));
  assert.equal(new Set(creates.map(value => value.value.id)).size, 16);
  const survey = creates[0].value;
  const updates = await Promise.all([1, 2].map(i => f.call('/api/surveys/' + survey.id, 'PUT', { expectedRevision: 1, survey: definition('Редакция ' + i) })));
  assert.deepEqual(updates.map(value => value.status).sort(), [200, 409]);
  const requests = Array.from({ length: 12 }, () => submission(creates[1].value));
  const results = await Promise.all(requests.map(request => f.call('/api/results', 'POST', request)));
  assert.ok(results.every(value => value.status === 201));
  const repeated = submission(creates[2].value);
  const repeats = await Promise.all(Array.from({ length: 8 }, () => f.call('/api/results', 'POST', repeated)));
  assert.equal(repeats.filter(value => value.status === 201).length, 1);
  assert.equal(new Set(repeats.map(value => value.value.id)).size, 1);
  await f.restart();
  assert.equal((await f.call('/api/surveys')).value.length, 16);
  assert.equal((await f.call('/api/results')).value.length, 13);
});

test('imports validate atomically, merge duplicates and retain standalone results', async t => {
  const f = await fixture(t);
  const survey = C.createSurvey(definition('Переносимый'));
  const result = C.createResult(survey, submission(survey));
  assert.equal((await f.call('/api/import', 'POST', { result })).status, 200);
  assert.deepEqual((await f.call('/api/surveys')).value, []);
  assert.deepEqual((await f.call('/api/results/' + result.id)).value, result);
  assert.equal((await f.call('/api/import', 'POST', { result })).status, 200);
  const before = await fsp.readFile(f.dataFile, 'utf8');
  const workspace = { schema: 'otklik.workspace.v1', surveys: [survey], results: [{ ...result, answers: { q1: { text: 'Другой ответ' } } }] };
  assert.equal((await f.call('/api/import', 'POST', workspace)).status, 409);
  assert.deepEqual((await f.call('/api/surveys')).value, []);
  assert.equal(await fsp.readFile(f.dataFile, 'utf8'), before);
  workspace.results = [{ ...result, surveyRevision: 999 }];
  assert.equal((await f.call('/api/import', 'POST', workspace)).status, 400);
  assert.equal(await fsp.readFile(f.dataFile, 'utf8'), before);
  workspace.results = [result];
  assert.equal((await f.call('/api/import', 'POST', workspace)).status, 200);
  assert.deepEqual((await f.call('/api/backup')).value, workspace);
  assert.equal((await f.call('/api/import', 'POST', workspace)).status, 200);
  await f.restart();
  assert.deepEqual((await f.call('/api/backup')).value, workspace);
});

test('corrupt stores fail closed without replacing evidence', async () => {
  await fsp.mkdir(QA, { recursive: true });
  const dir = await fresh('corrupt-');
  const file = path.join(dir, 'store.json'), content = '{broken';
  await fsp.writeFile(file, content);
  assert.throws(() => createServer({ dataFile: file }), { code: 'STORE_CORRUPT' });
  assert.equal(await fsp.readFile(file, 'utf8'), content);
  const invalid = JSON.stringify({ schema: 'otklik.workspace.v1', surveys: [{ id: 'invalid' }], results: [] });
  await fsp.writeFile(file, invalid);
  assert.throws(() => createServer({ dataFile: file }), { code: 'STORE_CORRUPT' });
  assert.equal(await fsp.readFile(file, 'utf8'), invalid);
});

test('failed persistence does not enter memory and does not poison later mutations', async t => {
  const f = await fixture(t);
  await fsp.mkdir(f.dataFile);
  assert.equal((await f.call('/api/surveys', 'POST', definition())).status, 500);
  assert.deepEqual((await f.call('/api/surveys')).value, []);
  assert.deepEqual((await fsp.readdir(f.dir)).sort(), ['store.json', 'store.json.lock']);
  await fsp.rmdir(f.dataFile);
  assert.equal((await f.call('/api/surveys', 'POST', definition())).status, 201);
  await f.restart();
  assert.equal((await f.call('/api/surveys')).value.length, 1);
});

test('host/origin, JSON size and static allowlist restrictions', async t => {
  const f = await fixture(t);
  assert.equal((await f.call('/api/surveys', 'POST', definition(), { Origin: 'https://evil.example' })).status, 400);
  assert.equal(await rawRequest(f.url + '/api/health', { Host: 'evil.example' }), 400);
  assert.equal(await rawRequest(f.url + '/api/health', { Host: 'localhost:1' }), 400);
  assert.equal((await f.call('/api/surveys', 'POST', definition(), { 'Content-Type': 'text/plain' })).status, 400);
  const badJson = await fetch(f.url + '/api/surveys', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{' });
  assert.equal(badJson.status, 400);
  const large = await fetch(f.url + '/api/surveys', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: 'x'.repeat(5 * 1024 * 1024) }) });
  assert.equal(large.status, 400);
  assert.equal(await chunkedPost(f.url + '/api/surveys', JSON.stringify({ text: 'x'.repeat(5 * 1024 * 1024) })), 400);
  await fsp.writeFile(path.join(f.dir, 'index.html'), '<!doctype html><title>QA</title>');
  const staticResponse = await fetch(f.url + '/');
  assert.equal(staticResponse.status, 200);
  assert.equal(staticResponse.headers.get('cache-control'), 'no-store');
  assert.match(staticResponse.headers.get('content-security-policy'), /frame-ancestors 'none'/);
  assert.equal(staticResponse.headers.get('access-control-allow-origin'), null);
  for (const route of ['/core.js', '/app.js', '/.local-runtime/data/otklik.json', '/../tools/server.cjs', '/%2e%2e%2ftools/server.cjs']) assert.equal((await fetch(f.url + route)).status, 404);
  assert.equal((await f.call('/api/surveys')).value.length, 0);
});

test('store ownership rejects a second instance and process before either can write', async t => {
  const f = await fixture(t);
  assert.throws(() => createServer({ dataFile: f.dataFile }), { code: 'STORE_LOCKED' });
  const childCode = `try { require(process.argv[1]).createServer({dataFile:process.argv[2]}); process.exitCode=2; } catch(error) { console.log(error.code); }`;
  const refused = await execute(process.execPath, ['-e', childCode, SERVER_FILE, f.dataFile], { windowsHide: true });
  assert.equal(refused.stdout.trim(), 'STORE_LOCKED');
  await assert.rejects(fsp.stat(f.dataFile), { code: 'ENOENT' });
  const stored = await f.call('/api/surveys', 'POST', definition('Единственный владелец'));
  assert.equal(stored.status, 201);
  const independent = createServer({ dataFile: path.join(f.dir, 'independent.json') });
  await new Promise(resolve => independent.listen(0, '127.0.0.1', resolve));
  await new Promise(resolve => independent.close(resolve));
  await f.stop();
  await assert.rejects(fsp.stat(f.dataFile + '.lock'), { code: 'ENOENT' });
  await f.restart();
  assert.deepEqual((await f.call('/api/surveys')).value, [stored.value]);
});

test('close keeps exclusive ownership until an in-flight atomic write completes', async t => {
  const f = await fixture(t), rename = fsp.rename;
  let unblock, entered;
  const paused = new Promise(resolve => { unblock = resolve; });
  const writing = new Promise(resolve => { entered = resolve; });
  fsp.rename = async (source, destination) => {
    if (destination === f.dataFile) { entered(); await paused; }
    return rename(source, destination);
  };
  try {
    const response = f.call('/api/surveys', 'POST', definition('Запись при закрытии')).catch(() => {});
    await writing;
    const closed = f.stop();
    assert.throws(() => createServer({ dataFile: f.dataFile }), { code: 'STORE_LOCKED' });
    unblock();
    await closed;
    await response;
    await assert.rejects(fsp.stat(f.dataFile + '.lock'), { code: 'ENOENT' });
    await f.restart();
    assert.equal((await f.call('/api/surveys')).value[0].title, 'Запись при закрытии');
  } finally { unblock(); fsp.rename = rename; }
});

test('failed binds and closing an unstarted server release its store', async t => {
  const f = await fixture(t), dataFile = path.join(f.dir, 'bind-failed.json');
  const failed = createServer({ dataFile });
  const bindError = new Promise(resolve => failed.once('error', resolve));
  failed.listen(Number(new URL(f.url).port), '127.0.0.1');
  assert.equal((await bindError).code, 'EADDRINUSE');
  await assert.rejects(fsp.stat(dataFile + '.lock'), { code: 'ENOENT' });
  const invalidListen = createServer({ dataFile });
  assert.throws(() => invalidListen.listen(-1));
  await assert.rejects(fsp.stat(dataFile + '.lock'), { code: 'ENOENT' });
  const unstarted = createServer({ dataFile });
  await new Promise(resolve => unstarted.close(() => resolve()));
  await assert.rejects(fsp.stat(dataFile + '.lock'), { code: 'ENOENT' });
  const next = createServer({ dataFile });
  await new Promise(resolve => next.listen(0, '127.0.0.1', resolve));
  await new Promise(resolve => next.close(resolve));
});

test('a killed process leaves a recoverable lock and competing recovery has one owner', async t => {
  await fsp.mkdir(QA, { recursive: true });
  const dir = await fresh('dead-owner-'), dataFile = path.join(dir, 'store.json');
  const original = await childOwner(t, dataFile);
  const response = await fetch('http://127.0.0.1:' + original.port + '/api/surveys', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(definition('До аварии')) });
  assert.equal(response.status, 201);
  const survey = await response.json(), exited = once(original.child, 'exit');
  original.child.kill('SIGKILL');
  await exited;
  assert.equal(JSON.parse(await fsp.readFile(dataFile + '.lock', 'utf8')).pid, original.pid);
  const contenders = await Promise.allSettled([childOwner(t, dataFile), childOwner(t, dataFile)]);
  assert.equal(contenders.filter(value => value.status === 'fulfilled').length, 1);
  assert.match(contenders.find(value => value.status === 'rejected').reason.message, /STORE_LOCKED/);
  const winner = contenders.find(value => value.status === 'fulfilled').value;
  const records = await (await fetch('http://127.0.0.1:' + winner.port + '/api/surveys')).json();
  assert.deepEqual(records, [survey]);
  const closed = once(winner.child, 'exit');
  winner.child.send('close');
  await closed;
  await assert.rejects(fsp.stat(dataFile + '.lock'), { code: 'ENOENT' });
  assert.deepEqual((await fsp.readdir(dir)).sort(), ['store.json']);
});

test('unverifiable ownership fails closed and data destinations stay within the project', async t => {
  const f = await fixture(t), dataFile = path.join(f.dir, 'uncertain.json');
  const malformed = '{incomplete-owner';
  await fsp.writeFile(dataFile + '.lock', malformed);
  assert.throws(() => createServer({ dataFile }), { code: 'STORE_LOCKED' });
  assert.equal(await fsp.readFile(dataFile + '.lock', 'utf8'), malformed);
  await assert.rejects(fsp.stat(dataFile), { code: 'ENOENT' });
  const outside = path.resolve(__dirname, '../../outside-otklik-' + randomUUID() + '/store.json');
  assert.throws(() => createServer({ dataFile: outside }), { code: 'VALIDATION' });
  await assert.rejects(fsp.stat(path.dirname(outside)), { code: 'ENOENT' });
  const junction = path.join(f.dir, 'outside-junction');
  await fsp.symlink(path.resolve(__dirname, '../..'), junction, 'junction');
  try {
    assert.throws(() => createServer({ dataFile: path.join(junction, 'outside-otklik-' + randomUUID(), 'store.json') }), { code: 'VALIDATION' });
  } finally {
    await fsp.unlink(junction);
  }
});


const owned = new Set();
async function fresh(prefix) {
  const dir = await fsp.mkdtemp(path.join(QA, prefix));
  owned.add(dir);
  return dir;
}
test.after(async () => {
  for (const dir of owned) {
    assert.equal(path.dirname(dir), QA);
    assert.equal(await fsp.realpath(dir), dir);
    await fsp.rm(dir, {recursive:true});
  }
});
