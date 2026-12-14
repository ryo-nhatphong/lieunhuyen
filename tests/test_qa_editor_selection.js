'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('a slow project response cannot replace the draft of the newer selection', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../frontend/workspace.js'), 'utf8');
  const start = source.indexOf('async function selectProject()');
  const end = source.indexOf("$('project').onchange", start);
  assert.ok(start >= 0 && end > start);
  const requests = new Map();
  const select = {value: 'old'};
  const context = vm.createContext({
    $: () => select,
    api: url => new Promise(resolve => requests.set(url.split('/').pop(), resolve)),
    window: {},
    mode: 'editor',
    fillEditor() {},
    loadImage: async () => {},
    projectList: [{id: 'slow'}, {id: 'latest'}],
    current: {id: 'old'},
    draft: {title: 'old'},
    dirty: false,
    undoStack: [], redoStack: [], selection: -1, projectSelectSeq: 0
  });
  vm.runInContext(source.slice(start, end), context);
  select.value = 'slow';
  const slow = context.selectProject();
  select.value = 'latest';
  const latest = context.selectProject();
  requests.get('latest')({title: 'Latest draft', layers: []});
  await latest;
  requests.get('slow')({title: 'Old request draft', layers: []});
  await slow;
  assert.equal(context.current.id, 'latest');
  assert.equal(context.draft.title, 'Latest draft');
});

test('edits to the visible draft while the next project is loading are saved first', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../frontend/workspace.js'), 'utf8');
  const start = source.indexOf('async function selectProject()');
  const end = source.indexOf("$('project').onchange", start);
  let deliverDraft;
  const saved = [];
  const select = {value: 'incoming'};
  const context = vm.createContext({
    $: () => select,
    api: () => new Promise(resolve => { deliverDraft = resolve; }),
    window: {}, mode: 'editor', fillEditor() {}, loadImage: async () => {},
    projectList: [{id: 'old'}, {id: 'incoming'}],
    current: {id: 'old'}, draft: {title: 'Current draft'},
    dirty: false, undoStack: [], redoStack: [], selection: -1, projectSelectSeq: 0,
    saveDraft: async () => {
      saved.push([context.current.id, context.draft.title]);
      context.dirty = false;
    }
  });
  vm.runInContext(source.slice(start, end), context);
  const switching = context.selectProject();
  context.draft.title = 'Edit during loading';
  context.dirty = true;
  deliverDraft({title: 'Incoming draft', layers: []});
  await switching;
  assert.deepEqual(saved, [['old', 'Edit during loading']]);
  assert.equal(context.current.id, 'incoming');
  assert.equal(context.draft.title, 'Incoming draft');
});
