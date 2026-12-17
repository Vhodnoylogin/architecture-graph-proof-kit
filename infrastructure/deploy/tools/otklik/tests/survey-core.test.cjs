'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const crypto = require('node:crypto');
const C = require('../dist/survey-core.js');

const copy = value => JSON.parse(JSON.stringify(value));
function definition() {
  return {
    title: 'Повторяемое название',
    description: 'Любой опрос без предметных ограничений.',
    reviewer: { kind: 'human', name: 'Автор' },
    questions: [
      { id: 'single', title: 'Один вариант', required: true, type: 'single', options: [{ id: 'a', label: 'Первый' }, { id: 'b', label: 'Второй' }] },
      { id: 'multiple', title: 'Несколько вариантов', required: true, type: 'multiple', options: [{ id: 'a', label: 'Первый' }, { id: 'b', label: 'Второй' }, { id: 'c', label: 'Третий' }] },
      { id: 'single_other', title: 'Вариант или свой ответ', required: true, type: 'single_other', options: [{ id: 'a', label: 'Первый' }, { id: 'b', label: 'Второй' }] },
      { id: 'text', title: 'Свободный ответ', required: true, type: 'text', options: [] }
    ]
  };
}
function answers() { return { single: { optionId: 'a' }, multiple: { optionIds: ['c', 'a'] }, single_other: { otherText: 'Мой вариант' }, text: { text: 'Свободный ответ\nВторая строка' } }; }
function resultInput(survey, extra = {}) { return { surveyId: survey.id, surveyRevision: survey.revision, respondent: { kind: 'agent', name: 'Помощник' }, answers: answers(), ...extra }; }
function validation(fn) { assert.throws(fn, error => error instanceof Error && error.code === 'VALIDATION' && /[А-Яа-яЁё]/.test(error.message)); }
function conflict(fn) { assert.throws(fn, error => error instanceof Error && error.code === 'CONFLICT'); }

test('frozen public API supports CommonJS and the browser global without dependencies', () => {
  assert(Object.isFrozen(C));
  assert.deepEqual(Object.keys(C).sort(), ['createResult', 'createSurvey', 'newId', 'resultMarkdown', 'updateSurvey', 'validateAnswers', 'validateResult', 'validateSurvey'].sort());
  const context = vm.createContext({ crypto: { randomUUID: () => crypto.randomUUID() } });
  vm.runInContext(fs.readFileSync(require.resolve('../dist/survey-core.js'), 'utf8'), context);
  assert.equal(typeof context.OtklikCore.createSurvey, 'function');
  assert(Object.isFrozen(context.OtklikCore));
  assert.match(context.OtklikCore.newId(), /^[0-9a-f-]{36}$/);
});

test('new surveys have unique UUIDs even with equal titles and generate missing stable IDs', () => {
  const first = C.createSurvey(definition()), second = C.createSurvey(definition());
  assert.equal(first.title, second.title);
  assert.notEqual(first.id, second.id);
  assert.equal(first.revision, 1);
  assert.equal(first.schema, 'otklik.survey.v1');
  assert.equal(first.createdAt, first.updatedAt);
  assert.equal(new Date(first.createdAt).toISOString(), first.createdAt);
  const input = definition();
  delete input.questions[0].id;
  delete input.questions[0].options[0].id;
  const before = copy(input), generated = C.createSurvey(input);
  assert.match(generated.questions[0].id, /^[0-9a-f-]{36}$/);
  assert.match(generated.questions[0].options[0].id, /^[0-9a-f-]{36}$/);
  assert.deepEqual(input, before);
  assert.deepEqual(C.validateSurvey(copy(generated)), generated);
});

test('survey updates preserve identity and stable IDs, increment revisions, and reject stale changes atomically', () => {
  const first = C.createSurvey(definition()), original = copy(first), changed = definition();
  changed.title = 'Новое название';
  changed.questions[0].options.reverse();
  const second = C.updateSurvey(first, changed, 1);
  assert.equal(second.id, first.id);
  assert.equal(second.createdAt, first.createdAt);
  assert.equal(second.revision, 2);
  assert.equal(second.questions[0].id, first.questions[0].id);
  assert.equal(second.questions[0].options[0].id, 'b');
  assert.deepEqual(first, original);
  conflict(() => C.updateSurvey(second, changed, 1));
  validation(() => C.updateSurvey(second, changed, '2'));
  validation(() => C.updateSurvey(second, { ...changed, title: '' }, 2));
  assert.equal(second.title, 'Новое название');
});

test('all four answer types retain IDs and arbitrary inert text for humans and agents', () => {
  for (const authorKind of ['human', 'agent']) for (const respondentKind of ['human', 'agent']) {
    const input = definition();
    input.reviewer.kind = authorKind;
    input.questions[0].title = '<script>alert("текст")</script>';
    const survey = C.createSurvey(input), supplied = answers();
    supplied.text.text = '<b>Не HTML</b>\n[Просто данные](javascript:alert(1))';
    const value = C.createResult(survey, resultInput(survey, { respondent: { kind: respondentKind, name: 'Участник' }, answers: supplied }));
    assert.equal(value.respondent.kind, respondentKind);
    assert.equal(value.surveySnapshot.reviewer.kind, authorKind);
    assert.deepEqual(value.answers, supplied);
    assert.deepEqual(C.validateResult(copy(value)), value);
    assert.equal(value.schema, 'otklik.result.v1');
  }
});

test('other is an exclusive typed answer, never an implicit option or ordinary single extension', () => {
  const survey = C.createSurvey(definition()), valid = answers();
  assert.deepEqual(C.validateAnswers(survey, { ...valid, single_other: { optionId: 'b' } }).single_other, { optionId: 'b' });
  for (const answer of [{ optionId: 'other' }, { optionId: 'a', otherText: 'Свой' }, { otherText: '' }, {}, { text: 'Свой' }]) validation(() => C.validateAnswers(survey, { ...valid, single_other: answer }));
  validation(() => C.validateAnswers(survey, { ...valid, single: { otherText: 'Свой' } }));
  const explicit = definition();
  explicit.questions[0].options[0].id = 'other';
  assert.deepEqual(C.validateAnswers(C.createSurvey(explicit), { ...valid, single: { optionId: 'other' } }).single, { optionId: 'other' });
});

test('complete answers enforce required fields while drafts and optional blanks normalize safely', () => {
  const survey = C.createSurvey(definition());
  validation(() => C.validateAnswers(survey, {}));
  assert.deepEqual(C.validateAnswers(survey, {}, { complete: false }), {});
  validation(() => C.validateAnswers(survey, { ...answers(), text: { text: ' \n\t' } }));
  validation(() => C.validateAnswers(survey, { ...answers(), multiple: { optionIds: [] } }));
  const input = definition();
  input.questions.forEach(question => { question.required = false; });
  const optional = C.createSurvey(input);
  assert.deepEqual(C.validateAnswers(optional, { text: { text: ' \n' }, multiple: { optionIds: [] } }), {});
  assert.deepEqual(C.validateAnswers(optional, {}), {});
  validation(() => C.validateAnswers(optional, { text: { text: '' , optionId: 'a' } }));
  validation(() => C.validateAnswers(optional, {}, { complete: 'false' }));
});

test('answer validation rejects unknown IDs, duplicates, malformed values and extraneous fields without mutation', () => {
  const survey = C.createSurvey(definition()), valid = answers(), original = copy(valid);
  for (const mutate of [
    value => { value.missing = { text: 'Чужой' }; },
    value => { value.single.optionId = 'missing'; },
    value => { value.multiple.optionIds = ['a', 'a']; },
    value => { value.multiple.optionIds = ['missing']; },
    value => { value.multiple.optionIds = 'a'; },
    value => { value.text.text = 1; },
    value => { value.text = null; },
    value => { value.text = undefined; },
    value => { value.single.extra = true; },
    value => { value.single.optionIds = ['a']; },
    value => { value.text.text = 'x'.repeat(20001); }
  ]) {
    const bad = copy(valid); mutate(bad);
    validation(() => C.validateAnswers(survey, bad));
  }
  assert.deepEqual(valid, original);
});

test('results have separate UUIDs, exact detached immutable snapshots and survive later survey changes', () => {
  const survey = C.createSurvey(definition()), original = copy(survey), input = resultInput(survey);
  const first = C.createResult(survey, input), second = C.createResult(survey, input);
  assert.notEqual(first.id, second.id);
  assert.deepEqual(first.surveySnapshot, original);
  assert.notEqual(first.surveySnapshot, survey);
  assert(Object.isFrozen(first));
  assert(Object.isFrozen(first.surveySnapshot.questions[0].options[0]));
  assert(Object.isFrozen(first.answers.multiple.optionIds));
  assert.throws(() => { first.answers.text.text = 'Новая версия'; }, TypeError);
  survey.title = 'Изменение исходного объекта';
  input.answers.text.text = 'Изменение исходных ответов';
  assert.equal(first.surveySnapshot.title, original.title);
  assert.equal(first.answers.text.text, 'Свободный ответ\nВторая строка');
  const updated = C.updateSurvey(original, definition(), 1);
  assert.deepEqual(C.validateResult(copy(first)), first);
  conflict(() => C.createResult(updated, resultInput(original)));
  conflict(() => C.createResult(original, { ...resultInput(original), surveyId: C.newId() }));
  const exactId = C.newId();
  assert.equal(C.createResult(original, resultInput(original, { id: exactId })).id, exactId);
});

test('stored validators never regenerate identity and reject inconsistent or incomplete saved records', () => {
  const survey = C.createSurvey(definition()), result = C.createResult(survey, resultInput(survey));
  for (const mutate of [
    value => { delete value.id; }, value => { delete value.questions[0].id; }, value => { delete value.questions[0].options[0].id; },
    value => { value.revision = 0; }, value => { value.revision = 1.1; }, value => { value.id = 'not-a-uuid'; },
    value => { value.schema = 'unknown'; }, value => { value.updatedAt = 'yesterday'; }, value => { value.createdAt = '2026-02-31T00:00:00.000Z'; },
    value => { value.updatedAt = '2000-01-01T00:00:00.000Z'; }, value => { value.questions[0].type = 'html'; }
  ]) { const bad = copy(survey); mutate(bad); validation(() => C.validateSurvey(bad)); }
  for (const mutate of [
    value => { delete value.id; }, value => { delete value.createdAt; }, value => { delete value.surveySnapshot.questions[0].id; },
    value => { value.schema = 'unknown'; }, value => { value.respondent.kind = 'robot'; }, value => { value.answers = {}; }
  ]) { const bad = copy(result); mutate(bad); validation(() => C.validateResult(bad)); }
  const inconsistent = copy(result); inconsistent.surveyRevision += 1;
  validation(() => C.validateResult(inconsistent));
  const foreign = copy(result); foreign.surveySnapshot.id = C.newId();
  validation(() => C.validateResult(foreign));
});

test('survey definitions enforce bounded structure, option identity and distinct labels', () => {
  for (const mutate of [
    value => { value.title = ' '; }, value => { value.title = 'a'.repeat(201); }, value => { value.description = 'x'.repeat(10001); },
    value => { value.questions = []; }, value => { value.questions = Array.from({ length: 101 }, (_, i) => ({ id: 'q' + i, title: 'Q', type: 'text' })); },
    value => { value.questions[1].id = value.questions[0].id; }, value => { value.questions[0].id = 'q.id'; },
    value => { value.questions[0].options[1].id = 'a'; }, value => { value.questions[0].options[1].label = 'Первый'; },
    value => { value.questions[0].options[1].label = ' Первый '; }, value => { value.questions[0].options = [{ id: 'a', label: 'A' }]; },
    value => { value.questions[0].options = Array.from({ length: 51 }, (_, i) => ({ id: 'o' + i, label: 'L' + i })); },
    value => { value.questions[3].options = [{ id: 'a', label: 'A' }]; }, value => { value.questions[0].required = 'yes'; },
    value => { value.questions[0].title = 'x'.repeat(2001); }, value => { value.questions[0].description = 'x'.repeat(5001); },
    value => { value.questions[0].options[0].label = 'x'.repeat(1001); }, value => { value.reviewer.name = 'x'.repeat(201); },
    value => { value.reviewer.kind = 'system'; }, value => { value.unknown = true; }
  ]) { const bad = definition(); mutate(bad); validation(() => C.createSurvey(bad)); }
});

test('JSON structural hazards, prototypes, accessors and sparse arrays are rejected without execution or pollution', () => {
  const survey = C.createSurvey(definition());
  for (const key of ['__proto__', 'constructor', 'prototype']) {
    const bad = JSON.parse('{"' + key + '":{"polluted":true}}');
    validation(() => C.validateAnswers(survey, bad, { complete: false }));
    const definitionWithReservedId = definition(); definitionWithReservedId.questions[0].id = key;
    validation(() => C.createSurvey(definitionWithReservedId));
  }
  let getterCalls = 0;
  const getter = {}; Object.defineProperty(getter, 'single', { enumerable: true, get() { getterCalls++; return { optionId: 'a' }; } });
  validation(() => C.validateAnswers(survey, getter, { complete: false }));
  assert.equal(getterCalls, 0);
  validation(() => C.validateAnswers(survey, Object.create({ single: { optionId: 'a' } }), { complete: false }));
  const sparse = definition(); sparse.questions = new Array(2);
  validation(() => C.createSurvey(sparse));
  const extra = definition(); extra.questions.extra = true;
  validation(() => C.createSurvey(extra));
  const inheritedMap = definition();
  Object.setPrototypeOf(inheritedMap.questions, { map() { getterCalls++; return []; } });
  validation(() => C.createSurvey(inheritedMap));
  assert.equal(getterCalls, 0);
  assert.equal({}.polluted, undefined);
  const noPrototype = Object.create(null); noPrototype.text = { text: 'Допустимо' };
  assert.deepEqual(C.validateAnswers(survey, noPrototype, { complete: false }), { text: { text: 'Допустимо' } });
});

test('readable Markdown reports identifiers, participants, revision, answer labels and inert authored content', () => {
  const input = definition();
  input.title = 'Заголовок <script> & [ссылка]';
  input.questions[0].description = '![не картинка](https://example.test/a.png)';
  const survey = C.createSurvey(input), result = C.createResult(survey, resultInput(survey));
  const markdown = C.resultMarkdown(copy(result));
  for (const text of [survey.id, result.id, 'Ревизия: 1', 'Автор: Человек: Автор', 'Респондент: Агент: Помощник', 'Первый', 'Третий', 'Мой вариант', 'Свободный ответ', 'Вторая строка']) assert(markdown.includes(text), text);
  assert(!markdown.includes('<script>'));
  assert(markdown.includes('&lt;script&gt;'));
  assert(!markdown.includes('![не картинка]'));
  assert(markdown.endsWith('\n'));
});
