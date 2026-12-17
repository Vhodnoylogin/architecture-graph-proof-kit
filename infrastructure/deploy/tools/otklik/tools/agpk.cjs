'use strict';
const C = require('../dist/survey-core.js');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {isDeepStrictEqual: equal} = require('node:util');

function stable(x) {
  if (Array.isArray(x)) return x.map(stable);
  if (x && typeof x === 'object')
    return Object.fromEntries(Object.keys(x).sort().map(k=>[k,stable(x[k])]));
  return x;
}
function digest(x) {
  return createHash('sha256').update(JSON.stringify(stable(x))).digest('hex');
}
function compile({project,task,instance,form,node,definition}) {
  for (const key of [project,task,instance,form,node])
    if (typeof key !== 'string' || !key.trim()) throw Error('Specify task scope and graph node');
  for (const q of definition.questions) {
    if (!q.id || (q.options || []).some(o=>!o.id)) throw Error('Require stable question and option IDs');
  }
  const scope = {project,task,instance,form,node};
  const seed = digest({scope,definition});
  const id = [seed.slice(0,8),seed.slice(8,12),'5'+seed.slice(13,16),'8'+seed.slice(17,20),seed.slice(20,32)].join('-');
  const stamp = '1970-01-01T00:00:00.000Z';
  const survey = C.validateSurvey({...C.createSurvey(definition),id,createdAt:stamp,updatedAt:stamp});
  return {scope,survey,fingerprint:digest({scope,survey})};
}
function collect(input,data) {
  const {scope,survey,fingerprint} = compile(input);
  if (!equal(data.surveys,[survey])) throw Error('Survey changed');
  const seen = new Set();
  const responses = data.results.map(raw=>{
    const result=C.validateResult(raw);
    if (!equal(result.surveySnapshot,survey) || seen.has(result.id)) throw Error('Mismatched or duplicate result');
    seen.add(result.id);
    return {id:result.id,sha256:digest(result),respondent:result.respondent,answers:result.answers};
  });
  return {scope,fingerprint,status:responses.length?'answered':'pending',responses,approval:false};
}
function main(input) {
  const {request,operation} = input;
  const manifest = compile(request);
  if (operation==='compile') return manifest;
  if (operation==='collect') return collect(request,input.data);
  if (operation!=='serve') throw Error('Unknown operation');
  const {createServer}=require('./server.cjs');
  const file=path.resolve('responses.json');
  const data={schema:'otklik.workspace.v1',surveys:[manifest.survey],results:[]};
  if (!fs.existsSync(file)) fs.writeFileSync(file,JSON.stringify(data),{flag:'wx',mode:0o600});
  collect(request,JSON.parse(fs.readFileSync(file,'utf8')));
  const server=createServer({dataFile:file,storageRoot:process.cwd(),fixed:true});
  server.listen(0,'127.0.0.1',()=>console.log(JSON.stringify({
    url:'http://127.0.0.1:'+server.address().port+'/#/answer/'+manifest.survey.id,
    fingerprint:manifest.fingerprint
  })));
  function stop(){server.close();}
  process.once('SIGINT',stop);
  process.once('SIGTERM',stop);
}
module.exports={compile,collect};
if (require.main===module) {
  try {
    const result=main(JSON.parse(fs.readFileSync(0,'utf8')));
    if (result) console.log(JSON.stringify(result));
  } catch (error) { console.error(error.message);process.exitCode=1; }
}
