'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fsp = require('node:fs/promises');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { randomUUID } = require('node:crypto');
const { createServer } = require('../tools/server.cjs');
const execute = promisify(execFile);
const ROOT = path.resolve(__dirname, '..'), QA = path.join(ROOT, '.local-runtime/qa/otklik');
const CLI = path.join(ROOT, 'tools/agent.cjs');
async function setup(t) {
  await fsp.mkdir(QA, { recursive: true });
  const dir = await fresh('agent-');
  const server = createServer({ dataFile: path.join(dir, 'store.json') });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(async () => { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); });
  return {
    dir,
    cli: (...args) => execute(process.execPath, [CLI, '--url', 'http://127.0.0.1:' + server.address().port, ...args], { cwd: ROOT, maxBuffer: 6 * 1024 * 1024 }),
    async file(name, value) { const file = path.join(dir, name); await fsp.writeFile(file, JSON.stringify(value)); return file; },
  };
}
test('CLI creates, reads, revises, submits, exports and imports through HTTP', async t => {
  const f = await setup(t);
  const definition = { title: 'Опрос CLI', reviewer: { kind: 'agent', name: 'Автор' }, questions: [{ id: 'q1', title: 'Ответ', type: 'text', required: true, options: [] }] };
  const input = await f.file('definition.json', definition);
  const survey = JSON.parse((await f.cli('create', input)).stdout);
  assert.equal(survey.title, definition.title);
  assert.deepEqual(JSON.parse((await f.cli('surveys')).stdout), [survey]);
  assert.deepEqual(JSON.parse((await f.cli('survey', survey.id)).stdout), survey);
  const request = { id: randomUUID(), surveyId: survey.id, surveyRevision: 1, respondent: { kind: 'agent', name: 'Исполнитель' }, answers: { q1: { text: 'Ответ через CLI' } } };
  const responseFile = await f.file('response.json', request);
  const result = JSON.parse((await f.cli('respond', responseFile)).stdout);
  assert.deepEqual(JSON.parse((await f.cli('respond', responseFile)).stdout), result);
  assert.deepEqual(JSON.parse((await f.cli('results', survey.id)).stdout), [result]);
  assert.deepEqual(JSON.parse((await f.cli('result', result.id)).stdout), result);
  const markdown = await f.cli('markdown', result.id);
  assert.match(markdown.stdout, /Ответ через CLI/);
  const output = path.join(f.dir, 'result.json');
  await f.cli('result', result.id, '--out', output);
  assert.deepEqual(JSON.parse(await fsp.readFile(output, 'utf8')), result);
  await assert.rejects(f.cli('result', result.id, '--out', output), error => /EEXIST/.test(error.stderr));
  const updateFile = await f.file('revision.json', { ...definition, title: 'Новая редакция CLI' });
  const revised = JSON.parse((await f.cli('update', survey.id, updateFile, '--revision', '1')).stdout);
  assert.equal(revised.revision, 2);
  await assert.rejects(f.cli('update', survey.id, updateFile, '--revision', '1'), error => /CONFLICT/.test(error.stderr));
  const backup = JSON.parse((await f.cli('backup')).stdout), backupFile = await f.file('backup.json', backup);
  assert.equal(backup.schema, 'otklik.workspace.v1');
  assert.deepEqual(JSON.parse((await f.cli('import', backupFile)).stdout), backup);
});
test('CLI rejects remote origins, oversized inputs and outputs outside its project', async t => {
  const f = await setup(t);
  await assert.rejects(execute(process.execPath, [CLI, '--url', 'https://example.com', 'surveys'], { cwd: ROOT }), error => /localhost/.test(error.stderr));
  await assert.rejects(f.cli('backup', '--out', path.resolve(ROOT, '..', 'outside-otklik.json')), error => /inside the project/.test(error.stderr));
  await assert.rejects(f.cli('update', randomUUID(), 'unused.json'), error => /--revision/.test(error.stderr));
  const large = path.join(f.dir, 'oversized.json');
  await fsp.writeFile(large, ' '.repeat(5 * 1024 * 1024 + 1));
  await assert.rejects(f.cli('create', large), error => /5 MiB/.test(error.stderr));
  assert.deepEqual(JSON.parse((await f.cli('surveys')).stdout), []);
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
