'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const app = fs.readFileSync(path.join(__dirname, '../frontend/app.js'), 'utf8');

function harness(putStatuses) {
  const state = {project: {id: 'a', name: 'unsaved edit'}, saveTimer: 1};
  const calls = [];
  const context = vm.createContext({
    state, window: {}, console,
    clearTimeout() {}, showToast() {},
    async fetch(path, options) {
      calls.push([options?.method || 'GET', path, options?.body && JSON.parse(options.body).name]);
      const status = options?.method === 'PUT' ? putStatuses.shift() : 503;
      return {ok: status === 200, status};
    }
  });
  vm.runInContext(app.slice(app.indexOf('function cancelPendingAutosave()'),
                           app.indexOf('function updateTranslationModelField()')), context);
  vm.runInContext(app.slice(app.indexOf('let _loadProjectSeq = 0;'),
                           app.indexOf('function renderAllViews()')), context);
  return {state, calls, load: context.loadProject};
}

test('reloading the same project saves queued edits before reading', async () => {
  const view = harness([200]);
  await view.load('a');
  assert.deepEqual(view.calls, [
    ['PUT', '/api/projects/a', 'unsaved edit'],
    ['GET', '/api/projects/a', undefined]
  ]);
});

test('a failed save stops project switch and the next attempt retries it', async () => {
  const view = harness([500, 200]);
  await view.load('b');
  assert.deepEqual(view.calls, [['PUT', '/api/projects/a', 'unsaved edit']]);
  assert.equal(view.state.project.id, 'a');
  await view.load('b');
  assert.deepEqual(view.calls.slice(1), [
    ['PUT', '/api/projects/a', 'unsaved edit'],
    ['GET', '/api/projects/b', undefined]
  ]);
});
