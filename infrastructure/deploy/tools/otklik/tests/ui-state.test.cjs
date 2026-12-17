'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const C = require('../dist/survey-core.js');
const source = fs.readFileSync(require.resolve('../dist/survey-app.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function harness(surveys, hash, initial = {}, settings = {}) {
  const values = new Map(Object.entries(initial)), documentEvents = [], mainEvents = {}, windowEvents = {};
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, {innerHTML:'',textContent:'',hidden:true,querySelectorAll:()=>[],querySelector:()=>null,scrollIntoView(){},addEventListener(type,fn){if(id==='main')mainEvents[type]=fn;}});
    return elements.get(id);
  }
  const location = {hash}, pending = [], pendingGets = [];
  let submitted;
  const context = vm.createContext({
    window:{OtklikCore:{...C,validateAnswers:(survey,answers)=>C.validateAnswers(JSON.parse(JSON.stringify(survey)),JSON.parse(JSON.stringify(answers)))},addEventListener(type,fn){windowEvents[type]=fn;}},
    document:{getElementById:element,querySelectorAll:()=>[],addEventListener(type,fn,capture){documentEvents.push({type,fn,capture});}},
    localStorage:{get length(){return values.size;},key:i=>[...values.keys()][i],getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)},
    location,navigator:{},setTimeout:()=>0,clearTimeout(){},console,
    fetch:async(url,options)=>{
      if(options.method==='POST') {submitted=JSON.parse(options.body);return new Promise(resolve=>pending.push(()=>resolve({ok:true,json:async()=>C.createResult(surveys.find(s=>s.id===submitted.surveyId),submitted)})));}
      const value=url==='/api/surveys'?surveys:url==='/api/results'?[]:surveys.find(s=>url==='/api/surveys/'+s.id);
      const response={ok:true,json:async()=>value};
      if(url==='/api/surveys/'+settings.holdSurveyId)return new Promise(resolve=>pendingGets.push(()=>resolve(response)));
      return response;
    }
  });
  vm.runInContext(source,context);
  return {values,location,pending,pendingGets,elements,mainEvents,windowEvents,click(action){return documentEvents.find(e=>e.type==='click'&&!e.capture).fn({target:{closest:()=>({dataset:{action}})}});},async settle(){for(let i=0;i<5;i++)await tick();}};
}
function survey(title){return C.createSurvey({title,reviewer:{kind:'human'},questions:[{id:'comment',title:'Комментарий',type:'text'}]});}
test('finishing submission A after navigation preserves B draft and route',async()=>{
  const a=survey('A'),b=survey('B');
  const bKey=`otklik.response.v1:${b.id}:1`;
  const bDraft={id:C.newId(),surveyId:b.id,surveyRevision:1,respondent:{kind:'human',name:'B'},answers:{comment:{text:'Несохранённый ответ B'}}};
  const h=harness([a,b],'#/answer/'+a.id,{[bKey]:JSON.stringify(bDraft)});
  await h.settle();
  h.mainEvents.input({target:{id:'answer',dataset:{answer:'text',q:'comment'},value:'Ответ A',matches:()=>true}});
  const saving=h.click('submit-result');
  await h.settle();
  assert.equal(h.pending.length,1);
  h.location.hash='#/answer/'+b.id;
  await h.windowEvents.hashchange();
  h.pending[0]();await saving;
  assert.deepEqual(JSON.parse(h.values.get(bKey)),bDraft);
  assert.equal(h.location.hash,'#/answer/'+b.id);
  assert.equal(h.values.has(`otklik.response.v1:${a.id}:1`),false);
});
test('stale editor draft has an explicit way to reopen the current survey',async()=>{
  const original=survey('Original'),updated=C.updateSurvey(original,{title:'Updated',reviewer:original.reviewer,questions:original.questions},1);
  const key='otklik.editor.v1:'+original.id;
  const h=harness([updated],'#/edit/'+original.id,{[key]:JSON.stringify(original)});
  await h.settle();
  assert.match(h.elements.get('main').innerHTML,/data-action="discard-draft"/);
  await h.click('discard-draft');
  assert.equal(h.values.has(key),false);
  assert.match(h.elements.get('main').innerHTML,/value="Updated"/);
});
test('opening a revised survey exposes its old answer draft without applying it',async()=>{
  const original=survey('Original'),updated=C.updateSurvey(original,{title:'Updated',reviewer:original.reviewer,questions:original.questions},1);
  const key=`otklik.response.v1:${original.id}:1`;
  const oldDraft={id:C.newId(),surveyId:original.id,surveyRevision:1,respondent:{kind:'human',name:''},answers:{comment:{text:'Ответ на прежний вопрос'}}};
  const h=harness([updated],'#/answer/'+original.id,{[key]:JSON.stringify(oldDraft)});
  await h.settle();
  assert.match(h.elements.get('main').innerHTML,/data-action="old-response-export"/);
  assert.match(h.elements.get('main').innerHTML,/Скачать черновик версии 1/);
  assert.doesNotMatch(h.elements.get('main').innerHTML,/Ответ на прежний вопрос/);
  assert.deepEqual(JSON.parse(h.values.get(key)),oldDraft);
});
test('a late survey read cannot replace the identity of the current answer form',async()=>{
  const a=survey('First delayed survey'),b=C.createSurvey({title:'Second active survey',reviewer:{kind:'human'},questions:[{id:'channel',title:'Канал',type:'single_other',options:[{id:'a',label:'A'},{id:'b',label:'B'}]}]});
  const h=harness([a,b],'#/answer/'+a.id,{}, {holdSurveyId:a.id});
  await h.settle();assert.equal(h.pendingGets.length,1);
  h.location.hash='#/answer/'+b.id;await h.windowEvents.hashchange();
  h.pendingGets[0]();await h.settle();
  h.mainEvents.change({target:{id:'',dataset:{answer:'other',q:'channel'},matches:()=>true}});
  assert.match(h.elements.get('main').innerHTML,/Second active survey/);
  assert.doesNotMatch(h.elements.get('main').innerHTML,/First delayed survey/);
  const draft=JSON.parse(h.values.get(`otklik.response.v1:${b.id}:1`));
  assert.equal(draft.surveyId,b.id);
});
