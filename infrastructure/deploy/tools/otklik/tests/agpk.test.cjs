const test = require('node:test');
const assert = require('node:assert/strict');
const {compile, collect} = require('../tools/agpk.cjs');
const {createResult} = require('../dist/survey-core.js');
const request = {
  project:'p', task:'t', instance:'i', form:'a', node:'n',
  definition:{title:'Review', reviewer:{kind:'agent'},
    questions:[{id:'q1', title:'Decision?', type:'text', required:true}]}
};
const {survey, fingerprint} = compile(request);
const result = s => createResult(s, {
  surveyId:s.id, surveyRevision:s.revision,
  respondent:{kind:'human'}, answers:{q1:{text:'Yes'}}
});
const read = (...results) => collect(request, {surveys:[survey], results});
for (const key of ['project','task','instance','form','node']) {
  test('reject blank '+key, () =>
    assert.throws(() => compile({...request,[key]:' '}), /scope/));
  test('bind fingerprint to '+key, () =>
    assert.notEqual(compile({...request,[key]:'other'}).fingerprint, fingerprint));
}
test('stable across JSON round trip', () =>
  assert.deepEqual(compile(JSON.parse(JSON.stringify(request))), compile(request)));
test('reject generated question ID', () => {
  const r = structuredClone(request);
  delete r.definition.questions[0].id;
  assert.throws(() => compile(r), /stable/);
});
test('empty inbox pending', () => assert.equal(read().status, 'pending'));
test('first response answered', () => assert.equal(read(result(survey)).status, 'answered'));
test('affirmative answer cannot approve', () => assert.equal(read(result(survey)).approval, false));
test('reject duplicate response', () => {
  const r = result(survey);
  assert.throws(() => read(r,r), /duplicate/);
});
test('reject foreign snapshot', () => {
  const other = compile({...request,instance:'other'}).survey;
  assert.throws(() => read(result(other)), /Mismatched/);
});
test('reject extra survey', () =>
  assert.throws(() => collect(request,{surveys:[survey,survey],results:[]}), /Survey changed/));
