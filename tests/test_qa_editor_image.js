'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('an earlier thumbnail cannot replace the current project image', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../frontend/workspace.js'), 'utf8');
  const start = source.indexOf('async function loadImage()');
  const end = source.indexOf('function capture()', start);
  assert.ok(start >= 0 && end > start);
  const requested = new Map();
  const drawn = [];
  const context = vm.createContext({
    current: {id: 'old'}, draft: {original_image: 'old.jpg'},
    image: null, imageLoadSeq: 0,
    Image: class {
      set src(url) { this.url = url; requested.set(url, this); }
    },
    draw: () => { drawn.push(context.image?.url); }
  });
  vm.runInContext(source.slice(start, end), context);
  const old = context.loadImage();
  context.current = {id: 'new'};
  context.draft = {original_image: 'new.jpg'};
  const current = context.loadImage();
  requested.get('/api/workspace/editorial/new/image/new.jpg').onload();
  await current;
  requested.get('/api/workspace/editorial/old/image/old.jpg').onload();
  await old;
  assert.equal(context.image.url, '/api/workspace/editorial/new/image/new.jpg');
  assert.deepEqual(drawn, ['/api/workspace/editorial/new/image/new.jpg']);
});
