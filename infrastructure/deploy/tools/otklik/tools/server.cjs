#!/usr/bin/env node
'use strict';
// One local process owns the store. All changes pass through one write queue.
const http = require('node:http');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const C = require('../dist/survey-core.js');
const ROOT = path.resolve(__dirname, '..');
const MAX_BODY = 5 * 1024 * 1024;
const WORKSPACE_SCHEMA = 'otklik.workspace.v1';
const STATIC_FILES = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/index.html', ['index.html', 'text/html; charset=utf-8']],
  ['/survey-app.js', ['survey-app.js', 'text/javascript; charset=utf-8']],
  ['/survey-core.js', ['survey-core.js', 'text/javascript; charset=utf-8']],
  ['/survey.css', ['survey.css', 'text/css; charset=utf-8']],
]);
function problem(code, message, status, details) {
  return Object.assign(new Error(message), { code, status, details });
}
function object(value) { return value !== null && typeof value === 'object' && !Array.isArray(value); }
function canonical(value) {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (object(value)) return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + canonical(value[key])).join(',') + '}';
  return JSON.stringify(value);
}
function equal(a, b) { return canonical(a) === canonical(b); }
function workspace(state) { return { schema: WORKSPACE_SCHEMA, surveys: state.surveys, results: state.results }; }
function within(root, target) {
  const relative = path.relative(root, target);
  return relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative);
}
function storePath(filename, root = ROOT) {
  const requested = path.resolve(filename), realRoot = fs.realpathSync(root);
  const invalid = () => problem('VALIDATION', 'The data file must remain inside the project directory', 400);
  if (!within(root, requested) || requested === root) throw invalid();
  let ancestor = path.dirname(requested);
  while (true) {
    try { if (!within(realRoot, fs.realpathSync(ancestor))) throw invalid(); break; }
    catch (error) { if (error.code !== 'ENOENT') throw error; ancestor = path.dirname(ancestor); }
  }
  fs.mkdirSync(path.dirname(requested), { recursive: true });
  let resolved = path.join(fs.realpathSync(path.dirname(requested)), path.basename(requested));
  try { resolved = fs.realpathSync(resolved); } catch (error) { if (error.code !== 'ENOENT') throw error; }
  if (!within(realRoot, resolved) || resolved === realRoot) throw invalid();
  return resolved;
}
function lockRecord(filename) {
  const value = JSON.parse(fs.readFileSync(filename, 'utf8'));
  if (!object(value) || value.schema !== 'otklik.store-lock.v1' || !Number.isSafeInteger(value.pid) || value.pid < 1 || typeof value.token !== 'string' || !/^[a-f0-9-]{36}$/.test(value.token)) throw new Error('Unrecognized lock owner');
  return value;
}
function deadProcess(pid) {
  try { process.kill(pid, 0); return false; }
  catch (error) { return error.code === 'ESRCH'; }
}
function createLockFile(filename, value) {
  const handle = fs.openSync(filename, 'wx', 0o600);
  try { fs.writeFileSync(handle, JSON.stringify(value) + '\n', 'utf8'); fs.fsyncSync(handle); }
  catch (error) { fs.closeSync(handle); fs.unlinkSync(filename); throw error; }
  fs.closeSync(handle);
}
function ownStore(dataFile) {
  const lockFile = dataFile + '.lock';
  const owner = { schema: 'otklik.store-lock.v1', pid: process.pid, token: randomUUID(), createdAt: new Date().toISOString() };
  const locked = message => problem('STORE_LOCKED', message + ' Store: ' + dataFile, 500);
  let acquired = false;
  for (let attempt = 0; attempt < 4 && !acquired; attempt++) {
    try { createLockFile(lockFile, owner); acquired = true; break; }
    catch (error) { if (error.code !== 'EEXIST') throw error; }
    let previous;
    try { previous = lockRecord(lockFile); }
    catch (error) {
      if (error.code === 'ENOENT') continue;
      throw locked('Cannot identify the lock owner; the lock was left untouched.');
    }
    if (!deadProcess(previous.pid)) throw locked('The store already has a live or unverifiable owner (PID ' + previous.pid + ').');
    // Only one contender may remove this particular dead owner's lock. A
    // claimant interrupted before completing recovery stays fail-closed.
    const claimFile = lockFile + '.reclaim-' + previous.token;
    try { createLockFile(claimFile, owner); }
    catch (error) {
      if (error.code === 'EEXIST') throw locked('Stale-lock recovery is already claimed; inspect the recovery claim before retrying.');
      throw error;
    }
    let completed = false;
    try {
      let current;
      try { current = lockRecord(lockFile); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      if (current && current.token === previous.token && current.pid === previous.pid) {
        if (!deadProcess(current.pid)) throw locked('The lock owner cannot be confirmed dead.');
        fs.unlinkSync(lockFile);
      }
      // A fresh contender can acquire the vacant path first; never remove it.
      try { createLockFile(lockFile, owner); acquired = true; }
      catch (error) { if (error.code !== 'EEXIST') throw error; }
      completed = true;
    } finally {
      if (completed) fs.unlinkSync(claimFile);
    }
  }
  if (!acquired) throw locked('The store was acquired by another server.');
  let released = false;
  return {
    assertOwned() {
      let current;
      try { current = lockRecord(lockFile); }
      catch { throw locked('Store ownership was lost; no further writes are allowed.'); }
      if (released || current.token !== owner.token || current.pid !== owner.pid) throw locked('Store ownership was lost; no further writes are allowed.');
    },
    release() {
      if (released) return;
      let current;
      try { current = lockRecord(lockFile); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      if (current && current.token === owner.token && current.pid === owner.pid) fs.unlinkSync(lockFile);
      released = true;
    },
  };
}
function recordMap(records, validate, label) {
  if (!Array.isArray(records)) throw problem('VALIDATION', label + ' must be an array', 400);
  const map = new Map();
  for (const value of records) {
    const record = validate(value);
    if (map.has(record.id)) throw problem('VALIDATION', 'Duplicate ' + label + ' ID', 400);
    map.set(record.id, record);
  }
  return [...map.values()];
}
function validateWorkspace(value, internal = false) {
  if (!object(value) || value.schema !== WORKSPACE_SCHEMA) throw problem('VALIDATION', 'Expected an otklik.workspace.v1 workspace', 400);
  const allowed = internal ? ['schema', 'surveys', 'results', 'requestSignatures'] : ['schema', 'surveys', 'results'];
  if (Object.keys(value).some(key => !allowed.includes(key))) throw problem('VALIDATION', 'Unknown workspace field', 400);
  return {
    schema: WORKSPACE_SCHEMA,
    surveys: recordMap(value.surveys, C.validateSurvey, 'surveys'),
    results: recordMap(value.results, C.validateResult, 'results'),
  };
}
function loadState(dataFile) {
  let raw;
  try { raw = fs.readFileSync(dataFile, 'utf8'); }
  catch (error) {
    if (error.code === 'ENOENT') return { schema: WORKSPACE_SCHEMA, surveys: [], results: [], requestSignatures: {} };
    throw error;
  }
  try {
    const value = JSON.parse(raw.replace(/^\uFEFF/, ''));
    const validated = validateWorkspace(value, true);
    const signatures = value.requestSignatures === undefined ? {} : value.requestSignatures;
    if (!object(signatures)) throw new Error('Invalid request signatures');
    const results = new Map(validated.results.map(result => [result.id, result]));
    for (const [id, signature] of Object.entries(signatures)) {
      if (typeof signature !== 'string' || !results.has(id)) throw new Error('Invalid request signature');
      const input = JSON.parse(signature);
      const result = results.get(id);
      if (!object(input) || input.id !== id || canonical(input) !== signature) throw new Error('Invalid original request');
      const recreated = C.createResult(result.surveySnapshot, input);
      for (const key of ['id', 'surveyId', 'surveyRevision', 'respondent', 'answers', 'surveySnapshot']) {
        if (!equal(recreated[key], result[key])) throw new Error('Original request does not match its result');
      }
    }
    return { ...validated, requestSignatures: { ...signatures } };
  } catch (cause) {
    throw problem('STORE_CORRUPT', 'Cannot open the data store; it was left untouched. ' + cause.message, 500);
  }
}
async function persist(dataFile, next, assertOwned) {
  assertOwned();
  await fsp.mkdir(path.dirname(dataFile), { recursive: true });
  const temporary = dataFile + '.' + process.pid + '.' + randomUUID() + '.tmp';
  let handle;
  try {
    handle = await fsp.open(temporary, 'wx', 0o600);
    await handle.writeFile(JSON.stringify(next, null, 2) + '\n', 'utf8');
    await handle.sync();
    await handle.close();
    handle = null;
    assertOwned();
    await fsp.rename(temporary, dataFile);
  } catch (error) {
    if (handle) await handle.close().catch(() => {});
    await fsp.unlink(temporary).catch(() => {});
    throw error;
  }
}
function send(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(value));
}
async function readJson(req) {
  if (!/^application\/json(?:\s*;.*)?$/i.test(req.headers['content-type'] || '')) throw problem('VALIDATION', 'Content-Type must be application/json', 400);
  if (Number(req.headers['content-length']) > MAX_BODY) throw problem('VALIDATION', 'Request limit is 5 MiB', 400);
  let length = 0;
  const chunks = [];
  for await (const chunk of req) {
    length += chunk.length;
    if (length > MAX_BODY) throw problem('VALIDATION', 'Request limit is 5 MiB', 400);
    chunks.push(chunk);
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8').replace(/^\uFEFF/, '')); }
  catch { throw problem('VALIDATION', 'Invalid JSON body', 400); }
}
function checkLocalRequest(req, server) {
  const port = server.address().port;
  const allowed = new Set(['localhost:' + port, '127.0.0.1:' + port]);
  if (port === 80) { allowed.add('localhost'); allowed.add('127.0.0.1'); }
  if (!allowed.has((req.headers.host || '').toLowerCase())) throw problem('VALIDATION', 'Host must be localhost or 127.0.0.1 on the service port', 400);
  const origin = req.headers.origin;
  if (origin !== undefined && ![...allowed].some(value => origin.toLowerCase() === 'http://' + value)) throw problem('VALIDATION', 'Origin must be the local service', 400);
}
function importRecords(state, input) {
  if (!object(input)) throw problem('VALIDATION', 'Expected an import object', 400);
  let incoming;
  if (input.schema === WORKSPACE_SCHEMA) incoming = validateWorkspace(input);
  else if (Object.keys(input).length === 1 && Object.hasOwn(input, 'survey')) incoming = { surveys: [C.validateSurvey(input.survey)], results: [] };
  else if (Object.keys(input).length === 1 && Object.hasOwn(input, 'result')) incoming = { surveys: [], results: [C.validateResult(input.result)] };
  else throw problem('VALIDATION', 'Expected {survey}, {result}, or an otklik.workspace.v1 workspace', 400);
  const next = { ...state, surveys: [...state.surveys], results: [...state.results] };
  let changed = false;
  for (const kind of ['surveys', 'results']) {
    const existing = new Map(next[kind].map(record => [record.id, record]));
    for (const record of incoming[kind]) {
      if (existing.has(record.id)) {
        if (!equal(existing.get(record.id), record)) throw problem('CONFLICT', 'An imported ID already contains different data: ' + record.id, 409);
      } else { existing.set(record.id, record); next[kind].push(record); changed = true; }
    }
  }
  return { next, changed };
}
function createServer(options = {}) {
  const dataFile = storePath(options.dataFile || path.join(ROOT, '.local-runtime', 'data', 'otklik.json'), options.storageRoot);
  const staticDir = path.resolve(options.staticDir || path.join(ROOT, 'dist'));
  const ownership = ownStore(dataFile);
  let state;
  try { state = loadState(dataFile); }
  catch (error) { ownership.release(); throw error; }
  let closing = false;
  let queue = Promise.resolve();
  function mutate(action) {
    if (closing) return Promise.reject(problem('STORE_LOCKED', 'The server is closing', 500));
    const operation = queue.then(async () => {
      ownership.assertOwned();
      const { next, status = 200, value, changed = true } = action(state);
      if (changed) { await persist(dataFile, next, ownership.assertOwned); state = next; }
      return { status, value };
    });
    queue = operation.catch(() => {});
    return operation;
  }
  const server = http.createServer(async (req, res) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'");
    try {
      checkLocalRequest(req, server);
      const url = new URL(req.url, 'http://' + req.headers.host);
      const route = url.pathname, method = req.method;
      if (options.fixed && method !== 'GET' && !(method === 'POST' && route === '/api/results'))
        throw problem('FIXED', 'The task owns this survey definition', 403);
      if (method === 'GET' && route === '/api/health') return send(res, 200, { app: 'otklik', version: '3.0.0' });
      if (method === 'GET' && route === '/api/surveys') return send(res, 200, state.surveys);
      if (method === 'GET' && route === '/api/results') {
        const surveyId = url.searchParams.get('surveyId');
        return send(res, 200, surveyId === null ? state.results : state.results.filter(result => result.surveyId === surveyId));
      }
      if (method === 'GET' && route === '/api/backup') return send(res, 200, workspace(state));
      const item = /^\/api\/(surveys|results)\/([^/]+)$/.exec(route);
      if (method === 'GET' && item) {
        const record = state[item[1]].find(value => value.id === item[2]);
        if (!record) throw problem('NOT_FOUND', 'Record not found', 404);
        return send(res, 200, record);
      }
      if (method === 'POST' && route === '/api/surveys') {
        const body = await readJson(req);
        const response = await mutate(current => {
          const survey = C.createSurvey(body);
          return { next: { ...current, surveys: [...current.surveys, survey] }, status: 201, value: survey };
        });
        return send(res, response.status, response.value);
      }
      if (method === 'PUT' && item && item[1] === 'surveys') {
        const body = await readJson(req);
        if (!object(body) || Object.keys(body).some(key => !['survey', 'expectedRevision'].includes(key)) || !Object.hasOwn(body, 'survey')) throw problem('VALIDATION', 'Expected {expectedRevision, survey}', 400);
        const response = await mutate(current => {
          const existing = current.surveys.find(value => value.id === item[2]);
          if (!existing) throw problem('NOT_FOUND', 'Survey not found', 404);
          const survey = C.updateSurvey(existing, body.survey, body.expectedRevision);
          return { next: { ...current, surveys: current.surveys.map(value => value.id === survey.id ? survey : value) }, value: survey };
        });
        return send(res, response.status, response.value);
      }
      if (method === 'POST' && route === '/api/results') {
        const body = await readJson(req);
        if (!object(body)) throw problem('VALIDATION', 'Expected a result request', 400);
        const signature = canonical(body);
        const response = await mutate(current => {
          const existing = current.results.find(value => value.id === body.id);
          if (existing) {
            if (Object.hasOwn(current.requestSignatures, body.id) && current.requestSignatures[body.id] === signature) return { changed: false, value: existing };
            throw problem('CONFLICT', 'Result ID already contains a different submission', 409);
          }
          const survey = current.surveys.find(value => value.id === body.surveyId);
          if (!survey) throw problem('NOT_FOUND', 'Survey not found', 404);
          const result = C.createResult(survey, body);
          const requestSignatures = { ...current.requestSignatures };
          if (body.id !== undefined) requestSignatures[result.id] = signature;
          return { next: { ...current, results: [...current.results, result], requestSignatures }, status: 201, value: result };
        });
        return send(res, response.status, response.value);
      }
      if (method === 'POST' && route === '/api/import') {
        const body = await readJson(req);
        const response = await mutate(current => {
          const { next, changed } = importRecords(current, body);
          return { next, changed, value: workspace(next) };
        });
        return send(res, response.status, response.value);
      }
      if ((method === 'GET' || method === 'HEAD') && STATIC_FILES.has(route)) {
        const [name, type] = STATIC_FILES.get(route);
        const file = path.join(staticDir, name);
        const [realRoot, realFile] = await Promise.all([fsp.realpath(staticDir), fsp.realpath(file)]);
        if (path.dirname(realFile) !== realRoot) throw problem('NOT_FOUND', 'File not found', 404);
        let content = await fsp.readFile(realFile);
        if (options.fixed && name === 'index.html') {
          const surveyId = state.surveys[0].id;
          content = Buffer.from(content.toString().replace('<body>', '<body class="task-form" data-survey="'+surveyId+'">')
            .replace('ДЛЯ ЛЮДЕЙ И ИИ-АГЕНТОВ','AGPK · Ответ сохраняется локально'));
        }
        res.writeHead(200, { 'Content-Type': type, 'Content-Length': content.length, 'Cache-Control': 'no-store' });
        return res.end(method === 'HEAD' ? undefined : content);
      }
      throw problem('NOT_FOUND', 'Route not found', 404);
    } catch (error) {
      if (res.headersSent || res.destroyed) return;
      let status = error.status || (error.code === 'CONFLICT' ? 409 : error.code === 'VALIDATION' ? 400 : error.code === 'ENOENT' ? 404 : 500);
      if (![400, 403, 404, 409, 500].includes(status)) status = 500;
      const body = { error: status === 500 ? 'Could not complete the operation; stored data was left unchanged' : error.message, code: status === 500 ? 'INTERNAL' : error.code || 'VALIDATION' };
      if (status !== 500 && error.details !== undefined) body.details = error.details;
      send(res, status, body);
    }
  });
  server.requestTimeout = 30_000;
  server.headersTimeout = 15_000;
  let closeFinished;
  function finishClose() {
    closing = true;
    if (!closeFinished) closeFinished = queue.then(() => ownership.release());
    return closeFinished;
  }
  const nativeClose = server.close;
  server.close = function (callback) {
    closing = true;
    nativeClose.call(server, error => {
      finishClose().then(() => { if (callback) callback(error); }, releaseError => { if (callback) callback(releaseError); });
    });
    return server;
  };
  const nativeListen = server.listen;
  server.listen = function (...args) {
    if (closing) throw problem('STORE_LOCKED', 'A closed server cannot be restarted; create a fresh server instance', 500);
    try { return nativeListen.apply(server, args); }
    catch (error) { closing = true; ownership.release(); throw error; }
  };
  server.on('close', () => { finishClose().catch(() => {}); });
  server.on('error', () => {
    if (!server.listening) { closing = true; ownership.release(); }
  });
  return server;
}
module.exports = { createServer };
if (require.main === module) {
  try {
    const args = process.argv.slice(2);
    let port = 8765, dataFile;
    while (args.length) {
      const option = args.shift(), value = args.shift();
      if (!value || !['--port', '--data'].includes(option)) throw new Error('Usage: node tools/server.cjs [--port N] [--data PATH]');
      if (option === '--port') {
        port = Number(value);
        if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Port must be an integer from 1 to 65535');
      } else dataFile = path.resolve(value);
    }
    const server = createServer({ dataFile });
    server.on('error', error => { console.error(error.message); process.exitCode = 1; });
    server.listen(port, '127.0.0.1', () => console.log('Отклик: http://127.0.0.1:' + port));
  } catch (error) { console.error(error.message); process.exitCode = 1; }
}
