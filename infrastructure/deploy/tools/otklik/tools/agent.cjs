#!/usr/bin/env node
'use strict';
// Reads explicit input files and talks only to the local service.
const fsp = require('node:fs/promises');
const path = require('node:path');
const C = require('../dist/survey-core.js');
const ROOT = path.resolve(__dirname, '..');
const MAX_FILE = 5 * 1024 * 1024;
const USAGE = 'Usage: node tools/agent.cjs [--url http://127.0.0.1:8765] surveys | survey ID | create FILE | update ID FILE --revision N | respond FILE | results [SURVEY_ID] | result ID | import FILE | backup | markdown RESULT_ID [--out NEW_FILE]';

function argumentsFor(argv) {
  const args = [], options = { url: 'http://127.0.0.1:8765' }, seen = new Set();
  for (let i = 0; i < argv.length; i++) {
    const value = argv[i];
    if (['--url', '--out', '--revision'].includes(value)) {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('Missing value for ' + value);
      if (seen.has(value)) throw new Error('Repeated option: ' + value);
      seen.add(value);
      options[value.slice(2)] = argv[++i];
    } else if (value.startsWith('--')) throw new Error('Unknown option: ' + value);
    else args.push(value);
  }
  const url = new URL(options.url);
  if (url.protocol !== 'http:' || !['localhost', '127.0.0.1'].includes(url.hostname) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('--url must be an HTTP localhost or 127.0.0.1 service origin');
  options.url = url.origin;
  return { args, options };
}
async function read(file) {
  const handle = await fsp.open(path.resolve(file), 'r');
  try {
    const stat = await handle.stat();
    if (!stat.isFile() || stat.size > MAX_FILE) throw new Error('Input must be a JSON file of at most 5 MiB');
    const content = await handle.readFile('utf8');
    if (Buffer.byteLength(content) > MAX_FILE) throw new Error('Input limit is 5 MiB');
    return JSON.parse(content.replace(/^\uFEFF/, ''));
  } finally { await handle.close(); }
}
async function outputFile(filename, content) {
  const resolved = path.resolve(filename), relative = path.relative(ROOT, resolved);
  if (!relative || relative === '..' || relative.startsWith('..' + path.sep) || path.isAbsolute(relative)) throw new Error('--out must name a new file inside the project directory');
  const realRoot = await fsp.realpath(ROOT), realParent = await fsp.realpath(path.dirname(resolved));
  const parentRelative = path.relative(realRoot, realParent);
  if (parentRelative === '..' || parentRelative.startsWith('..' + path.sep) || path.isAbsolute(parentRelative)) throw new Error('--out parent must remain inside the project directory');
  await fsp.writeFile(resolved, content, { encoding: 'utf8', flag: 'wx', mode: 0o600 });
  process.stderr.write('Wrote ' + resolved + '\n');
}
async function main(argv) {
  const { args, options } = argumentsFor(argv), command = args.shift();
  async function request(route, method = 'GET', body) {
    const response = await fetch(options.url + route, {
      method, redirect: 'error', headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(30_000),
    });
    const value = await response.json();
    if (!response.ok) throw new Error((value.code || 'HTTP_' + response.status) + ': ' + (value.error || response.statusText) + (value.details ? ' ' + JSON.stringify(value.details) : ''));
    return value;
  }
  function count(min, max = min) {
    if (args.length < min || args.length > max) throw new Error(USAGE);
    if (options.revision !== undefined && command !== 'update') throw new Error('--revision is only valid for update');
  }
  let value;
  if (command === 'surveys') { count(0); value = await request('/api/surveys'); }
  else if (command === 'survey') { count(1); value = await request('/api/surveys/' + encodeURIComponent(args[0])); }
  else if (command === 'create') { count(1); value = await request('/api/surveys', 'POST', await read(args[0])); }
  else if (command === 'update') {
    count(2);
    const expectedRevision = Number(options.revision);
    if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 1) throw new Error('update requires --revision N with a positive integer');
    value = await request('/api/surveys/' + encodeURIComponent(args[0]), 'PUT', { expectedRevision, survey: await read(args[1]) });
  }
  else if (command === 'respond') { count(1); value = await request('/api/results', 'POST', await read(args[0])); }
  else if (command === 'results') { count(0, 1); value = await request('/api/results' + (args.length ? '?surveyId=' + encodeURIComponent(args[0]) : '')); }
  else if (command === 'result' || command === 'markdown') {
    count(1); value = await request('/api/results/' + encodeURIComponent(args[0]));
    if (command === 'markdown') value = C.resultMarkdown(value);
  }
  else if (command === 'import') { count(1); value = await request('/api/import', 'POST', await read(args[0])); }
  else if (command === 'backup') { count(0); value = await request('/api/backup'); }
  else throw new Error(USAGE);
  const content = (typeof value === 'string' ? value : JSON.stringify(value, null, 2)) + '\n';
  if (options.out) await outputFile(options.out, content);
  else process.stdout.write(content);
}
module.exports = { main };
if (require.main === module) main(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode = 1; });
