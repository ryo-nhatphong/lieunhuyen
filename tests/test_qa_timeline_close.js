'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function timelineHarness() {
  const app = fs.readFileSync(path.join(__dirname, '../frontend/app.js'), 'utf8');
  const start = app.indexOf('function cancelPendingAutosave()');
  const end = app.indexOf('function updateTranslationModelField()', start);
  assert.ok(start >= 0 && end > start);
  const writes = [];
  let savedTitle = 'newer title from another tab';
  let timer;
  let handleWrite;
  const state = {project: {id: 'fixture', name: 'stale title'}, saveTimer: null};
  const context = vm.createContext({
    state, window: {}, console: {error() {}},
    setTimeout(fn) { timer = fn; return 1; },
    clearTimeout() { timer = null; },
    fetch(_url, options) {
      const name = JSON.parse(options.body).name;
      writes.push(name);
      if (handleWrite) return handleWrite(name);
      savedTitle = name;
      return Promise.resolve({ok: true});
    }
  });
  vm.runInContext(app.slice(start, end), context);
  return {
    state, writes, get savedTitle() { return savedTitle; },
    edit(name) { state.project.name = name; vm.runInContext('scheduleSaveProject()', context); },
    fire() { assert.ok(timer); const fn = timer; timer = null; return fn(); },
    onWrite(fn) { handleWrite = fn; },
    close: () => context.window.cinePrepareClose()
  };
}

test('closing an untouched tab does not overwrite a newer project', async () => {
  const view = timelineHarness();
  await view.close();
  assert.deepEqual(view.writes, []);
  assert.equal(view.savedTitle, 'newer title from another tab');
});

test('closing flushes edits still waiting on the autosave timer', async () => {
  const view = timelineHarness();
  view.edit('unsaved edit');
  await view.close();
  assert.deepEqual(view.writes, ['unsaved edit']);
});

test('closing waits for in-flight autosave without sending a duplicate PUT', async () => {
  const view = timelineHarness();
  let finish;
  view.onWrite(() => new Promise(resolve => { finish = resolve; }));
  view.edit('pending edit');
  const autosave = view.fire();
  await new Promise(resolve => setImmediate(resolve));
  const closing = view.close();
  let done = false;
  closing.then(() => { done = true; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(done, false);
  assert.deepEqual(view.writes, ['pending edit']);
  finish({ok: true});
  await Promise.all([autosave, closing]);
});

test('closing retries an autosave that received an error response', async () => {
  const view = timelineHarness();
  let attempts = 0;
  view.onWrite(async () => ({ok: ++attempts > 1}));
  view.edit('retry edit');
  await view.fire();
  await view.close();
  assert.deepEqual(view.writes, ['retry edit', 'retry edit']);
});
