/* Отклик: pure, declarative survey records shared by browsers and Node. */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory(typeof require === 'function' ? require : null);
  else root.OtklikCore = factory(null);
}(typeof globalThis !== 'undefined' ? globalThis : this, function (nodeRequire) {
  'use strict';

  var SURVEY = 'otklik.survey.v1', RESULT = 'otklik.result.v1';
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var STABLE_ID = /^[A-Za-z0-9_-]{1,100}$/;
  var RESERVED = new Set(['__proto__', 'prototype', 'constructor']);
  var TYPES = new Set(['single', 'multiple', 'single_other', 'text']);
  var own = function (value, key) { return Object.prototype.hasOwnProperty.call(value, key); };

  function fail(message, details, code) {
    var error = new Error(message);
    error.code = code || 'VALIDATION';
    if (details !== undefined) error.details = details;
    throw error;
  }

  function record(value, allowed, path) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) fail('Ожидается объект: ' + path + '.', { path: path });
    var proto = Object.getPrototypeOf(value);
    if (proto !== Object.prototype && proto !== null) fail('Недопустимая структура объекта: ' + path + '.', { path: path });
    var descriptors = Object.getOwnPropertyDescriptors(value);
    Reflect.ownKeys(descriptors).forEach(function (key) {
      if (typeof key !== 'string' || RESERVED.has(key) || !own(descriptors[key], 'value') || !descriptors[key].enumerable) {
        fail('Недопустимое поле объекта: ' + path + '.', { path: path });
      }
      if (allowed && allowed.indexOf(key) < 0) fail('Неизвестное поле «' + key + '»: ' + path + '.', { path: path, field: key });
    });
    return value;
  }

  function list(value, min, max, path) {
    if (!Array.isArray(value) || value.length < min || value.length > max) fail('Недопустимое количество элементов: ' + path + '.', { path: path, min: min, max: max });
    if (Object.getPrototypeOf(value) !== Array.prototype) fail('Недопустимая структура массива: ' + path + '.', { path: path });
    var descriptors = Object.getOwnPropertyDescriptors(value), keys = Reflect.ownKeys(descriptors);
    if (keys.length !== value.length + 1) fail('Недопустимая структура массива: ' + path + '.', { path: path });
    for (var i = 0; i < value.length; i += 1) {
      if (!own(descriptors, String(i)) || !own(descriptors[i], 'value')) fail('Массив содержит пропуск или вычисляемое значение: ' + path + '.', { path: path });
    }
    return value;
  }

  function string(value, max, required, path, fallback) {
    if (value === undefined && fallback !== undefined) value = fallback;
    if (typeof value !== 'string' || value.length > max || (required && !value.trim()) || /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(value)) {
      fail('Недопустимый текст: ' + path + '.', { path: path, maxLength: max, required: required });
    }
    return value;
  }

  function uuid(value, path) {
    if (typeof value !== 'string' || !UUID.test(value)) fail('Ожидается UUID: ' + path + '.', { path: path });
    return value;
  }

  function stableId(value, path, generate) {
    if (value === undefined && generate) return newId();
    if (typeof value !== 'string' || !STABLE_ID.test(value) || RESERVED.has(value)) fail('Недопустимый идентификатор: ' + path + '.', { path: path });
    return value;
  }

  function integer(value, path) {
    if (!Number.isSafeInteger(value) || value < 1) fail('Ожидается положительная целая ревизия: ' + path + '.', { path: path });
    return value;
  }

  function timestamp(value, path) {
    if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value) || !Number.isFinite(Date.parse(value)) || new Date(value).toISOString() !== value) {
      fail('Недопустимая дата ISO: ' + path + '.', { path: path });
    }
    return value;
  }

  function participant(input, path, full) {
    record(input, ['kind', 'name'], path);
    if (input.kind !== 'human' && input.kind !== 'agent') fail('Участник должен быть человеком или агентом: ' + path + '.', { path: path });
    return { kind: input.kind, name: string(input.name, 200, false, path + '.name', full ? undefined : '') };
  }

  function newId() {
    var crypto = typeof globalThis !== 'undefined' && globalThis.crypto;
    if (!crypto && nodeRequire) crypto = nodeRequire('node:crypto');
    if (crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    if (crypto && typeof crypto.getRandomValues === 'function') {
      var bytes = crypto.getRandomValues(new Uint8Array(16));
      bytes[6] = (bytes[6] & 15) | 64;
      bytes[8] = (bytes[8] & 63) | 128;
      var hex = Array.from(bytes, function (byte) { return byte.toString(16).padStart(2, '0'); }).join('');
      return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-' + hex.slice(12, 16) + '-' + hex.slice(16, 20) + '-' + hex.slice(20);
    }
    fail('Не удалось получить безопасный генератор идентификаторов.');
  }

  function definition(input, full) {
    record(input, full ? ['schema', 'id', 'revision', 'title', 'description', 'reviewer', 'questions', 'createdAt', 'updatedAt'] : ['title', 'description', 'reviewer', 'questions'], 'survey');
    var seenQuestions = new Set();
    var questions = list(input.questions, 1, 100, 'survey.questions').map(function (question, index) {
      var path = 'survey.questions[' + index + ']';
      record(question, ['id', 'title', 'description', 'required', 'type', 'options'], path);
      var id = stableId(question.id, path + '.id', !full);
      if (seenQuestions.has(id)) fail('Повтор идентификатора вопроса «' + id + '».', { path: path + '.id' });
      seenQuestions.add(id);
      if (!TYPES.has(question.type)) fail('Неизвестный тип вопроса: ' + path + '.', { path: path + '.type' });
      var required = question.required;
      if (required === undefined && !full) required = false;
      if (typeof required !== 'boolean') fail('Обязательность вопроса должна быть логическим значением.', { path: path + '.required' });
      var rawOptions = question.options;
      if (rawOptions === undefined && question.type === 'text' && !full) rawOptions = [];
      var seenOptions = new Set(), seenLabels = new Set();
      var options = list(rawOptions, question.type === 'text' ? 0 : 2, question.type === 'text' ? 0 : 50, path + '.options').map(function (option, optionIndex) {
        var optionPath = path + '.options[' + optionIndex + ']';
        record(option, ['id', 'label'], optionPath);
        var optionId = stableId(option.id, optionPath + '.id', !full);
        var label = string(option.label, 1000, true, optionPath + '.label');
        var labelKey = label.trim().normalize('NFC');
        if (seenOptions.has(optionId)) fail('Повтор идентификатора варианта «' + optionId + '».', { path: optionPath + '.id' });
        if (seenLabels.has(labelKey)) fail('Повтор текста варианта ответа.', { path: optionPath + '.label' });
        seenOptions.add(optionId);
        seenLabels.add(labelKey);
        return { id: optionId, label: label };
      });
      return { id: id, title: string(question.title, 2000, true, path + '.title'), description: string(question.description, 5000, false, path + '.description', full ? undefined : ''), required: required, type: question.type, options: options };
    });
    return { title: string(input.title, 200, true, 'survey.title'), description: string(input.description, 10000, false, 'survey.description', full ? undefined : ''), reviewer: participant(input.reviewer, 'survey.reviewer', full), questions: questions };
  }

  function createSurvey(input) {
    var value = definition(input, false), now = new Date().toISOString();
    return { schema: SURVEY, id: newId(), revision: 1, title: value.title, description: value.description, reviewer: value.reviewer, questions: value.questions, createdAt: now, updatedAt: now };
  }

  function validateSurvey(input) {
    var value = definition(input, true);
    if (input.schema !== SURVEY) fail('Неизвестная схема опроса.');
    var createdAt = timestamp(input.createdAt, 'survey.createdAt'), updatedAt = timestamp(input.updatedAt, 'survey.updatedAt');
    if (updatedAt < createdAt) fail('Дата изменения опроса предшествует дате создания.');
    return { schema: SURVEY, id: uuid(input.id, 'survey.id'), revision: integer(input.revision, 'survey.revision'), title: value.title, description: value.description, reviewer: value.reviewer, questions: value.questions, createdAt: createdAt, updatedAt: updatedAt };
  }

  function updateSurvey(existing, input, expectedRevision) {
    var previous = validateSurvey(existing);
    integer(expectedRevision, 'expectedRevision');
    if (previous.revision !== expectedRevision) fail('Опрос уже изменён. Загрузите актуальную ревизию.', { expectedRevision: expectedRevision, actualRevision: previous.revision }, 'CONFLICT');
    if (previous.revision === Number.MAX_SAFE_INTEGER) fail('Невозможно увеличить ревизию опроса.');
    var value = definition(input, false);
    var now = new Date().toISOString();
    if (now < previous.updatedAt) now = previous.updatedAt;
    return { schema: SURVEY, id: previous.id, revision: previous.revision + 1, title: value.title, description: value.description, reviewer: value.reviewer, questions: value.questions, createdAt: previous.createdAt, updatedAt: now };
  }

  function answersFor(survey, input, complete) {
    record(input, null, 'answers');
    var questions = new Map(survey.questions.map(function (question) { return [question.id, question]; }));
    var answerIds = Object.keys(input);
    if (answerIds.length > 100) fail('Слишком много ответов в результате.');
    answerIds.forEach(function (id) {
      stableId(id, 'answers.key', false);
      if (!questions.has(id)) fail('Ответ относится к неизвестному вопросу «' + id + '».', { questionId: id });
      if (input[id] === undefined) fail('Ответ должен содержать объект значения.', { questionId: id });
    });
    var output = {};
    survey.questions.forEach(function (question) {
      var path = 'answers.' + question.id, answer = own(input, question.id) ? input[question.id] : undefined;
      var normalized, validOptions = new Set(question.options.map(function (option) { return option.id; }));
      function selected(id) {
        if (typeof id !== 'string' || !validOptions.has(id)) fail('Неизвестный вариант ответа: ' + path + '.', { questionId: question.id, optionId: id });
        return id;
      }
      if (answer !== undefined) {
        if (question.type === 'single') {
          record(answer, ['optionId'], path);
          normalized = { optionId: selected(answer.optionId) };
        } else if (question.type === 'multiple') {
          record(answer, ['optionIds'], path);
          var ids = list(answer.optionIds, 0, question.options.length, path + '.optionIds'), seen = new Set();
          var selectedIds = ids.map(function (id) {
            selected(id);
            if (seen.has(id)) fail('Один вариант выбран несколько раз: ' + path + '.', { questionId: question.id, optionId: id });
            seen.add(id);
            return id;
          });
          if (selectedIds.length) normalized = { optionIds: selectedIds };
        } else if (question.type === 'single_other') {
          record(answer, ['optionId', 'otherText'], path);
          if (own(answer, 'optionId') === own(answer, 'otherText')) fail('Выберите один вариант или заполните свой ответ: ' + path + '.', { questionId: question.id });
          if (own(answer, 'optionId')) normalized = { optionId: selected(answer.optionId) };
          else normalized = { otherText: string(answer.otherText, 20000, true, path + '.otherText') };
        } else {
          record(answer, ['text'], path);
          var text = string(answer.text, 20000, false, path + '.text');
          if (text.trim()) normalized = { text: text };
        }
      }
      if (normalized) output[question.id] = normalized;
      else if (complete && question.required) fail('Ответьте на обязательный вопрос «' + question.title + '».', { questionId: question.id, path: path });
    });
    return output;
  }

  function validateAnswers(survey, input, options) {
    var complete = true;
    if (options !== undefined) {
      record(options, ['complete'], 'options');
      if (options.complete !== undefined) {
        if (typeof options.complete !== 'boolean') fail('Параметр complete должен быть логическим значением.');
        complete = options.complete;
      }
    }
    return answersFor(validateSurvey(survey), input, complete);
  }

  function freeze(value) {
    Object.keys(value).forEach(function (key) { if (value[key] && typeof value[key] === 'object') freeze(value[key]); });
    return Object.freeze(value);
  }

  function matches(survey, surveyId, revision, code) {
    uuid(surveyId, 'result.surveyId');
    integer(revision, 'result.surveyRevision');
    if (surveyId !== survey.id || revision !== survey.revision) fail('Идентификатор или ревизия опроса не совпадает. Загрузите актуальный опрос.', { surveyId: survey.id, surveyRevision: survey.revision }, code || 'CONFLICT');
  }

  function createResult(survey, input) {
    var snapshot = validateSurvey(survey);
    record(input, ['id', 'surveyId', 'surveyRevision', 'respondent', 'answers'], 'result');
    matches(snapshot, input.surveyId, input.surveyRevision);
    return freeze({ schema: RESULT, id: input.id === undefined ? newId() : uuid(input.id, 'result.id'), surveyId: snapshot.id, surveyRevision: snapshot.revision, respondent: participant(input.respondent, 'result.respondent', false), answers: answersFor(snapshot, input.answers, true), createdAt: new Date().toISOString(), surveySnapshot: snapshot });
  }

  function validateResult(input) {
    record(input, ['schema', 'id', 'surveyId', 'surveyRevision', 'respondent', 'answers', 'createdAt', 'surveySnapshot'], 'result');
    if (input.schema !== RESULT) fail('Неизвестная схема результата.');
    var snapshot = validateSurvey(input.surveySnapshot);
    matches(snapshot, input.surveyId, input.surveyRevision, 'VALIDATION');
    return freeze({ schema: RESULT, id: uuid(input.id, 'result.id'), surveyId: snapshot.id, surveyRevision: snapshot.revision, respondent: participant(input.respondent, 'result.respondent', true), answers: answersFor(snapshot, input.answers, true), createdAt: timestamp(input.createdAt, 'result.createdAt'), surveySnapshot: snapshot });
  }

  function markdownText(value) {
    return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/[\\`*_{}\[\]()#+\-.!|]/g, '\\$&').replace(/\r\n?/g, '\n');
  }

  function resultMarkdown(input) {
    var result = validateResult(input), survey = result.surveySnapshot;
    function person(value) { return (value.kind === 'human' ? 'Человек' : 'Агент') + (value.name ? ': ' + markdownText(value.name) : ''); }
    var lines = ['# ' + markdownText(survey.title), '', 'Опрос: ' + survey.id, 'Ревизия: ' + survey.revision, 'Результат: ' + result.id, 'Создан: ' + result.createdAt, 'Автор: ' + person(survey.reviewer), 'Респондент: ' + person(result.respondent)];
    if (survey.description) lines.push('', markdownText(survey.description));
    survey.questions.forEach(function (question, index) {
      lines.push('', '## ' + (index + 1) + '. ' + markdownText(question.title), '', 'Вопрос: ' + markdownText(question.id));
      if (question.description) lines.push('', markdownText(question.description));
      var answer = result.answers[question.id];
      if (!answer) { lines.push('', 'Ответ отсутствует.'); return; }
      lines.push('');
      if (own(answer, 'text')) lines.push(markdownText(answer.text));
      else if (own(answer, 'otherText')) lines.push('Свой ответ: ' + markdownText(answer.otherText));
      else {
        var ids = own(answer, 'optionId') ? [answer.optionId] : answer.optionIds;
        ids.forEach(function (id) {
          var option = question.options.find(function (candidate) { return candidate.id === id; });
          lines.push('- ' + markdownText(option.label) + ' \u2014 ' + markdownText(id));
        });
      }
    });
    return lines.join('\n') + '\n';
  }

  return Object.freeze({ newId: newId, createSurvey: createSurvey, updateSurvey: updateSurvey, validateAnswers: validateAnswers, createResult: createResult, validateSurvey: validateSurvey, validateResult: validateResult, resultMarkdown: resultMarkdown });
}));
